# 实验载荷查询stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# [FIX 2026-11-18 接口对齐] 加 query_similar 别名
def query_payloads(*args, **kwargs):
    return {}

query_similar = query_payloads  # alias for brahma_core_post_inject.py
