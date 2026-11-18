# SSI引擎stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# [FIX 2026-11-18 接口对齐] 加 compute_ssi 别名
def calc_ssi(*args, **kwargs):
    return {}

compute_ssi = calc_ssi  # alias for brahma_core_bc_inject.py + brahma_wiring_check.py
