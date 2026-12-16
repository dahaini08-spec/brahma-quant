"""
brahma_renderer.py — 唯一VIP卡片渲染出口
梵天100 阶段1 · 2026-12-09

render_vip(d: dict) -> str
EV守卫在第1行，单一出口，无分支绕过。

[顶层全局系统化 2026-12-10 苏摩111]
render_vip优先读brahma_vip_ssot.json，保证「分析=推送」永远一致
"""

import sys


def _load_ssot(sym: str) -> dict:
    """读SSO T，超时/不存在返回空字典"""
    try:
        import sys as _sys, os as _os
        _scripts = _os.path.dirname(_os.path.abspath(__file__))
        _base = _os.path.dirname(_scripts)
        if _scripts not in _sys.path: _sys.path.insert(0, _scripts)
        from brahma_vip_ssot import read_ssot
        return read_ssot(sym)
    except Exception:
        return {}


def render_vip(d: dict) -> str:
    """
    唯一VIP卡片渲染出口。EV守卫在第1行，负 EV直接返回🟡等待。

    [顶层全局系统化 2026-12-10 苏摩111] SSOT优先机制
    优先级: brahma_vip_ssot.json > state快照
    保证「分析=推送」永远一致

    Args:
        d: 来自 load_databus() 的38字段标准dict
    Returns:
        宪法格式VIP卡片字符串
    """
    sym = d['sym']
    p = d['price']

    # [顶层全局系统化] SSOT覆盖层：优先读brahma_vip_ssot.json
    # 根因：cron读state快照 vs AI分析实时计算 → 两者输出不一致
    # 修复：render_vip优先读SSO T，SSO T由AI分析后回写，永远是最新结论
    _ssot = _load_ssot(sym)
    if _ssot:
        # SSOT有数据，将关键字段覆盖到d
        for _k in ('entry_lo','entry_hi','sl','tp1','tp2','tp3','rr','ev_pct','ev_val','signal_dir'):
            if _ssot.get(_k) is not None:
                d = {**d, _k: _ssot[_k]}
        p = float(_ssot.get('price', p) or p)  # SSOT价格参考，但用实时价格渲染

    # [Fix-ExplicitGuard 2026-12-12 苏摩111]
    # 根因: 25处.get(key,0)静默补0 → SSOT写入失败时推送$0策略
    # 修复: 关键字段显式校验，任一缺失=返回等待，不静默输出错误数据
    _REQUIRED = ('entry_lo', 'entry_hi', 'sl', 'tp1', 'rr', 'ev_pct', 'signal_dir')
    _missing = [k for k in _REQUIRED if d.get(k) is None or d.get(k) == '']
    if _missing:
        print(f'[renderer] ⚠️ {sym} 关键字段缺失: {_missing} → 返回等待')
        return (
            f'🌿 姓赵不宣 | {sym} 今日布局\n'
            f'——— {sym} ${p:,.1f} ———\n'
            f'🟡 暂无布局｜数据不完整({_missing[0]}等缺失)\n\n'
            f'🌿 姓赵不宣 | 不是建议'
        )

    ev = float(d.get('ev_pct', 0) or 0)
    entry_hi = float(d.get('entry_hi', 0) or 0)
    ev_val = float(d.get('ev_val', 0) or 0)
    signal_dir = d.get('signal_dir', 'WAIT') or 'WAIT'

    # EV=0时反算（state中ev_pct为0但ev_val有值）
    if ev == 0.0 and ev_val != 0 and entry_hi > 0:
        ev = ev_val / entry_hi * 100

    # ══════════════════════════════════════════════
    # ══ 唯一EV守卫，第1行，无分支无绕过 ══════════
    # ══════════════════════════════════════════════
    if ev < 0 or signal_dir in ('WAIT', 'NONE', 'NEUTRAL', ''):
        return (
            f'🌿 姓赵不宣 | {sym} 今日布局\n'
            f'——— {sym} ${p:,.1f} ———\n'
            f'🟡 暂无布局｜EV={ev:.3f}%，等EV转正\n\n'
            f'🌿 姓赵不宣 | 不是建议'
        )

    # 有效信号渲染
    e_lo = float(d.get('entry_lo', 0) or 0)
    e_hi = entry_hi
    sl = float(d.get('sl', 0) or 0)
    tp1 = float(d.get('tp1', 0) or 0)
    tp2 = float(d.get('tp2', 0) or 0)
    tp3 = float(d.get('tp3', 0) or 0)
    rr = float(d.get('rr', 0) or 0)
    atr_1h = float(d.get('atr_1h', 0) or 0)

    is_short = signal_dir == 'SHORT'
    icon = '🔴' if is_short else '🟢'
    dir_cn = '空单' if is_short else '多单'
    trigger = '价格进入区间 + 1H收阴确认' if is_short else '价格进入区间 + 1H收阳确认'

    # 目标价格行
    # [Fix-ShortTP 2026-12-09 苏摩111] 空单TP必须在entry下方，多单TP必须在entry上方
    # 根因：state.tp1由多单逻辑计算，signal切SHORT时tp1可能仍为上方目标
    if is_short:
        # 空单：tp必须 < entry_lo（入场区下沿）
        if tp1 > 0 and tp1 >= e_lo:  # tp1在入场价上方或相等=错误
            # 用swing_low / liq_pool作为空单目标
            liq_pool = float(d.get('liq_pool', 0) or 0)
            swing_low = float(d.get('swing_low', 0) or 0)
            atr4h = float(d.get('atr_4h', atr_1h * 2) or atr_1h * 2)
            if liq_pool > 0 and liq_pool < e_lo:
                tp1 = liq_pool
            elif swing_low > 0 and swing_low < e_lo:
                tp1 = swing_low
            else:
                tp1 = round(e_lo - atr4h * 2, 1)  # 兜底：entry-2×ATR4H
            tp2 = round(tp1 * 0.992, 1)
            tp3 = round(tp1 * 0.985, 1)
    else:
        # 多单：tp必须 > entry_hi（入场区上沿）
        if tp1 > 0 and tp1 <= e_hi:
            atr4h = float(d.get('atr_4h', atr_1h * 2) or atr_1h * 2)
            liq_wall = float(d.get('liq_wall', 0) or 0)
            if liq_wall > e_hi:
                tp1 = liq_wall
            else:
                tp1 = round(e_hi + atr4h * 2, 1)
            tp2 = round(tp1 * 1.008, 1)
            tp3 = round(tp1 * 1.015, 1)

    tp_parts = [f'${tp1:,.1f}']
    if tp2 > 0:
        tp_parts.append(f'${tp2:,.1f}')
    if tp3 > 0:
        tp_parts.append(f'${tp3:,.1f}')
    tp_str = '→'.join(tp_parts)

    # ATR验证行（可选）
    atr_note = ''
    if atr_1h > 0 and sl > 0 and e_hi > 0:
        sl_dist = abs(e_hi - sl)
        sl_atr_ratio = sl_dist / atr_1h if atr_1h > 0 else 0
        if sl_atr_ratio < 1.5:
            atr_note = f'\n⚠️ SL距离 {sl_dist:.1f} < 1.5×ATR({atr_1h:.1f}={atr_1h*1.5:.1f})，注意结构有效性'

    # [欢天300 三段VIP 2026-12-10 苏摩111]
    # 接入brahma_vip_threeline输出，展示短线/中线/长线三段策略
    threeline_block = ''
    try:
        import sys as _sys, os as _os
        _scripts = _os.path.dirname(_os.path.abspath(__file__))
        if _scripts not in _sys.path: _sys.path.insert(0, _scripts)
        from brahma_vip_ssot import read_ssot
        _ssot_tl = read_ssot(sym)
        _tl = _ssot_tl.get('vip_threeline', '')
        if _tl:
            threeline_block = f'\n\n{_tl}'
        else:
            # 实时计算三段
            from brahma_vip_threeline import render_threeline
            from pathlib import Path as _Path
            import json as _json
            _sp = _Path(__file__).parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
            _st = _json.loads(_sp.read_text()) if _sp.exists() else {}
            threeline_block = f'\n\n{render_threeline(sym, _st, p)}'
    except Exception:
        pass  # 三段卡片失败不阻断主正输出

    # ══ [梵天300-P2融合 2026-12-11 苏摩111] 读SSOT P2维度注入推送 ══
    p2_block = ''
    try:
        from brahma_vip_ssot import read_ssot as _rs
        _s = _s if (_s := _rs(sym)) else {}
        # 大周期守卫行
        rsi_1w   = float(_s.get('rsi_1w', 0) or 0)
        rsi_1d   = float(_s.get('rsi_1d', 0) or 0)
        macro    = _s.get('macro_bias', '')
        is_bot   = _s.get('is_bottom_zone', False)
        is_top   = _s.get('is_top_zone', False)
        bot_warn = ' 🔴底部区逆势' if (is_bot and signal_dir == 'SHORT') else ''
        top_warn = ' 🔴顶部区逆势' if (is_top and signal_dir == 'LONG') else ''
        macro_line = f'大周期: 1W={rsi_1w:.0f} 1D={rsi_1d:.0f} {macro}{bot_warn}{top_warn}'
        # StochRSI
        stoch4h  = float(_s.get('stoch_rsi_4h', 50) or 50)
        stoch_sg = _s.get('stoch_signal_4h', '')
        stoch_ic = '🔴' if stoch_sg == 'OVERSOLD' else ('🟢' if stoch_sg == 'OVERBOUGHT' else '⚪')
        stoch_line = f'Stoch4H={stoch4h:.0f}{stoch_ic} {stoch_sg}'
        # ToxicFlow
        toxic    = float(_s.get('toxic_score', 0) or 0)
        toxic_lv = _s.get('toxic_level', '')
        toxic_sg = _s.get('toxic_signal', 'NORMAL')
        toxic_ic = '🔴' if toxic_sg == 'RELEASE' else ('🟡' if toxic_sg == 'WARN' else '🟢')
        toxic_line = f'ToxicFlow={toxic:.0f}{toxic_ic}({toxic_sg})'
        # BOS/CHOCH
        bos4h    = _s.get('smc_bos_4h', 'NONE')
        choch4h  = _s.get('smc_choch_4h', 'NONE')
        bias4h   = _s.get('smc_bias_4h', 'NEUTRAL')
        bias_ic  = '🟢' if bias4h == 'BULL' else ('🔴' if bias4h == 'BEAR' else '⚪')
        smc_line = f'SMC_4H={bias4h}{bias_ic} BOS={bos4h} CHOCH={choch4h}'
        # OI共识
        oi_con   = _s.get('oi_consensus', 'MIXED')
        oi_4h    = float(_s.get('oi_4h_chg', 0) or 0)
        oi_ic    = '🟢' if oi_con == 'ADD_LONG' else ('🔴' if oi_con == 'UNWIND' else '⚪')
        oi_line  = f'OI共识={oi_con}{oi_ic} 4H={oi_4h:+.2f}%'
        # 最近清算层
        up_liq   = _s.get('liq_layers_up', [])
        dn_liq   = _s.get('liq_layers_dn', [])
        fmt      = 0 if sym == 'BTC' else 2
        up1      = f'${up_liq[0]["price"]:,.{fmt}f}(+{up_liq[0]["dist_pct"]}%)' if up_liq else 'N/A'
        dn1      = f'${dn_liq[0]["price"]:,.{fmt}f}(-{dn_liq[0]["dist_pct"]}%)' if dn_liq else 'N/A'
        liq_line = f'清算↑{up1} ↓{dn1}'
        # 锁定状态
        lock_src = _s.get('lock_src', '')
        lock_line = f'[{lock_src}]' if lock_src and lock_src != '-' else ''
        # D6 LSR分歧 [Fix-RendererFullAsset 2026-12-12 苏摩111]
        lsr_top = float(_s.get('lsr_top_account', 0) or 0)
        lsr_ret = float(_s.get('lsr_retail', 0) or 0)
        lsr_div = float(_s.get('lsr_divergence', 0) or 0)
        lsr_ic  = '🟢' if lsr_div > 5 else ('🔴' if lsr_div < -5 else '⚪')
        lsr_line = f'大户={lsr_top:.0f}% 散户={lsr_ret:.0f}% 分歧{lsr_div:+.1f}pt{lsr_ic}' if lsr_top > 0 else ''
        # D2 成交量OB强度
        ob_strong = _s.get('ob_vol_strong', [])
        ob_line = ''
        if ob_strong:
            ob = ob_strong[0]
            ob_ic = '🟢' if ob.get('type','')=='BULL_OB' else '🔴'
            ob_line = f'成交量OB{ob_ic}{ob.get("type","")}@${ob["lo"]:,}~${ob["hi"]:,} str={ob.get("strength",0):.2f}'
        # D4 SMT背离
        smt4h    = _s.get('smt_4h', 'NONE')
        smt_desc = _s.get('smt_4h_desc', '')
        smt_line = ''
        if smt4h and smt4h != 'NONE':
            smt_ic = '🟢' if smt4h == 'BULL_SMT' else '🔴'
            smt_line = f'SMT {smt4h}{smt_ic} {smt_desc[:35]}'
        p2_block = (
            f'\n────────────\n'
            f'{macro_line}\n'
            f'{stoch_line} | {toxic_line}\n'
            f'{smc_line}\n'
            f'{oi_line}\n'
            f'{liq_line}\n'
            + (f'{lsr_line}\n' if lsr_line else '')
            + (f'{ob_line}\n' if ob_line else '')
            + (f'{smt_line}\n' if smt_line else '')
            + (f'{lock_line}\n' if lock_line else '')
        )
        # [Fix-FullCycleRenderer 2026-12-14 苏摩111] 全周期80维度嵌入输出
        try:
            cd = _s.get('cycle_data', {})
            drv = cd.get('deriv', {})
            if cd and any(cd.get(tf) for tf in ['15M','1H','4H','1D','1W']):
                fmt = 0 if sym == 'BTC' else 2
                rows = []
                for tf in ['15M','1H','4H','1D','1W']:
                    d2 = cd.get(tf, {})
                    if not d2:
                        rows.append(f'  {tf}: N/A')
                        continue
                    rsi2 = d2.get('rsi', 0)
                    stoch2 = d2.get('stoch', 0)
                    macd2 = d2.get('macd_hist', 0)
                    atr2 = d2.get('atr', 0)
                    trend2 = d2.get('ema_trend', '?')
                    cn_lst = d2.get('candles', [])
                    cstr = ''.join(['🟢' if c == 'bull' else '🔴' for c in cn_lst])
                    bb_lo2 = d2.get('bb_lo', 0)
                    bb_hi2 = d2.get('bb_hi', 0)
                    rows.append(f'  {tf}: RSI={rsi2} Stoch={stoch2} MACD={macd2:+.1f} ATR={atr2:.1f} {trend2} {cstr}')
                cycle_block = '\n'.join(rows)
                t15s = drv.get('taker_15m_seq', [])[:4]
                t1hs = drv.get('taker_1h_seq', [])[:3]
                t4hs = drv.get('taker_4h_seq', [])[:3]
                oi15c = drv.get('oi_15m_chg', 0)
                oi1hc = drv.get('oi_1h_chg', 0)
                oi4hc = drv.get('oi_4h_chg', 0)
                lsr15s = drv.get('lsr_retail_15m_seq', [])[:4]
                fr_hs = drv.get('fr_hist', [])[:4]
                l2_obi2 = float(_s.get('l2_obi', 0) or 0)
                l2_sig2 = _s.get('l2_ob_signal', '')
                whale_sig2 = _s.get('whale_signal', '')
                whale_sc2 = _s.get('whale_score', 0)
                sw_lines = ''
                for tf2 in ['1H', '4H']:
                    d3 = cd.get(tf2, {})
                    if d3.get('swing_hi'):
                        sw_lines += f'  Swing_{tf2}: H=${d3["swing_hi"]:,.{fmt}f} L=${d3["swing_lo"]:,.{fmt}f}\n'
                p2_block += (
                    f'────【全周期80维度】────\n'
                    f'{cycle_block}\n'
                    f'  Taker 15M={t15s} 1H={t1hs} 4H={t4hs}\n'
                    f'  OI: 15M={oi15c:+.3f}% 1H={oi1hc:+.3f}% 4H={oi4hc:+.3f}%\n'
                    + (f'  LSR散户15M: {lsr15s}\n' if lsr15s else '')
                    + (f'  FR历史: {fr_hs}\n' if fr_hs else '')
                    + sw_lines
                    + f'  L2 OBI={l2_obi2:+.1f}% {l2_sig2} | 鲸鱼={whale_sig2} score={whale_sc2}\n'
                )
                # [Fix-FullDimRenderer 2026-12-14 苏摩111]
                # 追加缺失的关键维度: CVD/GEX/Hurst/MACD/BB/Critic/议会
                try:
                    cvd_sig  = _s.get('cvd_signal', '')
                    cvd_1h   = float(_s.get('cvd_1h', 0) or 0)
                    gex_dist = float(_s.get('gex_magnet_dist_pct', 0) or 0)
                    zf_px    = float(_s.get('zero_flip', 0) or 0)
                    hurst_v  = float(_s.get('hurst', 0) or 0)
                    fmt_px   = 0 if sym == 'BTC' else 2
                    cd1h     = cd.get('1H', {})
                    bb_lo1h  = cd1h.get('bb_lo', 0)
                    bb_hi1h  = cd1h.get('bb_hi', 0)
                    vwap1h   = cd1h.get('vwap', 0)
                    macd_1h  = cd1h.get('macd_hist', 0)
                    macd_4h  = cd.get('4H', {}).get('macd_hist', 0)
                    macd_1d  = cd.get('1D', {}).get('macd_hist', 0)
                    critic_sc = _s.get('critic_score', 'N/A')
                    cv_v      = _s.get('council_verdict', '')
                    extra_dims = ''
                    if cvd_sig:
                        cvd_ic = '↑' if 'BUY' in str(cvd_sig) else '↓'
                        extra_dims += f'  CVD={cvd_sig}{cvd_ic} 1H={cvd_1h:+.0f}\n'
                    if gex_dist:
                        extra_dims += f'  GEX距缺口={gex_dist:.2f}% ZeroFlip=${zf_px:,.{fmt_px}f}\n'
                    if hurst_v:
                        extra_dims += f'  Hurst={hurst_v:.3f}\n'
                    if macd_1h or macd_4h or macd_1d:
                        extra_dims += f'  MACD: 1H={macd_1h:+.1f} 4H={macd_4h:+.1f} 1D={macd_1d:+.1f}\n'
                    if bb_lo1h and bb_hi1h:
                        extra_dims += f'  BB1H: 下={bb_lo1h:,.{fmt_px}f} 上={bb_hi1h:,.{fmt_px}f}'
                        if vwap1h:
                            extra_dims += f' VWAP={vwap1h:,.{fmt_px}f}'
                        extra_dims += '\n'
                    # [Fix-FullDimRenderer2 2026-12-14 苏摩111] liq_nearest/FVG/HAR
                    liq_up_px = float(_s.get('liq_nearest_up', 0) or 0)
                    liq_dn_px = float(_s.get('liq_nearest_dn', 0) or 0)
                    px_ref    = float(_s.get('price', 1) or 1)
                    if liq_up_px and liq_dn_px and px_ref > 0:
                        up_pct = (liq_up_px - px_ref) / px_ref * 100
                        dn_pct = (liq_dn_px - px_ref) / px_ref * 100
                        extra_dims += f'  最近清算: ↑${liq_up_px:,.{fmt_px}f}({up_pct:+.1f}%) ↓${liq_dn_px:,.{fmt_px}f}({dn_pct:+.1f}%)\n'
                    fvg_1h_lo_v = float(_s.get('fvg_1h_lo', 0) or 0)
                    fvg_4h_lo_v = float(_s.get('fvg_4h_lo', 0) or 0)
                    fvg_1h_hi_v = float(_s.get('fvg_1h_hi', 0) or 0)
                    fvg_4h_hi_v = float(_s.get('fvg_4h_hi', 0) or 0)
                    if fvg_1h_lo_v and fvg_1h_hi_v:
                        extra_dims += f'  FVG 1H: ${fvg_1h_lo_v:,.{fmt_px}f}~${fvg_1h_hi_v:,.{fmt_px}f}\n'
                    if fvg_4h_lo_v and fvg_4h_hi_v:
                        extra_dims += f'  FVG 4H: ${fvg_4h_lo_v:,.{fmt_px}f}~${fvg_4h_hi_v:,.{fmt_px}f}\n'
                    har_rv_v = float(_s.get('har_rv', 0) or 0)
                    if har_rv_v and hurst_v:
                        extra_dims = extra_dims.replace(f'  Hurst={hurst_v:.3f}\n', f'  Hurst={hurst_v:.3f} HAR-RV={har_rv_v:.4f}\n')
                    if str(critic_sc) != 'N/A':
                        critic_ok = '✅' if int(critic_sc or 10) <= 6 else '⚠️'
                        extra_dims += f'  Critic={critic_sc}/10 {critic_ok}\n'
                    if cv_v:
                        extra_dims += f'  议会={cv_v}\n'
                    if extra_dims:
                        p2_block += extra_dims
                except Exception:
                    pass  # 扩展维度失败不阻断输出
        except Exception:
            pass  # 全周期块失败不阻断主输出
    except Exception:
        pass  # P2块失败不阻断主输出

    # ══════════════════════════════════════════════
    # ══ [顶层全局系统化 2026-12-16 苏摩111] ══════
    # ══ Step12: GEX裁决层 + EQL权重层 + 极值信号层 ══
    # ══════════════════════════════════════════════
    gex_verdict_lines = ''
    eql_verdict_lines = ''
    extreme_signal_lines = ''
    try:
        from brahma_vip_ssot import read_ssot as _rsv
        _sv = _rsv(sym)
        _px_v = float(_sv.get('price', p) or p)
        _fmt_v = 0 if sym == 'BTC' else 2

        # ── GEX裁决层 ──
        _zf    = float(_sv.get('zero_flip', 0) or 0)
        _e_lo_v= float(_sv.get('entry_lo', e_lo) or e_lo)
        _e_hi_v= float(_sv.get('entry_hi', e_hi) or e_hi)
        _sig_v = _sv.get('signal_dir', signal_dir)
        _kappa = float(_sv.get('kappa', 0) or 0)
        _iv    = float(_sv.get('iv_pct', 0) or 0)
        _harv_lo= float(_sv.get('harv_lo', 0) or 0)
        _harv_hi= float(_sv.get('harv_hi', 0) or 0)
        if _zf > 0:
            _in_neg_gamma = _px_v < _zf
            _entry_below_flip = (_sig_v == 'SHORT' and _e_hi_v < _zf)
            _entry_above_flip = (_sig_v == 'LONG'  and _e_lo_v > _zf)
            # 入场区与FLIP点方向矛盾
            if _entry_below_flip:
                gex_verdict_lines = (
                    f'\n⚠️ GEX裁决: 入场区${_e_hi_v:,.{_fmt_v}f}在FLIP点${_zf:,.{_fmt_v}f}下方'
                    f'\n   = 正Gamma区做空 = 逆做市商 → 建议等FLIP止跌后做多'
                )
            elif _entry_above_flip:
                gex_verdict_lines = (
                    f'\n⚠️ GEX裁决: 入场区${_e_lo_v:,.{_fmt_v}f}在ZF点${_zf:,.{_fmt_v}f}上方'
                    f'\n   = 负Gamma区做多 = 波动放大 → 注意止损'
                )
            elif _in_neg_gamma:
                gex_verdict_lines = (
                    f'\n📊 GEX: 负Gamma区({(_px_v-_zf)/_px_v*100:+.2f}%) ZF=${_zf:,.{_fmt_v}f}'
                    f' | κ={_kappa:+.3f}({"PUT_DOM" if _kappa>0.05 else "CALL_DOM" if _kappa<-0.05 else "中性"})'
                )
            else:
                gex_verdict_lines = (
                    f'\n✅ GEX: 正Gamma区({(_px_v-_zf)/_px_v*100:+.2f}%) ZF=${_zf:,.{_fmt_v}f}'
                    f' | κ={_kappa:+.3f}({"CALL_DOM" if _kappa<-0.05 else "PUT_DOM" if _kappa>0.05 else "中性"})'
                )
            if _harv_lo > 0 and _harv_hi > 0:
                gex_verdict_lines += f'\n   HAR-RV区间: ${_harv_lo:,.{_fmt_v}f}~${_harv_hi:,.{_fmt_v}f}'

        # ── 逆趋势抄底标注 (BEAR体制+LONG信号) ──
        _regime_v = _sv.get('regime', '')
        _sig_v2   = _sv.get('signal_dir', signal_dir)
        _hurst_v2 = float(_sv.get('hurst', 0) or 0)
        _bear_regime = any(x in str(_regime_v) for x in ['BEAR','CHOP'])
        _bull_regime = any(x in str(_regime_v) for x in ['BULL','TREND_UP'])
        if _sig_v2 == 'LONG' and _bear_regime:
            _contra_note = '逆趋势抄底'
            if _hurst_v2 >= 0.9:
                gex_verdict_lines += (
                    f'\n⚠️ 逆势警告: {_regime_v}+Hurst={_hurst_v2:.2f}'
                    f' = 下跌趋势极强 此多单为逆趋势抄底'
                    f'\n   铁律: 仓位≤5% | 触发条件加严(Taker>1.1+止跌K)'
                )
            else:
                gex_verdict_lines += (
                    f'\n⚠️ 逆势警告: {_regime_v} = 熊市体制做多 注意仓位控制'
                )
        elif _sig_v2 == 'SHORT' and _bull_regime:
            gex_verdict_lines += (
                f'\n⚠️ 逆势警告: {_regime_v} = 牛市体制做空 注意仓位控制'
            )

        # ── EQL权重层 ──
        _eql_lo = float(_sv.get('eql_lo', 0) or 0)
        _eql_hi = float(_sv.get('eql_hi', 0) or 0)
        _eql_lo_sw = bool(_sv.get('eql_lo_swept', False))
        _eql_hi_sw = bool(_sv.get('eql_hi_swept', False))
        _eql_lo_d  = float(_sv.get('eql_lo_dist', 0) or 0)
        _eql_hi_d  = float(_sv.get('eql_hi_dist', 0) or 0)
        if _eql_lo > 0 or _eql_hi > 0:
            _eql_parts = []
            _px_eql = float(_sv.get('price', _px_v) or _px_v)
            if _eql_hi > 0:
                _pos_hi = '上方' if _eql_hi > _px_eql else '下方'
                sw_ic = '✅已猎杀' if _eql_hi_sw else '⬜未猎杀'
                _eql_parts.append(f'EQH={_pos_hi}${_eql_hi:,.{_fmt_v}f}({_eql_hi_d:+.1f}%){sw_ic}')
            if _eql_lo > 0:
                _pos_lo = '上方' if _eql_lo > _px_eql else '下方'
                sw_ic = '✅已猎杀' if _eql_lo_sw else '⬜未猎杀'
                _eql_parts.append(f'EQL={_pos_lo}${_eql_lo:,.{_fmt_v}f}({_eql_lo_d:+.1f}%){sw_ic}')
            # 信号权重调整逻辑(基于位置判断)
            _eql_below_unswept = _eql_lo > 0 and _eql_lo < _px_eql and not _eql_lo_sw
            _eql_above_swept   = _eql_lo > 0 and _eql_lo > _px_eql and _eql_lo_sw
            if _sig_v == 'SHORT' and _eql_below_unswept:
                eql_verdict_lines = '\n📌 EQL: ' + ' | '.join(_eql_parts) + ' → 下方EQL未扫=主力目标在下 SHORT有效'
            elif _sig_v == 'SHORT' and _eql_above_swept:
                eql_verdict_lines = '\n⚠️ EQL: ' + ' | '.join(_eql_parts) + ' → 价格跌穿上方EQL=多头已猎杀 SHORT降权'
            elif _sig_v == 'LONG' and _eql_above_swept:
                eql_verdict_lines = '\n📌 EQL: ' + ' | '.join(_eql_parts) + ' → 上方EQL已被猎杀=主力目标达成 底部确认'
            elif _sig_v == 'LONG' and _eql_hi > 0 and not _eql_hi_sw:
                _pos = '上方' if _eql_hi > _px_eql else '下方'
                eql_verdict_lines = '\n📌 EQL: ' + ' | '.join(_eql_parts) + f' → EQH{_pos}未扫 LONG信号有效'
            else:
                eql_verdict_lines = '\n📌 EQL: ' + ' | '.join(_eql_parts)

        # ── 极值信号层 ──
        _hurst  = float(_sv.get('hurst', 0) or 0)
        _rsi_cd = _sv.get('cycle_data', {}) or {}
        _rsi5m  = float((_rsi_cd.get('5M') or {}).get('rsi', 50) or 50)
        _rsi15m = float((_rsi_cd.get('15M') or {}).get('rsi', 50) or 50)
        _rsi1w  = float((_rsi_cd.get('1W') or {}).get('rsi', 50) or 50)
        _fear_greed = int(_sv.get('fear_greed', 50) or 50)
        _extreme_parts = []
        if _hurst >= 0.95:
            _extreme_parts.append(f'🌟Hurst={_hurst:.3f}极强趋势(历史极值)')
        if _rsi15m <= 20:
            _extreme_parts.append(f'🔴RSI15M={_rsi15m:.0f}历史极超卖')
        if _rsi1w <= 20:
            _extreme_parts.append(f'🔴RSI1W={_rsi1w:.0f}历史极底')
        if _iv >= 90:
            _extreme_parts.append(f'⚡IV={_iv:.0f}%大波动临近')
        if _fear_greed <= 10:
            _extreme_parts.append(f'😱恐贪={_fear_greed}极恐=历史底部区')
        if _extreme_parts:
            extreme_signal_lines = '\n🚨 极值信号: ' + ' | '.join(_extreme_parts)

        # ── Step15 跨周期共振得分 (描述已发生结构，非预判方向) ──
        _res_bull  = int(_sv.get('resonance_bull', 0) or 0)
        _res_bear  = int(_sv.get('resonance_bear', 0) or 0)
        _res_sig   = _sv.get('resonance_signal', '')
        _res_score = float(_sv.get('resonance_score', 0) or 0)
        _whale_v   = _sv.get('whale_signal', '')
        _eql_lo_sw = bool(_sv.get('eql_lo_swept', False))
        _eql_hi_sw = bool(_sv.get('eql_hi_swept', False))
        _fear_v    = int(_sv.get('fear_greed', 50) or 50)
        _cvd_v     = float(_sv.get('cvd_1h', 0) or 0)
        # 物理信号优先级裁决
        _phys_bull = sum([
            'BULL' in str(_whale_v),         # 鲸鱼偏多
            _eql_lo_sw,                       # 下方EQL已猎杀=主力目标达成
            _fear_v <= 15,                    # 极恐=历史底部
            _cvd_v > 500,                     # CVD强买方
        ])
        _phys_bear = sum([
            'BEAR' in str(_whale_v),
            not _eql_lo_sw and _sv.get('signal_dir','') == 'SHORT',
            _fear_v >= 85,
            _cvd_v < -500,
        ])
        # 共振与物理信号的裁决关系
        _conflict = (_res_bear >= 4 and _phys_bull >= 2) or (_res_bull >= 4 and _phys_bear >= 2)
        if _res_bull + _res_bear > 0:
            _res_ic = '🟢' if _res_bull > _res_bear else '🔴' if _res_bear > _res_bull else '⚪'
            _res_detail = '/'.join([
                _sv.get('resonance_detail', {}).get(tf, {}).get('dir', '?')[0].upper()
                for tf in ['5M','15M','1H','4H','1D','1W']
                if _sv.get('resonance_detail', {}).get(tf)
            ])
            _res_note = '(滞后·描述已发生下跌)' if _res_bear >= 5 and _phys_bull >= 2 else                         '(滞后·描述已发生上涨)' if _res_bull >= 5 and _phys_bear >= 2 else ''
            extreme_signal_lines += (
                f'\n📊 技术共振{_res_ic}: {_res_sig}({_res_score:+.0f}){_res_note}'
                f' [{_res_detail}] 多{_res_bull}/空{_res_bear}/6'
            )
            if _conflict:
                extreme_signal_lines += (
                    f'\n⚡ 裁决: 物理信号({_phys_bull}多/{_phys_bear}空) > 技术共振'
                    f' | 物理优先={"多头信号" if _phys_bull > _phys_bear else "空头信号"}'
                )
        # ── MACD实时金叉/死叉 ──
        _mc1h = _sv.get('macd_cross_1h', '')
        _mc4h = _sv.get('macd_cross_4h', '')
        _mh1h = float(_sv.get('macd_hist_1h', 0) or 0)
        _mh4h = float(_sv.get('macd_hist_4h', 0) or 0)
        if _mc1h or _mc4h:
            _mc1h_ic = '🟢' if _mc1h=='BULL' else '🔴' if _mc1h=='BEAR' else '⚪'
            _mc4h_ic = '🟢' if _mc4h=='BULL' else '🔴' if _mc4h=='BEAR' else '⚪'
            extreme_signal_lines += (
                f'\n📉 MACD: 1H={_mh1h:+.1f}{_mc1h_ic} 4H={_mh4h:+.1f}{_mc4h_ic}'
            )
        # ── FR趋势 ──
        _fr_trend = _sv.get('fr_trend', '')
        _fr_8h    = float(_sv.get('fr_8h_avg', 0) or 0)
        if _fr_trend and _fr_8h != 0:
            _fr_ic = '🔴' if (_fr_trend=='RISING' and _fr_8h>0) else '🟢' if _fr_trend=='FALLING' else '⚪'
            extreme_signal_lines += f'\n💰 FR均值: {_fr_8h*100:.4f}% 趋势={_fr_trend}{_fr_ic}'
    except Exception:
        pass  # 三层裁决失败不阻断输出

    return (
        f'🌿 姓赵不宣 | {sym} 今日布局\n'
        f'——— {sym} ${p:,.1f} ———\n'
        f'{icon} {dir_cn}｜挂单区 ${e_lo:,.1f}~${e_hi:,.1f}\n'
        f'触发条件: {trigger}\n'
        f'止损 ${sl:,.1f}｜目标 {tp_str}\n'
        f'⚠️ RR={rr:.1f}｜EV={ev:+.3f}%{atr_note}'
        f'{gex_verdict_lines}'
        f'{eql_verdict_lines}'
        f'{extreme_signal_lines}'
        f'{p2_block}'
        f'{threeline_block}\n\n'
        f'🌿 姓赵不宣 | 不是建议'
    )


def _sim(sym: str) -> dict:
    """
    --sim 模式：从实际state文件读取数据用于测试。
    若文件不存在则用模拟数据。
    """
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent))
        from brahma_data_bus import load_databus
        return load_databus(sym)
    except Exception as e:
        print(f'[sim] load_databus失败({e})，使用模拟数据')

    # 兜底模拟数据
    if sym == 'BTC':
        return {
            'sym': 'BTC', 'price': 97000.0,
            'signal_dir': 'WAIT', 'ev_pct': -0.5, 'ev_val': -485.0,
            'entry_lo': 96500.0, 'entry_hi': 97000.0,
            'sl': 95000.0, 'tp1': 99500.0, 'tp2': 101000.0, 'tp3': 0.0,
            'rr': 1.67, 'atr_1h': 800.0, 'regime': 'TREND_UP',
            'score_final': 42.0,
        }
    else:  # ETH
        return {
            'sym': 'ETH', 'price': 3600.0,
            'signal_dir': 'SHORT', 'ev_pct': 1.2, 'ev_val': 43.2,
            'entry_lo': 3580.0, 'entry_hi': 3600.0,
            'sl': 3680.0, 'tp1': 3450.0, 'tp2': 3380.0, 'tp3': 0.0,
            'rr': 1.88, 'atr_1h': 50.0, 'regime': 'TREND_DOWN',
            'score_final': 51.0,
        }


if __name__ == '__main__':
    """
    命令行测试模式：
      python3 brahma_renderer.py --sim BTC
      python3 brahma_renderer.py --sim ETH
      python3 brahma_renderer.py --sim BTC ETH
    """
    args = sys.argv[1:]

    # 解析 --sim 参数
    syms = []
    if '--sim' in args:
        idx = args.index('--sim')
        # 收集 --sim 后的所有非标志参数
        for a in args[idx + 1:]:
            if not a.startswith('--'):
                syms.append(a.upper())

    if not syms:
        syms = ['BTC', 'ETH']

    for sym in syms:
        print(f'\n=== {sym} 渲染测试 ===')
        d = _sim(sym)
        result = render_vip(d)
        print(result)

        # 验证
        ev = float(d.get('ev_pct', 0) or 0)
        sig = d.get('signal_dir', 'WAIT')
        if ev < 0 or sig in ('WAIT', 'NONE', 'NEUTRAL', ''):
            assert '🟡' in result, f'{sym} EV负/WAIT但未显示🟡'
            print(f'✅ {sym} EV守卫正确（EV={ev:.3f}%，dir={sig}）')
        elif sig == 'SHORT':
            assert '🔴' in result, f'{sym} SHORT但未显示🔴'
            print(f'✅ {sym} 空单渲染正确（EV={ev:.3f}%）')
        elif sig == 'LONG':
            assert '🟢' in result, f'{sym} LONG但未显示🟢'
            print(f'✅ {sym} 多单渲染正确（EV={ev:.3f}%）')
