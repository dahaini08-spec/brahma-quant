#!/usr/bin/env python3
import sys as _sdc, os as _sdc_os; _sdc_os.isatty(0) or (print('[DECOMMISSIONED] brahma_event_trigger 已停用，梵天V5唯一路径生效，退出'), _sdc.exit(0))
"""
brahma_event_trigger.py v2.0
[设计院封印 2026-11-19 苏摩111]

核心原则：同一事件只推一次，不重复打扰苏摩。

触发规则（5维度 × 状态去重）:
  T1: 价格首次进入挂单区（穿越，不是"附近"）
  T2: GEX 封禁↔解禁 状态切换（1次/切换）
  T3: MACD 1H hist 正负换向（金叉/死叉，1次/次）
  T4: StochRSI 1H 越过20/60/80（穿越，不是停留）
  T5: LSR 散户越过极端阈值（>3.5 or <1.2）

冷却期:
  T1: 60min（进入挂单区后60min不再重复推）
  T2: 30min（GEX状态切换后30min不再重复）
  T3: 90min（MACD换向后90min不再重复）
  T4: 45min（StochRSI穿越后45min不再重复）
  T5: 60min（LSR极端后60min不再重复）

状态文件: data/event_trigger_state.json
"""
import json, time, sys, requests
from pathlib import Path

WORKDIR   = Path(__file__).parent.parent
STATE_BTC = WORKDIR / 'data/brahma_state_btc.json'
STATE_ETH = WORKDIR / 'data/brahma_state_eth.json'
TRIG_STATE= WORKDIR / 'data/event_trigger_state.json'

COOLDOWN = {'T1': 3600, 'T2': 1800, 'T3': 5400, 'T4': 2700, 'T5': 3600}

def fapi(url):
    return requests.get(url, timeout=4).json()

def load_tstate():
    if TRIG_STATE.exists():
        try: return json.loads(TRIG_STATE.read_text())
        except: pass
    return {}

def save_tstate(d):
    TRIG_STATE.write_text(json.dumps(d, ensure_ascii=False, indent=2))

def get_live(sym):
    px = float(fapi(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
    lsr_r = fapi(f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=1')
    lsr = float(lsr_r[0]['longShortRatio'])
    # MACD 1H 实时
    k1h = fapi(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=60')
    c = [float(x[4]) for x in k1h]
    ef=[c[0]]; kf=2/13
    for v in c[1:]: ef.append(v*kf+ef[-1]*(1-kf))
    es=[c[0]]; ks=2/27
    for v in c[1:]: es.append(v*ks+es[-1]*(1-ks))
    ml=[ef[i]-es[i] for i in range(len(c))]
    ms=[ml[0]]; ks2=2/10
    for v in ml[1:]: ms.append(v*ks2+ms[-1]*(1-ks2))
    macd_hist = round(ml[-1]-ms[-1], 1)
    return {'px': px, 'lsr': lsr, 'macd_hist_1h': macd_hist}

def cooldown_ok(tstate, sym, tkey):
    """检查冷却期：上次推送该事件是否超过冷却时间"""
    last_ts = tstate.get(f'{sym}_{tkey}_last', 0)
    cd = COOLDOWN.get(tkey, 3600)
    return (time.time() - last_ts) > cd

def mark_fired(tstate, sym, tkey):
    tstate[f'{sym}_{tkey}_last'] = time.time()

def check_triggers(sym, live, state, tstate):
    """
    返回: list of (tkey, message) 需要推送的事件
    只返回"第一次发生"且冷却期已过的事件
    """
    fired = []
    now = time.time()

    px       = live['px']
    lsr_now  = live['lsr']
    macd_now = live['macd_hist_1h']

    ns_lo    = float(state.get('near_short_entry_lo', 0) or 0)
    ns_hi    = float(state.get('near_short_entry_hi', 0) or (ns_lo * 1.002 if ns_lo else 0))
    gex_now  = float(state.get('gex_magnet_dist_pct', 0) or 0)
    stk_now  = float(state.get('stochrsi_k_1h', 50) or 50)
    score    = state.get('score_final', 0)
    rf       = state.get('rf_signal', '?')

    # ── 读取上一次的状态快照 ──
    prev = tstate.get(f'{sym}_snapshot', {})
    gex_prev  = prev.get('gex_dist', gex_now)
    stk_prev  = prev.get('stk', stk_now)
    macd_prev = prev.get('macd_hist', macd_now)
    lsr_prev  = prev.get('lsr', lsr_now)
    px_prev   = prev.get('px', px)

    # ━━ T1: 价格首次进入挂单区 ━━
    # 条件：之前在区间外，现在进入区间内（穿越，不是停留）
    if ns_lo > 0:
        was_outside = px_prev < ns_lo or px_prev > ns_hi
        now_inside  = ns_lo <= px <= ns_hi
        if was_outside and now_inside and cooldown_ok(tstate, sym, 'T1'):
            fired.append(('T1', f"🎯 价格进入挂单区！${ns_lo:,.0f}~${ns_hi:,.0f} 当前=${px:,.2f}"))

    # ━━ T2: GEX 封禁状态切换 ━━
    was_blocked = gex_prev < 0.5
    now_blocked = gex_now  < 0.5
    if was_blocked != now_blocked and cooldown_ok(tstate, sym, 'T2'):
        if not now_blocked:
            fired.append(('T2', f"✅ GEX封禁解除！dist {gex_prev:.3f}%→{gex_now:.3f}% 可以入场"))
        else:
            fired.append(('T2', f"⛔ GEX重新封禁 dist {gex_prev:.3f}%→{gex_now:.3f}% 暂停入场"))

    # ━━ T3: MACD 1H hist 正负换向 ━━
    # 只在真正换向时触发（|hist|>30 防假信号）
    if macd_prev != 0 and macd_now != 0:
        sign_changed = (macd_prev > 0) != (macd_now > 0)
        if sign_changed and abs(macd_now) > 30 and cooldown_ok(tstate, sym, 'T3'):
            label = "金叉📈" if macd_now > 0 else "死叉📉"
            fired.append(('T3', f"MACD 1H {label} hist {macd_prev:+.0f}→{macd_now:+.0f}"))

    # ━━ T4: StochRSI 1H 穿越关键阈值 ━━
    # 只在真正穿越时触发（前一次在阈值另一侧）
    for th in [20, 60, 80]:
        crossed_up   = stk_prev < th and stk_now >= th
        crossed_down = stk_prev >= th and stk_now < th
        if (crossed_up or crossed_down) and cooldown_ok(tstate, sym, 'T4'):
            dir_s = f"↑突破{th}" if crossed_up else f"↓跌破{th}"
            fired.append(('T4', f"StochRSI 1H {dir_s} ({stk_prev:.0f}→{stk_now:.0f})"))
            break  # 同一次只报一个阈值

    # ━━ T5: LSR 散户极端值切换 ━━
    if lsr_prev <= 3.5 and lsr_now > 3.5 and cooldown_ok(tstate, sym, 'T5'):
        fired.append(('T5', f"🚨 散户极度拥挤 LSR={lsr_now:.2f} 猎杀信号"))
    if lsr_prev >= 1.2 and lsr_now < 1.2 and cooldown_ok(tstate, sym, 'T5'):
        fired.append(('T5', f"🚨 散户极度做空 LSR={lsr_now:.2f} 轧空风险"))

    return fired

def build_vip_line(sym, state, live):
    """构建一行精简VIP策略"""
    px   = live['px']
    ns_lo = float(state.get('near_short_entry_lo', 0) or 0)
    ns_hi = float(state.get('near_short_entry_hi', 0) or 0)
    sl    = float(state.get('near_short_sl', 0) or state.get('sl', 0) or 0)
    rr    = float(state.get('near_short_rr', 0) or state.get('rr', 0) or 0)
    gex   = float(state.get('gex_magnet_dist_pct', 0) or 0)
    rf    = state.get('rf_signal', '?')
    score = state.get('score_final', 0)
    ns_ready = state.get('near_short_ready', False)
    dist  = (ns_lo - px) / px * 100 if ns_lo > 0 else 0

    gex_s = "GEX⚠️" if gex < 0.5 else f"GEX✅{gex:.2f}%"
    # [P2 BugFix 2026-11-20 苏摩111] GEX封禁时禁止READY标记
    # 根因：ns_ready只看条件分，不看 GEX 封禁状态 → GEX封禁时仍可能标READY
    # 修复：READY必须同时满足 GEX解禁(dist≥0.5%)
    _effective_ready = ns_ready and gex >= 0.5
    ready_s = "⚡READY" if _effective_ready else f"等待{dist:+.1f}%"
    if ns_lo > 0:
        return f"{sym} ${px:,.0f} | 空单区${ns_lo:,.0f}~${ns_hi:,.0f} SL${sl:,.0f} RR{rr:.1f} | {gex_s} RF={rf} score={score:.0f} | {ready_s}"
    else:
        return f"{sym} ${px:,.0f} | 无信号 | {gex_s} RF={rf} score={score:.0f}"

def main():
    tstate = load_tstate()
    now_ts = time.time()
    NOW    = time.strftime('%H:%M UTC', time.gmtime())

    all_fired   = {}   # {sym: [(tkey, msg), ...]}
    new_snapshots = {}

    for sym, sf in [('BTC', STATE_BTC), ('ETH', STATE_ETH)]:
        try:
            state = json.loads(sf.read_text())
            live  = get_live(sym)
            fired = check_triggers(sym, live, state, tstate)
            all_fired[sym] = (fired, state, live)

            # 更新快照
            new_snapshots[sym] = {
                'gex_dist':  float(state.get('gex_magnet_dist_pct', 0) or 0),
                'stk':       float(state.get('stochrsi_k_1h', 50) or 50),
                'macd_hist': live['macd_hist_1h'],
                'lsr':       live['lsr'],
                'px':        live['px'],
                'ts':        now_ts,
            }
            # 标记已触发的事件（写入冷却时间戳）
            for tkey, _ in fired:
                mark_fired(tstate, sym, tkey)

        except Exception as e:
            all_fired[sym] = ([], {}, {'px': 0})

    # 更新状态快照
    for sym, snap in new_snapshots.items():
        tstate[f'{sym}_snapshot'] = snap
    save_tstate(tstate)

    # ── 判断是否有需要推送的事件 ──
    has_event = any(fires for fires, _, _ in all_fired.values())

    if not has_event:
        print("HEARTBEAT_OK")
        return

    # ── 构建推送内容 ──
    lines = [f"{'━'*52}", f"⚡ 梵天信号  {NOW}", f"{'━'*52}"]

    for sym in ['BTC', 'ETH']:
        fires, state, live = all_fired[sym]
        if not fires:
            continue
        px = live.get('px', 0)
        lines.append(f"\n【{sym} ${px:,.2f}】")
        for _, msg in fires:
            lines.append(f"  🔔 {msg}")
        # 精简策略状态（1行）
        lines.append(f"  → {build_vip_line(sym, state, live)}")

    lines.append(f"\n{'━'*52}")
    print('\n'.join(lines))

if __name__ == '__main__':
    main()
