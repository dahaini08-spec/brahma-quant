#!/usr/bin/env python3
"""
宏观新闻监控 [P2-A 2026-12-03 苏摩111]
数据源: Binance官方公告 + Alternative.me恐贪指数
替代CryptoPanic（被Cloudflare屏蔽）
cron: every 15m (openclaw)
"""
import json, time, hashlib, urllib.request
from pathlib import Path

BASE       = Path(__file__).parent.parent
DATA       = BASE / 'data'
SEEN_FILE  = DATA / 'news_seen.json'
COOLDOWN   = 3600   # 同一新闻1H不重复
FG_COOL    = 7200   # 恐贪指数变化2H冷却

JARVIS_USER   = '73295708'
JARVIS_THREAD = '01a1ed80-5524-7065-b797-de90aba136ab'

# 关键词触发器（命中任一→推送）
KEYWORDS = [
    # 宏观
    'fed', 'rate', 'fomc', 'cpi', 'inflation', 'recession', 'interest',
    # 监管
    'sec', 'etf', 'approval', 'reject', 'ban', 'regulation', 'lawsuit',
    # 市场事件
    'hack', 'exploit', 'vulnerability', 'liquidation', 'crash', 'bankrupt',
    # 交易所
    'delist', 'suspend', 'halt', 'outflow', 'insolvent',
    # 新上币/重要变动
    'futures will launch', 'will list', 'will delist', 'margin call',
    # 大事件
    'emergency', 'warning', 'alert', 'major', 'critical',
]

def load_seen():
    try:
        return json.loads(SEEN_FILE.read_text())
    except Exception:
        return {}

def save_seen(s):
    SEEN_FILE.write_text(json.dumps(s, indent=2))

def get_price(sym):
    try:
        url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT'
        return float(json.loads(urllib.request.urlopen(url, timeout=4).read())['price'])
    except Exception:
        return 0.0

def push_msg(msg):
    try:
        import subprocess
        # [Fix-P0 2026-12-08 苏摩111] 直调openclaw CLI，不经过push_hub（防gateway重启中断）
        result = subprocess.run(
            ['openclaw', 'message', 'send',
             '--channel', 'jarvis',
             '-t', JARVIS_USER,
             '--thread-id', JARVIS_THREAD,
             '--message', msg],
            capture_output=True, text=True, timeout=15, cwd=str(BASE)
        )
        if result.returncode == 0:
            print(f'[news_monitor] 推送成功')
            return True
    except Exception:
        pass
    try:
        import requests as _r
        resp = _r.post('http://localhost:3000/api/message',
                      json={'message': msg,
                            'target': f'{JARVIS_USER}:thread:{JARVIS_THREAD}',
                            'channel': 'jarvis'},
                      timeout=10)
        return resp.status_code < 300
    except Exception as e:
        print(f'[news_monitor] 推送失败: {e}')
        return False

def classify_impact(title):
    t = title.lower()
    if any(w in t for w in ['delist', 'suspend', 'halt', 'hack', 'exploit', 'bankrupt', 'crash']):
        return '🔴 高风险', '偏空', 'P0'
    if any(w in t for w in ['etf', 'approval', 'list', 'futures will launch', 'earn']):
        return '🟢 利多', '偏多', 'P1'
    if any(w in t for w in ['fed', 'rate', 'fomc', 'cpi', 'sec', 'regulation', 'ban']):
        return '⚠️ 宏观', '不确定', 'P1'
    return '📰 普通', '中性', 'P2'

def check_binance_news(seen, now, btc_px, eth_px):
    """检查Binance官方公告"""
    pushed = 0
    try:
        url = 'https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&pageSize=20&pageNo=1'
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 BrahmaMonitor/1.0',
            'clienttype': 'web'
        })
        r = urllib.request.urlopen(req, timeout=8)
        d = json.loads(r.read())

        catalogs = d.get('data', {}).get('catalogs', [])
        articles = []
        for cat in catalogs:
            articles.extend(cat.get('articles', []))

        # 按时间排序，取最新
        articles.sort(key=lambda x: x.get('releaseDate', 0), reverse=True)

        for article in articles[:15]:
            title = article.get('title', '')
            art_id = str(article.get('id', ''))
            ts = article.get('releaseDate', 0) / 1000  # ms→s
            age_min = (now - ts) / 60

            # 只处理1H内的新闻
            if age_min > 60:
                continue

            # 关键词过滤
            title_lower = title.lower()
            matched = [kw for kw in KEYWORDS if kw in title_lower]
            if not matched:
                continue

            # 去重
            if art_id in seen and now - seen.get(art_id, 0) < COOLDOWN:
                continue

            impact, direction, priority = classify_impact(title)
            age_str = f'{age_min:.0f}min前' if age_min > 1 else '刚发布'

            msg = (
                f'{impact} Binance公告 | {priority}\n'
                f'📋 {title[:80]}\n'
                f'⏰ {age_str}\n'
                f'BTC ${btc_px:,.0f} | ETH ${eth_px:,.2f}\n'
                f'→ 市场影响方向：{direction}\n'
                f'关键词：{", ".join(matched[:3])}'
            )

            print(f'[news_monitor] 命中: {title[:50]}  ({age_str})')
            if push_msg(msg):
                seen[art_id] = now
                pushed += 1

    except Exception as e:
        print(f'[news_monitor] Binance公告获取失败: {e}')

    return pushed

def check_fear_greed(seen, now, btc_px):
    """检查恐贪指数大幅变化"""
    key = 'fg_index'
    try:
        url = 'https://api.alternative.me/fng/?limit=2'
        r = urllib.request.urlopen(url, timeout=5)
        d = json.loads(r.read())
        items = d.get('data', [])
        if len(items) < 2:
            return

        curr = int(items[0]['value'])
        prev = int(items[1]['value'])
        curr_label = items[0]['value_classification']
        delta = curr - prev

        # 变化超过10点且处于极端区域
        is_extreme = curr <= 20 or curr >= 80
        big_move = abs(delta) >= 10

        if not (is_extreme or big_move):
            return

        if now - seen.get(key, 0) < FG_COOL:
            return

        if curr <= 20:
            icon = '😱 极恐'
            direction = '历史上极恐=买入机会，但需确认底部'
        elif curr >= 80:
            icon = '🤑 极贪'
            direction = '极贪=市场过热，注意回调风险'
        elif delta >= 10:
            icon = '📈 情绪回暖'
            direction = '贪婪指数快速上升，风险偏好增加'
        else:
            icon = '📉 情绪降温'
            direction = '贪婪指数快速下降，市场趋于谨慎'

        msg = (
            f'{icon} 恐贪指数预警\n'
            f'当前: {curr} ({curr_label})  前日: {prev}  变化: {delta:+d}\n'
            f'BTC ${btc_px:,.0f}\n'
            f'→ {direction}'
        )

        print(f'[news_monitor] 恐贪指数触发: {curr} ({delta:+d})')
        if push_msg(msg):
            seen[key] = now

    except Exception as e:
        print(f'[news_monitor] 恐贪指数获取失败: {e}')

def main():
    now = time.time()
    seen = load_seen()

    btc_px = get_price('BTC')
    eth_px = get_price('ETH')

    n1 = check_binance_news(seen, now, btc_px, eth_px)
    check_fear_greed(seen, now, btc_px)

    save_seen(seen)

    if n1 == 0:
        print(f'[news_monitor] 无触发新闻 BTC=${btc_px:,.0f} ETH=${eth_px:,.2f}')

if __name__ == '__main__':
    main()
