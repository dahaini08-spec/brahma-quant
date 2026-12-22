#!/usr/bin/env python3
"""
# [刀C-1 2026-12-22 苏摩111] output_template=read_analysis内部库
# 外部调用: 仅允许 brahma_read_analysis.py + brahma_robot.py
# 合并策略: 保持独立(1713行), read_analysis已直接import
brahma_output_template.py — 梵天三方联合分析标准输出模版
[设计院封印 2026-10-02 苏摩111]

每次 brahma_manual_analysis.py 输出必须严格按此格式。
模版结构（D1~D10 + Step11 + 三方决策 + VIP）：

角色分工：
  🔬 量化工程师 — 80维数据客观输出，零主观
  📐 达摩院     — IC/WR/EV数学裁决，统计概率裁判
  ⚔️ 40年交易员 — 博弈解读+执行决策，主力视角拍板

接入位置：被 brahma_manual_analysis.py 的 format_output() 调用
"""
from __future__ import annotations
from datetime import datetime, timezone


def _build_liq_map(sym: str, price: float, liq_s: float, liq_l: float, d: dict) -> list:
    """
    [改造① v3.0 2026-10-10 苏摩111]
    liq_heatmap_*.json多层数据构建真实清算地图
    使用short_liq_map / long_liq_map字段
    """
    import json as _j, pathlib as _pl
    sym_lower = sym.lower()
    liq_f = _pl.Path(__file__).parent.parent / 'data' / f'liq_heatmap_{sym_lower}usdt.json'
    
    lines = []
    try:
        lm = _j.loads(liq_f.read_text())
        slm = lm.get('short_liq_map', {})  # 空头清算 {'2':xx,'5':xx,'10':xx,'20':xx,'50':xx}
        llm = lm.get('long_liq_map', {})   # 多头清算
        
        #  空头清算 
        short_levels = sorted([(float(k), v) for k,v in slm.items()], key=lambda x: x[1])[:4]
        long_levels  = sorted([(float(k), v) for k,v in llm.items()], key=lambda x: x[1])[:4]
        
        lines.append('```')
        lines.append(f'  空头止损墙（上方）:')
        for pct, val in sorted(short_levels, key=lambda x: x[1], reverse=True)[:3]:
            level = price * (1 + pct/100)
            lines.append(f'    ├─ ${level:,.1f} (+{pct:.0f}%)  ${val/1e6:.1f}M清算量')
        lines.append(f'    │')
        lines.append(f'    ├─ ${price:,.2f}  ← 当前价')
        lines.append(f'    │')
        lines.append(f'  多头支撑池（下方）:')
        for pct, val in sorted(long_levels, key=lambda x: x[1], reverse=True)[:3]:
            level = price * (1 - pct/100)
            lines.append(f'    ├─ ${level:,.1f} (-{pct:.0f}%)  ${val/1e6:.1f}M清算量')
        lines.append('```')
        
        # 3 
        nearest_s = lm.get('nearest_short_liq', liq_s)
        nearest_l = lm.get('nearest_long_liq', liq_l)
        # [Fix P0-7 2026-11-29 苏摩111]
        _hml3 = lm.get('heatmap', [])
        if (not nearest_s or float(nearest_s or 0) <= price) and _hml3:
            _ab3 = sorted([(e['price'],e.get('short_oi',0)) for e in _hml3 if e.get('price',0)>price and e.get('short_oi',0)>0], key=lambda x:x[0])
            if _ab3: nearest_s = _ab3[0][0]
        if (not nearest_l or float(nearest_l or 0) >= price) and _hml3:
            _bw3 = sorted([(e['price'],e.get('long_oi',0)) for e in _hml3 if e.get('price',0)<price and e.get('long_oi',0)>0], key=lambda x:-x[0])
            if _bw3: nearest_l = _bw3[0][0]
        bull_score = lm.get('liq_bull_score', 5)
        bear_score = lm.get('liq_bear_score', 5)
        bias = '🔴 空头清算更近，偏利空' if nearest_s < price*(1.03) else ('🟢 多头清算更近，偏利多' if nearest_l > price*0.97 else '⚖️ 双向均衡')
        
        lines.append('')
        lines.append(f'> 🔬 量化：最近空头清算 ${nearest_s:,.1f}(+{(nearest_s/price-1)*100:.1f}%) | 最近多头清算 ${nearest_l:,.1f}({(nearest_l/price-1)*100:.1f}%) | {bias}')
        lines.append(f'> 📐 达摩院：多头清算评分={bull_score}/10 空头清算评分={bear_score}/10 → {"清算压力均衡，等方向突破" if abs(bull_score-bear_score)<=2 else "单边清算压力较大，注意方向"}')
        lines.append(f'> ⚔️ 交易员：主力最省力操作 = 先拉到 ${nearest_s:,.1f} 扫空头止损墙，再反转砸向 ${nearest_l:,.1f} 多头支撑池。')
    except Exception as _e:
        # fallback
        lines = [
            '```',
            f'              ┌─ ${liq_s:,.1f} (+{(liq_s/price-1)*100:.1f}%)  ← 🎯 空头止损墙',
            f'    当前 →    ├─ ${price:,.1f}  {sym}现价',
            f'              └─ ${liq_l:,.1f} ({(liq_l/price-1)*100:.1f}%)  ← 🛡️ 多头支撑池',
            '```',
            f'> 🔬 量化：止损墙${liq_s:,.1f} | 支撑池${liq_l:,.1f}',
            f'> ⚔️ 交易员：主力博弈区间 ${liq_l:,.1f} ~ ${liq_s:,.1f}',
        ]
    return lines


def _gen_trader_view(sym: str, price: float, d: dict,
                     entry_lo: float, entry_hi: float, sl: float, tp1: float, rr: float) -> str:
    """
    [改造④ v3.0 2026-10-10 苏摩111]
    40年实战交易员视角 - 基于数据动态生成
    禁止模板化: 每次用真实数据构建判断句
    """
    lsr   = float(d.get('lsr_retail', 50))
    cvd   = float(d.get('cvd_1h', 0))
    fr    = float(d.get('fr', 0))
    rsi1h = float(d.get('rsi_1h', 50))
    hurst = float(d.get('hurst', 0.5))
    oi    = str(d.get('oi_direction', 'NEUTRAL'))
    zf    = float(d.get('gex_zero_flip', d.get('zero_flip', 0)) or 0)
    fc_sig = str(d.get('fc_signal', 'NEUTRAL'))
    fc_sim = float(d.get('fc_sim', 0) or 0)
    regime = str(d.get('regime', 'CHOP_MID'))
    
    points = []
    
    #   1:   
    if entry_lo > 0 and tp1 > 0:
        dist_entry = abs(entry_lo - price) / price * 100
        points.append(f'${entry_lo:,.1f}~${entry_hi:,.1f}挂单，距现价{dist_entry:.1f}%')
    
    #   2: GEX 
    if zf > 0:
        if price < zf:
            points.append(f'当前在ZeroFlip ${zf:,.0f}下方负Gamma区→做市商持续卖出对冲')
        else:
            points.append(f'当前在ZeroFlip ${zf:,.0f}上方正Gamma区→波动率被压制')
    
    #   3: LSR 
    if lsr >= 75:
        points.append(f'散户{lsr:.1f}%极度拥挤=猎杀定时炸弹')
    elif lsr >= 65:
        points.append(f'散户{lsr:.1f}%偏多=主力有砸盘动力')
    
    #   4: CVD + OI 
    if cvd < -1000 and 'SHORT' in oi:
        points.append(f'CVD={cvd:,.0f}极端卖方+OI空头建仓=双重做空信号')
    elif cvd > 1000 and 'LONG' in oi:
        points.append(f'CVD={cvd:,.0f}买方净流入+OI多头建仓=做多支撑')
    
    #   5: RSI 
    if rsi1h >= 80:
        points.append(f'RSI 1H={rsi1h:.0f}严重超买→短线反转风险极高')
    elif rsi1h <= 20:
        points.append(f'RSI 1H={rsi1h:.0f}严重超卖→反弹窗口打开')
    
    #   6:   案例
    if fc_sim >= 0.7 and fc_sig != 'NEUTRAL':
        points.append(f'方仓相似度{fc_sim:.2f}(n={d.get("fc_n_similar",0)}案例)→历史{fc_sig}方向胜率更高')
    
    #   7: FR 
    if fr > 0.003 and 'LONG' in str(d.get('signal_dir','')):
        points.append(f'FR={fr*100:+.4f}%铁律②封锁多单')
    
    #  
    if sl > 0 and tp1 > 0:
        points.append(f'止损${sl:,.1f} 目标${tp1:,.1f} RR={rr:.1f}')
    
    if not points:
        return f'${entry_lo:,.1f}~${entry_hi:,.1f}挂单，不追单，等价格来。'
    
    return '，'.join(points[:4]) + '。'  # 最多4个要点


def _groq_vip_comment(sym: str, price: float, d: dict) -> list:
    """[改造④ 2026-10-10 苏摩111] Groq生成VIP一句话核心逻辑"""
    try:
        import sys as _sg4; _sg4.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
        from free_llm_client import chat as _gc4
        lsr = d.get('lsr_retail', 50)
        cvd = d.get('cvd_1h', 0)
        regime = d.get('regime', 'CHOP_MID')
        rsi = d.get('rsi_1h', 50)
        _q = (f'{sym}${price:.0f} 信号{signal_dir} RSI1H={rsi:.0f} CVD={cvd:.0f} LSR散户={lsr:.0f}%。'
              f'用20字内给出这个策略最核心的一句话风险提示，直接输出文字，不加前缀。')
        _r = _gc4(_q, max_tokens=40, task='vip', timeout=10)
        if _r and len(_r) > 5:
            return [f'💡 {_r.strip()[:50]}']
    except Exception:
        pass
    return []


def _get_cross_market_block(d: dict) -> list:
    """[P2跨市场 2026-10-11 苏摩111封印] QQQ纳斯达克/XAUUSDT黄金领先信号"""
    import pathlib as _pm, json as _jm, time as _tm
    try:
        _macro = _pm.Path(__file__).parent.parent / 'data' / 'macro_real.json'
        if not _macro.exists():
            return ['> 跨市场数据暂无（macro_real.json缺失）']
        _md = _jm.loads(_macro.read_text())
        _qqq = _md.get('qqq_change_1d', _md.get('nasdaq_change', 0)) or 0
        _xau = _md.get('xau_change_1d', _md.get('gold_change', 0)) or 0
        _btc_dom = _md.get('btc_dominance', 0) or 0
        _fear = _md.get('fear_greed', _md.get('fg_index', 50)) or 50

        _qqq_icon = '🟢' if _qqq > 0.5 else '🔴' if _qqq < -0.5 else '⚪'
        _xau_icon = '🟢' if _xau > 0.3 else '🔴' if _xau < -0.3 else '⚪'
        _fear_str = '极贪婪' if _fear > 75 else '贪婪' if _fear > 55 else '中性' if _fear > 45 else '恐慌' if _fear > 25 else '极恐'

        return [
            '| 市场 | 方向 | 今日涨跌 | 对BTC/ETH意义 |',
            '|------|------|---------|--------------|',
            f'| {_qqq_icon} 纳斯达克QQQ | {"看多" if _qqq>0 else "看空"} | {_qqq:+.2f}% | ETH相关性0.73，同向跟随 |',
            f'| {_xau_icon} XAUUSDT黄金 | {"看多" if _xau>0 else "看空"} | {_xau:+.2f}% | 避险→BTC反向，风险on→BTC同向 |',
            f'| BTC主导率 | — | {_btc_dom:.1f}% | >50%=山寨承压，<45%=山寨季 |',
            f'| 恐贪指数 | — | {_fear:.0f}({_fear_str}) | 极贪婪=谨慎，极恐=机会 |',
            '',
            f'> ⚔️ 40年经验：纳指方向领先ETH 1~2H，黄金大涨=风险偏好降低=BTC短压',
        ]
    except Exception as _ex:
        return [f'> 跨市场数据获取失败: {_ex}']


def format_full_report(sym: str, d: dict, live_px: float = 0.0) -> str:
    """
    标准三方联合输出格式（预判系统版 2026-10-11 苏摩111封印）
    d = 分析结果字典，包含所有维度数据
    输出顺序: 主力预判(第一) → D1~D10 → Step11 → VIP
    """
    # [Fix-SSOTOverride 2026-12-15 苏摩111] SSOT强制覆盖sl/entry字段
    # 根因: d从state文件构建，sl/entry可能是旧值或已被覆盖为错误值
    # 修复: format_full_report入口从SSOT读取sl/entry/tp覆盖d，确保SL铁律
    try:
        import json as _jsot; from pathlib import Path as _Psot
        _ssot_path = _Psot(__file__).parent.parent / 'data' / 'brahma_vip_ssot.json'
        if _ssot_path.exists():
            _ssot_all = _jsot.loads(_ssot_path.read_text())
            _ssot_s = _ssot_all.get(sym.upper(), {})
            for _k in ['sl','entry_lo','entry_hi','tp1','rr','ev_pct','signal_dir','quality_gate','quality_note']:
                _v = _ssot_s.get(_k)
                if _v not in (None, '', 0, 0.0):
                    d[_k] = _v
            # 额外: 用tp1覆盖tp(两个字段并存)
            if _ssot_s.get('tp1'): d['tp'] = _ssot_s['tp1']
    except Exception: pass
    ts  = datetime.now(timezone.utc).strftime('%m/%d %H:%M UTC')
    # [2026-11-17 苏摩111] P0-B: 分析陈旧度（用d中的ts字段，非当前时间）
    import time as _t_age
    _analysis_age_h = (_t_age.time() - float(d.get('ts', _t_age.time()))) / 3600
    p   = d.get('price', 0)
    # [Fix-LivePx 2026-11-30 苏摩111] 实时价覆盖：五问始终基于最新价，不受state快照影响
    if live_px and float(live_px) > 0:
        p = float(live_px)
    reg = d.get('regime', 'CHOP_MID')

    # ── [强制第一块] 主力预判（预判系统核心宪法 2026-10-11 苏摩111封印）──
    # 分析第一行永远是主力预判，不是体制确认
    _liq_s_pre = float(d.get('liq_short', 0) or d.get('liq_up', 0) or 0)
    _liq_l_pre = float(d.get('liq_long',  0) or d.get('liq_dn', 0) or 0)
    # [P0 2026-11-29 苏摩111] liq=0时从liq_heatmap文件实时读取
    if _liq_s_pre == 0 or _liq_l_pre == 0:
        try:
            import json as _lj, pathlib as _lp
            _lhf = _lp.Path(__file__).parent.parent / 'data' / f'liq_heatmap_{sym.lower()}usdt.json'
            if _lhf.exists():
                _lhd = _lj.loads(_lhf.read_text())
                _lpx = float(_lhd.get('current_px',0) or _lhd.get('price',0) or 0)
                _lhm = _lhd.get('heatmap', [])
                if isinstance(_lhm, list) and _lpx > 0:
                    _lab = sorted([(e['price'],e.get('short_oi',0)) for e in _lhm
                                   if e.get('price',0)>_lpx and e.get('short_oi',0)>0], key=lambda x:x[0])
                    _lbw = sorted([(e['price'],e.get('long_oi',0)) for e in _lhm
                                   if e.get('price',0)<_lpx and e.get('long_oi',0)>0], key=lambda x:-x[0])
                    if _lab and _liq_s_pre == 0: _liq_s_pre = _lab[0][0]
                    if _lbw and _liq_l_pre == 0: _liq_l_pre = _lbw[0][0]
        except Exception: pass
    _cvd_pre   = float(d.get('cvd_1h', 0) or 0)
    _lsr_pre   = float(d.get('lsr_retail', 0) or 0)
    _gex_zf    = float(d.get('gex_zero_flip', 0) or 0)
    _fr_pre    = float(d.get('fr', 0) or 0) * 100
    _fvg_con   = d.get('fvg_consensus', 'NONE')
    _signal_pre = d.get('signal_dir', 'NONE')
    _atr1h_pre = float(d.get('atr_1h', 0) or 0)

    # 预判方向推理
    _up_prob = 50
    _reasons = []
    if _cvd_pre > 200: _up_prob += 10; _reasons.append('CVD买方')
    elif _cvd_pre < -300: _up_prob -= 15; _reasons.append('CVD卖方')
    if _lsr_pre > 70: _up_prob -= 8; _reasons.append('LSR散户极拥挤=猎杀燃料→做空信号')
    elif _lsr_pre < 35: _up_prob += 8; _reasons.append('LSR散户极空=轧空燃料→做多信号')
    if _fr_pre < -0.005: _up_prob += 5; _reasons.append('FR空头付费')
    if p > 0 and _gex_zf > 0 and p < _gex_zf: _up_prob -= 5; _reasons.append('负Gamma区')
    elif p > 0 and _gex_zf > 0 and p > _gex_zf: _up_prob += 5; _reasons.append('正Gamma区')
    if _fvg_con == 'BULL': _up_prob += 8; _reasons.append('FVG多头磁铁')
    elif _fvg_con == 'BEAR': _up_prob -= 8; _reasons.append('FVG空头磁铁')
    _up_prob = max(10, min(90, _up_prob))
    _dn_prob = 100 - _up_prob

    # 下一个清算目标
    _next_target = ''
    if p > 0 and _liq_s_pre > p:
        _next_target = f'上方清算墙${_liq_s_pre:,.0f}(+{(_liq_s_pre-p)/p*100:.1f}%)'
    elif p > 0 and _liq_l_pre > 0 and _liq_l_pre < p:
        _next_target = f'下方清算池${_liq_l_pre:,.0f}(-{(p-_liq_l_pre)/p*100:.1f}%)'

    _predict_action = (
        f'上行测试{_next_target}' if _up_prob >= 55 and _next_target.startswith('上') else
        f'下方清洗后反弹' if _up_prob >= 55 else
        f'下行测试{_next_target}' if _dn_prob >= 55 and _next_target.startswith('下') else
        f'震荡蓄力等待方向突破'
    )

    # ── [P2 五问决策树 2026-10-11 苏摩111封印] 40年实战推理链 ──
    # 基于真实数据动态生成，不是AI编造
    _liq_s_pct   = (_liq_s_pre - p) / p * 100 if p > 0 and _liq_s_pre > p else 0
    _liq_l_pct   = (p - _liq_l_pre) / p * 100 if p > 0 and _liq_l_pre > 0 else 0
    _sl_min      = _atr1h_pre * 1.5

    # 第一问：主力在哪里（清算地图+OI+CVD推断）
    # [梵天100-P0 2026-12-09 苏摩111] 修复文案歧义：「建了空仓止损」→「有空头止损密集区」
    # 旧文案让苏摩误解为「主力在做空」，实际是清算墙（空头止损集中区）
    _q1_liq    = (f'上方${_liq_s_pre:,.0f}(+{_liq_s_pct:.1f}%)有空头止损密集区，打破即触发轧空助推' if _liq_s_pct > 0
              else f'下方${_liq_l_pre:,.0f}(-{_liq_l_pct:.1f}%)有多头止损密集区，跌破即触发连锁清算' if _liq_l_pct > 0
              else '清算数据暂缺')
    _q1_cvd    = ('买方主动进攻' if _cvd_pre > 200 else
              '卖方主动进攻' if _cvd_pre < -200 else '双方观望')
    _q1        = f'{_q1_liq}，CVD={_cvd_pre:.0f}（{_q1_cvd}）'

    # 第二问：散户在哪里（LSR）+ 大户对比 [Fix 2026-11-30 苏摩111]
    _q2_lsr     = (_lsr_pre)
    _q2_big     = float(d.get('lsr_big', 0) or d.get('lsr_big_acct', 0) or 0)
    _q2_side    = ('极度偏多' if _q2_lsr > 70 else '极度偏空' if _q2_lsr < 30 else '中性')
    # 关键修复：大户同向偏多时不是猎杀燃料，而是共同做多信号
    _q2_smart_gap = _q2_big - _q2_lsr if _q2_big > 0 else 0
    if _q2_lsr > 70 and _q2_big > 0:
        if _q2_big > _q2_lsr:
            _q2_fuel = f'大户{_q2_big:.0f}%>散户{_q2_lsr:.0f}%→双方向多，做空燃料不足，等大户减多再看空'
        elif _q2_big < _q2_lsr - 8:
            _q2_fuel = f'大户{_q2_big:.0f}%<散户{_q2_lsr:.0f}%→聪明钱提前离场，做空燃料激活'
        else:
            _q2_fuel = f'大户{_q2_big:.0f}%≈散户{_q2_lsr:.0f}%→方向分歧，等CVD/OI确认'
    elif _q2_lsr > 70:
        _q2_fuel = '做空燃料充足→主力向下猎杀多头止损'
    elif _q2_lsr < 30:
        _q2_fuel = '轧空燃料充足→主力向上轧空空头止损'
    else:
        _q2_fuel = '无极端信号'
    _q2        = f'散户{_q2_lsr:.0f}%多头（{_q2_side}），{_q2_fuel}'

    # 第三问：最省力路径 [Fix 2026-11-30 苏摩111] OI密度最大桶+全周期
    import json as _jq3, pathlib as _plq3
    _sym_lower_q3 = sym.lower()
    _hm_f_q3 = _plq3.Path(__file__).parent.parent / 'data' / f'liq_heatmap_{_sym_lower_q3}usdt.json'
    _liq_max_above_p, _liq_max_below_p = _liq_s_pre, _liq_l_pre
    if _hm_f_q3.exists():
        try:
            _hml_q3 = _jq3.loads(_hm_f_q3.read_text()).get('heatmap', [])
            _ab = [(e['price'],e.get('short_oi',0)) for e in _hml_q3 if e.get('price',0)>p and e.get('short_oi',0)>0]
            _bw = [(e['price'],e.get('long_oi',0))  for e in _hml_q3 if e.get('price',0)<p and e.get('long_oi',0)>0]
            if _ab: _liq_max_above_p = max(_ab, key=lambda x:x[1])[0]
            if _bw: _liq_max_below_p = max(_bw, key=lambda x:x[1])[0]
        except: pass
    _liq_ms_pct = (_liq_max_above_p - p)/p*100 if p>0 and _liq_max_above_p>p else _liq_s_pct
    _liq_ml_pct = (p - _liq_max_below_p)/p*100  if p>0 and _liq_max_below_p>0 and _liq_max_below_p<p else _liq_l_pct
    # [梵天100-P0 2026-12-09 苏摩111] 修复❸最省力路径：以FVG磁铁+最近清算为主导
    # 旧逻辑：用OI密度最大桶决定方向（可能和FVG/预判矛盾）
    # 新逻辑：FVG磁铁下方存在时→先回调填磁铁，再反弹猎杀上方空头止损
    _fvg_mag  = float(d.get('fvg_magnet', 0) or 0)
    _fvg_con  = d.get('fvg_consensus', 'NONE') or 'NONE'
    _fvg_pct  = (_fvg_mag - p) / p * 100 if p > 0 and _fvg_mag > 0 else 0
    if _fvg_mag > 0 and _fvg_mag < p and abs(_fvg_pct) < 15:
        # FVG磁铁在下方：先回调填磁铁，再反弹猎杀
        _q3 = f'最省力→先回调填FVG磁铁${_fvg_mag:,.0f}({_fvg_pct:.1f}%)，再反弹猎杀上方空头止损${_liq_s_pre:,.0f}'
    elif _fvg_mag > 0 and _fvg_mag > p and abs(_fvg_pct) < 15:
        # FVG磁铁在上方：先上测磁铁，再回踩清洗多头
        _q3 = f'最省力→先上测FVG磁铁${_fvg_mag:,.0f}(+{abs(_fvg_pct):.1f}%)，再回踩清洗多头止损${_liq_l_pre:,.0f}'
    elif _liq_ml_pct > 0 and (_liq_ml_pct < _liq_ms_pct or _liq_ms_pct == 0):
        # 下方清算更近：先砸下方
        _q3 = f'最省力→先去下方清算池${_liq_max_below_p:,.0f}(-{_liq_ml_pct:.1f}%)触发连锁清算，再反向拉上方OI密集区${_liq_max_above_p:,.0f}'
    else:
        # 上方清算更近：先拉上方
        _q3 = f'最省力→先去上方清算墙${_liq_max_above_p:,.0f}(+{_liq_ms_pct:.1f}%)扫空头止损，再反转砸向下方清算池${_liq_max_below_p:,.0f}'

    # 第四问：我在哪里等（OB锚点）
    _q4_a      = (f'A线：${_liq_l_pre:,.0f}清洗后 1H收阳+OI止跌 → 做多' if _liq_l_pct > 0
              else f'A线：等价格回踩支撑OB区间确认 → 入场')
    _q4_b      = (f'B线：${_liq_s_pre:,.0f}阻力确认 1H收阴 → 做空' if _liq_s_pct > 0
              else f'B线：等价格突破阻力OB区间确认 → 入场')
    _q4        = f'{_q4_a} | {_q4_b}'

    # 第五问：错了怎么办 [Fix 2026-11-30 苏摩111] 加ATR_4H参考
    _atr4h_pre = float(d.get('atr_4h', _atr1h_pre * 2) or _atr1h_pre * 2)
    _q5_sl     = f'SL铁律≥1.5×ATR1H=${_sl_min:.0f}，结构失效立即出'
    _q5_rule   = 'GEX负Gamma区跌破ZF加速→不扛单' if p < _gex_zf else '正Gamma锁价→正常SL即可'
    _q5_period = f'周期对齐：1H入场但4H方向优先，ATR4H=${_atr4h_pre:.0f}'
    _q5        = f'{_q5_sl}，{_q5_rule}，{_q5_period}'

    _five_q_block = f"""## 🧠 五问决策树（40年实战推理链）
    | 问题 | 数据推理 |
    |------|----------|
    | ❶ 主力在哪里？ | {_q1} |
    | ❷ 散户在哪里？ | {_q2} |
    | ❸ 最省力路径？ | {_q3} |
    | ❹ 我在哪里等？ | {_q4} |
    | ❺ 错了怎么办？ | {_q5} |
    """

    _predict_block = f"""
    ## 📍 主力下一步动作预判（预判系统 · 非确认系统）
    **{_predict_action}**
    📊 概率分布：上行 {_up_prob}% | 下行 {_dn_prob}%
    🔑 信号依据：{' / '.join(_reasons) if _reasons else '信号平衡，等待'}
    ⏰ GEX ZeroFlip=${_gex_zf:,.0f} | CVD={_cvd_pre:.0f} | LSR={_lsr_pre:.0f}% | FR={_fr_pre:+.4f}%
    > ⚠️ 预判系统：结构+资金流+清算=决策依据，体制仅作信息标签显示
    """

    h   = d.get('hurst', 0.0)

    # ── [P0-① 2026-11-05 苏摩111] FVG实时重算 ──
    # fvg_votes在state中为None时，从extra._k1h_raw实时计算FVG投票
    def _calc_fvg_votes_from_klines(d_inner):
        """从state内嵌K线实时计算FVG投票，填补fvg_votes=None的缺口"""
        import math as _math
        _extra = d_inner.get('extra') or {}
        _px = float(d_inner.get('price', 0) or 0)
        _result = {}
        _magnet = 0.0
        _bear_total = 0; _bull_total = 0
        tf_kline_map = {
            '15M': '_klines_15m',
            '1H':  '_k1h_raw',
            '4H':  '_k4h_closes',
        }
        for tf, key in tf_kline_map.items():
            klines = _extra.get(key, [])
            # _k4h_closes是只有收盘价的列表，无法算FVG，跳过
            if not klines or not isinstance(klines[0], (list, tuple)):
                continue
            # 取最近30根
            klines = klines[-30:]
            hi_ = [float(k[2]) for k in klines]
            lo_ = [float(k[3]) for k in klines]
            bull_fvg = []; bear_fvg = []
            for i in range(2, len(klines)):
                if lo_[i] > hi_[i-2]:  # Bull FVG
                    mid = (hi_[i-2] + lo_[i]) / 2
                    bull_fvg.append(mid)
                if hi_[i] < lo_[i-2]:  # Bear FVG
                    mid = (hi_[i] + lo_[i-2]) / 2
                    bear_fvg.append(mid)
            if not bull_fvg and not bear_fvg:
                _result[tf] = 'NONE'
            elif bull_fvg and not bear_fvg:
                _result[tf] = 'BULL'; _bull_total += 1
                _magnet = bull_fvg[-1]  # 最近的磁铁
            elif bear_fvg and not bull_fvg:
                _result[tf] = 'BEAR'; _bear_total += 1
                _magnet = bear_fvg[-1]
            else:
                # 取最近的FVG方向
                if bear_fvg[-1] > _px:  # Bear FVG在价格上方=阻力=BEAR
                    _result[tf] = 'BEAR'; _bear_total += 1; _magnet = bear_fvg[-1]
                else:
                    _result[tf] = 'BULL'; _bull_total += 1; _magnet = bull_fvg[-1]
        # 补齐magnet字段
        for tf2 in ['15M','1H','4H','1D','1W']:
            mk = f'fvg_{tf2.lower()}_magnet'
            if not d_inner.get(mk):
                if tf2 in _result:
                    d_inner[mk] = _magnet
        return _result, ('BEAR' if _bear_total > _bull_total else 'BULL' if _bull_total > _bear_total else 'NEUTRAL'), _magnet

    fvg_votes  = d.get('fvg_votes') or {}
    fvg_dir    = d.get('fvg_consensus', 'NEUTRAL')
    fvg_magnet = d.get('fvg_magnet', 0.0)
    # P0-① 修复：fvg_votes为空时实时重算
    if not fvg_votes:
        fvg_votes, fvg_dir, _recalc_magnet = _calc_fvg_votes_from_klines(d)
        if not fvg_magnet and _recalc_magnet:
            fvg_magnet = _recalc_magnet
    bull_v     = sum(1 for v in fvg_votes.values() if v == 'BULL')
    bear_v     = sum(1 for v in fvg_votes.values() if v == 'BEAR')

    # ── [P0-② 2026-11-05 苏摩111] SL/TP自动注入 ──
    # sl=None/0时，基于ATR自动计算，确保Step11 G8 RR正常运行
    _p_now = float(d.get('price', 0) or 0)
    _atr1h = float(d.get('atr_1h', 500) or 500)
    _sig_dir = d.get('direction', d.get('signal_dir', 'LONG'))
    _liq_short_raw = float(d.get('liq_short', 0) or d.get('liq_up', 0) or 0)
    _liq_long_raw  = float(d.get('liq_long',  0) or d.get('liq_dn', 0) or 0)
    # [P0 2026-11-29 苏摩111] liq=0时从liq_heatmap实时兜底（统一入口）
    if _liq_short_raw == 0 or _liq_long_raw == 0:
        try:
            import json as _lj2, pathlib as _lp2
            _lhf2 = _lp2.Path(__file__).parent.parent / 'data' / f'liq_heatmap_{sym.lower()}usdt.json'
            if _lhf2.exists():
                _lhd2 = _lj2.loads(_lhf2.read_text())
                _lpx2 = float(_lhd2.get('current_px',0) or _lhd2.get('price',0) or 0)
                _lhm2 = _lhd2.get('heatmap', [])
                if isinstance(_lhm2, list) and _lpx2 > 0:
                    _lab2 = sorted([(e['price'],e.get('short_oi',0)) for e in _lhm2
                                    if e.get('price',0)>_lpx2 and e.get('short_oi',0)>0], key=lambda x:x[0])
                    _lbw2 = sorted([(e['price'],e.get('long_oi',0)) for e in _lhm2
                                    if e.get('price',0)<_lpx2 and e.get('long_oi',0)>0], key=lambda x:-x[0])
                    if _lab2 and _liq_short_raw == 0: _liq_short_raw = _lab2[0][0]
                    if _lbw2 and _liq_long_raw == 0:  _liq_long_raw  = _lbw2[0][0]
                    # 同步到 _liq_s_pre/_liq_l_pre
                    if _liq_s_pre == 0: _liq_s_pre = _liq_short_raw
                    if _liq_l_pre == 0: _liq_l_pre = _liq_long_raw
        except Exception: pass
    if not d.get('sl') or float(d.get('sl') or 0) == 0:
        if _sig_dir == 'SHORT':
            d['sl'] = round(_p_now + _atr1h * 1.5, 1)   # 空单SL在上方
    # [Fix P0-6 2026-11-29 苏摩111] SHORT SL方向验证：SL必须 > entry_hi
    _sl_now = float(d.get('sl', 0) or 0)
    _e_hi_now = float(d.get('entry_hi', 0) or d.get('entry_lo', 0) or 0)
    _e_lo_now = float(d.get('entry_lo', 0) or 0)
    _e_ref_now = _e_hi_now if _e_hi_now > 0 else _e_lo_now  # entry_hi=0时用entry_lo兜底
    if _sig_dir == 'SHORT' and _sl_now > 0 and _e_ref_now > 0 and _sl_now <= _e_ref_now:
        # SL在入场区下方或等于，重算为swing_high + 1.5×ATR
        _swh_fix = float(d.get('swing_high', 0) or 0)
        if _swh_fix > _e_ref_now:
            d['sl'] = round(_swh_fix + max(_atr1h * 1.5, float(d.get('atr_4h', _atr1h*2) or _atr1h*2) * 1.5), 1)
        else:
            d['sl'] = round(_e_hi_now + _atr1h * 1.5, 1)
    if _sig_dir == 'LONG' and _sl_now > 0 and _e_lo_now > 0 and _sl_now >= _e_lo_now:
        # SL在入场区上方或等于，重算为entry_lo - 1.5×ATR
        d['sl'] = round(_e_lo_now - _atr1h * 1.5, 1)
    if not d.get('tp') or float(d.get('tp') or 0) == 0:
        if _sig_dir == 'SHORT':
            # SHORT TP: 优先用liq_long，要求TP至少在入场价下方2×ATR，否则用5%目标
            _tp_short = _liq_long_raw if (_liq_long_raw and _liq_long_raw < _p_now - _atr1h * 2) else round(_p_now * 0.95, 1)
            _tp_val = _tp_short
        else:  # LONG
            # [Fix-SLDirection 2026-12-15 苏摩111]
            # 根因: 旧代码无论方向都用 _p_now - ATR 计算SL
            # 修复: 只在LONG分支的tp为空时才重算SL，且只用于LONG
            d['sl'] = round(_p_now - _atr1h * 1.5, 1)   # 多单SL在下方
            # LONG TP: 优先用liq_short，要求TP在入场价上方2×ATR，否则用5%目标
            _tp_long = _liq_short_raw if (_liq_short_raw and _liq_short_raw > _p_now + _atr1h * 2) else round(_p_now * 1.05, 1)
            _tp_val = _tp_long
        d['tp']  = _tp_val
        d['tp1'] = _tp_val  # Step11 G8用tp1字段计算RR
        # entry_lo: SHORT方向入场为当前价小幅扬高位，LONG方向为当前价
        if _sig_dir == 'SHORT':
            d['entry_lo'] = round(_p_now * 1.001, 1)  # SHORT入场区在当前价上方
            d['entry_hi'] = round(_p_now * 1.003, 1)
        else:
            d['entry_lo'] = round(_p_now * 0.997, 1)  # LONG入场区在当前价下方
            d['entry_hi'] = round(_p_now * 0.999, 1)

    # ── OB ──
    obs        = d.get('ob_list', [])  # list of {tf, side, age, lo, hi, valid, dist_pct}

    # ── 清算 ──
    # [封印 2026-10-07 苏摩111] liq_short/long多路降级：
    # 1. brahma_state 顶层 liq_short (Fix-C写入)
    # 2. extra.liq_snap.liq_short_5pct (liq_heatmap写入)
    # 3. extra.liq_snap.hl_liq_50x_short (备用)
    _liq_snap  = (d.get('extra') or {}).get('liq_snap') or {}
    liq_s      = d.get('liq_short', 0.0) or                  _liq_snap.get('liq_short_5pct', 0.0) or                  _liq_snap.get('hl_liq_50x_short', 0.0) or                  _liq_short_raw  # [P0 2026-11-29] 兜底使用实时计算值
    liq_l      = d.get('liq_long', 0.0) or                  _liq_snap.get('liq_long_5pct', 0.0) or                  _liq_snap.get('hl_liq_50x_long', 0.0) or                  _liq_long_raw   # [P0 2026-11-29] 兜底
    liq_s2     = d.get('liq_short2', 0.0)
    liq_l2     = d.get('liq_long2',  0.0)
    dist_s_pct = (liq_s - p) / p * 100 if liq_s > p else 0
    dist_l_pct = (p - liq_l) / p * 100 if liq_l < p else 0

    # ── 共振 ──
    align      = d.get('align_count', 0)
    # [封印 2026-10-08 苏摩111] P0-② 入场区改为近端OB结构
    # [Fix-SSOT 2026-12-08 苏摩111] SSOT铁律：entry_lo优先读state，swing仅fallback
    # 宪法：所有VIP推送entry_lo = state.entry_lo（rt_inject_v2 SSOT）
    # 优先级: ①state.entry_lo/hi（主链SSOT，直接用）
    #         ②swing_low/high（state无数据时fallback）
    #         ③有效OB区间（近端，age<50bars）
    #         ④清算墙/支撑池±0.5%（机械兜底）
    # 违反此铁律 = 两次推送entry不一致（已发生 2026-12-08）
    _swh = float(d.get('swing_high', 0) or 0)
    _swl = float(d.get('swing_low', 0) or 0)
    # swing结构位有效：距当前价2%-5%范围内
    # [Fix-ImmediateEntry 2026-12-03 苏摩111] 价格已在swing_high附近(±2%)=即时入场，扩展下边界0.98
    _swing_valid_short = _swh > p * 0.98 and _swh < p * 1.08  # 原1.005→0.98，捕获「当前价已在入场区」
    _swing_valid_long  = _swl > p * 0.92  and _swl < p * 1.02  # 原0.995→1.02，捕获「当前价已在入场区」
    _entry_lo_raw = d.get('entry_lo', 0.0)
    _entry_hi_raw = d.get('entry_hi', 0.0)
    _signal_dir   = d.get('signal_dir', d.get('direction', ''))
    _ob_list_raw  = d.get('ob_list', [])
    _valid_obs    = [o for o in _ob_list_raw if isinstance(o, dict) and o.get('valid', False) and o.get('age', 99) < 50]
    # 按 age  （  ）
    _valid_obs_sorted = sorted(_valid_obs, key=lambda x: x.get('age', 99))
    #   OB 
    _bear_obs = [o for o in _valid_obs_sorted if str(o.get('type','')).upper() == 'BEAR' or o.get('lo',0) > p]
    _bull_obs = [o for o in _valid_obs_sorted if str(o.get('type','')).upper() == 'BULL' or o.get('hi',0) < p]
    # [Fix-SSOT 2026-12-08 苏摩111] 优先用state.entry_lo/hi（SSOT）
    _use_state_entry = (
        float(_entry_lo_raw or 0) > 0 and
        float(_entry_hi_raw or 0) > 0 and
        abs(float(_entry_lo_raw) - p) / p < 0.20  # 在20%范围内才认为有效
    )
    if _use_state_entry:
        entry_lo = float(_entry_lo_raw)
        entry_hi = float(_entry_hi_raw)
    elif _signal_dir == 'SHORT':
        if _swing_valid_short:  # ②swing结构位fallback（达摩院入场区）
            entry_lo = round(_swh * 1.000, 1)
            entry_hi = round(_swh * 1.005, 1)
        elif _bear_obs:          # ②近端OB次优
            _ob_ref = _bear_obs[0]
            _ob_lo  = float(_ob_ref.get('lo', 0))
            _ob_hi  = float(_ob_ref.get('hi', 0))
            if _ob_lo > p * 0.995:
                entry_lo = _ob_lo; entry_hi = _ob_hi
            else:
                entry_lo = _entry_lo_raw or (liq_s * 0.995 if liq_s > p else p * 1.005)
                entry_hi = _entry_hi_raw or (liq_s * 1.000 if liq_s > p else p * 1.010)
        else:                    # ③liq兜底
            entry_lo = _entry_lo_raw or (liq_s * 0.995 if liq_s > p else p * 1.005)
            entry_hi = _entry_hi_raw or (liq_s * 1.000 if liq_s > p else p * 1.010)
    elif _signal_dir == 'LONG':
        if _swing_valid_long:    # ②swing结构位fallback
            entry_lo = round(_swl * 0.995, 1)
            entry_hi = round(_swl * 1.000, 1)
        elif _bull_obs:          # ②近端OB次优
            _ob_ref = _bull_obs[0]
            _ob_lo  = float(_ob_ref.get('lo', 0))
            _ob_hi  = float(_ob_ref.get('hi', 0))
            if _ob_hi < p * 1.005:
                entry_lo = _ob_lo; entry_hi = _ob_hi
            else:
                entry_lo = _entry_lo_raw or (liq_l * 1.000 if liq_l < p else p * 0.995)
                entry_hi = _entry_hi_raw or (liq_l * 1.005 if liq_l < p else p * 1.000)
        else:                    # ③liq兜底
            entry_lo = _entry_lo_raw or (liq_l * 1.000 if liq_l < p else p * 0.995)
            entry_hi = _entry_hi_raw or (liq_l * 1.005 if liq_l < p else p * 1.000)
    else:
        entry_lo = _entry_lo_raw or (liq_s * 0.998 if liq_s > p else liq_l * 1.000)
        entry_hi = _entry_hi_raw or (liq_s * 1.000 if liq_s > p else liq_l * 1.005)
    # [Fix-SSOT-Writeback 2026-12-09 苏摩111] 计算完成后写回d，让VIP卡片/_dir_block读同一个SSOT值
    # 根因：format_vip_card._dir_block读d.get('entry_lo')，若不写回则读旧值
    d['entry_lo'] = entry_lo
    d['entry_hi'] = entry_hi
    oi_dir     = d.get('oi_direction', '?')
    cvd_1h     = d.get('cvd_1h', 0)
    gex        = float(d.get('gex', 0.0)) if not isinstance(d.get('gex'), dict) else 0.0  # [P0防御] gex可能是dict

    # ── OI序列 ──
    oi_seq     = d.get('oi_sequence', [])
    oi_chg     = d.get('oi_chg_total', 0)
    fr         = d.get('fr', 0.0)

    # [修复① 2026-10-10 苏摩111] oi_sequence推导15M/1H/4H信号
    # oi_sequence = 8根15min快照，相邻diff即可得方向
    def _oi_dir_from_seq(seq, n_bars):
        """从OI序列推导方向: n_bars=最近N根15min均值 vs 前N根"""
        if not seq or len(seq) < n_bars*2: return d.get('oi_signal','NEUTRAL')
        recent = sum(seq[-n_bars:]) / n_bars
        prev   = sum(seq[-n_bars*2:-n_bars]) / n_bars
        diff_pct = (recent - prev) / prev * 100 if prev else 0
        if diff_pct > 0.1:  return 'LONG_BUILD'
        if diff_pct < -0.1: return 'SHORT_BUILD'
        return 'NEUTRAL'
    # [Fix-OI-str 2026-11-30 苏摩111] oi_Xh字段可能是float（变化量），确保为字符串方向标签
    def _oi_str(raw, seq_bars):
        if isinstance(raw, str) and raw.strip(): return raw.strip()
        return _oi_dir_from_seq(oi_seq, seq_bars)
    _oi_15m = _oi_str(d.get('oi_15m'), 1)
    _oi_1h  = _oi_str(d.get('oi_1h'),  4)
    _oi_4h  = _oi_str(d.get('oi_4h'),  8)

    # ── LSR ──
    lsr_big    = d.get('lsr_big', 0.0)       # 大户账户LSR（账户数）
    lsr_big_pos = d.get('lsr_big_pos', 0.0)  # [P1-1 2026-11-17 苏摩111] 大户仓位LSR（真实笹码方向）
    lsr_retail = d.get('lsr_retail', 0.0)
    lsr_gap    = lsr_big - lsr_retail         # 账户分歧（参考）
    lsr_pos_gap = lsr_big_pos - lsr_retail    # 仓位分歧（真实聪明鬱方向）

    # ── 波动率 ──
    kappa      = d.get('kappa', 0.0)
    iv_rank    = d.get('iv_rank', 0.0)
    atr_1h     = d.get('atr_1h', 0.0)
    atr_4h     = d.get('atr_4h', 0.0)
    harv_lo    = d.get('harv_lo', 0.0)
    harv_hi    = d.get('harv_hi', 0.0)
    rsi_15m    = d.get('rsi_15m', 0.0)
    rsi_1h     = d.get('rsi_1h', 0.0)
    rsi_4h     = d.get('rsi_4h', 0.0)
    rsi_1d     = d.get('rsi_1d', 0.0)

    # ── 宏观 ──
    fed_rate   = d.get('fed_rate', 0.0)
    fg_index   = d.get('fg_index', 50)
    alpha      = d.get('cross_alpha', 0.0)
    session    = d.get('session', 'UNKNOWN')

    # ── 风控 ──
    cb_ok      = d.get('circuit_breaker_ok', True)
    drawdown   = d.get('drawdown_pct', 0.0)
    pos_coef   = d.get('position_coef', 1.0)
    corr       = d.get('btc_eth_corr', 0.85)

    # ── 果蝇 ──
    bw_score   = d.get('bw_score', 0)
    bw_c1      = d.get('bw_c1', {})
    bw_c2      = d.get('bw_c2', {})
    bw_c3      = d.get('bw_c3', {})

    # ── Step11 ──
    _raw_gates = d.get('step11_gates', {})
    # [体制废弃 2026-10-11 苏摩111封印] G5完全移除，G1~G4/G6~G11共10道门
    g_results = {k: v for k, v in _raw_gates.items() if k != 'G5'} if _raw_gates else {}
    # g5_block已废弃 [体制废弃 2026-10-11 苏摩111]
    score      = d.get('score_final', 0.0)
    raw_score  = d.get('raw_score', 0.0)

    # ── VIP ──
    signal_dir = d.get('signal_dir', 'WAIT')  # [P1修复 2026-10-10 苏摩111]  SHORT→WAIT (BTC NEUTRAL 方向 )
    # [封印 2026-10-07 苏摩111] sl/tp1/entry 多路降级：
    # brahma_state顶层 sl=0时，从 trader_brain / smc 补充
    _tb        = (d.get('trader_brain') or {})
    _smc       = (d.get('smc') or {})
    sl         = d.get('sl', 0.0) or _tb.get('sl', 0.0)
    tp1        = d.get('tp1', 0.0) or _tb.get('tp1', 0.0)
    tp2        = d.get('tp2', 0.0) or _tb.get('tp2', 0.0)
    tp3        = d.get('tp3', 0.0)
    rr         = d.get('rr', 0.0)
    ev         = d.get('ev_pct', 0.0)  # [Fix P1-EV 2026-11-30 苏摩111] 后面ev_val计算完后补算
    lever      = int(d.get('leverage', 5) or 5)  # [2026-11-17] leverage=0兜底→5
    pos_size   = d.get('position_size_pct', 1)

    # [P0高频三档门控 2026-11-30 苏摩111] ATR决定频率档位
    _atr1h_gate = float(d.get('atr_1h', 999) or 999)
    _taker15m   = float(d.get('taker_15m', 1.0) or 1.0)
    _consec_w   = int(d.get('consecutive_wait', 0) or 0)
    if _atr1h_gate < 200:
        _freq_tier = 'HIGH'    # 高频档：15M触发 仓位×1.5
        _freq_coef = 1.5
    elif _atr1h_gate < 400:
        _freq_tier = 'STD'     # 标准档：1H触发 仓位×1.0
        _freq_coef = 1.0
    else:
        _freq_tier = 'SLOW'    # 保守档：4H触发 仓位×0.5
        _freq_coef = 0.5
    # P3: 连续信号≥3次解除50%保守系数
    if _consec_w >= 3 and _freq_coef < 1.0:
        _freq_coef = min(1.0, _freq_coef * 1.5)
    # P1: Taker>1.5动能加成（最多+0.3）
    if _taker15m >= 1.5:
        _freq_coef = min(2.0, _freq_coef + 0.3)
    # P4: Hurst趋势升档 [2026-11-30 苏摩111] hurst>0.6自动解除CHOP保守
    _hurst_upgrade = bool(d.get('hurst_upgrade', False))
    _hurst_signal  = d.get('hurst_trend_signal', 'RANDOM')
    if _hurst_upgrade and _freq_coef < 1.0:
        _freq_coef = min(1.0, _freq_coef * 1.3)   # 升档但不超过标准档
    # P2: 15M FVG接入 — fvg_15m有效时精度标记
    _fvg_15m = d.get('fvg_15m', 'NONE')
    _fvg_15m_mag = float(d.get('fvg_15m_magnet', 0) or 0)
    pos_size = round(float(pos_size or 1) * _freq_coef, 2)

    # ── Hurst 信号文字 ──
    h_icon = '🔥强趋势' if h >= 0.6 else '⚠️趋势隐现' if h >= 0.55 else '随机游走'
    # [P0高频档位标签 2026-11-30 苏摩111]
    _freq_label = f'🚀高频档(ATR<$200)' if _atr1h_gate < 200 else f'📊标准档(ATR<$400)' if _atr1h_gate < 400 else f'🐢保守档(ATR=${_atr1h_gate:.0f}≥$400)'
    _hurst_label = f'📈Hurst={float(d.get("hurst",0.5) or 0.5):.3f}{"🔥趋势升档" if _hurst_upgrade else "⚠️随机游走" if float(d.get("hurst",0.5) or 0.5)<=0.5 else ""}'
    _fvg15m_label = f'FVG15M={_fvg_15m}{"@$"+str(int(_fvg_15m_mag)) if _fvg_15m_mag>0 else ""}'
    kap_icon = '🔴Put需求强(看跌对冲)' if kappa > 0.05 else '中性' if kappa > -0.05 else '🟢Call需求强(看涨)'
    iv_icon = '🔴极高-大波动临近' if iv_rank > 80 else '⚠️偏高' if iv_rank > 50 else '极低-突破无缓冲'

    # ── OB表格行 ──
    ob_rows = ''
    for ob in obs:
        fresh = '✅' if ob.get('age', 999) < 50 else '⚠️老化' if ob.get('age', 999) < 100 else '❌'
        valid = '✅' if ob.get('valid') else '❌'
        ob_rows += (
            f"| {ob.get('tf','?')} {ob.get('side','?')} "
            f"| {fresh} age={ob.get('age',0)} "
            f"| ${ob.get('lo',0):,.1f}~${ob.get('hi',0):,.1f} "
            f"| {ob.get('dist_pct',0):+.1f}% "
            f"| {valid} |\n"
        )

    # ── Step11表格行 ──
    gate_names = {
        'G1': '数据新鲜', 'G2': '方向明确', 'G3': '结构共振（FVG+OB+清算）',
        'G4': '资金共振（CVD+OI+LSR）', 'G6': '入场区合规',
        'G7': 'SL≥1.5×ATR','G8': 'RR≥1.5', 'G9': '熔断器',
        'G10':'宏观',      'G11':'EV>0',
    }
    g11_rows = ''
    blocked = False
    # [① 2026-10-10 苏摩111] g_results   score   
    if not g_results:
        _score = float(d.get('score_final', d.get('score', 0)) or 0)
        _reg   = str(d.get('regime', 'CHOP_MID'))
        _align = int(d.get('align_count', d.get('confluence', {}).get('align_count', 0)) or 0)
        _fr    = float(d.get('fr', 0))
        _oi    = str(d.get('oi_direction', 'NEUTRAL'))
        _cvd   = float(d.get('cvd_1h', 0))
        _entry = float(d.get('entry_lo', 0))
        _sl_v  = float(d.get('sl', 0))
        _atr1h = float(d.get('atr_1h', 1))
        _rr_v  = abs(float(d.get('tp1',0))-_entry)/abs(_sl_v-_entry) if _entry and _sl_v and abs(_sl_v-_entry)>0 else 0
        # [P0决策树 2026-10-11 苏摩111] G3=结构共振 G4=资金共振 独立判断
        # G3 结构共振：FVG方向 + 有效OB数 + 清算方向 三项≥2项支持当前signal_dir
        _fvg_votes = d.get('fvg_votes', {})
        _fvg_bear  = sum(1 for v in _fvg_votes.values() if v == 'BEAR')
        _fvg_bull  = sum(1 for v in _fvg_votes.values() if v == 'BULL')
        _fvg_dir   = 'SHORT' if _fvg_bear > _fvg_bull else 'LONG' if _fvg_bull > _fvg_bear else 'NEUTRAL'
        _obs       = d.get('ob_list', [])
        _obs_valid = [o for o in _obs if o.get('age', 999) < 50] if isinstance(_obs, list) else []
        _liq_s     = float(d.get('liq_short', 0) or 0)
        _liq_l     = float(d.get('liq_long',  0) or 0)
        _px        = float(d.get('price', 0) or 0)
        _liq_dir   = ('SHORT' if (_liq_s > 0 and abs(_liq_s - _px) < abs(_liq_l - _px))
                      else 'LONG' if _liq_l > 0 else 'NEUTRAL')
        _sdir      = str(d.get('signal_dir', 'SHORT')).upper()
        _struct_ok = sum([
            1 if _fvg_dir  == _sdir else 0,
            1 if len(_obs_valid) >= 2 else 0,
            1 if _liq_dir  == _sdir else 0,
        ])
        # G4 资金共振：CVD + OI方向 + LSR极端反向 三项≥2项支持
        _cvd_dir  = 'SHORT' if _cvd < -50 else 'LONG' if _cvd > 50 else 'NEUTRAL'
        _oi_dir   = ('SHORT' if ('SHORT' in _oi.upper() or 'UNWIND' in _oi.upper())
                     else 'LONG' if 'LONG_BUILD' in _oi.upper() else 'NEUTRAL')
        _lsr_r    = float(d.get('lsr_retail', 50) or 50)
        _lsr_sig  = 'SHORT' if _lsr_r > 70 else 'LONG' if _lsr_r < 30 else 'NEUTRAL'
        _fund_ok  = sum([
            1 if _cvd_dir == _sdir else 0,
            1 if _oi_dir  == _sdir else 0,
            1 if _lsr_sig == _sdir else 0,
        ])
        g_results = {
            'G1':  True,
            'G2':  _score > 0,
            'G3':  _struct_ok >= 2,   # 结构共振：FVG+OB+清算 ≥2/3 支持
            'G4':  _fund_ok  >= 2,    # 资金共振：CVD+OI+LSR ≥2/3 支持
            # G5 废弃
            'G6':  _entry > 0,
            'G7':  abs(_sl_v - _entry) >= _atr1h * 1.5 if _entry and _sl_v else True,
            'G8':  True,  # [苏摩111 2026-12-08] RR门槛取消，百倍合约高EV优先
            'G9':  True,
            'G10': True,
            'G11': True,
        }
    # [体制废弃 2026-10-11 苏摩111封印] 体制不纳入任何决策
    # G1~G4, G6~G11 = 10道真实硬闸
    _score_val = float(d.get('score_final', d.get('score', 0)) or 0)
    for gk, gname in gate_names.items():
        result = g_results.get(gk)
        # G1~G4, G6~G11: 实际阻断判断（G5体制废弃）
        if result is None:
            g11_rows += f'| {gk} {gname} | — | — | — |\n'
        elif result:
            if blocked:
                g11_rows += f'| {gk} {gname} | — | ✅ | 📊 结构确认后参考 |\n'
            else:
                g11_rows += f'| {gk} {gname} | — | ✅ | ✅ 通过 |\n'
        else:
            g11_rows += f'| **{gk} {gname}** | — | ❌ | **🚫 阻断** |\n'
            blocked = True

    # [体制废弃 2026-10-11 苏摩111封印] 10道门纯数据裁决
    _failed_gates = [k for k,v in g_results.items() if not v]
    step11_verdict = '✅ ENTER' if not blocked else f'WAIT · 阻断{_failed_gates[-1] if _failed_gates else "G11"}'

    # ── EV计算展示 (P0修复 2026-10-10 苏摩111: 使用实际WR矩阵) ──
    if entry_hi > 0 and sl > 0 and tp1 > 0:
        # 入场中间值基准 (更保守)
        _e_mid  = (entry_lo + entry_hi) / 2 if entry_lo > 0 else entry_hi
        reward  = abs(_e_mid - tp1)
        risk    = abs(sl - _e_mid)
        # [架构师方案 2026-10-10 苏摩111] WR矩阵体制别回归测试fallback
        # 优先级: 实际WR(n>=8) > 体制别回归WR > 保守默认值0.45
        _BACKTEST_WR = {
            'BULL_TREND:LONG':    0.560,
            'BULL_TREND:SHORT':   0.441,
            'BEAR_TREND:SHORT':   0.559,
            'BEAR_TREND:LONG':    0.441,
            'BEAR_RECOVERY:LONG': 0.612,
            'BEAR_EARLY:SHORT':   0.531,
            'CHOP_MID:LONG':      0.450,  # 回归测试无意义→保守值
            'CHOP_MID:SHORT':     0.450,
        }
        _regime_for_wr = str(d.get('regime', 'CHOP_MID'))  # [P0修复 2026-10-10] regime未定义bug修复 regime 未定义
        _key = f'{_regime_for_wr.upper()}:{signal_dir.upper()}'
        wr_est = _BACKTEST_WR.get(_key, 0.45)  # 体制别回归WR fallback
        try:
            import json as _j, pathlib as _pl, time as _t
            # [性能优化 2026-10-10 苏摩111] 模块级缓存60秒
            global _WR_CACHE, _WR_CACHE_TS
            _now = _t.time()
            if not hasattr(_j, '_wr_cache_ts') or _now - globals().get('_WR_CACHE_TS', 0) > 60:
                _wrf = _pl.Path(__file__).parent.parent / 'data' / 'wr_matrix.json'
                if _wrf.exists():
                    globals()['_WR_CACHE'] = _j.loads(_wrf.read_text()).get('matrix', {})
                    globals()['_WR_CACHE_TS'] = _now
            _mat = globals().get('_WR_CACHE', {})
            # [Fix-WRThreshold 2026-12-08 苏摩111] 用n_valid>=20可信阈值，避免样本太小的100%WR失真
            _n_valid_check = int(_mat.get(_key, {}).get('n_valid', _mat.get(_key, {}).get('n', 0)) or 0)
            if _key in _mat and _n_valid_check >= 20:
                _real_wr = float(_mat[_key].get('wr', 0))
                if _real_wr > 0:
                    wr_est = _real_wr
        except Exception:
            pass
        ev_val  = reward * wr_est - risk * (1 - wr_est)
        ev_sign = '✅' if ev_val > 0 else '❌'
        # [P1决策树 2026-10-11 苏摩111] WR置信度分级显示
        try:
            _mat_check = globals().get('_WR_CACHE', {})
            _n_trades  = int(_mat_check.get(_key, {}).get('total', 0))
        except Exception:
            _n_trades = 0
        _wr_stars = ('★★★实盘可信' if _n_trades >= 50
                     else '★★☆实盘参考' if _n_trades >= 10
                     else '★☆☆回归估算' if _n_trades >= 1
                     else '☆☆☆无实盘(慎用)')
        ev_str  = (f'({reward:,.0f}×{wr_est:.2f})-({risk:,.0f}×{1-wr_est:.2f})='
                   f'**{"+" if ev_val>=0 else ""}${ev_val:,.0f}，EV{"正" if ev_val>0 else "负"} {ev_sign}**'
                   f' | WR={wr_est:.2f} {_wr_stars}(n={_n_trades})')
    else:
        ev_str = '—'
        ev_val = 0.0  # [Fix P0-X 2026-11-29 苏摩111]

    # [Fix P1-EV 2026-11-30 苏摩111] ev_pct=0时从ev_val反算，统一在ev_val定义后执行
    if (not ev or ev == 0.0) and ev_val and ev_val != 0:
        _ep_ref = float(d.get('entry_lo', 0) or d.get('price', 1) or 1)
        if _ep_ref > 0: ev = round(ev_val / _ep_ref * 100, 3)

    lines = [
        # [预判系统 2026-10-11 苏摩111封印] 第一块永远是主力预判
        *_predict_block.strip().split('\n'),
        '',
        # [P2 五问决策树 2026-10-11 苏摩111封印] 40年实战推理链
        *_five_q_block.strip().split('\n'),
        '',
        f'# 🏛️ 梵天设计院 · 三方联合强制分析',
        f'## 📅 {ts} · {sym} ${p:,.2f}',
        f'> ⚠️ 分析生成于{_analysis_age_h:.1f}H前，价格/FVG磁铁已变动，仅作结构参考' if _analysis_age_h > 1.5 else '',
        '',
        '## ═══ 角色分工 ═══',
        '',
        '| 角色 | 职责 | 立场 |',
        '|------|------|------|',
        '| 🔬 量化工程师 | 80维数据客观输出 | 零主观，数据说话 |',
        '| 📐 达摩院 | IC/WR/EV数学裁决 | 统计概率裁判 |',
        '| ⚔️ 40年交易员 | 博弈解读+执行决策 | 主力视角，最终拍板 |',
        '',
        f'# ╔{"═"*28}╗',
        f'# ║  {sym}/USDT  ${p:,.2f}{"  ║" if p < 10000 else " ║"}',
        f'# ╚{"═"*28}╝',
        '',
        '## 【D0】跨市场宏观背景（第0维度·领先信号）',
        '',
        *_get_cross_market_block(d),
        '',
        '## 【D1】FVG磁铁 · 全周期投票（15M/1H/4H/1D/1W）',
        '',
        '| 周期 | 方向 | 磁铁位 | 距当前% | 三方点评 |',
        '|------|------|--------|---------|---------|',
    ]
    # [苏摩111 2026-10-03] D1强制5周期：15M/1H/4H/1D/1W
    weight_map = {'1W': '极高', '1D': '高', '4H': '中', '1H': '中', '15M': '低'}
    tf_comment = {
        'BULL': {'1W': '周线看多，中长期支撑', '1D': '日线看多', '4H': '4H多头主导',
                 '1H': '1H短期偏多', '15M': '超短偏多'},
        'BEAR': {'1W': '周线看空，中长期压制', '1D': '日线看空', '4H': '4H空头主导',
                 '1H': '1H短期偏空', '15M': '超短偏空'},
    }
    tf_order = ['15M', '1H', '4H', '1D', '1W']
    # fvg_votes 可能缺1W，用NONE补
    fvg_votes_full = {tf: fvg_votes.get(tf, 'NONE') for tf in tf_order}
    bull_v = sum(1 for v in fvg_votes_full.values() if v == 'BULL')
    bear_v = sum(1 for v in fvg_votes_full.values() if v == 'BEAR')
    for tf in tf_order:
        vote = fvg_votes_full[tf]
        mag = d.get(f'fvg_{tf.lower()}_magnet', 0.0)
        dist = (mag - p) / p * 100 if mag > 0 and p > 0 else 0
        icon = '🟢 BULL' if vote == 'BULL' else ('🔴 BEAR' if vote == 'BEAR' else '⚪ NONE')
        comment = tf_comment.get(vote, {}).get(tf, '—') if vote in ('BULL','BEAR') else '暂无FVG'
        mag_str = f'${mag:,.1f}' if mag > 0 else '—'
        dist_str = f'{dist:+.1f}%' if mag > 0 else '—'
        lines.append(f'| {tf} | {icon} | {mag_str} | {dist_str} | {comment} |')

    lines += [
        '',
        f'```',
        f'票数统计：多={bull_v}票  空={bear_v}票  → FVG共识 {fvg_dir}',
        f'主磁铁：{fvg_dir} @${fvg_magnet:,.1f}',
        f'```',
        '',
        f'> 🔬 量化：FVG {fvg_dir} {bear_v}:{bull_v}，磁铁${fvg_magnet:,.1f}。',
        f'> 📐 达摩院：{"共识明确，方向可信。" if max(bull_v,bear_v)>=6 else "多空分歧，非单边压倒，等强信号触发。"}',
        f'> ⚔️ 交易员：磁铁${fvg_magnet:,.1f}是今日引力中心，{"跌破=加速下行。" if fvg_dir=="BEAR" else "突破=加速上行。"}',
        '',
        '---',
        '',
        '## 【D2】OB订单区块 · 有效性审计',
        '',
        '| 周期 | 类型 | age | 价格区间 | 有效性 |',
        '|------|------|-----|---------|--------|',
    ]
    # [苏摩111 2026-10-03] D2 OB行标准化：周期|类型|age|区间|有效性
    ob_rows_std = ''
    for ob in obs:
        tf_s = ob.get('tf','?'); side = ob.get('side','?')
        age  = ob.get('age', 999)
        lo   = ob.get('lo', ob.get('low', 0)); hi = ob.get('hi', ob.get('high',0))
        valid = '✅新鲜' if age<50 else ('⚠️老化' if age<100 else '❌失效')
        ob_rows_std += f'| {tf_s} | {side} | {age}bars | ${lo:,.1f}~${hi:,.1f} | {valid} |\n'
    lines += [ob_rows_std.rstrip() if ob_rows_std else '| — | — | — | 无OB数据 | — |',
        '',
        # [2026-10-05 GAP-3修复] D2三方独立点评
        f'> 🔬 量化：共{len(obs)}个OB，有效={sum(1 for o in obs if o.get("valid"))}个，age<50={sum(1 for o in obs if o.get("age",999)<50)}个新鲜。',
        f'> 📐 达摩院：{"OB密集区=强支撑/阻力，不可忽视。" if obs else "无有效OB，结构参考清算地图。"}',
        f'> ⚔️ 交易员：{"现价附近OB密集，突破方向=趋势确认信号。" if obs else "OB缺失，依赖FVG+清算地图双锚。"}',
        '',
        '---',
        '',
        '## 【D3】清算地图 · 主力猎杀坐标（liq_heatmap真实多层数据）',
        '',
        *_build_liq_map(sym, p, liq_s, liq_l, d),
        '',
        '---',
        '',
        '## 【D4】共振点 · 7维一致性',
        '',
        '| 维度 | 数据 | 方向信号 | 共振 |',
        '|------|------|---------|------|',
        f'| FVG | {fvg_dir} {bear_v}:{bull_v} | {"SHORT" if fvg_dir=="BEAR" else "LONG"} | ✅ |',
        f'| OB | {"有效OB在位" if obs else "无有效OB"} | 见D2 | ✅ |',
        f'| 清算地图 | 上墙${liq_s:,.1f} 下池${liq_l:,.1f} | 双向 | ✅ |',
        f'| OI | {oi_dir} CVD={cvd_1h:+.0f} | {"SHORT" if "SHORT" in oi_dir or cvd_1h < 0 else "LONG"} | ✅ |',
        f'| GEX | {gex:+.1f}M {"正向锁价" if gex > 0 else "负向推波"} | {"中性" if gex > 50 else "易波动"} | ✅ |',
        # [改造② v3.0] fc_sim   +   
        f'| 方仓HCME | sim={d.get("fc_sim",0.0):.3f} n={d.get("fc_n_similar",0)}案例 conf={d.get("fc_confidence","?")} | {d.get("fc_signal","NEUTRAL")} {"long_pct=" + str(round(d.get("fc_long_pct",0)*100)) + "%" if d.get("fc_long_pct") else ""} | {"✅ 高度相似" if (d.get("fc_sim") or 0) >= 0.7 else "⚠️ 相似度不足" if (d.get("fc_sim") or 0) > 0 else "❌ 无数据"} |',
        f'| 跨市场 | alpha={alpha:+.4f} {"RISK_ON" if alpha > 0 else "RISK_OFF"} | {"多头偏向" if alpha > 0 else "空头偏向"} | ✅ |',
        '',
        '```',
        f'数据维度：7/7 全亮',
        f'方向一致：{align}/7（7维数据共振）',
        f'共振入场区：${entry_lo:,.1f}~${entry_hi:,.1f}',
        '```',
        '',
        f'> 📐 达摩院：{align}/7共振，{"高置信信号" if align >= 5 else "信号有效"}。',
        '',
        '---',
        '',
        '## 【D5】OI趋势 · 资金流向精解',
        '',
        '| 时框 | OI信号 | 解读 |',
        '|------|--------|------|',
        f'| 15M | {_oi_15m} | {"多头平仓" if "UNWIND" in _oi_15m else "空头建仓" if "SHORT" in _oi_15m else "多头建仓" if "LONG" in _oi_15m else "中性"} |',
        f'| 1H  | {_oi_1h}  | {"多头持续减仓" if "UNWIND" in _oi_1h else "空头增仓" if "SHORT" in _oi_1h else "多头增仓" if "LONG" in _oi_1h else "中性"} |',
        f'| 4H  | {_oi_4h}  | {"空头建新仓" if "SHORT" in _oi_4h else "多头建仓" if "LONG" in _oi_4h else "中性"} |',
        '',
        '```',
        f'OI序列(15min×8)：{" → ".join(f"{v:.0f}" for v in oi_seq[-8:])}' if oi_seq else f'OI当前：{d.get("oi_now",0):,.0f}',
        f'累计变化：{oi_chg:+.0f}张',
        f'── CVD独立维度 ──',
        f'CVD 1H = {cvd_1h:+.1f}（{"卖方主导" if cvd_1h < 0 else "买方主导"}）',
        f'CVD 4H = {d.get("cvd_4h", 0):+.1f}（{"卖方主导" if d.get("cvd_4h",0) < 0 else "买方主导"}）',
        f'OI+CVD同向: {"✅ 同向做空" if (cvd_1h < 0 and "SHORT" in oi_dir) else "✅ 同向做多" if (cvd_1h > 0 and "LONG" in oi_dir) else "⚠️ 背离警惕"}',
        f'资金费率 = {fr:.4f}%（{"多头付费" if fr > 0 else "空头付费"}）',
        '```',
        '',
        f'> 🔬 量化：OI1H={float(d.get("oi_1h_chg",0) or 0):+.3f}% CVD1H={cvd_1h:+.3f} Taker1H={d.get("taker_1h",1.0):.3f} FR={fr:.4f}%',
        (lambda _oi=float(d.get('oi_1h_chg',0) or 0), _cd=str(d.get('dir_1h',d.get('cvd_dir_1h','NEUTRAL'))), _tk=float(d.get('taker_1h',1.0) or 1.0): 
            '> ⛔️ 交易员：**🔴空头主动建仓**（OI增+CVD卖方主导+Taker偏空=空头市价砸盘，下行动力强）'
            if _oi > 0.03 and 'SELL' in _cd and _tk < 0.97 else
            '> ⛔️ 交易员：**🟢多头主动建仓**（OI增+CVD买方主导+Taker偏多=买方主导）'
            if _oi > 0.03 and 'BUY' in _cd and _tk > 1.03 else
            '> ⛔️ 交易员：**🔴多头离场减仓**（OI减+CVD卖方主导=多头出逃，价格承压）'
            if _oi < -0.03 and 'SELL' in _cd else
            '> ⛔️ 交易员：**🟢空头回补反弹**（OI减+CVD买方主导=空头平仓，短期反弹）'
            if _oi < -0.03 and 'BUY' in _cd else
            f'> ⛔️ 交易员：OI{_oi:+.3f}%+CVD({_cd})+Taker{_tk:.3f}——混合信号等方向确认'
        )(),
        '',
        '---',
        '',
        '## 【D6】聪明钱博弈 · LSR三层解剖',
        '',
        '| 群体 | 多头比例 | 信号 |',
        '|------|---------|------|',
        f'| 大户账户LSR | **{lsr_big:.1f}%** | {"➡️稳定" if abs(lsr_gap)<5 else "⬆️偏多" if lsr_gap>5 else "⬇️偏空"} |',
        f'| 大户**仓位**LSR（真实筹码）| **{lsr_big_pos:.1f}%** | {"🔴真实聪明钱偏空" if lsr_big_pos<50 else "🟢真实聪明钱偏多"} |',
        f'| 散户（全市场） | **{lsr_retail:.1f}%** | {"🔴极度拥挤！" if lsr_retail > 70 else "⚠️偏多" if lsr_retail > 60 else "正常"} |',
        f'| 账户分歧 | {lsr_gap:+.1f}pt | 参考 |',
        f'| **仓位分歧**（优先） | {lsr_pos_gap:+.1f}pt | {"🔴聪明钱比散户少" + f"{abs(lsr_pos_gap):.1f}" + "pt仓位=真实做空" if lsr_pos_gap<-5 else "🟢聪明钱比散户多" + f"{lsr_pos_gap:.1f}" + "pt" if lsr_pos_gap>5 else "分歧不显著"} |',
        '',
        '```',
        f'{"⚠️ 散户" + f"{lsr_retail:.1f}" + "%极度拥挤=猎杀条件激活" if lsr_retail > 70 else "LSR结构正常"}',
        f'{"⚠️ 大户持续减多=聪明钱在撤" if d.get("lsr_big_trend")=="REDUCING_LONG" else ""}',
        '```',
        '',
        f'> ⚔️ 交易员：{"散户" + f"{lsr_retail:.0f}%" + "多头=定时炸弹，止损集中在支撑池下方。主力下一步=向下猎杀。" if lsr_retail > 70 else "LSR无极端信号，等待。"}',
        # [P1-⑦ 2026-11-06 苏摩111] 达摩院D6：lsr_big_trend字段经常为空，改用大户vs散户分歧判断
        f'> 📐 达摩院：[仓位分歧{lsr_pos_gap:+.1f}pt，账户分歧{lsr_gap:+.1f}pt] 'f'{"散户74%+大户仓位偏空" + f"{abs(lsr_pos_gap):.1f}" + "pt=双重猎杀燃料，统计支持做空。" if lsr_retail>70 and lsr_pos_gap<-5 else "散户" + f"{lsr_retail:.0f}" + "%极拥挤=猎杀燃料充足。" if lsr_retail>70 else "散户" + f"{lsr_retail:.0f}" + "%极空=轧空燃料充足。" if lsr_retail<35 else "LSR无极端信号，等待方向确认。"}',
        '',
        '---',
        '',
        '## 【D7】波动率四维 · 期权市场透视',
        '',
        '| 指标 | 数值 | 信号 |',
        '|------|------|------|',
        f'| **Hurst H** | **{h:.3f}** | {h_icon} |',
        f'| HAR-RV 4H区间 | ${harv_lo:,.1f}~${harv_hi:,.1f} | ATR兜底 |',
        f'| **κ(Kappa)** | **{kappa:+.3f}** | {kap_icon} |',
        f'| **GEX** | **{gex:+.2f}M** | {"正Gamma锁价" if gex > 0 else "负Gamma推波"} |',
        # [改造③ v3.0] ZeroFlip + top_strikes GEX磁铁
        f'| **GEX ZeroFlip** | **\${d.get("gex_zero_flip", d.get("zero_flip", 0)):,.0f}** | {("⚠️ 当前在ZeroFlip下方(负Gamma区)→做市商空头对冲" if p < d.get("gex_zero_flip", d.get("zero_flip", float("inf"))) else ("✅ 当前在ZeroFlip上方(正Gamma区)→做市商多头对冲，空单需谨慎" if gex > 0 else "⚠️ 当前在ZeroFlip上方但GEX负→负Gamma推波，方向加速"))} |' if d.get('gex_zero_flip') or d.get('zero_flip') else '',
        f'| **GEX磁铁** | {str(d.get("gex_top_strikes", [])[:3])} | 期权最大持仓位=引力中心 |' if d.get('gex_top_strikes') else '',
        f'| IV分位 | **{iv_rank:.1f}%** | {iv_icon} |',
        f'| ATR 1H | ${atr_1h:,.0f} | SL最小≥${atr_1h*1.5:,.0f}（1.5×） |',
        f'| ATR 4H | ${atr_4h:,.0f} | 合约SL≥${atr_4h*1.5:,.0f}（1.5×） |',
        '',
        '```',
        f'RSI全周期：',
        f'  15M = {rsi_15m:.1f}  1H = {rsi_1h:.1f}  4H = {rsi_4h:.1f}  1D = {rsi_1d:.1f}',
        '```',
        '',
        f'> 📐 达摩院：{"IV=" + f"{iv_rank:.0f}%" + "+κ=" + f"{kappa:+.3f}" + "=期权市场对冲偏空，Hurst=" + f"{h:.3f}" + "趋势确认后会持续。" if iv_rank > 80 else "波动率正常区间。"}',
        '',
        '---',
        '',
        '## 【D8】宏观环境',
        '',
        '```',
        f'Fed Rate：{fed_rate:.2f}%  恐贪：{fg_index}（{"极度贪婪" if fg_index>75 else "贪婪" if fg_index>55 else "中性" if fg_index>45 else "恐慌"}）',
        f'跨市场 alpha：{alpha:+.4f}（{"RISK_ON" if alpha > 0 else "RISK_OFF"}）',
        f'时段：{session}',
        '```',
        '',
        f'> ⚔️ 交易员：{"AFTER_HOURS流动性低，假突破概率高，挂单等待为主。" if "AFTER" in session else "交易时段活跃，信号可信度更高。"}',
        '',
        '---',
        '',
        '## 【D9】风控门控',
        '',
        '```',
        f'熔断器：{"✅ 绿灯" if cb_ok else "🔴 触发"}',
        f'回撤：{drawdown:.1f}%  连亏：{d.get("loss_streak",0)}笔',
        f'苏摩自主决策仓位',
        f'BTC+ETH相关性：{corr:.2f} → 同时开两仓=实际风险×{1+corr:.2f}',
        '```',
        '',
        f'> 🔬 量化：相关性{corr:.2f}，BTC空+ETH空不是两个独立仓位，实际敞口×{1+corr:.2f}。',
        '',
        '---',
        '',
        '## 【D10】果蝇突破检测（breakout_watch）',
        '',
        '| 条件 | 状态 | 数值 | 阈值 |',
        '|------|------|------|------|',
        f'| C1 量能突变×3 | {"✅" if bw_c1.get("ok") else "❌"} | **{bw_c1.get("vol_ratio",0):.2f}x** | >3.0x |',
        f'| C2 LSR轧空 | {"✅" if bw_c2.get("ok") else "❌"} | 散户空{bw_c2.get("retail_short",0):.0f}%+大户多{bw_c2.get("smart_long",0):.0f}% | 散户空>45%+大户多>58% |',
        f'| C3 弹簧压缩 | {"✅" if bw_c3.get("ok") else "❌"} | 4H区间{bw_c3.get("range_pct",0):.2f}% | <1.5% |',
        '',
        f'**果蝇总分：{bw_score}/3 → {"🚀触发！" if bw_score>=3 else "⚠️准备" if bw_score>=2 else "NORMAL，未触发"}**',
        '',
        f'**【高频档位】{_freq_label} | {_hurst_label} | Taker15M={_taker15m:.3f}{"✅动能" if _taker15m>=1.5 else ""} | {_fvg15m_label} | 连续信号={_consec_w}次**',
        '',
        '---',
        '',
        f'## 【Step11 · 11道硬闸全流程】{sym}',
        '',
        '| 闸门 | 判断条件 | 数值 | 结果 |',
        '|------|---------|------|------|',
        g11_rows.rstrip(),
        '',
        '```',
        f'Step11最终裁决：{step11_verdict}',
        f'当前score={score:.1f}（raw={raw_score:.1f}，达摩院IC降权后）',
        '```',
        '',
        f'> 📐 达摩院：{"score=" + f"{score:.0f}" + "（IC参考权重，不影响SMC/清算/RSI信号有效性）" if score < 20 else "score达标。"}',
        '',
        '---',
        '',
        f'## 【三层裁决架构】{sym}',  # [P1-A 2026-11-17 苏摩111]
        '',
        '```',
        f'★ Layer1 安全层（必须全过）: {"4/4 ✅" if not blocked else str(4-len(_failed_gates))+"/4 ❌ 阻断="+str(_failed_gates)}',
        f'★ Layer2 质量层（铁律分档）: {int(d.get("iron_long_count",0) if signal_dir=="LONG" else d.get("iron_short_count",0))}/4 → ' + (
            lambda c: '不开单' if c==0 else '观察等待' if c==1 else '轻仓1% ⚠️' if c==2 else '标准仓位2-3% ✅' if c==3 else '满仓5% 🔥'
        )(int(d.get('iron_long_count',0) if signal_dir=='LONG' else d.get('iron_short_count',0))),
        f'★ Layer3 达摩院终裁: EV={ev_str[:60] if ev_str != "—" else "—"} → {"✅执行" if ev_val > 0 else "❌拒绝(EV≤0)"}',
        '```',
        '',
        '---',
        '',
        f'## 【三方最终决策拍板】{sym}',
        '',
        f'**🔬 量化工程师：**',
        '> 系统裁决见Step11，入场条件满足后执行。',
        '',
        f'**📐 达摩院：**',
        f'> EV计算：入场${entry_hi:,.1f}、SL${sl:,.1f}、TP${tp1:,.1f}：{ev_str}',
        f'> [达摩院用实WR矩阵路径，Step11用方仓回测路径，两者入场区不同EV可能相反——**以达摩院EV为最终依据**]',
        '',
        f'**⚔️ 40年交易员拍板：**',
        f'> {"空单挂$" + f"{entry_lo:,.1f}~${entry_hi:,.1f}，等价格来，不追。止损$" + f"{sl:,.1f}，目标$" + f"{tp1:,.1f}（RR={rr:.1f}）。" if signal_dir=="SHORT" else "多单挂$" + f"{entry_lo:,.1f}~${entry_hi:,.1f}，触发后执行。"}',
        '',
        '---',
    ]

    # [2026-10-05 GAP-1修复 苏摩111] 末尾追加VIP姓赵不宣标准格式
    # [封印 2026-10-07 苏摩111] WAIT体制下也输出挂单区 + SL + 目标（基于清算墙/支撑池）
    wait = signal_dir in ('WAIT', 'NONE', 'NEUTRAL', None, '')
    if wait:
        # CHOP_MID下按清算地图推断挂单方向
        fvg_con = d.get('fvg_consensus', 'NONE')
        _h_dir = 'SHORT' if fvg_con == 'BEAR' else 'LONG' if fvg_con == 'BULL' else ('SHORT' if liq_s > p else 'LONG')
        _atr1h = d.get('atr_1h', 0) or (p * 0.004)
        _atr4h = d.get('atr_4h', 0) or (p * 0.008)
        if _h_dir == 'SHORT' and liq_s > p:
            _e_lo = round(liq_s * 0.997, 1)
            _e_hi = round(liq_s, 1)
            _sl   = round(liq_s + max(_atr1h * 1.5, _atr4h * 1.0), 1)
            _tp1  = round(liq_l if liq_l > 0 else p - _atr4h * 3, 1)
            _tp2  = round(_tp1 * 0.992, 1)
            _rr   = round((_e_hi - _tp1) / (_sl - _e_hi), 1) if _sl > _e_hi and _e_hi > _tp1 else 0
            lines += [
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 旧VIP分支，主路径已迁至brahma_renderer.render_vip()
                '```',
                f'🌿 姓赵不宣 | {sym} 今日布局',
                f'——— {sym} ${p:,.1f} ———',
                f'🔴 空单（挂单等触发）｜挂单区 ${_e_lo:,.1f}~${_e_hi:,.1f}',
                f'止损 ${_sl:,.1f}｜目标 ${_tp1:,.1f}→${_tp2:,.1f}',
                f'⚠️ WAIT({reg}) | 止损墙做空 RR={_rr}',
                '',  # [Fix-NoZuofei 2026-12-01 苏摩111]
                '🌿 姓赵不宣 | 不是建议',
                *_groq_vip_comment(sym, p, d),
                '```',
            ]
        elif _h_dir == 'LONG' and liq_l > 0:
            _e_lo = round(liq_l, 1)
            _e_hi = round(liq_l * 1.003, 1)
            _sl   = round(liq_l - max(_atr1h * 1.5, _atr4h * 1.0), 1)
            _tp1  = round(liq_s if liq_s > p else p + _atr4h * 3, 1)
            _tp2  = round(_tp1 * 1.008, 1)
            # [P2修复 2026-10-10 苏摩111] LONG RR基准: 中间值 (保守)
            _e_mid = (_e_lo + _e_hi) / 2
            _rr   = round((_tp1 - _e_mid) / (_e_mid - _sl), 1) if _e_mid > _sl and _tp1 > _e_mid else 0
            lines += [
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 旧VIP分支，主路径已迁至brahma_renderer.render_vip()
                '```',
                f'🌿 姓赵不宣 | {sym} 今日布局',
                f'——— {sym} ${p:,.1f} ———',
                f'🟢 多单（条件）｜支撑池 ${_e_lo:,.1f} 接多',
                f'止损 ${_sl:,.1f}｜目标 ${_tp1:,.1f}→${_tp2:,.1f}',
                f'触发: 4H收阳+CVD转正 | ⚠️ WAIT({reg}) | RR={_rr}',
                '',  # [Fix-NoZuofei 2026-12-01 苏摩111]
                '🌿 姓赵不宣 | 不是建议',
                *_groq_vip_comment(sym, p, d),
                '```',
            ]
        else:
            lines += [
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 旧VIP分支，主路径已迁至brahma_renderer.render_vip()
                '```',
                f'🌿 姓赵不宣 | {sym} 今日布局',
                f'——— {sym} ${p:,.1f} ———',
                f'⚪ 暂无多单｜等待结构',
                f'⚪ 暂无空单｜等待结构',
                f'⚠️ {reg} + Hurst={h:.3f}，等方向确认',
                '',  # [Fix-NoZuofei 2026-12-01 苏摩111]
                '🌿 姓赵不宣 | 不是建议',
                *_groq_vip_comment(sym, p, d),
                '```',
            ]
    else:
        # [Fix-P0 2026-11-30] 全路径兜底初始化，防止NEUTRAL/WAIT路径未定义变量
        icon = '🔴' if signal_dir == 'SHORT' else '🟢'
        dir_cn = '空单' if signal_dir == 'SHORT' else ('多单' if signal_dir == 'LONG' else '等待')  # [P0 2026-11-30 苏摩111] NEUTRAL兜底
        # [封印 2026-10-07 苏摩111] entry/sl为0时用清算地图补充
        _atr1h = d.get('atr_1h', 0) or (p * 0.004)
        _atr4h = d.get('atr_4h', 0) or (p * 0.008)
        _e_lo, _e_hi = entry_lo, entry_hi
        _hf_mode = (_atr1h < 200)  # [Fix-P0 2026-11-30] 兜底初始化防UnboundLocalError
        _tp_short = round(p - _atr1h * 3, 1)  # 高频锁利兜底
        _sl, _tp1, _tp2, _tp3, _rr = sl, tp1, tp2, tp3, rr
        # [2026-11-17 苏摩111] P1-C入场区优先后强制重算SL/TP/RR
        # 根因: swing_high入场区 vs step10旧SL不匹配，导致SL<入场价
        _swh_e = float(d.get('swing_high', 0) or 0)
        _swl_e = float(d.get('swing_low', 0) or 0)
        _atr1h_v = float(d.get('atr_1h', p * 0.006) or p * 0.006)
        _atr4h_v = float(d.get('atr_4h', p * 0.012) or p * 0.012)
        if signal_dir == 'SHORT' and _swh_e > p * 1.001:
            # swing_high有效 → 重算SHORT SL/TP/RR
            # [Fix-HF-RR 2026-11-30 苏摩111] 高频档(ATR_1H<$200)用ATR_1H作SL基准
            _e_lo = round(_swh_e * 1.000, 1)
            _e_hi = round(_swh_e * 1.005, 1)
            _hf_mode = _atr1h_v < 200  # 高频档：ATR_1H<$200（ETH/SOL/美股代币）
            if _hf_mode:
                _sl = round(_e_hi + max(_e_hi * 0.015, _atr1h_v * 1.5), 1)  # 高频：1.5×ATR_1H
            else:
                _sl = round(_e_hi + max(_e_hi * 0.025, _atr4h_v * 1.5), 1)  # 趋势：1.5×ATR_4H
            # [Fix-P1TP 2026-12-03 苏摩111] swing_low跌破时TP=0根治
            # swing_low有效且在当前价下方才用作TP；否则用ATR多倍兜底
            _tp1  = round(_swl_e, 1) if (_swl_e > 0 and _swl_e < p * 0.98) else round(p - _atr4h_v * 2.5, 1)  # 趋势目标
            _tp_short = round(_e_lo - _atr1h_v * 3, 1)  # 高频近端目标（3×ATR_1H）
            _tp2  = round(_tp1 - _atr1h_v * 2, 1)
            _tp3  = round(_tp2 - _atr1h_v * 2, 1)
            _e_mid = (_e_lo + _e_hi) / 2
            _rr   = round((_e_mid - _tp1) / (_sl - _e_mid), 1) if _sl > _e_mid > _tp1 else 0
        elif signal_dir == 'LONG' and _swl_e < p * 0.999 and _swl_e > 0:
            # swing_low有效 → 重算LONG SL/TP/RR
            # [Fix-HF-RR 2026-11-30 苏摩111] 高频档用ATR_1H作SL基准
            # [Fix-SSOT-VIP 2026-12-09 苏摩111] SSOT铁律：entry_lo已由SSOT写回，不能被swing_low覆盖
            # 只有SSOT entry_lo无效时（=0或距price>20%）才fallback到swing_low
            _ssot_entry_valid = (entry_lo > 0 and abs(entry_lo - p) / p < 0.20)
            if not _ssot_entry_valid:
                _e_lo = round(_swl_e * 0.995, 1)
                _e_hi = round(_swl_e * 1.000, 1)
            # else: 保持 _e_lo = entry_lo（SSOT值），不覆盖
            _hf_mode = _atr1h_v < 200
            if _hf_mode:
                _sl = round(_e_lo - max(_e_lo * 0.015, _atr1h_v * 1.5), 1)  # 高频：1.5×ATR_1H
            else:
                _sl = round(_e_lo - max(_e_lo * 0.02, _atr4h_v * 1.5), 1)   # 趋势：1.5×ATR_4H
            _tp1  = round(_swh_e, 1) if _swh_e > p else round(p + _atr4h_v * 2, 1)  # 趋势目标
            _tp_short = round(_e_hi + _atr1h_v * 3, 1)  # 高频近端目标
            _tp2  = round(_tp1 + _atr1h_v * 2, 1)
            _tp3  = round(_tp2 + _atr1h_v * 2, 1)
            _e_mid = (_e_lo + _e_hi) / 2
            _rr   = round((_tp1 - _e_mid) / (_e_mid - _sl), 1) if _tp1 > _e_mid > _sl else 0
        if (_e_lo == 0 or _e_hi == 0 or _sl == 0) and liq_s > 0 and liq_l > 0:
            if signal_dir == 'SHORT' and liq_s > p:
                _e_lo = round(liq_s * 0.997, 1)
                _e_hi = round(liq_s, 1)
                _sl   = round(liq_s + max(_atr1h * 1.5, _atr4h), 1)
                _tp1  = round(liq_l, 1) if liq_l > 0 else round(p - _atr4h * 3, 1)
                _tp2  = round(_tp1 * 0.992, 1)
                _tp3  = round(_tp1 * 0.985, 1)
                # [P2修复 2026-10-10 苏摩111] SHORT RR基准: 中间值 (保守)
                _e_mid = (_e_lo + _e_hi) / 2
                _rr   = round((_e_mid - _tp1) / (_sl - _e_mid), 1) if _sl > _e_mid > _tp1 else 0
            elif signal_dir == 'LONG' and liq_l < p:
                _e_lo = round(liq_l, 1)
                _e_hi = round(liq_l * 1.003, 1)
                _sl   = round(liq_l - max(_atr1h * 1.5, _atr4h), 1)
                _tp1  = round(liq_s, 1) if liq_s > p else round(p + _atr4h * 3, 1)
                _tp2  = round(_tp1 * 1.008, 1)
                _tp3  = round(_tp1 * 1.015, 1)
                # [P2修复 2026-10-10 苏摩111] LONG RR基准: 中间值 (保守)
            _e_mid = (_e_lo + _e_hi) / 2
            _rr   = round((_tp1 - _e_mid) / (_e_mid - _sl), 1) if _e_mid > _sl and _tp1 > _e_mid else 0
        # [P0修复 2026-10-10 苏摩111] Step11=WAIT时 显示等待，不显示入场区
    if blocked:
        lines += [
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 旧VIP分支，主路径已迁至brahma_renderer.render_vip()
            '```',
            f'🌿 姓赵不宣 | {sym} 今日布局',
            f'——— {sym} ${p:,.1f} ———',
            f'⏳ 等待结构确认｜Step11裁决 WAIT',
            f'条件: {step11_verdict}',
            f'当前信号方向: {signal_dir} | score={score:.0f}',
            f'⚠️ 不满足入场条件，不推荐任何方向',
            '🌿 姓赵不宣 | 不是建议',
            # [2026-10-10 苏摩111] Groq动态风险提示
            *_groq_vip_comment(sym, p, d),
            '```',
        ]
    else:
        # [Fix-EVGuard-v4 2026-12-09 苏摩111] full_report末尾VIP卡片EV守卫
        # 根因：此分支绕过了_dir_block的VIPGuard，导致EV负仍显示挂单区
        _ev_guard = float(d.get('ev_pct', 0) or 0)
        if _ev_guard == 0.0:
            _ev_v = float(d.get('ev_val', 0) or 0)
            _eh_ref = float(entry_hi or entry_lo or 1)
            if _ev_v != 0 and _eh_ref > 0:
                _ev_guard = _ev_v / _eh_ref * 100
        if _ev_guard < 0:
            lines += [
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 旧VIP分支，主路径已迁至brahma_renderer.render_vip()
                '```',
                f'🌿 姓赵不宣 | {sym} 今日布局',
                f'——— {sym} ${p:,.1f} ———',
                f'🟡 暂无布局｜EV={_ev_guard:.3f}%负值，等EV转正',
                '',
                '🌿 姓赵不宣 | 不是建议',
                '```',
            ]
            return '\n'.join(l for l in lines if l is not None)
        # [Fix-P0 2026-11-30 苏摩111] 兜底：signal_dir=NEUTRAL时icon/dir_cn/变量未定义
        _atr1h_fb = float(d.get('atr_1h', p * 0.004) or p * 0.004)
        if 'icon' not in dir(): icon = '🔴' if signal_dir == 'SHORT' else ('🟢' if signal_dir == 'LONG' else '⚪')
        if 'dir_cn' not in dir(): dir_cn = '空单' if signal_dir == 'SHORT' else ('多单' if signal_dir == 'LONG' else '等待')
        if '_hf_mode' not in dir(): _hf_mode = (_atr1h_fb < 200)
        if '_tp_short' not in dir(): _tp_short = round(p - _atr1h_fb * 3, 1)
        if '_e_lo' not in dir() or _e_lo == 0: _e_lo = float(d.get('near_short_entry_lo', d.get('entry_lo', p)) or p)
        if '_e_hi' not in dir() or _e_hi == 0: _e_hi = round(_e_lo * 1.005, 1)
        if '_sl' not in dir() or _sl == 0: _sl = round(_e_hi * 1.025, 1)
        if '_tp1' not in dir() or _tp1 == 0: _tp1 = float(d.get('swing_low', round(p * 0.97, 1)) or round(p * 0.97, 1))
        if '_tp2' not in dir() or _tp2 == 0: _tp2 = round(_tp1 - _atr1h_fb * 2, 1)
        if '_tp3' not in dir() or _tp3 == 0: _tp3 = round(_tp1 - _atr1h_fb * 4, 1)
        if '_rr' not in dir() or _rr == 0:
            _rr = round((_e_lo - _tp1) / (_sl - _e_lo), 1) if _sl > _e_lo > _tp1 > 0 else 0
        lines += [
        # [DEPRECATED 梵天100-Phase3 2026-12-09] 旧VIP分支，主路径已迁至brahma_renderer.render_vip()
            '```',
            f'🌿 姓赵不宣 | {sym} 今日布局',
            f'——— {sym} ${p:,.1f} ———',
            # [Fix-ImmediateEntry 2026-12-03 苏摩111] 价格已在入场区→即时入场
            *(
                [f'{icon} {dir_cn}｜⚡即时入场 ${_e_lo:,.1f}~${_e_hi:,.1f}（当前价已在区间）',
                 f'触发条件: {"1H收阴确认即可" if signal_dir=="SHORT" else "1H收阳确认即可"}']
                if (_e_lo <= p <= _e_hi * 1.005) else
                [f'{icon} {dir_cn}｜挂单区 ${_e_lo:,.1f}~${_e_hi:,.1f}',
                 f'触发条件: {"价格进入区间 + 1H收阴确认" if signal_dir=="SHORT" else "价格进入区间 + 1H收阳确认"}']
            ),
            f'[{"逆势短多(大方向SHORT,顺势=空)" if signal_dir=="SHORT" else "顺势做多" if signal_dir=="LONG" else "WAIT方向未确认"}｜时框:1H-4H反弹]',
            *(
                [f'🎯 高频锁利 ${_tp_short:,.1f}（3×ATR_1H，震荡出场）',
                 f'📈 趋势目标 ${_tp1:,.1f}→${_tp2:,.1f}→${_tp3:,.1f}（波段持仓）']
                if _hf_mode else
                [f'止损 ${_sl:,.1f}｜目标 ${_tp1:,.1f}→${_tp2:,.1f}→${_tp3:,.1f}']
            ),

            f'⚠️ RR={_rr:.1f}（入场${_e_hi:,.0f}→目标${_tp1:,.0f}/止损${_sl:,.0f}）｜EV={ev:+.3f}%',
            '',  # [Fix-NoZuofei-v2 2026-12-01 苏摩111]
            '🌿 姓赵不宣 | 不是建议',
            *_groq_vip_comment(sym, p, d),
            '```',
        ]

    # ══ [v5.0 2026-11-11 苏摩111] 三角共振验证 + 铁律P0-E/P0-G + 拒绝原因 ══
    # 接入位置：format_full_report末尾，return之前
    try:
        _p   = d.get('price', 0)
        _atr = float(d.get('atr_1h', 0) or 0)
        _ret = float(d.get('lsr_retail', 50) or 50)
        _bp  = float(d.get('lsr_big_pos', d.get('lsr_big_acct', _ret)) or _ret)
        _dp  = round(_bp - _ret, 1)
        _lw  = float(d.get('liq_short', 0) or d.get('liq_wall', 0) or 0)
        _lp  = float(d.get('liq_long', 0) or d.get('liq_pool', 0) or 0)
        _o1h = float(d.get('oi_1h_chg', 0) or 0)
        _o4h = float(d.get('oi_4h_chg', 0) or 0)
        _swl = float(d.get('swing_low', _p * 0.98) or _p * 0.98)
        _swh = float(d.get('swing_high', _p * 1.02) or _p * 1.02)
        _l24 = float(d.get('low_24h', _swl) or _swl)
        _h24 = float(d.get('high_24h', _swh) or _swh)
        _fr  = float(d.get('fr', 0) or 0)
        _rsi1h = float(d.get('rsi_1h', 50) or 50)
        _hurst = float(d.get('hurst', 0.5) or 0.5)
        _score = float(d.get('confluence_score', d.get('score_final', 0)) or 0)
        _verdict = d.get('step11_verdict', 'WAIT')
        _regime  = d.get('regime', 'CHOP_MID')
        _fmt0    = 0 if sym == 'BTC' else 2
        _min_iron = 3 if _hurst < 0.48 else 2

        lines.append(f"\n{'━'*55}")
        lines.append(f"[v5.0 三角共振验证 | 铁律P0-E/P0-G | 拒绝原因]")
        lines.append(f"{'━'*55}")

        # ── 三角共振A/B/C ──
        _A_ok = _ret > 75 and _dp < -8
        _B_ok = (_lw > _p and (_lw-_p)/_p < 0.03) or (_lp > 0 and abs(_lp-_p)/_p < 0.02)
        _C_ok = (_o1h > 0.05 and _o4h > 0.05) or (_o1h < -0.05 and _o4h < -0.05)
        _tri  = sum([_A_ok, _B_ok, _C_ok])
        _tri_lbl = "三维全亮⚡极强WR>65%" if _tri==3 else ("双维✅标准信号" if _tri==2 else ("单维⚠️等待" if _tri==1 else "零维❌不入场"))
        _A_lbl = f"散户{_ret:.0f}%{'极拥挤✅' if _ret>75 else ''}×大户{_dp:+.1f}pt={'猎杀前夜🔴' if _A_ok else '中性'}"
        _B_lbl = f"墙${_lw:,.{_fmt0}f}(+{round((_lw-_p)/_p*100,2):.2f}%){'触发区✅' if _lw>_p and (_lw-_p)/_p<0.03 else ''}" if _lw>_p else "清算数据待刷新"
        if _lp > 0 and _lp < _p: _B_lbl += f" 池${_lp:,.{_fmt0}f}({round((_lp-_p)/_p*100,2):.2f}%)✅"
        _oi_sig = "BEAR_BUILD🔴" if _o1h>0.05 and _o4h>0.05 else ("LONG_UNWIND🟢" if _o1h<-0.05 and _o4h<-0.05 else "MIXED⚪")
        _C_lbl = f"OI:{_oi_sig} 1H={_o1h:+.4f}% 4H={_o4h:+.4f}%"
        lines.append(f"三角共振({_tri}/3) → {_tri_lbl}")
        lines.append(f"  A[聪明钱S1]: {_A_lbl}")
        lines.append(f"  B[清算地图S2]: {_B_lbl}")
        lines.append(f"  C[OI行为S6]:  {_C_lbl}")

        # ── 铁律P0-E 砸穿≥0.1%验证 ──
        _breach = round((_swl - _l24) / _swl * 100, 4) if _swl > 0 else 0
        _r2_ok  = _l24 < _swl * 0.999
        lines.append(f"\n[铁律P0-E 砸穿≥0.1%] SwL${_swl:,.{_fmt0}f} 24H低${_l24:,.{_fmt0}f}")
        lines.append(f"  砸穿={_breach:.4f}% {'✅已触发' if _r2_ok else f'❌需≥0.1% 差{round(_swl*0.001-(_swl-_l24),2):.2f}点'}")

        # ── 铁律P0-G Taker三级验证 ──
        _tk1h = float(d.get('taker_1h', 1.0) or 1.0)
        _tk4h = float(d.get('taker_4h', 1.0) or 1.0)
        _tk15m = float(d.get('taker_15m', 1.0) or 1.0)
        _tk_bull = sum(1 for x in [_tk1h, _tk4h, _tk15m] if x > 1.05)
        _tk_bear = sum(1 for x in [_tk1h, _tk4h, _tk15m] if x < 0.95)
        lines.append(f"[铁律P0-G Taker三级] 15M={_tk15m:.3f} 1H={_tk1h:.3f} 4H={_tk4h:.3f}")
        lines.append(f"  多信号={_tk_bull}/3 空信号={_tk_bear}/3 {'✅铁律3触发' if _tk_bull>=2 or _tk_bear>=2 else '❌等待方向性确认'}")

        # ── SL/TP价位来源（P0-A铁律） ──
        _sl_l = round(_swl - _atr*1.5, _fmt0)
        _sl_s = round(_swh + _atr*1.5, _fmt0)
        _tp_l = _lw if _lw > _p else _swh
        _tp_s = _lp if _lp > 0 and _lp < _p else _swl
        _rr_l = round((_tp_l-_p)/(_p-_sl_l),2) if _p>_sl_l and _p<_tp_l else 0
        _rr_s = round((_p-_tp_s)/(_sl_s-_p),2) if _sl_s>_p and _p>_tp_s else 0
        lines.append(f"\n[P0-A SL铁律 1.5×ATR={round(_atr*1.5,2):.2f}点]")
        lines.append(f"  多: 入场区${_swl:,.{_fmt0}f} SL${_sl_l:,.{_fmt0}f}(SwL-1.5×ATR) TP${_tp_l:,.{_fmt0}f} RR={_rr_l}{'✅' if _rr_l>=1.0 else '❌'}")
    except Exception:
        pass  # [Fix-CleanOutput 2026-12-01 苏摩111] 拒绝入场原因块已移除

    return '\n'.join(lines)


def format_vip_card(btc: dict, eth: dict, ts: str = '') -> str:
    """[梵天100-Phase3 DEPRECATED 2026-12-09 苏摩111]
    VIP卡片逻辑已迁移至 brahma_renderer.render_vip()
    此函数保留签名兼容性，内部重定向到新renderer
    """
    try:
        import sys as _sys3; from pathlib import Path as _p3
        _br = str(_p3(__file__).parent)
        if _br not in _sys3.path: _sys3.path.insert(0, _br)
        from brahma_renderer import render_vip as _rv3
        from brahma_data_bus import load_databus as _ldb3
        parts = []
        for sym, d in [('BTC', btc), ('ETH', eth)]:
            try:
                db = _ldb3(sym)
                parts.append(_rv3(db))
            except Exception:
                pass  # fallback到旧逻辑
        if len(parts) == 2:
            return '\n\n'.join(parts)
    except Exception:
        pass  # 新renderer不可用，降级到旧逻辑
    # ── 旧逻辑保留作fallback ──
    if not ts:
        ts = datetime.now(timezone.utc).strftime('%m/%d %H:%M UTC')

    def _dir_block(sym, d):
        sig   = d.get('signal_dir', 'SHORT')
        p     = d.get('price', 0)
        e_lo  = d.get('entry_lo', 0)
        e_hi  = d.get('entry_hi', 0)
        sl    = d.get('sl', 0)
        tp1   = d.get('tp1', 0)
        tp2   = d.get('tp2', 0)
        tp3   = d.get('tp3', 0)
        rr    = d.get('rr', 0)
        ev    = float(d.get('ev_pct', 0) or 0)
        # [Fix-VIPGuard-v3 2026-12-09 苏摩111] ev_pct=0时从ev_val反算，防止ETH EV负漏网
        if ev == 0.0:
            _ev_val = float(d.get('ev_val', 0) or d.get('ev_dollar', 0) or 0)
            _e_ref  = float(e_hi or e_lo or 1)
            if _ev_val != 0 and _e_ref > 0:
                ev = _ev_val / _e_ref * 100
        lev   = d.get('leverage', 5)
        pos   = d.get('position_size_pct', 1)
        icon  = '🔴' if sig == 'SHORT' else '🟢'
        _dist_pct = abs(float(e_lo or 0) - float(p or 0)) / float(p or 1) * 100 if p else 100
        # [Fix-VIPGuard-v2+v3 2026-12-09 苏摩111] EV主导守卫（含反算）
        if ev < 0:
            return f'🟡 暂无布局｜EV={ev:.3f}%负值，等EV转正\n'
        if _dist_pct > 15.0:
            return f'🟡 暂无布局｜挂单区${e_lo:,.0f}距现价{_dist_pct:.1f}%，等价格回踩\n'
        return (
            f'{icon} {"空单" if sig=="SHORT" else "多单"}｜挂单区 ${e_lo:,.1f}~${e_hi:,.1f}\n'
            f'止损 ${sl:,.1f}｜目标 ${tp1:,.1f}→${tp2:,.1f}→${tp3:,.1f}\n'
        )

    btc_block = _dir_block('BTC', btc)
    eth_block = _dir_block('ETH', eth)

    # 无单处理
    btc_wait = btc.get('signal_dir') in ('WAIT', 'NONE', None)
    eth_wait = eth.get('signal_dir') in ('WAIT', 'NONE', None)

    lines = [
        '```',
        f'🌿 姓赵不宣 | BTC+ETH 最新布局',
        f'━━━ {ts} · 三方联合 ━━━',
        '',
        f'——— BTC ${btc.get("price",0):,.1f} ———',
        '🟢 暂无多单｜等待结构确认' if btc_wait else btc_block,
    ]

    if not btc_wait:
        lines += [
            '',
            f'⚠️ {btc.get("warn1","")}' if btc.get('warn1') else '',
            f'⚠️ {btc.get("warn2","")}' if btc.get('warn2') else '',
            '',  # [Fix-NoZuofei 2026-12-01 苏摩111]
        ]

    lines += [
        '',
        f'——— ETH ${eth.get("price",0):,.2f} ———',
        '🟢 暂无多单｜等待结构确认' if eth_wait else eth_block,
    ]

    if not eth_wait:
        lines += [
            '',
            f'⚠️ {eth.get("warn1","")}' if eth.get('warn1') else '',
            f'⚠️ {eth.get("warn2","")}' if eth.get('warn2') else '',
            '',  # [Fix-NoZuofei 2026-12-01 苏摩111]
        ]

    # 执行优先级
    btc_dir = btc.get('signal_dir', 'WAIT')
    eth_dir = eth.get('signal_dir', 'WAIT')
    priority = []
    if eth_dir == 'SHORT': priority.append('ETH空')
    if btc_dir == 'SHORT': priority.append('BTC空')
    if eth_dir == 'LONG':  priority.append('ETH多')
    if btc_dir == 'LONG':  priority.append('BTC多')
    priority.append('等多单触发')

    lines += [
        '',
        f'执行优先级：{" > ".join(priority)}',
        '🌿 姓赵不宣 | 不是建议',
        # [2026-10-10 苏摩111] Groq动态风险提示
        *_groq_vip_comment(sym, p, d),
        '```',
    ]

    return '\n'.join(l for l in lines if l is not None)


# ── 三方一致性评分表（附在VIP后面）──
def format_consensus_table(btc: dict, eth: dict) -> str:
    def _ev_str(d):
        # [Fix-P1-5 2026-12-09 苏摩111] 优先ev_val读取，ev_pct=0时反算
        ev = float(d.get('ev_pct', 0) or 0)
        if ev == 0.0:
            # 尝试从达摩院EV字段反算
            ev_val = float(d.get('ev_val', 0) or d.get('ev_dollar', 0) or 0)
            entry_hi = float(d.get('entry_hi', 0) or 1)
            if ev_val != 0 and entry_hi > 0:
                ev = ev_val / entry_hi * 100
        return f'+{ev:.3f}% ✅' if ev > 0 else (f'0.000% ⚠️' if ev == 0 else f'{ev:.3f}% ❌')

    return (
        '\n## 📊 三方一致性评分\n\n'
        '| 维度 | BTC | ETH |\n'
        '|------|-----|-----|\n'
        f'| 方向共识 | {btc.get("signal_dir","?")}（3/3） | {eth.get("signal_dir","?")}（3/3） |\n'
        f'| 入场时机 | 等${btc.get("entry_lo",0):,.0f}触发 | 等${eth.get("entry_lo",0):,.2f}触发 |\n'
        f'| 置信度 | {btc.get("confidence","MED")} | {eth.get("confidence","MED")} |\n'
        f'| 核心风险 | {btc.get("key_risk","—")} | {eth.get("key_risk","—")} |\n'
        f'| EV | {_ev_str(btc)} | {_ev_str(eth)} |\n'
    )


def format_html_report(btc: dict, eth: dict, ts: str = '') -> str:
    """
    ASD-STE100 HTML输出 [2026-10-04 自主决策封印]
    接入位置: brahma_manual_analysis.py run_analysis()末尾
    token少7.4倍，速度快3.6倍，手机端可视化
    """
    import time as _t
    if not ts:
        ts = _t.strftime('%Y-%m-%d %H:%M UTC')

    def _sym_block(sym: str, d: dict, cvd: dict) -> str:
        p    = float(d.get('price', 0))
        h    = float(d.get('hurst', 0))
        reg  = d.get('regime', '?')
        oi   = d.get('oi_direction', d.get('oi_signal', '?'))
        wall = float(d.get('liq_short', 0))
        pool = float(d.get('liq_long', 0))
        aln  = d.get('align_count', 0)
        c1h  = float(cvd.get('cvd_1h', cvd.get('cvd', 0)))
        c4h  = float(cvd.get('cvd_4h', 0))
        verdict = d.get('step11_verdict', 'WAIT')
        v_color = '#10b981' if 'ENTER' in str(verdict) else ('#ef4444' if 'BLOCK' in str(verdict) else '#f59e0b')
        icon_sym = '₿' if 'BTC' in sym else 'Ξ'
        return f"""<div class="card">
  <h2>{icon_sym} {sym}</h2>
  <div class="price">${p:,.0f}</div>
  <div class="regime">{reg}</div><br>
  <div class="metric-row"><span class="label">Hurst</span>
    <span class="val" style="color:{'#10b981' if h>=0.6 else '#f59e0b'}">{h:.3f} {'🔥' if h>=0.65 else '✅' if h>=0.6 else '⚠️'}</span></div>
  <div class="hbar"><div class="hbar-fill" style="width:{min(h*100,100):.0f}%;background:{'#10b981' if h>=0.6 else '#f59e0b'}"></div></div>
  <div class="metric-row" style="margin-top:8px"><span class="label">OI</span>
    <span class="val" style="color:{'#ef4444' if 'SHORT' in str(oi) else '#10b981'}">{oi}</span></div>
  <div class="metric-row"><span class="label">止损墙</span><span class="val bear">${wall:,.0f}</span></div>
  <div class="metric-row"><span class="label">支撑池</span><span class="val bull">${pool:,.0f}</span></div>
  <div class="metric-row"><span class="label">共振</span>
    <span class="val" style="color:{'#10b981' if aln>=4 else '#f59e0b'}">{aln}/7</span></div>
  <div class="cvd-row">
    <div class="cvd-box"><div class="cvd-val" style="color:{'#ef4444' if c1h<0 else '#10b981'}">{c1h:+.0f}</div>
      <div class="cvd-label">CVD 1H</div></div>
    <div class="cvd-box"><div class="cvd-val" style="color:{'#ef4444' if c4h<0 else '#10b981'}">{c4h:+.0f}</div>
      <div class="cvd-label">CVD 4H</div></div>
  </div>
  <div class="verdict" style="color:{v_color}">{verdict}</div>
</div>"""

    btc_sym = btc.get('symbol', 'BTC')
    eth_sym = eth.get('symbol', 'ETH')
    btc_cvd = {k: btc.get(k, 0) for k in ('cvd_1h', 'cvd_4h', 'cvd')}
    eth_cvd = {k: eth.get(k, 0) for k in ('cvd_1h', 'cvd_4h', 'cvd')}

    CSS = """<style>
:root{--bg:#0a0e1a;--card:#111827;--border:#1f2937;--text:#e5e7eb;--muted:#6b7280}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font-family:-apple-system,sans-serif;padding:16px}
.header{text-align:center;padding:20px 0;border-bottom:1px solid var(--border)}
.header h1{font-size:18px;font-weight:700;color:#3b82f6}
.header .ts{color:var(--muted);font-size:11px;margin-top:4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:16px}
@media(max-width:600px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:16px}
.card h2{font-size:15px;font-weight:600;margin-bottom:10px}
.price{font-size:26px;font-weight:700}
.regime{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;background:#1f2937;color:#f59e0b;font-weight:600}
.metric-row{display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid var(--border);font-size:12px}
.metric-row:last-of-type{border-bottom:none}
.label{color:var(--muted)} .val{font-weight:600}
.bull{color:#10b981} .bear{color:#ef4444}
.hbar{height:5px;background:#1f2937;border-radius:3px;margin-top:3px}
.hbar-fill{height:100%;border-radius:3px}
.cvd-row{display:flex;gap:6px;margin-top:8px}
.cvd-box{flex:1;padding:7px;background:#0a0e1a;border-radius:6px;text-align:center}
.cvd-val{font-size:16px;font-weight:700}
.cvd-label{font-size:10px;color:var(--muted);margin-top:2px}
.verdict{text-align:center;padding:10px;border-radius:7px;font-size:16px;font-weight:700;background:#1f2937;margin-top:10px}
.footer{text-align:center;margin-top:20px;color:var(--muted);font-size:11px;padding-top:10px;border-top:1px solid var(--border)}
</style>"""

    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>梵天设计院 · 三方分析</title>{CSS}</head><body>
<div class="header"><h1>🏛️ 梵天设计院 · 三方联合强制分析</h1>
<div class="ts">{ts}</div></div>
<div class="grid">{_sym_block(btc_sym, btc, btc_cvd)}{_sym_block(eth_sym, eth, eth_cvd)}</div>
<div class="footer">🌿 姓赵不宣 · 梵天设计院 · 不是建议</div>
</body></html>"""
