# 持仓管理器stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111]
def get_positions(*args, **kwargs):
    return {}

# [FIX 2026-11-18 接口对齐] 加 get_position_multiplier 别名，消除brahma_core_replay [WARN]
def get_position_multiplier(*args, **kwargs):
    return 1.0
