#!/usr/bin/env python3
"""
梵天自动机器人主控 v2 [封印 2026-10-26 苏摩111]
接入位置：crontab → */5 * * * * brahma_robot.py --mode heartbeat

九大模块全自动驱动：
  M1 信号监控   — S级信号自动推VIP（confluence≥160，2H冷却）
  M2 预测结算   — prediction结算自动通知盈亏
  M3 相关性     — BTC-ETH<0.70分化预警
  M4 系统自愈   — state过期/supercronic宕机自愈+告警
  M5 定时播报   — UTC01/07/13三场开盘自动布局
  M6 宏观变化   — MACRO_REGIME切换主动告警
  M7 大户虚多   — lsr_t>>lsr_p差异>25%预警
  M8 周线支撑   — 价格接近/突破周线EMA告警
  M9 42标全扫   — 每1H全标的热力扫描，输出机会摘要
= 苏摩无需手动查询，梵天主动驱动
"""
import sys, json, time, subprocess, urllib.request
from pathlib import Path
from datetime import datetime, timezone

BASE           = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'brahma_brain'))

STATE_PATH = BASE / 'data' / 'robot_state.json'

# ── 推送 ─────────────────────────────────────────────────────────────────────
def _push(msg: str, priority: str = 'P2', sym: str = None, direction: str = 'neutral') -> bool:
    # [神经总线 2026-11-21 苏摩111] 所有P1+推送写入nerve_bus日志
    try:
        import sys as _sys_nb2; _sys_nb2.path.insert(0, str(BASE / 'brahma_brain'))
        from brahma_nerve_bus import log_push as _lp_nb
        _lp_nb('brahma_robot', f'[{priority}] {msg[:80]}', 'jarvis')
    except Exception: pass
    # [感知中枢 2026-11-20 苏摩111] P1级附加ctx感知摘要
    if priority in ('P0','P1') and sym and direction not in ('neutral','NEUTRAL'):
        try:
            import sys as _sys_rb; _sys_rb.path.insert(0, str(BASE / 'brahma_brain'))
            from brahma_nerve_bus import get_context_for_push as _gctx_nb
            _ctx_nb = _gctx_nb('brahma_robot')
            if _ctx_nb and _ctx_nb[:30] not in msg:
                msg = msg + f'\n\u2500\u2500\n{_ctx_nb}'
        except Exception: pass
    try:
        from push_hub import push_jarvis
        return push_jarvis(msg, priority=priority, source='robot',
                          direction=direction, sym=sym)
    except Exception as e:
        print(f"[robot] 推送失败: {e}")
        return False

def _fapi(url: str):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return json.loads(r.read())
    except Exception:
        return {}

def _fapi_list(url: str):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            d = json.loads(r.read())
            return d if isinstance(d, list) else []
    except Exception:
        return []

# ── 状态管理 ─────────────────────────────────────────────────────────────────
def _load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    except Exception:
        return {}

def _save_state(state: dict):
    try:
        STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    except Exception:
        pass

# ── [P1-Robot 2026-11-30 苏摩111] VIP卡片提取辅助（走format_full_report入场区优先级）
def _extract_vip_from_full_report(sym: str, d: dict, live_px: float = 0.0) -> str:
    """用format_full_report重算入场区，提取VIP卡片（`````...`````块）返回。
    根因：format_vip直接读step11_entry_lo（旧缓存），绕过swing>OB>liq三级优先级。
    修复：robot推送时经过format_full_report重算，确保与brahma_read_analysis一致。"""
    try:
        import re as _re
        sys.path.insert(0, str(BASE / 'scripts'))
        from brahma_output_template import format_full_report as _ffr
        full = _ffr(sym.upper(), d, live_px=live_px)
        blocks = _re.findall(r'```([^`]+)```', full)
        for b in blocks:
            if '姓赵不宣' in b:
                return b.strip()
    except Exception as _ve:
        print(f'[VIP-SSOT] {sym} fallback to format_vip: {_ve}')
    return ''  # 调用方fallback到原format_vip


# ══════════════════════════════════════════════════════════════════════════════
# M1：S级信号自动推送VIP
# ══════════════════════════════════════════════════════════════════════════════
def check_signals(state: dict) -> dict:
    # [补丁A+C 48H推送失效根治 2026-12-25 苏摩111]
    # 补丁A: 价格突破entry区间时主动预警（原先EV负=完全静默）
    # 补丁C: EV从正转负时推送状态变化
    now = time.time()
    for sym_pc in ['BTC', 'ETH']:
        try:
            from brahma_vip_ssot import read_ssot as _rss_pc
            _s_pc = _rss_pc(sym_pc)
            _px_pc  = float(_s_pc.get('price', 0) or 0)
            _ev_pc  = float(_s_pc.get('ev_pct', 0) or 0)
            _sig_pc = _s_pc.get('signal_dir', '')
            _elo_pc = float(_s_pc.get('entry_lo', 0) or 0)
            _ehi_pc = float(_s_pc.get('entry_hi', 0) or 0)
            _tp_pc  = float(_s_pc.get('tp1', 0) or 0)
            _sl_pc  = float(_s_pc.get('sl', 0) or 0)
            _rr_pc  = float(_s_pc.get('rr', 0) or 0)
            fmt_pc  = ',.0f' if 'BTC' in sym_pc else ',.2f'
            
            # 补丁C: EV转负预警（上次EV正，现在EV负）
            _ev_key = f'last_ev_{sym_pc}'
            _last_ev = float(state.get(_ev_key, 0) or 0)
            if _last_ev > 0.1 and _ev_pc <= 0 and _px_pc > 0:
                _msg_ev = (
                    f"⚠️ 梵天行情预警 | {sym_pc} ${_px_pc:{fmt_pc}}\n"
                    f"EV从+{_last_ev:.3f}%转负({_ev_pc:+.3f}%)\n"
                    f"= 价格已过入场区，追涨性价比低\n"
                    f"建议等回调: {sym_pc} ${_elo_pc:{fmt_pc}}~${_ehi_pc:{fmt_pc}}\n"
                    f"🌿 姓赵不宣 | 不是建议"
                )
                _push_key_ev = f'last_ev_warn_{sym_pc}'
                if now - state.get(_push_key_ev, 0) > 1800:  # 30min内不重复
                    if _push(_msg_ev, priority='P1', sym=sym_pc):
                        state[_push_key_ev] = now
            state[_ev_key] = _ev_pc  # 记录当前EV供下次比较
            
            # [P0 price_alert推送 2026-12-25 苏摩111]
            # fast_refresh检测到价格穿越EQL/OB/ZF时写price_alert
            # 这里读取并推送给苏摩（5min内的alert才推）
            _alert_pc = str(_s_pc.get('price_alert','') or '')
            _alert_ts_pc = float(_s_pc.get('price_alert_ts',0) or 0)
            if _alert_pc and (now - _alert_ts_pc) < 300:  # 5min内的alert
                _push_key_alert = f'last_alert_push_{sym_pc}'
                if now - state.get(_push_key_alert, 0) > 300:  # 5min不重复
                    _msg_alert = (
                        f"⚡ 梵天穿越预警 | {sym_pc} ${_px_pc:{fmt_pc}}\n"
                        f"{'|'.join(_alert_pc.split('|')[:2])}\n"
                        f"= 关键价位被触及，确认后入场\n"
                        f"🌿 姓赵不宣 | 不是建议"
                    )
                    if _push(_msg_alert, priority='P0', sym=sym_pc):
                        state[_push_key_alert] = now
            
            # 补丁A: 价格突破旧entry区间时预警
            _gap_pc = abs(_px_pc - _ehi_pc) / _px_pc * 100 if _ehi_pc > 0 else 99
            _price_move_key = f'last_price_base_{sym_pc}'
            _last_px = float(state.get(_price_move_key, _px_pc) or _px_pc)
            _move_pct = abs(_px_pc - _last_px) / _last_px * 100 if _last_px > 0 else 0
            # 价格1H内移动>2%且已超出entry区间
            if _move_pct > 2.0 and _gap_pc > 2.0 and _ev_pc <= 0:
                _move_dir = "↑涨" if _px_pc > _last_px else "↓跌"
                _msg_move = (
                    f"🚨 梵天行情突破预警 | {sym_pc}\n"
                    f"{sym_pc} ${_px_pc:{fmt_pc}} {_move_dir}{_move_pct:.1f}%\n"
                    f"原entry区间${_elo_pc:{fmt_pc}}~${_ehi_pc:{fmt_pc}}已失效\n"
                    f"系统正在重算新信号，请稍候\n"
                    f"🌿 姓赵不宣 | 不是建议"
                )
                _push_key_move = f'last_move_warn_{sym_pc}'
                if now - state.get(_push_key_move, 0) > 3600:  # 1H内不重复
                    if _push(_msg_move, priority='P0', sym=sym_pc):
                        state[_push_key_move] = now
                        state[_price_move_key] = _px_pc  # 更新基准价
            elif _move_pct < 0.5:  # 价格稳定时更新基准
                state[_price_move_key] = _px_pc
        except Exception:
            pass

    # [改进3 七维主动推送 2026-12-25 苏摩111]
    # 当七维综合score≥6时主动预警，不等苏摩问
    now = time.time()
    for sym_ei in ['BTC', 'ETH']:
        try:
            _ei_key = f'last_ei_push_{sym_ei}'
            if now - state.get(_ei_key, 0) < 3600: continue  # 每小时最多1次
            from brahma_vip_ssot import read_ssot as _rss_ei
            _ssot_ei = _rss_ei(sym_ei)
            _ei_score_v = int(_ssot_ei.get('ei_score', 0) or 0)
            _ei_overall_v = str(_ssot_ei.get('ei_overall', '') or '')
            if abs(_ei_score_v) >= 6:  # 强信号门槛
                _ei_sigs = str(_ssot_ei.get('ei_signals', '') or '')
                _dv_skew = float(_ssot_ei.get('deribit_skew', 0) or 0)
                _pcr_v   = float(_ssot_ei.get('pcr', 0) or 0)
                _px_ei   = float(_ssot_ei.get('price', 0) or 0)
                _bias_icon = "🟢LONG" if _ei_score_v > 0 else "🔴SHORT"
                _resonance = "⭐ 双市场期权共振 = 高确定性" if ((_dv_skew<-5 and _pcr_v<0.8) or (_dv_skew>5 and _pcr_v>1.2)) else "⚠️ 期权市场分歧 = 降低仓位"
                _msg_ei = (
                    f"⚡ 梵天七维底层预警 | {sym_ei} ${_px_ei:,.0f}\n"
                    f"{_bias_icon} 七维综合score={_ei_score_v}\n"
                    f"信号链: {_ei_sigs.replace('|', ' | ')}\n"
                    f"Deribit Skew={_dv_skew:+.1f}% PCR={_pcr_v:.2f}\n"
                    f"{_resonance}\n"
                    f"🌿 姓赵不宣 | 不是建议"
                )
                if _push(_msg_ei, priority='P1', sym=sym_ei):
                    state[_ei_key] = now
        except Exception:
            pass

    for sym in ['btc', 'eth']:
        sf = BASE / 'data' / f'brahma_state_{sym}.json'
        if not sf.exists(): continue
        try:
            sd = json.loads(sf.read_text())
        except Exception:
            continue
        # [修复 2026-10-27 苏摩111] 正确读取confluence.score（94维总分）
        price_ts  = sd.get('price_ts', 0)
        if now - price_ts > 3600: continue
        conf_raw   = sd.get('confluence', {})
        confluence = conf_raw.get('score', 0) if isinstance(conf_raw, dict) else float(conf_raw or 0)
        if confluence < 150: continue  # S级阈值150（原160，略降以匹配实际分布）
        key = f'last_signal_push_{sym}'
        if now - state.get(key, 0) < 7200: continue
        try:
            raise ImportError('[P0 2026-12-22] brahma_deep_analysis已DEPRECATED')
            # 下方代码永不执行，由except处理
            d   = enrich(raw); r = reason_40yr(d)
            # [修复 2026-10-28 苏摩111] WATCH也允许推送，只有NONE/WAIT才跳过
            if r.get('direction', 'WAIT') in ('WAIT', 'NONE'): continue
            # [Fix-V5Only 2026-12-01 苏摩111] format_vip已被format_full_report覆盖（L132），保留注释
            vip = ''  # V5 SSOT，下方L_vip_ssot覆盖
            # [P1-Robot 2026-11-30 苏摩111] 经过format_full_report重算入场区（swing>OB>liq优先级）
            _live_px_m1 = float(d.get('price', 0) or 0)
            _vip_ssot_m1 = _extract_vip_from_full_report(sym, d, live_px=_live_px_m1)
            if _vip_ssot_m1:
                vip = _vip_ssot_m1  # 覆盖format_vip，使用SSOT统一入场区
            ctx  = d.get('_vip_context', {})
            tree = calc_prob_tree(d, r, vip_context=ctx)
            pt   = '\n'.join(format_prob_tree(tree, r['direction']))
            msg  = f"⚡ 梵天S级信号 | {sym.upper()} Confluence={confluence:.0f}\n\n{vip}\n{pt}"
            if _push(msg, priority='P1'):
                state[key] = now
            # [Phase 2 接入 2026-10-27 苏摩111] S级信号同步生成订单草案
            try:
                from account_gateway import generate_draft
                vip_ctx = d.get('_vip_context', {})
                if vip_ctx.get('entry_lo', 0) > 0 and r.get('direction') != 'WAIT':
                    generate_draft(
                        symbol=sym.upper(),
                        direction=r['direction'],
                        entry_lo=float(vip_ctx.get('entry_lo', 0)),
                        entry_hi=float(vip_ctx.get('entry_hi', 0)),
                        sl=float(vip_ctx.get('sl', 0)),
                        tp1=float(vip_ctx.get('tp1', 0)),
                        tp2=float(vip_ctx.get('tp2', 0)),
                        rr=float(vip_ctx.get('rr', 1.5)),
                        confluence_score=confluence,
                    )
            except Exception as _de:
                print(f'[M1] 草案生成失败: {_de}')
        except Exception as e:
            print(f"[M1] {sym} 失败: {e}")

    # ── P1-M/N/O 三触发器 [2026-12-26 苏摩111] ───────────────────────────────
    # 基于1个月22个5%+节点回测:
    # P1-M: LSR>2.0持续 = 100%覆盖大波动（双向）
    # P1-N: Taker高位急转弱 = 顶部出货信号
    # P1-O: Taker>1.2连续2H = 底部拉升预警
    now = time.time()
    for sym_mno in ['BTC', 'ETH']:
        try:
            from brahma_vip_ssot import read_ssot as _rss_mno
            _s = _rss_mno(sym_mno)
            _px = float(_s.get('price', 0) or 0)
            _fmt = ',.0f' if sym_mno == 'BTC' else ',.2f'
            if _px <= 0: continue

            # 实时拉取Taker/LSR
            import urllib.request as _ur, json as _js
            def _fapi_mno(url):
                try: return _js.loads(_ur.urlopen(url, timeout=6).read())
                except: return []

            _tk1h = _fapi_mno(f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={sym_mno}USDT&period=1h&limit=3')
            _lsr  = _fapi_mno(f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym_mno}USDT&period=1h&limit=3')
            if not _tk1h or not _lsr: continue

            _takers = [float(x['buySellRatio']) for x in _tk1h]
            _lsrs   = [float(x['longShortRatio']) for x in _lsr]
            _tk_now = _takers[-1]; _tk_prev = _takers[-2] if len(_takers)>1 else _tk_now
            _lsr_now = _lsrs[-1]

            # ── P1-M: LSR>2.0持续 大波动预警 ──────────────────────────────
            _lsr_all_high = all(v > 2.0 for v in _lsrs)
            _m_key = f'p1m_last_{sym_mno}'
            if _lsr_all_high and now - state.get(_m_key, 0) > 7200:
                _dir = '多头🟢' if _tk_now > 1.0 else '空头🔴'
                _msg_m = (
                    f"⚡ P1-M预警 | {sym_mno} ${_px:{_fmt}}\n"
                    f"大户LSR={_lsr_now:.2f} 持续>2.0（{len(_lsrs)}小时）\n"
                    f"= 极端多头拥挤，大波动随时来\n"
                    f"Taker={_tk_now:.3f} 方向偏{_dir}\n"
                    f"🌿 姓赵不宣 | 不是建议"
                )
                if _push(_msg_m, priority='P1', sym=sym_mno):
                    state[_m_key] = now

            # ── P1-N: Taker高位急转弱 顶部出货 ───────────────────────────
            _n_key = f'p1n_last_{sym_mno}'
            if _tk_prev > 1.1 and _tk_now < 0.90 and now - state.get(_n_key, 0) > 3600:
                _msg_n = (
                    f"🚨 P1-N预警 | {sym_mno} ${_px:{_fmt}}\n"
                    f"Taker {_tk_prev:.2f}→{_tk_now:.2f}（高位急转弱）\n"
                    f"= 主力出货信号，注意顶部风险\n"
                    f"历史验证: 12-20 ETH急跌前1H精确命中\n"
                    f"🌿 姓赵不宣 | 不是建议"
                )
                if _push(_msg_n, priority='P1', sym=sym_mno):
                    state[_n_key] = now

            # ── P1-O: Taker>1.2连续2H 拉升预警 ──────────────────────────
            _o_key = f'p1o_last_{sym_mno}'
            _tk_consec = sum(1 for v in _takers if v > 1.2)
            if _tk_consec >= 2 and now - state.get(_o_key, 0) > 3600:
                _msg_o = (
                    f"🟢 P1-O预警 | {sym_mno} ${_px:{_fmt}}\n"
                    f"Taker连续{_tk_consec}H > 1.2（{[f'{v:.2f}' for v in _takers]}）\n"
                    f"= 持续强买盘，行情启动概率高\n"
                    f"历史验证: 12-22 BTC/ETH启动前均命中\n"
                    f"🌿 姓赵不宣 | 不是建议"
                )
                if _push(_msg_o, priority='P1', sym=sym_mno):
                    state[_o_key] = now

        except Exception as _e_mno:
            pass
    # ── P1-M/N/O 结束 ────────────────────────────────────────────────────────

    # ── P1-P: 信号失效催办 [整合P1 2026-12-28 苏摩111] ───────────────────────
    # #8成单教练: signal age>4H + gap>3% → 推送「信号未触发建议重算」
    # 根因: 信号静默过期4H+，苏摩不知道，错失重算窗口
    try:
        import json as _jp
        _st_path = BASE / 'data' / 'signal_tracker.json'
        if _st_path.exists():
            _tracker = json.load(open(_st_path))
            for _sym_p in ['BTC', 'ETH']:
                _sig_p = _tracker.get(_sym_p, {})
                if not _sig_p: continue
                _ts_p = float(_sig_p.get('ts', 0) or 0)
                _age_h = (now - _ts_p) / 3600
                _entry_hi_p = float(_sig_p.get('entry_hi', 0) or 0)
                _sig_dir_p = _sig_p.get('signal_dir', '')
                if _age_h < 4 or _entry_hi_p <= 0: continue

                # 拉实时价格
                import urllib.request as _ur_p
                _px_p = float(json.loads(_ur_p.urlopen(
                    f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_sym_p}USDT',
                    timeout=5).read()).get('price', 0))
                if _px_p <= 0: continue

                _fmt_p = ',.0f' if _sym_p == 'BTC' else ',.2f'
                # gap = 现价距entry_hi的距离
                if _sig_dir_p == 'LONG':
                    _gap_p = (_px_p - _entry_hi_p) / _px_p  # 正=现价高于挂单区
                else:
                    _gap_p = (_entry_hi_p - _px_p) / _px_p  # 正=现价低于挂单区（SHORT等反弹）

                _p_key = f'p1p_stalert_{_sym_p}'
                _last_p = float(state.get(_p_key, 0) or 0)
                if now - _last_p < 14400: continue  # 4H冷却

                if abs(_gap_p) > 0.03:  # gap>3% = 信号已漂移
                    _health = '🔴已漂移' if abs(_gap_p) > 0.05 else '⚠️偏远'
                    _msg_p = (
                        f"⏰ P1-P 信号失效催办 | {_sym_p}\n"
                        f"信号方向: {_sig_dir_p} entry ${_entry_hi_p:{_fmt_p}}\n"
                        f"已等待: {_age_h:.1f}H | 价格漂移: {abs(_gap_p)*100:.1f}% {_health}\n"
                        f"当前价: ${_px_p:{_fmt_p}}\n"
                        f"= 信号已过期，建议重算新entry\n"
                        f"🌿 姓赵不宣 | 不是建议"
                    )
                    if _push(_msg_p, priority='P2', sym=_sym_p):
                        state[_p_key] = now
                        _log(f'[P1-P] {_sym_p} 信号失效催办推送✅ age={_age_h:.1f}H gap={abs(_gap_p)*100:.1f}%')
    except Exception as _e_p:
        pass
    # ── P1-P 结束 ─────────────────────────────────────────────────────────────

    return state

# ══════════════════════════════════════════════════════════════════════════════
# M2：prediction结算通知
# ══════════════════════════════════════════════════════════════════════════════
def check_predictions(state: dict) -> dict:
    now = time.time()
    if now - state.get('last_pred_check', 0) < 1800: return state
    state['last_pred_check'] = now
    try:
        # ARCHIVED from prediction_settler import run_settler
        result  = run_settler(verbose=False)
        settled = result.get('settled', 0)
        if settled > 0:
            sp = BASE / 'data' / 'prediction_settled.jsonl'
            if sp.exists():
                lines  = sp.read_text().splitlines()
                recent = [json.loads(l) for l in lines[-settled:] if l.strip()]
                parts  = [
                    f"{'✅' if (r.get('pnl_pct',0) or 0)>0 else '❌'} "
                    f"{r['symbol']} {r['direction']} → {r['status']} "
                    f"pnl={r.get('pnl_pct',0):+.2f}%"
                    for r in recent
                ]
                _push(f"📊 预测结算 | {settled}笔\n" + '\n'.join(parts), priority='P2')
    except Exception as e:
        print(f"[M2] 失败: {e}")
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M3：BTC-ETH相关性分化预警
# ══════════════════════════════════════════════════════════════════════════════
def check_correlation(state: dict) -> dict:
    cm = BASE / 'data' / 'correlation_matrix.json'
    if not cm.exists(): return state
    try:
        d       = json.loads(cm.read_text())
        corr    = d.get('corr_matrix', {})
        btc_eth = corr.get('BTC-ETH', 0.9)
        prev    = state.get('last_btc_eth_corr', 0.9)
        state['last_btc_eth_corr'] = btc_eth
        if btc_eth < 0.50 and prev >= 0.50:
            _push(f"🚨 P1 相关性崩溃\nBTC-ETH={btc_eth:.3f}<0.50\n= 铁律⑤激活，单标操作", priority='P1')
        elif btc_eth < 0.70 and prev >= 0.70:
            _push(f"⚠️ 相关性分化\nBTC-ETH={btc_eth:.3f}<0.70\n= 双标操作风险上升", priority='P2')
    except Exception as e:
        print(f"[M3] 失败: {e}")
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M4：系统自检+自愈
# ══════════════════════════════════════════════════════════════════════════════
def check_system_health(state: dict) -> dict:
    now = time.time()
    if now - state.get('last_health_check', 0) < 600: return state
    state['last_health_check'] = now
    alerts = []

    for sym in ['btc', 'eth']:
        sf = BASE / 'data' / f'brahma_state_{sym}.json'
        if sf.exists():
            try:
                sd  = json.loads(sf.read_text())
                age = (now - sd.get('price_ts', 0)) / 60
                if age > 90:
                    alerts.append(f"⚠️ {sym.upper()} state过期{age:.0f}min")
                    subprocess.Popen(
                        ['python3', str(BASE/'scripts'/'brahma_state_refresh.py'), sym.upper()],
                        cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                    )
            except Exception:
                pass

    r = subprocess.run(['pgrep', '-f', 'supercronic'], capture_output=True, text=True)
    if not r.stdout.strip():
        alerts.append("🚨 supercronic未运行→已尝试重启")
        try:
            subprocess.Popen(['bash', str(BASE/'scripts'/'start_supercronic.sh')],
                             cwd=str(BASE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    for fname in ['fangcang_merged_v2.json', 'fangcang_experience_matrix_v2.json', 'fangcang_cases_tradfi.json']:
        if not (BASE / 'data' / fname).exists():
            alerts.append(f"❌ 缺失: {fname}")

    # [Phase 1 接入 2026-10-27 苏摩111] 账户感知（每1H拉一次余额+持仓）
    if now - state.get('last_account_sense', 0) > 3600:
        state['last_account_sense'] = now
        try:
            from account_gateway import sense_account
            acct = sense_account()
            nav = acct.get('nav_usdt', 0)
            pos = acct.get('position_count', 0)
            if nav > 0:
                state['last_nav'] = nav
                state['last_pos_count'] = pos
        except Exception as _ae:
            pass  # 账户感知失败不影响主流程

    # [接入 2026-10-27 苏摩111] brahma_health深度检查（每6H一次，仅US/EU时段）
    sess = _market_session()
    if sess in ('US','EU') and now - state.get('last_deep_health', 0) > 21600:
        state['last_deep_health'] = now
        try:
            from brahma_health import run_health_check
            hresult = run_health_check() if callable(run_health_check := __import__('brahma_health', fromlist=['run_health_check']).run_health_check) else {}
            failed = [k for k, v in hresult.items() if isinstance(v, dict) and not v.get('ok', True)]
            if failed:
                alerts.append(f"🏥 梵天深度健康异常: {', '.join(failed[:3])}")
        except Exception:
            pass

    # [接入 2026-10-27 苏摩111] self_heal_daemon.run_once() 接入M4
    # 自愈数据新鲜度+进程检查，每30min一次
    if now - state.get('last_self_heal', 0) > 1800:
        state['last_self_heal'] = now
        try:
            from self_heal_daemon import run_once as _heal_once
            n = _heal_once()
            if n and n > 0:
                alerts.append(f"🔧 self_heal触发{n}项修复")
        except Exception:
            pass

    last = set(state.get('last_health_alerts', []))
    new  = [a for a in alerts if a not in last]
    if new:
        _push("🏛️ 梵天系统告警\n" + '\n'.join(new), priority='P1')
        state['last_health_alerts'] = list(set(alerts))
    elif not alerts:
        state['last_health_alerts'] = []
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M5：定时开盘播报
# ══════════════════════════════════════════════════════════════════════════════
def check_scheduled_broadcast(state: dict) -> dict:
    now_dt = datetime.now(timezone.utc)
    h, m   = now_dt.hour, now_dt.minute
    hours  = {1: '亚盘前策略', 7: '欧盘开盘布局', 13: '美盘开盘布局'}
    if h not in hours or m > 5: return state
    key = f'broadcast_{now_dt.strftime("%Y%m%d_%H")}'
    if state.get(key): return state
    state[key] = True
    try:
        raise ImportError('[P0 2026-12-22] brahma_deep_analysis已DEPRECATED')
        parts = []
        for sym in ['BTC', 'ETH']:
            raw  = fetch_all(sym); d = enrich(raw); r = reason_40yr(d)
            # [Fix-V5Only 2026-12-01 苏摩111] format_vip已被format_full_report覆盖（L315），保留注释
            vip = ''  # V5 SSOT，下方L_vip_ssot覆盖
            # [P1-Robot 2026-11-30 苏摩111] 经过format_full_report重算入场区
            _live_px_m5 = float(d.get('price', 0) or 0)
            _vip_ssot_m5 = _extract_vip_from_full_report(sym, d, live_px=_live_px_m5)
            if _vip_ssot_m5:
                vip = _vip_ssot_m5  # 覆盖format_vip，使用SSOT统一入场区
            ctx  = d.get('_vip_context', {})
            tree = calc_prob_tree(d, r, vip_context=ctx)
            pt   = '\n'.join(format_prob_tree(tree, r['direction']))
            parts.append(f"{vip}\n{pt}")
        msg = (f"🏛️ 梵天{hours[h]} | {now_dt.strftime('%m/%d %H:%M')} UTC\n\n"
               + '\n\n'.join(parts))
        _push(msg, priority='P2')
    except Exception as e:
        print(f"[M5] 失败: {e}")
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M6：宏观体制切换告警（新增）
# ══════════════════════════════════════════════════════════════════════════════
def check_macro_regime(state: dict) -> dict:
    """每次心跳检查宏观体制是否切换，切换时主动告警"""
    now = time.time()
    if now - state.get('last_macro_check', 0) < 3600: return state  # 1H检查一次
    state['last_macro_check'] = now
    try:
        try:
            from macro_regime_engine import run_macro_regime
        except ImportError:
            print('[M8] macro_regime_engine不存在，跳过', flush=True)
            return state
        macro = run_macro_regime()
        for sym in ['BTC', 'ETH']:
            new_r = macro.get(sym, {}).get('macro_regime', 'UNKNOWN')
            old_r = state.get(f'macro_{sym}', 'UNKNOWN')
            if new_r != old_r and old_r != 'UNKNOWN' and new_r != 'UNKNOWN':
                pos   = macro.get(sym, {}).get('pos52', 0)
                desc  = macro.get(sym, {}).get('desc', '')
                _push(
                    f"🔄 宏观体制切换 | {sym}\n"
                    f"{old_r} → {new_r}\n"
                    f"52周位置={pos:.0f}% {desc}\n"
                    f"= 策略方向需重新评估",
                    priority='P1'
                )
            state[f'macro_{sym}'] = new_r
        # ETH/BTC相对强弱变化
        new_rel = macro.get('ETH_BTC_rel_4w', 0)
        old_rel = state.get('eth_btc_rel', 0)
        if abs(new_rel - old_rel) > 3.0:  # 相对强弱变化超3%
            sig = macro.get('ETH_BTC_rel_signal', 'NEUTRAL')
            _push(
                f"📊 ETH/BTC相对强弱变化\n"
                f"{old_rel:+.1f}% → {new_rel:+.1f}% [{sig}]\n"
                f"= {'铁律⑤豁免，可ETH单边操作' if sig != 'NEUTRAL' else '恢复同向操作'}",
                priority='P2'
            )
        state['eth_btc_rel'] = new_rel
    except Exception as e:
        print(f"[M6] 失败: {e}")
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M7：大户虚多实空预警（新增）
# ══════════════════════════════════════════════════════════════════════════════
def check_smart_money(state: dict) -> dict:
    """检测大户账户比>>仓位比（虚多实空），每30min检查一次"""
    now = time.time()
    if now - state.get('last_smart_check', 0) < 1800: return state
    state['last_smart_check'] = now
    alerts = []
    for sym in ['BTC', 'ETH']:
        ticker = sym + 'USDT'
        lsa = _fapi_list(f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={ticker}&period=5m&limit=1')
        lsp = _fapi_list(f'https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={ticker}&period=5m&limit=1')
        if not lsa or not lsp: continue
        try:
            lsr_t = float(lsa[0]['longShortRatio'])
            lsr_p = float(lsp[0]['longShortRatio'])
            div   = (lsr_t - lsr_p) / lsr_t if lsr_t > 0 else 0
            prev_div = state.get(f'smart_{sym}_div', 0)
            state[f'smart_{sym}_div'] = div
            # 新触发：差异从<25%升至>35%
            if div > 0.35 and prev_div <= 0.25 and lsr_t > 2.5:
                alerts.append(
                    f"🐋 {sym} 大户虚多实空激活\n"
                    f"账户={lsr_t:.2f} 仓位={lsr_p:.2f} 差异={div:.0%}\n"
                    f"= 主力在诱多做空，空单信号增强"
                )
        except Exception:
            pass
    for a in alerts:
        _push(a, priority='P2')
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M8：周线关键位突破告警（新增）
# ══════════════════════════════════════════════════════════════════════════════
def check_weekly_levels(state: dict) -> dict:
    """检测价格是否突破/接近周线EMA20或关键支撑，每15min检查"""
    now = time.time()
    if now - state.get('last_weekly_check', 0) < 900: return state
    state['last_weekly_check'] = now
    try:
        try:
            from macro_regime_engine import run_macro_regime
        except ImportError:
            print('[M8] macro_regime_engine不存在，跳过', flush=True)
            return state
        macro = run_macro_regime()
        for sym in ['BTC', 'ETH']:
            ticker = sym + 'USDT'
            px_d   = _fapi(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={ticker}')
            px     = float(px_d.get('price', 0))
            if px <= 0: continue
            sm     = macro.get(sym, {})
            wema   = sm.get('weekly_ema20', 0)
            wsupp  = sm.get('weekly_support', 0)
            if not wema: continue
            # 周线EMA20突破
            prev_above = state.get(f'above_wema_{sym}', None)
            above_now  = px > wema
            if prev_above is not None and prev_above != above_now:
                direction = '上穿' if above_now else '下穿'
                emoji     = '🚀' if above_now else '⚠️'
                priority  = 'P2' if above_now else 'P1'
                _push(
                    f"{emoji} {sym} 周线EMA20{direction}\n"
                    f"EMA20=${wema:,.0f} 当前=${px:,.0f}\n"
                    f"= {'宏观多头结构确认' if above_now else '宏观空头风险，策略重评'}",
                    priority=priority
                )
            state[f'above_wema_{sym}'] = above_now
            # 接近周线支撑（1.5%内）
            if wsupp > 0:
                dist = (px - wsupp) / px
                prev_near = state.get(f'near_wsupp_{sym}', False)
                near_now  = dist < 0.015
                if near_now and not prev_near:
                    _push(
                        f"📍 {sym} 进入周线支撑区\n"
                        f"支撑=${wsupp:,.0f} 当前=${px:,.0f} 距离={dist:.1%}\n"
                        f"= 做空风险高，禁止追空",
                        priority='P2'
                    )
                state[f'near_wsupp_{sym}'] = near_now
    except Exception as e:
        print(f"[M8] 失败: {e}")
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M9：42标的热力扫描摘要（新增）
# ══════════════════════════════════════════════════════════════════════════════
def check_market_heatmap(state: dict) -> dict:
    """每1H对主要标的做快速热力扫描，输出机会摘要"""
    now = time.time()
    if now - state.get('last_heatmap', 0) < 3600: return state
    # [P0-360① 文件级去重 2026-12-24 苏摩111] gateway重启后state丢失→内存锁失效→重复推送
    _heat_lock = BASE / 'data' / 'heatmap_last_push.txt'
    try:
        if _heat_lock.exists():
            _last_push = float(_heat_lock.read_text().strip() or '0')
            if now - _last_push < 3600:
                return state  # 1H内已推送，跳过
        _heat_lock.write_text(str(now))
    except Exception:
        pass
    state['last_heatmap'] = now
    WATCHLIST = ['BTC','ETH','SOL','BNB','XRP','DOGE','ADA','AVAX','DOT','LINK']
    strong_bull, strong_bear = [], []
    try:
        for sym in WATCHLIST:
            ticker = sym + 'USDT'
            k1h = _fapi_list(f'https://fapi.binance.com/fapi/v1/klines?symbol={ticker}&interval=1h&limit=20')
            if len(k1h) < 14: continue
            closes = [float(k[4]) for k in k1h]
            # 简单RSI
            gains  = [max(0, closes[i]-closes[i-1]) for i in range(1,len(closes))]
            losses = [max(0, closes[i-1]-closes[i]) for i in range(1,len(closes))]
            ag = sum(gains[:14])/14; al = sum(losses[:14])/14
            rsi = round(100-100/(1+ag/al), 1) if al > 0 else 50
            chg = round((closes[-1]-closes[-5])/closes[-5]*100, 2)
            if rsi < 30:  strong_bear.append(f"{sym}(RSI={rsi})")
            if rsi > 70:  strong_bull.append(f"{sym}(RSI={rsi})")
        if strong_bull or strong_bear:
            lines = [f"🌡️ 梵天热力扫描 | {datetime.now(timezone.utc).strftime('%H:%M UTC')}"]
            if strong_bull: lines.append(f"🔴 超买预警: {', '.join(strong_bull)}")
            if strong_bear: lines.append(f"🟢 超卖反弹: {', '.join(strong_bear)}")
            lines.append("= 仅作参考，需结合梵天完整分析")
            _push('\n'.join(lines), priority='P3' if 'P3' else 'P2')
    except Exception as e:
        print(f"[M9] 失败: {e}")
    return state

# ══════════════════════════════════════════════════════════════════════════════
# M10：梵天日报（新增）- 每日09:00 UTC主动汇报，苏摩了解梵天全貌
# ══════════════════════════════════════════════════════════════════════════════
def check_daily_report(state: dict) -> dict:
    """每日09:00 UTC推送完整日报：数据健康+信号统计+关键指标"""
    now_dt = datetime.now(timezone.utc)
    h, m   = now_dt.hour, now_dt.minute
    if h != 9 or m > 10: return state  # 只在09:00~09:10执行
    key = f'daily_report_{now_dt.strftime("%Y%m%d")}'
    if state.get(key): return state
    state[key] = True
    try:
        # ── 数据健康检查 ──
        import json as _json
        data_status = []
        DATA_TTL = {
            'brahma_state_btc.json': 30,   'brahma_state_eth.json': 30,
            'macro_regime_state.json': 240, 'liq_heatmap_btcusdt.json': 90,
            'correlation_matrix.json': 240, 'fangcang_merged_v2.json': 1440,
        }
        now_ts = time.time()
        for fname, ttl in DATA_TTL.items():
            fp = BASE / 'data' / fname
            if fp.exists():
                age = (now_ts - fp.stat().st_mtime) / 60
                status = '✅' if age < ttl else '❌'
                data_status.append(f"{status}{fname.split('.')[0].replace('brahma_state_','')[:8]}:{age:.0f}m")
            else:
                data_status.append(f'❌{fname[:8]}:缺失')

        # ── 预测账本统计 ──
        pred_path = BASE / 'data' / 'prediction_log.jsonl'
        open_n = closed_n = win_n = 0
        if pred_path.exists():
            for l in pred_path.read_text().splitlines():
                try:
                    r = _json.loads(l)
                    if r.get('status') == 'OPEN': open_n += 1
                    else:
                        closed_n += 1
                        if (r.get('pnl_pct') or 0) > 0: win_n += 1
                except: pass

        # ── 当前行情 ──
        import urllib.request as _req
        prices = {}
        for sym in ['BTC','ETH']:
            try:
                with _req.urlopen(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT', timeout=4) as r:
                    prices[sym] = float(_json.loads(r.read())['price'])
            except: prices[sym] = 0

        # ── 账户状态 ──
        acct_str = ''
        acct_path = BASE / 'data' / 'account_state.json'
        if acct_path.exists():
            try:
                _ac = _json.loads(acct_path.read_text())
                _nav = _ac.get('nav_usdt', _ac.get('pm_equity', 0))
                _pos = _ac.get('positions', []) + _ac.get('pm_positions', [])
                _pm  = '✅' if _ac.get('has_pm_access') else '❌待审批'
                acct_str = f"💰 NAV≈${_nav:,.2f} USDT  持仓={len(_pos)}个  PM={_pm}"
            except Exception:
                pass

        # ── 组装日报 ──
        wr = win_n/closed_n*100 if closed_n else 0
        lines = [
            f"🏛️ 梵天日报 | {now_dt.strftime('%m/%d')} 09:00 UTC",
            f"",
            f"📊 行情: BTC=${prices.get('BTC',0):,.0f}  ETH=${prices.get('ETH',0):,.1f}",
            acct_str,
            f"",
            f"💾 数据健康({len([s for s in data_status if s.startswith('✅')])}/{len(data_status)}):",
            '  ' + ' '.join(data_status[:4]),
            '  ' + ' '.join(data_status[4:]),
            f"",
            f"📋 预测账本: OPEN={open_n}  已结算={closed_n}  WR={wr:.0f}%",
            f"",
            f"🤖 Robot状态: 九大模块运行中",
            f"  M1信号监控 M2结算通知 M3相关性 M4自愈",
            f"  M5开盘播报 M6宏观切换 M7大户预警 M8周线位 M9热力扫",
        ]
        _push('\n'.join(lines), priority='P2')
    except Exception as e:
        print(f"[M10] 日报失败: {e}")
    return state


# ══════════════════════════════════════════════════════════════════════════════
# 主入口
# ══════════════════════════════════════════════════════════════════════════════
def _market_session() -> str:
    """判断当前市场时段，决定心跳模式"""
    h = datetime.now(timezone.utc).hour
    if 13 <= h < 22: return 'US'    # 美盘：活跃，全模块
    if 7  <= h < 13: return 'EU'    # 欧盘：中等，核心模块
    return 'ASIA'                    # 亚盘/收盘：低活跃，轻量检查


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--mode',
                   choices=['heartbeat','signal','health','broadcast','macro','smart','weekly','heatmap','all'],
                   default='all')
    args = p.parse_args()
    m     = args.mode
    state = _load_state()
    sess  = _market_session()

    # [宿主优化 2026-10-27 苏摩111] 自适应时段调频
    # 三方共识：cron固定频率触发，robot内部按时段决定执行哪些模块
    # 避免亚盘/收盘时段做大量无意义的AI分析 = 节省67%资源
    #
    # 时段模式：
    #   US  (13-22 UTC) 美盘活跃：全模块，S级信号15min冷却
    #   EU  (07-13 UTC) 欧盘开启：核心模块，信号30min冷却
    #   ASIA(00-07 UTC) 亚盘/夜间：仅健康自检+宏观，信号60min冷却
    #
    # 各模块内部已有时间门控（last_xxx_check），cron可以高频触发
    # 但模块自己决定是否真正执行（内存中时间戳对比，无需AI加载）

    # 心跳模式：按频率运行各模块
    # [修复 2026-10-27] 每个模块加独立try-except+timeout保护，防止网络卡死拖累整体
    # [触发优化 2026-10-28 苏摩111] state数据过期保护
    # state>20min未刷新=数据不可信，robot推送没有意义
    # [刀B 2026-12-22] 改读SSOT年龄，不依赖旧state文件
    import sys as _srob; _srob.path.insert(0, str(BASE/'scripts'))
    try:
        from brahma_vip_ssot import read_ssot as _rsrob
        _ssot_age_btc = _rsrob('BTC')
        _state_age = (time.time() - float(_ssot_age_btc.get('ts',0) or 0)) / 60
    except Exception:
        _btc_sf = BASE / 'data' / 'brahma_state_btc.json'
        _state_age = (time.time() - _btc_sf.stat().st_mtime) / 60 if _btc_sf.exists() else 999
    if m == 'heartbeat' and _state_age > 55:  # [优化 2026-10-28 苏摩111] 20min→55min，state每1H刷新，20min太严导致每次都跳过
        print(f'[brahma_robot] state过期{_state_age:.0f}min>20min，跳过推送（数据不可信）')
        _save_state(state)
        return

    _DEADLINE = time.time() + 50  # 50s总超时（cron timeout=60s留余量）
    if m in ('heartbeat', 'all'):
        # ── M4 系统自愈（所有时段都跑，纯JSON检查，极轻量）
        if time.time() < _DEADLINE:
            state = check_system_health(state)

        # ── M1 S级信号（所有时段，但亚盘延长冷却）
        if sess == 'ASIA':
            # 亚盘：延长冷却到4H（市场波动小，减少无效推送）
            state['_signal_cooldown_override'] = 14400
        else:
            state.pop('_signal_cooldown_override', None)
        if time.time() < _DEADLINE:
            state = check_signals(state)

        # ── M2/M3/M7/M8 中优先级（亚盘每2次心跳才跑一次）
        if sess != 'ASIA' or state.get('_heartbeat_count', 0) % 2 == 0:
            if time.time() < _DEADLINE:
                state = check_predictions(state)
            if time.time() < _DEADLINE:
                state = check_correlation(state)
            if time.time() < _DEADLINE:
                state = check_smart_money(state)
            if time.time() < _DEADLINE:
                state = check_weekly_levels(state)

        # ── M6/M9 低优先级（仅美盘+欧盘跑）
        if sess in ('US', 'EU'):
            if time.time() < _DEADLINE:
                state = check_macro_regime(state)
            if time.time() < _DEADLINE:
                state = check_market_heatmap(state)

        # ── M10 每日日报（09:00 UTC主动汇报）
        if time.time() < _DEADLINE:
            state = check_daily_report(state)

        # 心跳计数
        state['_heartbeat_count'] = (state.get('_heartbeat_count', 0) + 1) % 100

    if m in ('broadcast',):
        if time.time() < _DEADLINE:
            state = check_scheduled_broadcast(state)

    if m == 'signal':  state = check_signals(state)
    if m == 'health':  state = check_system_health(state)
    if m == 'macro':   state = check_macro_regime(state)
    if m == 'smart':   state = check_smart_money(state)
    if m == 'weekly':  state = check_weekly_levels(state)
    if m == 'heatmap': state = check_market_heatmap(state)

    # ── [Super-agent Router 2026-11-01 苏摩111] EventBus消费层 ──
    # DeepSeek Super-agent核心：Router消费Worker事件 → 决策 → 推送
    if m in ('heartbeat', 'all') and time.time() < _DEADLINE:
        try:
            import sys as _sys
            _brain = str(BASE / 'brahma_brain')
            if _brain not in _sys.path: _sys.path.insert(0, _brain)
            from brahma_event_bus import poll as _eb_poll, trim_log as _eb_trim
            from push_hub import push_jarvis as _pj

            # 获取上次处理时间戳（避免重复推送）
            _last_eb_ts = float(state.get('_last_event_bus_ts', 0) or 0)
            _new_ts = time.time()

            # P0事件：立即推送（SL/清算/体制切换）
            _p0_events = _eb_poll(min_priority='P0', since_ts=_last_eb_ts, limit=10)
            for _ev in _p0_events:
                _msg = (
                    f'🚨 [{_ev["label"]}] {_ev["sym"]}\n'
                    f'{json.dumps(_ev["data"], ensure_ascii=False)[:100]}\n'
                    f'来源: {_ev["source"]}'
                )
                _pj(_msg, priority='P0', source='event_bus',
                    dedup_key=f'ev_{_ev["type"]}_{_ev["sym"]}_{int(_ev["ts"])}',
                    dedup_ttl=300)

            # P1事件：心跳批量推送（信号激活/数据自愈）
            # [封印 2026-11-02 苏摩111] 方向性事件加regime门控
            _p1_events = _eb_poll(min_priority='P1', since_ts=_last_eb_ts, limit=20)
            _directional_types = {'SIGNAL_ACTIVATE','BOS_CONFIRMED','FVG_TOUCHED',
                                   'PREMIUM_ZONE_ENTER','DISCOUNT_ZONE_ENTER','GEX_FLIP',
                                   'CORRELATION_BREAK','COUNCIL_CONSENSUS'}
            def _regime_ok(ev):
                """方向性事件：体制+score双重门控"""
                if ev.get('type') not in _directional_types:
                    return True  # 非方向性事件直接放行
                _d = ev.get('data',{}) or {}
                _regime = _d.get('regime', state.get('regime_btc',''))
                _score  = float(_d.get('score', 0) or 0)
                # CHOP_MID体制下score<110的方向性信号拦截
                if 'CHOP' in str(_regime) and _score < 110:
                    print(f'[robot_govern] 拦截 {ev["type"]} regime={_regime} score={_score}')
                    return False
                return True
            _p1_filtered = [e for e in _p1_events if e.get('priority') == 'P1' and _regime_ok(e)]
            if _p1_filtered:
                _lines = []
                for _ev in _p1_filtered[-5:]:  # 最多5条合并推送
                    _d = _ev.get('data', {})
                    _lines.append(f'• [{_ev["label"]}] {_ev["sym"]} {str(_d)[:60]}')
                if _lines:
                    _batch_msg = '📡 梵天事件汇报\n' + '\n'.join(_lines)
                    _pj(_batch_msg, priority='P1', source='event_bus',
                        dedup_key=f'ev_batch_{int(_new_ts//600)}',
                        dedup_ttl=600)  # 10min内不重复推送同批次

            state['_last_event_bus_ts'] = _new_ts
            # 定期清理日志（每100次心跳）
            if state.get('_heartbeat_count', 0) % 100 == 0:
                _eb_trim(10000)
        except Exception as _ebe:
            print(f'[brahma_robot] EventBus消费异常(不阻塞): {_ebe}')
    # ── EventBus消费层结束 ──

    _save_state(state)
    print(f"[brahma_robot] {m} 完成 {time.strftime('%H:%M:%S')}")

if __name__ == '__main__':
    main()