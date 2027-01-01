#!/usr/bin/env python3
"""
brahma_square_smart_router.py — Square发帖智能路由器
[P2-SquareRouter 2027-01-01 苏摩111]

替代: 23个独立cron任务
方案: 1个cron(每小时触发) + 按UTC小时路由到正确类型
  
cron: 2 * * * * （每小时:02分）
"""
import subprocess, time, sys
from pathlib import Path

BASE   = Path(__file__).parent.parent
LOG    = BASE / 'logs' / 'square_router.log'
SCRIPTS= BASE / 'scripts'

def _log(msg):
    ts = time.strftime('%H:%M UTC')
    line = f"[SqRouter {ts}] {msg}"
    print(line)
    with open(LOG, 'a') as f: f.write(line + '\n')

def _run(script: str, args: list = []):
    cmd = ['python3', str(SCRIPTS / script)] + args
    _log(f"运行: {script}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, 
                          timeout=55, cwd=str(BASE))
        if r.returncode != 0:
            _log(f"❌ {script}: {r.stderr[-200:]}")
        else:
            _log(f"✅ {script}: OK")
    except subprocess.TimeoutExpired:
        _log(f"⏱️ {script}: 超时")
    except Exception as e:
        _log(f"❌ {script}: {e}")

# ━━ UTC小时路由表 ━━
# 每小时:02分触发 根据UTC小时决定发哪类帖子
ROUTE_MAP = {
    0:  ('square_morning_macro.py',    '凌晨宏观'),   # 00:02 UTC
    1:  ('square_hot_poster_router.py','热门标的'),    # 01:02 UTC
    2:  ('square_macro_edu_poster.py', '宏观教育'),    # 02:02 UTC
    3:  ('square_controversy_poster.py','争议话题'),   # 03:02 UTC
    4:  ('square_hot_poster_router.py','热门标的'),    # 04:02 UTC
    5:  ('square_deep_post.py',        '深度分析'),    # 05:02 UTC
    6:  ('square_key_levels_poster.py','关键价位'),    # 06:02 UTC
    7:  ('square_hot_poster_router.py','热门标的'),    # 07:02 UTC
    8:  ('square_altcoin_poster.py',   '山寨扫描'),    # 08:02 UTC
    9:  ('square_hot_poster_router.py','热门标的'),    # 09:02 UTC
    10: ('square_opinion_poster.py',   '观点帖'),      # 10:02 UTC
    11: ('square_hot_poster_router.py','热门标的'),    # 11:02 UTC
    12: ('square_altcoin_poster.py',   '山寨扫描'),    # 12:02 UTC
    13: ('square_hot_poster_router.py','热门标的'),    # 13:02 UTC
    14: ('square_deep_post.py',        '深度分析'),    # 14:02 UTC
    15: ('square_story_poster.py',     '故事帖'),      # 15:02 UTC
    16: ('square_video_poster.py',     '视频帖'),      # 16:02 UTC
    17: ('square_auto_post.py',        '自动分析'),    # 17:02 UTC
    18: ('square_deep_post.py',        '深度分析'),    # 18:02 UTC
    19: ('square_forecast_poster.py',  '行情预测'),    # 19:02 UTC
    20: ('square_controversy_post.py', '争议话题'),    # 20:02 UTC
    21: ('square_auto_post.py',        '自动分析'),    # 21:02 UTC
    22: ('square_health_monitor.py',   '健康监控'),    # 22:02 UTC
    23: ('brahma_square_officer.py',   '每日总结'),    # 23:02 UTC
}

def main():
    utc_hour = int(time.strftime('%H'))
    route = ROUTE_MAP.get(utc_hour)
    if not route:
        _log(f"UTC {utc_hour}H: 无路由配置")
        return
    script, label = route
    _log(f"UTC {utc_hour}H → {label} ({script})")
    _run(script)

if __name__ == '__main__':
    main()
