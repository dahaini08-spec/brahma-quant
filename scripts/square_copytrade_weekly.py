#!/usr/bin/env python3
"""
square_copytrade_weekly.py — 跟单周报自动发布 [2026-11-10 苏摩111]

每周五UTC09:00=北京17:00发布
核心：96.97%胜率+连续创新高=最强转化素材
"""
import sys, json, time, re
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'scripts' / 'square'))

CST = timezone(timedelta(hours=8))
LOG_FILE = BASE / 'data' / 'square_post_log.jsonl'
API_KEY  = 'd9f19e3f6ba3480584db27b09bec0f27'
API_URL  = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'

# 跟单数据（每周更新，从截图读入）
# 格式：手动更新或从API读取
COPYTRADE_DATA_FILE = BASE / 'data' / 'copytrade_weekly.json'

DEFAULT_DATA = {
    "week": "11/04-11/10",
    "win_rate": 96.97,
    "total_trades": 33,
    "win_trades": 32,
    "monthly_roi": 91.98,
    "monthly_pnl": 3547,
    "max_drawdown": 29.63,
    "aum": 48696,
    "followers": 38,
    "max_followers": 200,
    "zero_liquidation": True,
    "copytrade_link": "https://app.binance.com/zh-CN/mp/qr/Rkeb3fGn",
}


def load_data() -> dict:
    try:
        if COPYTRADE_DATA_FILE.exists():
            d = json.loads(COPYTRADE_DATA_FILE.read_text(encoding='utf-8'))
            return d
    except Exception:
        pass
    return DEFAULT_DATA


def already_this_week() -> bool:
    try:
        week_start = datetime.now(CST)
        week_start = week_start - timedelta(days=week_start.weekday())
        week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0)
        ws_ts = week_start.timestamp()
        with open(LOG_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    if d.get('post_type') != 'copytrade_weekly':
                        continue
                    if float(d.get('ts', 0)) >= ws_ts:
                        return True
                except Exception:
                    pass
        return False
    except Exception:
        return False


def build_content(data: dict) -> str:
    win_rate    = data['win_rate']
    total       = data['total_trades']
    wins        = data['win_trades']
    roi         = data['monthly_roi']
    pnl         = data['monthly_pnl']
    dd          = data['max_drawdown']
    aum         = data['aum']
    followers   = data['followers']
    max_f       = data['max_followers']
    remaining   = max_f - followers
    link        = data['copytrade_link']
    week        = data.get('week', '')

    # 复利计算
    calc_1k  = round(1000 * roi / 100)
    calc_5k  = round(5000 * roi / 100)
    calc_10k = round(10000 * roi / 100)

    content = f"""📊 跟单周报 | {week}

{total}笔单。{wins}笔盈利。{total - wins}笔未盈利。

胜率  {win_rate:.2f}%
月收益 +{roi:.2f}%
月盈亏 +${pnl:,}
最大回撤 {dd:.2f}%
强平次数 0次

━━ 如果你上个月在跟单 ━━

1,000U → +{calc_1k:,}U → 变成{1000+calc_1k:,}U
5,000U → +{calc_5k:,}U → 变成{5000+calc_5k:,}U
10,000U → +{calc_10k:,}U → 变成{10000+calc_10k:,}U

这不是承诺，是过去30天的真实轨迹。

━━ 关于最大回撤 {dd:.2f}% ━━

有人问我：{dd:.2f}%的回撤是怎么来的？

这是系统在下跌行情中正常运行的浮亏。
它没有触及止损，它按计划持仓，
然后从回撤中恢复，继续创新高。

{dd:.2f}%的回撤，配合96.97%的胜率——
这是一个有风控意识的系统，不是0风险的谎言。

━━ 现在的状态 ━━

AUM ${aum:,}
跟单用户 {followers}/{max_f}人
剩余名额 {remaining}个

👉 立即跟单：{link}
最小10 USDT · 随时退出 · 无锁仓期

你最在意带单员的哪个数据？
评论 A（胜率）B（最大回撤）C（月收益率）D（样本笔数）

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 仅供参考
$BTC $ETH #BTC #ETH #合约交易 #永续合约"""

    return content


def post(content: str) -> dict:
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    body = json.dumps({'bodyTextOnly': content}).encode('utf-8')
    req = urllib.request.Request(API_URL, data=body, headers={
        'X-Square-OpenAPI-Key': API_KEY,
        'Content-Type': 'application/json',
        'clienttype': 'binanceSkill',
    }, method='POST')
    with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
        return json.loads(r.read())


def log_post(content: str, resp: dict):
    try:
        entry = {
            'ts': time.time(),
            'post_type': 'copytrade_weekly',
            'post_id': resp.get('data', {}).get('id', 0),
            'chars': len(content),
            'preview': content[:120].replace('\n', ' '),
        }
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except Exception as e:
        print(f'[WARN] log失败: {e}', file=sys.stderr)


def run(dry_run=False, force=False):
    if already_this_week() and not force and not dry_run:
        print('[copytrade_weekly] 本周已发，HEARTBEAT_OK')
        return

    data = load_data()
    content = build_content(data)
    tags = re.findall(r'#\S+', content)
    print(f'[copytrade_weekly] 字数:{len(content)} 标签:{len(tags)}')

    if dry_run:
        print(content)
        return

    try:
        resp = post(content)
        if resp.get('code') == '000000':
            pid = resp.get('data', {}).get('id', 0)
            link = resp.get('data', {}).get('shareLink', '')
            print(f'[copytrade_weekly] ✅ id={pid} {link}')
            log_post(content, resp)
        else:
            print(f'[copytrade_weekly] ❌ {resp}')
    except Exception as e:
        print(f'[copytrade_weekly] ❌ {e}')


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--force', action='store_true')
    args = p.parse_args()
    run(dry_run=args.dry_run, force=args.force)
