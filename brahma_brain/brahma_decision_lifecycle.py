# 决策生命周期 D-10 状态机 [2026-11-16 苏摩111]
import time

def _get_score(state):
    for d in [state, state.get('bs', {})]:
        if not isinstance(d, dict): continue
        for k in ('score_final', 'score', 'confluence_score'):
            v = d.get(k)
            if v is not None:
                try: return float(v)
                except: pass
    return 0.0

def _get_direction(state):
    # 优先 trader_brain（测试注入的方向）
    tb = state.get('trader_brain', {})
    if isinstance(tb, dict):
        v = str(tb.get('direction','') or '')
        if v in ('LONG','SHORT'): return v
    for d in [state, state.get('bs', {})]:
        if not isinstance(d, dict): continue
        for k in ('direction','signal_dir','analyze_signal_dir','last_signal_dir'):
            v = str(d.get(k,'') or '')
            if v in ('LONG','SHORT'): return v
    return ''

def _get_entry(state):
    """优先 trader_brain 的 entry，再读 bs"""
    tb = state.get('trader_brain', {})
    if isinstance(tb, dict) and tb.get('entry_lo') and tb.get('entry_hi'):
        return float(tb['entry_lo']), float(tb['entry_hi'])
    bs = state.get('bs', state)
    if not isinstance(bs, dict): bs = state
    lo = float(bs.get('entry_lo', 0) or 0)
    hi = float(bs.get('entry_hi', 0) or 0)
    return lo, hi

def d1_thesis(state, symbol='', **kw):
    score = _get_score(state)
    direction = _get_direction(state)
    bs = state.get('bs', state)
    regime = str((bs if isinstance(bs,dict) else state).get('regime','CHOP_MID') or 'CHOP_MID')
    entry_lo, entry_hi = _get_entry(state)
    if score >= 110 and direction in ('LONG', 'SHORT') and entry_hi > 0:
        sl = float((bs if isinstance(bs,dict) else state).get('sl', entry_hi*1.02) or entry_hi*1.02)
        # invalidation: SHORT=entry_hi上方1.5% / LONG=entry_lo下方1.5%
        if direction == 'SHORT':
            invalidation = entry_hi * 1.015
        else:
            invalidation = entry_lo * 0.985
        return {
            'none': False, 'strength': 'STRONG' if score >= 140 else 'MODERATE',
            'score': score, 'direction': direction, 'regime': regime,
            'entry_lo': entry_lo, 'entry_hi': entry_hi, 'sl': sl,
            'invalidation': invalidation,
        }
    return {'none': True, 'score': score, 'strength': 'NONE', 'direction': direction}

def d2_counter_evidence(state, thesis, symbol='', **kw):
    counters = []
    bs = state.get('bs', state)
    if not isinstance(bs, dict): bs = state
    oi_sig = str(bs.get('oi_signal','') or '')
    direction = thesis.get('direction','SHORT')
    if direction == 'SHORT' and oi_sig in ('LONG_BUILD','SHORT_SQUEEZE'):
        counters.append('OI做多建仓=反证')
    if direction == 'LONG' and oi_sig in ('SHORT_BUILD',):
        counters.append('OI做空建仓=反证')
    return {'counter_count': len(counters), 'signals': counters}

def counter_score(evidence, **kw):
    return int(evidence.get('counter_count', 0))

def build_package(symbol, state, **kw):
    thesis = d1_thesis(state, symbol=symbol)
    if thesis.get('none'):
        return None
    evidence = d2_counter_evidence(state, thesis, symbol=symbol)
    if counter_score(evidence) >= 3:
        return None
    return {
        'thesis': thesis, 'counter': evidence,
        'package_id': f'{symbol}_{int(time.time())}',
        'created_at': time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime()),
        'state': 'WAIT_TRACKING', 'wired': False, 'symbol': symbol,
    }

def d3_clock(pkg, current_price, **kw):
    if not isinstance(pkg, dict):
        return pkg, {'transition': None}
    state = pkg.get('state', 'WAIT_TRACKING')
    thesis = pkg.get('thesis', {})
    entry_lo    = float(thesis.get('entry_lo', 0) or 0)
    entry_hi    = float(thesis.get('entry_hi', 0) or 0)
    invalidation = float(thesis.get('invalidation', 0) or 0)
    direction   = thesis.get('direction', 'SHORT')

    new_state, transition = state, None

    # INVALIDATED 检测（最高优先级，只在ARMED/TRIGGERED后才激活）
    if state in ('ARMED', 'TRIGGERED'):
        if direction == 'SHORT' and invalidation > 0 and current_price > invalidation:
            new_state, transition = 'INVALIDATED', 'INVALIDATED'
        elif direction == 'LONG' and invalidation > 0 and current_price < invalidation:
            new_state, transition = 'INVALIDATED', 'INVALIDATED'

    if transition is None:
        # TRIGGERED: ARMED状态下价格进入入场区
        if state == 'ARMED' and entry_lo > 0 and entry_hi > 0:
            if direction == 'SHORT' and entry_lo <= current_price <= entry_hi:
                new_state, transition = 'TRIGGERED', 'TRIGGERED'
            elif direction == 'LONG' and entry_lo <= current_price <= entry_hi:
                new_state, transition = 'TRIGGERED', 'TRIGGERED'
        # ARMED: WAIT_TRACKING下价格接近入场区（距离≤1%）
        elif state == 'WAIT_TRACKING' and entry_hi > 0:
            dist = abs(current_price - entry_hi) / entry_hi if entry_hi else 1
            if dist <= 0.01:
                new_state, transition = 'ARMED', 'ARMED'

    pkg = dict(pkg)
    pkg['state'] = new_state
    return pkg, {'transition': transition, 'from': state, 'to': new_state, 'price': current_price}
