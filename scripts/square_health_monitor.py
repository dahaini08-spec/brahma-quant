#!/usr/bin/env python3
"""
square_health_monitor.py — 广场发帖健康监控
[2026-11-27 苏摩111]
每天23:00统计当日发帖数，<10条推送P1告警
接入位置：brahma_crontab.txt 0 23 * * *
"""
import json, time
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
LOG  = BASE / 'data' / 'square_post_log.jsonl'

def count_today_posts() -> tuple[int, dict]:
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    posts = []
    types = {}
    for line in LOG.read_text(errors='ignore').splitlines():
        try:
            d = json.loads(line)
            ts = float(d.get('ts', 0))
            day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime('%Y-%m-%d')
            if day == today:
                posts.append(d)
                pt = d.get('post_type', '?')
                types[pt] = types.get(pt, 0) + 1
        except: pass
    return len(posts), types

def main():
    count, types = count_today_posts()
    today = datetime.now(timezone.utc).strftime('%m-%d')
    print(f'[health] {today} 今日发帖: {count}条 | {types}')

    # [2026-11-30 苏摩111 P1] 阈值10→8，低量早预警
    # 加帖型覆盖率检查：关键帖型(morning_macro/battlefield/hot_poster)必须有
    _critical = {'morning_macro', 'battlefield', 'hot_poster'}
    _missing = _critical - set(types.keys())
    if count < 8 or _missing:
        _miss_str = f'缺失关键帖型: {",".join(_missing)}\n' if _missing else ''
        msg = (f'⚠️ 广场发帖健康告警 {today}\n'
               f'今日发帖: {count}条（目标15-21条）\n'
               f'{_miss_str}'
               f'帖型分布: {types}\n'
               f'可能原因：guard误杀/LLM失败/cron断掉')
        try:
            import sys; sys.path.insert(0, str(Path(__file__).parent))
            from push_hub import push_jarvis
            push_jarvis(msg, priority='P1', source='square_health_monitor')
            print(f'[health] P1告警已推送')
        except Exception as e:
            print(f'[health] 推送失败: {e}')
    else:
        print(f'[health] HEARTBEAT_OK 发帖数={count}达标')

if __name__ == '__main__':
    main()
