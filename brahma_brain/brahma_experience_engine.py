# 经验引擎stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# [FIX 2026-11-18 接口对齐] 加 get_extreme_risk_note + query_similar_experiences 别名
def query_experience(*args, **kwargs):
    return {}

get_extreme_risk_note = lambda sym=None, *a, **k: ''           # alias for brahma_core_tradfi_inject.py
query_similar_experiences = lambda *a, **k: {}                  # alias for archive refs
