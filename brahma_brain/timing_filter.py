# 时机过滤器stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# 降级处理：调用方捕获ImportError后继续运行，不影响核心链路
# [FIX 2026-11-18 接口对齐] 加 evaluate_timing + format_timing_badge 别名，消除[WARN]日志
def check_timing(*args, **kwargs):
    return {}

evaluate_timing = check_timing           # alias for brahma_core_fangcang_inject.py
format_timing_badge = check_timing       # alias for archive references
