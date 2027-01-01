"""
brahma_conductor.py — 统一维度调度器 · SCOUT框架
[梵天设计院 2026-12-24 苏摩111]

架构:
  Structure  → 结构性价位（EQL/OB/止损墙）
  Context    → 市场状态（RANGING/TRENDING/EXTREME_FEAR/BEFORE_PUMP/BEFORE_DUMP）
  Order      → 订单流意图（主力行为解读）
  Uwait      → 等待触发区（禁止在噪声区操作）
  Trigger    → 确认条件（到了才入场）

核心价值:
  旧: 信号=f(实时数据) → 每小时变 → 苏摩困惑
  新: 信号=结构节点+确认条件 → 节点不变 → 苏摩信任

五种市场状态:
  RANGING      ZF±1.5%内 + Taker波动<0.3     → 禁止操作
  TRENDING     Hurst>0.65 + 连续3H单向        → 跟趋势
  EXTREME_FEAR fear≤10 + RSI1W≤25            → 只做多
  BEFORE_PUMP  SWS≥2 + LSR下降 + OI净增      → LONG布局
  BEFORE_DUMP  LSR>78% + Taker<0.80持续2H   → SHORT预警
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))

try:
    from brahma_vip_ssot import read_ssot
except ImportError:
    read_ssot = None


# ── 市场状态识别 ─────────────────────────────────────────────────────────────

def _market_state(sym: str, s: dict) -> str:
    """五种市场状态识别 · 优先级从高到低"""
    px      = float(s.get('price', 0) or 0)
    zf      = float(s.get('zero_flip', 0) or 0)
    hurst   = float(s.get('hurst', 0) or 0)
    fear    = int(s.get('fear_greed', 50) or 50)
    rsi_1w  = float(s.get('rsi_1w', 50) or 50)
    sws     = int(s.get('taker_sws_score', 0) or 0)
    lsr     = float(s.get('lsr_top_account', 0) or 0)
    tk_3h   = float(s.get('taker_3h_avg', 1.0) or 1.0)
    tk_1h   = float(s.get('taker_1h', 1.0) or 1.0)
    oi_1h   = float(s.get('oi_1h_chg', 0) or 0)
    crash   = bool(s.get('crash_warning', False))

    # P0: 极恐物理底部 → 禁止做空，只做多
    if fear <= 10 and rsi_1w <= 25:
        return 'EXTREME_FEAR'

    # P1: 崩跌前兆（P1-G触发）
    if crash or (lsr >= 78 and tk_3h < 0.80):
        return 'BEFORE_DUMP'

    # P2: 拉升前兆（SWS+LSR下降+OI净增）
    lsr_falling = lsr <= 73  # 从高位下降中
    oi_building = oi_1h > 0.03
    if sws >= 2 and lsr_falling and oi_building and tk_1h > 1.05:
        return 'BEFORE_PUMP'

    # P3: 趋势延续
    if hurst >= 0.65:
        return 'TRENDING'

    # P4: ZF震荡区 → 禁止操作
    if zf > 0 and px > 0:
        zf_dist = abs(px - zf) / zf * 100
        if zf_dist <= 1.5:
            return 'RANGING'

    return 'NEUTRAL'


# ── 主力意图解读 ─────────────────────────────────────────────────────────────

def _order_flow_intent(s: dict) -> dict:
    """基于CVD×OI×LSR推断主力行为意图"""
    cvd_1h = float(s.get('cvd_1h', 0) or 0)
    cvd_4h = float(s.get('cvd_4h', 0) or 0)
    lsr    = float(s.get('lsr_top_account', 0) or 0)
    oi_1h  = float(s.get('oi_1h_chg', 0) or 0)
    tk_1h  = float(s.get('taker_1h', 1.0) or 1.0)
    sws    = int(s.get('taker_sws_score', 0) or 0)

    # CVD双背离
    cvd_div = cvd_1h * cvd_4h < 0 and abs(cvd_1h) > 150 and abs(cvd_4h) > 300
    if cvd_div:
        if cvd_1h > 0 and cvd_4h < 0:
            intent = '拉高出货'
            detail = f'1H买{cvd_1h:+.0f}+4H卖{cvd_4h:+.0f}=主力减仓拉升引散户'
        else:
            intent = '打压吸筹'
            detail = f'1H卖{cvd_1h:+.0f}+4H买{cvd_4h:+.0f}=主力吸筹掩护出货'
    elif oi_1h > 0.1 and tk_1h > 1.1:
        intent = '真实建仓'; detail = f'OI+{oi_1h:.2f}%+Taker{tk_1h:.2f}=主力主动买入'
    elif oi_1h > 0.1 and tk_1h < 0.9:
        intent = '真实做空'; detail = f'OI+{oi_1h:.2f}%+Taker{tk_1h:.2f}=空头主动建仓'
    elif oi_1h < -0.1 and tk_1h < 0.9:
        intent = '轧空反弹'; detail = f'OI{oi_1h:.2f}%+Taker{tk_1h:.2f}=空头止损推价'
    elif sws >= 2:
        intent = 'SWS吸筹'; detail = f'SWS={sws}三段式吸筹进行中'
    elif abs(lsr - 72) < 3 and abs(tk_1h - 1.0) < 0.1:
        intent = '等待观望'; detail = '大户中性，等待方向确认'
    else:
        intent = '中性震荡'; detail = '无明显主力意图'

    return {'intent': intent, 'detail': detail}


# ── 触发清单生成 ─────────────────────────────────────────────────────────────

def _trigger_list(sym: str, s: dict, state: str) -> list:
    """基于结构性价位生成触发清单（不跟随实时噪声）"""
    px   = float(s.get('price', 0) or 0)
    eql  = float(s.get('eql_lo', 0) or 0)
    eqh  = float(s.get('eqh_hi', 0) or 0)
    ob4h_lo = float(s.get('ob_4h_bull_lo', 0) or 0)
    ob4h_hi = float(s.get('ob_4h_bull_hi', 0) or 0)
    atr  = float(s.get('atr_1h', 400 if sym=='BTC' else 30) or 400)
    tp1  = float(s.get('tp1', 0) or 0)
    sig  = s.get('signal_dir', '')
    fmt  = ',.0f' if sym == 'BTC' else ',.2f'

    triggers = []

    # 触发A：EQL被扫→反手LONG（最高优先）
    if eql > 0 and not s.get('eql_swept', False):
        eql_dist = (px - eql) / px * 100
        if 0 < eql_dist < 6:  # EQL在下方6%内才列出
            sl_a = round(eql - atr * 2.5, 1)
            # [P1 RR重算 2026-12-25 苏摩111] 用SSOT实时TP，非旧值
            _tp_ssot_a = float(s.get('tp1', 0) or tp1)
            _tp_use_a = _tp_ssot_a if _tp_ssot_a > eql else tp1
            rr_a = round(abs(_tp_use_a - eql) / abs(eql - sl_a), 2) if _tp_use_a > eql and abs(eql-sl_a) > 0 else 0
            triggers.append({
                'priority': 'A',
                'label': f'EQL${eql:{fmt}}被扫→LONG',
                'entry': f'${eql:{fmt}}~${eql+atr*0.3:{fmt}}',
                'sl': f'${sl_a:{fmt}}',
                'tp': f'${tp1:{fmt}}',
                'rr': rr_a,
                'confirm': '15M阳包 + Taker反弹>1.1',
                'dist_pct': eql_dist,
            })

    # 触发B：止损墙轧空→SHORT
    liq_up = float(s.get('liq_up_1', 0) or 0)
    if liq_up > px:
        liq_dist = (liq_up - px) / px * 100
        if 0 < liq_dist < 5:
            sl_b = round(liq_up * 1.025, 1)
            tp_b = round(px * 0.97, 1)
            rr_b = round(abs(px - tp_b) / abs(sl_b - liq_up), 2) if abs(sl_b-liq_up) > 0 else 0
            triggers.append({
                'priority': 'B',
                'label': f'止损墙${liq_up:{fmt}}轧空→SHORT',
                'entry': f'${liq_up:{fmt}}~${liq_up*1.005:{fmt}}',
                'sl': f'${sl_b:{fmt}}',
                'tp': f'${tp_b:{fmt}}',
                'rr': rr_b,
                'confirm': 'Taker<0.9 + OI净减 + 15M阴包',
                'dist_pct': liq_dist,
            })

    # 触发C：4H Bull OB支撑→LONG（state=EXTREME_FEAR时）
    if state == 'EXTREME_FEAR' and ob4h_lo > 0 and ob4h_lo < px:
        ob_dist = (px - ob4h_lo) / px * 100
        if ob_dist < 4:
            triggers.append({
                'priority': 'C',
                'label': f'4H Bull OB${ob4h_lo:{fmt}}支撑→LONG',
                'entry': f'${ob4h_lo:{fmt}}~${ob4h_hi:{fmt}}',
                'sl': f'${ob4h_lo*0.985:{fmt}}',
                'tp': f'${tp1:{fmt}}',
                # [P1 RR重算] SSOT TP计算真实RR
                '_tp_c': float(s.get('tp1', tp1) or tp1),
                'rr': round(abs(float(s.get('tp1',tp1) or tp1)-ob4h_lo)/abs(ob4h_lo-(ob4h_lo*0.985)), 2) if ob4h_lo > 0 else 0,
                'confirm': 'Taker>1.0 + OI净增',
                'dist_pct': ob_dist,
            })

    return triggers


# ── 禁止操作区计算 ───────────────────────────────────────────────────────────

def _no_trade_zone(s: dict) -> dict:
    """ZF震荡禁止操作区"""
    zf  = float(s.get('zero_flip', 0) or 0)
    atr = float(s.get('atr_1h', 400) or 400)
    if zf <= 0:
        return {}
    return {
        'lo': round(zf * 0.985, 1),
        'hi': round(zf * 1.015, 1),
        'reason': f'ZF=${zf:,.0f}附近做市商主导，Taker波动=噪声',
    }


# ── 主接口 ────────────────────────────────────────────────────────────────────

def assess(sym: str, ssot: dict = None) -> dict:
    """
    统一维度调度器主接口
    返回: state/intent/triggers/no_trade_zone/war_map
    """
    if ssot is None and read_ssot:
        ssot = read_ssot(sym)
    if not ssot:
        return {'error': 'SSOT不可用'}

    state  = _market_state(sym, ssot)
    intent = _order_flow_intent(ssot)
    triggers = _trigger_list(sym, ssot, state)
    ntz    = _no_trade_zone(ssot)

    px   = float(ssot.get('price', 0) or 0)
    zf   = float(ssot.get('zero_flip', 0) or 0)
    fear = int(ssot.get('fear_greed', 50) or 50)
    rsi  = float(ssot.get('rsi_1w', 50) or 50)
    hurst= float(ssot.get('hurst', 0.5) or 0.5)
    regime = ssot.get('regime', 'UNKNOWN')
    eql  = float(ssot.get('eql_lo', 0) or 0)
    liq_up = float(ssot.get('liq_up_1', 0) or 0)
    fmt  = ',.0f' if sym == 'BTC' else ',.2f'

    # 置信度评分
    conf = 0
    if state == 'EXTREME_FEAR':   conf = 85
    elif state == 'BEFORE_PUMP':  conf = 80
    elif state == 'BEFORE_DUMP':  conf = 75
    elif state == 'TRENDING':     conf = 65
    elif state == 'RANGING':      conf = 10  # 震荡区不可信
    else:                         conf = 40

    # [P0-PREDICT覆盖层 2027-01-01 苏摩111 体制废除宪法]
    # 体制已废除 action由P0-PREDICT 5维预判信号决定 体制只影响SL倍数
    _p0_up = 0; _p0_dn = 0
    _gex_zf = float(ssot.get('gex_zero_flip', zf) or zf)
    _cvd    = float(ssot.get('cvd_1h', 0) or 0)
    _tk     = float(ssot.get('taker_ratio_1h', 1) or 1)
    _stoch  = float(ssot.get('stochrsi_k_1h', 50) or 50)
    _eql_sw = ssot.get('eql_lo_swept', False)
    _eql_lo = float(ssot.get('eql_lo', 0) or 0)
    _eqh_hi = float(ssot.get('eql_hi', 0) or 0)
    _eqh_sw = ssot.get('eql_hi_swept', False)
    _kappa  = float(ssot.get('kappa', 0) or 0)
    if _gex_zf > 0:
        _d = (px - _gex_zf) / px * 100
        if _d > 0.3:    _p0_up += 1
        elif _d < -0.3: _p0_dn += 1
    if _cvd > 500 and _tk > 1.05:   _p0_up += 1
    elif _cvd < -300 or _tk < 0.90: _p0_dn += 1
    if _stoch < 8:    _p0_up += 1
    elif _stoch > 92: _p0_dn += 1
    if _eql_sw: _p0_up += 1
    elif _eql_lo and px > 0 and abs(px - _eql_lo) / px < 0.02: _p0_dn += 1
    if not _eqh_sw and _eqh_hi and px > 0 and (_eqh_hi - px) / px < 0.04: _p0_dn += 1
    if _kappa > 0.05:    _p0_dn += 1
    elif _kappa < -0.03: _p0_up += 1
    if _p0_up >= 3 and _p0_up > _p0_dn:
        action = 'LONG_READY'
        action_reason = f'P0-PREDICT UP={_p0_up}/5 预判做多（体制不参与方向）'
    elif _p0_dn >= 3 and _p0_dn > _p0_up:
        action = 'SHORT_READY'
        action_reason = f'P0-PREDICT DN={_p0_dn}/5 预判做空（体制不参与方向）'
    elif state == 'RANGING':
        action = 'WAIT'
        action_reason = f'P0平票(UP={_p0_up} DN={_p0_dn}) + ZF震荡区'
    else:
        action = 'WAIT'
        action_reason = f'P0信号不足3/5(UP={_p0_up} DN={_p0_dn}) 等分化'
    return {
        'sym': sym,
        'ts': time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime()),
        'price': px,
        'state': state,
        'action': action,
        'action_reason': action_reason,
        'confidence': conf,
        'intent': intent,
        'triggers': triggers,
        'no_trade_zone': ntz,
        'war_map': {
            'regime': regime,
            'hurst': hurst,
            'fear': fear,
            'rsi_1w': rsi,
            'eql': eql,
            'liq_up': liq_up,
            'zf': zf,
        }
    }


def print_war_calendar(result: dict):
    """战场日历格式化输出（S26三层叙事）"""
    sym = result['sym']
    px  = result['price']
    fmt = ',.0f' if sym == 'BTC' else ',.2f'
    wm  = result['war_map']
    ntz = result['no_trade_zone']
    t   = result['triggers']

    print(f"\n╔{'═'*52}╗")
    print(f"║  梵天战场日历 · {sym} · {result['ts'][:10]}  ║")
    print(f"╚{'═'*52}╝")

    print(f"\n【第一层：战场地图（今日不变）】")
    print(f"  中线: {wm['regime']} Hurst={wm['hurst']:.3f}")
    print(f"  物理{'底部✅' if wm['fear']<=20 else '中性'}: fear={wm['fear']} RSI1W={wm['rsi_1w']:.0f}")
    if wm['liq_up']:
        print(f"  上方猎杀: ${wm['liq_up']:{fmt}}（止损墙，轧空目标）")
    if wm['eql']:
        print(f"  下方猎杀: ${wm['eql']:{fmt}} EQL（流动性，主力目标）")
    if ntz:
        print(f"  今日禁区: ${ntz['lo']:{fmt}}~${ntz['hi']:{fmt}}（ZF震荡区，不操作）")

    print(f"\n【第二层：主力意图】")
    print(f"  市场状态: {result['state']}")
    print(f"  主力行为: {result['intent']['intent']}")
    print(f"  行为细节: {result['intent']['detail']}")
    print(f"  置信度: {result['confidence']}%")

    print(f"\n【第三层：触发清单】")
    if not t:
        print(f"  ⏳ 当前无触发条件，等待价格进入关键区位")
    for tr in t:
        # [P1-RR② 2026-12-25 苏摩111] RR<1.5不输出可执行触发
        if tr.get('rr', 0) > 0 and tr['rr'] < 1.5:
            print(f"  ⏳ 触发{tr['priority']}（距{tr['dist_pct']:.1f}%）: {tr['label']}")
            print(f"     RR={tr['rr']:.2f}<1.5铁律 → 结构尚不成熟，等待更优入场点")
            continue
        print(f"  🎯 触发{tr['priority']}（距{tr['dist_pct']:.1f}%）: {tr['label']}")
        print(f"     entry {tr['entry']} SL {tr['sl']} TP {tr['tp']} RR={tr['rr']}")
        print(f"     确认: {tr['confirm']}")

    print(f"\n  当前建议: {result['action']} → {result['action_reason']}")

    # [双时框架 2026-12-25 苏摩111] 短期信号 vs 中期七维方向
    try:
        import sys as _sys_dtf; _sys_dtf.path.insert(0, str(Path(__file__).parent))
        from brahma_vip_ssot import read_ssot as _rss_dtf
        _s = _rss_dtf(sym)
        _sig  = _s.get('signal_dir','?')
        _ei   = int(_s.get('ei_score',0) or 0)
        _ei_ov= _s.get('ei_overall','')
        _dv   = float(_s.get('deribit_skew',0) or 0)
        _elo  = float(_s.get('entry_lo',0) or 0)
        _tp   = float(_s.get('tp1',0) or 0)
        _rr   = float(_s.get('rr',0) or 0)
        fmt   = ',.0f' if 'BTC' in sym.upper() else ',.2f'
        print(f"\n  ══ 双时框架 ══")
        if _ei >= 4 and _sig == 'SHORT':
            print(f"  ⚡ 短空中多分歧:")
            print(f"  短期(1~4H): SHORT 等${_elo:{fmt}}反弹触发 → TP=${_tp:{fmt}} RR={_rr:.1f}")
            print(f"  中期(4H~1D): 七维{_ei_ov}(score={_ei}) Deribit={_dv:+.1f}%")
            print(f"  → 先做短空(2%NAV) 获利后等触发C LONG")
        elif _ei <= -4 and _sig == 'SHORT':
            print(f"  ✅ 双向共振做空: 七维{_ei_ov}(score={_ei}) + SSOT SHORT → 满仓")
        elif _ei >= 4 and _sig == 'LONG':
            print(f"  ✅ 双向共振做多: 七维{_ei_ov}(score={_ei}) + SSOT LONG → 满仓")
        else:
            print(f"  ⚪ {_sig} 七维{_ei_ov}(score={_ei})")
    except Exception:
        pass


if __name__ == '__main__':
    for sym in ['BTC', 'ETH']:
        result = assess(sym)
        print_war_calendar(result)
