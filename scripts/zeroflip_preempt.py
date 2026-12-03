#!/usr/bin/env python3
"""
ZeroFlip突破预警 [P1-B 2026-12-03 苏摩111]
BTC/ETH价格在GEX ZeroFlip附近±1% → 推送正/负Gamma切换预警
cron: */5 * * * *
"""
import json, time, os, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
THRESHOLD = 0.01       # ±1% 触发
COOLDOWN  = 14400      # 4小时冷却
STATE_FILE = DATA / 'zeroflip_alert_state.json'

JARVIS_USER = '73295708'
JARVIS_THREAD = '01a1ed80-5524-7065-b797-de90aba136ab'

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}

def save_state(s):
    STATE_FILE.write_text(json.dumps(s, indent=2))

def get_sym_data(sym):
    f = DATA / f'brahma_state_{sym.lower()}.json'
    if not f.exists():
        return None
    return json.loads(f.read_text())

def push(msg):
    try:
        import subprocess
        result = subprocess.run(
            ['python3', str(BASE / 'scripts' / 'push_hub.py'), '--direct', msg,
             '--to', f'{JARVIS_USER}:thread:{JARVIS_THREAD}'],
            capture_output=True, text=True, timeout=15, cwd=str(BASE)
        )
        if result.returncode == 0:
            print(f'[zeroflip_preempt] 推送成功')
            return True
        # fallback: 直接用requests
        import requests
        payload = {'message': msg, 'target': f'{JARVIS_USER}:thread:{JARVIS_THREAD}', 'channel': 'jarvis'}
        r = requests.post('http://localhost:3000/api/message', json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        print(f'[zeroflip_preempt] 推送失败: {e}')
        return False

def check_sym(sym, state, now):
    d = get_sym_data(sym)
    if not d:
        return
    px = float(d.get('price', 0) or 0)
    zf = float(d.get('gex_zero_flip', 0) or 0)
    if px <= 0 or zf <= 0:
        return

    dist_pct = abs(px - zf) / zf
    if dist_pct > THRESHOLD:
        return  # 距离ZeroFlip超过1%，不触发

    key = f'zf_{sym.lower()}'
    if now - state.get(key, 0) < COOLDOWN:
        print(f'[zeroflip_preempt] {sym} ZeroFlip冷却中')
        return

    above = px > zf
    gamma_zone = '正Gamma✅' if above else '负Gamma⚠️'
    direction = '上方' if above else '下方'
    risk_note = '做市商多头对冲，价格趋稳' if above else '做市商做空对冲，波动放大！'

    # 读取多单区距离
    swing_low = float(d.get('swing_low', 0) or 0)
    swing_high = float(d.get('swing_high', 0) or 0)
    dist_low = px - swing_low if swing_low > 0 else 0
    dist_high = swing_high - px if swing_high > 0 else 0

    msg = (
        f'⚡ ZeroFlip预警 | {sym} ${px:,.2f}\n'
        f'当前在ZeroFlip ${zf:,.2f} {direction}（{dist_pct*100:.2f}%）\n'
        f'→ {gamma_zone}：{risk_note}\n'
        f'距下方结构 ${swing_low:,.2f} = -${dist_low:,.0f}\n'
        f'距上方结构 ${swing_high:,.2f} = +${dist_high:,.0f}'
    )

    print(f'[zeroflip_preempt] {sym} 触发! px={px:.2f} zf={zf:.2f} dist={dist_pct*100:.2f}%')
    if push(msg):
        state[key] = now

def main():
    now = time.time()
    state = load_state()
    for sym in ['BTC', 'ETH']:
        check_sym(sym, state, now)
    save_state(state)

if __name__ == '__main__':
    main()
