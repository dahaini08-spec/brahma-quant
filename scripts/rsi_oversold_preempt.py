#!/usr/bin/env python3
"""
RSI三周期超卖共振预警 [P1-C 2026-12-03 苏摩111]
BTC/ETH RSI15M<30 + RSI1H<35 + RSI1D<40 同时触发 → 推送超卖共振预警
cron: */10 * * * *
"""
import json, time
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
COOLDOWN   = 21600     # 6小时冷却
STATE_FILE = DATA / 'rsi_oversold_state.json'

# 阈值
RSI_15M_MAX = 30.0
RSI_1H_MAX  = 35.0
RSI_1D_MAX  = 40.0

JARVIS_USER   = '73295708'
JARVIS_THREAD = '01a1ed80-5524-7065-b797-de90aba136ab'

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}

def save_state(s):
    STATE_FILE.write_text(json.dumps(s, indent=2))

def push(msg):
    try:
        import subprocess
        result = subprocess.run(
            ['python3', str(BASE / 'scripts' / 'push_hub.py'), '--direct', msg,
             '--to', f'{JARVIS_USER}:thread:{JARVIS_THREAD}'],
            capture_output=True, text=True, timeout=15, cwd=str(BASE)
        )
        if result.returncode == 0:
            return True
        import requests
        r = requests.post('http://localhost:3000/api/message',
                         json={'message': msg,
                               'target': f'{JARVIS_USER}:thread:{JARVIS_THREAD}',
                               'channel': 'jarvis'},
                         timeout=10)
        return r.status_code == 200
    except Exception as e:
        print(f'[rsi_oversold] 推送失败: {e}')
        return False

def check_sym(sym, state, now):
    f = DATA / f'brahma_state_{sym.lower()}.json'
    if not f.exists():
        return
    d = json.loads(f.read_text())

    px    = float(d.get('price', 0) or 0)
    r15m  = float(d.get('rsi_15m', 99) or 99)
    r1h   = float(d.get('rsi_1h',  99) or 99)
    r1d   = float(d.get('rsi_1d',  99) or 99)

    if px <= 0:
        return

    oversold = r15m < RSI_15M_MAX and r1h < RSI_1H_MAX and r1d < RSI_1D_MAX
    if not oversold:
        print(f'[rsi_oversold] {sym} RSI15M={r15m} 1H={r1h} 1D={r1d} 未共振')
        return

    key = f'rsi_os_{sym.lower()}'
    if now - state.get(key, 0) < COOLDOWN:
        print(f'[rsi_oversold] {sym} 冷却中')
        return

    swing_low  = float(d.get('swing_low', 0) or 0)
    swing_high = float(d.get('swing_high', 0) or 0)
    dist_low   = px - swing_low if swing_low > 0 else 0

    # 主链多单区（从vip_triggers读取）
    try:
        triggers = json.loads((DATA / 'vip_entry_triggers.json').read_text())
        long_t = next((t for t in triggers if t.get('sym') == sym and t.get('direction') == 'long'), None)
        if long_t:
            entry_lo = float(long_t['entry_lo'])
            dist_entry = px - entry_lo
            entry_note = f'多单区${entry_lo:,.1f} = 还差${dist_entry:,.0f}'
        else:
            entry_note = f'摆低${swing_low:,.0f} = 还差${dist_low:,.0f}'
    except Exception:
        entry_note = f'摆低${swing_low:,.0f} = 还差${dist_low:,.0f}'

    msg = (
        f'🔔 RSI超卖三周期共振 | {sym} ${px:,.2f}\n'
        f'RSI共振：15M={r15m} 1H={r1h} 1D={r1d}\n'
        f'→ 三周期同步超卖，反弹概率偏高\n'
        f'{entry_note}\n'
        f'→ 等价格进入多单区+1H收阳确认'
    )

    print(f'[rsi_oversold] {sym} 超卖共振触发! RSI: 15M={r15m} 1H={r1h} 1D={r1d}')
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
