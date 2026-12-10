#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
square_today_narrative.py — 当日统一叙事锁
[设计院封印 2026-11-17 苏摩111]

根因：square_deep_post 和 square_trade_loop 两套pipeline独立运行，
同一天可能发出方向矛盾的帖子，读者体验崩塌。

解决方案：
  - 本模块每天12:00 CST由 deep_post 写入 today_narrative.json
  - square_trade_loop / 其他发帖脚本发帖前调用 load_narrative() 读取
  - 若当日叙事已存在且方向不一致 → 拒绝发帖 / 附注说明

接入位置：
  - square_deep_post.py run() → after pack built → write_narrative(pack, content)
  - square_trade_loop.py _post_to_square() → check_narrative_consistency()
  - cron: 由 square-deep-post cron 自动触发（12:00 UTC = 20:00 CST）

NARRATIVE格式（data/today_narrative.json）：
{
  "date": "2026-11-17",
  "ts": 1731830400,
  "btc_bias": "LONG",        # LONG / SHORT / WAIT
  "eth_bias": "WAIT",
  "btc_key_up": 97000,       # 看多突破位
  "btc_key_down": 93000,     # 结构失效位
  "eth_key_up": 3200,
  "eth_key_down": 2800,
  "one_line": "BTC等触发不追涨，ETH结构未修复",
  "source": "deep_post"      # deep_post / manual
}
"""
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass

import json, re, time, os
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).resolve().parent.parent
NARRATIVE_FILE = BASE / 'data' / 'today_narrative.json'

CST = timezone(timedelta(hours=8))


def _today_cst() -> str:
    return datetime.now(CST).strftime('%Y-%m-%d')


def load_narrative() -> dict | None:
    """读取当日叙事锁，不存在或已过期返回None"""
    if not NARRATIVE_FILE.exists():
        return None
    try:
        d = json.loads(NARRATIVE_FILE.read_text())
        if d.get('date') != _today_cst():
            return None   # 已过期
        return d
    except Exception:
        return None


def write_narrative(pack: dict, draft_content: str, source: str = 'deep_post') -> dict:
    """
    从深度帖数据包 + 生成内容中提取当日叙事，写入 today_narrative.json。
    由 square_deep_post.run() 在 LLM 生成后调用。
    """
    narrative = {
        'date': _today_cst(),
        'ts': int(time.time()),
        'btc_bias': 'WAIT',
        'eth_bias': 'WAIT',
        'btc_key_up': 0,
        'btc_key_down': 0,
        'eth_key_up': 0,
        'eth_key_down': 0,
        'one_line': '',
        'source': source,
    }

    # 从梵天数据包提取方向
    for sym in ['BTC', 'ETH']:
        d = pack.get('symbols', {}).get(sym, {})
        if not d or 'error' in d:
            continue
        regime = d.get('regime', '')
        vip = d.get('vip_status', 'WAIT')
        # 从VIP状态+体制推断方向
        if vip == 'ENTER':
            bias = 'LONG' if 'LONG' in str(d.get('direction', '')) else 'SHORT'
        elif 'BEAR' in regime or 'SHORT' in regime:
            bias = 'SHORT'
        elif 'BULL' in regime or 'LONG' in regime:
            bias = 'LONG'
        else:
            bias = 'WAIT'
        narrative[f'{sym.lower()}_bias'] = bias

        # 关键价位提取（从VIP入场区/止损）
        key_up = d.get('liq_wall', 0) or d.get('entry_hi', 0)
        key_down = d.get('liq_pool', 0) or d.get('sl', 0)
        narrative[f'{sym.lower()}_key_up'] = int(key_up) if key_up else 0
        narrative[f'{sym.lower()}_key_down'] = int(key_down) if key_down else 0

    # 从生成内容提炼一句话叙事（取最后一个非签名非CTA句子）
    if draft_content:
        lines = [l.strip() for l in draft_content.split('\n') if l.strip()
                 and '姓赵不宣' not in l and '不是建议' not in l
                 and '直播' not in l and len(l) > 10]
        # 找有判断性词汇的句子
        for line in reversed(lines[-15:]):
            if any(w in line for w in ['等', '看', '判断', '方向', '破位', '支撑', '压力']):
                narrative['one_line'] = line[:60]
                break
        if not narrative['one_line'] and lines:
            narrative['one_line'] = lines[-1][:60]

    NARRATIVE_FILE.write_text(json.dumps(narrative, ensure_ascii=False, indent=2))
    print(f'[narrative] 写入当日叙事: BTC={narrative["btc_bias"]} ETH={narrative["eth_bias"]} | {narrative["one_line"][:40]}')
    return narrative


def check_narrative_consistency(post_content: str, sym: str) -> tuple[bool, str]:
    """
    检查即将发布的帖子方向是否与当日叙事锁一致。
    由 square_trade_loop._post_to_square 调用。

    返回 (consistent: bool, reason: str)
    """
    narrative = load_narrative()
    if not narrative:
        return True, 'no_narrative_today'  # 无叙事锁，放行

    sym_upper = sym.upper().replace('USDT', '')
    bias_key = f'{sym_upper.lower()}_bias'
    today_bias = narrative.get(bias_key, 'WAIT')

    if today_bias == 'WAIT':
        return True, f'today_bias=WAIT(passthrough)'

    # 检测帖子方向
    has_long_signal = any(w in post_content for w in ['多单', '做多', '看多', 'LONG'])
    has_short_signal = any(w in post_content for w in ['空单', '做空', '看空', 'SHORT'])

    if today_bias == 'LONG' and has_short_signal and not has_long_signal:
        reason = f'方向冲突: 当日叙事={today_bias} 但帖子含空单信号'
        print(f'[narrative] ⚠️ {reason}')
        return False, reason
    if today_bias == 'SHORT' and has_long_signal and not has_short_signal:
        reason = f'方向冲突: 当日叙事={today_bias} 但帖子含多单信号'
        print(f'[narrative] ⚠️ {reason}')
        return False, reason

    return True, f'consistent(today={today_bias})'


def validate_price_before_post(content: str, sym: str = 'BTC', threshold: float = 0.03) -> tuple[bool, str]:
    """
    [P0 2026-11-17 苏摩111] 叙事性价格核验
    发帖前从 fapi 拉实时价，对比正文中所有价格，最大偏差>threshold 则拒绝。

    注：square_trade_loop._post_to_square 已有8%门控（P0 11-15），
    本函数收紧为3%并覆盖 square_deep_post（深度帖此前无价格核验）。
    """
    import urllib.request, ssl as _ssl, json as _json
    sym_usdt = sym.upper().replace('USDT', '') + 'USDT'
    try:
        ctx = _ssl.create_default_context()
        live = float(_json.loads(urllib.request.urlopen(
            f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym_usdt}',
            timeout=5, context=ctx).read())['price'])
    except Exception as e:
        return True, f'price_fetch_failed({e}), passthrough'

    # [2026-12-10 苏摩111 P0] 加价格范围过滤，避免跨币种误判
    # 根因: 帖子含ETH价格$1,478，被当作BTC价格检查→偏差97%
    # 修复: 只检查合理范围内的价格（live±70%），过滤其他币种价格
    _all_prices = [
        float(p.replace(',', ''))
        for p in re.findall(r'\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)', content)
        if 100 < float(p.replace(',', '')) < 10_000_000
    ]
    # 只保留在实时价±70%范围内的价格（其余是其他币种或无关数字）
    prices_in_text = [p for p in _all_prices if live * 0.30 <= p <= live * 1.70]
    if not prices_in_text:
        return True, 'no_relevant_price_in_content'

    max_drift = max(abs(p - live) / live for p in prices_in_text)
    if max_drift > threshold:
        return False, (f'PRICE_DRIFT {sym}: 文案价格最大偏差 {max_drift*100:.1f}% > '
                       f'{threshold*100:.0f}% 阈值 | 实时=${live:,.0f}')
    return True, f'OK max_drift={max_drift*100:.1f}%'


if __name__ == '__main__':
    # 调试：打印当前叙事
    n = load_narrative()
    if n:
        print(json.dumps(n, ensure_ascii=False, indent=2))
    else:
        print(f'[{_today_cst()}] 无当日叙事（今日尚未运行deep_post）')
