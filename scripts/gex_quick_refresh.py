"""
gex_quick_refresh.py — GEX快速注入脚本
[Fix-P0 2026-12-01 苏摩111] 替代crontab inline bash单引号嵌套地狱
原问题：bash -c 'python3 -c "...sys.path.insert(0,'scripts')..."' → 单引号嵌套崩溃
修复：独立脚本，彻底消除bash解析问题
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'brahma_brain'))

try:
    from brahma_state_refresh import _inject_gex_to_state
    _inject_gex_to_state()
    print('[gex_quick_refresh] GEX注入完成 ✅')
except Exception as e:
    print(f'[gex_quick_refresh] 错误: {e}')
    sys.exit(1)
