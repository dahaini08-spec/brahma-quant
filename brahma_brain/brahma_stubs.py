#!/usr/bin/env python3
"""
brahma_stubs.py — 梵天计划模块存根集合
[融合清理 2026-11-19 苏摩111] 将13个零散存根合并为此文件
原存根文件已归档，调用方 try/except ImportError 降级处理不受影响
"""

class _Stub:
    """通用存根基类：所有方法返回空字典"""
    def __getattr__(self, name):
        def _noop(*a, **kw): return {}
        return _noop

# 计划中模块存根（尚未实现，降级处理）
class AmbuscadeEngine(_Stub): pass          # 埋伏引擎
class BrahmaExperienceEngine(_Stub): pass   # 经验引擎
class CrossAssetGate(_Stub): pass           # 跨资产门控
class DimTraceWriter(_Stub): pass           # 维度追踪写入器
class EnsembleEngine(_Stub): pass           # 集成引擎
class ExpPayloadsQuery(_Stub): pass         # 实验载荷查询
class LossMemoryEngine(_Stub): pass         # 亏损记忆引擎
class NerveBusWriter(_Stub): pass           # 神经总线写入器
class SsiEngine(_Stub): pass               # SSI引擎
class TimingFilter(_Stub): pass             # 时机过滤器
class TradeNarrativeEngine(_Stub): pass     # 交易叙事引擎
class UniversalAssetRouter(_Stub): pass     # 通用资产路由
class VeteranRulesEngine(_Stub): pass       # 老兵规则引擎

# 便于旧代码 from xxx import yyy 不报错
def analyze(*a, **kw): return {}
def decide(*a, **kw): return {}
def run(*a, **kw): return {}

# [BugFix 2026-11-20 苏摩111] 消除模块级函数WARN
# 根因：brahma_core_*_inject.py 用 from module import func_name 导入，
# 存根模块只有类没有模块级函数 → ImportError WARN
# 修复：添加所有被 import 的函数名为存根
def query_similar_memory(*a, **kw): return {}   # loss_memory_engine
def compute_ssi(*a, **kw): return {}            # ssi_engine
def get_gate(*a, **kw): return {}               # cross_asset_gate
def get_extreme_risk_note(*a, **kw): return {}  # brahma_experience_engine
def should_ambuscade(*a, **kw): return {}       # ambuscade_engine
def emit_analysis_done(*a, **kw): return {}     # nerve_bus_writer
def get_ensemble_score(*a, **kw): return {}     # ensemble_engine
def generate_trade_narrative(*a, **kw): return {}  # trade_narrative_engine
def trace_dim(*a, **kw): return {}              # dim_trace_writer
def apply_asset_routing(*a, **kw): return {}   # universal_asset_router
def query_similar(*a, **kw): return {}          # exp_payloads_query
