#!/usr/bin/env python3
"""全流程全架构验证 - 覆盖今日所有封印"""
import json, time, sys, subprocess
from pathlib import Path
sys.path.insert(0,'brahma_brain')

btc = json.loads(Path('data/brahma_state_btc.json').read_text())
eth = json.loads(Path('data/brahma_state_eth.json').read_text())
state_age = (time.time()-float(btc.get('_snapshot_written_epoch',0) or 0))/60

print("=" * 62)
print(f"全流程全架构验证 | {time.strftime('%H:%M UTC')} | state={state_age:.0f}min")
print("=" * 62)

results = {}

# ══ Layer1: 数据总线 ══
print("\n【L1】数据总线 · 16维覆盖")
bus = {
    '价格层fapi':      btc.get('price') is not None,
    'RSI三周期':       all(btc.get(f'rsi_{t}') for t in ['1h','4h','1d']),
    'ATR多周期':       bool(btc.get('atr_1h') and btc.get('atr_4h')),
    'MACD三字段':      all(btc.get(f'macd_{f}') is not None for f in ['hist_1h','signal_1h','hist_4h']),
    'OI多周期':        btc.get('oi_1h_chg') is not None,
    'LSR散户':         float(btc.get('long_short_ratio') or 0) > 0,
    'FR资金费率':      btc.get('fr') is not None,
    'CVD累计差':       btc.get('cvd_1h') is not None,
    'oi_momentum':     btc.get('oi_momentum') is not None,
    'atr_1h_avg20':    btc.get('atr_1h_avg20') is not None,
    'pos_pct':         btc.get('pos_pct') is not None,
    'fangcang_signal': btc.get('fangcang_signal') is not None,
    'fangcang_sim':    btc.get('fangcang_sim') is not None,
    'GEX零值翻转':     btc.get('gex_zeroflip') is not None,
    '清算热图':        btc.get('liq_up') is not None,
    'HAR-RV':          btc.get('har_rv_lo') is not None,
}
ok = sum(bus.values())
for k,v in bus.items():
    print(f"  {'✅' if v else '❌'} {k}")
results['L1'] = f"{ok}/{len(bus)}"
print(f"  → 总线覆盖: {ok}/{len(bus)}")

# ══ Layer2: 达摩院六节点 ══
print("\n【L2】达摩院六节点 · live数据")
from brahma_brain.dharma_nodes import evaluate_nodes
ms = {
    'regime': btc.get('regime','CHOP_MID'),
    'long_short_ratio': btc.get('long_short_ratio', 50),
    'fr': btc.get('fr', 0),
    'sentiment': {
        'long_short_ratio': btc.get('long_short_ratio', 50),
        'funding_rate': btc.get('fr', 0),
        'oi_momentum': btc.get('oi_momentum','NEUTRAL'),
        'oi_change_pct': btc.get('oi_1h_chg', 0),
    },
    'momentum': {'rsi_1h': btc.get('rsi_1h', 50)}
}
r_long  = evaluate_nodes(ms,'LONG',  fg=float(btc.get('fear_greed',50) or 50))
r_short = evaluate_nodes(ms,'SHORT', fg=float(btc.get('fear_greed',50) or 50))
lsr_val = float(btc.get('long_short_ratio',50) or 50)
rsi_val = float(btc.get('rsi_1h',50) or 50)
n3_ok  = 'N3✗' in r_long['detail']
dao6_ok = rsi_val < 35 and 'N1✗' in r_short['detail']
print(f"  BTC LONG:  {r_long['nodes_pass']}/6 | {r_long['detail']}")
print(f"  BTC SHORT: {r_short['nodes_pass']}/6 | {r_short['detail']}")
print(f"  N3(lsr={lsr_val:.0f}%极拥挤拦截LONG): {'✅' if n3_ok else '❌'}")
dao6_desc = '✅超卖禁SHORT' if dao6_ok else f'RSI={rsi_val:.0f}非超卖区间(正常)'
print(f"  刀6(RSI={rsi_val:.0f}): {dao6_desc}")
results['L2'] = 'PASS' if n3_ok else 'PARTIAL'

# ══ Layer3: council三刀 ══
print("\n【L3】council三刀 · 代码验证")
fcc = Path('brahma_brain/free_llm_client.py').read_text()
ma  = Path('scripts/brahma_read_analysis.py').read_text()  # [P0 2026-12-22] 改验主链
c3 = {
    'judge=advanced':   "'judge':  'litellm/advanced'" in fcc,
    'quant=standard':   "'quant':  'litellm/standard'" in fcc,
    'hunter=groq':      "'hunter': None" in fcc,
    'chat()model参数':  'model: str = None' in fcc,
    '接入final_action': 'council接入final_action' in ma,
    'JUDGE_VETO降级':   'JUDGE_VETO' in ma and 'ENTER_WATCH' in ma,
}
c3_ok = sum(c3.values())
for k,v in c3.items(): print(f"  {'✅' if v else '❌'} {k}")
results['L3'] = f"{c3_ok}/{len(c3)}"

# ══ Layer4: 刀13 position_sizer ══
print("\n【L4】刀13 · ATR仓位修正")
from brahma_brain.position_sizer import get_position_pct
r_normal  = get_position_pct('BTCUSDT', 100.0, 'SHORT', nav=10000, regime='CHOP_MID', sl_pct=1.5)
r_extreme = get_position_pct('BTCUSDT', 100.0, 'SHORT', nav=10000, regime='CHOP_MID', sl_pct=3.0)
降仓ok = (r_extreme.get('pct') or 0) < (r_normal.get('pct') or 1)
print(f"  正常ATR(sl=1.5%): pct={r_normal.get('pct')}%")
print(f"  极端ATR(sl=3.0%): pct={r_extreme.get('pct')}% {'✅降仓保护' if 降仓ok else '❌未降仓'}")
接入ok = '_ps_main' in ma
state_ok = "d['bs']['pos_pct']" in ma
print(f"  接入主链: {'✅' if 接入ok else '❌'}")
print(f"  pos_pct持久化到state: {'✅' if state_ok else '❌'}")
results['L4'] = 'PASS' if 接入ok and state_ok else 'FAIL'

# ══ Layer5: 四存根+稳定层 ══
print("\n【L5】存根脚本+稳定层")
stubs = ['liq_engine','data_freshness_guard','vol_engine','wr_feedback_engine']
stub_ok = 0
for s in stubs:
    r = subprocess.run(['python3',f'scripts/{s}.py'], capture_output=True)
    ok2 = r.returncode == 0
    print(f"  {'✅' if ok2 else '❌'} {s}.py exit={r.returncode}")
    if ok2: stub_ok += 1
mem_sz = len(Path('/root/.openclaw/workspace/MEMORY.md').read_text())
print(f"  MEMORY: {mem_sz}字符 {'✅<12000' if mem_sz<12000 else '⚠️超限'}")
results['L5'] = f"{stub_ok}/4 stubs"

# ══ Layer6: fangcang持久化 ══
print("\n【L6】fangcang_signal持久化")
sr = Path('scripts/brahma_state_refresh.py').read_text()
fc1 = "state['fangcang_signal']" in sr
fc2 = "state['fangcang_sim']" in sr
print(f"  fangcang_signal写入state: {'✅' if fc1 else '❌'}")
print(f"  fangcang_sim写入state:    {'✅' if fc2 else '❌'}")
btc_fc = btc.get('fangcang_signal')
print(f"  当前BTC fangcang_signal:  {btc_fc or '(下次sr后生效)'}")
results['L6'] = 'PASS' if fc1 and fc2 else 'FAIL'

# ══ 综合评分 ══
print("\n" + "=" * 62)
print("综合评分 · 今日全封印验证")
print("=" * 62)
all_pass = True
for layer, res in results.items():
    is_ok = 'PASS' in str(res) or (
        '/' in str(res) and
        str(res).split('/')[0].strip() == str(res).split('/')[1].split(' ')[0].strip()
    )
    icon = '✅' if is_ok else '⚠️'
    if not is_ok: all_pass = False
    print(f"  {icon} {layer}: {res}")

print(f"\n  BTC ${float(btc.get('price',0)):,.0f} | cf={btc.get('cf_action')} | regime={btc.get('regime')}")
print(f"  散户LSR={btc.get('long_short_ratio')}% | oi_momentum={btc.get('oi_momentum')} | fr={btc.get('fr')}")
print(f"\n  {'🌿 全流程全架构验证通过' if all_pass else '⚠️ 部分层待确认'}")
