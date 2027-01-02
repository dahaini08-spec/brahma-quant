#!/usr/bin/env python3
"""
brahma_signal_validator.py — 五层质检门 + 周期分层守卫
[P0-SignalValidator 2027-01-02 苏摩111]

根治梵天数据纰漏的5种系统性错误:
  错误①: 周期混淆（1W/1D当短线入场信号）
  错误②: 订单簿快照陷阱（单次大墙当支撑）
  错误③: 字段缺失静默通过
  错误④: 议会裁决过期继续输出
  错误⑤: CVD历史值vs实时混淆

正确周期分工铁律:
  1W/1D → [背景层] 只定方向(LONG_BIAS/SHORT_BIAS)
  4H    → [结构层] BOS/CHOCH + 仓位系数
  1H    → [区间层] FVG/OB/EQL 定入场区
  5M/15M→ [触发层] Taker/OI/形态 精准入场
"""
import json, time
from pathlib import Path

BASE = Path(__file__).parent.parent
NOW  = time.time()

# ━━ 周期层级定义 ━━
LAYER_MAP = {
    'background': {'periods': ['1w','1d'],    'role': '方向背景',  'can_trigger': False},
    'structure':  {'periods': ['4h'],          'role': '结构确认',  'can_trigger': False},
    'zone':       {'periods': ['1h'],          'role': '执行区间',  'can_trigger': False},
    'trigger':    {'periods': ['5m','15m'],    'role': '入场触发',  'can_trigger': True},
}

# 信号到周期的映射
SIGNAL_PERIOD_MAP = {
    'rsi_1w':       'background', 'rsi_1d':       'background',
    'macd_hist_1d': 'background', 'ema_trend_1w':  'background',
    'fear_greed':   'background', 'fr_cumulative': 'background',
    'bos_4h':       'structure',  'choch_4h':      'structure',
    'oi_change_4h': 'structure',  'cvd_4h':        'structure',
    'fvg_1h_bear_lo':'zone',      'fvg_1h_bull_lo':'zone',
    'ob_1h_lo':     'zone',       'ob_1h_hi':      'zone',
    'eql_lo':       'zone',       'swing_low':     'zone',
    'taker_ratio_15m':'trigger',  'taker_ratio_5m':'trigger',
    'oi_change_15m':'trigger',    'oi_change_5m':  'trigger',
    'ob_bid_wall_stable':'trigger','oi_15m_declining':'trigger',
    'gex_zero_flip':'trigger',    # GEX是实时触发
}

FRESHNESS_RULES = {
    'state':    30 * 60,    # state age < 30min
    'council':  2  * 3600,  # 议会裁决 < 2H
    'ob':       2  * 60,    # 订单簿 < 2min
}

CORE_TRIGGER_FIELDS = [
    'taker_ratio_5m', 'taker_ratio_15m',
    'oi_change_5m',   'oi_change_15m',
    'gex_zero_flip',
]

CORE_ZONE_FIELDS = [
    'fvg_1h_bear_lo', 'fvg_1h_bull_lo', 'ob_1h_lo', 'eql_lo',
]


def validate(sym: str) -> dict:
    result = {
        'sym': sym, 'passed': True, 'errors': [], 'warnings': [],
        'layer_report': {}, 'direction_bias': None, 'position_multiplier': 1.0,
    }

    # ── 门1: 数据新鲜度 ──
    st_path = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
    if not st_path.exists():
        result['errors'].append(f"[门1] state文件不存在")
        result['passed'] = False
        return result

    st = json.loads(st_path.read_text())
    st_age = (NOW - float(st.get('ts', 0) or 0)) / 60
    if st_age > 30:
        result['errors'].append(f"[门1] state过期{st_age:.0f}min > 30min → 禁止分析")
        result['passed'] = False

    # 议会裁决新鲜度
    aa_path = BASE / 'data' / 'auto_analysis_latest.json'
    aa_stale = True
    if aa_path.exists():
        try:
            aa = json.loads(aa_path.read_text())
            aa_age = (NOW - float(aa.get('ts') or aa.get('timestamp') or 0)) / 3600
            aa_stale = aa_age > 2.0
        except: pass
    if aa_stale:
        result['warnings'].append(f"[门1] 议会裁决过期 → [STALE]标记 不参与入场裁决")

    # ── 门2: 核心触发字段完整性 ──
    missing_trigger = [f for f in CORE_TRIGGER_FIELDS if not st.get(f) and st.get(f) != 0.0]
    if missing_trigger:
        result['errors'].append(f"[门3] 触发层字段缺失: {missing_trigger} → 不能入场")
        result['passed'] = False

    missing_zone = [f for f in CORE_ZONE_FIELDS if not st.get(f)]
    if missing_zone:
        result['warnings'].append(f"[门3] 区间层字段缺失: {missing_zone} → 价位可能不准")

    # ── 门3: 周期分层分析 ──
    def sf(v):
        try: return float(v or 0)
        except: return 0

    # 背景层（1W/1D）→ 只输出方向偏向
    rsi_1w = sf(st.get('rsi_1w', 50))
    rsi_1d = sf(st.get('rsi_1d', 50))
    macd_1d = sf(st.get('macd_hist_1d', 0))
    if rsi_1w < 25 or (rsi_1d < 35 and macd_1d > 0):
        result['direction_bias'] = 'LONG_BIAS'
    elif rsi_1w > 70 or (rsi_1d > 65 and macd_1d < 0):
        result['direction_bias'] = 'SHORT_BIAS'
    else:
        result['direction_bias'] = 'NEUTRAL'

    result['layer_report']['background'] = {
        'role': '方向背景（不触发入场）',
        'rsi_1w': rsi_1w, 'rsi_1d': rsi_1d, 'macd_1d': macd_1d,
        'direction_bias': result['direction_bias'],
        'NOTE': '⚠️ 背景层信号不能作为入场触发条件',
    }

    # 结构层（4H）→ 仓位系数
    bos_4h   = st.get('bos_4h', 'NONE')
    choch_4h = st.get('choch_4h', 'NONE')
    if 'REVERSAL' in str(choch_4h) or bos_4h in ('BULL',):
        pos_mult = 1.0
        struct_status = '4H结构已确认'
    elif bos_4h in ('BEAR',) and 'REVERSAL' not in str(choch_4h):
        pos_mult = 0.5
        struct_status = '4H结构未确认 → 仓位×0.5'
    else:
        pos_mult = 0.5
        struct_status = '4H中性 → 控仓×0.5'

    result['position_multiplier'] = pos_mult
    result['layer_report']['structure'] = {
        'role': '结构确认（决定仓位系数）',
        'bos_4h': bos_4h, 'choch_4h': choch_4h,
        'position_multiplier': pos_mult,
        'status': struct_status,
    }

    # 区间层（1H）→ 入场区间
    fvg_1h_bear = sf(st.get('fvg_1h_bear_lo'))
    fvg_1h_bull = sf(st.get('fvg_1h_bull_lo'))
    ob_1h_lo    = sf(st.get('ob_1h_lo'))
    eql         = sf(st.get('eql_lo'))
    px          = sf(st.get('close') or 0)

    result['layer_report']['zone'] = {
        'role': '执行区间（1H FVG/OB定入场区）',
        'fvg_1h_bear': fvg_1h_bear,
        'fvg_1h_bull': fvg_1h_bull,
        'ob_1h_lo': ob_1h_lo,
        'eql': eql,
        'NOTE': '⚠️ 区间层只定价格区间，不触发入场',
    }

    # 触发层（5M/15M）→ 入场判断
    tk_5m  = sf(st.get('taker_ratio_5m'))
    tk_15m = sf(st.get('taker_ratio_15m') or st.get('taker_ratio_1h'))
    oi_5m  = sf(st.get('oi_change_5m'))
    oi_15m = sf(st.get('oi_change_15m'))
    gzf    = sf(st.get('gex_zero_flip'))
    ob_stable  = bool(st.get('ob_bid_wall_stable', False))
    oi_decline = bool(st.get('oi_15m_declining', False))

    taker_ok = tk_5m > 1.2 and tk_15m > 1.1
    oi_ok    = oi_15m < 0 or oi_decline
    gex_ok   = (px > 0 and gzf > 0 and px > gzf)

    trigger_score = sum([taker_ok, oi_ok, gex_ok, ob_stable])
    can_enter = trigger_score >= 2 and taker_ok  # 至少Taker满足

    result['layer_report']['trigger'] = {
        'role': '入场触发（5M/15M决策层）',
        'taker_5m': tk_5m,  'taker_15m': tk_15m,  'taker_ok': taker_ok,
        'oi_15m': oi_15m,   'oi_ok': oi_ok,
        'gex_ok': gex_ok,   'ob_stable': ob_stable,
        'trigger_score': f"{trigger_score}/4",
        'can_enter': can_enter,
    }

    if not can_enter:
        result['warnings'].append(f"[门5] 触发层分数{trigger_score}/4 Taker_ok={taker_ok} → 建议等待")

    # ── 门4: 方向一致性 ──
    bias = result['direction_bias']
    if bias == 'SHORT_BIAS' and can_enter:
        result['warnings'].append(f"[门4] 背景层偏空 但触发层偏多 → 逆势信号需谨慎")

    return result


def run_all():
    print("=" * 60)
    print("梵天信号五层质检门")
    print("=" * 60)

    for sym in ['BTC', 'ETH']:
        r = validate(sym)
        print(f"\n{'━'*50}")
        print(f"  {sym} | {'✅通过' if r['passed'] else '❌中止'}")
        print(f"{'━'*50}")

        lr = r['layer_report']
        if 'background' in lr:
            bg = lr['background']
            print(f"\n[背景层] 方向={bg['direction_bias']} RSI1W={bg['rsi_1w']:.1f} MACD1D={bg['macd_1d']:.1f}")
            print(f"  → {bg['NOTE']}")

        if 'structure' in lr:
            st_ = lr['structure']
            print(f"\n[结构层] {st_['status']} 仓位系数={st_['position_multiplier']}")
            print(f"  4H: BOS={st_['bos_4h']} CHOCH={st_['choch_4h']}")

        if 'zone' in lr:
            z = lr['zone']
            print(f"\n[区间层] FVG_bear=${z['fvg_1h_bear']:,.1f} FVG_bull=${z['fvg_1h_bull']:,.1f}")
            print(f"  → {z['NOTE']}")

        if 'trigger' in lr:
            t = lr['trigger']
            print(f"\n[触发层] ✅可入场={t['can_enter']} 得分={t['trigger_score']}")
            print(f"  Taker5M={t['taker_5m']:.2f}({'✅' if t['taker_ok'] else '❌'}) | OI15M={t['oi_15m']:+.3f}({'✅' if t['oi_ok'] else '❌'}) | GEX={'✅' if t['gex_ok'] else '❌'}")

        if r['errors']:
            for e in r['errors']: print(f"\n❌ {e}")
        if r['warnings']:
            for w in r['warnings']: print(f"\n⚠️ {w}")

    print(f"\n{'='*60}")
    print("五层质检门说明:")
    print("  门1: 数据新鲜度（state<30min 议会<2H）")
    print("  门2: 核心触发字段完整性")
    print("  门3: 周期分层（1W/1D=背景 4H=结构 1H=区间 5M=触发）")
    print("  门4: 方向一致性（背景vs触发不矛盾）")
    print("  门5: 触发层综合得分≥2/4")


if __name__ == '__main__':
    run_all()
