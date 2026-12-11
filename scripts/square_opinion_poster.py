#!/usr/bin/env python3
"""
square_opinion_poster.py — 每日「我的判断」观点帖 [2026-10-04 苏摩111 P1]
=========================================================================
定位: 与战场报告「等结构确认」的数据帖区分
     这条帖有明确观点——姓赵不宣今天的判断是什么
触发: cron 每日 15:00 UTC (北京23:00，收盘前最后判断)
内容: 当日BTC/ETH走势判断 + 个人观点 + 明日预判
"""
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留

import json, sys, ssl, time, hashlib, urllib.request, random
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'scripts' / 'square'))

CST   = timezone(timedelta(hours=8))
DEDUP = BASE / 'data' / 'square_post_dedup.json'
LOG   = BASE / 'data' / 'square_post_log.jsonl'
LATEST = BASE / 'data' / 'auto_analysis_latest.json'

from square_key_router import get_square_key as _gsk
SQUARE_KEY = _gsk('auto_post')  # KEY_0 姓赵不宣
SQUARE_URL = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'
_ctx = ssl.create_default_context()

# [2026-12-11 苏摩111 P0] 开场库升级：反直觉+数据锚定，替代套路感opener
# 注意：这些是模板，实际使用时{btc_p}/{lsr}等会在build_opinion里动态替换
_OPINION_OPENERS = [
    '今天数据和直觉打架，我选择相信数据。',
    '大多数人今天在看涨，我来说说为什么我在等。',
    '数据说等，很多人问为什么不动——因为在低确定性的盘面里，空仓就是最好的仓位。',
    '今天说一件没人注意到的事：FR连续负值，空头一直在付保险费——这代表什么？',
    '我的操作和系统信号一致，但理由和大多数人不一样。',
    '今天最重要的不是涨跌，是谁在这个价格里输了钱。',
]

_CLOSERS = [
    # [2026-10-20 苏摩111] 新规则升级：强迫 A/B/C 选择，每条评论进入互动奖励金奖励池
    '你今天的判断和我一样吗？评论 A（一致，也在等）B（不一致，我已进场）C（方向相反）——选B或C的说说你的逻辑。',
    '你现在是如何操作的？评论 A（空仓等信号）B（已持仓，等视）C（刚开仓）——说真实数字，不评判。',
    '明天我会公布结果。你觉得这周会先动哪边？评论 A（先破上方）B（先破下方）C（继续横盘）',
    '我说了我的，你说说你的——评论说一个价位，一个方向，一个理由。',
]

def load_analysis():
    try:
        d = json.loads(LATEST.read_text())
        out = d.get('output', '')
        import re
        result = {}
        for sym in ['BTC', 'ETH']:
            m = re.search(rf'梵天\d+维.+?\| {sym}.*?基准\$([0-9,]+)', out)
            price = float(m.group(1).replace(',','')) if m else 0
            regime_m = re.search(rf'梵天\d+维.+?\| {sym}.+?(CHOP_MID|BULL_TREND|BEAR_TREND|BEAR_RECOVERY|BEAR_EARLY)', out[out.find(f'| {sym}'):out.find(f'| {sym}')+3000] if f'| {sym}' in out else out)
            regime = regime_m.group(1) if regime_m else 'CHOP_MID'
            bias_m = re.search(r'交易员大脑[=：]\s*(SHORT|LONG|WATCH|WAIT)', out[out.find(f'| {sym}'):out.find(f'| {sym}')+3000] if f'| {sym}' in out else out)
            bias = bias_m.group(1) if bias_m else 'WATCH'
            result[sym] = {'price': price, 'regime': regime, 'bias': bias}
        return result
    except Exception as e:
        print(f'[opinion] 数据读取失败: {e}')
        return {}

def build_opinion_post(data: dict) -> str:
    btc = data.get('BTC', {})
    eth = data.get('ETH', {})
    date_s = datetime.now(CST).strftime('%m/%d')

    regime_cn = {
        'BULL_TREND': '牛市趋势', 'BEAR_TREND': '熊市趋势',
        'CHOP_MID': '震荡整理', 'BEAR_RECOVERY': '熊市反弹',
        'BEAR_EARLY': '熊市初期',
    }
    bias_cn = {'LONG': '看多', 'SHORT': '看空', 'WATCH': '观望', 'WAIT': '等待'}

    btc_r = regime_cn.get(btc.get('regime',''), '震荡')
    eth_r = regime_cn.get(eth.get('regime',''), '震荡')
    btc_b = bias_cn.get(btc.get('bias',''), '观望')
    eth_b = bias_cn.get(eth.get('bias',''), '观望')

    opener = random.choice(_OPINION_OPENERS)

    # 生成观点段
    if btc.get('bias') == 'SHORT' and eth.get('bias') == 'SHORT':
        opinion = (
            f'BTC和ETH今天都偏空。\n'
            f'我的判断是：空头占优，但不是暴跌的结构。'
            f'更像是主力在高位慢慢出货，价格会一级一级往下走，而不是一根大阴线砸下去。\n'
            f'做空的话，我会等反弹到止损墙附近，收阴确认再入——不抢跑。\n'
            f'明天继续观察OI是否继续下降，下降=空头确认；反弹=小心轧空。'
        )
    elif btc.get('bias') == 'LONG' and eth.get('bias') == 'LONG':
        opinion = (
            f'BTC和ETH今天都偏多。\n'
            f'我的判断是：多头结构在，但散户情绪已经偏乐观了，这时候追多要小心。\n'
            f'真正的机会在回调，不在追高。'
            f'等价格回踩支撑池，1H收阳确认再考虑入场。\n'
            f'明天关注量能，放量上涨=多头真实；缩量上涨=小心假突破。'
        )
    elif btc.get('bias') != eth.get('bias'):
        opinion = (
            f'BTC和ETH今天方向分歧——一个偏多，一个偏空。\n'
            f'我的判断是：这种分歧通常是趋势切换前的信号。'
            f'不是两个都做，而是哪个先出结构就跟哪个。\n'
            f'在分歧确认之前，我选择等待——分歧盘面里强行入场，盈亏比不合算。\n'
            f'明天看哪个先突破，跟突破方向走。'
        )
    else:
        # [2026-10-11 苏摩111] CHOP_MID分支注入当日实时价位，每天数字不同正文就差异化
        # 不再7天重复「主力在用震荡清洗浮动筹码」同一段话
        _btc_price = btc.get('price', 0)
        _dynamic_signal = ''
        if _btc_price > 0:
            _up = _btc_price * 1.015
            _dn = _btc_price * 0.985
            _dynamic_signal = f'\n\u4eca天我在等的具体信号：BTC能否突破${_up:,.0f}确认多，或者破${_dn:,.0f}确认空。'
        # [2026-11-22 苏摩111] 震荡行情轮转观点库5条，根治「主力在用震荡清洗浮动筹码」重复问题
        import random as _rand_op
        _WAIT_OPINIONS = [
            (f'今天两个盘子都在等。\n'
             f'我的判断是：没信号就是最强的信号。这种盘面最危险的操作不是做空，是手痒做多。\n'
             f'我现在的操作是：空仓。区间里做单，盈亏比天然吃亏，宁可等到边界再说。'
             f'{_dynamic_signal}'),
            (f'两个盘子今天都没给我进场的理由。\n'
             f'我的判断是：方向还没选好，BTC在积累能量。等哪一边先出量，我跟哪边——不猜。\n'
             f'今天最贵的操作是：乱动。我选择等。'
             f'{_dynamic_signal}'),
            (f'今天系统沉默，我也沉默。\n'
             f'市场在震荡消化，这是正常状态——主力不会天天给你信号。\n'
             f'我的操作：保持空仓，等待两侧任意一边突破成立再看。今天空仓不难，难的是方向出来时不追第一根K线。'
             f'{_dynamic_signal}'),
            (f'两个盘子都没给多信号，这说明什么？\n'
             f'说明机会还没到。做合约最大的损耗不是亏损，是在等待期的频繁试错。\n'
             f'我今天只做一件事：盯住关键价位，不到触发不动手。'
             f'{_dynamic_signal}'),
            (f'横盘比单边行情更难做——今天就是这种日子。\n'
             f'我的判断：结构没破坏，只是在修复。等修复完毕，下一波方向会很干脆。\n'
             f'现在进场是在替主力做他们还没打算做的事。我选择等。'
             f'{_dynamic_signal}'),
        ]
        # 用 day-of-hour 做索引，确保同一天多次发帖也能轮转不重复
        import time as _top_t
        _op_idx = int(_top_t.time() // 3600) % len(_WAIT_OPINIONS)
        opinion = _WAIT_OPINIONS[_op_idx]

    closer = random.choice(_CLOSERS)

    # [2026-11-28 苏摩111] 排版升级：标题+分隔线+金句块
    lines = [
        f'📌 {date_s} | 我的真实判断',
        '',
        opener,
        '',
        '─' * 18,
        '',
        opinion,
        '',
        '─' * 18,
        '',
        f'💬 {closer}',
        '',
        '关注我，每晚21:00直播+SMC教学',
        '',
        '🌿 姓赵不宣 | 仅供参考',
        '$BTC $ETH #BTC #ETH #合约交易 #永续合约',
    ]
    return '\n'.join(lines)

def is_duplicate(content):
    h = hashlib.md5(content[:200].encode()).hexdigest()[:12]
    try:
        d = json.loads(DEDUP.read_text(encoding='utf-8')) if DEDUP.exists() else {}
        return h in d and time.time() - d[h] < 86400
    except Exception: return False

def mark_posted(content):
    h = hashlib.md5(content[:200].encode()).hexdigest()[:12]
    try:
        d = json.loads(DEDUP.read_text(encoding='utf-8')) if DEDUP.exists() else {}
        d[h] = time.time()
        DEDUP.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
    except Exception: pass  # dedup/文件读取失败，安全降级

def post_to_square(content):
    # [2026-11-28 苏摩111] 统一VIP引流注入
    try:
        import sys as _s; _s.path.insert(0, str(BASE / 'scripts' / 'square'))
        from square_template import inject_vip_cta
        content = inject_vip_cta(content, post_type='opinion')
    except Exception: pass
    payload = json.dumps({'bodyTextOnly': content}).encode()
    req = urllib.request.Request(SQUARE_URL, data=payload,
        headers={'X-Square-OpenAPI-Key': SQUARE_KEY,
                 'Content-Type': 'application/json',
                 'clienttype': 'binanceSkill'})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=15, context=_ctx).read())
    except Exception as e:
        return {'error': str(e)}

def run(dry_run=False):
    data = load_analysis()
    if not data:
        print('[opinion] 无数据，跳过')
        return

    content = build_opinion_post(data)
    if is_duplicate(content):
        print('[opinion] 今日已发，HEARTBEAT_OK')
        return

    print(f'[opinion] 今日判断 ({len(content)}字)')
    if dry_run:
        print(content)
        print('[opinion DRY-RUN] ✅')
        return

    # [设计院 2026-11-18 苏摩111] 三重防护接入 (opinion)
    # ① fapi价格核验 ② 梵天术语拦截 ③ 姓赵不宣口味
    try:
        import sys as _gs; _gs.path.insert(0, str(__import__('pathlib').Path(__file__).parent / 'square'))
        from square_post_guard import guard_before_post as _gbp
        _go, _gr, _gd = _gbp(content, sym='BTC', check_state_freshness=False)
        if not _go:
            print(f'[opinion] 三重防护拦截: {_gr}')
            try:
                _gs.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
                from push_hub import push_jarvis as _pj
                _pj(f'⚠️ [opinion三重防护] {_gr}\n预览: {content[:150]}', priority='P1')
            except Exception: pass
            return
        # [2026-12-10 苏摩111 P0] 使用CTA补全版本
        content = _gd.get('patched_content', content)
        _sw = _gd.get('ip', {}).get('warnings', [])
        if _sw: print(f'[opinion] 软警告: {_sw}')
    except ImportError:
        print('[WARN] square_post_guard未安装，跳过三重防护')

    resp = post_to_square(content)
    if resp.get('code') == '000000' or resp.get('success'):
        pid = resp.get('data', {}).get('id', '')
        print(f'[opinion] ✅ 发布成功 id={pid}')
        mark_posted(content)
        with open(LOG, 'a') as f:
            f.write(json.dumps({
                'ts': time.time(), 'post_type': 'opinion',
                'id': pid, 'chars': len(content), 'preview': content[:200],
            }, ensure_ascii=False) + '\n')
    else:
        print(f'[opinion] ❌ {resp}')

if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    run(dry_run=ap.parse_args().dry_run)
