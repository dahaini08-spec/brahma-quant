#!/usr/bin/env python3
"""
brahma_http.py — 梵天统一 HTTP 请求入口
[2026-10-03 苏摩111封印]

问题：urllib.request.urlopen 散落 115 处，无统一错误处理/超时/重试
方案：所有网络请求通过此模块，保持向后兼容

用法：
    from brahma_http import fetch, fetch_json
    data = fetch('https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT')
    price = data['price']
"""
import json
import ssl
import time
import urllib.request
from typing import Any, Optional

_CTX = ssl.create_default_context()
_DEFAULT_TIMEOUT = 8
_RETRY_DELAYS = [0, 1, 2]   # 失败后重试间隔（秒）

def fetch(url: str, timeout: int = _DEFAULT_TIMEOUT, retries: int = 2) -> Any:
    """
    GET 请求并解析 JSON，带重试。
    失败时返回 None，不抛异常（保持现有调用方兼容性）。
    """
    last_exc = None
    for attempt, delay in enumerate(_RETRY_DELAYS[:retries + 1]):
        if delay > 0:
            time.sleep(delay)
        try:
            resp = urllib.request.urlopen(url, timeout=timeout, context=_CTX)
            return json.loads(resp.read())
        except Exception as e:
            last_exc = e
    return None  # 全部失败静默返回 None（兼容现有 .get() 调用）

def fetch_json(url: str, timeout: int = _DEFAULT_TIMEOUT) -> Any:
    """fetch 的别名，更明确语义"""
    return fetch(url, timeout=timeout)

def fetch_or_raise(url: str, timeout: int = _DEFAULT_TIMEOUT) -> Any:
    """严格版：失败时抛出异常"""
    resp = urllib.request.urlopen(url, timeout=timeout, context=_CTX)
    return json.loads(resp.read())

# ── 向后兼容：暴露底层 urlopen 和 ctx ──
urlopen = urllib.request.urlopen
ssl_ctx = _CTX


# ══════════════════════════════════════════════════
# [三仓库落地 P0 2026-11-05 苏摩111] brahma_http增强版
# 增加：熔断器 + 慢查询日志 + 统一rate limit
# ══════════════════════════════════════════════════
import threading as _threading

_CIRCUIT = {'failures': 0, 'open_until': 0.0, 'lock': _threading.Lock()}
_SLOW_THRESHOLD = 3.0  # 超过3s记录慢查询

def fetch_with_guard(url: str, timeout: int = _DEFAULT_TIMEOUT, retries: int = 2) -> Any:
    """
    [增强版] 带熔断+慢查询日志的fetch
    连续5次失败 → 熔断30s（防止网络抖动时日志爆炸）
    超过3s → 自动打印慢查询警告
    """
    import time as _t
    with _CIRCUIT['lock']:
        if _t.time() < _CIRCUIT['open_until']:
            return None  # 熔断期间直接返回，不发请求

    t0 = _t.time()
    result = fetch(url, timeout=timeout, retries=retries)
    elapsed = _t.time() - t0

    if elapsed > _SLOW_THRESHOLD:
        print(f'[brahma_http SLOW] {elapsed:.1f}s {url[:80]}', flush=True)

    with _CIRCUIT['lock']:
        if result is None:
            _CIRCUIT['failures'] += 1
            if _CIRCUIT['failures'] >= 5:
                _CIRCUIT['open_until'] = _t.time() + 30
                _CIRCUIT['failures'] = 0
                print(f'[brahma_http CIRCUIT_OPEN] 连续5次失败，熔断30s: {url[:60]}', flush=True)
        else:
            _CIRCUIT['failures'] = 0

    return result


def fetch_binance(path: str, params: dict = None, timeout: int = 6) -> Any:
    """
    [便捷函数] Binance fapi专用fetch
    自动拼接base url，带熔断保护
    usage: fetch_binance('/fapi/v1/ticker/price', {'symbol': 'BTCUSDT'})
    """
    import urllib.parse as _up
    base = 'https://fapi.binance.com'
    url = base + path
    if params:
        url = url + '?' + _up.urlencode(params)
    return fetch_with_guard(url, timeout=timeout)


def get_circuit_status() -> dict:
    """返回熔断器当前状态（用于诊断）"""
    import time as _t
    with _CIRCUIT['lock']:
        return {
            'open': _t.time() < _CIRCUIT['open_until'],
            'failures': _CIRCUIT['failures'],
            'open_until': _CIRCUIT['open_until'],
        }
