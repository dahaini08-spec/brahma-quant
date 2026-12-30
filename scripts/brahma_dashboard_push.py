#!/usr/bin/env python3
"""
brahma_dashboard_push.py — 仪表盘定时推送到Jarvis
[接入 2026-12-30 苏摩111]
每20min推送一次: sc/wd/RAM/state_age/KPI/市场/信号
"""
import subprocess, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
JARVIS_TARGET = "73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

def run():
    # 1. 获取仪表盘数据
    r = subprocess.run(
        [sys.executable, str(BASE / 'scripts/brahma_dashboard.py')],
        capture_output=True, text=True, cwd=str(BASE)
    )
    raw = r.stdout

    # 2. 去掉ANSI颜色码
    import re
    clean = re.sub(r'\x1b\[[0-9;]*m', '', raw).strip()

    if not clean:
        print("[dashboard_push] 仪表盘输出为空，跳过")
        return

    # 3. 推送到Jarvis
    r2 = subprocess.run(
        ["openclaw", "message", "send",
         "--channel", "jarvis",
         "-t", JARVIS_TARGET,
         "--message", clean],
        capture_output=True, text=True
    )
    if r2.returncode == 0:
        print(f"[dashboard_push] ✅ 推送成功")
    else:
        print(f"[dashboard_push] ❌ 推送失败: {r2.stderr[:100]}")

if __name__ == "__main__":
    run()
