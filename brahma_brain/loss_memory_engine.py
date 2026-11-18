# 亏损记忆引擎stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# [FIX 2026-11-18 接口对齐] 加 query_similar_memory 别名
def query_loss_memory(*args, **kwargs):
    return {}

query_similar_memory = query_loss_memory  # alias for brahma_core_post_inject.py
