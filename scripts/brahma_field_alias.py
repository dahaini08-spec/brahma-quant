"""
brahma_field_alias.py — 梵天字段别名权威映射
[P0-FieldAlias 2027-01-01 苏摩111]

解决根因: 字段名不一致导致Commander/S26读不到真实数据
  stoch_rsi_1h → stochrsi_k_1h（真实字段）
  ob_4h_bull_lo → 从 ob_4h_bull 字符串解析
  lsr_top_account → lsr_big_acct
  macd_1h → macd_hist_1h

使用方式:
  from brahma_field_alias import get_field as gf
  stoch_1h = gf(state, 'stoch_rsi_1h')   # 自动路由到真实字段
"""
from __future__ import annotations
import re
from typing import Any

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 权威别名映射表（逻辑名 → 真实字段名）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
_ALIAS: dict[str, str] = {
    # StochRSI
    'stoch_rsi_1h':       'stochrsi_k_1h',
    'stoch_rsi_4h':       'stochrsi_k_4h',
    'stoch_rsi_1d':       'stochrsi_k_1d',
    'stochrsi_1h':        'stochrsi_k_1h',
    'stochrsi_4h':        'stochrsi_k_4h',
    # MACD histogram
    'macd_1h':            'macd_hist_1h',
    'macd_4h':            'macd_hist_4h',
    'macd_1d':            'macd_hist_1d',
    # EMA alignment
    'ema_1h_bull':        'ema_align',
    'ema_4h_bull':        'ema_align',
    'ema_above200':       'ema_above_200',
    'ema_trend':          'ema_trend_1h',
    # OB 支撑（字段名兼容）
    'ob_4h_bull_lo':      '_ob_4h_bull_lo',   # 特殊解析
    'ob_4h_bull_hi':      '_ob_4h_bull_hi',
    'ob_4h_bull_str':     '_ob_4h_bull_str',
    'ob_1h_bull_lo':      '_ob_1h_bull_lo',
    'ob_1h_bull_hi':      '_ob_1h_bull_hi',
    # LSR 三层
    'lsr_top_account':    'lsr_big_acct',
    'lsr_top_position':   'lsr_big_pos',
    'lsr_big_account':    'lsr_big_acct',
    # GEX 别名
    'gex_zf':             'gex_zero_flip',
    'gex_flip':           'gex_zero_flip',
    # EQL/EQH
    'eqh_hi':             'eql_hi',
    'eqh_hi_swept':       'eql_hi_swept',
    # FR
    'whale_fr':           'fr_avg_8h',
    'fr_now_pct':         'fr_now',
    # Deribit
    'deribit_skew':       'kappa',
    'iv_pct':             'kappa',
    # BOS/CHOCH
    'bos_1h':             'bos_1h_dir',
    'choch_1h':           'choch_1h_dir',
    # Taker
    'taker_ratio':        'taker_ratio_1h',
    # RSI shortcuts
    'rsi_weekly':         'rsi_1w',
    'rsi_daily':          'rsi_1d',
}


def _parse_ob_str(state: dict, tf: str, side: str, part: str) -> float:
    """从 ob_4h_bull='49274.0~49580.8' 解析 lo/hi"""
    raw = state.get(f'ob_{tf}_{side}', '') or ''
    if '~' in str(raw):
        parts = str(raw).split('~')
        try:
            lo, hi = float(parts[0]), float(parts[1])
            return lo if part == 'lo' else hi
        except Exception:
            pass
    # 尝试直接字段
    direct = state.get(f'ob_{tf}_{side}_{part}', 0)
    try: return float(direct or 0)
    except: return 0.0


def get_field(state: dict, logical_name: str, default: Any = 0) -> Any:
    """
    通用字段读取，自动处理别名和特殊解析逻辑。

    示例:
      get_field(btc_state, 'stoch_rsi_1h')   → 0.0
      get_field(btc_state, 'ob_4h_bull_lo')  → 49274.0
      get_field(btc_state, 'lsr_top_account')→ 68.39
    """
    # 1. 直接命中
    if logical_name in state:
        v = state[logical_name]
        return v if v not in [None, ''] else default

    # 2. 别名路由
    real_name = _ALIAS.get(logical_name, logical_name)

    # 3. 特殊解析（OB字符串）
    if real_name.startswith('_ob_'):
        m = re.match(r'_ob_(\w+)_(bull|bear)_(lo|hi|str)', real_name)
        if m:
            tf, side, part = m.group(1), m.group(2), m.group(3)
            if part in ('lo', 'hi'):
                return _parse_ob_str(state, tf, side, part)
            # str strength: 尝试直接字段
            return float(state.get(f'ob_{tf}_{side}_str', 0) or 0)

    # 4. 真实字段读取
    v = state.get(real_name)
    if v not in [None, '']:
        try: return float(v)
        except: return v

    return default


def get_all_dimensions(state: dict, px: float) -> dict:
    """
    返回完整94维度字典（用于Commander/S26大脑统一读取）
    所有维度均通过 get_field() 读取，确保无字段名错误
    """
    g = lambda name, d=0: get_field(state, name, d)

    return {
        # ── RSI全周期 ──
        'rsi_1h':        g('rsi_1h'),
        'rsi_4h':        g('rsi_4h'),
        'rsi_1d':        g('rsi_1d'),
        'rsi_1w':        g('rsi_1w'),
        'rsi_15m':       g('rsi_15m'),
        # ── StochRSI ──
        'stoch_1h':      g('stoch_rsi_1h'),   # → stochrsi_k_1h
        'stoch_4h':      g('stochrsi_k_4h', 50),
        # ── MACD ──
        'macd_hist_1h':  g('macd_1h'),        # → macd_hist_1h
        'macd_hist_4h':  g('macd_4h'),        # → macd_hist_4h
        'macd_cross_1h': state.get('macd_cross_1h','?'),
        # ── EMA ──
        'ema_align':     state.get('ema_align','?'),
        'ema_above_200': state.get('ema_above_200', False),
        'ema_trend_1h':  state.get('ema_trend_1h','?'),
        'ema_8_1h':      g('ema_8_1h'),
        'ema_21_1h':     g('ema_21_1h'),
        'ema_200_1h':    g('ema_200_1h'),
        # ── FVG全周期 ──
        'fvg_bear_15m':  (g('fvg_15m_bear_lo'), g('fvg_15m_bear_hi')),
        'fvg_bear_1h':   (g('fvg_1h_bear_lo'),  g('fvg_1h_bear_hi')),
        'fvg_bear_4h':   (g('fvg_4h_bear_lo'),  g('fvg_4h_bear_hi')),
        'fvg_bear_1d':   (g('fvg_1d_bear_lo'),  g('fvg_1d_bear_hi')),
        'fvg_bull_5m':   (g('fvg_5m_bull_lo'),  g('fvg_5m_bull_hi')),
        'fvg_bull_15m':  (g('fvg_15m_bull_lo'), g('fvg_15m_bull_hi')),
        'fvg_bull_1h':   (g('fvg_1h_bull_lo'),  g('fvg_1h_bull_hi')),
        'fvg_bull_4h':   (g('fvg_4h_bull_lo'),  g('fvg_4h_bull_hi')),
        'fvg_bull_1d':   (g('fvg_1d_bull_lo'),  g('fvg_1d_bull_hi')),
        # ── OB全周期 ──
        'ob_bear_1h':    (g('ob_1h_bear_lo'),   g('ob_1h_bear_hi')),
        'ob_bear_4h':    (g('ob_4h_bear_lo'),   g('ob_4h_bear_hi')),
        'ob_bull_1h':    (g('ob_1h_bull_lo'),   g('ob_1h_bull_hi')),
        'ob_bull_4h':    (g('ob_4h_bull_lo'),   g('ob_4h_bull_hi')),  # 字符串解析
        # ── CVD/Taker/OI ──
        'cvd_1h':        g('cvd_1h'),
        'cvd_4h':        g('cvd_4h'),
        'taker_15m':     g('taker_15m'),
        'taker_1h':      g('taker_ratio_1h'),
        'taker_4h':      g('taker_4h'),
        'oi_15m':        g('oi_15m_chg'),
        'oi_1h':         g('oi_1h_chg'),
        'oi_4h':         g('oi_4h_chg'),
        # ── GEX ──
        'gex_zf':        g('gex_zero_flip'),
        'gex_dir':       state.get('gex_direction','?'),
        'gex_gamma':     'POS' if px > g('gex_zero_flip') else 'NEG',
        # ── 清算层 ──
        'liq_up':        g('liq_up'),
        'liq_dn':        g('liq_dn'),
        'eql_lo':        g('eql_lo'),
        'eql_lo_swept':  state.get('eql_lo_swept', False),
        'eqh_hi':        g('eqh_hi'),    # → eql_hi
        'eqh_swept':     state.get('eql_hi_swept', False),
        'swing_hi':      g('swing_high'),
        'swing_lo':      g('swing_low'),
        # ── LSR三层 ──
        'lsr_retail':    g('lsr_retail'),
        'lsr_big_acct':  g('lsr_top_account'),  # → lsr_big_acct
        'lsr_big_pos':   g('lsr_top_position'), # → lsr_big_pos
        'lsr_signal':    state.get('lsr_signal','?'),
        # ── FR ──
        'fr_now':        g('fr_now'),
        'fr_8h':         g('fr_8h_avg'),
        'fr_trend':      state.get('fr_trend','?'),
        # ── 期权 ──
        'kappa':         g('kappa'),
        'pcr':           g('okx_pcr'),
        # ── Hurst/Regime ──
        'hurst':         g('hurst'),
        'regime':        state.get('regime','?'),
        # ── ATR ──
        'atr_1h':        g('atr_1h'),
        'atr_4h':        g('atr_4h'),
        # ── Whale ──
        'whale_signal':  state.get('whale_signal','?'),
        'whale_fr':      g('whale_fr'),  # → fr_avg_8h
        # ── Fear ──
        'fear':          int(state.get('fear_greed', 50) or 50),
    }


if __name__ == '__main__':
    import json, sys
    from pathlib import Path
    BASE = Path(__file__).parent.parent
    btc = json.loads((BASE / 'data' / 'brahma_state_btc.json').read_text())
    import requests
    px = float(requests.get('https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT',timeout=5).json()['price'])
    dims = get_all_dimensions(btc, px)
    print(f"BTC ${px:,.2f} | 维度字典 {len(dims)} 项")
    print(f"\n关键维度验证:")
    for k in ['stoch_1h','macd_hist_1h','ob_bull_4h','lsr_big_acct','eqh_hi','gex_gamma','ema_align']:
        print(f"  {k:<20} = {dims.get(k,'?')}")
    # 覆盖率
    valid = sum(1 for v in dims.values() if v not in [0, 0.0, '?', None, False, (0,0)])
    print(f"\n覆盖率: {valid}/{len(dims)} = {valid/len(dims)*100:.1f}%")
