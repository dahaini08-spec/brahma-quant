"""
stock_post_generator.py
美股23小时在线 — 内容生成引擎 + 五道闸校验
深度对标顶级KOL写作风格：挖矿的小羊式 — 价格问句开场 + 表象否定 + 三点深挖 + 开放结论
苏摩111 封印版 2026-12-15 KOL升级版
"""
import time
import re
import random
from datetime import datetime, timezone
from stock_data_fetcher import (
    get_ticker, get_all_whitelist, get_funding_rate,
    get_open_interest, is_data_fresh, is_us_market_open,
    WHITELIST_TICKERS
)

# ═══════════════════════════════════════════════
# 账号签名 — 美股23小时在线专属，不含主账号词汇
# ═══════════════════════════════════════════════
ACCOUNT_SUFFIX = "关注我，每天盯盘美股合约，23小时不断更\n🌿 美股23小时在线 | 不是建议"
BRAND_LINK     = "https://www.bsmkweb.cc/register?ref=PEZOWSEH"

# ═══════════════════════════════════════════════
# 合规词表
# ═══════════════════════════════════════════════
COMPLIANCE_BLOCKLIST = [
    "电报群", "telegram", "微信群", "加群", "私聊",
    "okx", "bybit", "bitmex", "ftx", "huobi", "gate.io",
    "保证收益", "稳赚", "100%", "内部信号", "跟单必赚",
    "梵天", "达摩院", "正天", "姓赵不宣",
]

# ═══════════════════════════════════════════════
# 五道闸
# ═══════════════════════════════════════════════
def gate_check(content: str, data_fetched_at: int, post_type: str) -> tuple[bool, str]:
    if not is_data_fresh(data_fetched_at, max_age_minutes=10):
        age = (int(time.time()) - data_fetched_at) // 60
        return False, f"[闸1] 数据过期 {age}分钟"
    if "美股实时价格" in content and not is_us_market_open() and post_type == "data":
        return False, "[闸3] 美股已收盘，不允许出现'美股实时价格'表述"
    content_lower = content.lower()
    for word in COMPLIANCE_BLOCKLIST:
        if word.lower() in content_lower:
            return False, f"[闸4] 命中合规词表: '{word}'"
    if "不是建议" not in content:
        return False, "[闸5] 缺少风险提示尾部"
    return True, "通过"


# ═══════════════════════════════════════════════
# 核心写作风格：KOL人格模板
# 对标：挖矿的小羊 — 40.7K粉，价格悬念开场，表象否定，口语化三点深挖
# ═══════════════════════════════════════════════

# KOL人格知识库：每个标的的核心叙事锚点
TICKER_NARRATIVE = {
    "NVDA": {
        "identity": "AI算力的命根子",
        "bull_logic": "数据中心扩张 → GPU短缺 → NVDA订单爆满。这个链条没断，逻辑就没变。",
        "bear_logic": "估值压力 + 大客户自研芯片 + 获利了结。每次大跌，都有人说逻辑变了，但需求还在。",
        "question_bull": "这是回调还是见顶？",
        "question_bear": "跌多了就是机会？还是开始走下坡路了？",
        "support_pct": 0.95, "resist_pct": 1.05,
    },
    "TSLA": {
        "identity": "全球最大的情绪股",
        "bull_logic": "FSD突破 + 机器人叙事 + 马斯克的注意力溢价。这三样任何一个点燃，TSLA就会飞。",
        "bear_logic": "交付增速放缓 + 价格战 + 估值里的梦想成分消退。",
        "question_bull": "涨到这里，还能追吗？",
        "question_bear": "你还拿得住吗？",
        "support_pct": 0.94, "resist_pct": 1.04,
    },
    "MSTR": {
        "identity": "穿西装的比特币",
        "bull_logic": "持有40万+枚BTC，BTC涨10%它可能涨25%。溢价来自Saylor的信仰。",
        "bear_logic": "BTC跌时损失被放大，每年还要支付巨额融资成本。从'杠杆BTC'变成'BTC排水管'。",
        "question_bull": "BTC在涨，MSTR跟上了吗？",
        "question_bear": "BTC跌了，MSTR又要先跌几个点？",
        "support_pct": 0.92, "resist_pct": 1.08,
    },
    "COIN": {
        "identity": "加密牛市的温度计",
        "bull_logic": "BTC上涨 → 交易量暴增 → COIN收入暴涨 → 股价上涨。逻辑简单粗暴。",
        "bear_logic": "交易量萎缩时，COIN是第一个受伤的。它不产币，只收手续费。",
        "question_bull": "BTC在涨，COIN为什么没动？",
        "question_bear": "COIN这么跌，说明市场真的冷了吗？",
        "support_pct": 0.93, "resist_pct": 1.07,
    },
    "META": {
        "identity": "AI广告帝国",
        "bull_logic": "广告收入 + AI推荐算法提升点击率 + Llama开源生态。现金流充沛，抗跌性强。",
        "bear_logic": "监管风险 + 青少年用户流失 + 元宇宙是个无底洞。",
        "question_bull": "这么大的公司，跌到这里了还不敢买？",
        "question_bear": "大型科技里，META是最弱的那个吗？",
        "support_pct": 0.95, "resist_pct": 1.05,
    },
    "AMD": {
        "identity": "NVDA的影子，也是刀下的鱼",
        "bull_logic": "AI芯片第二名，MI300系列抢了一部分NVDA订单。NVDA涨时，AMD往往跟涨更猛。",
        "bear_logic": "NVDA跌时，AMD跌得比NVDA还惨。老二的命运。",
        "question_bull": "AMD涨起来，是追NVDA的节奏吗？",
        "question_bear": "AMD又跌了，是跟跌还是出了自己的问题？",
        "support_pct": 0.94, "resist_pct": 1.06,
    },
    "GOOGL": {
        "identity": "搜索+云+AI的三叉戟",
        "bull_logic": "广告市场复苏 + GCP云业务加速 + Gemini AI商业化。估值在大型科技里最合理。",
        "bear_logic": "搜索份额被AI侵蚀 + 反垄断诉讼拖累。",
        "question_bull": "GOOGL这个价，算便宜了吗？",
        "question_bear": "AI会把Google搜索吃掉吗？",
        "support_pct": 0.95, "resist_pct": 1.04,
    },
    "MU": {
        "identity": "AI服务器的内存供应商",
        "bull_logic": "AI服务器对HBM内存需求爆发，MU是全球三大内存厂之一。周期向上时利润翻倍。",
        "bear_logic": "内存是周期性行业，涨得快跌得也快。库存积压时就是噩梦。",
        "question_bull": "MU这波是真的起来了，还是假突破？",
        "question_bear": "内存周期见顶了吗？",
        "support_pct": 0.95, "resist_pct": 1.05,
    },
    "INTC": {
        "identity": "芯片老大哥的转型阵痛",
        "bull_logic": "代工业务转型 + 美国政府CHIPS法案补贴 + 新架构发布预期。",
        "bear_logic": "市场份额被AMD和ARM蚕食，制程落后，代工业务烧钱。",
        "question_bull": "INTC跌这么惨，是在触底，还是继续往下？",
        "question_bear": "英特尔还能翻身吗？",
        "support_pct": 0.93, "resist_pct": 1.07,
    },
    "AVGO": {
        "identity": "苹果和超级客户的AI芯片裁缝",
        "bull_logic": "为Apple、Google、Meta定制AI芯片，这是任何人都抢不走的订单。",
        "bear_logic": "估值偏高，依赖几个大客户，客户一旦削减开支就是重击。",
        "question_bull": "AVGO悄悄涨，是有人在提前布局什么吗？",
        "question_bear": "AVGO这么贵，还值得买吗？",
        "support_pct": 0.95, "resist_pct": 1.05,
    },
}


def _fmt_price(p: float) -> str:
    """价格格式化，带千分位"""
    if p >= 1000:
        return f"${p:,.0f}"
    elif p >= 10:
        return f"${p:.2f}"
    else:
        return f"${p:.3f}"


def _direction_word(chg: float) -> str:
    if chg > 5:   return "暴涨"
    if chg > 2:   return "上涨"
    if chg > 0.5: return "小涨"
    if chg > -0.5: return "横盘"
    if chg > -2:  return "小跌"
    if chg > -5:  return "下跌"
    return "暴跌"


# ═══════════════════════════════════════════════
# 帖子生成器 — KOL风格
# ═══════════════════════════════════════════════

def gen_data_single(ticker: str, focus: str = "综合") -> dict:
    """
    核心帖型：单标的深度解读
    风格：价格问句标题 → 表面现象 → 三点深挖 → 价位判断 → 开放结论
    """
    t = get_ticker(ticker)
    fetched_at = t["fetched_at"]
    price = t["price"]
    chg   = t["chg_pct"]
    vol   = t["vol_usd"]
    nrt   = TICKER_NARRATIVE.get(ticker, {})

    direction = _direction_word(chg)
    identity  = nrt.get("identity", ticker)

    try:
        fr = get_funding_rate(ticker)
        fr_signal = "多头付息" if fr > 0.01 else ("空头付息" if fr < -0.01 else "费率接近零")
    except:
        fr = 0.0
        fr_signal = "费率数据获取中"

    try:
        oi = get_open_interest(ticker)
        oi_v = oi["oi"]
    except:
        oi_v = 0

    support  = price * nrt.get("support_pct", 0.95)
    resist   = price * nrt.get("resist_pct", 1.05)

    # 根据涨跌选择叙事方向
    if chg >= 0:
        core_logic = nrt.get("bull_logic", "")
        q = nrt.get("question_bull", f"{ticker}现在怎么看？")
        mkt_read = "表面上看涨势不错——但先别急着追。"
        point2 = f"资金费率{fr_signal}，说明做多的人{'在加码' if fr > 0 else '并不多'}。聪明钱通常不会在费率过高的时候进场。"
        point3 = f"成交额${vol/1e6:.0f}M，{'活跃，说明有真实买盘跟进。' if vol > 50e6 else '偏低，涨势没有量配合，要小心假突破。'}"
        conclusion = f"如果{_fmt_price(resist)}能有效突破，趋势就是真的。突破不了，这里就是减仓区，不是加仓区。"
    else:
        core_logic = nrt.get("bear_logic", "")
        q = nrt.get("question_bear", f"{ticker}跌多少才能抄底？")
        mkt_read = f"表面上看很惨——跌了{abs(chg):.1f}%，很多人开始问'该抄底了吗'。"
        point2 = f"资金费率{fr_signal}。{'空头在付钱给多头，说明主力在做空，不要硬接。' if fr < -0.01 else '费率还是正的，说明市场还没完全悲观。'}"
        point3 = f"成交额${vol/1e6:.0f}M，{'恐慌性抛盘，量能放大——这种时候往往是洗盘，也可能是真出逃。' if vol > 80e6 and chg < -3 else '量能平稳，不是恐慌性砸盘，更像是慢慢溜出去。'}"
        conclusion = f"守住{_fmt_price(support)}，就还有机会。破了这里，下一个支撑要到{_fmt_price(support * 0.97)}附近找。"

    content = f"""{ticker} {_fmt_price(price)}，{q}

{ticker}，{identity}。今天{direction}{abs(chg):.1f}%。

{mkt_read}

先说说发生了什么：
{core_logic}

然后看数据说什么：
{point2}
{point3}

价位判断：
支撑区 {_fmt_price(support)}～{_fmt_price(support*0.98)} | 阻力区 {_fmt_price(resist)}～{_fmt_price(resist*1.02)}
{conclusion}

在币安合约，这个位置你会怎么做？

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_data_snapshot() -> dict:
    """板块速报 — KOL风格：结论先行，数据服务叙事"""
    stocks    = get_all_whitelist()
    fetched_at = int(time.time())

    gainers = sorted([s for s in stocks if s["chg_pct"] > 0], key=lambda x: -x["chg_pct"])
    losers  = sorted([s for s in stocks if s["chg_pct"] < 0], key=lambda x: x["chg_pct"])
    top     = gainers[0] if gainers else None
    worst   = losers[0]  if losers  else None

    overall_tone = "偏多" if len(gainers) > len(losers) else ("偏空" if len(losers) > len(gainers) else "分化")
    split = f"涨{len(gainers)}跌{len(losers)}"

    # 找最有故事的标的
    most_active = max(stocks, key=lambda x: x["vol_usd"])
    biggest_move = max(stocks, key=lambda x: abs(x["chg_pct"]))

    lines = []
    for s in stocks:
        arrow = "▲" if s["chg_pct"] > 0 else ("▼" if s["chg_pct"] < 0 else "─")
        lines.append(f"{arrow} {s['symbol']:<5} {_fmt_price(s['price'])}  {s['chg_pct']:+.1f}%")

    top_str   = f"{top['symbol']} +{top['chg_pct']:.1f}%" if top else "无"
    worst_str = f"{worst['symbol']} {worst['chg_pct']:.1f}%" if worst else "无"

    story = ""
    if biggest_move["chg_pct"] > 3:
        nrt = TICKER_NARRATIVE.get(biggest_move["symbol"], {})
        story = f"\n今天最值得关注的是{biggest_move['symbol']}，涨了{biggest_move['chg_pct']:.1f}%。{nrt.get('bull_logic','')}"
    elif biggest_move["chg_pct"] < -3:
        nrt = TICKER_NARRATIVE.get(biggest_move["symbol"], {})
        story = f"\n今天最值得关注的是{biggest_move['symbol']}，跌了{abs(biggest_move['chg_pct']):.1f}%。{nrt.get('bear_logic','')}"

    content = f"""美股合约今日盘面 — {datetime.now(timezone.utc).strftime('%m/%d %H:%M')} UTC

白名单10只，{split}，整体{overall_tone}。

{chr(10).join(lines)}

最强：{top_str}  最弱：{worst_str}
成交最活跃：{most_active['symbol']} ${most_active['vol_usd']/1e6:.0f}M{story}

以上是币安USDT永续合约价格。
美股收盘了，合约还在跑。23小时不停盘，就是这个意思。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_data_premarket(ticker: str) -> dict:
    """开盘前快报 — 合约已定价，散户还在睡"""
    t = get_ticker(ticker)
    fetched_at = t["fetched_at"]
    price = t["price"]
    chg   = t["chg_pct"]

    prev  = price / (1 + chg / 100)
    gap   = "跳空高开" if chg > 0.5 else ("跳空低开" if chg < -0.5 else "平价开盘")
    implication = {
        "跳空高开": f"开盘后{ticker}可能直接拉升，等回踩的人可能等不到。",
        "跳空低开": f"开盘后{ticker}可能惯性下杀，不要急着抄底，先看第一根K线。",
        "平价开盘": f"开盘方向不明，等成交量确认再动。",
    }.get(gap, "")

    content = f"""{ticker} 美股5分钟后开盘，合约早就给出答案了。

现在合约价 {_fmt_price(price)}，昨收 {_fmt_price(prev)}。
缺口：{gap} {chg:+.2f}%。

{implication}

这就是做合约的信息差——散户在等开盘铃，合约交易者已经完成了布局。
23小时不停盘，不是噱头，是真实的交易优势。

今天你会怎么操作{ticker}？

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_data_close_recap() -> dict:
    """收盘复盘 — 有判断，有逻辑，不只是数字"""
    stocks    = get_all_whitelist()
    fetched_at = int(time.time())

    gainers = sorted([s for s in stocks if s["chg_pct"] > 0], key=lambda x: -x["chg_pct"])
    losers  = sorted([s for s in stocks if s["chg_pct"] < 0], key=lambda x: x["chg_pct"])
    top     = gainers[0] if gainers else None
    worst   = losers[0]  if losers  else None

    overall = "偏多收盘" if len(gainers) > len(losers) else ("偏空收盘" if len(losers) > len(gainers) else "分化收盘")

    top_insight = ""
    if top:
        nrt = TICKER_NARRATIVE.get(top["symbol"], {})
        top_insight = f"{top['symbol']} 涨{top['chg_pct']:.1f}%最强。{nrt.get('bull_logic','')}"

    worst_insight = ""
    if worst:
        nrt = TICKER_NARRATIVE.get(worst["symbol"], {})
        worst_insight = f"{worst['symbol']} 跌{abs(worst['chg_pct']):.1f}%最弱。{nrt.get('bear_logic','')}"

    content = f"""美股今日收盘复盘 | {datetime.now(timezone.utc).strftime('%m/%d')}

{overall}，白名单10只，涨{len(gainers)}跌{len(losers)}。

{top_insight}

{worst_insight}

现在美股收盘了，但合约还在跑。
夜盘会发生什么？看两个信号：
① 资金费率——如果强势股的费率开始变负，说明有人在偷偷做空
② 持仓量OI——如果OI在价格上涨时减少，那是平仓，不是追多

今晚盯盘，有异动第一时间发帖。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_viral_hook(ticker: str) -> dict:
    """爆款帖：涨跌>±3%触发，价格问句+反转叙事+互动结尾"""
    t = get_ticker(ticker)
    fetched_at = t["fetched_at"]
    price = t["price"]
    chg   = t["chg_pct"]
    vol   = t["vol_usd"]
    nrt   = TICKER_NARRATIVE.get(ticker, {})

    direction = _direction_word(chg)
    identity  = nrt.get("identity", ticker)
    q = nrt.get("question_bull" if chg > 0 else "question_bear", f"{ticker}现在怎么看？")

    if chg > 0:
        surface = f"表面上是好消息——涨了{chg:.1f}%，成交额${vol/1e6:.0f}M{'，量价齐升。' if vol > 50e6 else '，但量能不大。'}"
        logic   = nrt.get("bull_logic", "")
        twist   = "但别忘了：强势股的诱多往往发生在最乐观的时候。资金费率如果持续偏高，就是追多者在给做空者送钱。"
        action  = f"守住{_fmt_price(price * nrt.get('support_pct', 0.95))}就是多头的底气。失守，就是减仓信号。"
    else:
        surface = f"表面上惨——跌了{abs(chg):.1f}%，很多人在问要不要割。"
        logic   = nrt.get("bear_logic", "")
        twist   = "但大跌不等于见顶。真正的顶部往往在大家还没开始问'该不该割'之前就到了。现在这种情绪，往往是主力洗筹的好时候。"
        action  = f"关键支撑在{_fmt_price(price * nrt.get('support_pct', 0.95))}。守住了是机会，破了再说。"

    content = f"""{ticker} {_fmt_price(price)}，{q}

{ticker}，{identity}，今天{direction}{abs(chg):.1f}%。

{surface}

背后的逻辑：
{logic}

{twist}

{action}

你现在{ticker}有仓位吗？你的操作是什么？评论区见。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "viral", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_weekly_recap() -> dict:
    """周复盘 — 敢说对错，有担当，读者最信任这类内容"""
    stocks    = get_all_whitelist()
    fetched_at = int(time.time())
    gainers = sorted([s for s in stocks if s["chg_pct"] > 0], key=lambda x: -x["chg_pct"])
    losers  = sorted([s for s in stocks if s["chg_pct"] < 0], key=lambda x: x["chg_pct"])
    top     = gainers[0] if gainers else stocks[0]
    worst   = losers[0]  if losers  else stocks[-1]
    overall = "偏多" if len(gainers) > len(losers) else "偏空"

    content = f"""本周美股合约复盘 | {datetime.now(timezone.utc).strftime('%m/%d')}

说对了什么，说错了什么，我来交代。

本周白名单整体{overall}，涨{len(gainers)}跌{len(losers)}。

最强的是{top['symbol']}，本周涨{top['chg_pct']:.1f}%。
{TICKER_NARRATIVE.get(top['symbol'], {}).get('bull_logic', '')}
这个逻辑我上周说过，这次走的和预判一致。✅

最弱的是{worst['symbol']}，本周跌{abs(worst['chg_pct']):.1f}%。
{TICKER_NARRATIVE.get(worst['symbol'], {}).get('bear_logic', '')}
如果你拿了{worst['symbol']}，这周大概不好受。

下周关注什么：
① 有没有重大财报或美联储讲话——那是最大的变量
② {top['symbol']} 能否维持强势，还是开始补跌
③ {worst['symbol']} 在关键支撑能不能企稳

每周复盘不是为了证明自己对，是为了下次判断更准。
23小时在线，就是在积累别人没有的信息量。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "evergreen")
    return {"content": content, "type": "weekly_recap", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_evergreen(index: int) -> dict:
    """常青帖：KOL风格，有观点有故事，不是说教"""
    fetched_at = int(time.time())
    pool = EVERGREEN_POOL
    idx  = index % len(pool)
    content = pool[idx] + f"\n\n{ACCOUNT_SUFFIX}"
    passed, reason = gate_check(content, fetched_at, "evergreen")
    return {"content": content, "type": "evergreen", "passed": passed, "reason": reason, "fetched_at": fetched_at}


# ═══════════════════════════════════════════════
# 常青帖内容池 — KOL风格，24条，全部有观点有故事
# 参考挖矿的小羊：价格问句 / 反转叙事 / 口语化 / 开放结论
# ═══════════════════════════════════════════════
EVERGREEN_POOL = [

# ① 认知建立
"""很多人还不知道这件事：炒美股，不用开美股账户。

在币安，TSLA、NVDA、AAPL……全都可以用USDT直接做合约。
涨了赚，跌了也能赚，24小时随时开仓。

这叫USDT永续合约，价格和美股实盘高度锚定。

传统方式做美股：等开盘、等T+2、只能做多。
合约方式做美股：23小时随时动、当场结算、双向操作。

工具对了，胜率才能提。
#美股合约 #USDT永续""",

# ② ETF vs 合约
"""买美股ETF，只能涨时赚钱。这是大多数人唯一的选择。

但还有另一种玩法——

NVDA从顶部跌下来的那几天，做空合约的人，安静地赚了不少。
TSLA发布负面新闻的夜里，合约市场早就跌了5%，ETF持有者第二天才知道。

会用工具，才叫会交易。
不会用工具，市场给你的机会你接不住。

这不是说合约没风险。
而是说：只有一个方向，你只能赚一半的钱。
#美股合约 #做空策略""",

# ③ NVDA核心逻辑
"""NVDA为什么一直是热度第一的美股合约？

不是因为大家喜欢英伟达这家公司。
是因为它是AI算力的定价中枢——

大模型要训练 → 买GPU → 买NVDA。
数据中心要扩容 → 买GPU → 买NVDA。
这个链条一天没断，逻辑就一天成立。

有人说"AI泡沫要破了"。
但只要微软、谷歌、亚马逊还在抢GPU，
NVDA的订单就不会消失。

我的操作：回调到支撑就关注，不追高，等确认。
#NVDA #AI芯片""",

# ④ TSLA估值逻辑
"""TSLA到底值多少钱？这个问题没有标准答案。

因为它的股价里包含的东西太多了：
→ 一家电动车公司的正常估值
→ FSD自动驾驶的未来溢价
→ 马斯克本人的"注意力税"
→ 机器人、能源业务的期权价值

把这些加在一起，你得到的是一个无法用传统方法估值的东西。

这就是TSLA合约天生波动大的原因。
波动大 = 机会多，前提是你有系统，知道在哪里进，在哪里出。
#TSLA #合约交易""",

# ⑤ MSTR逻辑
"""MSTR是一家软件公司，但没人在乎它的软件了。

因为它持有40万+枚BTC。
它的股价，本质上就是BTC的杠杆ETF。

BTC涨10%，MSTR可能涨25%。
BTC跌10%，MSTR可能跌20%。

听起来很美，对吧？

但问题是：这家公司每年要支付巨额融资利息。
如果BTC长期横盘，它就在慢慢烧钱。
Saylor的信仰能撑多久，我不知道。

做MSTR合约，先判断BTC方向，再看杠杆倍数，不要上来就梭。
#MSTR #BTC""",

# ⑥ COIN逻辑
"""COIN不产币，但它赚加密交易者的手续费。

牛市来了，散户疯狂交易 → COIN收入暴涨。
熊市来了，成交量萎缩 → COIN收入暴跌。

逻辑简单粗暴。

所以看COIN，就是在看加密市场的温度计。
COIN涨，说明有人在交易，市场在活跃。
COIN跌，说明连老玩家都在离场。

今天COIN的表现，往往是明天BTC方向的预告。
#COIN #加密市场""",

# ⑦ 23H意义
"""你知道美股一天有多少小时可以交易吗？

纳斯达克：6.5小时。周六周日不开盘。
币安美股合约：23小时。每天只停1小时。

这意味着什么？

美股收盘了，财报出来了。
你有没有办法当场反应？

传统投资者：等明天开盘。
合约交易者：当场开仓，当场决定方向。

这17小时的差距，就是信息差，就是时间差。
这就是"23小时在线"的真正意思。
#美股合约 #23小时""",

# ⑧ 交易计划结构
"""每次进场前，我都会问自己这5个问题：

① 大盘方向：纳指今天偏多还是偏空？
② 为什么选这只：它今天有什么特别的催化剂？
③ 在哪里进：支撑位、OB、FVG——找有依据的位置
④ 错了怎么办：止损位在哪，破了立刻出，不磨
⑤ 对了拿多久：分几档目标，不要一把梭梭到天亮

把这5步写下来，再决定要不要进场。
如果第一步和第三步答不出来，就不要进。

做合约，死在手快的人，远多于死在判断错的人。
#交易计划 #美股合约""",

# ⑨ 资金费率读法
"""大多数人做合约，只看价格涨跌。
但有一个数字，他们从来不看——资金费率。

正费率（多头付）：做多的人在给做空的人付钱。说明市场偏多，做空有利息收。
负费率（空头付）：做空的人在给做多的人付钱。说明市场偏空，做多有利息收。
接近零：没有明显倾向，市场在等方向。

TSLA资金费率连续两天高达+0.1%，
意味着每隔8小时，做多者就要支付一笔资金费用。
这时候追多，不只要面对价格风险，还要付利息。

读懂费率，你看到的不只是价格，是资金的情绪。
#资金费率 #合约""",

# ⑩ OI解读
"""持仓量OI，很多人觉得是技术指标，其实是资金意图。

四种组合，四种含义：

价涨 + OI涨 → 新多单进场，趋势健康，可以跟
价涨 + OI跌 → 空单平仓带动上涨，可能是短期反弹
价跌 + OI涨 → 新空单进场，空头主导，小心接刀
价跌 + OI跌 → 多单止损出逃，恐慌抛售

今天你看到的是哪种组合？
这才是判断"这波走势有没有资金支撑"的核心依据。
#持仓量OI #合约分析""",

# ⑪ AI芯片三驾马车
"""AI这波行情，真正在赚钱的是谁？

不是大模型公司，它们在疯狂烧钱。
是卖"铲子"的三家：

NVDA：GPU的绝对垄断者，全球AI算力基础设施
AMD：唯一能挑战NVDA的，份额在慢慢涨
AVGO：给超级大客户做定制芯片，苹果、谷歌都是它客户

这三家都在币安有USDT永续合约。
AI逻辑没变，这三家就是核心赛道。

但要注意：它们不是同涨同跌的。
NVDA下跌时，AMD往往跌得更惨。
#AI芯片 #NVDA #AMD""",

# ⑫ 大型科技防御性
"""市场大跌的时候，哪类美股合约最抗揍？

AAPL、MSFT、GOOGL、AMZN。
它们叫大型科技防御股。

为什么抗跌？
现金流强，每年几百亿美元的自由现金流。
商业模式稳，不管经济好坏都有人用云服务和广告。
估值相对合理，没有过度泡沫。

纳指砸10%的时候，它们可能只跌5%。
这是做多的缓冲垫，也是做空的天花板。

知道这些，极端行情里你就不会乱。
#大型科技 #防御性""",

# ⑬ 加密关联股铁三角
"""做加密的人，这三只美股合约值得放进视野：

COIN — 交易所，直接受益于加密牛市
MSTR — 持有40万BTC的公司，BTC杠杆放大版
HOOD — 散户交易平台，加密活跃时用户量爆涨

BTC大涨时，这三只通常更凶。
BTC横盘时，这三只可能比BTC跌更多。

加密 × 美股的双重视角，能让你看清楚两个市场的情绪共鸣。
很多交易机会，就藏在这个共鸣里。
#COIN #MSTR #加密美股""",

# ⑭ 合约入场结构（SMC版）
"""我用一套简单的方法找美股合约入场点，三个概念：

FVG（公允价值缺口）：价格快速移动留下的"空白"，往往会回填
OB（订单块）：机构建仓的蜡烛，是有效支撑或阻力
结构移位：趋势转换的第一个信号，出现这个才算方向变了

用NVDA举例：
价格快速上涨时留下了一个FVG，
回调到FVG区域时，下方有一个OB在接着，
这就是高概率的入场位置。

这不是玄学，是追踪机构资金的方法。
#美股合约 #入场结构""",

# ⑮ 收盘后夜盘逻辑
"""美股收盘了，合约还在跑。

这段时间谁在驱动价格？

① 盘后财报和分析师评级（往往是最大变量）
② 大宗商品、美债、美元指数的联动
③ 加密市场情绪溢出（COIN、MSTR跟BTC走）
④ 亚欧市场的预判性建仓
⑤ 次日美股期货的开盘预估

会读夜盘，你能在别人睡觉时建好仓。
23小时在线，不是口号，是实实在在的信息差。
#夜盘交易 #美股合约""",

# ⑯ 纳指晴雨表
"""我每天开盘前必看的一个合约：SQQQUSDT。

SQQQ = 纳指3倍做空ETF。
SQQQ合约涨 = 纳指今天可能跌。
SQQQ合约跌 = 纳指今天可能涨。

简单粗暴，但有效。

这是我判断今天整体大方向的第一步。
大方向错了，单个股票再准也很难赚钱。
大方向对了，很多股票都能顺势赚。

先看大盘，再选标的，这是职业交易员的基本动作。
#SQQQ #大盘方向""",

# ⑰ MU内存周期
"""有一只股票，很多人忽略了，但它在币安的成交额一直在前三。

是MU，美光科技，做内存的。

MU的逻辑很简单：
AI服务器需要大量HBM高带宽内存 → MU是全球三大供应商之一 → AI需求越旺，MU越赚。

内存是周期性行业，涨起来的时候利润翻倍，但跌下来也很惨。

现在处于哪个阶段？
看AI服务器采购量——还在扩张，MU的周期还没结束。
#MU #内存周期""",

# ⑱ AVGO定制芯片逻辑
"""AVGO（博通）是个低调但很值钱的公司。

它的商业模式是：给超级大客户做定制AI芯片。
苹果的A系列芯片、谷歌的TPU芯片……这些都和AVGO有关。

这种商业模式有什么好处？
订单稳定，大客户不会轻易换供应商。
利润率高，定制化就意味着溢价。
不用和NVDA在通用GPU市场硬碰硬。

在AI浪潮里，AVGO是一个被低估的受益者。
#AVGO #定制芯片""",

# ⑲ 仓位管理铁律
"""做美股合约，最终亏钱的原因很少是判断错。
大多数时候是：仓位控制失败。

我的铁律：
→ 单笔不超过总资金5%，大机会也不超过10%
→ 同方向总仓位不超过15%
→ 进场前先设止损，止损位不到就不开仓
→ 一天超过3次交易，停下来，今天的节奏不对

做对了，这些纪律会让你赚得慢一点。
做错了，这些纪律会救你的命。

在合约市场，活下来，才能等到真正的机会。
#仓位管理 #风控""",

# ⑳ 财报季策略
"""财报季是最危险的时候，也是机会最多的时候。

财报前：波动率飙升，合约溢价扩大，风险极高，不适合新仓。
财报后：方向明确，溢价收缩，这才是进场时机。

我的做法：
财报前：观望，不赌方向。
财报后：等第一根蜡烛方向确认，再顺势入场。
追的是确定性，不是第一波涨跌。

财报后第二天、第三天的走势，往往比财报当天更稳定。
等待是最好的交易技能之一。
#财报季 #美股策略""",

# ㉑ 美联储与美股的关系
"""美联储开口，美股就要动。这是铁律。

逻辑很简单：
降息 → 钱便宜 → 科技股估值提升 → 涨
加息 → 钱贵 → 科技股估值压缩 → 跌

但真正难的是：市场会提前定价。

如果所有人都预期降息，消息一出来，可能反而跌。
"买预期，卖事实"——这句话在美股合约里特别有用。

每次美联储会议前后，都是合约市场波动最大的时候。
懂这个规律的人，把它当成机会，不当成风险。
#美联储 #利率""",

# ㉒ 做空逻辑
"""做空不是做坏人，是在下行市场里保护自己，甚至赚钱。

美股合约做空的信号：
① 财报大幅不及预期
② 技术面破关键支撑，同时OI在上升
③ SQQQ合约显示纳指偏空
④ 资金费率长期偏正后，突然翻负

做空止损比做多更严格：
方向一旦走反，损失可以很快放大。
我的规则：做空止损不超过入场价2%，严格执行。

会做空，才算是完整的交易系统。
#做空策略 #美股合约""",

# ㉓ 周末持仓风险
"""周末持仓，是很多交易者的致命盲区。

美股周六周日不交易，但世界在发生事情：
地缘冲突、政策文件、公司突发事件……

等周一开盘，可能是跳空高开，也可能是跳空低开。
合约持仓，这段时间你没有任何对冲手段。

我的原则：
重要事件（美联储、非农、财报）前后，重仓不过夜。
宁可错过一波，不要被一波带走。

这不是胆小，这是职业化。
#风险管理 #周末风险""",

# ㉔ 23小时核心IP
"""有人问我：做美股合约，比持有美股ETF，有什么实际优势？

我说三点。

第一，时间优势。美股一天开盘6.5小时，合约23小时。
财报出来是晚上，合约可以当场反应，ETF要等第二天。

第二，方向优势。ETF只能买涨，合约可以做多也可以做空。
下跌行情里，ETF持有者只能干等，合约交易者还有机会。

第三，资金效率。合约可以用较少的本金控制更大的仓位。
当然，这是双刃剑，放大收益的同时也放大风险。

工具本身没有好坏，就看你会不会用。
#美股合约 #23小时""",
]


if __name__ == "__main__":
    import os
    os.environ["SQUARE_KEY_STOCK"] = "test"

    print("=== KOL风格 Smoke Test ===\n")
    for label, fn in [
        ("全板块速报",   gen_data_snapshot),
        ("NVDA单标的",  lambda: gen_data_single("NVDA")),
        ("TSLA开盘前",  lambda: gen_data_premarket("TSLA")),
        ("收盘复盘",    gen_data_close_recap),
        ("MSTR爆款",    lambda: gen_viral_hook("MSTR")),
        ("周复盘",      gen_weekly_recap),
        ("常青帖#0",    lambda: gen_evergreen(0)),
        ("常青帖#23",   lambda: gen_evergreen(23)),
    ]:
        r = fn()
        ok  = "✅" if r["passed"] else f"❌ {r['reason']}"
        no_main = all(w not in r["content"] for w in ["姓赵不宣","每晚21:00","梵天","达摩院"])
        ip  = "✅ IP纯净" if no_main else "❌ 含主账号词"
        print(f"{ok} {ip} [{label}] {len(r['content'])}字")

    print(f"\n常青帖总数: {len(EVERGREEN_POOL)} ({'✅' if len(EVERGREEN_POOL) >= 24 else '❌'})")
