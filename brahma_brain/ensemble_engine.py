# ensemble_engine.py — stub
# [FIX 2026-11-18 苏摩111] 消除 brahma_manual_analysis.py WARN
# 集成评分引擎 — 可选增强

def get_ensemble_score(symbol: str, direction: str, ctx: dict = None, *args, **kwargs) -> dict:
    """集成评分 — stub，返回中性"""
    return {'score': 0, 'direction': 'NEUTRAL', 'confidence': 0.5, 'note': 'stub'}
