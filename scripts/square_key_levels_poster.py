#!/usr/bin/env python3
"""
square_key_levels_poster.py — 今日核心价位简短帖 [2026-10-06 苏摩111]
发布时间: UTC 06:00 (北京14:00，下午活跃高峰)
内容: BTC+ETH当日最关键支撑/压力位 + 互动钩子
格式: 3~5行，简洁，带问题引导评论
"""
try:
    import brahma_path_setup
except ImportError:
    pass

import json, ssl, sys, time, urllib.request
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent.parent
CST  = timezone(timedelta(hours=8))

sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'scripts' / 'square'))

from square_key_router import get_square_key as _get_sq_key
SQUARE_URL = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'
_ctx = ssl.create_default_context()


def _post(content: str, key: str) -> dict:
    payload = json.dumps({'bodyTextOnly': content}).encode()
    req = urllib.request.Request(
        SQUARE_URL, data=payload,
        headers={'X-Square-OpenAPI-Key': key,
                 'Content-Type': 'application/json',
                 'clienttype': 'binanceSkill'},
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=15, context=_ctx).read())
    except Exception as e:
        return {'error': str(e)}


def main():
    # [2026-11-28 苏摩111 价格$?根治] 改从brahma_state读价格（字段有值）
    # auto_analysis_latest.signals字段为空，导致价格显示$?
    def _load_state(sym):
        p = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
        try:
            return json.loads(p.read_text()) if p.exists() else {}
        except Exception: return {}

    btc = _load_state('BTC')
    eth = _load_state('ETH')

    def _fmt(v, fmt='{:,.0f}'):
        try: return fmt.format(float(v)) if v and float(v) > 0 else '?'
        except: return '?'

    # 价格优先fapi实时
    try:
        import ssl as _sl, urllib.request as _ur
        _ctx = _sl.create_default_context()
        _bp = float(json.loads(_ur.urlopen(
            'https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT',
            timeout=4, context=_ctx).read())['price'])
        _ep = float(json.loads(_ur.urlopen(
            'https://fapi.binance.com/fapi/v1/ticker/price?symbol=ETHUSDT',
            timeout=4, context=_ctx).read())['price'])
    except Exception:
        _bp = float(btc.get('price', 0) or 0)
        _ep = float(eth.get('price', 0) or 0)

    btc_price = _fmt(_bp)
    eth_price = _fmt(_ep, '{:,.2f}')
    btc_wall  = _fmt(btc.get('liq_short', 0) or btc.get('liq_wall', 0))
    btc_pool  = _fmt(btc.get('liq_long', 0)  or btc.get('liq_pool', 0))
    eth_wall  = _fmt(eth.get('liq_short', 0) or eth.get('liq_wall', 0), '{:,.2f}')
    eth_pool  = _fmt(eth.get('liq_long', 0)  or eth.get('liq_pool', 0), '{:,.2f}')

    now_cst = datetime.now(CST).strftime('%m/%d %H:%M')

    # [2026-11-28 苏摩111] key_levels帖升级：从价位表→交易员叙事
    import random as _rnd_kl, time as _tkl
    _KL_OPENERS = [
        f'今天这两个价位，是全市场都在盯的分水岭。',
        f'止损墙和支撑池——主力的牌面摆在这里。',
        f'今天最重要的两件事：BTC守不守支撑，ETH摸不摸压力。',
        f'价位不是我定的，是主力挂单堆出来的。今天这两个盯紧。',
        f'合约里能稳定赚钱的人，都在这种价位附近等待——不追，等。',
    ]
    # [2026-11-28 苏摩111] key_levels叙事升级：加当日价位偏差+操作逻辑
    try:
        import ssl as _ssl2, urllib.request as _ur2, json as _jj
        _ctx2 = _ssl2.create_default_context()
        _btc_live = float(_jj.loads(_ur2.urlopen(
            'https://fapi.binance.com/fapi/v1/ticker/price?symbol=BTCUSDT',
            timeout=4, context=_ctx2).read())['price'])
    except Exception:
        _btc_live = 0

    _btc_wall_num = float(btc_wall.replace(',','')) if btc_wall else 0
    _btc_pool_num = float(btc_pool.replace(',','')) if btc_pool else 0

    if _btc_live > 0 and _btc_wall_num > 0 and _btc_pool_num > 0:
        _to_wall = (_btc_wall_num - _btc_live) / _btc_live * 100
        _to_pool = (_btc_live - _btc_pool_num) / _btc_live * 100
        _KL_LOGIC = [
            (f'当前BTC距压力 +{_to_wall:.1f}%，距支撑 -{_to_pool:.1f}%。\n'
             f'🚧 压力更近 → 反弹空间有限，空单机会优先\n'
             f'🛡️ 支撑更近 → 下方猎杀逻辑，等插针止损扫完再看多'
             if _to_wall < _to_pool else
             f'当前BTC距支撑 -{_to_pool:.1f}%，距压力 +{_to_wall:.1f}%。\n'
             f'🛡️ 支撑更近 → 先看下方支撑能不能守住\n'
             f'🚧 压力较远 → 多头空间相对充裕，守支撑可试多'),
            (f'压力和支撑之间 {_to_wall+_to_pool:.1f}% 的区间。\n'
             f'区间里做单=在无人区搏方向，盈亏比天然吃亏。\n'
             f'等哪一边先被触碰，跟那边走。'),
            (f'大多数人在中间位置博方向，聪明的钱在这两个价位等猎杀。\n'
             f'BTC现在离压力 +{_to_wall:.1f}%、离支撑 -{_to_pool:.1f}%——方向还没选好。'),
        ]
    else:
        _KL_LOGIC = [
            f'🚧 压力 = 空头止损密集区，价格一到容易被猎杀后反弹。\n🛡️ 支撑 = 多头止损密集区，跌到这里容易一插再拉。',
            f'两个价位之间是无人区，在这里做单盈亏比天然不占优——等边界。',
            f'大多数人在中间位置博方向，聪明的钱在等这两个价位出信号。',
        ]
    _KL_VIP = ['', '', '']  # [2026-11-28 苏摩111] 自动帖不加VIP引流，防限流
    _opener = _KL_OPENERS[int(_tkl.time()//3600) % len(_KL_OPENERS)]
    _logic  = _KL_LOGIC[int(_tkl.time()//7200) % len(_KL_LOGIC)]
    _vip    = _KL_VIP[int(_tkl.time()//7200) % len(_KL_VIP)]

    content = (
        f"{_opener}\n\n"
        f"📍 {now_cst} CST\n\n"
        f"BTC ${btc_price}\n"
        f"  🔴 压力 ${btc_wall}  |  🟢 支撑 ${btc_pool}\n\n"
        f"ETH ${eth_price}\n"
        f"  🔴 压力 ${eth_wall}  |  🟢 支撑 ${eth_pool}\n\n"
        f"{_logic}\n"
        f"{_vip}\n\n"
        f"你今天会在哪里进场？评论 A（等压力反空）B（等支撑做多）C（继续观望）\n\n"
        f"关注我，每晚21:00直播+SMC教学\n"
        f"\n"
        f"🌿 姓赵不宣 | 仅供参考\n"
        f"$BTC $ETH #BTC #ETH #合约交易"
    )

    key = _get_sq_key('auto_post')
    r = _post(content, key)
    if r.get('code') == '000000' or 'data' in r:
        print(f'[key_levels] 发帖成功 ✅ {now_cst}')
    else:
        print(f'[key_levels] 失败: {r}')


if __name__ == '__main__':
    main()
