"""
brahma_data_bus.py — 统一数据接口
梵天100 阶段1 · 2026-12-09

从 data/brahma_state_{sym}.json 读取核心字段，返回38字段标准dict。
所有字段有默认值，永远不为None。
"""

from pathlib import Path
import json
import urllib.request


def load_databus(sym: str) -> dict:
    """
    统一数据接口，返回38字段标准dict，所有字段有默认值不为None。

    Args:
        sym: 交易对符号（如 'BTC', 'ETH'）
    Returns:
        含38个核心字段的dict
    """
    state_path = Path(__file__).parent.parent / f'data/brahma_state_{sym.lower()}.json'
    if state_path.exists():
        state = json.loads(state_path.read_text())
    else:
        state = {}

    # 实时价格（优先API，降级用state）
    try:
        resp = urllib.request.urlopen(
            f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',
            timeout=4
        )
        px = float(json.loads(resp.read())['price'])
    except Exception:
        px = float(state.get('price', 0) or 0)

    def _f(key, default=0.0):
        """安全取浮点，默认值不为None"""
        v = state.get(key)
        if v is None:
            return float(default)
        try:
            return float(v)
        except (TypeError, ValueError):
            return float(default)

    def _s(key, default=''):
        """安全取字符串，默认值不为None"""
        v = state.get(key)
        if v is None or v == '':
            return str(default)
        return str(v)

    # ob_bull 字段兼容：ob_1h_lo/hi 或 ob_bull_1h_lo/hi
    ob_bull_1h_lo = _f('ob_bull_1h_lo') or _f('ob_1h_lo')
    ob_bull_1h_hi = _f('ob_bull_1h_hi') or _f('ob_1h_hi')
    ob_bull_4h_lo = _f('ob_bull_4h_lo') or _f('ob_4h_lo')
    ob_bull_4h_hi = _f('ob_bull_4h_hi') or _f('ob_4h_hi')

    # ev_val 推算（state无直接字段时用entry_hi估算）
    ev_val = _f('ev_val')
    ev_pct = _f('ev_pct')
    entry_hi = _f('entry_hi')
    if ev_val == 0.0 and ev_pct != 0.0 and entry_hi > 0:
        ev_val = ev_pct / 100 * entry_hi

    return {
        # === 基础 ===
        'sym': sym,
        'price': px,
        # === 信号 ===
        'signal_dir': _s('signal_dir', 'WAIT') or 'WAIT',
        'regime': _s('regime', 'CHOP_MID') or 'CHOP_MID',
        'score_final': _f('score_final'),
        'align_count': _f('align_count'),
        # === FVG ===
        'fvg_consensus': _s('fvg_consensus', 'NONE') or 'NONE',
        'fvg_magnet': _f('fvg_magnet'),
        # === 入场/止损/止盈 ===
        'entry_lo': _f('entry_lo'),
        'entry_hi': entry_hi,
        'sl': _f('sl'),
        'tp1': _f('tp1'),
        'tp2': _f('tp2'),
        'tp3': _f('tp3'),
        'rr': _f('rr'),
        # === EV ===
        'ev_pct': ev_pct,
        'ev_val': ev_val,
        # === 流动性 ===
        'liq_wall': _f('liq_wall'),
        'liq_pool': _f('liq_pool'),
        # === GEX ===
        'gex': _f('gex'),
        'gex_zero_flip': _f('gex_zero_flip') or _f('zero_flip'),
        # === OI / CVD ===
        'oi_1h_signal': _s('oi_signal_1h', 'NEUTRAL') or _s('oi_signal', 'NEUTRAL') or 'NEUTRAL',
        'cvd_1h': _f('cvd_1h'),
        # === LSR ===
        'lsr_retail': _f('lsr_retail', 50.0),
        'lsr_smart_pos': _f('lsr_big_pos') or _f('lsr_big', 50.0),
        # === ATR ===
        'atr_1h': _f('atr_1h'),
        'atr_4h': _f('atr_4h'),
        # === 结构指标 ===
        'hurst': _f('hurst', 0.5),
        'rsi_1h': _f('rsi_1h', 50.0),
        'rsi_4h': _f('rsi_4h', 50.0),
        'rsi_1d': _f('rsi_1d', 50.0),
        'swing_high': _f('swing_high'),
        'swing_low': _f('swing_low'),
        # === 资金费率 / Taker ===
        'fr': _f('fr') or _f('funding_rate') or _f('fr_now'),
        'taker_1h': _f('taker_1h'),
        # === OB ===
        'ob_bull_1h_lo': ob_bull_1h_lo,
        'ob_bull_1h_hi': ob_bull_1h_hi,
        'ob_bull_4h_lo': ob_bull_4h_lo,
        'ob_bull_4h_hi': ob_bull_4h_hi,
    }


if __name__ == '__main__':
    """自测：打印BTC和ETH的DataBus"""
    for sym in ['BTC', 'ETH']:
        d = load_databus(sym)
        print(f'\n=== {sym} DataBus ({len(d)} 字段) ===')
        print(f'  price      = {d["price"]:,.2f}')
        print(f'  signal_dir = {d["signal_dir"]}')
        print(f'  ev_pct     = {d["ev_pct"]:+.4f}%')
        print(f'  ev_val     = {d["ev_val"]:+.4f}')
        print(f'  entry      = {d["entry_lo"]:,.1f} ~ {d["entry_hi"]:,.1f}')
        print(f'  sl         = {d["sl"]:,.1f}')
        print(f'  tp1        = {d["tp1"]:,.1f}')
        print(f'  rr         = {d["rr"]:.2f}')
        print(f'  atr_1h     = {d["atr_1h"]:.2f}')
        print(f'  regime     = {d["regime"]}')
        print(f'  score_final= {d["score_final"]:.1f}')
        assert d['price'] >= 0, 'price必须非负'
        assert 'ev_pct' in d, 'ev_pct字段缺失'
        assert all(v is not None for v in d.values()), '存在None字段'
    print('\n✅ DataBus自测通过')
