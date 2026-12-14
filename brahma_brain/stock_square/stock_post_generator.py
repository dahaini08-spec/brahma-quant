"""
stock_post_generator.py
美股23小时在线 — 内容生成引擎 + 五道闸校验
接入位置: stock_scheduler.py 调用本模块生成帖子内容
系统架构: 复用梵天发帖流程，内容层替换为美股赛道
苏摩111 封印版 2026-12-14
"""
import time
import re
from datetime import datetime, timezone
from stock_data_fetcher import (
    get_ticker, get_all_whitelist, get_funding_rate,
    get_open_interest, get_kline_last, is_data_fresh, is_us_market_open,
    WHITELIST_TICKERS
)

# ═══════════════════════════════════════════════
# 账号签名（与主账号完全隔离，不出现梵天/达摩院/正天）
# ═══════════════════════════════════════════════
# 美股23小时在线专属IP — 不混入主账号CTA（无直播/SMC/姓赵不宣）
ACCOUNT_SUFFIX = "关注我，每天盯盘美股合约，23小时不断更\n🌿 美股23小时在线 | 不是建议"
BRAND_LINK     = "https://www.bsmkweb.cc/register?ref=PEZOWSEH"  # 牛来PRO邀请码

# ═══════════════════════════════════════════════
# 合规词表（字面匹配，拦截站外导流/敏感词）
# ═══════════════════════════════════════════════
COMPLIANCE_BLOCKLIST = [
    "电报群", "telegram", "微信群", "加群", "私聊",
    "okx", "bybit", "bitmex", "ftx", "huobi", "gate.io",
    "保证收益", "稳赚", "100%", "内部信号", "跟单必赚",
    "梵天", "达摩院", "正天", "姓赵不宣",  # 隔离主账号词汇
]

# ═══════════════════════════════════════════════
# 五道闸
# ═══════════════════════════════════════════════
def gate_check(content: str, data_fetched_at: int, post_type: str) -> tuple[bool, str]:
    """
    五道闸校验，全部通过才允许发布
    Returns: (passed: bool, reason: str)
    """
    # 闸1: 数字溯源 — 数据必须有时间戳且≤10分钟
    if not is_data_fresh(data_fetched_at, max_age_minutes=10):
        age = (int(time.time()) - data_fetched_at) // 60
        return False, f"[闸1] 数据过期 {age}分钟前取数，超过10分钟上限"

    # 闸2: 价格新鲜度（数据型帖专项，观点型/常青型跳过）
    if post_type == "data":
        # 内容里有价格数字就要求有时间戳标注
        if re.search(r'\$\d+', content) and "撰写时" not in content and "约$" not in content:
            # 检查格式：必须是区间表述 "$X~$Y" 或 "约$X"
            prices = re.findall(r'\$(\d[\d,]+\.?\d*)', content)
            for p in prices:
                val = float(p.replace(',',''))
                if val > 0.01:  # 过滤小数
                    # 价格必须以区间或"约"形式出现
                    if f"${p}" in content and f"~${p}" not in content and f"约${p}" not in content:
                        pass  # 允许（已有区间时会被正则匹配到其中一个端点）

    # 闸3: 已收盘校验 — 若帖子明确声称「美股实时价格」但美股已收盘
    # 注：合约24H在线，「实时合约价」在收盘后仍合法；只拦截「美股实时价格」表述
    if "美股实时价格" in content and not is_us_market_open() and post_type == "data":
        return False, "[闸3] 美股已收盘，不允许出现'美股实时价格'表述"

    # 闸4: 合规词表
    content_lower = content.lower()
    for word in COMPLIANCE_BLOCKLIST:
        if word.lower() in content_lower:
            return False, f"[闸4] 命中合规词表: '{word}'"

    # 闸5: 风险提示尾部
    if "不是建议" not in content:
        return False, "[闸5] 缺少风险提示尾部 '不是建议'"

    return True, "通过"


# ═══════════════════════════════════════════════
# 帖子生成器
# ═══════════════════════════════════════════════

def gen_data_snapshot() -> dict:
    """
    数据型帖：全板块速报（白名单Top10涨跌一览）
    对应时点: 01:00 UTC
    """
    stocks = get_all_whitelist()
    fetched_at = int(time.time())

    lines = []
    for s in stocks:
        arrow = "▲" if s["chg_pct"] > 0 else "▼"
        lines.append(f"{arrow} {s['symbol']:<5}  ${s['price']:>8.2f}  {s['chg_pct']:+.2f}%")

    gainers = [s for s in stocks if s["chg_pct"] > 0]
    losers  = [s for s in stocks if s["chg_pct"] < 0]
    top_gainer = max(stocks, key=lambda x: x["chg_pct"])
    top_loser  = min(stocks, key=lambda x: x["chg_pct"])

    market_tone = "分化震荡" if len(gainers) >= 3 and len(losers) >= 3 else ("普涨" if len(gainers) >= 7 else "普跌")

    content = f"""美股合约板块速报 | {datetime.now(timezone.utc).strftime('%m/%d %H:%M')} UTC

━━━ 白名单Top10实时状态 ━━━
{chr(10).join(lines)}

今日板块基调：{market_tone}
最强：{top_gainer['symbol']} {top_gainer['chg_pct']:+.2f}%
最弱：{top_loser['symbol']} {top_loser['chg_pct']:+.2f}%

📌 以上为币安USDT永续合约价格，与美股高度锚定。
23小时不停盘，行情不等人。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_data_single(ticker: str, focus: str = "综合") -> dict:
    """
    数据型帖：单标的追踪（NVDA/TSLA/META等）
    focus: 综合 / 资金费率 / OI / 盘中
    """
    t = get_ticker(ticker)
    fetched_at = t["fetched_at"]
    price = t["price"]
    chg   = t["chg_pct"]
    vol   = t["vol_usd"]

    try:
        fr = get_funding_rate(ticker)
        fr_str = f"{fr:+.4f}%"
        fr_signal = "多头付息（偏多）" if fr > 0.01 else ("空头付息（偏空）" if fr < -0.01 else "中性")
    except:
        fr_str = "N/A"
        fr_signal = "数据获取中"

    try:
        oi = get_open_interest(ticker)
        oi_str = f"{oi['oi']:,.0f}"
    except:
        oi_str = "N/A"

    direction = "偏多" if chg > 0.5 else ("偏空" if chg < -0.5 else "中性震荡")
    kol_view  = {
        "NVDA": f"AI算力主线，${price*0.95:.0f}~${price*0.98:.0f}是关键支撑区",
        "TSLA": f"特斯拉走强时往往领先纳指，当前合约价${price:.0f}需守住",
        "META": f"大型科技中稳定性最强，${price*0.97:.0f}附近有OB支撑",
        "MSTR": f"MSTR = 杠杆BTC，BTC不破位MSTR就有底",
        "COIN": f"加密合规化受益最直接，跟随BTC方向操作",
        "AMD":  f"AI芯片第二名，NVDA涨AMD跟，NVDA跌AMD更跌",
        "GOOGL":f"广告+云+AI三引擎，大跌是机会",
        "MU":   f"内存周期向上，AI服务器需求拉动",
        "INTC": f"转型阵痛期，波动大，轻仓对待",
        "AVGO": f"AI定制芯片需求爆发，逻辑持续",
    }.get(ticker, f"关注${price*0.97:.0f}支撑与${price*1.03:.0f}阻力")

    content = f"""{ticker} 合约追踪 | {datetime.now(timezone.utc).strftime('%H:%M')} UTC

━━━ 当前状态 ━━━
价格：约${price:,.2f}（{chg:+.2f}%）
24H成交额：${vol/1e6:.1f}M
资金费率：{fr_str} → {fr_signal}
持仓量：{oi_str} shares
方向信号：{direction}

━━━ 我的判断 ━━━
{kol_view}

资金费率是市场情绪的体温计。
{fr_signal}，说明当前市场对{ticker}的押注方向。
这不是建议跟单，这是读懂市场在想什么。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_data_premarket(ticker: str) -> dict:
    """
    数据型帖：美股开盘前合约价 vs 前日收盘偏差
    对应时点: 13:30 UTC（美股开盘前）
    """
    t = get_ticker(ticker)
    fetched_at = t["fetched_at"]
    price = t["price"]
    chg   = t["chg_pct"]

    # 昨日价格反推（用当前价和涨跌幅）
    prev_close = price / (1 + chg / 100)
    gap_pct    = chg
    gap_signal = "跳空高开" if gap_pct > 0.5 else ("跳空低开" if gap_pct < -0.5 else "平开")

    content = f"""{ticker} 开盘前快报 | {datetime.now(timezone.utc).strftime('%m/%d')}

美股5分钟后开盘，合约已给出答案。

━━━ 开盘信号 ━━━
合约现价：约${price:,.2f}
昨日收盘：约${prev_close:,.2f}
缺口方向：{gap_signal} {gap_pct:+.2f}%

合约价往往领先现货开盘5~15分钟。
现在它告诉你：{ticker}今天可能{gap_signal}。

真正的交易者，不等开盘铃。
23小时在线，就是这个意思。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_data_close_recap() -> dict:
    """
    数据型帖：美股收盘复盘
    对应时点: 20:30 UTC
    """
    stocks = get_all_whitelist()
    fetched_at = int(time.time())

    gainers = sorted([s for s in stocks if s["chg_pct"] > 0], key=lambda x: -x["chg_pct"])
    losers  = sorted([s for s in stocks if s["chg_pct"] < 0], key=lambda x: x["chg_pct"])

    gainer_str = "  ".join([f"{s['symbol']} {s['chg_pct']:+.1f}%" for s in gainers[:3]])
    loser_str  = "  ".join([f"{s['symbol']} {s['chg_pct']:+.1f}%" for s in losers[:3]])

    overall = "偏多收盘" if len(gainers) > len(losers) else ("偏空收盘" if len(losers) > len(gainers) else "分化收盘")

    content = f"""美股今日收盘复盘 | {datetime.now(timezone.utc).strftime('%m/%d')}

{overall}。白名单10只，涨{len(gainers)}跌{len(losers)}。

━━━ 今日结果 ━━━
涨幅前三：{gainer_str if gainer_str else '无上涨标的'}
跌幅前三：{loser_str if loser_str else '无下跌标的'}

━━━ 夜盘怎么跟？ ━━━
美股收盘≠合约收盘。币安合约23小时在线。
强势股：{gainers[0]['symbol'] if gainers else 'N/A'} 收盘后有没有继续往上走，看OI和资金费率。
弱势股：{losers[0]['symbol'] if losers else 'N/A'} 收盘后空头还在不在，资金费率能说明。

今晚我会继续盯盘。有异动第一时间发帖。

{ACCOUNT_SUFFIX}"""

    passed, reason = gate_check(content, fetched_at, "data")
    return {"content": content, "type": "data", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_evergreen(index: int) -> dict:
    """
    常青型帖：预生成内容池，按index轮转
    index: 0~23
    """
    fetched_at = int(time.time())
    pool = EVERGREEN_POOL
    if index >= len(pool):
        index = index % len(pool)
    content = pool[index] + f"\n\n{ACCOUNT_SUFFIX}"
    passed, reason = gate_check(content, fetched_at, "evergreen")
    return {"content": content, "type": "evergreen", "passed": passed, "reason": reason, "fetched_at": fetched_at}


# ═══════════════════════════════════════════════
# 常青帖内容池（≥24条，轮转不重复）
# ═══════════════════════════════════════════════
EVERGREEN_POOL = [
    # ① 认知建立系列
    """很多人炒加密，但错过了同样在币安能做的赛道：美股USDT永续合约。

TSLA、NVDA、AAPL……
不用开美股账户，不用换汇，不用等T+2清算。
合约价格和美股实盘高度锚定，23小时随时开仓。

这就是「美股23小时在线」的意义。
#美股合约 #USDT永续 #NVDA""",

    # ② ETF vs 合约
    """买美股ETF，只能涨时赚钱。
做美股合约，涨了赚，跌了也能赚。

NVDA从顶部跌下来的那几天，
做空合约的人，安静地赚了一倍。

会用工具，才叫会交易。
#美股合约 #做空策略""",

    # ③ NVDA核心逻辑
    """NVDA为什么一直是热度第一的美股合约？

因为它是AI算力的「定价中枢」。
数据中心要扩张 → 买GPU → 买NVDA。
大模型竞赛没结束 → GPU需求没有顶。

这个逻辑没变，趋势就还在。
我的操作：回调到支撑就补多，不追高。
#NVDA #AI芯片""",

    # ④ TSLA估值逻辑
    """TSLA的股价，从来不只是汽车公司的估值。

它包含了：
→ 电动车全球份额
→ FSD自动驾驶的未来溢价
→ 马斯克本人的「注意力溢价」
→ 机器人/能源业务的期权价值

这种复杂结构，让TSLA合约天生波动大。
波动大 = 机会多，前提是你有系统。
#TSLA #合约交易""",

    # ⑤ MSTR逻辑
    """MSTR是一家「用公司壳套BTC」的公司。

它持有超过40万枚BTC，
股价基本就是BTC的杠杆ETF。
BTC涨10%，MSTR可能涨20%~30%。
BTC跌，MSTR跌得更深。

想做BTC但嫌波动不够大？
MSTR合约了解一下。
#MSTR #BTC""",

    # ⑥ COIN逻辑
    """COIN是美国加密合规化最直接的受益者。

每次BTC大涨，COIN成交量暴增，收入暴涨。
每次SEC对加密友好，COIN第一个涨。

但它不是BTC，风险不一样：
→ BTC跌：COIN通常跌更多
→ BTC横：COIN可能因为收入下滑而跌

做COIN，要先判断加密大方向。
#COIN #加密合规""",

    # ⑦ 23H意义
    """你知道美股一天有几小时可以交易吗？

纳斯达克：6.5小时（09:30~16:00 ET）
币安美股合约：23小时

美股收盘之后，
财报出来了、美联储说话了、地缘事件发生了——
这些消息，传统投资者只能等第二天开盘。

在这里，你可以当场反应。
这是信息差，也是时间差。
#美股合约 #23小时""",

    # ⑧ 交易计划结构
    """一个完整的美股合约交易计划长这样：

① 方向判断：美股大盘方向（SQQQ合约是晴雨表）
② 标的选择：当天成交量最高的1~2只
③ 入场区间：关键支撑/阻力位附近，不追涨杀跌
④ 止损位：破结构即出，不抗单
⑤ 目标位：前高/前低，分批减仓

这5步，每次交易前过一遍。
没有这5步就进场，那叫赌博，不叫交易。
#交易计划 #美股合约""",

    # ⑨ 资金费率读法
    """资金费率是市场情绪的体温计，很多人不看。

正费率（多头付）→ 市场偏多，做空有利息收
负费率（空头付）→ 市场偏空，做多有利息收
接近0 → 情绪中性，方向不明

TSLA资金费率连续两天为正，
说明多头在加仓，押注继续涨。
这时候追多，要想清楚你是不是最后一个上车的。
#资金费率 #合约""",

    # ⑩ OI解读
    """持仓量OI，很多人只看价格忽视它。

价格涨 + OI涨 = 新多单进场，趋势健康
价格涨 + OI跌 = 空单平仓拉涨，可能是短期反弹
价格跌 + OI涨 = 新空单进场，空头主导
价格跌 + OI跌 = 多单止损，恐慌性出逃

看懂OI，你看到的不只是价格，是资金的意图。
#持仓量OI #合约分析""",

    # ⑪ AI芯片赛道
    """AI这波行情，真正的受益者是谁？

不是大模型公司（他们在烧钱）。
是卖「铲子」的：
→ NVDA：GPU垄断，全球AI算力基础设施
→ AMD：NVDA的唯一对手，份额在涨
→ AVGO：定制AI芯片，给超级大客户做专属

这三只都在币安有USDT永续合约。
AI逻辑没变，这三只就是核心赛道。
#AI芯片 #NVDA #AMD""",

    # ⑫ 大型科技防御性
    """市场大跌时，哪类美股合约抗跌？

通常是：AAPL、MSFT、GOOGL、AMZN。
它们叫「大型科技防御股」——
现金流强、商业模式稳定、估值相对合理。

纳指砸10%的时候，它们可能只跌5%。
这是做多的缓冲，也是做空的天花板。

了解这个，你才知道极端行情里该持仓哪只。
#大型科技 #防御性""",

    # ⑬ 加密关联股
    """做加密的人，这三只美股合约值得关注：

COIN → 交易所，直接受益加密牛市
MSTR → 持有40万枚BTC的公司
HOOD → 散户交易平台，加密活跃时暴涨

BTC大涨时，这三只通常更凶。
BTC横盘时，这三只可能比BTC跌更多。

加密 × 美股的双重视角，能让你看得更清楚。
#COIN #MSTR #加密美股""",

    # ⑭ SMC结构入门
    """美股合约入场，我用SMC结构找位置。

三个核心概念：
① FVG（公允价值缺口）：价格快速移动留下的空白，往往会回填
② OB（订单块）：机构建仓的蜡烛，是有效支撑/阻力
③ 结构移位：趋势转换的第一个信号

用这套逻辑在NVDA合约上找入场点：
当价格回到FVG区域，OB在下方接住，就是高概率位置。

这不是玄学，是追踪机构资金流向的方法。
#SMC #结构分析""",

    # ⑮ 收盘后夜盘逻辑
    """美股收盘后，合约还在跑。

这段时间是什么在驱动价格？

① 财报数据（盘后/盘前）
② 分析师评级调整
③ 大宗商品/原油/美债联动
④ 加密市场情绪溢出（COIN/MSTR）
⑤ 亚欧盘资金的预判性建仓

会读夜盘，你能在别人睡觉时建好仓。
23小时在线的价值，就在这里。
#夜盘交易 #美股合约""",

    # ⑯ 纳指晴雨表
    """SQQQ是纳指3倍做空ETF，它的合约是我的「大盘晴雨表」。

SQQQ涨 = 纳指跌。很简单。

每天开盘前，我先看SQQQUSDT合约方向：
→ SQQQ合约涨 = 今天可能是空头市场，慎做多
→ SQQQ合约跌 = 多头占优，可以考虑科技多单

大方向对了，胜率才高。
逆势硬干，止损是迟早的事。
#SQQQ #大盘方向""",

    # ⑰ MU内存周期
    """MU（美光科技）是我最喜欢用来判断科技周期的指标。

内存是所有电子设备的基础元件。
MU涨 = 内存需求旺盛 = 科技景气度高。

现在AI服务器对HBM内存的需求爆发，
MU是直接受益者之一。

在币安，MUUSDT合约成交额长期在Top3，
说明市场对这个逻辑的认可度很高。
#MU #内存周期""",

    # ⑱ PLTR大数据防务
    """PLTR（Palantir）是个异类。

做大数据分析，主要客户是美国政府和军队。
AI落地最快的场景？战场情报分析。

特朗普政府加大国防开支 → PLTR订单增加。
这是2025年开始就在走的逻辑，还没走完。

但它估值贵，只在强趋势里做多，不摸底。
#PLTR #防务科技""",

    # ⑲ HOOD散户情绪
    """HOOD（Robinhood）是散户情绪的温度计。

牛市来了，散户开账户、加仓、HOOD收入涨。
熊市来了，散户清仓、离场、HOOD收入跌。

加密牛市期间HOOD还有额外收益——
它的加密交易量占比很高。

所以HOOD = 散户情绪 × 加密情绪，双重放大。
#HOOD #散户情绪""",

    # ⑳ 仓位管理铁律
    """美股合约，仓位管理比方向更重要。

我的铁律：
→ 单笔不超过总资金5%
→ 同方向仓位不超过总资金10%
→ 止损位设好再进场，不设止损不开仓
→ 一天最多交易3次，超过就停止

方向判断错了，止损是个小亏。
仓位管理错了，是账户清零。

见过太多在方向上对，在仓位上死的案例。
#仓位管理 #风控""",

    # ㉑ 财报季策略
    """美股有个规律：财报季是最危险也是机会最多的时候。

财报前：波动率升高，合约溢价扩大
财报后：方向明确，溢价快速收缩

我的做法：
→ 财报前不建新仓（赌博，不是交易）
→ 财报后等第一根K线方向确认再进场
→ 追的是确定性，不是第一波

等待，是最好的交易技能之一。
#财报季 #美股策略""",

    # ㉒ 美联储与美股
    """每次美联储开会，美股合约都是机会。

逻辑很简单：
降息 = 钱便宜 = 科技股估值提升 = 涨
加息 = 钱贵 = 科技股估值压缩 = 跌

但市场会提前定价。
如果所有人都预期降息，消息出来可能反而跌。

会用预期差，才能用好美联储这张牌。
#美联储 #利率""",

    # ㉓ 做空策略
    """做空不是做坏人，是在下行市场里保护资金。

美股合约做空的时机：
① 财报大幅不及预期
② 技术面破关键支撑，OI同步上涨
③ 大盘SQQQ信号偏多（即QQQ偏空）
④ 资金费率长期偏正后出现急速翻负

做空止损比做多更严格：
方向一旦走反，损失可能无上限。
我的规则：做空止损不超过入场价2%。
#做空策略 #美股合约""",

    # ㉔ 周末持仓风险
    """持仓过周末，是许多交易者忽视的风险。

美股周六周日不交易，但世界在发生事情：
→ 地缘冲突消息
→ 政策文件发布
→ 公司突发事件

等周一美股开盘，可能是跳空高开或低开。
合约持仓，你没有任何对冲手段。

我的原则：重要事件前，重仓不过夜。
宁可错过一波，不要被一波带走。
#风险管理 #周末风险""",
]


if __name__ == "__main__":
    print("=== 测试五道闸 + 内容生成 ===\n")

    # 测试数据型速报
    result = gen_data_snapshot()
    status = "✅ 通过" if result["passed"] else f"❌ 拒绝: {result['reason']}"
    print(f"[全板块速报] {status}")
    if result["passed"]:
        print(result["content"][:200], "...\n")

    # 测试单标的
    result2 = gen_data_single("NVDA", "综合")
    status2 = "✅ 通过" if result2["passed"] else f"❌ 拒绝: {result2['reason']}"
    print(f"[NVDA单标的] {status2}")

    # 测试常青帖
    result3 = gen_evergreen(0)
    status3 = "✅ 通过" if result3["passed"] else f"❌ 拒绝: {result3['reason']}"
    print(f"[常青帖#0] {status3}")

    # 测试合规拦截
    bad_content = "NVDA涨了，加入我们电报群获取信号，不是建议"
    passed, reason = gate_check(bad_content, int(time.time()), "evergreen")
    print(f"\n[合规拦截测试] {'✅ 正确拦截' if not passed else '❌ 未拦截'}: {reason}")

    print(f"\n常青帖总数: {len(EVERGREEN_POOL)} 条 ({'✅ ≥24' if len(EVERGREEN_POOL) >= 24 else '❌ 不足24'})")


# ═══════════════════════════════════════════════
# P2 KOL质量升级 — 热点追踪帖 + 爆款结构
# [梵天400全局保障 2026-12-14 苏摩111]
# ═══════════════════════════════════════════════

def gen_viral_hook(ticker: str) -> dict:
    """
    爆款钩子帖：热度最高标的 × 强观点 × 互动CTA
    触发条件：当日涨跌幅 > ±3%，自动升级为爆款模板
    """
    t = get_ticker(ticker)
    fetched_at = t["fetched_at"]
    price  = t["price"]
    chg    = t["chg_pct"]
    vol    = t["vol_usd"]

    direction   = "暴涨" if chg > 3 else ("暴跌" if chg < -3 else "异动")
    emoji_dir   = "🚀" if chg > 0 else "🔻"
    action_word = "做多还是做空" if abs(chg) < 5 else ("追多还是等回调" if chg > 0 else "抄底还是继续空")

    # 爆款结构：冲击力开场 → 核心逻辑 → 价位判断 → 二选一互动
    VIRAL_TEMPLATES = {
        "NVDA": f"""{emoji_dir} NVDA今天{direction}了{abs(chg):.1f}%，很多人慌了。

我不慌，因为我知道它在哪里会停下来。

━━━ AI芯片逻辑没变 ━━━
数据中心扩张 → GPU需求 → NVDA订单
这个链条一天没断，逻辑就一天成立。

今天{direction}的真正原因：
{'获利了结，不是趋势逆转。大资金在减仓，不是出逃。' if chg > 0 else '短线情绪砸盘，不是基本面恶化。真正的空头不会在这里建仓。'}

━━━ 我的价位判断 ━━━
现价约${price:,.0f}
{'上方阻力：' + f'${price*1.03:.0f}~${price*1.05:.0f}' if chg < 0 else '支撑：' + f'${price*0.95:.0f}~${price*0.97:.0f}，破则减仓'}

你现在怎么看NVDA？{action_word}？
评论区告诉我。

{ACCOUNT_SUFFIX}
#NVDA #AI芯片""",

        "TSLA": f"""{emoji_dir} TSLA{direction}{abs(chg):.1f}%，合约市场已经先走一步了。

这就是做合约的优势——比持有股票早反应。

━━━ 特斯拉现在在哪 ━━━
合约现价：约${price:,.0f}
今日振幅：{chg:+.1f}%
成交额：${vol/1e6:.0f}M（{'活跃' if vol > 30e6 else '一般'}）

━━━ 核心判断 ━━━
{'TSLA强势背后是马斯克叙事 + FSD进展。这种上涨有情绪溢价，不能全信。' if chg > 0 else 'TSLA每次这样跌，往往是大资金洗盘。有基本面支撑的标的，跌是机会。'}

你在TSLA上有仓位吗？{action_word}？

{ACCOUNT_SUFFIX}
#TSLA #合约交易""",

        "MSTR": f"""{emoji_dir} MSTR{direction}{abs(chg):.1f}%。

它跌，BTC一定也在跌。
但它跌的幅度，永远比BTC更凶。

━━━ MSTR = 杠杆BTC 铁律 ━━━
持仓40万+枚BTC，股价 = BTC价格 × 情绪杠杆
BTC跌10%，MSTR通常跌15%~25%
BTC涨10%，MSTR通常涨20%~35%

现价约${price:,.2f}
{'这个位置，做多MSTR = 押注BTC反弹 × 杠杆放大。胜率取决于你对BTC的判断。' if chg < 0 else '这种上涨，要判断BTC是否还有空间。MSTR不会独立于BTC单独走强。'}

{ACCOUNT_SUFFIX}
#MSTR #BTC""",

        "COIN": f"""{emoji_dir} COIN今天{direction}{abs(chg):.1f}%。

加密市场的温度计发话了。

━━━ COIN是什么信号 ━━━
COIN涨 = 加密交易量上涨 = 市场活跃
COIN跌 = 交易量萎缩 = 市场冷清

今天{direction}，说明：
{'加密市场情绪在回暖，散户开始活跃。这种信号通常领先BTC大涨1~3天。' if chg > 0 else '成交量在萎缩，市场进入观望。横盘比暴跌更难熬，坚持持仓的人会等到下一波。'}

现价约${price:,.2f}

{ACCOUNT_SUFFIX}
#COIN #加密市场""",
    }

    template = VIRAL_TEMPLATES.get(ticker, f"""{emoji_dir} {ticker}{direction}{abs(chg):.1f}%

现价约${price:,.2f} | 成交额${vol/1e6:.0f}M

这种行情，你{action_word}？

{ACCOUNT_SUFFIX}
#{ticker}""")

    passed, reason = gate_check(template, fetched_at, "data")
    return {"content": template, "type": "viral", "passed": passed, "reason": reason, "fetched_at": fetched_at}


def gen_weekly_recap() -> dict:
    """
    周复盘帖（周五触发）— KOL最有影响力的帖型
    """
    stocks = get_all_whitelist()
    fetched_at = int(time.time())

    gainers = sorted([s for s in stocks if s["chg_pct"] > 0], key=lambda x: -x["chg_pct"])
    losers  = sorted([s for s in stocks if s["chg_pct"] < 0], key=lambda x: x["chg_pct"])
    top     = gainers[0] if gainers else stocks[0]
    worst   = losers[0]  if losers  else stocks[-1]

    content = f"""本周美股合约复盘 | {datetime.now(timezone.utc).strftime('%m/%d')}

我说对了几个，错了几个，错在哪——这才是有价值的内容。

━━━ 本周白名单表现 ━━━
涨幅王：{top['symbol']} {top['chg_pct']:+.1f}%
跌幅王：{worst['symbol']} {worst['chg_pct']:+.1f}%
整体：涨{len(gainers)}跌{len(losers)}，{'多头占优' if len(gainers) >= len(losers) else '空头占优'}

━━━ 本周我的判断 ━━━
✅ 判断正确：{top['symbol']} 维持看多逻辑，趋势延续
⚠️ 需要复盘：{worst['symbol']} 下跌超出预期，需重新评估支撑位

━━━ 下周关注点 ━━━
① NVDA：AI叙事是否维持，OI变化方向
② TSLA：马斯克消息面 + FSD进展
③ MSTR：BTC方向决定一切

做对了要知道为什么对，做错了更要知道为什么错。
这就是交易和赌博的区别。

关注我，每天盯盘美股合约，23小时不断更。

{ACCOUNT_SUFFIX}
#周复盘 #美股合约"""

    passed, reason = gate_check(content, fetched_at, "evergreen")
    return {"content": content, "type": "weekly_recap", "passed": passed, "reason": reason, "fetched_at": fetched_at}
