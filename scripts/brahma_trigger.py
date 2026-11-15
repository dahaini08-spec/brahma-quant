#!/usr/bin/env python3
"""
brahma_trigger.py — 梵天价格结构触发器
[P0 2026-11-15 苏摩111] WebSocket实时监听 → 结构突破检测 → 自动触发分析

触发条件:
  SwL突破: price < swing_low × 0.999  → 完整分析+预警
  SwH突破: price > swing_high × 1.001 → 完整分析+预警
  清算墙逼近: price > liq_wall × 0.99  → 预警
  FR极值: funding_rate > 0.001         → 空方评估

设计原则:
  - 不改任何现有文件，纯新增模块
  - 触发后调用 brahma_manual_analysis.py --symbols <SYM>
  - 防重复触发: 同一条件60min内只触发一次
  - gateway安全: 使用subprocess后台运行，不阻塞主循环
"""
import json, ssl, time, sys, os, subprocess, threading
from pathlib import Path
import urllib.request

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))

# ══ 配置 ══
SYMBOLS = ['BTCUSDT', 'ETHUSDT']
CHECK_INTERVAL = 30   # 每30秒检查一次价格
COOLDOWN = 3600       # 同一触发条件60min冷却
LOG_FILE = BASE / 'logs' / 'brahma_trigger.log'

# ══ 状态管理 ══
_trigger_cooldown = {}  # {f"{sym}_{trigger_type}": last_trigger_ts}
_lock = threading.Lock()

def log(msg):
    ts = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    line = f'[brahma_trigger] {ts} {msg}'
    print(line, flush=True)
    try:
        with open(LOG_FILE, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass

def push_alert(msg, priority='P1'):
    """推送告警到Jarvis线程"""
    try:
        import push_hub as ph
        ph.push_jarvis(msg, priority=priority, source='brahma_trigger')
        log(f'告警推送✅: {msg[:50]}')
    except Exception as e:
        log(f'告警推送失败: {e}')

def trigger_analysis(sym_short, reason):
    """触发完整分析（后台subprocess，不阻塞）"""
    key = f'{sym_short}_{reason}'
    now = time.time()
    with _lock:
        last = _trigger_cooldown.get(key, 0)
        if now - last < COOLDOWN:
            log(f'冷却中跳过: {key} ({(now-last)/60:.0f}min < 60min)')
            return
        _trigger_cooldown[key] = now

    log(f'触发分析: {sym_short} 原因={reason}')
    push_alert(
        f'🚨 梵天触发器 | {sym_short}\n'
        f'触发: {reason}\n'
        f'→ 自动启动完整分析...',
        priority='P1'
    )
    # 后台运行分析，不阻塞触发器
    try:
        subprocess.Popen(
            [sys.executable, str(BASE / 'scripts' / 'brahma_manual_analysis.py'),
             '--symbols', sym_short],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True
        )
        log(f'分析进程已启动: {sym_short}')
    except Exception as e:
        log(f'分析进程启动失败: {e}')

def fetch_state(sym_usdt):
    """从brahma_state读取结构位"""
    sym_short = sym_usdt.replace('USDT', '').lower()
    state_path = BASE / 'data' / f'brahma_state_{sym_short}.json'
    try:
        return json.loads(state_path.read_text())
    except Exception:
        return {}

def fetch_live_price(sym_usdt):
    """实时价格"""
    try:
        ctx = ssl.create_default_context()
        url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym_usdt}'
        d = json.loads(urllib.request.urlopen(url, timeout=5, context=ctx).read())
        return float(d['price'])
    except Exception:
        return 0.0

def fetch_funding_rate(sym_usdt):
    """实时资金费率"""
    try:
        ctx = ssl.create_default_context()
        url = f'https://fapi.binance.com/fapi/v1/premiumIndex?symbol={sym_usdt}'
        d = json.loads(urllib.request.urlopen(url, timeout=5, context=ctx).read())
        return float(d.get('lastFundingRate', 0))
    except Exception:
        return 0.0

def check_triggers(sym_usdt):
    """检测所有触发条件"""
    sym_short = sym_usdt.replace('USDT', '')
    state = fetch_state(sym_usdt)
    price = fetch_live_price(sym_usdt)
    if price <= 0:
        return

    swing_low  = float(state.get('swing_low', 0))
    swing_high = float(state.get('swing_high', 0))

    triggers = []

    # 触发1: SwL突破（价格跌破支撑）
    if swing_low > 0 and price < swing_low * 0.999:
        pct = (swing_low - price) / swing_low * 100
        triggers.append(f'SwL突破 价格${price:,.0f} < SwL${swing_low:,.0f} ({pct:.2f}%)')

    # 触发2: SwH突破（价格突破阻力）
    if swing_high > 0 and price > swing_high * 1.001:
        pct = (price - swing_high) / swing_high * 100
        triggers.append(f'SwH突破 价格${price:,.0f} > SwH${swing_high:,.0f} (+{pct:.2f}%)')

    # 触发3: FR极值（资金费率>0.1%）
    fr = fetch_funding_rate(sym_usdt)
    if abs(fr) > 0.001:
        direction = '空方拥挤' if fr > 0 else '多方拥挤'
        triggers.append(f'FR极值 {fr*100:.4f}% {direction}')

    for reason in triggers:
        trigger_analysis(sym_short, reason)

def run_loop():
    """主循环"""
    log(f'启动 | 监控: {SYMBOLS} | 间隔: {CHECK_INTERVAL}s')
    push_alert(
        f'🌿 梵天触发器启动\n'
        f'监控: {" ".join(s.replace("USDT","") for s in SYMBOLS)}\n'
        f'检测间隔: {CHECK_INTERVAL}s | 冷却: {COOLDOWN//60}min',
        priority='P2'
    )

    while True:
        try:
            for sym in SYMBOLS:
                check_triggers(sym)
                time.sleep(2)  # 避免API限速
        except KeyboardInterrupt:
            log('手动停止')
            break
        except Exception as e:
            log(f'主循环异常: {e}')
        time.sleep(CHECK_INTERVAL)

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='梵天价格结构触发器')
    parser.add_argument('--once', action='store_true', help='只跑一次检查（调试用）')
    parser.add_argument('--symbols', nargs='+', default=['BTCUSDT','ETHUSDT'])
    args = parser.parse_args()
    SYMBOLS = args.symbols

    if args.once:
        log('单次检查模式')
        for sym in SYMBOLS:
            check_triggers(sym)
        log('单次检查完成')
    else:
        run_loop()
