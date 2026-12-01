#!/usr/bin/env python3
"""
昨日预测兑现追踪模块
[2026-12-01 苏摩111] 顶层落地：赵财神复盘→最强信任建立方式
功能：从square_post_log读取24h前的价位预测，与当前价对比，生成兑现句
"""
import json, time, re
from pathlib import Path

LOG_PATH = Path(__file__).parent.parent.parent / 'data' / 'square_post_log.jsonl'


def get_yesterday_prediction(sym: str = 'BTC') -> dict:
    """读取18~30h前的battlefield/deep_post里的价位预测"""
    cut_lo = time.time() - 30 * 3600
    cut_hi = time.time() - 18 * 3600
    posts = []
    if not LOG_PATH.exists():
        return {}
    for line in LOG_PATH.read_text(errors='ignore').splitlines():
        try:
            d = json.loads(line)
            ts = float(d.get('ts', 0))
            if cut_lo <= ts <= cut_hi and d.get('post_type') in ('battlefield', 'deep_post'):
                posts.append(d)
        except:
            pass
    if not posts:
        return {}
    p = sorted(posts, key=lambda x: x.get('ts', 0))[-1]
    preview = p.get('preview', '')
    # 提取价位
    wall = None
    pool = None
    m = re.search(r'压力[^\n$]*\$([\d,]+)', preview)
    if m:
        wall = float(m.group(1).replace(',', ''))
    m2 = re.search(r'支撑[^\n$]*\$([\d,]+)', preview)
    if m2:
        pool = float(m2.group(1).replace(',', ''))
    # emoji格式 🚧/🛡
    if not wall:
        m3 = re.search(r'🚧[^\n$]*\$([\d,]+)', preview)
        if m3:
            wall = float(m3.group(1).replace(',', ''))
    if not pool:
        m4 = re.search(r'🛡[^\n$]*\$([\d,]+)', preview)
        if m4:
            pool = float(m4.group(1).replace(',', ''))
    # 破X看多/看空格式
    if not wall:
        m5 = re.search(r'破\$([\d,]+)\s*看空', preview)
        if m5:
            wall = float(m5.group(1).replace(',', ''))
    if not pool:
        m6 = re.search(r'破\$([\d,]+)\s*看多', preview)
        if m6:
            pool = float(m6.group(1).replace(',', ''))
    return {
        'ts': p.get('ts', 0),
        'post_type': p.get('post_type', ''),
        'wall': wall,
        'pool': pool,
        'post_id': p.get('post_id', ''),
    }


def build_track_record_line(sym: str, current_price: float) -> str:
    """生成昨日预测兑现句（放在帖子开头，建立信任）
    仅当价位有效且价格有实质变化时才生成，避免每帖都出现
    """
    if current_price <= 0:
        return ''
    pred = get_yesterday_prediction(sym)
    if not pred:
        return ''
    wall = pred.get('wall')
    pool = pred.get('pool')
    ts   = pred.get('ts', 0)
    h_ago = (time.time() - ts) / 3600 if ts else 24
    time_str = f'{h_ago:.0f}h前'

    # 压力被突破
    if wall and wall > 0:
        pct = (current_price / wall - 1) * 100
        if pct > 1.0:
            return f'📌 {time_str}说的压力${wall:,.0f}，今天突破了，当前${current_price:,.0f}（+{pct:.1f}%）。预测兑现。'
        if abs(pct) <= 1.0:
            return f'📌 {time_str}说的压力${wall:,.0f}，当前${current_price:,.0f}正在测试这个位置。'

    # 支撑被跌穿
    if pool and pool > 0:
        pct = (current_price / pool - 1) * 100
        if pct < -1.0:
            return f'📌 {time_str}说的支撑${pool:,.0f}，今天跌破了，当前${current_price:,.0f}（{pct:.1f}%）。预测兑现。'
        if abs(pct) <= 1.0:
            return f'📌 {time_str}说的支撑${pool:,.0f}，当前${current_price:,.0f}正在测试这个位置。'

    return ''


if __name__ == '__main__':
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    for sym in ['BTC', 'ETH']:
        try:
            url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT'
            r = json.loads(urllib.request.urlopen(url, timeout=5, context=ctx).read())
            price = float(r['price'])
        except Exception as e:
            price = 0
            print(f'{sym}: 价格拉取失败 {e}')
            continue
        line = build_track_record_line(sym, price)
        print(f'{sym} ${price:,.0f}: {line or "(无昨日预测可兑现)"}')
