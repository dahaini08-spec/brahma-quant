# 老兵规则引擎stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111] 计划中模块，尚未实现
# 降级处理：调用方捕获ImportError后继续运行，不影响核心链路
# [FIX 2026-11-18 接口对齐] 加 evaluate_veteran_rules 别名，消除[WARN]日志
def check_veteran_rules(*args, **kwargs):
    return {}

evaluate_veteran_rules = check_veteran_rules  # alias for brahma_core.py
