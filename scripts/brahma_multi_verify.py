#!/usr/bin/env python3
"""
brahma_multi_verify.py — 梵天多模型交叉验证
[设计院封印 2026-11-19 苏摩111]

功能：读取BTC/ETH state → 生成标准化信号 → 多维度交叉验证
      验证一致 → 返回 CONFIRMED + VIP格式
      验证分歧 → 返回 DIVERGE + 等待建议

不直接调用外部LLM API，而是输出结构化验证报告
供 cron agent（已有多模型路由）做最终判断
"""
import json, time
from pathlib import Path

WORKDIR = Path(__file__).parent.parent

def load_state(sym):
    p = WORKDIR / f"data/brahma_state_{sym.lower()}.json"
    return json.loads(p.read_text()) if p.exists() else {}

def verify_signal(sym, state):
    """6维度交叉验证"""
    score   = float(state.get('score_final', 0) or 0)
    cf      = state.get('cf_action', 'WAIT')
    s11     = state.get('step11_verdict', 'WAIT')
    rf      = state.get('rf_signal', '?')
    rf_prob = float(state.get('rf_direction_proba', 0) or 0)
    regime  = state.get('regime', '?')
    dharma  = state.get('dharma_nodes', {}) or {}
    nodes_p = dharma.get('nodes_pass', 0)
    gex     = float(state.get('gex_magnet_dist_pct', 0) or 0)
    rsi_1h  = float(state.get('rsi_1h', 50) or 50)
    stk     = float(state.get('stochrsi_k_1h', 50) or 50)
    macd_h  = float(state.get('macd_hist_1h', 0) or 0)
    ns_lo   = float(state.get('near_short_entry_lo', 0) or 0)
    ns_sl   = float(state.get('near_short_sl', 0) or 0)
    ns_rr   = float(state.get('near_short_rr', 0) or 0)
    ready   = state.get('near_short_ready', False)
    
    checks = {
        'score≥100':     score >= 100,
        'cf_action=ENTER': cf in ('ENTER', 'ENTER_WATCH'),
        's11=ENTER':     s11 in ('ENTER', 'NEAR_ENTER'),
        'RF=BEAR≥70%':   rf == 'BEAR' and rf_prob >= 0.7,
        '达摩院≥4/8':    nodes_p >= 4,
        'GEX未封禁':     gex >= 0.5,
    }
    passed = sum(1 for v in checks.values() if v)
    
    # 技术面验证
    tech_bear = sum([
        rsi_1h < 70,
        stk > 60,
        macd_h > 0,
    ])
    
    return {
        'sym': sym,
        'score': score, 'cf': cf, 's11': s11,
        'rf': rf, 'rf_prob': rf_prob,
        'regime': regime, 'nodes_pass': nodes_p,
        'gex': gex, 'ready': ready,
        'ns_lo': ns_lo, 'ns_sl': ns_sl, 'ns_rr': ns_rr,
        'checks': checks, 'passed': passed, 'total': len(checks),
        'tech_bear': tech_bear,
        'signal_quality': 'HIGH' if passed >= 5 else ('MED' if passed >= 3 else 'LOW'),
    }

def main():
    NOW = time.strftime('%H:%M UTC', time.gmtime())
    results = {}
    for sym in ['BTC', 'ETH']:
        state = load_state(sym)
        results[sym] = verify_signal(sym, state)

    btc = results['BTC']
    eth = results['ETH']

    # 一致性检查
    direction_match = btc['rf'] == eth['rf']
    both_enter = btc['cf'] in ('ENTER','ENTER_WATCH') and eth['cf'] in ('ENTER','ENTER_WATCH')
    
    print(f"{'═'*54}")
    print(f"梵天多维验证报告  {NOW}")
    print(f"{'═'*54}")
    
    for sym, r in [('BTC', btc), ('ETH', eth)]:
        print(f"\n【{sym}】质量={r['signal_quality']} 通过={r['passed']}/{r['total']}")
        print(f"  score={r['score']} cf={r['cf']} s11={r['s11']}")
        print(f"  RF={r['rf']}({r['rf_prob']:.0%}) 达摩院={r['nodes_pass']}/8 GEX={r['gex']:.3f}%")
        for name, ok in r['checks'].items():
            print(f"  {'✅' if ok else '❌'} {name}")
        if r['ready'] and r['ns_lo'] > 0:
            print(f"  → near_short READY: ${r['ns_lo']:,.0f} SL${r['ns_sl']:,.0f} RR{r['ns_rr']:.2f}")

    print(f"\n{'─'*54}")
    print(f"双标一致性: RF={'✅一致' if direction_match else '❌分歧'}")
    print(f"双标入场: {'✅双ENTER' if both_enter else '⚠️未双ENTER'}")
    
    # 综合裁决
    if direction_match and both_enter and min(btc['passed'], eth['passed']) >= 3:
        verdict = "✅ CONFIRMED — 信号质量达标，可入场"
    elif direction_match and min(btc['passed'], eth['passed']) >= 2:
        verdict = "⚠️ PARTIAL — 信号部分满足，小仓观察"
    else:
        verdict = "❌ DIVERGE — 信号不足，等待"
    
    print(f"综合裁决: {verdict}")
    print(f"{'═'*54}")

if __name__ == '__main__':
    main()
