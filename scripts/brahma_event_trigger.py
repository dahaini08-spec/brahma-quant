#!/usr/bin/env python3
"""
brahma_event_trigger.py — 梵天事件驱动触发器
[设计院封印 2026-11-19 苏摩111] 替代高频轮询，只在关键维度变化时推送

核心思想: 对比当前state与上次state的5个关键维度
         任何一个超过阈值 → 触发深度分析 + VIP推送
         无变化 → HEARTBEAT_OK 静默

5个触发维度:
  T1: 价格突破挂单区（±0.3%以内）
  T2: GEX封禁状态变化（封禁↔解禁）
  T3: MACD 1H hist 正负转向
  T4: StochRSI 1H 越过关键阈值（20/60/80）
  T5: LSR散户 越过极端阈值（>3.5 or <1.2）
"""
import json, time, sys, os, requests
from pathlib import Path

WORKDIR = Path(__file__).parent.parent
STATE_FILE = {
    'BTC': WORKDIR / 'data/brahma_state_btc.json',
    'ETH': WORKDIR / 'data/brahma_state_eth.json',
}
PREV_FILE = WORKDIR / 'data/event_trigger_prev.json'

def fapi(url):
    return requests.get(url, timeout=4).json()

def load_prev():
    if PREV_FILE.exists():
        try: return json.loads(PREV_FILE.read_text())
        except: pass
    return {}

def save_prev(d):
    PREV_FILE.write_text(json.dumps(d, ensure_ascii=False))

def get_live(sym):
    px = float(fapi(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
    tk = fapi(f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={sym}USDT&period=5m&limit=3')
    tk_avg = sum(float(t['buySellRatio']) for t in tk) / len(tk)
    lsr = float(fapi(f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=1')[0]['longShortRatio'])
    # MACD hist 1H 实时计算
    k1h = fapi(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=50')
    c = [float(x[4]) for x in k1h]
    ef=[c[0]]; kf=2/13
    for v in c[1:]: ef.append(v*kf+ef[-1]*(1-kf))
    es=[c[0]]; ks=2/27
    for v in c[1:]: es.append(v*ks+es[-1]*(1-ks))
    ml=[ef[i]-es[i] for i in range(len(c))]
    ms=[ml[0]]; ks2=2/10
    for v in ml[1:]: ms.append(v*ks2+ms[-1]*(1-ks2))
    macd_hist = round(ml[-1]-ms[-1], 1)
    return {'px': px, 'tk_avg': round(tk_avg,3), 'lsr': lsr, 'macd_hist_1h': macd_hist}

def check_triggers(sym, live, state, prev):
    triggers = []
    ns_lo   = float(state.get('near_short_entry_lo',0) or 0)
    ns_hi   = float(state.get('near_short_entry_hi',0) or ns_lo*1.003)
    gex_now = float(state.get('gex_magnet_dist_pct',0) or 0)
    stk_now = float(state.get('stochrsi_k_1h',50) or 50)
    px = live['px']
    macd_now = live['macd_hist_1h']
    lsr_now  = live['lsr']

    prev_sym = prev.get(sym, {})
    gex_prev  = prev_sym.get('gex_dist', gex_now)
    stk_prev  = prev_sym.get('stk', stk_now)
    macd_prev = prev_sym.get('macd_hist', macd_now)

    # T1: 价格进入挂单区（±0.5%）
    if ns_lo > 0:
        dist_to_entry = (px - ns_lo) / ns_lo * 100
        if -0.5 <= dist_to_entry <= 1.0:
            triggers.append(f"T1 价格接近挂单区 ${ns_lo:,.0f}（距离{dist_to_entry:+.1f}%）")

    # T2: GEX封禁状态切换
    was_blocked = gex_prev < 0.5
    now_blocked = gex_now < 0.5
    if was_blocked != now_blocked:
        status = "解禁✅" if not now_blocked else "封禁⛔"
        triggers.append(f"T2 GEX{status} dist {gex_prev:.3f}%→{gex_now:.3f}%")

    # T3: MACD 1H hist 正负转向
    if (macd_prev > 0) != (macd_now > 0) and abs(macd_now) > 20:
        direction = "金叉📈" if macd_now > 0 else "死叉📉"
        triggers.append(f"T3 MACD 1H {direction} hist {macd_prev:+.0f}→{macd_now:+.0f}")

    # T4: StochRSI 1H 越过关键阈值
    thresholds = [20, 60, 80]
    for th in thresholds:
        crossed = (stk_prev < th <= stk_now) or (stk_prev >= th > stk_now)
        if crossed:
            dir_str = "↑突破" if stk_now >= th else "↓跌破"
            triggers.append(f"T4 StochRSI 1H {dir_str}{th} ({stk_prev:.0f}→{stk_now:.0f})")

    # T5: LSR 极端值变化
    lsr_prev = prev_sym.get('lsr', lsr_now)
    if lsr_now > 3.5 and lsr_prev <= 3.5:
        triggers.append(f"T5 LSR散户极端拥挤 {lsr_prev:.2f}→{lsr_now:.2f} 🚨")
    if lsr_now < 1.2 and lsr_prev >= 1.2:
        triggers.append(f"T5 LSR散户极端做空 {lsr_prev:.2f}→{lsr_now:.2f} 🚨")

    return triggers

def main():
    prev = load_prev()
    all_triggers = {}
    new_prev = {}
    summary_lines = []

    for sym in ['BTC', 'ETH']:
        try:
            state = json.loads(STATE_FILE[sym].read_text())
            live  = get_live(sym)
            triggers = check_triggers(sym, live, state, prev)
            all_triggers[sym] = triggers

            # 更新 prev 状态
            new_prev[sym] = {
                'gex_dist':  float(state.get('gex_magnet_dist_pct',0) or 0),
                'stk':       float(state.get('stochrsi_k_1h',50) or 50),
                'macd_hist': live['macd_hist_1h'],
                'lsr':       live['lsr'],
                'px':        live['px'],
                'ts':        time.time(),
            }

            px = live['px']
            if triggers:
                summary_lines.append(f"{sym} ${px:,.0f}: {' | '.join(triggers)}")
            else:
                summary_lines.append(f"{sym} ${px:,.0f}: 无变化")

        except Exception as e:
            summary_lines.append(f"{sym}: 获取失败 {e}")

    save_prev(new_prev)

    # 判断是否需要推送
    triggered = [(sym, trigs) for sym, trigs in all_triggers.items() if trigs]

    if not triggered:
        print("HEARTBEAT_OK")
        return

    # 有触发 → 输出完整告警
    print(f"\n{'━'*50}")
    print(f"🚨 梵天事件触发器  {time.strftime('%H:%M UTC', time.gmtime())}")
    print(f"{'━'*50}")
    for sym, trigs in triggered:
        state = json.loads(STATE_FILE[sym].read_text())
        live_px = new_prev[sym]['px']
        print(f"\n【{sym} ${live_px:,.2f}】")
        for t in trigs:
            print(f"  🔔 {t}")
        # 附带当前策略状态
        ns_lo = float(state.get('near_short_entry_lo',0) or 0)
        ns_sl = float(state.get('near_short_sl',0) or 0)
        ns_rr = float(state.get('near_short_rr',0) or 0)
        gex   = float(state.get('gex_magnet_dist_pct',0) or 0)
        rf    = state.get('rf_signal','?')
        score = state.get('score_final','?')
        print(f"  策略状态: near_short=${ns_lo:,.0f} sl=${ns_sl:,.0f} rr={ns_rr}")
        print(f"  系统状态: GEX dist={gex:.3f}% RF={rf} score={score}")
    print(f"\n{'━'*50}")
    print("→ 建议: 运行梵天主链分析确认最新信号")

if __name__ == '__main__':
    main()
