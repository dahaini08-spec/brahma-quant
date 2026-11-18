#!/usr/bin/env python3
"""
brahma_predictor_engine.py
[梵天预判引擎 v1.0 2026-11-09 苏摩111]

40年合约老手视角：
- 零确认型Gate，完全基于数据预判
- 多周期埋伏策略（短/中/长线同时输出）
- 每个维度权威数据，可核对

接入位置：brahma_full_analysis.py format_report()末尾
"""

import json, time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

# ══════════════════════════════════════════════════
# 维度权重配置（40年经验校准）
# ══════════════════════════════════════════════════
DIM_WEIGHTS = {
    # 一级信号（最强先行，1-2H领先）
    'oi_unwind':     {'weight': 25, 'desc': 'OI去杠杆=空头被迫平仓'},
    'liq_swept':     {'weight': 20, 'desc': '清算池砸穿=止损清洗完毕'},
    'cvd_taker':     {'weight': 20, 'desc': 'CVD+Taker=主力方向'},
    'big_diverge':   {'weight': 15, 'desc': '大户分歧=轧空/轧多燃料'},
    # 二级信号（结构确认，同步或滞后）
    'fvg_structure': {'weight': 10, 'desc': 'FVG结构=技术支撑阻力'},
    'smc_bos':       {'weight': 10, 'desc': 'BOS/OB=SMC结构'},
    'hurst_trend':   {'weight': 8,  'desc': 'Hurst趋势强度'},
    'bb_squeeze':    {'weight': 7,  'desc': 'BB压缩=爆发前兆'},
    # 三级信号（宏观背景）
    'fr_signal':     {'weight': 5,  'desc': 'FR资金费率方向'},
    'rsi_extreme':   {'weight': 5,  'desc': 'RSI极值=反转信号'},
    'macd_cross':    {'weight': 5,  'desc': 'MACD金/死叉'},
    'weekly_pos':    {'weight': 5,  'desc': '周线位置=低位/高位'},
}

TOTAL_WEIGHT = sum(v['weight'] for v in DIM_WEIGHTS.values())  # = 135


def score_dimensions(ctx: dict) -> dict:
    """
    对所有维度评分，返回多头/空头各维度得分
    每个维度：正数=看多，负数=看空，0=中性
    """
    px  = float(ctx.get('price', 0) or 0)
    scores = {}

    # ── 维度1：OI去杠杆（铁律1）
    oi_1h = float(ctx.get('oi_1h_chg', 0) or 0)
    oi_4h = float(ctx.get('oi_4h_chg', 0) or 0)
    oi_vel = float(ctx.get('oi_velocity_1h', 0) or 0)
    if oi_1h < -0.1 and oi_4h < -0.1:
        # 双周期去杠杆，加速度越大越强
        strength = min(abs(oi_1h) + abs(oi_4h), 3.0) / 3.0
        scores['oi_unwind'] = +DIM_WEIGHTS['oi_unwind']['weight'] * strength
    elif oi_1h > 0.1 and oi_4h > 0.1:
        # 双周期加仓（虚多陷阱）
        strength = min(oi_1h + oi_4h, 3.0) / 3.0
        scores['oi_unwind'] = -DIM_WEIGHTS['oi_unwind']['weight'] * strength * 0.7
    else:
        scores['oi_unwind'] = 0

    # [P1-1 OI15M纳入S3维度 2026-11-10 苏摩111]
    # 15M序列反转形态叠加加分（今日P0已写入ctx字段）
    if ctx.get('oi_15m_strong_rev'):    # 强反转：OI急降+价格反弹
        scores['oi_unwind'] = scores.get('oi_unwind', 0) + 5
    elif ctx.get('oi_15m_bottom_rev'):  # 普通反转：OI降速放缓
        scores['oi_unwind'] = scores.get('oi_unwind', 0) + 3
    elif ctx.get('oi_15m_stabilize'):   # 企稳：OI不再下降
        scores['oi_unwind'] = scores.get('oi_unwind', 0) + 1

    # ── 维度2：清算池砸穿（铁律2）
    pool_breached = bool(ctx.get('liq_pool_breached') or ctx.get('liq_pool_missing') or
                        (float(ctx.get('liq_pool_dist_pct', 999) or 999) < 0))
    liq_wall = float(ctx.get('liq_wall', 0) or 0)
    if pool_breached and liq_wall > px:
        # 下方清算池穿，上方清算墙=反弹磁铁
        wall_dist = (liq_wall - px) / px * 100
        # 磁铁距离2-5%最优，太近或太远都减权
        quality = 1.0 if 1.5 <= wall_dist <= 5.0 else (0.6 if wall_dist < 1.5 else 0.4)
        scores['liq_swept'] = +DIM_WEIGHTS['liq_swept']['weight'] * quality
    elif not pool_breached and liq_wall < px:
        # 上方清算池未穿，下方清算墙=做空磁铁
        scores['liq_swept'] = -DIM_WEIGHTS['liq_swept']['weight'] * 0.5
    else:
        scores['liq_swept'] = 0

    # ── 维度3：CVD + Taker（铁律3）
    cvd_dir = str(ctx.get('cvd_dir_1h', '') or '')
    taker_val = float(ctx.get('taker_1h_avg_calc', 0) or 0)
    if not taker_val:
        taker_raw = ctx.get('taker_1h', [])
        if isinstance(taker_raw, list) and taker_raw:
            try:
                taker_val = sum(float(x.get('buySellRatio', 1)) for x in taker_raw[-4:]) / min(len(taker_raw), 4)
            except Exception:
                taker_val = 1.0
    if 'BUY' in cvd_dir and taker_val > 1.05:
        strength = min((taker_val - 1.0) * 5, 1.0)
        scores['cvd_taker'] = +DIM_WEIGHTS['cvd_taker']['weight'] * strength
    elif 'SELL' in cvd_dir and taker_val < 0.95:
        strength = min((1.0 - taker_val) * 5, 1.0)
        scores['cvd_taker'] = -DIM_WEIGHTS['cvd_taker']['weight'] * strength
    else:
        scores['cvd_taker'] = 0

    # ── 维度4：大户分歧（铁律4）
    diverge = float(ctx.get('lsr_diverge', 0) or 0)
    if diverge < -8:
        # 大户偏空8pt以上=轧空行情
        strength = min(abs(diverge) / 15, 1.0)
        scores['big_diverge'] = +DIM_WEIGHTS['big_diverge']['weight'] * strength
    elif diverge > 8:
        # 大户偏多8pt以上=轧多行情
        strength = min(diverge / 15, 1.0)
        scores['big_diverge'] = -DIM_WEIGHTS['big_diverge']['weight'] * strength
    else:
        scores['big_diverge'] = 0

    # ── 维度5：FVG结构
    fvg_bull = int(ctx.get('fvg_votes', {}).get('bull', ctx.get('fvg_bull', 0)) or 0)
    fvg_bear = int(ctx.get('fvg_votes', {}).get('bear', ctx.get('fvg_bear', 0)) or 0)
    fvg_total = fvg_bull + fvg_bear
    if fvg_total > 0:
        fvg_ratio = (fvg_bull - fvg_bear) / fvg_total
        scores['fvg_structure'] = DIM_WEIGHTS['fvg_structure']['weight'] * fvg_ratio
    else:
        scores['fvg_structure'] = 0

    # ── 维度6：SMC BOS/OB
    bos_1h = float(ctx.get('smc_bos_1h_level', 0) or 0)
    bos_4h = float(ctx.get('smc_bos_4h_level', 0) or 0)
    bear_ob = float(ctx.get('smc_strong_bear_ob_pct', 0) or 0)
    smc_score = 0
    if bos_1h > 0 and px < bos_1h:  # BOS在上方=空头延续
        smc_score -= DIM_WEIGHTS['smc_bos']['weight'] * 0.5
    if bos_4h > 0 and px < bos_4h:  # 4H BOS在上方=中期空头
        smc_score -= DIM_WEIGHTS['smc_bos']['weight'] * 0.5
    if bear_ob > 60 and bos_1h > px:  # 价在强Bear OB下方=空头确认
        smc_score -= DIM_WEIGHTS['smc_bos']['weight'] * 0.3
    scores['smc_bos'] = smc_score

    # ── 维度7：Hurst趋势强度
    hurst_1h = float(ctx.get('hurst_1h', ctx.get('hurst', 0.5)) or 0.5)
    # Hurst>0.6=强趋势（顺势），Hurst<0.4=均值回归（反转）
    if hurst_1h > 0.65:
        # 强趋势：跟随当前方向
        dominant = +1 if scores.get('oi_unwind', 0) + scores.get('liq_swept', 0) > 0 else -1
        scores['hurst_trend'] = DIM_WEIGHTS['hurst_trend']['weight'] * 0.6 * dominant
    elif hurst_1h < 0.4:
        # 均值回归：做反向
        scores['hurst_trend'] = 0
    else:
        scores['hurst_trend'] = 0

    # ── 维度8：BB压缩
    bb_w = float(ctx.get('bb_1h_width', 5.0) or 5.0)
    bb_pos = float(ctx.get('bb_1h_pos', 0.5) or 0.5)
    if bb_w < 2.0:  # BB极度压缩=爆发前
        # 方向跟随其他信号
        total_so_far = sum(scores.values())
        if total_so_far > 5:
            scores['bb_squeeze'] = +DIM_WEIGHTS['bb_squeeze']['weight']
        elif total_so_far < -5:
            scores['bb_squeeze'] = -DIM_WEIGHTS['bb_squeeze']['weight']
        else:
            scores['bb_squeeze'] = 0
    else:
        scores['bb_squeeze'] = 0

    # ── 维度9：FR资金费率
    fr = float(ctx.get('fr', 0) or 0)
    if fr < -0.05:  # 极端负FR=空头极拥挤=反弹信号
        scores['fr_signal'] = +DIM_WEIGHTS['fr_signal']['weight']
    elif fr > 0.05:  # 极端正FR=多头极拥挤=下跌信号
        scores['fr_signal'] = -DIM_WEIGHTS['fr_signal']['weight']
    else:
        scores['fr_signal'] = 0

    # ── 维度10：RSI极值
    rsi_1h = float(ctx.get('rsi_1h', 50) or 50)
    rsi_4h = float(ctx.get('rsi_4h', 50) or 50)
    if rsi_4h < 25:  # 4H极度超卖
        scores['rsi_extreme'] = +DIM_WEIGHTS['rsi_extreme']['weight']
    elif rsi_4h > 75:  # 4H极度超买
        scores['rsi_extreme'] = -DIM_WEIGHTS['rsi_extreme']['weight']
    elif rsi_1h < 30:
        scores['rsi_extreme'] = +DIM_WEIGHTS['rsi_extreme']['weight'] * 0.5
    elif rsi_1h > 70:
        scores['rsi_extreme'] = -DIM_WEIGHTS['rsi_extreme']['weight'] * 0.5
    else:
        scores['rsi_extreme'] = 0

    # ── 维度11：MACD金/死叉
    macd_cross = str(ctx.get('macd_1h_cross', '') or '')
    if '金叉' in macd_cross or 'golden' in macd_cross.lower():
        scores['macd_cross'] = +DIM_WEIGHTS['macd_cross']['weight']
    elif '死叉' in macd_cross or 'death' in macd_cross.lower():
        scores['macd_cross'] = -DIM_WEIGHTS['macd_cross']['weight']
    else:
        # 从K线判断MACD方向
        macd_hist = float(ctx.get('macd_hist_1h', 0) or 0)
        if macd_hist > 0:
            scores['macd_cross'] = +DIM_WEIGHTS['macd_cross']['weight'] * 0.5
        elif macd_hist < 0:
            scores['macd_cross'] = -DIM_WEIGHTS['macd_cross']['weight'] * 0.5
        else:
            scores['macd_cross'] = 0

    # ── 维度12：周线位置
    weekly_pos = float(ctx.get('weekly_pos_pct', 50) or 50)  # 0=周线低 100=周线高
    if weekly_pos < 15:  # 周线低位，做多性价比高
        scores['weekly_pos'] = +DIM_WEIGHTS['weekly_pos']['weight']
    elif weekly_pos > 85:
        scores['weekly_pos'] = -DIM_WEIGHTS['weekly_pos']['weight']
    else:
        scores['weekly_pos'] = 0

    # ── S5: 15M先行信号层 [2026-11-10 苏摩111]
    # 数据从ctx取（brahma_full_analysis已拉取15M数据注入ctx）
    tk15m = ctx.get('taker_15m_seq', [])
    bb15m_w = float(ctx.get('bb_15m_width', 5.0) or 5.0)
    oi15m_seq = ctx.get('oi_15m_seq', [])
    s5 = 0
    if len(tk15m) >= 2:
        tk15m_rising = float(tk15m[-1]) > float(tk15m[-2]) and float(tk15m[-1]) > 1.0
        if tk15m_rising: s5 += 1
    bb15m_compressed = bb15m_w < 0.8
    if bb15m_compressed: s5 += 1
    if len(oi15m_seq) >= 2:
        oi15m_turning = float(oi15m_seq[-1]) > 0 and float(oi15m_seq[-2]) < 0
        if oi15m_turning: s5 += 1
    if s5 >= 2:
        scores['15M先行信号层'] = {'score': 15, 'max': 15, 'pct': 100,
            'icon': '🟢', 'note': f'15M先行信号{s5}/3触发'}
    elif s5 == 1:
        scores['15M先行信号层'] = {'score': 5, 'max': 15, 'pct': 33,
            'icon': '🟡', 'note': '15M先行信号弱'}

    return scores


def calc_net_score(scores: dict) -> tuple:
    """计算净得分和方向 [兼容dict/数值两种格式 2026-11-10 苏摩111]"""
    def _val(v):
        """兼容 {'score':15,...} 和原始数值"""
        return float(v['score']) if isinstance(v, dict) else float(v)
    total   = sum(_val(v) for v in scores.values())
    long_s  = sum(_val(v) for v in scores.values() if _val(v) > 0)
    short_s = sum(abs(_val(v)) for v in scores.values() if _val(v) < 0)
    pct     = total / TOTAL_WEIGHT * 100  # -100% ~ +100%
    if pct >= 20:
        direction = 'LONG'
    elif pct <= -20:
        direction = 'SHORT'
    elif pct >= 10:
        direction = 'LONG_WATCH'
    elif pct <= -10:
        direction = 'SHORT_WATCH'
    else:
        direction = 'NEUTRAL'
    return total, pct, direction, long_s, short_s


def calc_entry_zones(ctx: dict, direction: str) -> dict:
    """
    多周期入场区计算（40年经验：不同K线周期对应不同策略）
    """
    px          = float(ctx.get('price', 0) or 0)
    atr_1h      = float(ctx.get('atr_1h', px * 0.01) or px * 0.01)
    atr_4h      = float(ctx.get('atr_4h', px * 0.02) or px * 0.02)
    liq_wall    = float(ctx.get('liq_wall', 0) or 0)
    liq_pool    = float(ctx.get('liq_pool', 0) or 0)
    swing_h     = float(ctx.get('swing_high', 0) or 0)
    swing_l     = float(ctx.get('swing_low', 0) or 0)
    asia_h      = float(ctx.get('smc_asia_high', 0) or 0)
    asia_l      = float(ctx.get('smc_asia_low', 0) or 0)
    bear_ob_top = float(ctx.get('smc_strong_bear_ob_top', 0) or 0)
    bear_ob_bot = float(ctx.get('smc_strong_bear_ob_bot', 0) or 0)
    bear_ob_pct = float(ctx.get('smc_strong_bear_ob_pct', 0) or 0)

    zones = {}

    if direction in ('LONG', 'LONG_WATCH'):
        # 短线策略（1H）：当前价附近，目标清算墙
        zones['scalp_1h'] = {
            'label': '短线(1H)',
            'entry_lo': round(px * 0.998, 1),
            'entry_hi': round(px * 1.001, 1),
            'sl':       (lambda _swl=float(ctx.get('swing_low',0) or 0), _atr=atr_1h, _px=px: (
                            # [P0-A修复 2026-11-11 苏摩111] SL=max(结构位, 1.5×ATR)
                            # 昨日血训：BCH SL=0.74×ATR/SOL SL=0.46×ATR → 必死
                            round(min(_swl - _atr * 0.1, _px - _atr * 1.5), 1)
                            if _swl > 0 and _swl < _px * 0.99
                            else round(_px - _atr * 1.5, 1)
                        ))(),  # SL=min(结构位下方, entry-1.5×ATR) 取更远的那个
            'tp1':      round(liq_wall, 1) if liq_wall > px else round(px + atr_1h * 2, 1),
            'tp2':      round(swing_h, 1) if swing_h > px else 0,
            'note':     '顺势短线，目标清算墙'
        }
        # 中线策略（4H）：回踩入场，目标周高
        entry_4h = round(px - atr_1h * 1.0, 1)  # 等1×ATR回踩
        zones['swing_4h'] = {
            'label': '中线(4H)',
            'entry_lo': round(entry_4h - atr_1h * 0.5, 1),
            'entry_hi': round(entry_4h + atr_1h * 0.5, 1),
            'sl':       round(entry_4h - atr_4h * 2.0, 1),
            'tp1':      round(liq_wall, 1) if liq_wall > px else round(px + atr_4h * 2, 1),
            'tp2':      round(swing_h, 1) if swing_h > px else 0,
            'note':     '回踩ATR1×入场，更优RR'
        }
        # 埋伏策略（亚盘低/SMC支撑）
        if asia_l and asia_l < px:
            zones['ambush_asia'] = {
                'label': '亚盘埋伏',
                'entry_lo': round(asia_l * 0.999, 1),
                'entry_hi': round(asia_l * 1.003, 1),
                'sl':       round(asia_l - atr_1h * 2.0, 1),
                'tp1':      round(liq_wall, 1) if liq_wall > px else round(asia_l + atr_4h * 3, 1),
                'tp2':      round(swing_h, 1) if swing_h > 0 else 0,
                'note':     '亚盘低=SMC支撑埋伏'
            }

    elif direction in ('SHORT', 'SHORT_WATCH'):
        # 短线策略：Bear OB区域
        if bear_ob_top > 0 and bear_ob_pct > 50:
            zones['scalp_ob'] = {
                'label': f'短线Bear OB({bear_ob_pct:.0f}%)',
                'entry_lo': round(bear_ob_bot, 1),
                'entry_hi': round(bear_ob_top, 1),
                'sl':       round(bear_ob_top * 1.003, 1),
                'tp1':      round(px, 1),
                'tp2':      round(swing_l, 1) if swing_l > 0 else round(px * 0.97, 1),
                'note':     'Bear OB强度验证做空'
            }
        # 中线策略：清算池/前期支撑
        zones['swing_4h'] = {
            'label': '中线空(4H)',
            'entry_lo': round(px * 0.999, 1),
            'entry_hi': round(px * 1.002, 1),
            'sl':       round(px + atr_4h * 1.5, 1),
            'tp1':      round(liq_pool, 1) if (liq_pool and liq_pool < px) else round(px - atr_4h * 2, 1),
            'tp2':      round(swing_l, 1) if swing_l > 0 else 0,
            'note':     '趋势空单，目标清算池'
        }

    # 计算RR
    for key, z in zones.items():
        entry_mid = (z['entry_lo'] + z['entry_hi']) / 2
        risk   = abs(entry_mid - z['sl'])
        reward = abs(z['tp1'] - entry_mid)
        z['rr'] = round(reward / risk, 2) if risk > 0 else 0

    return zones


def format_predictor_card(sym: str, ctx: dict) -> str:
    """
    输出预判型VIP卡片（多周期布局，零Gate）
    """
    scores               = score_dimensions(ctx)
    total, pct, direction, ls, ss = calc_net_score(scores)
    zones                = calc_entry_zones(ctx, direction)
    px                   = float(ctx.get('price', 0) or 0)
    fmt0                 = 0 if px > 100 else 2

    lines = []
    lines.append(f"\n{'═'*55}")
    lines.append(f"[梵天预判引擎] {sym}/USDT ${px:,.{fmt0}f} | {time.strftime('%H:%M UTC', time.gmtime())}")
    lines.append(f"{'═'*55}")

    # 方向综合得分
    dir_icon = '🟢' if 'LONG' in direction else ('🔴' if 'SHORT' in direction else '⚪')
    lines.append(f"\n{dir_icon} 综合方向: {direction}  净得分: {pct:+.1f}% ({total:+.1f}/{TOTAL_WEIGHT})")

    # 维度评分明细（苏摩核对用）
    lines.append(f"\n┌─ 12维度评分明细（可核对）")
    for dim, score in sorted(scores.items(), key=lambda x: abs(x[1]), reverse=True):
        if abs(score) < 0.5:
            continue
        icon  = '🟢' if score > 0 else '🔴'
        w     = DIM_WEIGHTS.get(dim, {}).get('weight', 0)
        desc  = DIM_WEIGHTS.get(dim, {}).get('desc', dim)
        pct_d = score / w * 100 if w else 0
        lines.append(f"│  {icon} {desc}: {score:+.1f}分/{w}分 ({pct_d:.0f}%)")

    # 零分维度
    zeros = [DIM_WEIGHTS[d]['desc'] for d, s in scores.items() if abs(s) < 0.5]
    if zeros:
        lines.append(f"│  ⚪ 中性: {' / '.join(zeros[:4])}")
    lines.append(f"└─")

    # 多周期布局
    if zones:
        lines.append(f"\n📐 多周期埋伏布局:")
        for key, z in zones.items():
            rr_icon = '✅' if z['rr'] >= 1.5 else ('⚠️' if z['rr'] >= 1.0 else '❌')
            lines.append(f"\n  [{z['label']}] {rr_icon} RR={z['rr']}")
            lines.append(f"  入场: ${z['entry_lo']:,.{fmt0}f}~${z['entry_hi']:,.{fmt0}f}")
            lines.append(f"  止损: ${z['sl']:,.{fmt0}f}  目标: ${z['tp1']:,.{fmt0}f}" +
                         (f" → ${z['tp2']:,.{fmt0}f}" if z.get('tp2', 0) > 0 else ""))
            lines.append(f"  {z['note']}")
    else:
        lines.append(f"\n⚪ 当前无明确布局区间（信号冲突，等待分化）")

    # 关键价位核对表（苏摩核对用）
    liq_wall    = float(ctx.get('liq_wall', 0) or 0)
    liq_pool    = float(ctx.get('liq_pool', 0) or 0)
    swing_h     = float(ctx.get('swing_high', 0) or 0)
    swing_l     = float(ctx.get('swing_low', 0) or 0)
    asia_h      = float(ctx.get('smc_asia_high', 0) or 0)
    asia_l      = float(ctx.get('smc_asia_low', 0) or 0)
    bear_ob_top = float(ctx.get('smc_strong_bear_ob_top', 0) or 0)
    lines.append(f"\n📊 关键价位（原始数据源）:")
    lines.append(f"  清算墙↑: ${liq_wall:,.{fmt0}f}  清算池↓: {('$'+f'{liq_pool:,.{fmt0}f}') if liq_pool else '无'}")
    lines.append(f"  Swing H: ${swing_h:,.{fmt0}f}  Swing L: ${swing_l:,.{fmt0}f}")
    if asia_h:
        lines.append(f"  亚盘 H: ${asia_h:,.{fmt0}f}  L: ${asia_l:,.{fmt0}f}")
    if bear_ob_top:
        lines.append(f"  Bear OB({ctx.get('smc_strong_bear_ob_pct', 0):.0f}%): "
                     f"${ctx.get('smc_strong_bear_ob_bot', 0):,.{fmt0}f}~${bear_ob_top:,.{fmt0}f}")

    lines.append(f"\n🌿 姓赵不宣 | 不是建议")
    return '\n'.join(lines)


def run_predictor(sym: str, ctx: dict):
    """主入口 — 返回 dict，包含 direction/total_score/score_pct/card_text
    [FIX 2026-11-18] 原返回str导致brahma_flow_batch.py调用.get()报AttributeError
    调用方用 pred_card.get('direction') 而非直接解析字符串
    """
    scores = score_dimensions(ctx)
    total, pct, direction, ls, ss = calc_net_score(scores)
    card_text = format_predictor_card(sym, ctx)
    return {
        'direction':   direction,
        'total_score': total,
        'score_pct':   pct,
        'card_text':   card_text,
    }
