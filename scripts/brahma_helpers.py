"""
brahma_helpers.py — 梵天公共工具函数
[P2 2026-12-30 苏摩111] 统一计算公式

接入: from brahma_helpers import calc_rr, calc_tp_ok
"""

def calc_rr(direction: str, tp: float, entry_lo: float, entry_hi: float, sl: float) -> float:
    """
    统一RR公式（对齐signal_live官方版本）
    SHORT: profit=|entry_hi-tp|  risk=|sl-entry_hi|
    LONG:  profit=|tp-entry_lo|  risk=|entry_lo-sl|
    """
    try:
        if direction == 'SHORT' and entry_hi > 0 and sl > entry_hi and tp < entry_lo:
            return round(abs(entry_hi - tp) / max(abs(sl - entry_hi), 1), 2)
        elif direction == 'LONG' and entry_lo > 0 and entry_lo > sl and tp > entry_lo:
            return round(abs(tp - entry_lo) / max(abs(entry_lo - sl), 1), 2)
    except Exception:
        pass
    return 0.0

def calc_tp_ok(direction: str, tp: float, entry_lo: float, entry_hi: float) -> bool:
    """P0-TP方向验证"""
    if direction == 'SHORT': return tp > 0 and entry_lo > 0 and tp < entry_lo
    if direction == 'LONG':  return tp > 0 and entry_hi > 0 and tp > entry_hi
    return False

def fmt_price(n, d=0) -> str:
    try: return f'${float(n):,.{d}f}'
    except: return str(n)
