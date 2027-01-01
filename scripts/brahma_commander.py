#!/usr/bin/env python3
"""
brahma_commander.py · 团队负责人 #0
[2026-12-28 苏摩111] 复合梵天系统指挥中枢

职责:
  1. 指挥 — 协调22个员工协作，分配任务优先级
  2. 考核 — 实时评分每个员工健康度
  3. 汇总 — 把所有员工输出融合为「最终策略」
  4. 推送 — 准确无误推送给苏摩

架构:
  Commander读取 team_bus.json（员工总线）
  对22个员工评分（0~10）
  生成最终策略（唯一裁决）
  推送到苏摩

触发: supercronic 每20min（高价值低频）
"""
import json, time, subprocess, sys
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
BUS_PATH  = BASE / 'data' / 'team_bus.json'
CMD_STATE = BASE / 'data' / 'commander_state.json'
LOG       = BASE / 'logs' / 'commander.log'

def _log(msg: str):
    ts = datetime.now(timezone.utc).strftime('%H:%M UTC')
    line = f"[CMD {ts}] {msg}"
    print(line)
    try:
        with open(LOG, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass

def _push(msg: str) -> bool:
    try:
        r = subprocess.run(
            ['openclaw','message','send','-t','73295708',
             '--channel','jarvis','-m', msg],
            capture_output=True, text=True, timeout=15
        )
        return r.returncode == 0
    except Exception as e:
        _log(f"推送失败: {e}")
        return False

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 1. 员工考核评分
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def score_all_employees(bus: dict, now: float) -> dict:
    """对22个员工评分（0~10），生成考核报告"""
    scores = {}

    # #2 信号员 - 检查信号新鲜度+EV
    btc = bus.get('signal_btc', {})
    eth = bus.get('signal_eth', {})
    ssot_age = float(btc.get('ssot_age_min', 999))
    ev_btc   = float(btc.get('ev', 0))
    ev_eth   = float(eth.get('ev', 0))
    scores['#2信号员'] = 10 if ssot_age < 15 else 7 if ssot_age < 30 else 4

    # #8 成单教练 - 检查单子健康度
    deal = bus.get('deal_health', {})
    btc_h = deal.get('BTC', {}).get('health', '?')
    eth_h = deal.get('ETH', {}).get('health', '?')
    scores['#8成单教练'] = (
        10 if btc_h == '活跃' or eth_h == '活跃'
        else 7 if btc_h == '等待' or eth_h == '等待'
        else 4 if btc_h == '说不准' or eth_h == '说不准'
        else 2
    )

    # #10 红队 - 检查风险识别
    red = bus.get('red_team', {})
    top_risk_prob = float(red.get('prob', 0))
    scores['#10红队'] = 10 if top_risk_prob > 0 else 5

    # #13 恐贪播报 - fear极值是否已识别
    fear = int(bus.get('fear_state', 50))
    scores['#13恐贪'] = 10 if fear <= 10 or fear >= 85 else 7 if fear <= 25 or fear >= 75 else 5

    # #16 体制哨兵 - 体制是否已读取
    regime_btc = bus.get('regime_btc', '')
    scores['#16体制哨兵'] = 10 if regime_btc else 3

    # #17 Deribit哨兵
    skew = float(bus.get('deribit_skew_btc', 0))
    scores['#17Deribit'] = 10 if skew != 0 else 4

    # #21 SRE - 系统健康
    sre_path = BASE / 'data' / 'sre_state.json'
    if sre_path.exists():
        try:
            sre = json.loads(sre_path.read_text())
            ram  = int(sre.get('ram_avail_mb', 0))
            scores['#21SRE'] = 10 if ram > 800 else 7 if ram > 400 else 3
        except Exception:
            scores['#21SRE'] = 5
    else:
        scores['#21SRE'] = 0

    # #22 积分管理员 - 总线age<10min说明在正常刷新
    bus_age = (now - float(bus.get('ts_updated', 0))) / 60
    scores['#22积分管理'] = 10 if bus_age < 10 else 7 if bus_age < 30 else 3

    # 其他员工默认评分（基于系统运行状态）
    sc_alive = subprocess.run(['pgrep','-x','supercronic'],
                               capture_output=True).returncode == 0
    base = 8 if sc_alive else 4
    for name in ['#1幕僚长','#3承诺管家','#4流程记录员','#5竞品盯梢',
                  '#6客户倾听','#7线索研究','#9调研分析',
                  '#11仓位管家','#12清算猎手','#14FR猎人',
                  '#15跨所侦察','#18大户分析','#19Square','#20记忆整理']:
        scores[name] = base

    return scores

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 2. 生成最终策略
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def generate_final_strategy(bus: dict) -> dict:
    """
    Commander汇总所有员工输出 → 最终唯一策略
    优先级: 物理信号 > 技术面 > EV数学
    """
    btc   = bus.get('signal_btc', {})
    eth   = bus.get('signal_eth', {})
    fear  = int(bus.get('fear_state', 50))
    red   = bus.get('red_team', {})
    deal  = bus.get('deal_health', {})
    regime_btc = bus.get('regime_btc', 'UNKNOWN')
    regime_eth = bus.get('regime_eth', 'UNKNOWN')
    skew  = float(bus.get('deribit_skew_btc', 0))
    fr_alert = bus.get('fr_alert', False)

    # 读取SSOT补充物理信号
    try:
        sys.path.insert(0, str(BASE / 'scripts'))
        state_b = json.loads((BASE/'data'/'brahma_state_btc.json').read_text())
        state_e = json.loads((BASE/'data'/'brahma_state_eth.json').read_text())
        zf_b   = float(state_b.get('zero_flip', 0) or 0)
        eql_b  = float(state_b.get('eql_lo', 0) or 0)
        px_b   = float(state_b.get('price', 0) or 0)
        entry_lo_b = float(state_b.get('entry_lo', 0) or 0)
        entry_hi_b = float(state_b.get('entry_hi', 0) or 0)
        sl_b   = float(state_b.get('sl', 0) or 0)
        tp_b   = float(state_b.get('tp1', 0) or 0)
        rr_b   = float(state_b.get('rr', 0) or 0)
        ev_b   = float(state_b.get('ev_pct', 0) or 0)
        critic_b = int(state_b.get('critic_score', 0) or 0)

        px_e   = float(state_e.get('price', 0) or 0)
        entry_lo_e = float(state_e.get('entry_lo', 0) or 0)
        entry_hi_e = float(state_e.get('entry_hi', 0) or 0)
        sl_e   = float(state_e.get('sl', 0) or 0)
        tp_e   = float(state_e.get('tp1', 0) or 0)
        rr_e   = float(state_e.get('rr', 0) or 0)
        ev_e   = float(state_e.get('ev_pct', 0) or 0)
        critic_e = int(state_e.get('critic_score', 0) or 0)
        zf_e   = float(state_e.get('zero_flip', 0) or 0)
        eql_e  = float(state_e.get('eql_lo', 0) or 0)
    except Exception:
        px_b=entry_lo_b=entry_hi_b=sl_b=tp_b=rr_b=ev_b=critic_b=0
        px_e=entry_lo_e=entry_hi_e=sl_e=tp_e=rr_e=ev_e=critic_e=0
        zf_b=eql_b=zf_e=eql_e=0

    # 物理信号评分
    phys_b = sum([
        1 if zf_b > 0 and px_b > zf_b else 0,  # GEX正Gamma
        1 if eql_b > 0 and eql_b < px_b else 0, # EQL已扫
        1 if fear <= 15 else 0,                  # 极恐
    ])
    phys_e = sum([
        1 if zf_e > 0 and px_e > zf_e else 0,
        1 if eql_e > 0 and eql_e < px_e else 0,
        1 if fear <= 15 else 0,
    ])

    # 风险调整
    risk_note = []
    kelly_mult = 1.0
    if skew > 15:
        risk_note.append(f"Deribit Skew={skew:.1f}% 机构看空↓")
        kelly_mult = 0.5
    if fr_alert:
        risk_note.append(f"FR异常: {bus.get('fr_alert_msg','')}")
    if fear <= 5:
        risk_note.append("极恐fear=5 历史底部区✅")

    # Commander最终裁决
    gap_b = (px_b - entry_hi_b) / px_b * 100 if px_b > 0 and entry_hi_b > 0 else 0
    gap_e = (px_e - entry_hi_e) / px_e * 100 if px_e > 0 and entry_hi_e > 0 else 0

    return {
        'ts': time.time(),
        'btc': {
            'px': px_b, 'regime': regime_btc,
            'entry_lo': entry_lo_b, 'entry_hi': entry_hi_b,
            'sl': sl_b, 'tp': tp_b, 'rr': rr_b,
            'ev': ev_b, 'critic': critic_b,
            'phys': phys_b, 'gap_pct': gap_b,
            'deal_health': deal.get('BTC', {}).get('health', '?')
        },
        'eth': {
            'px': px_e, 'regime': regime_eth,
            'entry_lo': entry_lo_e, 'entry_hi': entry_hi_e,
            'sl': sl_e, 'tp': tp_e, 'rr': rr_e,
            'ev': ev_e, 'critic': critic_e,
            'phys': phys_e, 'gap_pct': gap_e,
            'deal_health': deal.get('ETH', {}).get('health', '?')
        },
        'fear': fear,
        'skew': skew,
        'kelly_mult': kelly_mult,
        'risk_notes': risk_note,
        'red_top': red.get('top_risk', '无'),
        'red_prob': red.get('prob', 0),
    }

# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 3. 格式化推送
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
def format_push(strategy: dict, scores: dict) -> str:
    """
    [P0-Commander-V2 2027-01-01 苏摩111]
    指挥官格式: 战场地图 + 清算层 + 资金流 + 一句话操作
    彻底替换旧版"员工KPI报告"格式
    """
    import json, requests, time as _time
    from pathlib import Path as _Path

    def _sf(v):
        try: return float(v or 0) or 0
        except: return 0

    # ── FieldAlias统一读取 [P0-FieldAlias 2027-01-01] ──
    import sys as _sys
    _sys.path.insert(0, str(_Path(__file__).parent))
    try:
        from brahma_field_alias import get_field as _gf, get_all_dimensions as _get_dims
    except ImportError:
        _gf = lambda st, k, d=0: st.get(k, d)
        _get_dims = lambda st, px: {}

    ts = datetime.now(timezone.utc).strftime('%H:%M UTC')
    b = strategy.get('btc', {}); e = strategy.get('eth', {})

    # ── 实时价格（fapi）────────────────────────────────
    try:
        rb = requests.get('https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT', timeout=4)
        re_ = requests.get('https://fapi.binance.com/fapi/v1/ticker/price?symbol=ETHUSDT', timeout=4)
        px_b = float(rb.json()['price']); px_e = float(re_.json()['price'])
    except Exception:
        px_b = _sf(b.get('price')); px_e = _sf(e.get('price'))

    # ── state 数据 ────────────────────────────────────
    BASE_PATH = _Path(__file__).parent.parent
    try:
        btc_st = json.loads((BASE_PATH/'data'/'brahma_state_btc.json').read_text())
        eth_st = json.loads((BASE_PATH/'data'/'brahma_state_eth.json').read_text())
    except Exception:
        btc_st = {}; eth_st = {}

    def _liq_bar(dist_pct, size='M'):
        """流动性量级可视化"""
        bars = {'S':'▪', 'M':'▪▪', 'L':'▪▪▪', 'XL':'▪▪▪▪'}
        return bars.get(size, '▪')

    def _build_liq_map(state, px, sym):
        """构建完整清算层地图（对标Kingfisher）"""
        gex_zf   = _sf(state.get('gex_zero_flip'))
        eql_lo   = _sf(state.get('eql_lo'));  eql_sw = state.get('eql_lo_swept', False)
        eqh_hi   = _sf(state.get('eqh_hi'));  eqh_sw = state.get('eqh_hi_swept', False)
        swing_hi = _sf(state.get('swing_high'))
        swing_lo = _sf(state.get('swing_low'))
        liq_up   = _sf(state.get('liq_up'))
        liq_dn   = _sf(state.get('liq_dn'))
        liq_layers_up = state.get('liq_layers_up', []) or []
        liq_layers_dn = state.get('liq_layers_dn', []) or []
        ob4h_hi  = _sf(state.get('ob_4h_bear_hi') or state.get('ob_4h_hi'))
        ob4h_lo  = _sf(state.get('ob_4h_bull_lo') or state.get('ob_4h_lo'))
        fvg1d_bear = _sf(state.get('fvg_1d_bear_lo'))
        fvg1d_bull = _sf(state.get('fvg_1d_bull_lo'))
        fvg1h_bear = _sf(state.get('fvg_1h_bear_lo'))
        fvg1h_bull = _sf(state.get('fvg_1h_bull_lo'))

        # 收集所有层级
        layers = []

        if swing_hi > px:   layers.append((swing_hi, f"swing_hi结构止损   ▪▪▪", '↑'))
        if eqh_hi and not eqh_sw and eqh_hi > px:
            layers.append((eqh_hi, f"EQH⬜未扫轧空目标 ▪▪▪▪", '↑'))
        if fvg1d_bear > px: layers.append((fvg1d_bear, f"1D BEAR FVG压制   ▪▪▪", '↑'))
        if liq_up > px:     layers.append((liq_up, f"清算上墙(实测)    ▪▪▪▪", '↑'))
        if ob4h_hi and ob4h_hi > px: layers.append((ob4h_hi, f"4H BEAR OB压制   ▪▪", '↑'))
        if fvg1h_bear > px: layers.append((fvg1h_bear, f"1H BEAR FVG阻力  ▪▪", '↑'))
        if gex_zf > px:     layers.append((gex_zf, f"GEX ZF负→正Gamma ▪▪▪", '↑'))
        if eql_lo and eql_sw and eql_lo > px:
            layers.append((eql_lo, f"EQL✅已扫上方      ▪▪", '↑'))

        layers.sort(key=lambda x: x[0], reverse=True)

        # 现价
        layers_up = [(v,d,a) for v,d,a in layers if v > px]

        # 下方
        dn_layers = []
        if gex_zf < px:     dn_layers.append((gex_zf, f"GEX ZF正→负Gamma ▪▪▪", '↓'))
        if fvg1h_bull and fvg1h_bull < px: dn_layers.append((fvg1h_bull, f"1H BULL FVG支撑  ▪▪", '↓'))
        if ob4h_lo and ob4h_lo < px:       dn_layers.append((ob4h_lo, f"4H BULL OB支撑   ▪▪▪", '↓'))
        if liq_dn and liq_dn < px:         dn_layers.append((liq_dn, f"清算下池(实测)    ▪▪▪▪", '↓'))
        if fvg1d_bull and fvg1d_bull < px: dn_layers.append((fvg1d_bull, f"1D BULL FVG支撑  ▪▪▪", '↓'))
        if eql_lo and not eql_sw and eql_lo < px:
            dn_layers.append((eql_lo, f"EQL⬜未扫主力目标 ▪▪▪▪", '↓'))
        if swing_lo < px:   dn_layers.append((swing_lo, f"swing_lo结构止损  ▪▪▪", '↓'))
        dn_layers.sort(key=lambda x: x[0], reverse=True)

        lines = []
        for v, desc, arrow in layers_up[:5]:
            d = (v - px)/px*100
            lines.append(f"  {arrow} ${v:>10,.0f} ({d:+.1f}%)  {desc}")
        lines.append(f"  {'─'*42}")
        lines.append(f"  ★ ${px:>10,.2f}  现价")
        lines.append(f"  {'─'*42}")
        for v, desc, arrow in dn_layers[:5]:
            d = (v - px)/px*100
            lines.append(f"  {arrow} ${v:>10,.0f} ({d:+.1f}%)  {desc}")

        return lines

    # ── P0-PREDICT 预判评分 ────────────────────────────
    def _p0_score(state, px):
        up = 0; dn = 0; sigs = []
        dims = _get_dims(state, px) if _get_dims else {}
        gex_zf = _gf(state,'gex_zero_flip') if _gf else _sf(state.get('gex_zero_flip'))
        cvd = _gf(state,'cvd_1h') if _gf else _sf(state.get('cvd_1h'))
        tk  = _gf(state,'taker_1h') if _gf else _sf(state.get('taker_ratio_1h'))
        stoch1h = _gf(state,'stoch_1h') if _gf else _sf(state.get('stochrsi_k_1h'))
        stoch4h = _gf(state,'stoch_4h') if _gf else 50
        eql_sw = state.get('eql_lo_swept', False)
        eql_lo = _gf(state,'eql_lo') if _gf else _sf(state.get('eql_lo'))
        kappa = _gf(state,'kappa') if _gf else _sf(state.get('kappa'))

        if gex_zf > 0:
            d = (px-gex_zf)/px
            if d > 0.003: up += 1; sigs.append('GEX正Gamma')
            elif d < -0.003: dn += 1; sigs.append('GEX负Gamma')
        if cvd > 500 and tk > 1.05: up += 1; sigs.append(f'CVD+{cvd:.0f}')
        elif cvd < -300 or tk < 0.90: dn += 1; sigs.append(f'CVD{cvd:.0f}')
        if stoch1h < 8 and stoch4h < 15: up += 1; sigs.append('StochRSI超卖')
        elif stoch1h > 92: dn += 1; sigs.append('StochRSI超买')
        if eql_sw: up += 1; sigs.append('EQL已扫')
        elif eql_lo and abs(px-eql_lo)/px < 0.015: dn += 1; sigs.append('EQL极近')
        if kappa > 0.05: dn += 1; sigs.append('κ看跌')
        elif kappa < -0.03: up += 1; sigs.append('κ看涨')

        if up >= 3 and up > dn: dir_ = 'UP↑'; arrow = '🟢'
        elif dn >= 3 and dn > up: dir_ = 'DOWN↓'; arrow = '🔴'
        else: dir_ = 'WAIT⚪'; arrow = '🟡'
        return f"{arrow} UP={up} DN={dn} → {dir_}  [{','.join(sigs[:3])}]"

    # ── 资金流一句话 ──────────────────────────────────
    def _fund_summary(state, sym):
        cvd = _sf(state.get('cvd_1h')); tk = _sf(state.get('taker_ratio_1h'))
        cvd4 = _sf(state.get('cvd_4h')); whale = state.get('whale_signal','')
        oi   = _sf(state.get('oi_1h_chg')); rsi1h = _sf(state.get('rsi_1h'))
        if cvd > 500 and tk > 1.05: flow = '买盘主导✅'
        elif cvd < -300 or tk < 0.9: flow = '卖盘主导🔴'
        else: flow = '多空博弈⚪'
        w = f" 鲸鱼={whale}" if whale else ""
        return f"CVD1H={cvd:+.0f}({flow}) Tk={tk:.2f} OI={oi:+.2f}%{w} RSI1H={rsi1h:.0f}"

    # ── 最优操作一句话 ────────────────────────────────
    def _best_action(btc_st, eth_st, px_b, px_e, strategy):
        eql_e = _sf(eth_st.get('eql_lo')); eql_e_sw = eth_st.get('eql_lo_swept',False)
        eqh_b = _sf(btc_st.get('eqh_hi')); eqh_b_sw = btc_st.get('eqh_hi_swept',False)
        gex_b = _sf(btc_st.get('gex_zero_flip')); gex_e = _sf(eth_st.get('gex_zero_flip'))
        stoch_b = _sf(btc_st.get('stoch_rsi_1h'))
        cvd_b = _sf(btc_st.get('cvd_1h'))
        liq_dn_b = _sf(btc_st.get('liq_dn'))
        liq_up_b = _sf(btc_st.get('liq_up'))

        actions = []
        # ETH EQL未扫且极近 = 最优
        if not eql_e_sw and eql_e and abs(px_e-eql_e)/px_e < 0.03:
            actions.append((10, f"等ETH EQL${eql_e:,.0f}被扫反弹做多 TP${gex_e:,.0f} RR≥2.5"))
        # BTC极度超卖
        if stoch_b <= 5 and cvd_b > 200:
            actions.append((9, f"BTC StochRSI极值+CVD正 等站回GEX ZF${gex_b:,.0f}做多"))
        # BTC被困清算双区间
        if liq_dn_b and liq_up_b and abs(px_b-liq_dn_b)/px_b < 0.005:
            actions.append((8, f"BTC贴清算池${liq_dn_b:,.0f} 若反弹做多TP清算墙${liq_up_b:,.0f}"))
        # EQH未扫且近 = 轧空机会
        if not eqh_b_sw and eqh_b and (eqh_b-px_b)/px_b < 0.06:
            actions.append((7, f"BTC上方EQH${eqh_b:,.0f}未扫 反弹至此做空"))

        if actions:
            actions.sort(reverse=True)
            return actions[0][1]
        sig = strategy.get('btc',{}).get('sig','WAIT')
        return f"信号={sig} 等待明确触发条件"

    # ── 风险预警 ─────────────────────────────────────
    def _top_risk(btc_st, eth_st, px_b, px_e):
        risks = []
        stoch_b = _sf(btc_st.get('stoch_rsi_1h'))
        gex_b = _sf(btc_st.get('gex_zero_flip'))
        eql_e = _sf(eth_st.get('eql_lo')); eql_e_sw = eth_st.get('eql_lo_swept',False)
        swing_lo_b = _sf(btc_st.get('swing_low'))
        iv = _sf(btc_st.get('iv_pct'))

        if stoch_b <= 5: risks.append(f"BTC RSI1H极超卖({stoch_b:.0f}) 可能继续下探")
        if not eql_e_sw and eql_e and abs(px_e-eql_e)/px_e < 0.03:
            risks.append(f"ETH EQL=${eql_e:,.0f}(-{(px_e-eql_e)/px_e*100:.1f}%)极近 下行风险")
        if abs(px_b-gex_b)/px_b < 0.005: risks.append(f"BTC在GEX ZF临界 方向随时翻转")
        if iv >= 90: risks.append(f"IV={iv:.0f}%大波动临近 SL必须够宽")
        return risks[0] if risks else "无重大风险"

    # ── 组装报告 ─────────────────────────────────────
    liq_b_lines = _build_liq_map(btc_st, px_b, 'BTC')
    liq_e_lines = _build_liq_map(eth_st, px_e, 'ETH')
    p0_b = _p0_score(btc_st, px_b)
    p0_e = _p0_score(eth_st, px_e)
    fund_b = _fund_summary(btc_st, 'BTC')
    fund_e = _fund_summary(eth_st, 'ETH')
    best_act = _best_action(btc_st, eth_st, px_b, px_e, strategy)
    top_risk = _top_risk(btc_st, eth_st, px_b, px_e)

    # [体制废除宪法 2027-01-01] 体制只影响SL倍数 不决定方向
    regime_b = btc_st.get('regime','?'); regime_e = eth_st.get('regime','?')
    regime_b_label = f'{regime_b}(仅SL参数)'
    regime_e_label = f'{regime_e}(仅SL参数)'
    fear = int(btc_st.get('fear_greed',50) or 50)
    hurst_b = _sf(btc_st.get('hurst'))

    liq_b_text = '\n'.join(liq_b_lines)
    liq_e_text = '\n'.join(liq_e_lines)

    report = f"""🏛️ 苏摩指挥官报告 · {ts}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
BTC ${px_b:,.0f} | ETH ${px_e:,.0f}
体制(仅SL参数) BTC={regime_b_label} | ETH={regime_e_label}
fear={fear} | Hurst={hurst_b:.3f}

━━ BTC 清算地图 ━━
{liq_b_text}

━━ ETH 清算地图 ━━
{liq_e_text}

━━ 资金流向 ━━
BTC: {fund_b}
ETH: {fund_e}

━━ P0预判信号 ━━
BTC: {p0_b}
ETH: {p0_e}

⚡ 最优操作:
  {best_act}

🚨 最大风险:
  {top_risk}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🌿 梵天24委员会 × #0指挥官"""

    return report


def event_dispatch(bus: dict) -> list:
    """[Directing Agents 2026-12-29 苏摩111]
    事件驱动调度：检测系统异常事件，派遣对应员工立即响应
    触发条件：体制切换/GEX穿越/OOM告警/维度失效
    返回: 事件告警列表
    """
    import time as _t
    events = []
    now = _t.time()

    # E1: 体制切换检测
    btc_regime = bus.get('btc_regime', '')
    last_regime = bus.get('last_btc_regime', btc_regime)
    if btc_regime and last_regime and btc_regime != last_regime:
        events.append({
            'type': 'regime_change',
            'msg': f'⚡体制切换: {last_regime}→{btc_regime}',
            'assign': '#16体制+#0Commander',
            'priority': 'P0',
            'ts': now,
        })

    # E2: GEX ZF穿越（dist绝对值<0.5%=极近临界）
    gex_dist = abs(float(bus.get('btc_gex_dist', 99) or 99))
    if gex_dist < 0.5:
        events.append({
            'type': 'gex_zf_cross',
            'msg': f'⚡GEX临界: dist={gex_dist:.2f}%<0.5% ZF即将穿越',
            'assign': '#17哨兵',
            'priority': 'P0',
            'ts': now,
        })

    # E3: OOM风险（RAM<900MB）
    try:
        with open('/proc/meminfo') as _f:
            mem_avail = int([l for l in _f if 'MemAvailable' in l][0].split()[1]) // 1024
        if mem_avail < 900:
            events.append({
                'type': 'oom_risk',
                'msg': f'🔴OOM风险: RAM={mem_avail}MB<900MB',
                'assign': '#21 SRE',
                'priority': 'P0',
                'ts': now,
            })
    except Exception: pass

    # E4: HCME失效检测
    fc_n = int(bus.get('btc_fc_n', -1) or -1)
    if fc_n == 0:
        events.append({
            'type': 'hcme_no_data',
            'msg': '⚠️S11 HCME: n_similar=0 案例库可能失效',
            'assign': '#4量研+#23记忆',
            'priority': 'P1',
            'ts': now,
        })

    # E5: 字段契约失败
    p0_missing = int(bus.get('contract_p0_missing', 0) or 0)
    if p0_missing > 0:
        events.append({
            'type': 'contract_fail',
            'msg': f'🔴字段契约P0缺失{p0_missing}个',
            'assign': '#3数工',
            'priority': 'P0',
            'ts': now,
        })

    return events

def run():
    now = time.time()
    _log("Commander启动 · 22员工汇总")

    # 1. 刷新总线
    subprocess.run(['python3', str(BASE/'scripts'/'brahma_team_bus.py')],
                   capture_output=True, timeout=30)

    # 2. 读取总线
    bus = {}
    if BUS_PATH.exists():
        try: bus = json.loads(BUS_PATH.read_text())
        except Exception: pass

    # 3. 员工考核
    scores = score_all_employees(bus, now)
    avg = sum(scores.values()) / len(scores)
    _log(f"员工考核: 平均{avg:.1f}/10 共{len(scores)}人")

    # 4. 生成最终策略
    strategy = generate_final_strategy(bus)
    _log(f"策略生成: BTC RR={strategy['btc']['rr']:.2f} ETH RR={strategy['eth']['rr']:.2f}")

    # 4b. [Directing Agents] 事件驱动调度
    events = event_dispatch(bus)
    if events:
        _log(f"⚡事件调度: {len(events)}个事件")
        p0_events = [e for e in events if e.get('priority') == 'P0']
        if p0_events:
            evt_lines = ["⚡ [Commander事件调度]"]
            for e in p0_events:
                evt_lines.append(f"  {e['msg']} → 派遣{e['assign']}")
            _push('\n'.join(evt_lines))

    # 5. 保存状态
    state = {
        'ts': now,
        'scores': scores,
        'strategy': strategy,
        'avg_score': avg,
        'events': events,
    }
    CMD_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))

    # 6. 推送最终策略
    # 冷却：20min内不重复推送相同方向
    last_state = {}
    if CMD_STATE.exists():
        try: last_state = json.loads(CMD_STATE.read_text())
        except Exception: pass

    last_push = float(last_state.get('last_push_ts', 0))
    if now - last_push > 1200:  # 20min冷却
        msg = format_push(strategy, scores)
        ok = _push(msg)
        if ok:
            state['last_push_ts'] = now
            CMD_STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))
            _log(f"最终策略推送✅ {len(msg)}字")
        else:
            _log("推送❌")
    else:
        _log(f"冷却中({(now-last_push)/60:.0f}min < 20min), 跳过推送")

    _log("Commander完成")

if __name__ == '__main__':
    # --dry-run 仅输出不推送
    import sys as _sys
    if '--dry-run' in _sys.argv:
        bus = json.loads(BUS_PATH.read_text()) if BUS_PATH.exists() else {}
        subprocess.run(['python3', str(BASE/'scripts'/'brahma_team_bus.py')],
                       capture_output=True, timeout=30)
        bus = json.loads(BUS_PATH.read_text()) if BUS_PATH.exists() else {}
        scores = score_all_employees(bus, time.time())
        strategy = generate_final_strategy(bus)
        print(format_push(strategy, scores))
        print(f"\n员工考核明细:")
        for k, v in sorted(scores.items(), key=lambda x: x[1]):
            bar = '█'*v + '░'*(10-v)
            icon = '✅' if v>=7 else '⚠️' if v>=5 else '❌'
            print(f"  {icon} {k:12} {bar} {v}/10")
    else:
        run()
