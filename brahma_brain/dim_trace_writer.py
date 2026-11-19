# [融合清理 2026-11-19] 已合并到 brahma_stubs.py
# 保留此文件确保 import 兼容性
try:
    from brahma_stubs import *  # noqa
except ImportError:
    pass

def analyze(*a, **kw): return {}
def decide(*a, **kw): return {}
def run(*a, **kw): return {}
