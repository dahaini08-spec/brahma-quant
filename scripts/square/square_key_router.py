"""
square_key_router.py — Square API Key 集中路由
[2026-11-15 苏摩111] 精简：放弃KEY_1/KEY_2，全部只用姓赵不宣主账号KEY_0
"""
import os

_KEYS = {
    0: os.environ.get('SQUARE_KEY_0', 'd9f19e3f6ba3480584db27b09bec0f27'),  # 姓赵不宣（唯一使用）
    # KEY_1(蓝桉VS释怀鸟)和KEY_2(牛来PRO)已放弃 [2026-11-15 苏摩111]
}


def get_square_key(module: str = 'auto_post') -> str:
    """所有模块全部返回KEY_0（姓赵不宣主账号）"""
    return _KEYS[0]


def get_all_keys() -> dict:
    return {'KEY_0': _KEYS[0][:8] + '...'}
