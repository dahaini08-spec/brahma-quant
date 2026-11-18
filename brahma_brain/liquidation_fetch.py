# liquidation_fetch.py — stub
# [FIX 2026-11-18 苏摩111] 消除 brahma_core.py WARN
# 真实清算数据来自 liq_density_engine.py (已接入主链)
# 此模块为可选缓存预热接口，失败不阻断

def fetch_liquidation_24h(symbol: str, *args, **kwargs) -> dict:
    """预热清算缓存 — 失败静默，主链已有 liq_density_engine 覆盖"""
    try:
        import sys, os
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from liq_density_engine import get_liquidation_map
        return get_liquidation_map(symbol) or {}
    except Exception:
        return {}
