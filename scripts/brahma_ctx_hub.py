#!/usr/bin/env python3
"""
brahma_ctx_hub.py — 梵天感知中枢 v1.0
[设计院封印 2026-11-20 苏摩111]

核心思想：
  所有推送任务在推送前先读 brahma_ctx.json，获得全局感知上下文。
  state_refresh 每次运行后自动刷新 ctx，保持1min以内的感知新鲜度。

感知中枢字段（brahma_ctx.json）：
  - score_btc / score_eth        : 当前评分
  - regime_btc / regime_eth      : 体制
  - cf_action_btc / cf_action_eth: 决策方向
  - gex_ok_btc / gex_ok_eth      : GEX是否解禁
  - iron_n_btc / iron_n_eth      : 铁律满足数
  - near_short_ready_btc/eth     : 近短信号是否就绪
  - has_position                 : 是否有实盘持仓
  - position_sym / position_dir  : 持仓标的/方向
  - double_resonance             : BTC+ETH双标共振状态
  - last_push_ts                 : 上次推送时间戳
  - last_push_sym / dir          : 上次推送方向
  - global_block                 : 全局拦截原因（非空=所有推送暂停）
  - ctx_ts                       : ctx写入时间戳

使用方式（各推送脚本）：
  from brahma_ctx_hub import get_ctx, update_ctx, should_push

接口：
  get_ctx()           → dict  读取当前感知上下文
  update_ctx(patch)   → None  原子更新ctx字段
  should_push(sym, direction, source) → (bool, str)  是否允许推送+原因
  refresh_ctx()       → None  从 state_btc/eth 重建完整ctx（state_refresh调用）
"""
import json, time, os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
CTX_FILE  = BASE / 'data' / 'brahma_ctx.json'
LOCK_FILE = BASE / 'data' / '.brahma_ctx.lock'

# ── 原子读写 ────────────────────────────────────────────────────────
def _atomic_read() -> dict:
    try:
        return json.loads(CTX_FILE.read_text(encoding='utf-8'))
    except Exception:
        return {}

def _atomic_write(obj: dict):
    import tempfile
    CTX_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(CTX_FILE.parent), suffix='.tmp')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, str(CTX_FILE))
    except Exception:
        try: os.unlink(tmp)
        except Exception: pass

# ── 公共接口 ─────────────────────────────────────────────────────────
def get_ctx() -> dict:
    """读取感知上下文，不存在返回空dict（安全降级）"""
    return _atomic_read()

def quick_refresh():
    """
    轻量实时刷新（<50ms）— 只更新高频变动字段：iron/gex/score/price/cf_action
    由 should_push / get_push_context 在推送前自动调用（代替依赖state_refresh周期）
    根治：ctx永远落后于state的根因 — ctx只在state_refresh(1h)时刷新
    """
    ctx = _atomic_read()
    if not ctx:
        return  # ctx不存在，等 refresh_ctx 完整初始化

    # 检查上次quick_refresh时间（≥1min才重新读state，防止每次push都读文件）
    last_qr = float(ctx.get('_quick_refresh_ts', 0) or 0)
    if time.time() - last_qr < 60:  # 60s内不重复
        return

    patch = {'_quick_refresh_ts': time.time()}
    try:
        import json as _j
        # 读 iron_rule_state（最新铁律）
        iron_f = BASE / 'data' / 'iron_rule_state.json'
        if iron_f.exists():
            iron = _j.loads(iron_f.read_text())
            for sym in ['btc', 'eth']:
                iron_d = iron.get(sym.upper(), {})
                if iron_d:
                    patch[f'iron_short_{sym}'] = int(iron_d.get('n', 0) or 0)

        # 读 state_btc/eth（最新score/gex/cf/price）
        for sym in ['btc', 'eth']:
            sf = BASE / 'data' / f'brahma_state_{sym}.json'
            if sf.exists():
                st = _j.loads(sf.read_text())
                score = float(st.get('score_final', 0) or st.get('score', 0) or 0)
                if score > 0:
                    patch[f'score_{sym}'] = score
                gex = float(st.get('gex_magnet_dist_pct', 0) or 0)
                patch[f'gex_ok_{sym}'] = gex >= 0.5
                patch[f'gex_dist_{sym}'] = gex
                cf = st.get('cf_action', '')
                if cf:
                    patch[f'cf_action_{sym}'] = cf
                px = float(st.get('price', 0) or 0)
                if px > 0:
                    patch[f'price_{sym}'] = px
                ns = float(st.get('near_short_entry_lo', 0) or 0)
                if ns > 0:
                    patch[f'near_short_lo_{sym}'] = ns
                    patch[f'near_short_ready_{sym}'] = bool(st.get('near_short_ready', False))

        # 重新计算双标共振
        cf_btc = patch.get('cf_action_btc', ctx.get('cf_action_btc', 'WAIT'))
        cf_eth = patch.get('cf_action_eth', ctx.get('cf_action_eth', 'WAIT'))
        score_btc = patch.get('score_btc', ctx.get('score_btc', 0))
        score_eth = patch.get('score_eth', ctx.get('score_eth', 0))
        if cf_btc == cf_eth and 'ENTER' in str(cf_btc):
            if score_btc >= 100 and score_eth >= 100:
                patch['double_resonance'] = 'STRONG'
            elif score_btc >= 80 and score_eth >= 80:
                patch['double_resonance'] = 'MODERATE'
            else:
                patch['double_resonance'] = 'WEAK'
        elif 'ENTER' in str(cf_btc) or 'ENTER' in str(cf_eth):
            patch['double_resonance'] = 'SPLIT'
        else:
            patch['double_resonance'] = 'NONE'
        patch['resonance_direction'] = 'SHORT' if 'SHORT' in str(cf_btc) else ('LONG' if 'LONG' in str(cf_btc) else 'WAIT')

        # [Fix 2026-11-21 苏摩111] 从nerve_bus同步全局意图到ctx
        # 让感知摘要也能展示「全局意图：SHORT [HIGH] 7min前」
        try:
            import sys as _sys_nb_qr; _sys_nb_qr.path.insert(0, str(BASE / 'brahma_brain'))
            from brahma_nerve_bus import read_intent as _ri_qr
            _ni = _ri_qr()
            if _ni.get('updated_at', 0) > 0:
                patch['intent_dir'] = _ni.get('direction', 'WAIT')
                patch['intent_conviction'] = _ni.get('conviction', 'LOW')
                patch['intent_logic'] = _ni.get('logic', '')[:60]
                patch['intent_age_min'] = round(_ni.get('age_min', 99), 1)
                # [Fix 2026-11-21 苏摩111] 同步达摩院裁决字段
                patch['intent_exec_state'] = _ni.get('exec_state', 'WAIT')
                patch['intent_ev_ok'] = bool(_ni.get('ev_ok', True))
                _ev_btc = _ni.get('ev_btc')
                _ev_eth = _ni.get('ev_eth')
                if _ev_btc is not None: patch['intent_ev_btc'] = float(_ev_btc)
                if _ev_eth is not None: patch['intent_ev_eth'] = float(_ev_eth)
                _entry_btc = _ni.get('entry_btc')
                _entry_eth = _ni.get('entry_eth')
                if _entry_btc: patch['intent_entry_btc'] = float(_entry_btc)
                if _entry_eth: patch['intent_entry_eth'] = float(_entry_eth)
        except Exception:
            pass

    except Exception:
        pass  # quick_refresh失败不阻塞推送

    ctx.update(patch)
    _atomic_write(ctx)

def update_ctx(patch: dict):
    """原子更新ctx字段（合并，不覆盖整体）"""
    ctx = _atomic_read()
    ctx.update(patch)
    ctx['ctx_ts'] = time.time()
    _atomic_write(ctx)

def refresh_ctx():
    """
    从 state_btc/eth + position_sl_state 重建完整感知上下文。
    由 brahma_state_refresh.py 在写入state后调用。
    """
    import json as _j
    ctx = _atomic_read()
    now = time.time()

    # ── BTC/ETH state ──
    for sym in ['btc', 'eth']:
        sf = BASE / 'data' / f'brahma_state_{sym}.json'
        try:
            st = _j.loads(sf.read_text())
            score = float(st.get('score_final', 0) or st.get('score', 0) or 0)
            regime = st.get('regime', 'CHOP_MID')
            cf = st.get('cf_action', 'WAIT')
            gex = float(st.get('gex_magnet_dist_pct', 0) or 0)
            iron_l = int(st.get('iron_long_count', 0) or 0)
            iron_s = int(st.get('iron_short_count', 0) or 0)
            ns_ready = bool(st.get('near_short_ready', False))
            ns_lo = float(st.get('near_short_entry_lo', 0) or 0)
            ns_sl = float(st.get('near_short_sl', 0) or 0)
            ns_rr = float(st.get('near_short_rr', 0) or 0)
            price = float(st.get('price', 0) or 0)
            rf = st.get('rf_signal', 'NEUTRAL')
            stk1h = float(st.get('stochrsi_k_1h', 50) or 50)
            ctx.update({
                f'score_{sym}': score,
                f'regime_{sym}': regime,
                f'cf_action_{sym}': cf,
                f'gex_ok_{sym}': gex >= 0.5,
                f'gex_dist_{sym}': gex,
                f'iron_long_{sym}': iron_l,
                f'iron_short_{sym}': iron_s,
                f'near_short_ready_{sym}': ns_ready,
                f'near_short_lo_{sym}': ns_lo,
                f'near_short_sl_{sym}': ns_sl,
                f'near_short_rr_{sym}': ns_rr,
                f'price_{sym}': price,
                f'rf_{sym}': rf,
                f'stk1h_{sym}': stk1h,
            })
        except Exception:
            pass

    # ── 持仓状态 ──
    pos_file = BASE / 'data' / 'position_sl_state.json'
    try:
        pos = _j.loads(pos_file.read_text())
        positions = [p for p in pos.values() if isinstance(p, dict) and float(p.get('size', 0) or 0) != 0]
        ctx['has_position'] = len(positions) > 0
        ctx['position_count'] = len(positions)
        ctx['position_syms'] = [p.get('symbol', '') for p in positions]
        ctx['position_dirs'] = [p.get('side', '') for p in positions]
    except Exception:
        ctx['has_position'] = False
        ctx['position_count'] = 0

    # ── 铁律实时补充（iron_rule_state比state_btc更新鲜）──
    iron_state_f = BASE / 'data' / 'iron_rule_state.json'
    try:
        iron_state = json.loads(iron_state_f.read_text()) if iron_state_f.exists() else {}
        for sym in ['btc','eth']:
            sym_up = sym.upper()
            iron_d = iron_state.get(sym_up, {})
            if iron_d:
                ctx[f'iron_short_{sym}'] = int(iron_d.get('n', ctx.get(f'iron_short_{sym}', 0)) or 0)
                ctx[f'iron_long_{sym}'] = 0  # 铁律只跟踪空方
    except Exception: pass

    # ── 双标共振检测 ──
    # 两标同方向 + 同级别 score ≥ 100 = 共振
    cf_btc = ctx.get('cf_action_btc', 'WAIT')
    cf_eth = ctx.get('cf_action_eth', 'WAIT')
    score_btc = float(ctx.get('score_btc', 0) or 0)
    score_eth = float(ctx.get('score_eth', 0) or 0)
    gex_btc = ctx.get('gex_ok_btc', False)
    gex_eth = ctx.get('gex_ok_eth', False)

    resonance = 'NONE'
    if cf_btc == cf_eth and 'ENTER' in cf_btc:
        if score_btc >= 100 and score_eth >= 100:
            resonance = 'STRONG'  # 双强共振
        elif score_btc >= 80 and score_eth >= 80:
            resonance = 'MODERATE'  # 双中共振
        else:
            resonance = 'WEAK'
    elif ('ENTER' in cf_btc) != ('ENTER' in cf_eth):
        resonance = 'SPLIT'  # 分裂信号

    ctx['double_resonance'] = resonance
    ctx['resonance_direction'] = 'SHORT' if 'SHORT' in cf_btc else ('LONG' if 'LONG' in cf_btc else 'WAIT')

    # ── 全局拦截条件 ──
    block_reason = ''
    if ctx.get('has_position') and ctx.get('position_count', 0) >= 2:
        block_reason = f'持仓已满({ctx["position_count"]}笔)'
    # GEX双封禁时降低推送优先级（不完全拦截，但附加警示）
    ctx['gex_double_block'] = not gex_btc and not gex_eth
    ctx['global_block'] = block_reason
    ctx['ctx_ts'] = now
    ctx['ctx_age_min'] = 0  # 刚刷新

    _atomic_write(ctx)
    print(f'[brahma_ctx] 感知中枢刷新: BTC={cf_btc}({score_btc:.0f}) ETH={cf_eth}({score_eth:.0f}) 共振={resonance} 持仓={ctx.get("has_position")} GEX_BTC={gex_btc} GEX_ETH={gex_eth}')

def should_push(sym: str, direction: str, source: str) -> tuple:
    quick_refresh()  # 推送前实时刷新ctx（60s内幂等）
    """
    全局感知判断：是否允许该任务推送。
    返回 (allow: bool, reason: str)

    规则（按优先级）：
    1. 全局拦截(持仓满) → 拦截
    2. 方向与当前cf_action反向 → 警示
    3. GEX封禁时推送 → 附加封禁警示
    4. 双标共振时优先推送 → 提升
    5. 否则允许
    """
    ctx = get_ctx()
    if not ctx:
        return True, 'ctx不可用，安全放行'  # 安全降级

    # ctx新鲜度检查（>30min = 过期，降级放行）
    ctx_age = (time.time() - float(ctx.get('ctx_ts', 0) or 0)) / 60
    if ctx_age > 30:
        return True, f'ctx过期{ctx_age:.0f}min，安全放行'

    # 1. 全局拦截
    block = ctx.get('global_block', '')
    if block:
        return False, f'全局拦截: {block}'

    sym_key = sym.upper().replace('USDT', '').lower()

    # 2. GEX封禁检查
    gex_ok = ctx.get(f'gex_ok_{sym_key}', True)
    gex_note = '' if gex_ok else f' ⚠️GEX封禁{ctx.get(f"gex_dist_{sym_key}",0):.2f}%'

    # 3. 方向一致性
    cf = ctx.get(f'cf_action_{sym_key}', 'WAIT')
    if direction and direction.upper() == 'LONG' and 'SHORT' in cf:
        return False, f'{sym} cf_action={cf}，拒绝LONG方向推送'
    if direction and direction.upper() == 'SHORT' and 'LONG' in cf:
        return False, f'{sym} cf_action={cf}，拒绝SHORT方向推送'

    # 4. 允许，附加上下文注释
    score = ctx.get(f'score_{sym_key}', 0)
    resonance = ctx.get('double_resonance', 'NONE')
    res_note = f' 双标共振={resonance}' if resonance != 'NONE' else ''
    return True, f'允许 score={score:.0f} gex_ok={gex_ok}{gex_note}{res_note}'

def get_push_context(sym: str) -> str:
    quick_refresh()  # 推送前实时刷新ctx
    """
    返回一行给推送消息附加的感知上下文摘要。
    供各推送脚本在推送末尾附加，让苏摩看到全局状态。
    """
    ctx = get_ctx()
    if not ctx:
        return ''

    ctx_age = (time.time() - float(ctx.get('ctx_ts', 0) or 0)) / 60
    if ctx_age > 30:
        return ''

    sym_key = sym.upper().replace('USDT', '').lower()
    score = ctx.get(f'score_{sym_key}', 0)
    gex_ok = ctx.get(f'gex_ok_{sym_key}', True)
    cf = ctx.get(f'cf_action_{sym_key}', 'WAIT')
    iron_s = ctx.get(f'iron_short_{sym_key}', 0)
    ns_ready = ctx.get(f'near_short_ready_{sym_key}', False)
    resonance = ctx.get('double_resonance', 'NONE')
    has_pos = ctx.get('has_position', False)

    parts = [f'score={score:.0f}', f'cf={cf}',
             f'GEX{"✅" if gex_ok else "⚠️"}',
             f'铁律参考{iron_s}/4']
    if resonance not in ('NONE', 'SPLIT'):
        parts.append(f'双标{resonance}共振')
    if has_pos:
        parts.append(f'持仓中')
    if ns_ready and gex_ok:
        ns_lo = ctx.get(f'near_short_lo_{sym_key}', 0)
        parts.append(f'入场区${ns_lo:,.0f}就绪')

    summary = '📊 梵天感知: ' + ' | '.join(parts)
    # [Fix 2026-11-21 苏摩111] 附加全局意图 + EV裁决 + 执行状态
    intent_dir = ctx.get('intent_dir', '')
    intent_conv = ctx.get('intent_conviction', '')
    intent_age = float(ctx.get('intent_age_min', 99) or 99)
    if intent_dir and intent_dir != 'WAIT' and intent_age < 120:
        summary += f' | 全局意图:{intent_dir}[{intent_conv}]'
        # EV裁决状态
        exec_state = ctx.get('intent_exec_state', '')
        ev_ok = ctx.get('intent_ev_ok', True)
        ev_btc = ctx.get('intent_ev_btc')
        ev_eth = ctx.get('intent_ev_eth')
        if exec_state == 'WAIT_GEX':
            summary += ' EV❌ 等GEX解禁'
        elif exec_state == 'WAIT_EV':
            summary += ' EV❌ 等EV转正'
        elif exec_state == 'ENTER' and ev_ok:
            summary += ' EV✅'
        # 附加入场位
        entry_sym = sym.upper().replace('USDT','')
        # [Fix 2026-11-30 苏摩111] 挂单显示条件：
        # SHORT挂单必须 > 现价（挂单在上方等反弹），否则是过期/失效信号不显示
        # exec_state=WAIT也不显示（无有效执行状态）
        _exec_st = ctx.get('intent_exec_state','')
        if entry_sym == 'BTC' and ctx.get('intent_entry_btc') and _exec_st not in ('','WAIT'):
            _eb = float(ctx['intent_entry_btc'])
            # 实时校验：SHORT挂单需在现价上方1%以内才有效
            try:
                import requests as _rqe
                _px_e = float(_rqe.get('https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT',timeout=2).json()['price'])
                if _exec_st == 'WAIT_GEX' and _eb >= _px_e * 0.99:
                    summary += f' 挂单\${_eb:,.0f}'
            except Exception:
                if _eb > 0: summary += f' 挂单\${_eb:,.0f}'
        elif entry_sym == 'ETH' and ctx.get('intent_entry_eth') and _exec_st not in ('','WAIT'):
            _ee = float(ctx['intent_entry_eth'])
            try:
                import requests as _rqe2
                _px_e2 = float(_rqe2.get('https://fapi.binance.com/fapi/v1/ticker/price?symbol=ETHUSDT',timeout=2).json()['price'])
                if _exec_st == 'WAIT_GEX' and _ee >= _px_e2 * 0.99:
                    summary += f' 挂单\${_ee:,.0f}'
            except Exception:
                if _ee > 0: summary += f' 挂单\${_ee:,.0f}'
    # [时效警示 2026-11-27 苏摩111] 附加过期数据警示，让苏摩一眼看出哪些数据过期
    try:
        import time as _tt27, os as _ot27
        _now27 = _tt27.time()
        _warns27 = []
        _base27 = __import__('pathlib').Path(__file__).parent.parent
        # liq_heatmap 时效检查
        _sym27 = sym.upper().replace('USDT','').lower()
        _liq_f27 = _base27 / 'data' / f'liq_heatmap_{_sym27}usdt.json'
        if _liq_f27.exists():
            _liq_age27 = (_now27 - _ot27.path.getmtime(str(_liq_f27))) / 60
            if _liq_age27 > 180:
                _warns27.append(f'⏰清算图{_liq_age27:.0f}m')
        # state_refresh 时效检查
        _st_f27 = _base27 / 'data' / f'brahma_state_{_sym27}.json'
        if _st_f27.exists():
            import json as _jt27
            _st27c = _jt27.loads(_st_f27.read_text())
            _sr_ts27 = float(_st27c.get('_state_refresh_ts', 0) or 0)
            if _sr_ts27 > 0:
                _sr_age27 = (_now27 - _sr_ts27) / 60
                if _sr_age27 > 75:
                    _warns27.append(f'⏰刷新{_sr_age27:.0f}m')
        if _warns27:
            summary += ' | ' + ' '.join(_warns27)
    except Exception: pass
    return summary


if __name__ == '__main__':
    # 直接运行 = 刷新ctx
    refresh_ctx()
    ctx = get_ctx()
    print(f'\n当前感知中枢:')
    for k, v in ctx.items():
        if 'ts' not in k and 'age' not in k:
            print(f'  {k}: {v}')
