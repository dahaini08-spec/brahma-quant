# fangcang_hcme_bridge.py — shim 模块
# [FIX 2026-11-18 苏摩111] signal_settler 通过 __import__('fangcang_hcme_bridge') 动态导入
# 实际实现已合并至 fangcang_engine.py（2026-09-01 精简封印），此文件作为向后兼容 shim
# 接入位置: scripts/signal_settler.py L546, brahma_wiring_check.py 豁免名单

import sys as _sys
import os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))

try:
    from brahma_brain.fangcang_engine import (
        get_fangcang_hcme_score,
        get_feedback_stats,
    )
except ImportError:
    # 兜底：直接从同目录导入（路径不含brahma_brain前缀时）
    from fangcang_engine import (
        get_fangcang_hcme_score,
        get_feedback_stats,
    )

__all__ = ['get_fangcang_hcme_score', 'get_feedback_stats']
