#!/usr/bin/env python3
# ponytail: lsr_oi_engine 380行，独立计算引擎，功能内聚，拆分条件: 单引擎>3000行且有完整测试
"""
lsr_oi_engine.py — 多空比逆向 + OI方向 评分引擎
设计院 · 2026-06-07

六方辩论落地：今日ETH分析证明散户70%做多=反向信号，OI减少=虚假反弹
这两个维度缺失导致梵天系统在熊市反弹期间做多误判

核心逻辑：
  LSR（多空比）：散户极度拥挤 = 反向指标
  OI方向：OI减少+价格涨 = 空头回补（虚假），OI增加+价格涨 = 真实建仓

评分范围：-20 ~ +20
"""
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留


import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── 常量（达摩院校准） ────────────────────────────────────────
# LSR 阈值（实证：今日ETH 70.9%多头 = 空头收割信号）
LSR_EXTREME_LONG  = 70    # 极度多头拥挤（散户做多≥70%）→ 做多-15分，做空+15分
LSR_HIGH_LONG     = 65    # 偏多拥挤（≥65%）→ 做多-10分，做空+10分
LSR_EXTREME_SHORT = 30    # 极度空头拥挤（≤30%）→ 做多+15分，做空-15分
LSR_HIGH_SHORT    = 35    # 偏空拥挤（≤35%）→ 做多+10分，做空-10分
LSR_NEUTRAL_BAND  = (40, 60)  # 中性区，不加减分

# LSR Z-score升级（三院审核修复 2026-07-08）
# 回测铁证：Z>1.5时做多WR从63%降至41%，Z>2.0触发否决权
LSR_ZSCORE_EXTREME  = 2.0   # Z>2.0 极度拥挤：额外-10分（共-20分）
LSR_ZSCORE_HIGH     = 1.5   # Z>1.5 重度拥挤：额外-5分（共-15分）
OI_STRONG_INCREASE =  2.0   # OI增加≥2% → 真实建仓
OI_WEAK_INCREASE   =  0.5   # OI增加0.5~2% → 轻微建仓
OI_STRONG_DECREASE = -2.0   # OI减少≥2% → 强烈平仓（空头回补或多头离场）
OI_WEAK_DECREASE   = -0.5   # OI减少0.5~2% → 轻微平仓

# 最大得分上下限
MAX_BONUS = 20
MAX_PENALTY = -20


def lsr_score(long_pct: float, signal_dir: str) -> tuple:
    """
    多空比逆向评分
    
    Args:
        long_pct: 多头占比（%），如 70.9
        signal_dir: 'LONG' 或 'SHORT'
    
    Returns:
        (score: int, note: str)
    """
    score = 0
    note_parts = []

    is_long  = signal_dir == 'LONG'
    is_short = signal_dir == 'SHORT'
    short_pct = 100 - long_pct

    # 极度多头拥挤
    if long_pct >= LSR_EXTREME_LONG:
        if is_long:
            score -= 15
            note_parts.append(f'多头极度拥挤{long_pct:.0f}%→做多-15(散户追多主力出货)')
        elif is_short:
            score += 15
            note_parts.append(f'多头极度拥挤{long_pct:.0f}%→做空+15(散户成燃料)')

    # 偏多拥挤
    elif long_pct >= LSR_HIGH_LONG:
        if is_long:
            score -= 10
            note_parts.append(f'多头偏多{long_pct:.0f}%→做多-10')
        elif is_short:
            score += 10
            note_parts.append(f'多头偏多{long_pct:.0f}%→做空+10')

    # 极度空头拥挤（逼空）
    elif long_pct <= LSR_EXTREME_SHORT:
        if is_long:
            score += 15
            note_parts.append(f'空头极度拥挤{short_pct:.0f}%→做多+15(逼空弹药充足)')
        elif is_short:
            score -= 15
            note_parts.append(f'空头极度拥挤{short_pct:.0f}%→做空-15(空头过拥挤)')

    # 偏空拥挤
    elif long_pct <= LSR_HIGH_SHORT:
        if is_long:
            score += 10
            note_parts.append(f'空头偏多{short_pct:.0f}%→做多+10')
        elif is_short:
            score -= 10
            note_parts.append(f'空头偏多{short_pct:.0f}%→做空-10')

    # 中性区（40~60%）
    else:
        note_parts.append(f'LSR中性{long_pct:.0f}%/{short_pct:.0f}% ±0')

    note = ' | '.join(note_parts) if note_parts else f'LSR={long_pct:.0f}% ±0'
    return int(max(MAX_PENALTY, min(MAX_BONUS, score))), note


def oi_direction_score(oi_change_pct: float, oi_momentum: str, 
                       price_change_pct: float, signal_dir: str) -> tuple:
    """
    OI方向与价格变化交叉验证评分
    
    核心洞察（今日ETH实证）：
      OI减少 + 价格上涨 = 空头回补 → 反弹质量差，不可持续
      OI增加 + 价格上涨 = 真实多头建仓 → 反弹有支撑
      OI减少 + 价格下跌 = 多头止损离场 → 下跌有动能
      OI增加 + 价格下跌 = 新空头建仓 → 做空信号强

    Args:
        oi_change_pct: OI变化%（过去5H）
        oi_momentum: 'INCREASING' / 'DECREASING' / 'NEUTRAL'
        price_change_pct: 近4H价格变化%
        signal_dir: 'LONG' 或 'SHORT'

    Returns:
        (score: int, note: str)
    """
    score = 0
    note_parts = []

    price_up   = price_change_pct > 0.3
    price_down = price_change_pct < -0.3

    # 情景1：OI增加 + 价格涨 = 真实多头建仓
    if oi_change_pct >= OI_STRONG_INCREASE and price_up:
        if signal_dir == 'LONG':
            score += 12
            note_parts.append(f'OI增{oi_change_pct:+.1f}%+价涨→真实建仓→做多+12')
        else:
            score -= 8
            note_parts.append(f'OI增{oi_change_pct:+.1f}%+价涨→真实多头→做空-8')

    elif OI_WEAK_INCREASE <= oi_change_pct < OI_STRONG_INCREASE and price_up:
        if signal_dir == 'LONG':
            score += 6
            note_parts.append(f'OI轻增{oi_change_pct:+.1f}%+价涨→做多+6')
        else:
            score -= 4
            note_parts.append(f'OI轻增{oi_change_pct:+.1f}%+价涨→做空-4')

    # 情景2：OI减少 + 价格涨 = 空头回补（虚假反弹）
    elif oi_change_pct <= OI_STRONG_DECREASE and price_up:
        if signal_dir == 'LONG':
            score -= 12
            note_parts.append(f'OI减{oi_change_pct:+.1f}%+价涨→空头回补虚假反弹→做多-12')
        else:
            score += 6
            note_parts.append(f'OI减{oi_change_pct:+.1f}%+价涨→回补完毕将转跌→做空+6')

    elif OI_STRONG_DECREASE < oi_change_pct <= OI_WEAK_DECREASE and price_up:
        if signal_dir == 'LONG':
            score -= 6
            note_parts.append(f'OI轻减{oi_change_pct:+.1f}%+价涨→做多-6')
        else:
            score += 3
            note_parts.append(f'OI轻减{oi_change_pct:+.1f}%+价涨→做空+3')

    # 情景3：OI增加 + 价格跌 = 新空头建仓（做空强信号）
    elif oi_change_pct >= OI_STRONG_INCREASE and price_down:
        if signal_dir == 'SHORT':
            score += 12
            note_parts.append(f'OI增{oi_change_pct:+.1f}%+价跌→新空仓建立→做空+12')
        else:
            score -= 8
            note_parts.append(f'OI增{oi_change_pct:+.1f}%+价跌→空头主导→做多-8')

    # 情景4：OI减少 + 价格跌 = 多头止损（做空延续）
    elif oi_change_pct <= OI_STRONG_DECREASE and price_down:
        if signal_dir == 'SHORT':
            score += 5
            note_parts.append(f'OI减{oi_change_pct:+.1f}%+价跌→多头踩踏→做空+5')
        else:
            score -= 5
            note_parts.append(f'OI减{oi_change_pct:+.1f}%+价跌→多头被迫离场→做多-5')

    else:
        note_parts.append(f'OI{oi_change_pct:+.1f}% 价{price_change_pct:+.1f}% 无明确方向 ±0')

    note = ' | '.join(note_parts) if note_parts else f'OI={oi_change_pct:+.1f}% ±0'
    return int(max(MAX_PENALTY, min(MAX_BONUS, score))), note


def lsr_oi_score(symbol: str, signal_dir: str, 
                 long_pct: float = None,
                 oi_change_pct: float = None,
                 oi_momentum: str = None,
                 price_change_pct: float = None) -> dict:
    """
    联合评分入口 — 供brahma_brain.py调用
    
    优先使用传入参数（已从market_state拉取），
    fallback到实时API拉取。
    
    Returns:
        {
          'score': int,         # -20 ~ +20
          'lsr_score': int,
          'oi_score': int,
          'lsr_pct': float,
          'oi_change_pct': float,
          'note': str,
          'breakdown': dict
        }
    """
    try:
        # ── 数据获取 fallback ──────────────────────────────
        if long_pct is None:
            try:
                from data_cache import get_long_short_ratio
                long_pct = get_long_short_ratio(symbol)
            except Exception:
                long_pct = 50.0

        if oi_change_pct is None or oi_momentum is None:
            try:
                from data_cache import get_open_interest
                oi_data = get_open_interest(symbol)
                oi_change_pct = oi_data.get('oi_change_pct', 0.0)
                oi_momentum   = oi_data.get('oi_momentum', 'NEUTRAL')
            except Exception:
                oi_change_pct = 0.0
                oi_momentum   = 'NEUTRAL'

        if price_change_pct is None:
            # 估算：用4H涨跌幅
            try:
                from data_cache import get_klines
                k4h = get_klines(symbol, '4h', limit=2)
                if k4h and len(k4h) >= 2:
                    prev_c = float(k4h[-2][4]); cur_c = float(k4h[-1][4])
                    price_change_pct = (cur_c - prev_c) / prev_c * 100
                else:
                    price_change_pct = 0.0
            except Exception:
                price_change_pct = 0.0

        # ── 计算两个子分 ───────────────────────────────────
        s_lsr, note_lsr = lsr_score(long_pct, signal_dir)
        s_oi,  note_oi  = oi_direction_score(
            oi_change_pct, oi_momentum, price_change_pct, signal_dir
        )

        # ── [P0修复 2026-07-24 设计院] TRADFI资产OI解读例外规则 ──────────────
        # 问题：OI减少+价涨对普通加密币=空头回补虚假反弹(-12分)
        # 但对SNDK/MU等低流动性美股代币：OI减=主力清除做空对手盘，价涨=主力控盘拉升
        # 适用条件：TRADFI_STOCK白名单 且 OI减少>5% 且 价格上涨
        _TRADFI_SYMS_LSR = {
            'SNDKUSDT','MUUSDT','NVDAUSDT','TSLAUSDT','DRAMUSDT','TSMUSDT',
            'MSTRBUSDT','COINBUSDT','METABUSDT','MSFTBUSDT','GOOGLBUSDT',
            'HOODBUSDT','PLTRBUSDT','SPYBUSDT','QQQBUSDT','IWMUSDT',
            'SKHYUSDT','SKHYNIXUSDT','KORUUSDT','SAMSUNGUSDT','ERAUSDT',
        }
        if symbol.upper() in _TRADFI_SYMS_LSR and oi_change_pct is not None:
            if oi_change_pct <= -5.0 and (price_change_pct or 0) > 0 and signal_dir == 'LONG':
                _orig_oi = s_oi
                s_oi = 0
                note_oi = (f'[TRADFI例外] OI减{oi_change_pct:.1f}%+价涨→主力控盘宣泄'
                           f'，中性化(原{_orig_oi:+.0f}→0)')
            elif oi_change_pct <= -5.0 and (price_change_pct or 0) > 0 and signal_dir == 'SHORT':
                s_oi = max(s_oi, -3)
                note_oi = f'[TRADFI例外] 主力拉升中做空需谨慎(限-3)'

        # ── LSR Z-score升级（三院审核修复 2026-07-08）──────────────
        # 回测铁证：Z>1.5时做多WR从63%→41%，Z>2.0触发额外-10否决权
        try:
            import math as _m, requests as _rq
            _lr_resp = _rq.get(
                'https://fapi.binance.com/futures/data/globalLongShortAccountRatio',
                params={'symbol': symbol, 'period': '1h', 'limit': 48}, timeout=4
            )
            _lr = _lr_resp.json() if _lr_resp.status_code == 200 else []
            _hist = [float(x.get('longAccount', x.get('longAccountRatio', 0.5)))*100 for x in _lr] if isinstance(_lr, list) else []
            if len(_hist) >= 8:
                _mean = sum(_hist)/len(_hist)
                _std  = _m.sqrt(sum((x-_mean)**2 for x in _hist)/len(_hist))
                _z    = (long_pct - _mean) / _std if _std > 0 else 0
                if signal_dir == 'LONG':
                    if _z >= LSR_ZSCORE_EXTREME:
                        s_lsr -= 10
                        note_lsr += f' [Z={_z:.2f}极度拥挤-10]'
                    elif _z >= LSR_ZSCORE_HIGH:
                        s_lsr -= 5
                        note_lsr += f' [Z={_z:.2f}重度拥挤-5]'
                elif signal_dir == 'SHORT' and _z >= LSR_ZSCORE_HIGH:
                    s_lsr += 5
                    note_lsr += f' [Z={_z:.2f}空头燃料+5]'
        except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
        # ───────────────────────────────────────────────────────────

        # [V2.0 2026-09-20 苏摩111] LSR多周期（4H+15M）
        try:
            import requests as _rq_lsr
            # 4H LSR趋势
            _lr_4h_resp = _rq_lsr.get(
                'https://fapi.binance.com/futures/data/globalLongShortAccountRatio',
                params={'symbol': symbol, 'period': '4h', 'limit': 2}, timeout=4
            )
            _lr_4h = _lr_4h_resp.json() if _lr_4h_resp.status_code == 200 else []
            if isinstance(_lr_4h, list) and len(_lr_4h) >= 2:
                _lsr_4h_prev = float(_lr_4h[0].get('longAccount', 0.5))
                _lsr_4h_cur = float(_lr_4h[1].get('longAccount', 0.5))
                _lsr_4h_delta = (_lsr_4h_cur - _lsr_4h_prev) * 100
                if abs(_lsr_4h_delta) > 3:
                    if signal_dir == 'LONG' and _lsr_4h_delta > 3:
                        s_lsr += 2; note_lsr += f' [4H LSR+{_lsr_4h_delta:.1f}%多增+2]'
                    elif signal_dir == 'SHORT' and _lsr_4h_delta < -3:
                        s_lsr += 2; note_lsr += f' [4H LSR{_lsr_4h_delta:.1f}%空增+2]'
            # 15M LSR快照
            _lr_15m_resp = _rq_lsr.get(
                'https://fapi.binance.com/futures/data/globalLongShortAccountRatio',
                params={'symbol': symbol, 'period': '15m', 'limit': 2}, timeout=4
            )
            _lr_15m = _lr_15m_resp.json() if _lr_15m_resp.status_code == 200 else []
            if isinstance(_lr_15m, list) and _lr_15m:
                _lsr_15m = float(_lr_15m[0].get('longAccount', 0.5)) * 100
                note_lsr += f' [15M LSR={_lsr_15m:.1f}%]'
        except Exception as _e_320:
            print(f'[WARN] {__name__}: {_e_320}', file=sys.stderr)


        # ── P1-L: Top Trader大户持仓比背离（2026-07-20 苏摩111批准）──
        # [V2.0 2026-09-20 苏摩111] 多周期OI趋势（1D+4H）
        _oi_1d_pct = 0.0
        try:
            import requests as _rq_oi
            _oi_1d_resp = _rq_oi.get(
                'https://fapi.binance.com/futures/data/openInterestHist',
                params={'symbol': symbol, 'period': '1d', 'limit': 2}, timeout=4
            )
            _oi_1d = _oi_1d_resp.json() if _oi_1d_resp.status_code == 200 else []
            if isinstance(_oi_1d, list) and _oi_1d and len(_oi_1d) >= 2:
                _prev_oi = float(_oi_1d[0].get('sumOpenInterest', 0))
                _cur_oi = float(_oi_1d[1].get('sumOpenInterest', 0))
                if _prev_oi > 0:
                    _oi_1d_pct = (_cur_oi - _prev_oi) / _prev_oi * 100
            if abs(_oi_1d_pct) > 2:
                if signal_dir == 'LONG' and _oi_1d_pct > 2:
                    s_oi += 3; note_oi += f' [1D OI+{_oi_1d_pct:.1f}%多加仓+3]'
                elif signal_dir == 'SHORT' and _oi_1d_pct < -2:
                    s_oi += 3; note_oi += f' [1D OI{_oi_1d_pct:.1f}%空加仓+3]'
                elif signal_dir == 'LONG' and _oi_1d_pct < -2:
                    s_oi -= 3; note_oi += f' [1D OI{_oi_1d_pct:.1f}%多撤退-3]'
                elif signal_dir == 'SHORT' and _oi_1d_pct > 2:
                    s_oi -= 3; note_oi += f' [1D OI+{_oi_1d_pct:.1f}%空撤退-3]'
        except Exception as _e_347:
            print(f'[WARN] {__name__}: {_e_347}', file=sys.stderr)

        # 价值：大户vs散户背离 = 最经典逆向信号（clawby-quant S04核心策略）
        _top_trader_bonus = 0
        _top_note = ''
        try:
            import requests as _rq_tt
            _tt_resp = _rq_tt.get(
                'https://fapi.binance.com/futures/data/topLongShortPositionRatio',
                params={'symbol': symbol, 'period': '5m', 'limit': 1},
                timeout=3
            )
            _tt_data = _tt_resp.json() if _tt_resp.status_code == 200 else []
            if _tt_data and isinstance(_tt_data, list) and len(_tt_data) > 0:
                _top_long = float(_tt_data[0].get('longAccount', 0.5)) * 100
                _divergence = _top_long - long_pct  # 大户long% - 散户long%
                if abs(_divergence) >= 10:
                    if signal_dir == 'SHORT' and _divergence < -10:
                        _top_trader_bonus = min(8, int(abs(_divergence) / 5) * 2)
                        _top_note = f'大户空头领先{abs(_divergence):.0f}%→SHORT+{_top_trader_bonus}'
                    elif signal_dir == 'SHORT' and _divergence > 10:
                        _top_trader_bonus = -4
                        _top_note = f'大户多头领先{_divergence:.0f}%→SHORT-4'
                    elif signal_dir == 'LONG' and _divergence > 10:
                        _top_trader_bonus = min(8, int(_divergence / 5) * 2)
                        _top_note = f'大户多头领先{_divergence:.0f}%→LONG+{_top_trader_bonus}'
                    elif signal_dir == 'LONG' and _divergence < -10:
                        _top_trader_bonus = -4
                        _top_note = f'大户空头领先{abs(_divergence):.0f}%→LONG-4'
        except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
        s_lsr += _top_trader_bonus
        # 总分（两个维度加总，上下限±20）
        total = int(max(MAX_PENALTY, min(MAX_BONUS, s_lsr + s_oi)))

        return {
            'score':              total,
            'lsr_score':          s_lsr,
            'oi_score':           s_oi,
            'lsr_pct':            round(long_pct, 1),
            'oi_change_pct':      round(oi_change_pct, 2),
            'oi_momentum':        oi_momentum,
            'price_chg_4h':       round(price_change_pct, 2),
            'top_trader_bonus':   _top_trader_bonus,
            'top_trader_note':    _top_note,
            'note': f'LSR[{note_lsr}] OI[{note_oi}]' + (f' TT[{_top_note}]' if _top_note else ''),
            'breakdown': {
                'lsr':        note_lsr,
                'oi':         note_oi,
                'top_trader': _top_note,
            }
        }

    except Exception as e:
        return {
            'score': 0, 'lsr_score': 0, 'oi_score': 0,
            'lsr_pct': 50.0, 'oi_change_pct': 0.0, 'oi_momentum': 'NEUTRAL',
            'price_chg_4h': 0.0, 'note': f'lsr_oi_engine error: {e}',
            'breakdown': {}
        }


# ── 单元测试 ──────────────────────────────────────────────

# [P1 2026-11-27 苏摩111] 刀8: LSR持续时间评分
# 根因: 单点LSR只看「当前时刻」，连续2H高位>68%=更危险的极拥挤信号未被识别
def lsr_duration_score(sym: str, signal_dir: str, fapi_base: str = 'https://fapi.binance.com') -> tuple:
    """
    检查LSR连续高位/低位持续时间，生成额外评分
    Returns: (score: int, note: str)
    """
    try:
        import urllib.request, json as _json_lsr
        _sym = sym.upper().replace('USDT', '') + 'USDT'
        _url = f'{fapi_base}/futures/data/globalLongShortAccountRatio?symbol={_sym}&period=15m&limit=16'
        _req = urllib.request.urlopen(_url, timeout=5)
        _data = _json_lsr.loads(_req.read())
        if not _data or len(_data) < 4:
            return 0, 'LSR时序数据不足'
        long_pcts = [float(d['longAccount']) * 100 for d in _data]
        HIGH_THR, LOW_THR = 68.0, 32.0
        cur_lsr = long_pcts[-1]
        # 连续高位模块数（正时序）
        _h = 0
        for lp in reversed(long_pcts):
            if lp >= HIGH_THR: _h += 1
            else: break
        # 连续低位模块数
        _l = 0
        for lp in reversed(long_pcts):
            if lp <= LOW_THR: _l += 1
            else: break
        h_dur, l_dur = _h * 0.25, _l * 0.25  # 每格15M=0.25H
        score, note = 0, ''
        if signal_dir == 'LONG':
            if _h >= 8:   score = -6; note = f'LSR高位持续{h_dur:.1f}H({cur_lsr:.0f}%) 连续极拥挤做多-6'
            elif _h >= 4: score = -3; note = f'LSR高位持续{h_dur:.1f}H({cur_lsr:.0f}%) 拥挤警告-3'
            elif _l >= 4: score = +4; note = f'LSR低位持续{l_dur:.1f}H({cur_lsr:.0f}%) 空头拥挤+多单机会+4'
        elif signal_dir == 'SHORT':
            if _h >= 8:   score = +6; note = f'LSR高位持续{h_dur:.1f}H({cur_lsr:.0f}%) 超拥挤做空+6'
            elif _h >= 4: score = +3; note = f'LSR高位持续{h_dur:.1f}H({cur_lsr:.0f}%) 持续拥挤做空+3'
        if not note:
            note = f'LSR持续: 高{h_dur:.1f}H 低{l_dur:.1f}H 当前{cur_lsr:.0f}% 无加分'
        return int(score), note
    except Exception as _e:
        return 0, f'LSR时序失败({str(_e)[:40]})'


if __name__ == '__main__':
    print("=== lsr_oi_engine 单元测试 ===\n")

    cases = [
        # (long_pct, oi_change_pct, oi_momentum, price_change_4h, direction, 预期)
        (70.9, -1.0, 'DECREASING', +2.0, 'SHORT', '今日ETH场景：空头做空应+15~20'),
        (70.9, -1.0, 'DECREASING', +2.0, 'LONG',  '今日ETH场景：做多应-15~-20'),
        (28.0,  3.0, 'INCREASING', +3.0, 'LONG',  '极度空头+OI增：做多应+25'),
        (55.0,  0.2, 'NEUTRAL',    +0.1, 'SHORT', '中性场景：接近0'),
        (66.0, -2.5, 'DECREASING', +1.5, 'SHORT', '偏多+OI减+价涨：做空应+10~15'),
    ]

    for long_pct, oi_chg, oi_mom, p_chg, direction, expected in cases:
        s_lsr, n_lsr = lsr_score(long_pct, direction)
        s_oi,  n_oi  = oi_direction_score(oi_chg, oi_mom, p_chg, direction)
        total = s_lsr + s_oi
        print(f"[{direction}] LSR={long_pct}% OI{oi_chg:+.1f}% 价{p_chg:+.1f}%")
        print(f"  LSR分={s_lsr:+d}: {n_lsr}")
        print(f"  OI分={s_oi:+d}:  {n_oi}")
        print(f"  总分={total:+d}  预期：{expected}")
        print()
