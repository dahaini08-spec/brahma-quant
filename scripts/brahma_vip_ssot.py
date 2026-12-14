"""
brahma_vip_ssot.py — VIP策略SSOT写入/读取
[顶层全局系统化 2026-12-10 苏摩111]

设计目标：
  「分析=推送」永远一致
  AI分析后写入 → cron优先读取 → 两套路径输出同一结论

SSOT文件: data/brahma_vip_ssot.json
结构:
{
  "ts": 1234567890.0,           # 写入时间戳
  "timestamp": "2026-12-10 ...",# 可读时间
  "BTC": {
    "signal_dir": "LONG",
    "ev_pct": 0.237,
    "entry_lo": 46403.6,
    "entry_hi": 47894.2,        # 对齐FVG磁铁
    "sl": 45216.0,
    "tp1": 52171.0,
    "tp2": 53783.0,
    "tp3": 54992.0,
    "rr": 2.5,
    "fvg_magnet": 47894.2,
    "regime": "BULL_EARLY",
    "price": 49619.0,
    "vip_card": "🌿 姓赵不宣 | BTC ...",
    "source": "analysis|cron",   # 来源标记
  },
  "ETH": { ... }
}
"""
import json
import time
from pathlib import Path

BASE = Path(__file__).parent.parent
SSOT_PATH = BASE / 'data' / 'brahma_vip_ssot.json'
MAX_AGE_SEC = 7200  # 2小时内有效


def read_ssot(sym: str) -> dict:
    """读取SSOT，超时或不存在返回空dict"""
    try:
        if not SSOT_PATH.exists():
            return {}
        d = json.loads(SSOT_PATH.read_text())
        age = time.time() - float(d.get('ts', 0))
        if age > MAX_AGE_SEC:
            return {}  # 过期
        return d.get(sym.upper(), {})
    except Exception:
        return {}


def write_ssot(sym: str, data: dict, source: str = 'analysis') -> bool:
    """写入SSOT（原子写）"""
    try:
        # 读现有
        existing = {}
        if SSOT_PATH.exists():
            try:
                existing = json.loads(SSOT_PATH.read_text())
            except Exception:
                existing = {}

        now = time.time()
        existing['ts'] = now
        existing['timestamp'] = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(now))
        # [Fix-80D 2026-12-14 苏摩111] 深度合并：保留现有字段，新字段覆盖
        # 防止signal_live/p2_injector写入时清除cycle_data等大字段
        prev = existing.get(sym.upper(), {})
        merged = {**prev, **data}
        merged['source'] = source
        merged['written_at'] = now
        existing[sym.upper()] = merged

        # 原子写
        tmp = SSOT_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2))
        tmp.replace(SSOT_PATH)
        return True
    except Exception as e:
        import sys
        print(f'[SSOT] write_err: {e}', file=sys.stderr)
        return False


def build_ssot_from_state(sym: str, state: dict, vip_card: str = '') -> dict:
    """从state dict构建SSOT记录"""
    fvg = float(state.get('fvg_magnet', 0) or 0)
    e_lo = float(state.get('entry_lo', 0) or 0)
    e_hi = float(state.get('entry_hi', 0) or 0)
    sig = state.get('signal_dir', 'LONG')

    # entry_hi SSOT铁律: LONG方向entry_hi=max(entry_hi, fvg_magnet)
    if sig == 'LONG' and fvg > e_hi and fvg < float(state.get('price', 0) or 1) * 0.998:
        e_hi = fvg

    return {
        'signal_dir': sig,
        'ev_pct':     float(state.get('ev_pct', 0) or 0),
        'ev_val':     float(state.get('ev_val', 0) or 0),
        'entry_lo':   e_lo,
        'entry_hi':   e_hi,
        'sl':         float(state.get('sl', 0) or 0),
        'tp1':        float(state.get('tp1', 0) or 0),
        'tp2':        float(state.get('tp2', 0) or 0),
        'tp3':        float(state.get('tp3', 0) or 0),
        'rr':         float(state.get('rr', 0) or 0),
        'fvg_magnet': fvg,
        'regime':     state.get('regime', 'CHOP_MID'),
        'price':      float(state.get('price', 0) or 0),
        'atr_1h':     float(state.get('atr_1h', 0) or 0),
        'vip_card':   vip_card,
        # [Fix-SSOTCoreData 2026-12-13 苏摩111] core_data实时字段注入SSOT
        'fr_now':       float(state.get('fr_now', 0) or 0),
        'lsr_retail':   float(state.get('lsr_retail', 0) or 0),
        'lsr_top_acct': float(state.get('lsr_top_acct', 0) or 0),
        'lsr_top_pos':  float(state.get('lsr_top_pos', 0) or 0),
        'cvd_1h':       float(state.get('cvd_1h', 0) or 0),
        'cvd_4h':       float(state.get('cvd_4h', 0) or 0),
        'oi_chg_1h':    float(state.get('oi_chg_1h', 0) or 0),
        'taker_now':    float(state.get('taker_now', 0) or 0),
        'rsi_1h':       float(state.get('rsi_1h', 0) or 0),
        'rsi_4h':       float(state.get('rsi_4h', 0) or 0),
        'rsi_1d':       float(state.get('rsi_1d', 0) or 0),
        'rsi_1w':       float(state.get('rsi_1w', 0) or 0),
    }


def sync_from_state(sym: str, state_path: str = None) -> bool:
    """从state文件同步到SSOT（供主链调用）"""
    try:
        if state_path is None:
            sym_lower = sym.lower().replace('usdt', '')
            state_path = str(BASE / 'data' / f'brahma_state_{sym_lower}.json')
        state = json.loads(Path(state_path).read_text())
        ssot_data = build_ssot_from_state(sym, state)
        return write_ssot(sym, ssot_data, source='state_sync')
    except Exception as e:
        import sys
        print(f'[SSOT] sync_err: {e}', file=sys.stderr)
        return False


if __name__ == '__main__':
    import sys
    # 手动同步BTC+ETH state到SSOT
    for s in ['BTC', 'ETH']:
        ok = sync_from_state(s)
        print(f'[SSOT] {s} sync: {"✅" if ok else "❌"}')
        d = read_ssot(s)
        if d:
            print(f'  entry={d.get("entry_lo",0):,.0f}~{d.get("entry_hi",0):,.0f}')
            print(f'  sl={d.get("sl",0):,.0f} tp1={d.get("tp1",0):,.0f}')
            print(f'  ev={d.get("ev_pct",0):+.3f}% signal={d.get("signal_dir")}')
