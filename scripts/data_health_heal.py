#!/usr/bin/env python3
"""
data_health_heal.py — 数据健康自愈（委托field_monitor）
[整合 2026-11-06 苏摩111] 统一数据总线阶段一

原data_health_heal职责已被field_monitor覆盖（每10min执行）
本脚本保留为cron兼容层，委托field_monitor运行
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.field_monitor import run
if __name__ == '__main__':
    result = run()
    print(f"[data_health_heal] 委托field_monitor完成: {result}")
