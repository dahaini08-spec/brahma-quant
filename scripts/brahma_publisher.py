"""
brahma_publisher.py — 统一推送出口
[梵天200-Phase1 2026-12-10 苏摩111]

职责: 读SSOT→renderer→判断是否需要推送→执行推送
接入: brahma-event-trigger cron 调用（所有计算完成后）
规则:
  - EV>0 且 信号未改变(去重) → 推送VIP卡片
  - EV<=0 → 🟡等待，不推送
  - 同一信号方向+价格变化<1% → 跳过（防重复）

设计原则:
  - 新建独立文件，主链禁止修改
  - <200行
"""
import json, time, sys, hashlib
import subprocess
from pathlib import Path

BASE        = Path(__file__).parent.parent
DEDUP_PATH  = BASE / 'data' / 'publisher_dedup.json'
sys.path.insert(0, str(BASE / 'scripts'))

PUSH_CMD_BASE = [
    'openclaw', 'message', 'send',
    '-t', '73295708',
    '--thread-id', '01a1ed80-5524-7065-b797-de90aba136ab',
    '--channel', 'jarvis'
]

# 去重：同信号+entry_lo变化<0.5% 跳过
DEDUP_THRESHOLD_PCT = 0.5
DEDUP_MIN_INTERVAL  = 300   # 5min内不重复推送


def _sig_hash(ssot: dict) -> str:
    key = f'{ssot.get("signal_dir")}_{ssot.get("entry_lo",0):.0f}_{ssot.get("ev_pct",0):.3f}'
    return hashlib.md5(key.encode()).hexdigest()[:8]


def _should_push(sym: str, ssot: dict) -> tuple:
    """返回 (bool, reason)"""
    ev = float(ssot.get('ev_pct', 0) or 0)
    if ev <= 0:
        return False, f'EV={ev:+.3f}%≤0 跳过'

    # 去重检查
    try:
        dedup = json.loads(DEDUP_PATH.read_text()) if DEDUP_PATH.exists() else {}
        last  = dedup.get(sym.upper(), {})
        last_ts   = float(last.get('ts', 0))
        last_hash = last.get('hash', '')
        cur_hash  = _sig_hash(ssot)
        age = time.time() - last_ts

        if age < DEDUP_MIN_INTERVAL and last_hash == cur_hash:
            return False, f'去重: 信号未变({age:.0f}s内)'
    except Exception:
        pass

    return True, 'ok'


def _update_dedup(sym: str, ssot: dict):
    try:
        dedup = json.loads(DEDUP_PATH.read_text()) if DEDUP_PATH.exists() else {}
        dedup[sym.upper()] = {'ts': time.time(), 'hash': _sig_hash(ssot)}
        DEDUP_PATH.write_text(json.dumps(dedup, ensure_ascii=False, indent=2))
    except Exception:
        pass


def push_vip(sym: str) -> bool:
    """读SSOT→renderer→推送"""
    from brahma_vip_ssot  import read_ssot
    from brahma_data_bus  import load_databus
    from brahma_renderer  import render_vip

    ssot = read_ssot(sym)
    if not ssot:
        print(f'[publisher] {sym}: SSOT空，跳过')
        return False

    should, reason = _should_push(sym, ssot)
    if not should:
        print(f'[publisher] {sym}: {reason}')
        return False

    # 渲染
    try:
        d   = load_databus(sym)
        msg = render_vip(d)
    except Exception as e:
        print(f'[publisher] {sym} render_err: {e}')
        return False

    if not msg or '暂无布局' in msg:
        print(f'[publisher] {sym}: EV<=0渲染结果=等待，不推送')
        return False

    # 推送
    try:
        cmd = PUSH_CMD_BASE + ['-m', msg]
        r   = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if r.returncode == 0:
            _update_dedup(sym, ssot)
            print(f'[publisher] {sym}: ✅推送成功 EV={ssot.get("ev_pct",0):+.3f}%')
            return True
        else:
            print(f'[publisher] {sym}: ❌推送失败 {r.stderr[:100]}')
            return False
    except Exception as e:
        print(f'[publisher] {sym} push_err: {e}')
        return False


def run_all() -> dict:
    """推送BTC+ETH"""
    results = {}
    for sym in ['BTC', 'ETH']:
        results[sym] = push_vip(sym)
    return results


if __name__ == '__main__':
    run_all()
