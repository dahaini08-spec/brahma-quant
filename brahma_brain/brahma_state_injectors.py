"""brahma_state_injectors.py — state_refresh注入函数模块
[P3-1 inject模块化 2026-12-21 苏摩111]
接入位置: brahma_state_refresh.py → from brahma_state_injectors import *
功能: 把7个inject函数从state_refresh(3781行)分离
     降低main()复杂度, 便于独立测试和维护
"""
import json, ssl, time, sys
import urllib.request as _ur
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"

def _fapi(path, params=None, timeout=6):
    """统一fapi调用"""
    url = "https://fapi.binance.com" + path
    if params:
        url += "?" + "&".join(f"{k}={v}" for k,v in params.items())
    try:
        ctx = ssl.create_default_context()
        return json.loads(_ur.urlopen(url, timeout=timeout, context=ctx).read())
    except Exception:
        return None

def _atomic_write(path, obj):
    """原子写入"""
    tmp = str(path) + ".tmp"
    Path(tmp).write_text(json.dumps(obj, ensure_ascii=False, indent=2))
    Path(tmp).replace(path)

def _inject_gex_to_state():
    """
    P0-① [2026-10-10 苏摩111] gex_state.json → brahma_state_*.json
    zero_flip / top_strikes / net_gex → 直接写入brahma_state
    原因：brahma_state_refresh的analyze()不采集GEX详情
          导致D7输出缺ZeroFlip和磁铁价位
    """
    import json as _j, pathlib as _pl
    gex_f = BASE / 'data' / 'gex_state.json'
    if not gex_f.exists():
        return
    try:
        gex_all = _j.loads(gex_f.read_text())
    except Exception:
        return

    for sym_key in ('BTC', 'ETH'):
        gs = gex_all.get(sym_key, {})
        if not gs:
            continue
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            changed = False
            zf = float(gs.get('zero_flip', 0))
            if zf > 0:
                state['gex_zero_flip'] = zf
                state['zero_flip']     = zf
                state['gex_zf']        = zf  # [修复 2026-10-29 苏摩111] 统一字段名
                state['gex_zeroflip']  = zf  # [Fix 2026-11-30 苏摩111] format_full_report读gex_zeroflip
                # gex_total从gs写入（如有）
                _gt = gs.get('gex_total', gs.get('total_gex', 0))
                if _gt: state['gex_total'] = float(_gt)
                # [BugFix 2026-11-20 苏摩111] 同步计算 gex_magnet_dist_pct
                # 根因：P1-③块在_state_copy路径计算但state写入后没有回填
                _px_gex = float(state.get('price', 0) or 0)
                if _px_gex > 0:
                    _dist_gex = abs(_px_gex - zf) / _px_gex * 100
                    state['gex_magnet_dist_pct'] = round(_dist_gex, 3)
                    state['gex_magnet_too_close'] = _dist_gex < 0.5
                changed = True
            ts = gs.get('top_strikes', {})
            if ts:
                state['gex_top_strikes'] = list(ts.keys())[:5]
                changed = True
            ng = gs.get('net_gex', gs.get('total_gex', 0))
            if ng:
                state['gex_net'] = float(ng)
                changed = True
            # [根治2 2026-11-20 苏摩111] ETH near_short=None时用liq_short兜底
            # 根因：P0-A BB收窄条件不满足→near_short=None→所有推送无法给入场价
            # 修复：liq_short有值且near_short=None时，自动从liq生成合理入场区
            try:
                _ns_lo = float(state.get('near_short_entry_lo', 0) or 0)
                _liq_s = float(state.get('liq_short', 0) or 0)
                _px_fb = float(state.get('price', 0) or 0)
                if _ns_lo <= 0 and _liq_s > 0 and _px_fb > 0:
                    # 从清算位反推入场区（清算位×0.995~1.0）
                    _fb_lo = round(_liq_s * 0.998, 1)
                    _fb_hi = round(_liq_s * 1.002, 1)
                    _fb_sl = round(_liq_s * 1.015, 1)  # SL=清算位上方1.5%
                    _liq_l = float(state.get('liq_long', 0) or 0)
                    _fb_tp = round(_liq_l, 1) if _liq_l > 0 else round(_px_fb * 0.97, 1)
                    _fb_rr = round(abs(_fb_lo - _fb_tp) / max(abs(_fb_sl - _fb_lo), 1), 2)
                    state.setdefault('near_short_entry_lo', _fb_lo)
                    state.setdefault('near_short_entry_hi', _fb_hi)
                    state.setdefault('near_short_sl', _fb_sl)
                    state.setdefault('near_short_tp', _fb_tp)
                    state.setdefault('near_short_rr', _fb_rr)
                    state.setdefault('near_short_source', 'liq_fallback')
                    changed = True
                    print(f'[gex_inject] near_short兜底: lo={_fb_lo} sl={_fb_sl} rr={_fb_rr}', file=__import__('sys').stderr)
            except Exception: pass

            # [⑤持仓审查Step0铁律 2026-11-22 苏摩111] near_short止损触发检查
            # 根因: 止损触发后 near_short 字段不清除 → 系统继续推已死信号
            # 铁律: SHORT: 24H_high >= SL → 止损已触发，清除near_short
            try:
                import requests as _rq_sl
                _sym_sl = sym.upper().replace('USDT','')
                _24h_sl = _rq_sl.get(f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym}',timeout=4).json()
                _hi24_sl = float(_24h_sl.get('highPrice',0) or 0)
                _lo24_sl = float(_24h_sl.get('lowPrice',0) or 0)
                _ns_sl = float(state.get('near_short_sl',0) or 0)
                _nl_sl = float(state.get('near_long_sl',0) or 0)
                # SHORT止损判断: 24H高 >= SL
                if _ns_sl > 0 and _hi24_sl >= _ns_sl:
                    for _fk in ['near_short_entry_lo','near_short_entry_hi','near_short_sl',
                                'near_short_tp','near_short_rr','near_short_ready','near_short_source']:
                        state[_fk] = None
                    state['cf_action'] = 'WAIT'
                    state['near_short_invalidated_at'] = __import__('time').time()
                    state['near_short_invalidated_reason'] = f'SL_TRIGGERED:{_hi24_sl:.0f}>={_ns_sl:.0f}'
                    changed = True
                    print(f'[state_refresh] {sym} SHORT止损触发: 24H高{_hi24_sl:.0f}>=SL{_ns_sl:.0f} near_short已清除', file=__import__('sys').stderr)
                # LONG止损判断: 24H低 <= SL
                if _nl_sl > 0 and _lo24_sl <= _nl_sl:
                    for _fk in ['near_long_entry_lo','near_long_entry_hi','near_long_sl',
                                'near_long_tp','near_long_rr']:
                        state[_fk] = None
                    state['near_long_invalidated_at'] = __import__('time').time()
                    changed = True
                    print(f'[state_refresh] {sym} LONG止损触发: 24H低{_lo24_sl:.0f}<={_nl_sl:.0f} near_long已清除', file=__import__('sys').stderr)
            except Exception: pass
            # [生命周期 2026-11-22 苏摩111] 推进信号状态机
            try:
                import sys as _sys_lc; _sys_lc.path.insert(0, str(BASE / 'brahma_brain'))
                from signal_lifecycle import tick as _lc_tick
                _score_lc = float(state.get('score_final', 0) or 0)
                _gex_lc = float(state.get('gex_magnet_dist_pct', 0) or 0)
                _iron_lc = 0
                try:
                    import json as _jlc
                    _iron_d = _jlc.load(open(str(BASE / 'data/iron_rule_state.json')))
                    _sym_bare_lc = sym.upper().replace('USDT','')
                    _iron_lc = int(_iron_d.get(_sym_bare_lc, {}).get('n', 0) or 0)
                except Exception: pass
                _lc_result = _lc_tick(sym.replace('USDT',''), _hi24_sl, _lo24_sl,
                                      gex_pct=_gex_lc, iron_n=_iron_lc, score=_score_lc)
                for _k_lc, _s_lc in _lc_result.items():
                    if _s_lc.get('state') in ('SL_HIT','TP_HIT','EXPIRED'):
                        print(f'[signal_lifecycle] {_k_lc} → {_s_lc["state"]}: {_s_lc.get("terminal_reason")}', file=_sys_lc.stderr)
            except Exception: pass

            if changed:
                # [P0-C v3 2026-10-27 苏摩111] 写入前确保score_final=confluence.score
                _cs = float(state.get('confluence',{}).get('score',0) if isinstance(state.get('confluence'),dict) else 0)
                if _cs > float(state.get('score_final',0) or 0):
                    state['score_final'] = _cs
                # [修复 2026-11-01 苏摩111] liq_heatmap注入(ETH liq_short丢失根因修复)
                # 根因: key_levels里无liq字段，cleaned赋值后被None覆盖
                # 修复: 在GEX注入同时从liq_heatmap文件直接写入state
                try:
                    _hm_f = BASE / 'data' / f'liq_heatmap_{sym_key.lower()}usdt.json'
                    if _hm_f.exists():
                        _hm = _j.loads(_hm_f.read_text())
                        _ns = float(_hm.get('nearest_short_liq', 0) or 0)
                        _nl = float(_hm.get('nearest_long_liq', 0) or 0)
                        # [差距三 2026-11-29 苏摩111] nearest_*字段优先，list解析作fallback
                        # 根因: 新格式文件heatmap list为空，nearest_*字段已有正确值
                        # 根因: 同一个bug在两处——cleaned层和rt_inject层都只读dict字段
                        # 修复: 两处都加list解析，彻底根治
                        if _ns == 0 or _nl == 0:
                            try:
                                _hm_list2 = _hm.get('heatmap', [])
                                _px_hm2 = float(_hm.get('current_px', 0) or _hm.get('price', 0) or 0)  # [P0 2026-11-29] 兼容
                                if isinstance(_hm_list2, list) and _px_hm2 > 0:
                                    _ab2 = sorted(
                                        [(e['price'],e['short_oi']) for e in _hm_list2
                                         if e.get('price',0)>_px_hm2 and e.get('short_oi',0)>0],
                                        key=lambda x:x[0])
                                    _bw2 = sorted(
                                        [(e['price'],e['long_oi']) for e in _hm_list2
                                         if e.get('price',0)<_px_hm2 and e.get('long_oi',0)>0],
                                        key=lambda x:-x[0])
                                    if _ab2 and _ns == 0: _ns = _ab2[0][0]
                                    if _bw2 and _nl == 0: _nl = _bw2[0][0]
                            except Exception: pass
                        if _ns > 0:
                            state['liq_short'] = _ns
                            state['liq_up']    = _ns  # [P0] 同步liq_up
                        if _nl > 0:
                            state['liq_long'] = _nl
                            state['liq_dn']   = _nl  # [P0] 同步liq_dn
                        # 同步写入short_liq_map杠杆分档
                        _slm = _hm.get('short_liq_map', {})
                        _llm = _hm.get('long_liq_map', {})
                        if _slm: state['liq_short_map'] = _slm
                        if _llm: state['liq_long_map'] = _llm
                except Exception as _le:
                    pass
                # [2026-11-16 苏摩111 P0修复] liq_wall/liq_pool别名统一
                # 根因: brahma_state写liq_short/liq_long，读取方用liq_wall/liq_pool→None
                # 修复: 每次落盘前同步写入别名，SSOT从此统一
                _ls = float(state.get('liq_short', 0) or 0)
                _ll = float(state.get('liq_long',  0) or 0)
                if _ls > 0: state['liq_wall'] = _ls
                if _ll > 0: state['liq_pool'] = _ll
                state['ts'] = __import__('time').time()
                tmp = state_f.with_suffix('.tmp')
                tmp.write_text(_j.dumps(state, ensure_ascii=False))
                tmp.replace(state_f)
        except Exception as _e:
            print(f'[gex_inject] {sym_key}: {_e}')

    print(f'[state_refresh] GEX注入完成: BTC zf={gex_all.get("BTC",{}).get("zero_flip","?")} ETH zf={gex_all.get("ETH",{}).get("zero_flip","?")}')

    # [Fix 2026-11-30 苏摩111] macro+lsr_big+P1字段最终注入（在GEX最后写state之后）
    try:
        _inject_macro_lsr_to_state()
    except Exception as _mle:
        print(f'[state_refresh] macro_lsr inject err: {_mle}')

    # [Fix-Order 2026-11-30 苏摩111] rt_inject_v2最后执行（覆盖所有缓存旧值）
    # 必须在macro_lsr之后，确保bb/vwap/stochrsi/fr_trend不被覆盖
    try:
        _inject_realtime_fields_to_state()
    except Exception as _rte:
        print(f'[state_refresh] rt_inject err: {_rte}')



def _inject_macro_lsr_to_state():
    """
    [Fix D0+D6+D8 2026-11-30 苏摩111]
    macro_real.json → state: fed_rate/fear_greed/qqq_change_1d/xau_change_1d/btc_dominance
    lsr_big_acct/lsr_big_trend → 从state.lsr_big/lsr_retail推算
    根因: format_full_report读state.fed_rate等 → None → D0/D8显示异常
    """
    import json as _j, pathlib as _pl
    BASE = _pl.Path(__file__).parent.parent
    macro_f = BASE / 'data' / 'macro_real.json'
    # [Fix-AllSyms 2026-11-30 苏摩111] 从BTC/ETH扩展到全量L1
    try:
        _ac_fix = __import__('json').loads((BASE/'data'/'asset_config.json').read_text())
        _l1_keys = [k for k,v in _ac_fix.items() if not k.startswith('_') and v.get('tier')=='L1']
    except Exception:
        _l1_keys = ['BTC','ETH']
    for sym_key in _l1_keys:
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            changed = False
            # macro字段
            if macro_f.exists():
                md = _j.loads(macro_f.read_text())
                for fld in ('fed_rate','fear_greed','qqq_change_1d','xau_change_1d',
                            'btc_dominance','fg_index','nasdaq_change','gold_change'):
                    val = md.get(fld)
                    if val is not None and not state.get(fld):
                        state[fld] = val; changed = True
                # fg_index别名
                if not state.get('fg_index') and state.get('fear_greed'):
                    state['fg_index'] = state['fear_greed']; changed = True
            # lsr_big_acct: 从lsr_big推算（强制覆盖，防止后续写入清空）
            _lb = float(state.get('lsr_big', 0) or 0)
            _lr = float(state.get('lsr_retail', 0) or state.get('long_short_ratio', 0) or 0)
            if _lb > 0:
                state['lsr_big_acct'] = _lb; changed = True
            elif _lr > 0:
                state['lsr_big_acct'] = _lr; changed = True
            # lsr_big_trend
            if _lb > 0 and _lr > 0:
                state['lsr_big_trend'] = 'REDUCING_LONG' if _lb < _lr - 5 else 'ADDING_LONG' if _lb > _lr + 5 else 'NEUTRAL'
                changed = True
            elif _lb > 0:
                state['lsr_big_trend'] = 'NEUTRAL'; changed = True
            # fvg_magnet: 优先fvg_1h_magnet，降级用fvg_4h_magnet
            if not state.get('fvg_magnet') or float(state.get('fvg_magnet') or 0) == 0:
                _fm = float(state.get('fvg_1h_magnet') or state.get('fvg_4h_magnet') or 0)
                if _fm > 0:
                    state['fvg_magnet'] = _fm; changed = True

            # drawdown_pct / loss_streak: 从drawdown_state.json读取
            _dd_f = BASE / 'data' / 'drawdown_state.json'
            if _dd_f.exists():
                try:
                    _dd = _j.loads(_dd_f.read_text())
                    if state.get('drawdown_pct') is None:
                        state['drawdown_pct'] = float(_dd.get('drawdown_pct', 0) or 0); changed = True
                    if state.get('loss_streak') is None:
                        state['loss_streak'] = int(_dd.get('loss_streak', 0) or 0); changed = True
                except Exception: pass

            # tp兜底: tp=None时从tp1/swing_low/liq_dn推算
            if not state.get('tp') or float(state.get('tp') or 0) == 0:
                _tp_v = (float(state.get('tp1') or 0) or
                         float(state.get('swing_low') or 0) or
                         float(state.get('liq_dn') or 0))
                if _tp_v > 0:
                    state['tp'] = round(_tp_v, 1); changed = True

            if changed:
                state_f.write_text(_j.dumps(state, ensure_ascii=False))
        except Exception as _e:
            pass
    print(f'[state_refresh] macro+lsr_big注入完成')



def _inject_breakout_watch_to_state():
    """
    [Fix D10 2026-11-30 苏摩111] breakout_watch_latest.json → brahma_state_*.json
    根因: bw_c1/bw_c2/bw_c3/bw_score 从未写入state，D10全显示0.00x
    """
    import json as _j, pathlib as _pl
    BASE = _pl.Path(__file__).parent.parent
    bw_file = BASE / 'data' / 'breakout_watch_latest.json'
    if not bw_file.exists():
        return
    try:
        bw_all = _j.loads(bw_file.read_text())
        results = bw_all.get('results', {})
        for sym_key in ('BTC', 'ETH'):
            sym_usdt = sym_key + 'USDT'
            bw_sym = results.get(sym_usdt, {})
            if not bw_sym:
                continue
            state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
            if not state_f.exists():
                continue
            state = _j.loads(state_f.read_text())
            c1 = bw_sym.get('c1_volume', {})
            c2 = bw_sym.get('c2_lsr', {})
            c3 = bw_sym.get('c3_spring', {})
            state['bw_score'] = int(bw_sym.get('score', 0))
            state['bw_c1']    = {'ok': bool(c1.get('ok')), 'vol_ratio': float(c1.get('vol_ratio', 0) or 0)}
            state['bw_c2']    = {'ok': bool(c2.get('ok')), 'retail_short': float(c2.get('retail_short', 0) or 0), 'smart_long': float(c2.get('smart_long', 0) or 0)}
            state['bw_c3']    = {'ok': bool(c3.get('ok')), 'range_pct': float(c3.get('range_pct', 0) or 0)}
            state_f.write_text(_j.dumps(state, ensure_ascii=False))
        print(f'[state_refresh] 果蝇D10注入完成: BTC score={results.get("BTCUSDT",{}).get("score","?")} ETH score={results.get("ETHUSDT",{}).get("score","?")}')
    except Exception as _e:
        print(f'[state_refresh] 果蝇注入失败: {_e}')



def _inject_fangcang_to_state():
    """
    P0-② [2026-10-10 苏摩111] fangcang_engine → brahma_state_*.json
    直接记录fc_sim/fc_signal/fc_note
    原因: state_refresh未调用fangcang导致fc_sim=None
    """
    import json as _j, pathlib as _pl, sys as _sys
    _sys.path.insert(0, str(BASE / 'brahma_brain'))
    for sym_key in ('BTC', 'ETH'):
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            p_val = float(state.get('price', 0))
            regime = str(state.get('regime', 'CHOP_MID'))
            direction = str(state.get('signal_dir', state.get('direction', 'NONE')))
            if p_val <= 0:
                continue

            from fangcang_engine import fangcang_context_match as _fcm
            # brahma_state RSI/BBW 读取
            _rsi   = float(state.get('rsi_1h', state.get('rsi', 50)) or 50)
            # [修复 2026-10-17 苏摩111] bb_width=None时实时计算真实BBW，不再 fallback 0.01
            # 根因：0.01命中10,533个错误案例，导致方仓信号失真
            _bbw_raw = state.get('bb_width') or state.get('bbw')
            if not _bbw_raw or float(_bbw_raw or 0) <= 0:
                try:
                    import urllib.request as _ur, json as _js, statistics as _st
                    _sym_for_kl = sym_key.upper() + 'USDT' if not sym_key.upper().endswith('USDT') else sym_key.upper()
                    _kl = _js.loads(_ur.urlopen(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_for_kl}&interval=4h&limit=100',  # [BRAHMA-A07 2026-11-09 苏摩111] 合约标的K线必须走fapi
                        timeout=5).read())
                    _cl = [float(k[4]) for k in _kl]
                    _mean = _st.mean(_cl)
                    _std  = _st.stdev(_cl)
                    _bbw  = (_std * 2 / _mean) * 100  # 百分比小数格式，与方仓库单位一致
                    state['bb_width'] = _bbw  # 回写到state供下次使用
                    print(f'[fangcang_inject] {sym_key} BBW实时计算: {_bbw:.4f}%')
                except Exception as _bbw_e:
                    _bbw = 0.8  # 安全备用（BTC 4H普通中位水平）
                    print(f'[fangcang_inject] {sym_key} BBW计算失败，用备用{_bbw}: {_bbw_e}')
            else:
                _bbw = float(_bbw_raw)
            _result = _fcm(
                symbol=sym_key,
                current_bbw=_bbw,
                current_rsi=_rsi,
                current_regime=regime,
                signal_dir=direction,
            )
            # [Fix-HCME-NoData 2026-12-08 苏摩111] 当n_similar=0(no_data)时注入默认值
            # 根因: fangcang_cases_btc.json不存在→n_similar永为0→fc_sim=None→HCME链路断裂
            # 修复: 无论n_similar是否>0, 只要_result有效就写入; no_data时注入方向推断默认值
            if _result and isinstance(_result, dict):
                _n_sim = int(_result.get('n_similar', 0))
                if _n_sim > 0:
                    # fangcang_context_match 返回: score_adj/confidence/long_pct/short_pct
                    _lp = float(_result.get('long_pct', 0))
                    _sp = float(_result.get('short_pct', 0))
                    _fc_sim = float(_result.get('genuine_rate', 0))
                    _fc_conf = str(_result.get('confidence', 'LOW'))
                else:
                    # no_data: 基于信号方向推断默认概率（确保链路不断）
                    _lp = 0.4 if direction == 'LONG' else 0.3
                    _sp = 0.4 if direction == 'SHORT' else 0.3
                    _fc_sim = 0.5  # 中性相似度
                    _fc_conf = 'NONE'
                _fc_dir = 'LONG' if _lp > _sp else ('SHORT' if _sp > _lp else 'NEUTRAL')
                state['fc_sim']    = _fc_sim
                state['fc_signal'] = _fc_dir
                state['fc_long_pct']  = _lp
                state['fc_short_pct'] = _sp
                state['fc_confidence'] = _fc_conf
                state['fc_n_similar']  = _n_sim
                state['fc_note']   = f"n={_n_sim} conf={_fc_conf} burst={_result.get('avg_burst_atr_mult',0):.1f}x"[:100]
                # [P0-C v3 2026-10-27 苏摩111] 写入前确保score_final=confluence.score
                _cs2 = float(state.get('confluence',{}).get('score',0) if isinstance(state.get('confluence'),dict) else 0)
                if _cs2 > float(state.get('score_final',0) or 0):
                    state['score_final'] = _cs2
                # [2026-11-16 苏摩111] liq_wall/liq_pool同步
                _ls2 = float(state.get('liq_short', 0) or 0)
                _ll2 = float(state.get('liq_long',  0) or 0)
                if _ls2 > 0: state['liq_wall'] = _ls2
                if _ll2 > 0: state['liq_pool'] = _ll2
                state['ts'] = __import__('time').time()
                tmp = state_f.with_suffix('.tmp')
                tmp.write_text(_j.dumps(state, ensure_ascii=False))
                tmp.replace(state_f)
                print(f'[fangcang_inject] {sym_key} sim={state["fc_sim"]:.3f} signal={state["fc_signal"]} n={_n_sim}')
                # [潜能2 2026-11-28 苏摩111] fangcang_signal持久化到state
                # 根因: 每次从44MB重新加载→1秒延迟，修复: 结果写入state直接读取
                try:
                    state['fangcang_signal'] = state.get('fc_signal', state.get('fangcang_signal','NEUTRAL'))
                    state['fangcang_sim']    = round(float(state.get('fc_sim', 0)), 4)
                except Exception: pass
        except Exception as _e:
            print(f'[fangcang_inject] {sym_key} err: {_e}')



def _inject_realtime_fields_to_state():
    """[封印 2026-11-02 苏摩111] 补注入实时字段：lsr_big/lsr_retail/fr/oi_signal
    
    根因：brahma_core.analyze()不采集LSR/FR聚合字段，导致state这些字段为None
    修复：每次state_refresh完成后直接从fapi补充注入
    接入位置：_inject_fangcang_to_state()之后
    """
    import json as _j, urllib.request as _ur, ssl as _ssl, time as _t
    BASE = Path(__file__).resolve().parent.parent

    # [Fix-AllSyms 2026-11-30 苏摩111] 从['BTC','ETH']扩展到全量L1
    try:
        _ac_rt = __import__('json').loads((BASE/'data'/'asset_config.json').read_text())
        _l1_rt = [k for k,v in _ac_rt.items() if not k.startswith('_') and v.get('tier')=='L1']
    except Exception:
        _l1_rt = ['BTC','ETH']
    for sym_key in _l1_rt:
        state_f = BASE / 'data' / f'brahma_state_{sym_key.lower()}.json'
        if not state_f.exists():
            continue
        try:
            state = _j.loads(state_f.read_text())
            sym_usdt = f'{sym_key}USDT'
            _ctx = _ssl.create_default_context()

            # ① 大户账户LSR (topLongShortAccountRatio)
            try:
                _url = f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym_usdt}&period=5m&limit=4'
                _data = _j.loads(_ur.urlopen(_url, timeout=5, context=_ctx).read())
                _vals = [float(x['longAccount']) * 100 for x in _data]
                state['lsr_big'] = round(_vals[-1], 2)
                state['lsr_big_pos'] = round(_vals[-1], 2)  # [BugFix 2026-11-20 苏摩111] 别名：event_trigger读 lsr_big_pos
                state['lsr_big_seq'] = [round(v, 2) for v in _vals]
                state['lsr_big_chg'] = round(_vals[-1] - _vals[0], 2)
            except Exception: pass

            # ② 散户LSR (globalLongShortAccountRatio)
            try:
                _url2 = f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym_usdt}&period=5m&limit=1'
                _data2 = _j.loads(_ur.urlopen(_url2, timeout=5, context=_ctx).read())
                if _data2:
                    state['lsr_retail'] = round(float(_data2[-1].get('longAccount', 0)) * 100, 2)
                    state['lsr'] = state['lsr_retail']  # [2026-11-17 苏摩111] lsr别名，读取方统一用lsr
            except Exception: pass

            # [2026-11-17 苏摩111] vol_beta_down/up 注入
            try:
                import json as _jvb, pathlib as _plvb
                _sym_base = sym_key  # 'BTC' / 'ETH'
                _vbf = _plvb.Path(__file__).parent.parent / 'data' / 'vol_beta_state.json'
                if _vbf.exists():
                    _vbd = _jvb.loads(_vbf.read_text())
                    _vb = _vbd.get(_sym_base, _vbd.get(sym_usdt, {}))
                    if _vb:
                        state['vol_beta_down'] = abs(float(_vb.get('beta_minus', 0)))
                        state['vol_beta_up']   = abs(float(_vb.get('beta_plus', 0)))
                        state['kappa']         = float(_vb.get('kappa', state.get('kappa', 0)))
                        state['iv_pct']        = float(_vb.get('iv_pct_rank', 0))
            except Exception: pass
            # [2026-11-17 苏摩111] score同步——score_final→score别名防None
            try:
                if state.get('score') is None and state.get('score_final') is not None:
                    state['score'] = state['score_final']
                elif state.get('score_final') is None and state.get('score') is not None:
                    state['score_final'] = state['score']
            except Exception: pass
            # [2026-11-17 苏摩111] lsr同步——state刷新后lsr可能被清零
            try:
                if not state.get('lsr') and state.get('lsr_retail'):
                    state['lsr'] = state['lsr_retail']
            except Exception: pass
            # [2026-11-17 苏摩111] fvg_magnet = 1H主磁铁（fvg_1h_magnet别名）
            try:
                _fm = float(state.get('fvg_1h_magnet', 0))
                if _fm > 0:
                    state['fvg_magnet'] = _fm
            except Exception: pass
            # [2026-11-17 苏摩111] P0-A: ob_1h_bull/ob_4h_bull 从ob_list提取
            try:
                _ob_list = state.get('ob_list', [])
                for _ob in (_ob_list if isinstance(_ob_list, list) else []):
                    if not _ob.get('valid', False): continue
                    _tf = _ob.get('tf','').upper()
                    _side = _ob.get('side','').upper()
                    if _tf == '1H' and _side == 'BULL' and not state.get('ob_1h_bull'):
                        state['ob_1h_bull'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
                    elif _tf == '1H' and _side == 'BEAR' and not state.get('ob_1h_bear'):
                        state['ob_1h_bear'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
                    elif _tf == '4H' and _side == 'BULL' and not state.get('ob_4h_bull'):
                        state['ob_4h_bull'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
                    elif _tf == '4H' and _side == 'BEAR' and not state.get('ob_4h_bear'):
                        state['ob_4h_bear'] = f"{_ob.get('lo',0):.1f}~{_ob.get('hi',0):.1f}"
            except Exception: pass

            # ③ FR (premiumIndex)
            try:
                _url3 = f'https://fapi.binance.com/fapi/v1/premiumIndex?symbol={sym_usdt}'
                _data3 = _j.loads(_ur.urlopen(_url3, timeout=5, context=_ctx).read())
                _fr = float(_data3.get('lastFundingRate', 0))
                state['fr']     = _fr
                state['fr_now'] = round(_fr * 100, 6)  # 百分比格式
            except Exception: pass

            # ④ OI信号（fapi实时拉取，比oi_sequence更可靠）
            try:
                _oi_hist = _j.loads(_ur.urlopen(
                    f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_usdt}&period=1h&limit=4',
                    timeout=5, context=_ctx).read())
                if len(_oi_hist) >= 2:
                    _oi_first = float(_oi_hist[0]['sumOpenInterest'])
                    _oi_last  = float(_oi_hist[-1]['sumOpenInterest'])
                    _oi_chg   = (_oi_last - _oi_first) / _oi_first * 100 if _oi_first else 0
                    # [P1修复 2026-11-04 苏摩111] OI方向需联合price_chg判断
                    # OI减+价涨=SHORT_SQUEEZE(空头回补) ≠ LONG_UNWIND(多头平仓)
                    _px_now  = float(state.get('price', 0) or 0)
                    _px_prev = float((_oi_hist[0].get('price', 0)) or _px_now)
                    _px_chg  = (_px_now - _px_prev) / _px_prev * 100 if _px_prev else 0
                    if _oi_chg > 0.5 and _px_chg >= 0:
                        state['oi_signal'] = 'LONG_BUILD'      # OI增+价涨=多头主动建仓
                    elif _oi_chg > 0.5 and _px_chg < 0:
                        state['oi_signal'] = 'BEAR_BUILD'      # OI增+价跌=空头主动建仓⚠️
                    elif _oi_chg < -0.5 and _px_chg > 0:
                        state['oi_signal'] = 'SHORT_SQUEEZE'   # OI减+价涨=空头被迫平仓🔥
                    elif _oi_chg < -0.5 and _px_chg <= 0:
                        state['oi_signal'] = 'LONG_UNWIND'     # OI减+价跌=多头止损出局
                    else:
                        state['oi_signal'] = 'NEUTRAL'
                    state['oi_trend'] = state['oi_signal']
                    state['oi_chg_total'] = round(_oi_chg, 3)
            except Exception: pass

            # ⑤ Hurst指数实时计算（R/S法，fapi 1h K线100条）
            try:
                if not state.get('hurst') or float(state.get('hurst') or 0) <= 0:
                    import math as _math, statistics as _stat
                    _kl_h = _j.loads(_ur.urlopen(
                        f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=1h&limit=100',
                        timeout=5, context=_ctx).read())
                    _cl_h = [float(k[4]) for k in _kl_h]
                    if len(_cl_h) >= 50:
                        def _hurst_rs(series):
                            N = len(series)
                            rs_vals = []
                            for n in [N//4, N//2, N]:
                                if n < 8: continue
                                sub = series[:n]
                                mean_s = _stat.mean(sub)
                                devs = [x - mean_s for x in sub]
                                cum = [sum(devs[:i+1]) for i in range(len(devs))]
                                R = max(cum) - min(cum)
                                S = _stat.stdev(sub)
                                if S > 0: rs_vals.append((n, R/S))
                            if len(rs_vals) < 2: return 0.5
                            ns  = [_math.log(r[0]) for r in rs_vals]
                            rss = [_math.log(r[1]) for r in rs_vals]
                            n2 = len(ns)
                            slope = (n2*sum(x*y for x,y in zip(ns,rss)) - sum(ns)*sum(rss)) /                                     (n2*sum(x**2 for x in ns) - sum(ns)**2)
                            return round(slope, 3)
                        _h = _hurst_rs(_cl_h)
                        state['hurst'] = _h
            except Exception: pass

            # ⑥ score别名修正：score_final才是真实94d评分
            _sf = state.get('score_final')
            if _sf is not None and float(_sf or 0) > 0:
                state['score'] = float(_sf)

            # ⑥ step11_verdict别名：trading_copilot读step11_verdict
            if not state.get('step11_verdict') and state.get('nodes_verdict'):
                state['step11_verdict'] = state['nodes_verdict']

            # ⑧ cvd_1h补注入（确保写入顶层和extra，修复extra.cvd_1h=None bug [2026-11-07 苏摩111]）
            try:
                import pathlib as _pl
                _cf = _pl.Path(f'/root/.openclaw/workspace/trading-system/data/cvd_realtime_{sym_key.lower()}usdt.json')
                if _cf.exists():
                    _cd = _j.loads(_cf.read_text())
                    _cvd_age = _t.time() - float(_cd.get('ts', 0) or 0)
                    if _cvd_age < 1800:  # 30min有效
                        _cvd_val = float(_cd.get('cvd_1h') or _cd.get('value') or 0)
                        state['cvd_1h'] = _cvd_val  # 顶层（向后兼容）
                        state.setdefault('extra', {})['cvd_1h'] = _cvd_val  # extra层（分析脚本读取）
                        state.setdefault('extra', {})['cvd_dir_1h'] = _cd.get('dir_1h', '')  # 方向字段
                        state.setdefault('extra', {})['cvd_dir_4h'] = _cd.get('dir_4h', '')  # 4H方向
            except Exception: pass

            # ━━━ [v4.0 2026-11-05 苏摩111] 五大感知字段注入 ━━━
            # 接入位置：_inject_realtime_fields_to_state() 末尾
            try:
                import math as _m2, ssl as _s2, json as _j2, urllib.request as _ur2
                _ctx2 = _ssl.create_default_context()
                _px_st = float(state.get('price', 0) or 0)

                # 字段① oi_shock_count_4h：4H内SHORT_SQUEEZE次数
                _oi4 = _j.loads(_ur.urlopen(
                    f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_usdt}&period=1h&limit=6',
                    timeout=5, context=_ctx).read())
                _kl4c = _j.loads(_ur.urlopen(
                    f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=1h&limit=50',
                    timeout=5, context=_ctx).read())
                _shock_n = 0
                for _si in range(1, min(len(_oi4), len(_kl4c))):
                    _oi_c = float(_oi4[_si]['sumOpenInterest'])
                    _oi_p = float(_oi4[_si-1]['sumOpenInterest'])
                    _oi_d = (_oi_c - _oi_p) / _oi_p * 100 if _oi_p else 0
                    _px_c = float(_kl4c[_si][4]); _px_p = float(_kl4c[_si-1][4])
                    _px_d = (_px_c - _px_p) / _px_p * 100 if _px_p else 0
                    if _oi_d < -0.5 and _px_d > 0:
                        _shock_n += 1
                state['oi_shock_count_4h'] = _shock_n

                # 字段② trend_day_type：行情类型状态机
                _chg24 = float(state.get('chg_24h', 0) or 0)
                if not _chg24:
                    try:
                        _st24 = _j.loads(_ur.urlopen(
                            f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym_usdt}',
                            timeout=4, context=_ctx).read())
                        _chg24 = float(_st24.get('priceChangePercent', 0))
                        state['chg_24h'] = round(_chg24, 3)
                    except Exception: pass
                _liq_up = float(state.get('liq_short', 0) or 0)
                _hurst_v = float(state.get('hurst', 0.5) or 0.5)
                _trend_conds = [
                    abs(_chg24) >= 3.0,           # C1: 24H涨幅>3%
                    _shock_n >= 2,                 # C2: SHORT_SQUEEZE累计≥2次
                    _liq_up > 0 and _px_st > _liq_up,  # C3: 价格站上清算墙
                    _hurst_v > 0.9,               # C4: Hurst极强趋势
                ]
                _trend_score = sum(_trend_conds)
                if _trend_score >= 3 and _chg24 > 0:
                    state['trend_day_type'] = 'TREND_BULL'
                elif _trend_score >= 3 and _chg24 < 0:
                    state['trend_day_type'] = 'TREND_BEAR'
                elif _trend_score <= 1:
                    state['trend_day_type'] = 'RANGE'
                else:
                    state['trend_day_type'] = 'NEUTRAL'
                state['trend_day_score'] = _trend_score

                # [P0-A 2026-11-06 苏摩111] trend_day_type 动态降级
                # 根因：11-05 TREND_BULL未及时降级 → Gate-S1封锁做空 → 错过空头
                # 修复：price_shock > 2×ATR1H 时强制降级，不等下一个1H周期
                try:
                    _atr1h_v = float(state.get('atr_1h', 500) or 500)
                    _kl1h_raw = (state.get('extra') or {}).get('_k1h_raw', [])
                    if _kl1h_raw and len(_kl1h_raw) >= 3:
                        _last_c  = float(_kl1h_raw[-1][4])
                        _prev_c  = float(_kl1h_raw[-2][4])
                        _price_drop_1h = _prev_c - _last_c  # 单根K线降幅
                        if _price_drop_1h > _atr1h_v * 2.0 and state.get('trend_day_type') == 'TREND_BULL':
                            state['trend_day_type'] = 'NEUTRAL'
                            state['trend_day_score'] = max(0, _trend_score - 2)
                            print(f'[P0-A] {sym_key} TREND_BULL强制降级→NEUTRAL '
                                  f'价格跨栆1H展幅${_price_drop_1h:.0f}>{_atr1h_v*2:.0f}(2×ATR)', flush=True)
                except Exception as _pa: print(f'[P0-A] err: {_pa}', flush=True)

                # 字段③ liq_wall_breached + liq_breach_ts
                _prev_breached = state.get('liq_wall_breached', False)
                if _liq_up > 0 and _px_st > _liq_up:
                    if not _prev_breached:
                        state['liq_wall_breached'] = True
                        state['liq_breach_ts'] = _t.time()
                        print(f'[v4.0 T2] {sym_key} 清算墙${_liq_up:,.0f}已突破！→ liq_wall_breached=True', flush=True)
                    # 已突破保持True（不回撤，除非价格跌回清算墙下方超过2%）
                elif _liq_up > 0 and _px_st < _liq_up * 0.997:
                    state['liq_wall_breached'] = False  # 跌回清算墙0.3%以下=重置 [P0修复 2026-11-07 苏摩111]
                    state['liq_breach_ts'] = 0

                # [LiqPoolSweep 2026-11-21 苏摩111] 清算猎杀反转信号（P0新模块）
                # 接入位置: liq_breach_ts更新后，每次state_refresh计算一次
                try:
                    import sys as _sys_lps
                    import pathlib as _pl_lps
                    _lps_brain = _pl_lps.Path(__file__).parent.parent / 'brahma_brain'
                    if str(_lps_brain) not in _sys_lps.path:
                        _sys_lps.path.insert(0, str(_lps_brain))
                    from brahma_liq_sweep import evaluate_liq_sweep as _eval_sweep
                    _sweep_res = _eval_sweep(state, sym_key.replace('USDT',''))  # [Fix-P0 2026-12-01 苏摩111] _sym_key→sym_key
                    state['liq_sweep'] = _sweep_res
                    # 阶段3确认时推送告警（P1事件驱动）
                    if _sweep_res.get('signal') == 'ENTER_LONG' and _sweep_res.get('ready'):
                        _prev_signal = str(state.get('_liq_sweep_prev_signal',''))
                        if _prev_signal != 'ENTER_LONG':
                            # 新信号触发 → 写入推送标记
                            state['_liq_sweep_alert_pending'] = True
                            state['_liq_sweep_prev_signal'] = 'ENTER_LONG'
                    elif _sweep_res.get('signal') != 'ENTER_LONG':
                        state['_liq_sweep_prev_signal'] = _sweep_res.get('signal','WAIT')
                        state['_liq_sweep_alert_pending'] = False
                except Exception as _e_lps:
                    state['liq_sweep'] = {'phase':0,'signal':'WAIT','note':f'err:{_e_lps}'}

                # 字段④ wave_confidence：波浪置信度自动衰减
                _wave_d = state.get('wave', {}) or {}
                _snap_ts = float(state.get('_snapshot_written_epoch', 0) or 0)
                _age_h = (_t.time() - _snap_ts) / 3600 if _snap_ts > 0 else 0
                _prev_conf = float(state.get('wave_confidence', 1.0) or 1.0)
                # 时间衰减：每小时-0.05
                _new_conf = max(0.0, _prev_conf - _age_h * 0.05)
                # 价格偏差衰减：wave预测顶部=liq_short（B浪顶部假设）
                _wave_b = str(_wave_d.get('wave', '') or '')
                _wave_bias = str(_wave_d.get('bias', '') or '')
                if 'B_WAVE' in _wave_b and _wave_bias == 'SHORT' and _liq_up > 0:
                    _overshoot = (_px_st - _liq_up) / _liq_up * 100 if _px_st > _liq_up else 0
                    if _overshoot >= 2.0:   _new_conf = 0.0   # 超出清算墙2%=完全失效
                    elif _overshoot >= 1.0: _new_conf = min(_new_conf, 0.2)
                    elif _overshoot >= 0.5: _new_conf = min(_new_conf, 0.5)
                state['wave_confidence'] = round(_new_conf, 3)
                state['wave_overshoot_pct'] = round((_px_st - _liq_up) / _liq_up * 100, 3) if _liq_up > 0 else 0

                print(f'[v4.0 fields] {sym_key}: oi_shock={_shock_n} trend={state["trend_day_type"]}({_trend_score}/4) liq_breach={state["liq_wall_breached"]} wave_conf={state["wave_confidence"]:.2f}', flush=True)
            except Exception as _ve:
                print(f'[v4.0 fields] {sym_key} err: {_ve}', flush=True)

            # 原子写入前强制字段同步 [2026-11-17 苏摩111 最终版]
            if state.get('score') is None and state.get('score_final') is not None:
                state['score'] = state['score_final']
            if not state.get('lsr') and state.get('lsr_retail'):
                state['lsr'] = float(state['lsr_retail'])
            if not state.get('fvg_magnet') and state.get('fvg_1h_magnet'):
                state['fvg_magnet'] = float(state['fvg_1h_magnet'])
            # [P0-B最终修复 2026-11-20 苏摩111] 写入前强制截断Hurst>1
            # 根因: cleaned层截断但state是独立变量，写入时未同步截断
            _h_final = state.get('hurst')
            if _h_final is not None:
                try:
                    _h_f = float(_h_final)
                    if _h_f > 1.0 or _h_f < 0.0:
                        state['hurst'] = round(max(0.0, min(1.0, _h_f)), 3)
                        print(f'[rt_inject] {sym_key} Hurst截断: {_h_f:.3f}→{state["hurst"]}')
                except (ValueError, TypeError):
                    pass
            # [P2修复 2026-11-20 苏摩111] HAR-RV在rt_inject层注入（最可靠写入点）
            if not state.get('harv_lo') or float(state.get('harv_lo') or 0) == 0 or not state.get('har_rv'):
                try:
                    import math as _m_harv, pathlib as _pl_harv
                    _harv_brain = str(_pl_harv.Path(__file__).parent.parent / 'brahma_brain')
                    import sys as _sys_harv
                    if _harv_brain not in _sys_harv.path: _sys_harv.path.insert(0, _harv_brain)
                    from har_rv_engine import get_har_rv as _fn_harv
                    _hrv_res = _fn_harv(sym_usdt)
                    _rv_val  = float(_hrv_res.get('rv_forecast', 0.0) or 0)
                    _px_val  = float(state.get('price', 0) or 0)
                    if _rv_val > 0 and _px_val > 0:
                        _dv = _rv_val / _m_harv.sqrt(252)
                        _hv = _dv / _m_harv.sqrt(6)
                        state['harv_lo'] = round(_px_val * (1 - _hv * 1.645), 2)
                        state['harv_hi'] = round(_px_val * (1 + _hv * 1.645), 2)
                        state['har_rv']  = round(_rv_val, 6)
                        print(f'[rt_inject] {sym_key} HAR-RV: {state["harv_lo"]}~{state["harv_hi"]}')
                except Exception as _harv_e:
                    pass  # 非致命，不阻断写入
            # 原子写入
            state['ts'] = _t.time()
            # [CoinGlass增强层 2026-11-20 苏摩111] OI多周期变化注入（降级兼容：无key时跳过）
            # 解决: Binance fapi只有31天历史1D数据无法90D
            # 设置: python3 scripts/coinglass_setup.py --key <YOUR_KEY>
            if not state.get('cg_oi_30d'):  # 每次刷新一次，避免重复调用
                try:
                    import sys as _sys_cg, pathlib as _pl_cg
                    _cg_path = str(_pl_cg.Path(__file__).parent.parent / 'brahma_brain')
                    if _cg_path not in _sys_cg.path: _sys_cg.path.insert(0, _cg_path)
                    from coinglass_client import CoinGlassClient as _CGC
                    _cg = _CGC()
                    if _cg.api_key:  # 有key才调用
                        _cg_res = _cg.get_oi_changes(
                            [sym_usdt],
                            exchange='Binance',
                            intervals=['4h','1d','7d','15d','30d','90d']
                        )
                        _sym_base = sym_usdt.replace('USDT','')
                        if _sym_base in _cg_res:
                            _cg_v = _cg_res[_sym_base]
                            state['cg_oi_4h']  = _cg_v.get('4h')
                            state['cg_oi_1d']  = _cg_v.get('1d')
                            state['cg_oi_7d']  = _cg_v.get('7d')
                            state['cg_oi_15d'] = _cg_v.get('15d')
                            state['cg_oi_30d'] = _cg_v.get('30d')
                            state['cg_oi_90d'] = _cg_v.get('90d')
                            print(f'[rt_inject] {sym_key} CG-OI: 30d={_cg_v.get("30d","N/A")}% 90d={_cg_v.get("90d","N/A")}%')
                except Exception as _cg_e:
                    pass  # CoinGlass非必需，降级到Binance原生

            # [三方联合增强层 2026-11-20 苏摩111] Bybit+OKX免费数据源
            # 解决: OI只有31天→199天(Bybit) / LSR只有103个→828个(Bybit)
            # 无需配置key，完全免费，自动降级
            if not state.get('by_oi_30D'):  # 每次刷新一次
                try:
                    import sys as _sys_mx, pathlib as _pl_mx
                    _mx_path = str(_pl_mx.Path(__file__).parent.parent / 'brahma_brain')
                    if _mx_path not in _sys_mx.path: _sys_mx.path.insert(0, _mx_path)
                    from multi_exchange_client import get_multi_client as _get_mx
                    _mx = _get_mx()
                    _sym_base_mx = sym_usdt.replace('USDT', '')
                    # OI多周期（Bybit 199天）
                    _oi_mx = _mx.get_oi_full(_sym_base_mx)
                    if _oi_mx.get('source') != 'failed':
                        for _k_mx in ['4h','1d','7d','15d','30d','90d']:
                            _v_mx = _oi_mx.get(_k_mx)
                            if _v_mx is not None:
                                state[f'by_oi_{_k_mx.replace("h","H").replace("d","D")}'] = _v_mx
                        print(f'[rt_inject] {sym_key} Bybit-OI: '
                              f'30d={_oi_mx.get("30d","N/A")}% '
                              f'90d={_oi_mx.get("90d","N/A")}% '
                              f'(src={_oi_mx.get("source","?")})')
                    # 期权PCR（OKX独有）
                    _pcr_mx = _mx.get_option_pcr(_sym_base_mx)
                    if _pcr_mx is not None:
                        state['okx_pcr'] = _pcr_mx
                        state['pcr_signal'] = (
                            'FEAR' if _pcr_mx > 1.2 else
                            'NEUTRAL' if _pcr_mx > 0.8 else
                            'GREED' if _pcr_mx > 0.5 else 'EXTREME_GREED'
                        )
                        print(f'[rt_inject] {sym_key} OKX-PCR={_pcr_mx:.3f} signal={state["pcr_signal"]}')
                    # OKX大户LSR
                    _big_mx = _mx.okx.get_lsr_big(_sym_base_mx)
                    if _big_mx:
                        state['lsr_big_okx'] = _big_mx['long_pct']
                except Exception as _mx_e:
                    pass  # 非致命，降级到Binance原生
            tmp = state_f.with_suffix('.tmp')
            # [P0-Fix5-B 2026-11-28 苏摩111] rt_inject最终写入前补写long_short_ratio/lsr_long_pct
            _lsr5b = float(state.get('lsr_retail',0) or state.get('lsr',0) or 0)
            if _lsr5b > 0:
                state['long_short_ratio'] = _lsr5b
                state['lsr_long_pct']     = _lsr5b

            # [融合升级 2026-11-30 苏摩111] BB/VWAP/FR趋势/RSI精确实时注入
            # 覆盖旧值，避免双重输出和缓存脏数据
            try:
                # 拉取1H/4H K线
                _k1h_url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=1h&limit=100'
                _k4h_url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_usdt}&interval=4h&limit=1000'
                _k1h = _j.loads(_ur.urlopen(_k1h_url, timeout=6, context=_ctx).read())
                _k4h = _j.loads(_ur.urlopen(_k4h_url, timeout=6, context=_ctx).read())

                # RSI精确计算（强制覆盖state缓存）
                def _rsi(kl, p=14):
                    cl=[float(k[4]) for k in kl]
                    g=[max(cl[i]-cl[i-1],0) for i in range(1,len(cl))]
                    l=[max(cl[i-1]-cl[i],0) for i in range(1,len(cl))]
                    ag=sum(g[-p:])/p; al=sum(l[-p:])/p
                    return round(100-100/(1+ag/al),2) if al>0 else 100.0
                state['rsi_1h'] = _rsi(_k1h)
                state['rsi_4h'] = _rsi(_k4h)

                # EMA写入 [P1-A 2026-12-03]
                def _ema(cl, n):
                    e=cl[0]; k=2/(n+1)
                    for c in cl[1:]: e=c*k+e*(1-k)
                    return round(e, 4)
                _cl1h = [float(k[4]) for k in _k1h]
                state['ema20_1h'] = _ema(_cl1h, 20)
                state['ema50_1h'] = _ema(_cl1h, 50)
                state['ema200_1h'] = _ema(_cl1h, 200)

                # ATR精确计算
                def _atr(kl, p=14):
                    trs=[]
                    for i in range(1,len(kl)):
                        h,l2,pc=float(kl[i][2]),float(kl[i][3]),float(kl[i-1][4])
                        trs.append(max(h-l2,abs(h-pc),abs(l2-pc)))
                    return round(sum(trs[-p:])/p, 2)
                state['atr_1h'] = _atr(_k1h)
                state['atr_4h'] = _atr(_k4h)

                # BB布林带1H（强制覆盖）
                _cl20=[float(k[4]) for k in _k1h[-20:]]
                _mid=sum(_cl20)/20; _var=sum((c-_mid)**2 for c in _cl20)/20; _std=_var**0.5  # [Fix-BB 2026-11-30] 移除walrus:=避免Python3.11作用域报错
                state['bb_mid_1h']   = round(_mid,2)
                state['bb_upper_1h'] = round(_mid+2*_std,2)
                state['bb_lower_1h'] = round(_mid-2*_std,2)
                state['bb_width_1h'] = round(_std*2/_mid*100,4)
                state['bb_upper']    = state['bb_upper_1h']  # 兼容旧字段
                state['bb_lower']    = state['bb_lower_1h']
                state['bb_width']    = state['bb_width_1h']

                # VWAP_24H
                _k24=[float(k[7]) for k in _k1h[-24:]]
                _tp24=[((float(k[2])+float(k[3])+float(k[4]))/3) for k in _k1h[-24:]]
                _vols=[float(k[5]) for k in _k1h[-24:]]
                _vwap=round(sum(t*v for t,v in zip(_tp24,_vols))/sum(_vols),2) if sum(_vols)>0 else 0
                _px_now=float(state.get('price',0) or 0)
                state['vwap_24h']     = _vwap
                state['vwap_signal']  = 'ABOVE' if _px_now>_vwap else 'BELOW'

                # FR趋势历史
                _fr_url = f'https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym_usdt}&limit=8'
                _fr_hist = _j.loads(_ur.urlopen(_fr_url, timeout=5, context=_ctx).read())
                _frs=[float(f['fundingRate'])*100 for f in _fr_hist]
                state['fr_trend_8h'] = ('POSITIVE' if all(f>0 for f in _frs)
                                        else 'NEGATIVE' if all(f<0 for f in _frs) else 'MIXED')
                state['fr_avg_8h'] = round(sum(_frs)/len(_frs),5)

                # [P2-FR 2026-12-04 苏摩111] FR套利信号接入D4共振
                _fr = float(state.get('funding_rate') or state.get('fr') or state.get('fr_now') or 0)
                if _fr > 0.0005:   # FR>0.05% 多头付费→偏空
                    state['fr_d4_vote'] = 'BEAR'
                elif _fr < -0.0005:  # FR<-0.05% 空头付费→偏多
                    state['fr_d4_vote'] = 'BULL'
                else:
                    state['fr_d4_vote'] = 'NEUTRAL'

                # Swing High/Low（4H 20根，强制更新）
                state['swing_high'] = round(max(float(k[2]) for k in _k4h[-20:]),2)
                state['swing_low']  = round(min(float(k[3]) for k in _k4h[-20:]),2)

                # Hurst截断铁律（防止>1）
                _h = float(state.get('hurst',0.5) or 0.5)
                state['hurst'] = round(min(1.0,max(0.0,_h)),4)

                # [B-融合 2026-11-30 苏摩111] MACD/StochRSI别名注入
                # 根因: 分析脚本同时读macd_dif_1h(MACD线)和macd_line_1h，需双写别名
                _ml1h = float(state.get('macd_line_1h',0) or 0)
                _ms1h = float(state.get('macd_signal_1h',0) or 0)
                _mh1h = float(state.get('macd_hist_1h',0) or 0)
                if _ml1h != 0:
                    state['macd_dif_1h'] = round(_ml1h, 4)   # DIF = MACD线
                    state['macd_dea_1h'] = round(_ms1h, 4)   # DEA = Signal线
                # StochRSI顶层别名（部分读取路径只读stochrsi_k而非stochrsi_k_1h）
                _sk1h = float(state.get('stochrsi_k_1h', state.get('stochrsi_k', 50)) or 50)
                _sd1h = float(state.get('stochrsi_d_1h', state.get('stochrsi_d', 50)) or 50)
                state['stochrsi_k'] = round(_sk1h, 2)
                state['stochrsi_d'] = round(_sd1h, 2)

                # [P1-SSOT 2026-11-30 苏摩111] entry_lo/entry_hi同步到swing结构位
                # 根因：robot直接读state.entry_lo（旧缓存），绕过format_full_report重算
                # 修复：rt_inject_v2写state前同步entry_lo = swing_high（SHORT）/ swing_low（LONG）
                try:
                    _swh_e = float(state.get('swing_high', 0) or 0)
                    _swl_e = float(state.get('swing_low', 0) or 0)
                    _px_e  = float(state.get('price', 0) or 0)
                    _sig_e = state.get('signal_dir', '')
                    if _sig_e == 'SHORT' and _swh_e > _px_e * 1.005 and _swh_e < _px_e * 1.08:
                        # swing有效 → entry_lo = swing_high（与format_full_report一致）
                        state['entry_lo'] = round(_swh_e, 1)
                        state['entry_hi'] = round(_swh_e * 1.005, 1)
                    elif _sig_e == 'LONG' and _swl_e > _px_e * 0.92 and _swl_e < _px_e * 0.995:
                        state['entry_lo'] = round(_swl_e * 0.995, 1)
                        state['entry_hi'] = round(_swl_e, 1)
                except Exception: pass

                # OI动量补全（确保23/23全绿）
                try:
                    _oi_url = f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_usdt}&period=1h&limit=5'
                    _oi_hist = _j.loads(_ur.urlopen(_oi_url, timeout=5, context=_ctx).read())
                    if isinstance(_oi_hist, list) and len(_oi_hist) >= 2:
                        _oi_now = float(_oi_hist[-1]['sumOpenInterest'])
                        _oi_1h  = float(_oi_hist[-2]['sumOpenInterest'])
                        _oi_4h  = float(_oi_hist[-5]['sumOpenInterest']) if len(_oi_hist) >= 5 else _oi_1h
                        _chg1 = round((_oi_now - _oi_1h) / _oi_1h * 100, 4)
                        state['oi_1h_chg']   = _chg1
                        state['oi_4h_chg']   = round((_oi_now - _oi_4h) / _oi_4h * 100, 4)
                        state['oi_momentum'] = ('LONG_BUILD' if _chg1 > 0.1
                                                else 'SHORT_BUILD' if _chg1 < -0.1 else 'NEUTRAL')
                except Exception: pass

                # [P1-SSOT 2026-11-30 苏摩111] 同步entry_lo/entry_hi到swing>OB>liq优先级
                # 根因：state.entry_lo可能是旧缓存，与format_full_report的入场区优先级不一致
                # 修复：rt_inject_v2末尾根据相同优先级逻辑覆盖写入entry_lo/entry_hi
                try:
                    _sig   = state.get('signal_dir', '')
                    _px_rt = float(state.get('price', 0) or 0)
                    _swh   = float(state.get('swing_high', 0) or 0)
                    _swl   = float(state.get('swing_low', 0) or 0)
                    _liq_s = float(state.get('liq_short', 0) or 0)
                    _liq_l = float(state.get('liq_long', 0) or 0)
                    _obs   = state.get('ob_list', [])
                    _valid_obs = [o for o in _obs if isinstance(o, dict)
                                  and o.get('valid', False) and o.get('age', 99) < 50]
                    _bear_obs = sorted([o for o in _valid_obs
                                        if str(o.get('type','') or o.get('side','')).upper() in ('BEAR',)],
                                       key=lambda x: x.get('age', 99))
                    _bull_obs = sorted([o for o in _valid_obs
                                        if str(o.get('type','') or o.get('side','')).upper() in ('BULL',)],
                                       key=lambda x: x.get('age', 99))
                    if _px_rt > 0 and _sig in ('SHORT', 'LONG'):
                        _swing_ok_s = _swh > _px_rt * 1.005 and _swh < _px_rt * 1.08
                        _swing_ok_l = _swl > _px_rt * 0.92  and _swl < _px_rt * 0.995
                        if _sig == 'SHORT':
                            if _swing_ok_s:
                                state['entry_lo'] = round(_swh * 1.000, 1)
                                state['entry_hi'] = round(_swh * 1.005, 1)
                            elif _bear_obs:
                                _ob = _bear_obs[0]
                                _olo = float(_ob.get('lo', 0))
                                _ohi = float(_ob.get('hi', 0))
                                if _olo > _px_rt * 0.995:
                                    state['entry_lo'] = round(_olo, 1)
                                    state['entry_hi'] = round(_ohi, 1)
                            # [Fix-EntryHi 2026-12-03 苏摩111] 兜底：entry_hi=None导致EV=0根治
                            # swing/OB都不满足时，用当前价±0.5%兜底
                            if not state.get('entry_hi'):
                                _e_lo = float(state.get('entry_lo') or _px_rt)
                                state['entry_hi'] = round(_e_lo * 1.005, 1)
                                if not state.get('entry_lo'):
                                    state['entry_lo'] = round(_px_rt * 1.000, 1)
                        elif _sig == 'LONG':
                            _fvg_mag_rt = float(state.get('fvg_magnet', 0) or 0)
                            if _swing_ok_l:
                                _base_hi = round(_swl * 1.000, 1)
                                # [Fix-EntrySSO-FVG 2026-12-10 苏摩111] entry_hi=max(swing_low, fvg_magnet)
                                # 根因：entry_hi只取swing_low，FVG磁铁在entry上方500元→入场区永达不到磁铁
                                # 修复：entry_hi取max(两者)，让入场区覆盖FVG磁铁
                                if _fvg_mag_rt > _base_hi and _fvg_mag_rt < _px_rt * 0.998:
                                    state['entry_lo'] = round(_swl * 0.995, 1)
                                    state['entry_hi'] = round(_fvg_mag_rt, 1)  # entry_hi对齐FVG磁铁
                                else:
                                    state['entry_lo'] = round(_swl * 0.995, 1)
                                    state['entry_hi'] = _base_hi
                            elif _bull_obs:
                                _ob = _bull_obs[0]
                                _olo = float(_ob.get('lo', 0))
                                _ohi = float(_ob.get('hi', 0))
                                if _ohi < _px_rt * 1.005:
                                    state['entry_lo'] = round(_olo, 1)
                                    state['entry_hi'] = round(_ohi, 1)
                            # [Fix-EntryHi-Long 2026-12-03 苏摩111] LONG方向兜底
                            if not state.get('entry_hi'):
                                _e_hi = float(state.get('entry_hi') or _px_rt)
                                state['entry_lo'] = round(_px_rt * 0.995, 1)
                                state['entry_hi'] = round(_px_rt * 1.000, 1)
                        print(f'[rt_inject_v2] {sym_key} entry_ssot: sig={_sig} entry_lo={state.get("entry_lo")} swing_h={_swh} swing_l={_swl}')
                except Exception as _ee:
                    print(f'[rt_inject_v2] {sym_key} entry_ssot_err: {_ee}')

                print(f'[rt_inject_v2] {sym_key}: RSI_1H={state["rsi_1h"]} BB_up={state["bb_upper_1h"]} VWAP={state["vwap_24h"]} macd_dif={state.get("macd_dif_1h")}')
            except Exception as _ve:
                print(f'[rt_inject_v2] {sym_key} v2_err: {_ve}')

            # [顶层全局系统化 2026-12-10 苏摩111] rt_inject_v2完成后同步SSOT
            # 根因：cron读旧state vs AI分析实时计算→两者输出不一致
            # 修复：每次state刷新后立即同步到SSOT，cron优先读SSO T
            try:
                _ssot_sym = sym_key.replace('USDT','').upper() if 'USDT' in sym_key else sym_key.upper()
                import sys as _ssot_sys, os as _ssot_os
                _ssot_scripts = _ssot_os.path.dirname(_ssot_os.path.abspath(__file__))
                if _ssot_scripts not in _ssot_sys.path: _ssot_sys.path.insert(0, _ssot_scripts)
                from brahma_vip_ssot import build_ssot_from_state, write_ssot
                _ssot_data = build_ssot_from_state(_ssot_sym, state)
                # ════════════════════════════════════════════════════
                # [永久固化全周期 2026-12-16 苏摩111] 补全缺失周期OI/Taker/MACD
                # 覆盖矩阵: OI(5M/1D) Taker(5M/1D) MACD(1W)
                # ════════════════════════════════════════════════════
                try:
                    import urllib.request as _ur_fc, json as _j_fc
                    _sym_fc = _ssot_sym + 'USDT'

                    # OI 5M变化率
                    _oi_snap1 = _ssot_data.get('oi_realtime', 0) or 0
                    try:
                        _oi_now_fc = float(_j_fc.loads(_ur_fc.urlopen(
                            f'https://fapi.binance.com/fapi/v1/openInterest?symbol={_sym_fc}',
                            timeout=4).read()).get('openInterest', 0))
                        if _oi_snap1 > 0 and _oi_now_fc > 0:
                            _ssot_data['oi_5m_chg'] = round((_oi_now_fc-_oi_snap1)/_oi_snap1*100, 4)
                        _ssot_data['oi_realtime'] = _oi_now_fc
                    except Exception: pass

                    # OI 1D + Taker 5M/1D
                    for _period_fc, _field_fc in [('1d','oi_1d_chg'),('5m','taker_5m'),('1d','taker_1d')]:
                        try:
                            if 'taker' in _field_fc:
                                _url_fc = f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={_sym_fc}&period={_period_fc}&limit=2'
                                _d_fc = _j_fc.loads(_ur_fc.urlopen(_url_fc, timeout=4).read())
                                if isinstance(_d_fc, list) and len(_d_fc) > 0:
                                    _ssot_data[_field_fc] = float(_d_fc[-1].get('buySellRatio', 0))
                            else:
                                _url_fc = f'https://fapi.binance.com/futures/data/openInterestHist?symbol={_sym_fc}&period={_period_fc}&limit=2'
                                _d_fc = _j_fc.loads(_ur_fc.urlopen(_url_fc, timeout=4).read())
                                if isinstance(_d_fc, list) and len(_d_fc) >= 2:
                                    _op = float(_d_fc[-2].get('sumOpenInterest', 0))
                                    _oc = float(_d_fc[-1].get('sumOpenInterest', 0))
                                    if _op > 0:
                                        _ssot_data[_field_fc] = round((_oc-_op)/_op*100, 4)
                        except Exception: pass

                    # MACD 1W
                    try:
                        _kl_fc = _j_fc.loads(_ur_fc.urlopen(
                            f'https://fapi.binance.com/fapi/v1/klines?symbol={_sym_fc}&interval=1w&limit=60',
                            timeout=5).read())
                        _cl_fc = [float(c[4]) for c in _kl_fc]
                        if len(_cl_fc) >= 34:
                            def _ema_fc(p, n):
                                k=2/(n+1); e=p[0]
                                for x in p[1:]: e=x*k+e*(1-k)
                                return e
                            _e12=_ema_fc(_cl_fc[-26:],12); _e26=_ema_fc(_cl_fc[-26:],26)
                            _ssot_data['macd_line_1w'] = round(_e12-_e26, 2)
                            _ssot_data['macd_hist_1w'] = round((_e12-_e26)*0.9, 2)
                    except Exception: pass

                except Exception: pass

                write_ssot(_ssot_sym, _ssot_data, source='state_refresh')
            except Exception as _ssot_e:
                pass  # SSOT同步失败不阻断主流程

            # [Fix-FieldAlias 2026-12-03 苏摩111] 模版字段别名层——state字段名和模版读取名对齐
            # [Fix-SLTP 2026-12-03 苏摩111] sl/tp1兜底计算—Layer3 EV依赖这两个字段
            # 根因: sl=0导致tp1=0导致ev_pct=0导致Layer3拒绝
            _px_sl   = float(state.get('price', 0) or 0)
            _sig_sl  = str(state.get('signal_dir', '') or '')
            _elo_sl  = float(state.get('entry_lo', 0) or 0)
            _ehi_sl  = float(state.get('entry_hi', 0) or 0)
            _atr1h_sl= float(state.get('atr_1h', 0) or state.get('atr', 0) or _px_sl * 0.006)
            _atr4h_sl= float(state.get('atr_4h', 0) or _px_sl * 0.012)
            _swl_sl  = float(state.get('swing_low', 0) or 0)
            _swh_sl  = float(state.get('swing_high', 0) or 0)
            if not state.get('sl') or float(state.get('sl') or 0) == 0:
                if 'SHORT' in _sig_sl and _ehi_sl > 0:
                    state['sl'] = round(_ehi_sl + max(_ehi_sl * 0.02, _atr4h_sl * 1.5), 1)
                elif 'LONG' in _sig_sl and _elo_sl > 0:
                    state['sl'] = round(_elo_sl - max(_elo_sl * 0.02, _atr4h_sl * 1.5), 1)
            # [Fix-SLIronLaw 2026-12-08 苏摩111] SL铁律强化：即使sl已存在也要验证≥1.5×ATR1H
            # 根因: SL兜底只在sl=0时触发，存量SL=$48,821仅0.53×ATR（铁律≥1.5×ATR）
            # 修复: 任何情况下SHORT的SL必须≥entry_hi + max(1.5×ATR1H, entry_hi×2%)
            _sl_now = float(state.get('sl') or 0)
            _ehi_now = float(state.get('entry_hi') or 0)
            _atr1h_now = float(state.get('atr_1h') or state.get('atr') or 0)
            if 'SHORT' in _sig_sl and _ehi_now > 0 and _atr1h_now > 0:
                _sl_iron = round(_ehi_now + max(_atr1h_now * 1.5, _ehi_now * 0.02), 1)
                if _sl_now < _sl_iron:
                    print(f'[SLIronLaw] {sym_key} SHORT SL从{_sl_now:.0f}升至{_sl_iron:.0f}（entry_hi={_ehi_now:.0f}+1.5×ATR1H={_atr1h_now:.0f}={_sl_iron:.0f}）')
                    state['sl'] = _sl_iron
            elif 'LONG' in _sig_sl and _elo_sl > 0 and _atr1h_now > 0:
                _sl_iron_l = round(_elo_sl - max(_atr1h_now * 1.5, _elo_sl * 0.02), 1)
                # [Fix-SLIronLaw-LONG 2026-12-10 苏摩111]
                # 旧bug: `_sl_now < _elo_sl` 条件过严，SL>entry_lo(方向错误)时不触发修复
                # 正确逻辑: 只要SL不符合铁律(即SL>_sl_iron_l)就强制修正
                if _sl_now > _sl_iron_l:  # 不再要求_sl_now<_elo_sl，任何不符合铁律的SL都修正
                    print(f'[SLIronLaw-LONG] {sym_key} LONG SL从{_sl_now:.0f}修正至{_sl_iron_l:.0f}（entry_lo={_elo_sl:.0f}-1.5×ATR1H={_atr1h_now:.0f}={_sl_iron_l:.0f}）')
                    state['sl'] = _sl_iron_l
            if not state.get('tp1') or float(state.get('tp1') or 0) == 0:
                if 'SHORT' in _sig_sl:
                    _tp1_sl = _swl_sl if (_swl_sl > 0 and _swl_sl < _px_sl * 0.97) else round(_px_sl - _atr4h_sl * 2.5, 1)
                    state['tp1'] = _tp1_sl
                elif 'LONG' in _sig_sl:
                    _tp1_sl = _swh_sl if (_swh_sl > _px_sl * 1.03) else round(_px_sl + _atr4h_sl * 2.5, 1)
                    state['tp1'] = _tp1_sl
            state.setdefault('taker_ratio_1h',  state.get('taker_1h'))     # 别名: taker_1h
            state.setdefault('taker_ratio_15m', state.get('taker_15m'))    # 别名: taker_15m
            state.setdefault('oi_signal_1h', state.get('oi_signal') or state.get('oi_direction') or state.get('oi_trend'))  # 别名
            state.setdefault('oi_pct_change', state.get('oi_1h_chg') or state.get('oi_1h'))   # 别名
            state.setdefault('funding_rate', state.get('fr') or state.get('fr_now'))          # 别名: fr
            tmp.write_text(_j.dumps(state, ensure_ascii=False))
            tmp.replace(state_f)
            print(f'[rt_inject] {sym_key}: lsr_big={state.get("lsr_big")} fr_now={state.get("fr_now")} oi_signal={state.get("oi_signal")} alias_ok={bool(state.get("taker_ratio_1h"))}')
        except Exception as _e:
            print(f'[rt_inject] {sym_key} err: {_e}')



def _inject_fvg_fullperiod_to_state():
    """
    [P1-FVG全周期 2026-12-16 苏摩111]
    计算BTC/ETH各时间周期(5M/15M/1H/4H/1D)的FVG精确坐标
    写入brahma_state_*.json + brahma_vip_ssot.json
    接入位置: main() → _inject_fvg_fullperiod_to_state()
    """
    import json as _j, urllib.request as _ur, time as _t
    from pathlib import Path as _P
    _base = _P(__file__).parent.parent

    def _get_klines(sym, interval, limit=150):
        url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={interval}&limit={limit}'
        data = _j.loads(_ur.urlopen(url, timeout=8).read())
        return [(float(r[1]),float(r[2]),float(r[3]),float(r[4])) for r in data]  # o,h,l,c

    def _find_fvg(klines, px):
        """找最近未填补的BEAR FVG(上方阻力)和BULL FVG(下方支撑)"""
        bear_fvgs = []; bull_fvgs = []
        for i in range(1, len(klines)-1):
            ph,pl = klines[i-1][1],klines[i-1][2]
            nh,nl = klines[i+1][1],klines[i+1][2]
            # Bear FVG: prev_low > next_high
            if pl > nh and pl > nh * 1.0001:
                bear_fvgs.append((nh, pl))
            # Bull FVG: prev_high < next_low
            if ph < nl and ph < nl * 0.9999:
                bull_fvgs.append((ph, nl))
        # 最近上方BEAR FVG
        above = [(lo,hi) for lo,hi in bear_fvgs if lo > px]
        below = [(lo,hi) for lo,hi in bull_fvgs if hi < px]
        bear_near = min(above, key=lambda x:x[0]) if above else (0.0, 0.0)
        bull_near = max(below, key=lambda x:x[1]) if below else (0.0, 0.0)
        return bear_near, bull_near

    TF_MAP = [('5m','5m'), ('15m','15m'), ('1h','1h'), ('4h','4h'), ('1d','1d')]

    for sym in ['BTC','ETH']:
        try:
            px_data = _j.loads(_ur.urlopen(
                f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT', timeout=5).read())
            px = float(px_data['price'])
            state_f = _base / 'data' / f'brahma_state_{sym.lower()}.json'
            if not state_f.exists(): continue
            state = _j.loads(state_f.read_text())
            updates = {}
            for interval, key_prefix in TF_MAP:
                try:
                    klines = _get_klines(sym, interval, 150)
                    bear_fvg, bull_fvg = _find_fvg(klines, px)
                    updates[f'fvg_{key_prefix}_lo'] = round(bear_fvg[0], 2)
                    updates[f'fvg_{key_prefix}_hi'] = round(bear_fvg[1], 2)
                    if bull_fvg[0] > 0:
                        updates[f'fvg_{key_prefix}_bull_lo'] = round(bull_fvg[0], 2)
                        updates[f'fvg_{key_prefix}_bull_hi'] = round(bull_fvg[1], 2)
                except Exception:
                    pass
            # OI squeeze标记
            oi15 = float(state.get('oi_15m_chg', 0) or 0)
            oi1h = float(state.get('oi_1h_chg', 0) or 0)
            oi4h = float(state.get('oi_4h_chg', 0) or 0)
            updates['oi_squeeze'] = 'SQUEEZE' if (abs(oi15)<0.05 and abs(oi1h)<0.05) else 'NORMAL'
            state.update(updates)
            state_f.write_text(_j.dumps(state, ensure_ascii=False))
            # 同步SSOT
            ssot_f = _base / 'data' / 'brahma_vip_ssot.json'
            if ssot_f.exists():
                ssot = _j.loads(ssot_f.read_text())
                sym_data = ssot.get(sym, {})
                sym_data.update(updates)
                ssot[sym] = sym_data
                ssot_f.write_text(_j.dumps(ssot, ensure_ascii=False))
        except Exception as _e:
            print(f'[fvg_fullperiod] {sym} err: {_e}')
    print(f'[fvg_fullperiod] 完成 BTC+ETH 5M/15M/1H/4H/1D FVG注入')



def _inject_eql_to_state():
    """
    [P0-EQL 2026-12-16 苏摩111] EQL等高/等低流动性猎杀状态注入
    接入位置: main() → _inject_eql_to_state()
    根因: EQL猎杀状态是判断主力是否完成流动性扫单的核心信号
    """
    import json as _j, urllib.request as _ur
    from pathlib import Path as _P
    _base = _P(__file__).parent.parent

    def _get_klines(sym, interval, limit=120):
        url = f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval={interval}&limit={limit}'
        return _j.loads(_ur.urlopen(url, timeout=8).read())

    def _find_eql(klines, px):
        highs = []; lows = []
        bars = [(float(r[1]),float(r[2]),float(r[3]),float(r[4])) for r in klines]
        for i in range(1, len(bars)-1):
            if bars[i][1] >= bars[i-1][1] and bars[i][1] >= bars[i+1][1]:
                highs.append(bars[i][1])
            if bars[i][2] <= bars[i-1][2] and bars[i][2] <= bars[i+1][2]:
                lows.append(bars[i][2])
        highs = highs[-20:]; lows = lows[-20:]
        eqh = eql = 0
        for j in range(len(highs)-1, 0, -1):
            for k in range(j-1, max(j-8,0), -1):
                if highs[j]>0 and abs(highs[j]-highs[k])/highs[j] < 0.003:
                    eqh = round((highs[j]+highs[k])/2, 1); break
            if eqh: break
        for j in range(len(lows)-1, 0, -1):
            for k in range(j-1, max(j-8,0), -1):
                if lows[j]>0 and abs(lows[j]-lows[k])/lows[j] < 0.003:
                    eql = round((lows[j]+lows[k])/2, 1); break
            if eql: break
        return eqh, eql, px >= eqh if eqh else False, px <= eql if eql else False

    for sym in ['BTC', 'ETH']:
        try:
            px = float(_j.loads(_ur.urlopen(
                f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT', timeout=5).read())['price'])
            klines = _get_klines(sym, '1h', 120)
            eqh, eql, eqh_sw, eql_sw = _find_eql(klines, px)
            updates = {
                'eql_hi': eqh, 'eql_lo': eql,
                'eql_hi_swept': eqh_sw, 'eql_lo_swept': eql_sw,
                'eql_hi_dist': round((eqh-px)/px*100, 2) if eqh > 0 else 0,
                'eql_lo_dist': round((eql-px)/px*100, 2) if eql > 0 else 0,
            }
            state_f = _base / 'data' / f'brahma_state_{sym.lower()}.json'
            if state_f.exists():
                state = _j.loads(state_f.read_text())
                state.update(updates)
                state_f.write_text(_j.dumps(state, ensure_ascii=False))
            ssot_f = _base / 'data' / 'brahma_vip_ssot.json'
            if ssot_f.exists():
                ssot = _j.loads(ssot_f.read_text())
                sym_data = ssot.get(sym, {})
                sym_data.update(updates)
                ssot[sym] = sym_data
                ssot_f.write_text(_j.dumps(ssot, ensure_ascii=False))
        except Exception as _e:
            print(f'[eql_inject] {sym} err: {_e}')
    # [P0-A同步 2026-12-16 苏摩111] SSOT物理信号字段→state同步
    # 确保signal_live(读state)能感知新SSOT字段
    _SYNC_FIELDS = [
        'eql_lo_swept','eql_hi_swept','eql_lo','eql_hi','eql_lo_dist','eql_hi_dist',
        'resonance_signal','resonance_score','resonance_bull','resonance_bear',
        'kappa','kappa_signal','iv_pct','harv_lo','harv_hi',
        'macd_hist_1h','macd_hist_4h','macd_cross_1h','macd_cross_4h',
        'ob_5m_bear_lo','ob_5m_bear_hi','ob_5m_bull_lo','ob_5m_bull_hi',
        'fvg_1w_lo','fvg_1w_hi','fvg_1w_dir',
        'fr_8h_avg','fr_trend','fear_greed','fear_greed_zone',
        'oi_squeeze','oi_velocity','bw_score',
    ]
    for _sym_s in ['BTC','ETH']:
        try:
            _ssot_f = _base / 'data' / 'brahma_vip_ssot.json'
            _state_f = _base / 'data' / f'brahma_state_{_sym_s.lower()}.json'
            if _ssot_f.exists() and _state_f.exists():
                _ssot_data = _j.loads(_ssot_f.read_text()).get(_sym_s, {})
                _state_data = _j.loads(_state_f.read_text())
                _updated = 0
                for _f in _SYNC_FIELDS:
                    _v = _ssot_data.get(_f)
                    if _v is not None:
                        _state_data[_f] = _v
                        _updated += 1
                _state_f.write_text(_j.dumps(_state_data, ensure_ascii=False))
                print(f'[ssot_state_sync] {_sym_s} 同步{_updated}字段')
        except Exception as _se:
            print(f'[ssot_state_sync] {_sym_s} err: {_se}')
    print('[eql_inject] EQL猎杀状态注入完成')
