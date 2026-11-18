# 跨资产门控stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# [FIX 2026-11-18 接口对齐] 加 get_gate 别名
def check_cross_asset(*args, **kwargs):
    return {}

get_gate = check_cross_asset  # alias for brahma_core_bc_inject.py
