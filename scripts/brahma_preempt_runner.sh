#!/bin/bash
# brahma_preempt_runner.sh — 抢先信号检测直执行
# [Fix-CronMemory-v2 2026-12-12 苏摩111]
# 合并 zeroflip-preempt + rsi-oversold-preempt
# 绕过AI路由，纯python数值比较，零AI内存

set -e
cd /root/.openclaw/workspace/trading-system
LOG=/tmp/brahma_preempt.log

python3 << 'PYEOF' >> $LOG 2>&1
import json, urllib.request, time
from pathlib import Path

BASE = Path('/root/.openclaw/workspace/trading-system')

def fetch(url):
    return json.loads(urllib.request.urlopen(url, timeout=5).read())

def rsi(cs, p=14):
    d = [cs[i]-cs[i-1] for i in range(1, len(cs))]
    g = [max(0,x) for x in d[-p:]]; l = [max(0,-x) for x in d[-p:]]
    ag = sum(g)/p; al = sum(l)/p
    return round(100-100/(1+ag/al), 1) if al > 0 else 100.0

alerts = []

for sym, fmt in [('BTC', 0), ('ETH', 2)]:
    try:
        px = float(fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
        st_path = BASE / f'data/brahma_state_{sym.lower()}.json'
        st = json.loads(st_path.read_text()) if st_path.exists() else {}
        gex_zf = float(st.get('gex_zeroflip', 0) or 0)

        # ── 检测①: GEX ZeroFlip翻转 ──────────────────
        prev_path = BASE / f'data/preempt_state_{sym.lower()}.json'
        prev = json.loads(prev_path.read_text()) if prev_path.exists() else {}
        prev_side = prev.get('gex_side', '')
        cur_side = 'above' if px > gex_zf else 'below'

        if prev_side and prev_side != cur_side and gex_zf > 0:
            flip_dir = '🟢正Gamma(锁价)' if cur_side == 'above' else '🔴负Gamma(加速)'
            alerts.append(
                f'⚡ {sym} GEX ZeroFlip翻转!\n'
                f'  ${px:,.{fmt}f} 穿越ZF=${gex_zf:,.{fmt}f}\n'
                f'  → {flip_dir}\n'
                f'  前:{prev_side} → 后:{cur_side}'
            )

        # ── 检测②: RSI多周期超卖/超买 ───────────────
        ssot_path = BASE / 'data/brahma_vip_ssot.json'
        ssot = json.loads(ssot_path.read_text()).get(sym, {}) if ssot_path.exists() else {}
        rsi_1h_val = float(ssot.get('rsi_1h', 50) or 50)

        # 从state读1h kline算RSI
        k1h = fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=50')
        rsi_1h = rsi([float(x[4]) for x in k1h])

        prev_rsi_zone = prev.get('rsi_zone', 'neutral')
        cur_rsi_zone = 'oversold' if rsi_1h < 25 else ('overbought' if rsi_1h > 75 else 'neutral')

        if prev_rsi_zone != cur_rsi_zone and cur_rsi_zone != 'neutral':
            icon = '🔴极度超卖=反弹信号' if cur_rsi_zone == 'oversold' else '🟢极度超买=注意止盈'
            alerts.append(
                f'📊 {sym} 1H RSI极值触发!\n'
                f'  RSI={rsi_1h} {icon}\n'
                f'  前:{prev_rsi_zone} → 后:{cur_rsi_zone}'
            )

        # 更新状态
        prev_path.write_text(json.dumps({
            'gex_side': cur_side, 'gex_zf': gex_zf, 'px': px,
            'rsi_zone': cur_rsi_zone, 'rsi_1h': rsi_1h,
            'ts': time.time()
        }))
        print(f'[preempt] {sym} ${px:,.{fmt}f} ZF={gex_zf:,.{fmt}f}({cur_side}) RSI1H={rsi_1h}({cur_rsi_zone})')

    except Exception as e:
        print(f'[preempt] {sym} err: {e}')

# 有alert则推送
if alerts:
    import subprocess
    msg = '⚡ 梵天抢先预警\n' + '\n\n'.join(alerts)
    subprocess.run([
        'openclaw', 'message', 'send',
        '-t', '73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab',
        '--channel', 'jarvis',
        '-m', msg
    ], timeout=10)
    print(f'[preempt] 推送{len(alerts)}条预警')
else:
    print('[preempt] HEARTBEAT_OK 无新预警')
PYEOF

echo "[preempt_runner] $(date -u '+%H:%M:%S UTC') done" >> $LOG
