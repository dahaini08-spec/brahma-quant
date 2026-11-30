# [融合清理 2026-11-19] 已合并到 brahma_stubs.py
# 保留此文件确保 import 兼容性
try:
    from brahma_stubs import *  # noqa
except ImportError:
    pass

def analyze(*a, **kw): return {}
def decide(*a, **kw): return {}
def run(*a, **kw): return {}

# [Fix 2026-11-30 苏摩111] 兼容旧import名
def evaluate_veteran_rules(result=None, extra_data=None, ms=None):
    """兼容包装：brahma_core L2540调用的入口 [Fix 2026-11-30 苏摩111]"""
    # analyze()返回{}不含score_adj，直接返回标准格式避免KeyError
    return {'score_adj': 0, 'breakdown': {}, 'risk_flags': [], 'summary': '兼容模式·无规则触发'}
