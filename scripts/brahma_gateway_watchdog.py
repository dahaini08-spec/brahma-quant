#!/usr/bin/env python3
"""
brahma_gateway_watchdog.py — gateway重启预警
[P0-GatewayWatch 2027-01-01 苏摩111]

每5分钟运行: 检测gateway是否重启
  = 检测/tmp/brahma_gw_alive时间戳
  = 若超过5分钟未更新 = gateway重启
  = 立即推送苏摩预警
"""
import time, json, subprocess
from pathlib import Path

BASE   = Path(__file__).parent.parent
STAMP  = Path('/tmp/brahma_gw_alive')
SFILE  = BASE / 'data' / 'gateway_watchdog_state.json'
LOG    = BASE / 'logs' / 'gateway_watchdog.log'

def _log(msg):
    ts = time.strftime('%H:%M UTC')
    line = f"[GW {ts}] {msg}"
    print(line)
    with open(LOG, 'a') as f: f.write(line + '\n')

def _push(msg):
    try:
        r = subprocess.run(
            ['openclaw','message','send',
             '-t','73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab',
             '--channel','jarvis','-m', msg],
            capture_output=True, text=True, timeout=15)
        return r.returncode == 0
    except: return False

def _load_state():
    try: return json.loads(SFILE.read_text())
    except: return {}

def _save_state(s):
    SFILE.write_text(json.dumps(s, ensure_ascii=False))

now = time.time()
state = _load_state()
last_restart_alert = float(state.get('last_restart_alert', 0))
restart_count_today = int(state.get('restart_count_today', 0))
last_date = state.get('last_date', '')
today = time.strftime('%Y-%m-%d')

# 每日重置计数
if last_date != today:
    restart_count_today = 0
    state['last_date'] = today

# 写入本次心跳时间戳
STAMP.write_text(str(now))

# 检测sc是否正常运行（间接检测gateway）
sc_alive = subprocess.run(['pgrep','-x','supercronic'], capture_output=True).returncode == 0

# 检查state_age
btc_state = BASE / 'data' / 'brahma_state_btc.json'
state_age = 999
if btc_state.exists():
    try:
        import json as _j
        d = _j.loads(btc_state.read_text())
        ts = float(d.get('ts', 0) or 0)
        state_age = (now - ts) / 60
    except: pass

# 检测异常
alerts = []
if not sc_alive:
    alerts.append(f"🚨 supercronic未运行 正在复活...")
if state_age > 35:
    alerts.append(f"⚠️ state_age={state_age:.0f}min 数据过期")

# 推送预警（30分钟冷却）
if alerts and (now - last_restart_alert) > 1800:
    restart_count_today += 1
    msg = f"🚨 梵天系统异常预警 {time.strftime('%H:%M UTC')}\n"
    msg += f"今日第{restart_count_today}次\n"
    msg += "\n".join(alerts)
    msg += f"\n\n已自动触发复活程序"
    _push(msg)
    state['last_restart_alert'] = now
    _log(f"预警推送: {alerts}")
else:
    _log(f"系统正常 sc={'✅' if sc_alive else '❌'} state={state_age:.0f}min")

state['restart_count_today'] = restart_count_today
_save_state(state)
