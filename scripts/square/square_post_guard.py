#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
square_post_guard.py — 发帖三重防护层
[设计院封印 2026-11-18 苏摩111]

修复三大根因：
  ① fapi实时价格核验（全路径，不只是8%，3%拦截叙事性价格）
  ② 梵天大脑审核层（发帖前必须过梵天state验证，拒绝脱离分析链路的帖子）
  ③ 姓赵不宣口味强制检查（AI味检测 + IP口吻评分）

接入位置：
  - square_auto_post.py run() → guard_before_post()
  - square_trade_loop.py _post_to_square() → guard_before_post()
  - square_deep_post.py run() → guard_before_post()
  - flush_flagship_queue.py → guard_before_post()

用法：
  from square.square_post_guard import guard_before_post, clean_topic
  ok, reason = guard_before_post(content, sym='BTC')
  topic = clean_topic(raw_topic, current_price)
"""
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass

import re
import json
import ssl
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent.parent

# ═══════════════════════════════════════════════════════
# ① 价格核验 — fapi实时价，3%门控
# ═══════════════════════════════════════════════════════

def _fapi_price(sym: str) -> float:
    """从fapi拉实时价，失败返回0"""
    sym_usdt = sym.upper().replace('USDT', '') + 'USDT'
    try:
        ctx = ssl.create_default_context()
        r = json.loads(urllib.request.urlopen(
            f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym_usdt}',
            timeout=5, context=ctx).read())
        return float(r['price'])
    except Exception:
        return 0.0


def check_price_drift(content: str, sym: str = 'BTC', threshold: float = 0.05) -> tuple[bool, str]:
    """
    ① 价格核验 v2.0 [2026-11-18 苏摩111]
    
    策略：区分「声明当前价」和「叙事价格」
    
    - 声明当前价：「现价$X」「当前$X」「BTC $X」「约$X」→ 严格核验 3%
    - 叙事价格（止损/目标/支撑/等待区间）→ 宽松核验 5%
    
    逻辑：止损$62,000不代表现价，不应该被3%门控误杀。
    但如果帖子里明确说「现价$81,000」而实际是$64,000，这就是价格错误。
    """
    live = _fapi_price(sym)
    if live <= 0:
        return True, 'fapi_fetch_failed(passthrough)'

    # 提取「声明当前价」（有明确当前价标志词的价格）
    # 模式：「BTC $X」「现价$X」「当前$X」「约$X」「站在$X」「在$X附近」
    current_price_patterns = [
        rf'{sym}\s+\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)',
        r'(?:现价|当前|现在|目前|约|大概)\s*\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)',
        r'\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)\s*(?:附近|左右|一带|附近)',
        r'站在\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)',
    ]
    current_prices = []
    for pat in current_price_patterns:
        for m in re.finditer(pat, content, re.IGNORECASE):
            try:
                v = float(m.group(1).replace(',', ''))
                if 100 < v < 10_000_000:
                    current_prices.append(v)
            except ValueError:
                pass

    # 严格检查声明当前价（3%）
    STRICT_THRESHOLD = 0.03
    for p in current_prices:
        drift = abs(p - live) / live
        if drift > STRICT_THRESHOLD:
            return False, (
                f'CURRENT_PRICE_ERROR {sym}: 声明当前价${p:,.0f} vs 实时${live:,.0f} '
                f'偏差{drift*100:.1f}%>{STRICT_THRESHOLD*100:.0f}% [请更新价格]'
            )

    # 提取所有价格（叙事价：止损/目标/等待区）
    # [2026-11-19 苏摩111] 量级过滤：只检查与实时价同量级的价格（≤5倍差距）
    # 防止合并帖（BTC+ETH）中另一币种价格触发跨币种误拦截
    # 例：guard(sym='BTC', live=64729) 时，ETH价格$1,773 → 比值36 → 跳过
    all_prices_raw = re.findall(r'\$([0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?)', content)
    all_prices = []
    for p in all_prices_raw:
        try:
            v = float(p.replace(',', ''))
            if 100 < v < 10_000_000:
                # 量级过滤：只留与实时价在5倍范围内的价格
                ratio = max(v, live) / min(v, live) if min(v, live) > 0 else 999
                if ratio <= 5.0:
                    all_prices.append(v)
        except ValueError:
            pass

    if not all_prices:
        return True, 'no_price_in_content(or_all_filtered_by_magnitude)'

    # 宽松检查叙事价（threshold, 默认5%）
    max_drift = max(abs(p - live) / live for p in all_prices)
    if max_drift > threshold:
        worst = max(all_prices, key=lambda p: abs(p - live) / live)
        # 超过30%才硬拦截（防止半年前帖子的价格被误杀）
        if max_drift > 0.30:
            return False, (
                f'PRICE_DRIFT_SEVERE {sym}: 文案${worst:,.0f} vs 实时${live:,.0f} '
                f'偏差{max_drift*100:.1f}%>30% [可能是过期数据]'
            )
        # 5%~30% 软警告，不阻断
        return True, f'PRICE_DRIFT_WARN drift={max_drift*100:.1f}% (叙事价格,不阻断)'

    return True, f'OK max_drift={max_drift*100:.1f}%'


# ═══════════════════════════════════════════════════════
# ② 梵天大脑审核层
# ═══════════════════════════════════════════════════════

# 梵天内部术语黑名单（绝不允许出现在帖子里）
_BRAHMA_INTERNAL_TERMS = [
    'ZeroFlip', '达摩院', 'CHOP_MID', 'CHOP_HIGH', 'CHOP_LOW',
    'BEAR_TREND', 'BULL_TREND', 'BEAR_RECOVERY', 'BEAR_EARLY',
    'LONG_UNWIND', 'SHORT_BUILD', 'SHORT_SQUEEZE', 'LONG_BUILD',
    'FVG磁铁', 'OB有效性', '方仓匹配', 'HCME', 'HAR-RV',
    'confluence_score', 'brahma_state', 'Z-Score', 'Kronos',
    'GEX ZeroFlip', 'score=', 'regime=', 'AMBUSCADE',
    '梵天80维', '梵天分析', '设计院', '达摩院IC',
    'final_action', 'ENTER信号', 'WAIT信号',
    'Step1', 'Step2', 'Step3', 'Step4', 'Step5',
    'Step6', 'Step7', 'Step8', 'Step9',
]

# 允许通过的梵天相关词（已被翻译成人话的）
_BRAHMA_ALLOWED = ['FVG', 'OB', 'SMC', 'ICT', 'ATR', 'RSI', 'OI', 'LSR', 'CVD', 'GEX']


def check_brahma_terms(content: str) -> tuple[bool, list]:
    """
    ② 梵天大脑审核：检测内部术语外露
    返回 (clean: bool, leaked_terms: list)
    """
    leaked = []
    for term in _BRAHMA_INTERNAL_TERMS:
        if term in content:
            leaked.append(term)
    return len(leaked) == 0, leaked


def check_brahma_state_freshness(sym: str = 'BTC', max_age_min: int = 120) -> tuple[bool, str]:
    """
    ② 梵天大脑数据新鲜度验证
    帖子内容必须基于新鲜的梵天分析（≤2小时）
    """
    state_path = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
    if not state_path.exists():
        return False, f'brahma_state_{sym.lower()}.json不存在，无梵天数据支撑'
    try:
        d = json.loads(state_path.read_text())
        ts = d.get('ts') or d.get('timestamp', 0)
        if isinstance(ts, str):
            # 尝试解析字符串时间戳
            from datetime import datetime, timezone
            try:
                t = datetime.strptime(ts, '%Y-%m-%d %H:%M:%S UTC').replace(tzinfo=timezone.utc)
                age_min = (time.time() - t.timestamp()) / 60
            except Exception:
                age_min = 0  # 解析失败，不阻断
        else:
            age_min = (time.time() - float(ts)) / 60 if ts else 0

        if age_min > max_age_min:
            return False, f'{sym}梵天数据已{age_min:.0f}分钟过期(>{max_age_min}min)，请先运行brahma_manual_analysis.py'
        return True, f'OK age={age_min:.0f}min'
    except Exception as e:
        return True, f'state读取异常(passthrough): {e}'


# ═══════════════════════════════════════════════════════
# ③ 姓赵不宣口味检查
# ═══════════════════════════════════════════════════════

# AI味道黑名单（触发立即拒绝）
_AI_FLAVOR_HARD_BLOCK = [
    '根据以上分析，综合来看',
    '不排除...的可能性',
    '建议投资者注意风险',
    '从技术面看，从基本面看',
    '以下是分析：', '以下为分析：',
    '总体来看，', '综合分析，',
    # '1.', '2.', '3.' → 改用正则检查，见下方 _AI_NUMBERED_LIST_RE  # 编号清单式（需含空格，避免误判1.5%等数字）
    '① ', '② ', '③ ',  # 编号清单
    '以上仅供参考，请谨慎',
    '详情如下：', '分析如下：',
]

# AI味道软检测（累积≥2条 → 警告但不硬拦截）
_AI_FLAVOR_SOFT = [
    '值得注意的是',
    '需要指出的是',
    '从数据来看',
    '不难发现',
    '不可否认',
    '总的来说',
    '显而易见',
    '毋庸置疑',
    '不可小觑',
]

# 姓赵不宣必须有的IP元素（至少满足2个）
_ZHAO_IP_REQUIRED = [
    # 有个人立场
    ('有立场', ['我的判断', '我认为', '我的操作', '我会', '我不', '我只', '我的看法', '我判', '我倾向', '我入场']),
    # 有交易员阅历感
    ('有阅历', ['见过', '做过', '交易里', '年交易', '历史上', '以前', '这种场景', '十年', '我入场有', '我经历']),
    # 有反直觉/警示
    ('有反直觉', ['别急', '不追', '不抢', '等等', '别被', '大多数人', '散户以为', '错误的做法',
                   '全自动', '扬天器和', '关注我', '别拿']),
    # 有互动
    ('有互动', ['评论区', '投票', '你觉得', '站哪边', '你怎么看', '猜猜', '留言', '你平时', '你最近']),
    # 有具体价位+操作
    ('有操作', ['$', '止损', 'SL', '入场', '等触发', '挂单', '回踩', '拆单']),
]


def check_zhao_ip(content: str, post_type: str = '') -> tuple[bool, list, list]:
    """
    ③ 姓赵不宣口味检查
    返回 (pass: bool, hard_violations: list, soft_warnings: list)

    hard_violations → 必须修复才能发帖
    soft_warnings → 建议修复但不硬拦截
    """
    hard_violations = []
    soft_warnings = []

    # 硬拦截：AI味道
    import re as _re
    _AI_NUMBERED_LIST_RE = _re.compile(r'(?:^|\n)\s*[123]\.\s', _re.MULTILINE)
    for term in _AI_FLAVOR_HARD_BLOCK:
        if term.startswith('#'):  # skip commented-out entries
            continue
        if term in content:
            hard_violations.append(f'AI味道-硬违禁: 「{term}」')
    # 编号清单式检查 [2026-11-27 苏摩111 修复]
    # data_list类帖型(涨跌榜/资金费率/热度)豁免：编号是数据格式，不是AI味
    # 仅当连续出现3行以上编号(1./2./3./4.)才判定为AI生成式列表
    _numbered_matches = _AI_NUMBERED_LIST_RE.findall(content)
    _is_data_list = post_type in ('hot_poster', 'altcoin', 'chart_post', 'hot_tickers',
                                   'top_gainers', 'top_losers', 'pump_alert', 'funding_rate',
                                   'market_summary', 'smart_money', 'hot_news')
    if not _is_data_list and len(_numbered_matches) >= 3:
        hard_violations.append('AI味道-硬违禁: 「编号清单式（行首数字+点+空格）」')

    # 软检测：AI味道累积
    soft_hits = [t for t in _AI_FLAVOR_SOFT if t in content]
    if len(soft_hits) >= 2:
        soft_warnings.append(f'AI味道-软警告: 出现{len(soft_hits)}个({",".join(soft_hits[:3])})')

    # IP元素检查：[2026-11-27 苏摩111] 分型要求 data_list>=1项，叙事类>=2项
    ip_hits = []
    for label, keywords in _ZHAO_IP_REQUIRED:
        if any(kw in content for kw in keywords):
            ip_hits.append(label)
    _data_list_types = {'hot_poster','altcoin','chart_post','hot_tickers',
                        'top_gainers','top_losers','pump_alert','funding_rate',
                        'market_summary','smart_money','hot_news','video_post'}
    _min_ip = 1 if post_type in _data_list_types else 2
    if len(ip_hits) < _min_ip:
        missing = [label for label, _ in _ZHAO_IP_REQUIRED if label not in ip_hits]
        hard_violations.append(f'姓赵不宣IP不足: 只满足{ip_hits}，缺{missing[:2]}')

    # 签名检查
    if '姓赵不宣' not in content:
        hard_violations.append('缺少姓赵不宣签名')
    if '不是建议' not in content and '仅供参考' not in content:
        hard_violations.append('缺少「不是建议」结尾')
    if '关注我' not in content and '21:00' not in content:
        soft_warnings.append('建议加入直播引流句')

    # 长度检查
    if len(content) < 100:
        hard_violations.append(f'帖子过短({len(content)}字<100)')
    if len(content) > 1400:
        soft_warnings.append(f'帖子偏长({len(content)}字>1400)，建议精简')

    passed = len(hard_violations) == 0
    return passed, hard_violations, soft_warnings


# ═══════════════════════════════════════════════════════
# 主入口：三重防护 guard_before_post
# ═══════════════════════════════════════════════════════

def guard_before_post(
    content: str,
    sym: str = 'BTC',
    price_threshold: float = 0.03,
    check_state_freshness: bool = True,
    post_type: str = '',  # [2026-11-27 苏摩111] data_list类帖型豆免编号规则
) -> tuple[bool, str, dict]:
    # [2026-12-10 苏摩111] 注意：CTA注入写在return True前，通过detail['patched_content']返回
    # 调用方应读取 detail.get('patched_content', content) 作为实际发布内容
    """
    发帖前三重防护：价格核验 + 梵天审核 + 姓赵不宣口味
    
    返回 (passed: bool, reason: str, detail: dict)
    passed=False → 拒绝发帖，reason说明原因
    passed=True  → 允许发帖
    
    Usage:
        ok, reason, detail = guard_before_post(content, sym='BTC')
        if not ok:
            push_jarvis(f'🚨 发帖拦截: {reason}', priority='P1')
            return
    """
    detail = {}

    # ① 价格核验
    price_ok, price_reason = check_price_drift(content, sym, price_threshold)
    detail['price'] = {'ok': price_ok, 'reason': price_reason}
    if not price_ok:
        return False, f'[价格拦截] {price_reason}', detail

    # ② 梵天内部术语
    term_ok, leaked = check_brahma_terms(content)
    detail['terms'] = {'ok': term_ok, 'leaked': leaked}
    if not term_ok:
        return False, f'[术语拦截] 内部术语外露: {leaked[:3]}', detail

    # ② 梵天数据新鲜度
    if check_state_freshness:
        fresh_ok, fresh_reason = check_brahma_state_freshness(sym)
        detail['freshness'] = {'ok': fresh_ok, 'reason': fresh_reason}
        if not fresh_ok:
            return False, f'[数据拦截] {fresh_reason}', detail

    # ③ 姓赵不宣口味
    ip_ok, hard_violations, soft_warnings = check_zhao_ip(content, post_type=post_type)
    detail['ip'] = {'ok': ip_ok, 'violations': hard_violations, 'warnings': soft_warnings}
    if not ip_ok:
        return False, f'[口味拦截] {hard_violations[0]}', detail

    # 软警告：记录但不拦截
    summary = f'通过三重防护 | 价格:{price_reason} | 软警告:{len(soft_warnings)}条'
    if soft_warnings:
        summary += f' ({soft_warnings[0]})'

    # [2026-12-10 苏摩111 P0] CTA自动补全守卫
    # 根因: 连续2天12条帖子无CTA→评论=0→算法不推流
    # 修复: 发布前检查，无「评论 A」则自动追加价位型互动
    import re as _re_cta, time as _t_cta
    if not _re_cta.search(r'评论.*A[（(]|A[（(].*B[（(]', content):
        # [2026-12-16 苏摩111] 升级：争议性立场CTA，驱动评论
        # 参考挖矿的小羊分析：他评论率低因为给了答案，读者没有参与感
        # 我们的武器：逼迫读者表态，制造「你vs我」戏剧张力
        _cta_pool = [
            'BTC今天这个价位，你会怎么操作？\n评论 A（我在等$XX做多）B（我在等$XX做空）C（我空仓，等方向）——说出你的具体价位',
            '我今天没有仓位，在等确认信号。你呢？\n评论 A（我有多单，仓位X%）B（我有空单，仓位X%）C（我也空仓等）——说真实数字',
            '合约里最多人犯的一个错？\n评论 A（追高杀跌）B（不设止损）C（频繁换方向）D（仓位太重）——你最常犯哪个？',
            '你觉得BTC这周会先动哪边？\n评论 A（先破上方，测压力）B（先破下方，扫多头止损）C（继续横，让两边都等）',
            '做合约亏钱，95%的人最终是死在哪里？\n评论 A（死在爆仓）B（死在扛单不止损）C（死在频繁操作）D（死在追涨杀跌）',
        ]
        _cta_idx = int(_t_cta.time() // 7200) % len(_cta_pool)
        content = content.rstrip() + '\n\n' + _cta_pool[_cta_idx]
        summary += ' | CTA已补全'

    # [2026-12-24 苏摩111 层3] KOL评分软门控
    import re as _re_kol
    _bans_kol = ['系统判','系统今天','系统说','系统看','系统沉默','体制:','熊初↘']
    _has_ban  = any(w in content for w in _bans_kol)
    _has_hook = bool(_re_kol.search(r'谁在|你敢|但数据|反而|最危险|等的人|先死|散户.*多头|猎杀|看不懂|看懂了', content))
    _has_cta  = bool(_re_kol.search(r'评论.*A[（(]', content))
    _has_op   = bool(_re_kol.search(r'▎我的操作|止损\$|仓位|S档|空仓等|等.*收阳|等.*收阴', content))
    _kol_score = (2 if not _has_ban else 0)+(2 if _has_hook else 0)+(2 if _has_cta else 0)+(2 if _has_op else 0)
    detail['kol_score'] = _kol_score
    if _kol_score < 4:
        _miss = ''.join([('钩子' if not _has_hook else ''),('操作' if not _has_op else ''),('CTA' if not _has_cta else '')])
        summary += f' | KOL:{_kol_score}/8⚠️缺{_miss}'
    else:
        summary += f' | KOL:{_kol_score}/8'

    # 返回（包含可能已补全CTA的content）
    detail['patched_content'] = content

    return True, summary, detail


# ═══════════════════════════════════════════════════════
# topic字段清洁器 — 把机器语言转成人话标题
# ═══════════════════════════════════════════════════════

# 梵天术语→人话映射
_TERM_TO_HUMAN = {
    'ZeroFlip': 'GEX引爆点',
    '达摩院WEAK': '信号偏弱',
    '达摩院': '',
    'CHOP_MID': '震荡',
    'CHOP_HIGH': '高位震荡',
    'CHOP_LOW': '低位震荡',
    'BEAR_TREND': '下行趋势',
    'BULL_TREND': '上行趋势',
    'BEAR_RECOVERY': '反弹',
    'BEAR_EARLY': '趋势初期',
    'LONG_UNWIND': '多头撤退',
    'SHORT_BUILD': '空头加仓',
    'SHORT_SQUEEZE': '空头回补',
    'FVG磁铁': 'FVG',
    'HCME': '',
    'HAR-RV': '',
    'confluence_score': '',
    'score=': '',
    'ENTER': '入场信号',
    'WAIT': '等待',
    'AMBUSCADE': '埋伏',
}

_TOPIC_FORBIDDEN_PATTERNS = [
    r'score=[\d.]+',           # score=92
    r'regime=\w+',             # regime=CHOP_MID
    r'[A-Z_]{6,}',             # 全大写内部常量
    r'Step\d+',                # Step1, Step9
    r'OB_\w+',                 # OB_1H_BULL
    r'ATR\d+[HhDd]=',          # ATR1H=$345
]


def clean_topic(raw_topic: str, current_price: float = 0) -> str:
    """
    清洁topic字段：
    1. 去除梵天内部术语
    2. 替换为人话
    3. 修复价格混乱（确保topic里的价格≈current_price）
    4. 控制长度≤40字

    Usage:
        topic = clean_topic('BTC81730刀刃上-ZeroFlip0.2%+达摩院WEAK+双边猎杀方向待定', 81730)
        # → 'BTC$81,730 双边观望，等触发'
    """
    if not raw_topic:
        return ''

    result = raw_topic

    # 1. 替换梵天术语
    for term, human in _TERM_TO_HUMAN.items():
        result = result.replace(term, human)

    # 2. 清理残留正则模式
    for pattern in _TOPIC_FORBIDDEN_PATTERNS:
        result = re.sub(pattern, '', result)

    # 3. 价格检查：topic里出现的价格需接近current_price
    if current_price > 0:
        prices_in_topic = re.findall(r'\d{4,6}(?:\.\d+)?', result)
        for p_str in prices_in_topic:
            try:
                p_val = float(p_str)
                if p_val > 1000:  # 只处理看起来像价格的数字
                    drift = abs(p_val - current_price) / current_price
                    if drift > 0.03:  # 偏差>3%，这个价格不是当前价
                        # 判断是历史价还是目标价
                        if p_val > current_price * 1.01:
                            # 比当前价高 → 目标价，加「目标」前缀
                            result = result.replace(p_str, f'目标{p_str}')
                        else:
                            # 比当前价低 → 历史价，加「前」前缀
                            result = result.replace(p_str, f'前高{p_str}')
            except ValueError:
                pass

    # 4. 清理多余连字符和空格
    result = re.sub(r'[-+]{2,}', '-', result)
    result = re.sub(r'\s{2,}', ' ', result).strip('-').strip()

    # 5. 限制长度
    if len(result) > 40:
        result = result[:37] + '...'

    return result


# ═══════════════════════════════════════════════════════
# 快速自测
# ═══════════════════════════════════════════════════════
if __name__ == '__main__':
    # 测试1：价格核验
    print('=== 测试①价格核验 ===')
    test_content = 'BTC今天从$81,188直接砸到$75,158，整整6000刀。上方$80,390是关键压力。'
    ok, reason, detail = guard_before_post(test_content, sym='BTC', check_state_freshness=False)
    print(f'  结果: {ok} | {reason}')

    # 测试2：梵天术语检测
    print('=== 测试②梵天术语 ===')
    test_content2 = 'BTC今日分析：ZeroFlip0.2%+达摩院WEAK，CHOP_MID体制，等方向。'
    ok2, r2, d2 = guard_before_post(test_content2, sym='BTC', check_state_freshness=False)
    print(f'  结果: {ok2} | {r2}')
    print(f'  泄露术语: {d2.get("terms",{}).get("leaked",[])}')

    # 测试3：姓赵不宣口味
    print('=== 测试③口味检测 ===')
    test_content3 = '根据以上分析，综合来看BTC短期偏多。从技术面看，从基本面看都支持多头。建议投资者注意风险。'
    ok3, r3, d3 = guard_before_post(test_content3, sym='BTC', check_state_freshness=False)
    print(f'  结果: {ok3} | {r3}')

    # 测试4：topic清洁
    print('=== 测试④topic清洁 ===')
    dirty_topics = [
        ('BTC81730刀刃上-ZeroFlip0.2%+达摩院WEAK+双边猎杀方向待定', 81730),
        ('BTC84898假突破猎杀-三天阴跌80758-等反弹空结构', 80758),
        ('BTC78K震荡FVG磁铁-方仓100%多头-等77271命门验证', 78220),
    ]
    for raw, price in dirty_topics:
        cleaned = clean_topic(raw, price)
        print(f'  原: {raw[:50]}')
        print(f'  → {cleaned}')
        print()
