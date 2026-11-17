#!/usr/bin/env python3
"""
data_freshness_guard.py — 数据新鲜度守卫
[2026-11-17 苏摩111] P0-4

功能：检查核心数据文件新鲜度，超过阈值立即推送Jarvis告警
运行方式：cron每30分钟执行一次
接入位置：brahma_crontab.txt
"""
import json, time, subprocess, sys
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'

# 监控文件列表：(文件路径, 最大允许年龄秒, 告警名)
WATCH_LIST = [
    (DATA / 'auto_analysis_latest.json',  2 * 3600,  '梵天主分析'),
    (DATA / 'brahma_state_btc.json',      2 * 3600,  'BTC状态'),
    (DATA / 'brahma_state_eth.json',      2 * 3600,  'ETH状态'),
    (DATA / 'liq_heatmap_btcusdt.json',   4 * 3600,  'BTC清算热图'),
    (DATA / 'liq_heatmap_ethusdt.json',   4 * 3600,  'ETH清算热图'),
]

JARVIS_USER  = '73295708'
THREAD_ID    = '01a12e17-726c-78da-9857-4edab995522b'
PUSH_TARGET  = f'{JARVIS_USER}:thread:{THREAD_ID}'

# 避免重复告警：24H内同一文件只报一次
ALERT_STATE  = BASE / 'data' / 'freshness_alert_state.json'

def load_state():
    try: return json.loads(ALERT_STATE.read_text())
    except: return {}

def save_state(state):
    try: ALERT_STATE.write_text(json.dumps(state, ensure_ascii=False))
    except: pass

def push_alert(msg: str):
    """推送到Jarvis"""
    try:
        cmd = [
            'openclaw', 'message', 'send',
            '--channel', 'jarvis',
            '--to', PUSH_TARGET,
            '--message', msg,
        ]
        subprocess.run(cmd, timeout=15, capture_output=True)
    except Exception as e:
        print(f'[freshness_guard] push失败: {e}')

def get_file_age(fpath: Path) -> float:
    """返回文件数据年龄（秒），-1表示文件不存在"""
    if not fpath.exists():
        return -1
    try:
        d = json.loads(fpath.read_text(encoding='utf-8'))
        ts = d.get('ts', d.get('timestamp', 0))
        try:
            return time.time() - float(ts)
        except:
            from datetime import datetime
            dt = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
            return time.time() - dt.timestamp()
    except:
        return time.time() - fpath.stat().st_mtime

def main():
    state = load_state()
    now   = time.time()
    alerts = []

    for fpath, max_age, name in WATCH_LIST:
        age = get_file_age(fpath)
        key = fpath.name

        if age < 0:
            # 文件不存在
            last_alert = state.get(key, 0)
            if now - last_alert > 6 * 3600:  # 6H去重
                alerts.append(f'❌ {name}（{key}）文件缺失')
                state[key] = now
        elif age > max_age:
            last_alert = state.get(key, 0)
            if now - last_alert > 2 * 3600:  # 2H去重，避免刷屏
                age_h = age / 3600
                alerts.append(f'⚠️ {name} 已 {age_h:.1f}H 未更新（上限{max_age//3600}H）')
                state[key] = now
        else:
            # 恢复正常，清除告警状态
            state.pop(key, None)

    if alerts:
        msg = '🚨 梵天数据过期告警\n' + '\n'.join(alerts)
        msg += '\n\n→ supercronic可能已停止，请检查: ps aux | grep supercronic'
        print(f'[freshness_guard] 推送告警: {len(alerts)}项')
        push_alert(msg)
    else:
        print(f'[freshness_guard] FRESHNESS_OK 所有数据新鲜')

    save_state(state)

if __name__ == '__main__':
    main()
