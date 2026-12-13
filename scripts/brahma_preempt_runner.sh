#!/bin/bash
# brahma_preempt_runner.sh — GEX翻转+RSI极值预警
# [Fix-PreemptNoise 2026-12-13 苏摩111]
# 修复: RSI1H从state读取 / 去重机制防止噪音洪水

LOG=/tmp/brahma_preempt.log
BASE=/root/.openclaw/workspace/trading-system
JARVIS_TO="73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"
ALERT_STATE="$BASE/data/brahma_preempt_state.json"

echo "[preempt_runner] $(date -u '+%H:%M:%S UTC') start" >> $LOG

cd $BASE

python3 << 'PYEOF' >> $LOG 2>&1
import json, urllib.request, time, subprocess, os
from pathlib import Path

BASE = Path('/root/.openclaw/workspace/trading-system')
ALERT_STATE = BASE / 'data' / 'brahma_preempt_state.json'

def fetch(u):
    return json.loads(urllib.request.urlopen(u, timeout=5).read())

# 读取上次推送状态（去重用）
prev_state = {}
if ALERT_STATE.exists():
    try: prev_state = json.loads(ALERT_STATE.read_text())
    except: pass

now = time.time()
alerts = []
new_state = {}

for sym, fmt in [('BTC', 0), ('ETH', 2)]:
    try:
        px = float(fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
        
        # [Fix-PreemptNoise] RSI1H从state直读（SSOT未写该字段）
        state_path = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
        sym_state = json.loads(state_path.read_text()) if state_path.exists() else {}
        rsi_1h = float(sym_state.get('rsi_1h', 50) or 50)
        
        # SSOT读其他字段
        ssot = json.loads((BASE / 'data' / 'brahma_vip_ssot.json').read_text()).get(sym, {})
        gex_zf = float(ssot.get('gex_zf', px) or px)
        stoch4h = float(ssot.get('stoch_rsi_4h', 50) or 50)
        choch = ssot.get('smc_choch_4h', 'NONE')
        entry_hi = float(ssot.get('entry_hi', 0) or 0)

        pos = 'above' if px > gex_zf else 'below'
        print(f'[preempt] {sym} ${px:,.{fmt}f} ZF={gex_zf:,.{fmt}f}({pos}) RSI1H={rsi_1h:.1f}')

        # ── 去重逻辑: 同类警报60min内不重复推送 ──────────────
        prev = prev_state.get(sym, {})
        
        def should_alert(key, cooldown_min=60):
            last_t = float(prev.get(f'last_{key}', 0) or 0)
            return (now - last_t) > cooldown_min * 60

        # RSI1H极值（60min冷却）
        if rsi_1h >= 80 and should_alert('rsi_overbought'):
            alerts.append(f'⚠️ {sym} RSI1H={rsi_1h:.0f} 超买区 注意回调风险')
            new_state.setdefault(sym, {})['last_rsi_overbought'] = now
        elif rsi_1h <= 20 and should_alert('rsi_oversold'):
            alerts.append(f'⚡ {sym} RSI1H={rsi_1h:.0f} 极度超卖 底部信号')
            new_state.setdefault(sym, {})['last_rsi_oversold'] = now

        # Stoch4H极底（120min冷却，避免100一直触发）
        if stoch4h >= 90 and should_alert('stoch_overbought', 120):
            alerts.append(f'🔴 {sym} Stoch4H={stoch4h:.0f} 极度超买 警惕回调')
            new_state.setdefault(sym, {})['last_stoch_overbought'] = now
        elif stoch4h <= 10 and should_alert('stoch_oversold', 120):
            alerts.append(f'🔴 {sym} Stoch4H={stoch4h:.0f} 极底 强反弹信号')
            new_state.setdefault(sym, {})['last_stoch_oversold'] = now

        # CHOCH反转（4h冷却，只推送一次）
        if choch == 'BULL_REVERSAL' and should_alert('choch_bull', 240):
            alerts.append(f'⚡ {sym} CHOCH_4H=BULL_REVERSAL 结构反转确认')
            new_state.setdefault(sym, {})['last_choch_bull'] = now
        elif choch == 'BEAR_REVERSAL' and should_alert('choch_bear', 240):
            alerts.append(f'🔴 {sym} CHOCH_4H=BEAR_REVERSAL 结构转熊确认')
            new_state.setdefault(sym, {})['last_choch_bear'] = now

        # GEX翻转（30min冷却）
        gex_flipped = (pos == 'above') != bool(prev.get('gex_above'))
        if gex_flipped and should_alert('gex_flip', 30):
            direction = '正Gamma✅' if pos == 'above' else '负Gamma⚠️'
            alerts.append(f'🎯 {sym} GEX翻转→{direction} ZF=${gex_zf:,.{fmt}f}')
            new_state.setdefault(sym, {})['last_gex_flip'] = now
        new_state.setdefault(sym, {})['gex_above'] = (pos == 'above')

        # entry偏离预警（实时，30min冷却）
        if entry_hi > 0:
            entry_gap = (px - entry_hi) / px * 100
            if abs(entry_gap) > 2.5 and should_alert('entry_drift', 30):
                alerts.append(f'📍 {sym} entry偏离{entry_gap:+.1f}% → 建议重算入场区')
                new_state.setdefault(sym, {})['last_entry_drift'] = now

    except Exception as e:
        print(f'[preempt] {sym} err: {e}')

# 保存新状态（继承未更新的字段）
merged = {}
for sym in ['BTC', 'ETH']:
    merged[sym] = {**prev_state.get(sym, {}), **new_state.get(sym, {})}
ALERT_STATE.write_text(json.dumps(merged, indent=2))

if alerts:
    msg = f'🔔 梵天预警 {time.strftime("%H:%M UTC")}\n' + '\n'.join(alerts)
    result = subprocess.run([
        'openclaw', 'message', 'send',
        '-t', '73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab',
        '--channel', 'jarvis', '-m', msg
    ], capture_output=True, text=True, timeout=10)
    print(f'[preempt] 推送{len(alerts)}条预警 exit={result.returncode}')
    if result.stdout: print(result.stdout[:100])
else:
    print(f'[preempt] HEARTBEAT_OK 无新预警')

PYEOF

echo "[preempt_runner] $(date -u '+%H:%M:%S UTC') done" >> $LOG
