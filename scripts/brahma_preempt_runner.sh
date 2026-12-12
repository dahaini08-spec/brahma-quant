#!/bin/bash
# brahma_preempt_runner.sh — GEX翻转+RSI极值预警
# [Fix-ZeroToken 2026-12-12 苏摩111]
# 零AI token消耗，纯Python检测

LOG=/tmp/brahma_preempt.log
BASE=/root/.openclaw/workspace/trading-system
JARVIS_TO="73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

echo "[preempt_runner] $(date -u '+%H:%M:%S UTC') start" >> $LOG

cd $BASE

python3 << 'PYEOF' >> $LOG 2>&1
import json, urllib.request, time, subprocess
from pathlib import Path

BASE = Path('/root/.openclaw/workspace/trading-system')

def fetch(u):
    return json.loads(urllib.request.urlopen(u, timeout=5).read())

alerts = []

for sym, fmt in [('BTC', 0), ('ETH', 2)]:
    try:
        px = float(fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
        ssot = json.loads((BASE / 'data' / 'brahma_vip_ssot.json').read_text()).get(sym, {})
        
        # GEX翻转检测
        gex_zf = float(ssot.get('gex_zf', ssot.get('price', px)) or px)
        rsi_1h = float(ssot.get('rsi_1h', 50) or 50)
        
        pos = 'above' if px > gex_zf else 'below'
        print(f'[preempt] {sym} ${px:,.{fmt}f} ZF={gex_zf:,.{fmt}f}({pos}) RSI1H={rsi_1h:.1f}')

        # RSI极值警告
        if rsi_1h >= 80:
            alerts.append(f'⚠️ {sym} RSI1H={rsi_1h:.0f} 超买区 注意回调风险')
        elif rsi_1h <= 20:
            alerts.append(f'⚡ {sym} RSI1H={rsi_1h:.0f} 极度超卖 底部信号')
            
        # Stoch极底
        stoch4h = float(ssot.get('stoch_rsi_4h', 50) or 50)
        if stoch4h <= 10:
            alerts.append(f'🔴 {sym} Stoch4H={stoch4h:.0f} 极底 强反弹信号')

        # ETH CHOCH反转
        choch = ssot.get('smc_choch_4h', 'NONE')
        if choch == 'BULL_REVERSAL':
            alerts.append(f'⚡ {sym} CHOCH_4H=BULL_REVERSAL 结构反转确认')

    except Exception as e:
        print(f'[preempt] {sym} err: {e}')

if alerts:
    msg = f'🔔 梵天预警 {time.strftime("%H:%M UTC")}\n' + '\n'.join(alerts)
    result = subprocess.run([
        'openclaw', 'message', 'send',
        '-t', '73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab',
        '--channel', 'jarvis', '-m', msg
    ], capture_output=True, text=True, timeout=10)
    print(f'[preempt] 推送{len(alerts)}条预警 exit={result.returncode}')
else:
    print(f'[preempt] HEARTBEAT_OK 无新预警')

PYEOF

echo "[preempt_runner] $(date -u '+%H:%M:%S UTC') done" >> $LOG
