# 维度追踪写入器stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# [FIX 2026-11-18 接口对齐] 加 trace_dim + read_recent 别名
def write_dim_trace(*args, **kwargs):
    return {}

trace_dim = write_dim_trace    # alias for brahma_core_factors.py
read_recent = write_dim_trace  # alias for seal scripts
