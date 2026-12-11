#!/usr/bin/env python3
"""
square_morning_macro.py — 每日宏观一句话 [2026-11-10 苏摩111]

定位：极简高频触达，北京08:00发布
策略：一个数字 + 一句判断 + 一个选项
目标：日均+1条，建立「每天早上看姓赵不宣」的习惯
"""
import sys, json, time, random, re
from pathlib import Path
from datetime import datetime, timezone, timedelta

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'scripts' / 'square'))

CST = timezone(timedelta(hours=8))

API_KEY = 'd9f19e3f6ba3480584db27b09bec0f27'
API_URL = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'
LOG_FILE = BASE / 'data' / 'square_post_log.jsonl'
DEDUP_FILE = BASE / 'data' / 'square_post_dedup.json'


def _already_posted_today() -> bool:
    """今日是否已发morning_macro"""
    try:
        today = datetime.now(CST).strftime('%Y-%m-%d')
        if not LOG_FILE.exists():
            return False
        with open(LOG_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    if d.get('post_type') != 'morning_macro':
                        continue
                    ts = float(d.get('ts', 0))
                    post_day = datetime.fromtimestamp(ts, tz=CST).strftime('%Y-%m-%d')
                    if post_day == today:
                        return True
                except Exception:
                    pass
        return False
    except Exception:
        return False


def _fetch_macro() -> dict:
    """拉取BTC/ETH/DXY基础数据"""
    import urllib.request, ssl
    ctx = ssl.create_default_context()

    def fapi(ep, params=''):
        url = f'https://fapi.binance.com{ep}{"?" + params if params else ""}'
        try:
            return json.loads(urllib.request.urlopen(url, timeout=6, context=ctx).read())
        except Exception:
            return {}

    btc = fapi('/fapi/v1/ticker/24hr', 'symbol=BTCUSDT')
    eth = fapi('/fapi/v1/ticker/24hr', 'symbol=ETHUSDT')
    fr_btc = fapi('/fapi/v1/premiumIndex', 'symbol=BTCUSDT')
    lsr = fapi('/futures/data/globalLongShortAccountRatio', 'symbol=BTCUSDT&period=1h&limit=1')

    return {
        'btc_price': float(btc.get('lastPrice', 0)),
        'btc_chg':   float(btc.get('priceChangePercent', 0)),
        'eth_price': float(eth.get('lastPrice', 0)),
        'eth_chg':   float(eth.get('priceChangePercent', 0)),
        'fr':        float(fr_btc.get('lastFundingRate', 0)) * 100,
        'lsr_long':  float(lsr[0].get('longAccount', 0)) * 100 if lsr else 0,
    }


def _build_content(data: dict) -> str:
    """生成每日一句话帖子"""
    btc_p = data['btc_price']
    btc_c = data['btc_chg']
    eth_p = data['eth_price']
    eth_c = data['eth_chg']
    fr    = data['fr']
    lsr_l = data['lsr_long']

    now_str = datetime.now(CST).strftime('%m/%d')

    # ── 核心判断句：根据数据选最强信号 ──
    if fr > 0.05:
        core = f'今天FR {fr:.4f}%——多头在付保险费。很多人忽视这个数字，但它才是决定你能不能拿住多单的关键。'
        signal = 'FR偏高'
    elif fr < -0.02:
        core = f'今天FR转负了，{fr:.4f}%。空头在付保险费——这种时候大多数人还在等跌，但轧空的引线可能已经点燃了。'
        signal = 'FR负值'
    elif lsr_l > 72:
        # [2026-11-30 苏摩111 P1] 连续相同值差异化叙事
        try:
            import json as _jm2
            from pathlib import Path as _Pm2
            _lsr_hp = _Pm2('data/morning_lsr_history.json')
            _hist = json.loads(_lsr_hp.read_text()) if _lsr_hp.exists() else []
            _consec = sum(1 for v in reversed(_hist[-5:]) if abs(v - lsr_l) < 3)
            _hist.append(lsr_l); _hist = _hist[-7:]
            _lsr_hp.write_text(json.dumps(_hist))
        except Exception:
            _consec = 0
        if _consec >= 2:
            core = (f'散户多头已连续{_consec+1}天维持在{lsr_l:.0f}%附近。'
                    f'主力在等散户彻底站好队，然后一次性清场——连续拥挤越久，清场力度越大。')
        else:
            core = f'今天散户多头比例 {lsr_l:.0f}%。超过70%意味着什么？意味着绝大多数人站在同一边——主力最喜欢的猎杀场景。'
        signal = '多头拥挤'
    elif lsr_l < 45:
        core = f'今天散户多头比例降到 {lsr_l:.0f}%。这是少有的多空均衡状态——意味着市场共识分歧最大，往往是方向变化前的信号。'
        signal = '多空均衡'
    elif abs(btc_c) > 3:
        direction = '涨' if btc_c > 0 else '跌'
        signal = f'BTC大{direction}'
        # [2026-12-11 苏摩111 P0] 大涨/大跌场景升级：KOL反直觉开场，不是播报员
        import time as _mt2
        if btc_c < -3:  # 大跌
            _big_drop_openers = [
                f'BTC今天跌了{abs(btc_c):.1f}%，${btc_p:,.0f}。这种时候所有人都在想抄底——但历史规律告诉我，第一根大阴线之后通常还有第二根。',
                f'BTC ${btc_p:,.0f}，单日-{abs(btc_c):.1f}%。跌了就慌，涨了就追——这是散户亏钱的完整流程。我的操作在下面。',
                f'BTC跌了{abs(btc_c):.1f}%。很多人现在在问我：该不该抄底。我的答案：先看清楚谁在卖，再决定要不要接。',
                f'今天BTC大跌{abs(btc_c):.1f}%，${btc_p:,.0f}。我不追空，也不抄底——等市场告诉我谁赢了，我再动。',
            ]
            _idx2 = int(_mt2.time() // 86400) % len(_big_drop_openers)
            core = _big_drop_openers[_idx2]
        else:  # 大涨
            _big_pump_openers = [
                f'BTC今天涨了{btc_c:.1f}%，${btc_p:,.0f}。涨的时候最危险的操作是：看着别人赚钱然后追进去。',
                f'BTC ${btc_p:,.0f}，单日+{btc_c:.1f}%。散户开始FOMO了——这是我最谨慎的时候，不是最乐观的时候。',
                f'今天BTC拉了{btc_c:.1f}%。好消息是方向对了。坏消息是：这种速度拉上去的，往往也是最快回来的。',
                f'BTC涨了{btc_c:.1f}%，很多人在追。我的原则：没有回踩确认的突破，不加仓，只看。',
            ]
            _idx2 = int(_mt2.time() // 86400) % len(_big_pump_openers)
            core = _big_pump_openers[_idx2]
    else:
        # 默认：每日价位提示
        # [2026-12-11 苏摩111 P0] 反直觉开场轮转库，替代固定公式句
        # 根因: 每天同一句话读者视觉疲劳，KOL反直觉维度0分
        import time as _mt
        _morning_openers = [
            f'BTC ${btc_p:,.0f}，散户{btc_lsr:.0f}%多头——主力最喜欢的猎杀环境正在成型。今天最危险的操作是追多。',
            f'昨晚到现在BTC ${btc_p:,.0f}。涨了还是跌了不重要，重要的是：持仓的人有没有在对的方向。',
            f'BTC ${btc_p:,.0f}，今天早盘我只关注一件事：有没有人在上方放止损等着被扫。',
            f'今天早上我打开盘面，BTC ${btc_p:,.0f}。先说结论：方向没变，但入场时机不是现在。',
            f'BTC ${btc_p:,.0f}，ETH ${eth_p:,.0f}。两个盘子，散户多头比例都超过60%——这不是看多的信号，这是猎场已经准备好的信号。',
            f'BTC ${btc_p:,.0f}开盘。我今天只说一句话：在你想追多的时候，先看看止损放在哪里。',
        ]
        _opener_idx = int(_mt.time() // 86400) % len(_morning_openers)
        hooks = [
            _morning_openers[_opener_idx],
            f'今天最值得盯的不是BTC涨跌，而是它停在哪里——${btc_p:,.0f}这个位置上方的止损密度，决定了下一波方向。',
            f'今天什么信号都没触发，系统判断等待。这是一条很无聊的帖子——但做合约，「今天不做」才是最难学会的技能。',
        ]
        core = random.choice(hooks)
        signal = '日常观察'

    # ── 互动选项（每天换） ──
    day_of_week = datetime.now(CST).weekday()
    # [2026-11-30 苏摩111] 升级：混合价位型+情感型互动，每天轮转
    hooks = [
        f'BTC ${btc_p:,.0f}，你今天是多是空？评论 A（做多，等支撑）B（做空，等反弹）C（空仓等信号）',
        '今天最让你纠结的是什么？评论 A（想进场但信号不确定）B（有仓位不知道该不该加）C（昨天亏了要不要追回）',
        f'今天BTC ${btc_p:,.0f}——散户{lsr_l:.0f}%多头，你站哪边？评论 A（跟多数人做多）B（逆势做空）C（观望）',
        '合约里最难的是什么？评论 A（进场时机）B（止损纪律）C（持仓心态）D（认识自己）',
        f'BTC ${btc_p:,.0f}这个位置，你觉得接下来会怎么走？评论 A（继续跌到支撑）B（先反弹再说）C（今天横盘）',
        f'今天FR {fr:.4f}%，散户{lsr_l:.0f}%多头——你怎么看？评论 A（要猎杀了，做空）B（散户错了，做多）C（等信号）',
        '你上一笔单是赢还是亏？评论 A（赢了，按计划）B（赢了，靠运气）C（亏了，止损了）D（亏了，扛着没走）',
    ]
    interaction = hooks[day_of_week % len(hooks)]

    # [2026-11-28 苏摩111] 排版升级：数据卡片化+核心信号突出
    _btc_arrow = '📈' if btc_c > 0 else '📉'
    _eth_arrow = '📈' if eth_c > 0 else '📉'
    _lsr_signal = '⚠️ 散户过度拥挤' if lsr_l > 70 else ('📊 多空均衡' if lsr_l > 45 else '🔵 空头主导')
    content = f"""🌅 {now_str} | 早安信号

{core}

─────────────────────
{_btc_arrow} BTC   ${btc_p:,.0f}   {btc_c:+.2f}%
{_eth_arrow} ETH   ${eth_p:,.0f}   {eth_c:+.2f}%
💰 资金费率  {fr:.4f}%
👥 散户多头  {lsr_l:.0f}%  {_lsr_signal}
─────────────────────

{interaction}

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 仅供参考
$BTC $ETH #BTC #ETH #合约交易 #永续合约"""

    return content


def _post(content: str) -> dict:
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


def _log(content: str, resp: dict):
    try:
        entry = {
            'ts': time.time(),
            'post_type': 'morning_macro',
            'post_id': resp.get('data', {}).get('id', 0),
            'chars': len(content),
            'preview': content[:120].replace('\n', ' '),
        }
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except Exception as e:
        print(f'[WARN] log失败: {e}', file=sys.stderr)


def run(dry_run=False):
    if _already_posted_today() and not dry_run:
        print('[morning_macro] 今日已发，HEARTBEAT_OK')
        return

    data = _fetch_macro()
    if not data.get('btc_price'):
        print('[morning_macro] 数据拉取失败，跳过')
        return

    content = _build_content(data)
    tags = re.findall(r'#\S+', content)
    coins = re.findall(r'\$[A-Z]+', content)
    print(f'[morning_macro] 字数:{len(content)} 标签:{len(tags)} 币:{coins}')

    if dry_run:
        print(content)
        return

    # [设计院 2026-11-18 苏摩111] 三重防护接入 (morning_macro)
    # ① fapi价格核验 ② 梵天术语拦截 ③ 姓赵不宣口味
    try:
        import sys as _gs; _gs.path.insert(0, str(__import__('pathlib').Path(__file__).parent / 'square'))
        from square_post_guard import guard_before_post as _gbp
        _go, _gr, _gd = _gbp(content, sym='BTC', check_state_freshness=False)
        if not _go:
            print(f'[morning_macro] 三重防护拦截: {_gr}')
            try:
                _gs.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
                from push_hub import push_jarvis as _pj
                _pj(f'⚠️ [morning_macro三重防护] {_gr}\n预览: {content[:150]}', priority='P1')
            except Exception: pass
            return
        _sw = _gd.get('ip', {}).get('warnings', [])
        if _sw: print(f'[morning_macro] 软警告: {_sw}')
    except ImportError:
        print('[WARN] square_post_guard未安装，跳过三重防护')

    try:
        resp = _post(content)
        if resp.get('code') == '000000':
            post_id = resp.get('data', {}).get('id', 0)
            link = resp.get('data', {}).get('shareLink', '')
            print(f'[morning_macro] ✅ 发布成功 id={post_id} {link}')
            _log(content, resp)
        else:
            print(f'[morning_macro] ❌ API错误: {resp}')
    except Exception as e:
        print(f'[morning_macro] ❌ 异常: {e}')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    run(dry_run=args.dry_run)
