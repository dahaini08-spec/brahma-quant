#!/usr/bin/env python3
"""
brahma_ctx_narrator.py — 梵天感知叙事层
[设计院封印 2026-11-21 苏摩111]

职责：
  1. 读取 brahma_ctx.json + brahma_state_btc/eth + aa
  2. 生成统一感知叙事（action_intent / risk_summary / push_narrative）
  3. 写入 data/brahma_ctx_full.json — 所有cron统一读此文件

解决问题：
  × 推送互不感知（每条cron各自为政）
  × 推送缺乏策略意图（苏摩看到数字不知道怎么操作）
  × 推送缺乏全局风险汇总（达摩/GEX/RSI联合评级）

用法：
  python3 scripts/brahma_ctx_narrator.py
  → 写入 data/brahma_ctx_full.json
  → 所有cron读取此文件获得完整感知
"""
import json, time
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'

def gf(d, *keys, default=None):
    for k in keys:
        v = d.get(k)
        if v not in (None, '', 0, 0.0, 'None'): return v
    return default

def load(p): return json.loads(p.read_text()) if p.exists() else {}

def build_ctx_full() -> dict:
    ctx   = load(DATA / 'brahma_ctx.json')
    # [刀B 2026-12-22] 改走SSOT
    import sys as _sn; _sn.path.insert(0, str(BASE/'scripts'))
    from brahma_vip_ssot import read_ssot as _rs_nar
    btc = _rs_nar('BTC')
    eth = _rs_nar('ETH')
    aa    = load(DATA / 'auto_analysis_latest.json')
    plog  = load(DATA / 'push_history.json')  # 推送历史（本文件自写）

    aa_age = (time.time() - float(aa.get('ts', 0))) / 3600
    NOW    = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())

    # ══ 1. 价格层 ══
    btc_px = float(gf(btc, 'price', default=0) or 0)
    eth_px = float(gf(eth, 'price', default=0) or 0)

    # ══ 2. 信号层 ══
    btc_cf    = gf(btc, 'cf_action', default='WAIT')
    eth_cf    = gf(eth, 'cf_action', default='WAIT')
    btc_s11   = gf(btc, 'step11_verdict', default='WAIT')
    eth_s11   = gf(eth, 'step11_verdict', default='WAIT')
    btc_score = float(gf(btc, 'score_final', default=0) or 0)
    eth_score = float(gf(eth, 'score_final', default=0) or 0)
    btc_gex   = float(gf(btc, 'gex_magnet_dist_pct', default=0) or 0)
    eth_gex   = float(gf(eth, 'gex_magnet_dist_pct', default=0) or 0)
    btc_rsi1d = float(gf(btc, 'rsi_1d', default=50) or 50)
    eth_rsi1d = float(gf(eth, 'rsi_1d', default=50) or 50)
    btc_mh1   = float(gf(btc, 'macd_hist_1h', default=0) or 0)
    eth_mh1   = float(gf(eth, 'macd_hist_1h', default=0) or 0)
    btc_ready = btc.get('near_short_ready', False)
    eth_ready = eth.get('near_short_ready', False)
    btc_ns_lo = float(gf(btc, 'near_short_entry_lo', 'entry_lo', default=0) or 0)
    eth_ns_lo = float(gf(eth, 'near_short_entry_lo', 'entry_lo', default=0) or 0)
    btc_ns_sl = float(gf(btc, 'near_short_sl', 'sl', default=0) or 0)
    eth_ns_sl = float(gf(eth, 'near_short_sl', 'sl', default=0) or 0)
    btc_ns_rr = float(gf(btc, 'near_short_rr', 'rr', default=0) or 0)
    eth_ns_rr = float(gf(eth, 'near_short_rr', 'rr', default=0) or 0)
    btc_nodes = (btc.get('dharma_nodes', {}) or {}).get('nodes_pass', 0)
    eth_nodes = (eth.get('dharma_nodes', {}) or {}).get('nodes_pass', 0)

    # ══ 3. 风险等级 ══
    def risk_level(gex, rsi1d, nodes, score):
        risks = []
        if rsi1d < 15:   risks.append('RSI极端超卖')
        if gex < 0.5:    risks.append('GEX封禁')
        if nodes < 4:    risks.append(f'达摩院{nodes}/8')
        if score < 100:  risks.append(f'score{score:.0f}不足')
        if len(risks) >= 3: return 'HIGH', risks
        if len(risks) >= 1: return 'MED',  risks
        return 'LOW', risks

    btc_risk, btc_risks = risk_level(btc_gex, btc_rsi1d, btc_nodes, btc_score)
    eth_risk, eth_risks = risk_level(eth_gex, eth_rsi1d, eth_nodes, eth_score)

    # ══ 4. 策略意图生成 ══
    def intent(sym, px, ns_lo, ns_sl, ns_rr, ready, cf, risk, risks, gex, rsi1d, mh1):
        if px <= 0: return f'{sym}: 数据异常'
        dist = (ns_lo - px) / px * 100 if ns_lo > 0 else 99
        if risk == 'HIGH':
            return f'{sym} 高风险观察区 | {"+".join(risks)} | 仓位2% 不加仓'
        if ready and dist <= 0.5:
            gex_desc = '✅GEX解禁' if gex >= 0.5 else '⛔GEX封禁'
            return (f'{sym} 已进挂单区${ns_lo:,.0f} | {gex_desc} | '
                    f'RR={ns_rr:.2f} | {"可建仓2%" if gex<0.5 else "可建仓3%"}')
        if dist < 2.0:
            return f'{sym} 距挂单区{dist:+.1f}% 等反弹${ns_lo:,.0f} | 1H MACD{mh1:+.0f}'
        return f'{sym} 等待机会 | 当前${px:,.0f} 挂单区${ns_lo:,.0f}({dist:+.1f}%)'

    btc_intent = intent('BTC', btc_px, btc_ns_lo, btc_ns_sl, btc_ns_rr,
                        btc_ready, btc_cf, btc_risk, btc_risks, btc_gex, btc_rsi1d, btc_mh1)
    eth_intent = intent('ETH', eth_px, eth_ns_lo, eth_ns_sl, eth_ns_rr,
                        eth_ready, eth_cf, eth_risk, eth_risks, eth_gex, eth_rsi1d, eth_mh1)

    # ══ 5. 全局风险叙事 ══
    overall_risk = 'HIGH' if btc_risk == 'HIGH' and eth_risk == 'HIGH' else \
                   'MED'  if btc_risk != 'LOW'  or  eth_risk != 'LOW'  else 'LOW'

    if btc_rsi1d < 15 and eth_rsi1d < 15:
        market_narrative = f'双标RSI日线极端超卖(BTC={btc_rsi1d} ETH={eth_rsi1d})，大反弹随时，不追空'
    elif btc_mh1 > 0 and eth_mh1 > 0:
        market_narrative = f'双标1H MACD金叉，短线反弹进行中，等到挂单区入空'
    elif btc_mh1 > 0:
        market_narrative = f'BTC 1H金叉启动，可能先拉到挂单区${btc_ns_lo:,.0f}'
    else:
        market_narrative = f'双标MACD死叉，下行动能仍在，等止跌确认'

    # ══ 6. 操作指令（给苏摩的一句话）══
    if overall_risk == 'HIGH':
        action_cmd = f'⛔ 高风险 — 仅观察，仓位2%，等GEX解禁+达摩院≥4/8'
    elif btc_ready and btc_gex >= 0.5:
        action_cmd = f'✅ BTC可入场 ${btc_ns_lo:,.0f}~, SL=${btc_ns_sl:,.0f}, 仓位3%'
    elif eth_ready and eth_gex >= 0.5:
        action_cmd = f'✅ ETH可入场 ${eth_ns_lo:,.0f}~, SL=${eth_ns_sl:,.0f}, 仓位3%'
    else:
        btc_dist = (btc_ns_lo - btc_px) / btc_px * 100 if btc_ns_lo > 0 and btc_px > 0 else 99
        eth_dist = (eth_ns_lo - eth_px) / eth_px * 100 if eth_ns_lo > 0 and eth_px > 0 else 99
        closer = 'BTC' if btc_dist < eth_dist else 'ETH'
        action_cmd = f'⏳ 等待 — {closer}更近挂单区，挂限价单等触发'

    # ══ 7. 推送历史（防重复推送）══
    push_hist = plog.get('pushes', [])[-10:]  # 最近10条

    # ══ 8. 组装完整ctx ══
    ctx_full = {
        # 价格层
        'btc_px': btc_px, 'eth_px': eth_px,
        'aa_age_h': round(aa_age, 2),
        'ts': time.time(), 'ts_str': NOW,

        # 信号层
        'btc_score': btc_score, 'eth_score': eth_score,
        'btc_cf': btc_cf, 'eth_cf': eth_cf,
        'btc_s11': btc_s11, 'eth_s11': eth_s11,
        'btc_gex': btc_gex, 'eth_gex': eth_gex,
        'btc_rsi1d': btc_rsi1d, 'eth_rsi1d': eth_rsi1d,
        'btc_mh1': btc_mh1, 'eth_mh1': eth_mh1,
        'btc_ready': btc_ready, 'eth_ready': eth_ready,
        'btc_nodes': btc_nodes, 'eth_nodes': eth_nodes,

        # 策略层
        'btc_ns_lo': btc_ns_lo, 'btc_ns_sl': btc_ns_sl, 'btc_ns_rr': btc_ns_rr,
        'eth_ns_lo': eth_ns_lo, 'eth_ns_sl': eth_ns_sl, 'eth_ns_rr': eth_ns_rr,

        # 感知叙事层（新增）
        'btc_intent':        btc_intent,
        'eth_intent':        eth_intent,
        'btc_risk':          btc_risk,
        'eth_risk':          eth_risk,
        'btc_risks':         btc_risks,
        'eth_risks':         eth_risks,
        'overall_risk':      overall_risk,
        'market_narrative':  market_narrative,
        'action_cmd':        action_cmd,

        # 推送感知层（新增）
        'push_history':      push_hist,
        'last_push_ts':      plog.get('last_ts', 0),
        'last_push_type':    plog.get('last_type', ''),
        'last_push_summary': plog.get('last_summary', ''),
    }

    # 写入
    out = DATA / 'brahma_ctx_full.json'
    tmp = out.with_suffix('.tmp')
    tmp.write_text(json.dumps(ctx_full, ensure_ascii=False, indent=2))
    tmp.replace(out)
    return ctx_full

def log_push(push_type: str, summary: str):
    """推送后调用，记录推送历史供后续cron感知"""
    p = DATA / 'push_history.json'
    d = json.loads(p.read_text()) if p.exists() else {'pushes': []}
    d['pushes'].append({
        'ts':      time.time(),
        'ts_str':  time.strftime('%H:%M UTC', time.gmtime()),
        'type':    push_type,
        'summary': summary[:120],
    })
    d['pushes'] = d['pushes'][-50:]  # 保留最近50条
    d['last_ts']      = time.time()
    d['last_type']    = push_type
    d['last_summary'] = summary[:120]
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    ctx = build_ctx_full()
    print(f"brahma_ctx_full.json 已更新")
    print(f"  市场叙事: {ctx['market_narrative']}")
    print(f"  操作指令: {ctx['action_cmd']}")
    print(f"  BTC意图: {ctx['btc_intent']}")
    print(f"  ETH意图: {ctx['eth_intent']}")
    print(f"  整体风险: {ctx['overall_risk']}")
