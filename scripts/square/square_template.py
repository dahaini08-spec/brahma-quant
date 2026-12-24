#!/usr/bin/env python3
"""
square_template.py — 姓赵不宣广场统一品牌模板引擎 v1.0
[设计院封印 2026-09-11 苏摩111]

替代旧版LLM重写（rewrite_as_trader），改纯Python模板填充：
  - 0秒延迟（vs LLM 45秒超时）
  - 0风格漂移（vs LLM每次不同语气）
  - 0内部术语泄漏（模板不产生禁用词）
  - 100%品牌统一（每帖🌿前缀+📊后缀）

5套模板：
  1. 旗舰帖 — 战场报告（80维全输出）
  2. 深度分析帖 — "X美元的Y"四段式+方向表态
  3. 信号帖 — 异动捕捉（20维SMC+OI+FR+清算）
  4. 教育帖 — 实盘案例教学（1个SMC概念+当日实盘）
  5. 宏观帖 — 事件前瞻（宏观+体制+影响标的）
  6. 热度帖 — 争议钩子+数据锤+互动引爆
  7. 交易闭环帖 — 入场/持仓/平仓三段式

v2.0变更 2026-09-14 苏摩111：
  - 新增模板B/D/E
  - 所有模板加互动钩子
  - 审计函数放行互动引导
  - 标题签名化统一品牌识别
"""

from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
UTC = timezone.utc

# ═══════════════════════════════════════════════════════════════
# 统一品牌锚点
# ═══════════════════════════════════════════════════════════════

BRAND_PREFIX = ''  # 顶端不出现IP，放在后缀
# [2026-10-20 苏摩111] 强制追加U本位合约币种标注，全库自动生效
# [2026-11-06 苏摩111] 币安新规：正文中移除返佣链接，只保留品牌签名
# 原：注册享20%手续费折扣 🔗 www.bsmkweb.cc/register?ref=XZBX666 → 已移除
BRAND_SUFFIX = ('🌿 姓赵不宣 | 仅供参考\n'
                '$BTC $ETH #BTC #ETH #合约交易 #永续合约')
def get_todays_stance(sym='BTC') -> str:
    """[2026-12-24 苏摩111] 顶层KOL升级: 每帖注入「今天我的操作」金句
    核心：姓赵不宣是有仓位的活人，不是数据播报机器
    """
    try:
        import json as _j; from pathlib import Path as _P
        st = _j.loads((_P(__file__).parent.parent.parent / 'data' / f'brahma_state_{sym.lower()}.json').read_text())
        price  = float(st.get('price', 0) or 0)
        sig    = st.get('signal_dir', '')
        vip    = st.get('vip_status', 'WAIT')
        entry_lo = float(st.get('entry_lo', 0) or 0)
        entry_hi = float(st.get('entry_hi', 0) or 0)
        sl     = float(st.get('sl', 0) or 0)
        tp1    = float(st.get('tp1', 0) or 0)
        lsr    = float(st.get('lsr_retail', 65) or 65)

        if price <= 0:
            return ''

        # 有信号+有入场区间
        if sig == 'SHORT' and entry_lo > 0 and sl > 0:
            return (f'▎我的操作：等BTC反弹到${entry_hi:,.0f}~${entry_lo:,.0f}附近收阴确认，空单入场，'
                    f'止损${sl:,.0f}，仓位S档5%。不到位置不追。')
        elif sig == 'LONG' and entry_lo > 0 and sl > 0:
            return (f'▎我的操作：等BTC回踩${entry_lo:,.0f}~${entry_hi:,.0f}附近收阳确认，多单入场，'
                    f'止损${sl:,.0f}，仓位S档5%。等价格来找我。')
        elif sig in ('SHORT', 'LONG'):
            # 有方向但没入场区间
            dir_cn = '空单' if sig == 'SHORT' else '多单'
            return f'▎我的操作：方向偏{("空" if sig=="SHORT" else "多")}，但入场条件未触发，今天空仓等信号。'
        else:
            # WAIT/NEUTRAL
            return (f'▎我的操作：今天空仓。散户{lsr:.0f}%做多，结构不支持进场，'
                    f'宁可踏空，不要在胜率不够的位置开枪。')
    except Exception:
        return ''

LIVE_CTA = '关注我，每晚21:00直播+SMC教学'  # [2026-09-30 苏摩111] 发帖清单#2：签名前必须带CTA，全库原缺失
REFERRAL_CTA = ''  # [2026-11-06 苏摩111] 新规移除返佣链接

# [2026-11-28 苏摩111 限流关闭] VIP_CTA_POOL清空
VIP_CTA_POOL = []

def _get_resistance(state: dict, price: float = 0) -> float:
    """获取真实压力位：必须在价格上方，否则用BB上轨替代
    [2026-12-02 苏摩111 P0] 修复: liq_wall/liq_short有时在价格下方导致价格逻辑错误
    """
    if price <= 0:
        price = float(state.get('price', 0) or 0)
    if price <= 0:
        return 0.0
    # 优先：liq_short/liq_wall（若在价格上方）
    for k in ('liq_short', 'liq_wall'):
        v = float(state.get(k, 0) or 0)
        if v > price * 1.001:  # 至少0.1%以上才算压力
            return v
    # 降级：swing_high / bb_upper_1h / high_24h
    for k in ('swing_high', 'bb_upper_1h', 'bb_upper', 'high_24h'):
        v = float(state.get(k, 0) or 0)
        if v > price * 1.001:
            return v
    return 0.0


def _get_support(state: dict, price: float = 0) -> float:
    """获取真实支撑位：必须在价格下方，否则用BB下轨替代
    [2026-12-02 苏摩111 P0] 修复: liq_pool/liq_long有时在价格上方导致支撑显示错误
    """
    if price <= 0:
        price = float(state.get('price', 0) or 0)
    if price <= 0:
        return 0.0
    # 优先：liq_long/liq_pool（若在价格下方）
    for k in ('liq_long', 'liq_pool'):
        v = float(state.get(k, 0) or 0)
        if 0 < v < price * 0.999:  # 至少0.1%以下才算支撑
            return v
    # 降级：bb_lower_1h / swing_low / low_24h
    for k in ('bb_lower_1h', 'bb_lower', 'bb_1h_lo', 'swing_low', 'low_24h'):
        v = float(state.get(k, 0) or 0)
        if 0 < v < price * 0.999:
            return v
    return 0.0


def _get_vip_cta() -> str:
    """[2026-11-28 苏摩111 限流关闭] 自动帖不返回VIP引流"""
    return ""
AI_WATERMARK = ''  # [2026-10-03 苏摩111] 禁止出现AI生成水印

# 互动钩子库
INTERACTION_HOOKS = {
    # [2026-10-20 苏摩111] 新规则升级：互动奖励金按周结算，每条评论=真实收益
    # 核心原则：A/B/C强迫选择 > 开放式提问；具体场景 > 泛泛而谈；承诺回应 > 单向输出
    'battlefield': (
        # [2026-11-30 苏摩111 P0] 升级为价位型站队，热度更高
        '你今天怎么看？\n'
        '评论 A（偏空，等反弹做空）B（偏多，等回踩做多）C（方向不明，空仓等）\n'
        '——说说你的关键价位，我来评。'
    ),
    'deep_analysis': (
        '你现在的操作是？评论 A（空仓等信号）B（已持多）C（已持空）D（做了反方向）\n'
        '——说实话，我不评判，只想看真实数据。'
    ),
    'signal': (
        '这个异动你会怎么做？评论 A（直接追）B（等回踩结构）C（不碰，太乱）\n'
        '——选B的人说说你在等什么价位。'
    ),
    'education': (
        '这个错误你犯过吗？评论 A（犯过，亏了不少）B（犯过，但没亏）C（没犯过）\n'
        '——选A的说说你当时怎么想的，最能帮到后来人。'
    ),
    'macro': (
        '大数据前你怎么处理仓位？评论 A（全清仓等结果）B（留半仓赌方向）C（加仓，有明确判断）\n'
        '——选C的说说你判断的方向，我来点评。'
    ),
    'heat': (
        '你现在站哪边？评论 A（看多，等回踩买）B（看空，等反弹空）C（观望，方向不明）\n'
        '——票数我会在直播里实时展示。'
    ),
    'trade_open': (
        '这个进场你跟吗？评论 A（跟，逻辑一致）B（观望，等下一个信号）C（反向，我看法不同）\n'
        '——选C的说说你的理由，认真看。'
    ),
    'trade_close': (
        '你会在哪里止盈？评论 A（第一目标就跑）B（等第二目标）C（追踪止损拿到最后）\n'
        '——不同策略没有对错，说说你的逻辑。'
    ),
    'chart': (
        '图里哪个价位你最关注？评论 A（上方止损墙）B（下方支撑池）C（中间FVG中点）\n'
        '——最多人选的那个，我下期重点分析。'
    ),
    'video': (
        '视频里哪个点你最有疑问？评论说出来\n'
        '——每周五直播我会专门讲评论区出现最多的问题。'
    ),
    'vip_result': (
        '如果你做了这笔单，你会在哪里止盈？评论 A（第一目标）B（第二目标）C（我不会做这笔）\n'
        '——说说你不做的原因，这才是真正的学习。'
    ),
    'altcoin': (
        '你会追这个币吗？评论 A（追，已进场）B（等回踩）C（不碰山寨）\n'
        '——选A的说说你的止损在哪，我帮你看看合不合理。'
    ),
    'opinion': (
        '你今天的判断和我一样吗？评论 A（一致，也在等）B（不一致，我已进场）C（方向相反）\n'
        '——选B或C的说说你的入场逻辑。'
    ),
    'controversy': (
        '你的经历是哪种？评论 A/B/C 选项——\n'
        '最多人选的选项，我下期直播深度拆解。'
    ),
    'forecast': (
        '你这周的判断是什么？评论 A（看涨突破）B（区间震荡）C（看跌下破）\n'
        '——周日收盘我们一起来对照谁判断更准。'
    ),
}

# ═══════════════════════════════════════════════════════════════
# 1. 旗舰帖模板 — 战场报告
# ═══════════════════════════════════════════════════════════════

def build_battlefield_report(sym, analysis_data):
    """
    旗舰帖：战场报告，观点先行+数据支撑
    核心改变：不罗列数据，先给判断，再用数据解释为什么
    """
    date_str = datetime.now(CST).strftime('%m/%d')

    regime = analysis_data.get('regime', 'CHOP_MID')
    score = analysis_data.get('score', 0)
    fvg_dir = analysis_data.get('fvg_dir', 'NEUTRAL')
    fvg_magnet = analysis_data.get('fvg_magnet', 0)
    fvg_pct = analysis_data.get('fvg_pct', 0)
    liq_wall = analysis_data.get('liq_wall', 0)
    liq_pool = analysis_data.get('liq_pool', 0)
    liq_wall_pct = analysis_data.get('liq_wall_pct', 0)
    liq_pool_pct = analysis_data.get('liq_pool_pct', 0)
    oi_signal = analysis_data.get('oi_signal', 'NO_DATA')
    cvd_1h = analysis_data.get('cvd_1h', 0)
    big_long = analysis_data.get('big_long', 50)
    retail_long = analysis_data.get('retail_long', 50)
    hurst = analysis_data.get('hurst', 0.5)
    kappa = analysis_data.get('kappa', 0)
    fr = analysis_data.get('fr', 0)
    atr_1h = analysis_data.get('atr_1h', 0)
    atr_4h = analysis_data.get('atr_4h', 0)
    price = analysis_data.get('price', 0)
    failure_state = analysis_data.get('failure_state', 'GREEN')
    entry_lo = analysis_data.get('entry_lo', 0)
    entry_hi = analysis_data.get('entry_hi', 0)
    sl = analysis_data.get('sl', 0)
    tp1 = analysis_data.get('tp1', 0)
    tp2 = analysis_data.get('tp2', 0)
    bias = analysis_data.get('bias', 'NONE')
    vip_status = analysis_data.get('vip_status', 'WAIT')

    regime_cn = _translate_regime(regime)

    # ── 核心观点生成（观点先行）──
    view_point = _generate_viewpoint(
        sym, regime, score, fvg_dir, fvg_magnet, price,
        liq_wall, liq_pool, oi_signal, cvd_1h,
        big_long, retail_long, hurst, kappa, bias, vip_status
    )

    # ── 操作建议（可执行）──
    action_line = _generate_action(
        fvg_dir, fvg_magnet, price, liq_wall, liq_pool,
        oi_signal, entry_lo, entry_hi, sl, tp1, bias, vip_status
    )

    # ── 矛盾/风险点 ──
    contradiction = _generate_contradiction(
        fvg_dir, oi_signal, big_long, retail_long, hurst, kappa
    )

    # 失效期
    failure_desc = ''
    if failure_state == 'RED':
        failure_desc = '\n⚠️ 失效期RED → 仓位减半'
    elif failure_state == 'YELLOW':
        failure_desc = '\n⚠️ 失效期YELLOW → 仓位×0.75'

    lines = [
        f'早间战场报告 {date_str}',
        f'',
        f'{view_point}',
        f'',
        f'操作建议：',
        f'{action_line}',
        f'',
    ]
    if contradiction:
        lines.append(f'风险提示：{contradiction}')
        lines.append(f'')
    if failure_state == 'RED':
        lines.append('当前市场处于失效期，信号不可靠，仓位减半。')
        lines.append(f'')
    lines.extend([
        AI_WATERMARK,
        f'{BRAND_SUFFIX}',
        f'${sym} #{sym}'  # [2026-10-20] BRAND_SUFFIX已含，避免220095超限,
        f'',
        f'{INTERACTION_HOOKS["battlefield"]}',
    ])
    return '\n'.join(lines)


def build_battlefield_report_combined(analysis_by_sym: dict) -> str:
    """
    BTC/ETH合并战场报告（单帖）：主题钩子→两币判断→两币操作→风险→互动
    [2026-09-27 苏摩111 P0-2] 接入位置：square_auto_post.py run()（日发1:30/9:30两轮心cron）
    复盘实锤：早间战场报告周发14帇0爆款，数据开头无钩子；合并后频率减半，
    主题钩子开头（事件反直觉公式），两币并重对比引导读者关注差异。
    数据缺失时任何币种降级为观察句，不酷刑、不崩溃（守卫：audit len>=100）。
    """
    data_btc = analysis_by_sym.get('BTC', {})
    data_eth = analysis_by_sym.get('ETH', {})
    date_str = datetime.now(CST).strftime('%m/%d')

    def _num(sym, field, default=0.0):
        v = analysis_by_sym.get(sym, {}).get(field, default)
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    def _short(sym, field, fmt='{:,.0f}', default=0.0):
        v = _num(sym, field, default)
        if v == default:
            return ''
        return fmt.format(v)

    # [2026-12-02 苏摩111 P0] 方向守卫：从brahma_state直接读正确方向价位
    def _resist(sym):
        """真实压力位（上方）— [2026-12-20 苏摩111 P0] price=0时强制从state获取实时价"""
        price = _num(sym, 'price', 0) or float(analysis_by_sym.get(sym,{}).get('price',0) or 0)
        # [P0修复] price=0时必须从brahma_state获取实时价，否则方向守卫完全失效
        if price <= 0:
            try:
                import json as _jp; from pathlib import Path as _PPp
                _sp0 = _PPp(__file__).parent.parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
                price = float(_jp.loads(_sp0.read_text()).get('price',0) or 0)
            except: pass
        if price <= 0:
            return 0.0  # 价格未知时拒绝输出任何价位
        # 先尝试analysis_by_sym里的字段
        for f in ('liq_short','liq_wall'):
            v = _num(sym, f, 0)
            if v > 0 and v > price * 1.005:  # [2026-12-20 P0] 至少0.5%以上才算有效压力
                return v
        # 降级：brahma_state bb_upper
        try:
            import json as _jj; from pathlib import Path as _PP
            _sp = _PP(__file__).parent.parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
            if _sp.exists():
                _st = _jj.loads(_sp.read_text())
                _p = float(_st.get('price',0) or price)
                for _k in ('liq_short','liq_wall','bb_upper_1h','bb_upper','swing_high','high_24h'):
                    _v = float(_st.get(_k,0) or 0)
                    if _v > 0 and _v > _p * 1.005:  # 0.5%门槛
                        return _v
        except Exception: pass
        return 0.0

    def _support(sym):
        """真实支撑位（下方）— [2026-12-20 苏摩111 P0] price=0时强制从state获取实时价"""
        price = _num(sym, 'price', 0) or float(analysis_by_sym.get(sym,{}).get('price',0) or 0)
        # [P0修复] 同_resist
        if price <= 0:
            try:
                import json as _jp2; from pathlib import Path as _PPp2
                _sp0 = _PPp2(__file__).parent.parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
                price = float(_jp2.loads(_sp0.read_text()).get('price',0) or 0)
            except: pass
        if price <= 0:
            return 0.0
        for f in ('liq_long','liq_pool'):
            v = _num(sym, f, 0)
            if v > 0 and v < price * 0.995:  # [2026-12-20 P0] 至少0.5%以下才算有效支撑
                return v
        # 降级：brahma_state bb_lower
        try:
            import json as _jj2; from pathlib import Path as _PP2
            _sp = _PP2(__file__).parent.parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
            if _sp.exists():
                _st = _jj2.loads(_sp.read_text())
                _p = float(_st.get('price',0) or price)
                for _k in ('liq_long','liq_pool','bb_lower_1h','bb_lower','bb_1h_lo','swing_low','low_24h'):
                    _v = float(_st.get(_k,0) or 0)
                    if _v > 0 and _v < _p * 0.995:  # 0.5%门槛
                        return _v
        except Exception: pass
        return 0.0

    btc_wall_v = _resist('BTC')
    btc_pool_v = _support('BTC')
    eth_wall_v = _resist('ETH')
    eth_pool_v = _support('ETH')
    btc_wall = f'{btc_wall_v:,.0f}' if btc_wall_v else ''
    btc_pool = f'{btc_pool_v:,.0f}' if btc_pool_v else ''
    eth_wall = f'{eth_wall_v:,.0f}' if eth_wall_v else ''
    eth_pool = f'{eth_pool_v:,.0f}' if eth_pool_v else ''

    # [2026-12-03 苏摩111 P0] signal_dir→bias映射（brahma_state直接存signal_dir字段）
    def _bias(d):
        b = d.get('bias') or d.get('signal_dir','')
        if isinstance(b, str) and b.upper() in ('LONG','SHORT','WATCH','WAIT','NONE','NEUTRAL'):
            return b.upper() if b.upper() not in ('WATCH','WAIT','NEUTRAL') else 'NONE'
        return 'NONE'
    bias_map = {'BTC': _bias(data_btc), 'ETH': _bias(data_eth)}
    n_bear = sum(1 for b in bias_map.values() if b == 'SHORT')
    n_bull = sum(1 for b in bias_map.values() if b == 'LONG')

    # ── 主题钩子：IP烙印句式库（2026-11-10 苏摩111升级）──
    # 原则：反直觉开篇 > 数据播报；个人立场 > 中立叙述；制造悬念 > 给出答案
    import random as _rnd_hook
    _btc_lsr_now = analysis_by_sym.get('BTC',{}).get('lsr_retail',0) or 0
    _eth_lsr_now = analysis_by_sym.get('ETH',{}).get('lsr_retail',0) or 0
    _lsr_max = max(_btc_lsr_now, _eth_lsr_now)
    _beijing_h = datetime.now(CST).hour
    _period_str = '早盘' if _beijing_h < 11 else ('午间' if _beijing_h < 13 else ('午后' if _beijing_h < 18 else '晚间'))

    if n_bear >= 1 and n_bull >= 1:
        # 分歧行情：IP最强叙事
        _div_hooks = [
            f'BTC和ETH今天走向了两个方向。这种分歧在历史上只有一个结局：弱的那个会被补跌。',
            f'同一个市场，两个主流币方向相反。不是我的系统出错了，是主力在同时做两笔对冲单。',
            f'分歧盘面里最危险的操作是：两个都做。今天我只动其中一个。',
            f'BTC和ETH出现方向分歧，这种时候追任何一边都是赌。我的原则：只做确认那边，另一边放弃。',
        ]
        hook = _rnd_hook.choice(_div_hooks)
        if bias_map.get('BTC') == 'SHORT':
            hook += f'  今天BTC方向偏空，ETH系统偏多。我的选择：只看空BTC。'
            hook += f'  （BTC市值权重更高，分歧时BTC方向为主导参考）'
        else:
            hook += f'  今天ETH方向偏空，BTC偏多。我的选择：只看空ETH。'
            hook += f'  （BTC系统为多信号，优先跟随BTC方向为主）'
    elif n_bear == 2:
        # [2026-11-30 苏摩111] 升级hook：价格数字+情绪疑问公式
        _btc_p_now = float(analysis_by_sym.get('BTC',{}).get('price',0) or 0)
        _p_str = f'BTC在${_btc_p_now:,.0f}' if _btc_p_now > 0 else 'BTC今天'
        _bear_hooks = [
            f'{_p_str}——散户{_lsr_max:.0f}%做多，止损墙就在头顶。谁在对面接单？',
            f'{_p_str}，所有人都在等反弹。等的人越多，反弹力度越弱。',
            f'止损墙就在上方，散户{_lsr_max:.0f}%做多——主力今天要做的事，你猜到了吗？',
            f'今天方向偏空，但我不追。等散户先死一批，再说。',
            f'今天两个盘子都偏空。最危险的不是做空太早，是做多太晚。',
            f'大多数人在等反弹。我在等他们的止损被扫——然后才是我的机会。',
        ]
        hook = _rnd_hook.choice(_bear_hooks)
    elif n_bull == 2:
        _bull_hooks = [
            f'多头结构成立——但谁在对面接单？散户{_lsr_max:.0f}%做多，主力在等什么？',
            f'{_p_str}偏多了。问题不是「买不买」，是「在哪里买，才不会被洗掉」。',
            f'两个盘子都偏多。第一波冲击高点的那根K线，不是买点，是陷阱。',
            f'多信号来了——等回踩确认再进，不追第一波。进场条件在下面。',
        ]
        hook = _rnd_hook.choice(_bull_hooks)
    else:
        # [2026-11-30 苏摩111] WAIT hook升级：制造悬念感
        _btc_p_wait = float(analysis_by_sym.get('BTC',{}).get('price',0) or 0)
        _pw_str = f'BTC在${_btc_p_wait:,.0f}' if _btc_p_wait > 0 else 'BTC今天'
        _wait_hooks = [
            f'{_pw_str}——两个盘子压缩中，能量在积累。方向出来的时候会很快，现在追是最危险的时候。',
            f'{_pw_str}区间过窄，这种幅度进场的期望值是负的。今天我空仓，等更好的机会。',
            f'清算地图上方止损墙和下方支撑池距离都不到1.5%——主力还没动，我也不动。',
            f'BTC压缩中，散户在等方向，主力在等散户站好队。谁先追，谁先被扫。',
            # [2026-12-24 苏摩111 Stanley图04] 反常识钩子
            f'今天空仓——不是因为看不懂，是因为看懂了但胜率不够。这两件事有本质区别。',
            f'最危险的时候不是暴跌，是所有人都在等同一个价位——今天就是这种盘面。',
            f'{_pw_str}，区间里做单=在无人区搏方向。今天最贵的操作是手痒。',
            f'今天两个盘子都没有高确定性信号。等待本身就是一种仓位——而且是最安全的那种。',
        ]
        hook = _rnd_hook.choice(_wait_hooks)

    # [2026-12-01 苏摩111] 昨日预测兑现前置句——最强信任建立方式（赵财神复盘借鉴）
    _track_prefix = ''
    try:
        import sys as _trs; _trs.path.insert(0, str(_Path(__file__).parent))
        from square_track_record import build_track_record_line
        _btc_price_now = float(analysis_by_sym.get('BTC',{}).get('price',0) or 0)
        _tr_line = build_track_record_line('BTC', _btc_price_now)
        if _tr_line:
            _track_prefix = _tr_line + '\n\n'
    except Exception:
        pass

    # ── 两币并重判断（每币1~2句，数据缺失降级观察句） ──
    segments = []
    for sym in ('BTC', 'ETH'):
        d = analysis_by_sym.get(sym, {})
        b = d.get('bias', 'NONE')
        # [2026-12-02 苏摩111 P0] 用守卫版本确保压力在上方、支撑在下方
        wall_v = _resist(sym)
        pool_v = _support(sym)
        wall = wall_v or d.get('liq_wall')
        pool = pool_v or d.get('liq_pool')
        wall_s = f'{wall_v:,.0f}' if wall_v else _short(sym, 'liq_wall')
        pool_s = f'{pool_v:,.0f}' if pool_v else _short(sym, 'liq_pool')
        # [2026-12-03 苏摩111 P0] 区间守卫：pressure-support距离<1.5%→强制WAIT
        # 根因：震荡区间内wall/pool过近→给出无法操作的假价位→读者按此交易即亏损
        _price_now = wall_v if wall_v else _num(sym, 'price', 0)
        _interval_pct = 0.0
        if wall_v > 0 and pool_v > 0 and _price_now > 0:
            _interval_pct = (wall_v - pool_v) / _price_now * 100
        _force_wait = (_interval_pct > 0 and _interval_pct < 1.5)

        if b == 'SHORT' and not _force_wait:
            parts = []
            if wall_s:
                parts.append(f'上方止损墙${wall_s}是反弹阻力')
            if pool_s:
                parts.append(f'下方支撑池${pool_s}是目标')
            if parts:
                seg = f'{sym}：今天偏空。' + '，'.join(parts) + '。'
            else:
                _d = analysis_by_sym.get(sym, {})
                _w = float(_d.get('liq_short',0) or _d.get('liq_wall',0) or 0)
                seg = (f'{sym}：今天偏空。🚧 等反弹到${_w:,.0f}附近收阴再入场。'
                       if _w > 0 else f'{sym}：今天偏空。等反弹到止损墙收阴确认再入场。')
        elif b == 'LONG' and not _force_wait:
            parts = []
            if pool_s:
                parts.append(f'下方支撑池${pool_s}是回踩买点')
            if wall_s:
                parts.append(f'上方止损墙${wall_s}是目标')
            if parts:
                seg = f'{sym}：今天偏多。' + '，'.join(parts) + '。'
            else:
                _d = analysis_by_sym.get(sym, {})
                _p = float(_d.get('liq_long',0) or _d.get('liq_pool',0) or 0)
                seg = (f'{sym}：今天偏多。🛡️ 等回踩${_p:,.0f}收阳确认再试多。'
                       if _p > 0 else f'{sym}：今天偏多。等回踩支撑收阳确认再试多。')
        elif b in ('SHORT','LONG') and _force_wait:
            # 区间过窄→降级为WAIT表述，不给假价位
            _dir = '判空' if b=='SHORT' else '看多'
            seg = (f'{sym}：今天不动手，区间只有{_interval_pct:.1f}%，胜率不支持进场。'
                   + '\n  等哪边先破，跟那边——不猜中间位置。')
        else:
            # [2026-11-28 苏摩111] WAIT场景加价位emoji视觉强调
            if wall_s and pool_s:
                seg = (f'{sym}：今天不给方向，两侧触发再动手。\n'
                       f'  🔼 破${wall_s} 看多  |  🔽 破${pool_s} 看空')
            else:
                seg = f'{sym}：今天不给方向，两侧触发再动手。'
        segments.append(seg)

    # ── 操作建议：逐币调单行（ENTER才出挂单区，WAIT出等待触发条件） ──
    action_lines = []
    for sym in ('BTC', 'ETH'):
        d = analysis_by_sym.get(sym, {})
        vip = d.get('vip_status', 'WAIT')
        b = d.get('bias', 'NONE')
        lo = d.get('entry_lo')
        hi = d.get('entry_hi')
        sl = d.get('sl')
        tp1 = d.get('tp1')
        def _fmt(v, spec=',.0f'):
            try:
                return format(float(v), spec)
            except (TypeError, ValueError):
                return ''
        if vip == 'ENTER' and lo and hi and sl:
            emoji = '🔴' if b == 'SHORT' else '🟢'
            side = '空单' if b == 'SHORT' else '多单'
            line = f'{emoji} {sym}{side}挂单区${_fmt(lo)}~${_fmt(hi)}'
            line += f'｜止损${_fmt(sl)}'
            if tp1:
                line += f'｜目标${_fmt(tp1)}'
            action_lines.append(line)
        else:
            wall_s2 = _short(sym, 'liq_wall')
            pool_s2 = _short(sym, 'liq_pool')
            line = f'{sym}：暂无单，等结构触发。'
            if wall_s2 and pool_s2:
                line += f'反弹到${wall_s2}+收阴看空确认；回踩${pool_s2}+收阳看多确认。'
            action_lines.append(line)

    # ── 共性推理层：双币同向→跨市场推理，反向→轮动信号 ──
    # [2026-09-28 苏摩111] 接入位置：build_battlefield_report_combined（快照帖升级，差距分析修复B线）
    # 数据条件→叙事映射：同向=杠杆情绪一致放大下破/上破概率；反向=板块轮动
    cross_inference = ''
    if n_bear == 2:
        cross_inference = ('两个盘子同判空——BTC和ETH的杠杆情绪是一致的，'
                          '全市场都在防下破。这种一致性本身就是信号：'
                          '当所有人都看空时，下破的阻力反而变小，但假跌破的概率也变大。'
                          '我倾向把它当警报而不是入场券：等反弹到止损墙收阴再动手，不提前抢跑。')
    elif n_bull == 2:
        cross_inference = ('两个盘子同看多——杠杆情绪一致偏多，全市场都在押上破。'
                          '一致看多意味着对面空头的燃料在减少，逼空行情可能加速，'
                          '但追高位置最容易被收割。等回踩支撑池收阳再跟，不追第一波。')
    elif n_bear == 1 and n_bull == 1:
        cross_inference = ('BTC和ETH方向分裂——这不是噪音，是板块轮动的第一步。'
                          '大资金在两个盘子间腾挪仓位，通常弱币先跌、强币后跌（或反之）。'
                          '这种时候只做方向明确的那一边，另一边看戏。')
    else:
        cross_inference = ('BTC和ETH今天都没给方向——两个盘子同时沉默时，'
                          '最大的风险不是亏钱，是手痒。区间里硬做，盈亏比天然吃亏，'
                          '不如等两边任一边走出来再跟。')

    # ── 组装 ──
    # [2026-09-30 苏摩111] 标题时段跟北京时间走：<6点凌晨 / 6-11早盘 / 11-13午间 / 13-18午后 / 18-24晚间
    # （cron 01:30/09:30 UTC = 北京09:30/17:30，过去都叫"早盘"是时区错位）
    beijing_hour = datetime.now(CST).hour
    if beijing_hour < 6:
        period = '凌晨'
    elif beijing_hour < 11:
        period = '早盘'
    elif beijing_hour < 13:
        period = '午间'
    elif beijing_hour < 18:
        period = '午后'
    else:
        period = '晚间'
    # [P0 2026-10-04 苏摩111] 标题改悬念式，根据bias动态生成
    import random as _rand
    # [2026-11-22 苏摩111] 标题库扩充20个/组 + 7天去重锁，根治同日标题重复
    _TITLES_BEAR2 = [
        f'今天BTC要向下走——但有一个细节大多数人没注意',
        f'两个盘子都在发同一个信号，你读懂了吗？',
        f'BTC+ETH同时偏空，散户74%做多——主力今天要去哪里？',
        f'空头主导的盘面，猎杀方向在哪？{date_str}',
        f'今天不给多信号——等的才是机会',
        f'空头进场的节奏你看到了吗？{date_str}',
        f'主力今天走的是这条路，散户猜错了',
        f'两个盘子都在等猎杀点——哪个位置先破？',
        f'今天数据说：别多，等。我的理由在这里',
        f'空头结构没破，这波反弹只是油箱里最后一升油',
        f'大多数人今天在等反弹做多，但数据说的是另一件事',
        f'BTC开始压缩了——方向选择前散户会被洗一次',
        f'OI没降、FR没极端，空头子弹还没打完{date_str}',
        f'今天唯一正确的问题：止损在哪里不在哪里做',
        f'清算地图已经画好，主力要去的价位就在下方',
        f'双空信号背后的逻辑——不是看跌，是看清楚',
        f'反弹是给空头更好的入场价，不是多头的救星',
        f'方向偏空，我不抗议——{date_str}执行逻辑',
        f'今天BTC最重要的价位，多数人没在盯',
        f'量能萎缩+止损密集，这种结构方向只有一个',
    ]
    _TITLES_BULL2 = [
        f'多头回来了？先别急着追，看完这个再说',
        f'BTC+ETH同时看多，但有一件事让我还没动手',
        f'今天可能是入场窗口，条件是这两个',
        f'系统给多信号了，我在等一个确认再说',
        f'多头结构成立——但谁在对面接单？{date_str}',
        f'空头止损开始触发了——这是真反转还是假突破？',
        f'两个盘子都在蓄力，多头的第一步是守住这个位置',
        f'今天FR转负了，空头开始付钱给多头——这说明什么',
        f'OI在上涨中持续增加，这波不是散户在追',
        f'BTC站稳关键均线——下一步我在等这个确认',
        f'多信号出来，但我的第一笔不是全仓，是试探性建仓',
        f'今天BTC有一个位置，突破了才是真多——还没到',
        f'今天偏多，但历史说：第一波反弹是给你出逃的',
        f'清算地图上方密集——多头拉升有燃料了{date_str}',
        f'ETH和BTC同时给多信号，这种共振不多见',
        f'空头今天损失最惨的策略：在这里继续死扛',
        f'反弹成立的三个条件，今天达到了两个',
        f'今天的入场机会不是追涨，是等这个回踩位',
        f'大户在悄悄加仓——LSR数据出卖了他们',
        f'今天多头赢了一局，但这盘棋还有几步',
    ]
    _TITLES_MIXED = [
        f'一多一空：今天BTC和ETH走向分歧，主力在换什么？',
        f'两个币种今天不一样了——这不是矛盾，是信号',
        f'ETH和BTC方向分裂，历史上这种情况怎么收场',
        f'分歧盘面里，谁跟谁都是错的——今天只等这一个触发',
        f'今天最值得关注的不是哪个方向，是两个币的分歧',
        f'BTC和ETH今天走出了分叉路，弱的那个先死',
        f'一边在涨一边在跌——资金在偷偷搬家{date_str}',
        f'主流币方向分歧时，我只做确定那一边',
        f'BTC强ETH弱，这种格局历史上持续不过三天',
        f'分歧是最危险的信号——因为两边都可能是陷阱',
        f'今天两个盘子给了相反答案，我选择只听一个',
        f'ETH/BTC比值在变化——这是轮动信号还是分化？',
        f'同一个市场，两种方向，只有一种会赢{date_str}',
        f'主力今天在BTC和ETH之间做了个选择，你看出来了吗',
        f'分歧盘面的正确姿势：等待，不是两边下注',
    ]
    _TITLES_WAIT = [
        f'今天两个盘子都没给信号——等的人往往赢最多',
        f'BTC和ETH都在震荡，这是入场前最危险的时候',
        f'没有入场条件就是信号：今天为什么我不动',
        f'横盘的盘面比单边更难做——今天的逻辑在这里',
        f'市场在等，我也在等——{date_str}今日布局',
        f'今天没有入场点，这个判断需要勇气。',
        f'震荡行情最贵的操作是：乱动',
        f'BTC压缩中——能量在积累，方向还没出来',
        f'今天最重要的决策是：什么都不做',
        f'等待本身就是一种仓位——今天我空仓的理由',
        f'区间震荡第{date_str}天，出方向前不要猜',
        f'今天没有入场点，这个判断需要勇气',
        f'主力还没完成洗盘——进场等于帮他们清场',
        f'两侧都没有突破，就是告诉你：别动',
        f'静下来看盘比下单更难，今天是这种日子',
    ]

    # [2026-11-22 苏摩111] 7天去重锁：同一标题7天内不重复使用
    import hashlib as _hlib
    from pathlib import Path as _P2
    _dedup_path = _P2(__file__).parent.parent.parent / 'data' / 'title_dedup_7d.json'
    try:
        import json as _j2, time as _t2
        _used = _j2.loads(_dedup_path.read_text()) if _dedup_path.exists() else {}
        # 清理7天前的记录
        _now2 = _t2.time()
        _used = {k: v for k, v in _used.items() if _now2 - v < 7 * 86400}
    except Exception:
        _used = {}

    def _pick_fresh(pool):
        """从pool里随机选一个7天内没用过的标题"""
        _pool2 = [t for t in pool if _hlib.md5(t.encode()).hexdigest()[:8] not in _used]
        if not _pool2:  # 全部用过，重置
            _pool2 = pool
        chosen = _rand.choice(_pool2)
        # 写入去重记录
        try:
            import json as _j3, time as _t3
            _used[_hlib.md5(chosen.encode()).hexdigest()[:8]] = _t3.time()
            _dedup_path.write_text(_j3.dumps(_used, ensure_ascii=False))
        except Exception:
            pass
        return chosen

    if n_bear == 2:
        _title = _pick_fresh(_TITLES_BEAR2)
    elif n_bull == 2:
        _title = _pick_fresh(_TITLES_BULL2)
    elif n_bear >= 1 and n_bull >= 1:
        _title = _pick_fresh(_TITLES_MIXED)
    else:
        _title = _pick_fresh(_TITLES_WAIT)
    # [2026-11-28 苏摩111] 排版升级：分隔线+数据块+视觉层次
    lines = [_title, '']
    # [2026-12-01 苏摩111] 兑现前置句注入（若有则在hook之前）
    if _track_prefix.strip():
        lines.append(_track_prefix.strip())
        lines.append('')
    lines.append(hook)
    # [2026-12-09 苏摩111 P1] 简短互动CTA提前到第二段（保证在日志preview120字内）
    # 完整版CTA仍在结尾，这里是简化引导句
    _cta_preview = INTERACTION_HOOKS["battlefield"].split('\n')[0] if INTERACTION_HOOKS.get("battlefield") else ''
    lines.append('')
    lines.append('─' * 20)
    lines.append('')
    for seg in segments:
        lines.append(seg)
    lines.append('')
    lines.append('─' * 20)
    lines.append('')
    lines.append(cross_inference)
    lines.append('')
    lines.append('▎操作上：')
    for a in action_lines:
        lines.append(a)
    lines.append('')

    # 失效期（取两币更差）
    failure_states = [d.get('failure_state', 'GREEN') for d in (data_btc, data_eth)]
    if 'RED' in failure_states:
        lines.append('当前市场处于失效期，信号不可靠，仓位减半。')
        lines.append('')
    elif 'YELLOW' in failure_states:
        lines.append('失效期YELLOW，仓位打折。')
        lines.append('')

    # [2026-10-06 苏摩111] P0人格层：把梵天数据翻译为有立场的人话
    # 公式：当前状态 + 关键数字 + 我的操作逻辑 + 情绪钉子
    _btc_d = analysis_by_sym.get('BTC', {})
    _eth_d = analysis_by_sym.get('ETH', {})
    _btc_sl   = _btc_d.get('sl', 0) or 0
    _btc_hi   = _btc_d.get('entry_hi', 0) or 0
    _btc_pool = _btc_d.get('liq_pool', 0) or _btc_d.get('liq_long', 0) or 0
    _btc_wall = _btc_d.get('liq_wall', 0) or _btc_d.get('liq_short', 0) or 0
    _btc_cvd  = float(_btc_d.get('cvd_1h', 0) or 0)
    _btc_lsr  = float(_btc_d.get('lsr_retail', 0) or 0)
    _eth_sl   = _eth_d.get('sl', 0) or 0
    _eth_hi   = _eth_d.get('entry_hi', 0) or 0
    _eth_pool = _eth_d.get('liq_pool', 0) or _eth_d.get('liq_long', 0) or 0
    _eth_wall = _eth_d.get('liq_wall', 0) or _eth_d.get('liq_short', 0) or 0
    _eth_lsr  = float(_eth_d.get('lsr_retail', 0) or 0)
    _btc_vip  = _btc_d.get('vip_status', 'WAIT')
    _eth_vip  = _eth_d.get('vip_status', 'WAIT')

    # 生成人格判断句
    _voice_lines = []
    if n_bear == 2:  # 双空
        if _btc_hi > 0 and _btc_sl > 0:
            _btc_sl_pct = abs(_btc_hi / _btc_sl - 1) * 100 if _btc_sl > 0 else 2.0
            _nav_loss = round(5.0 * _btc_sl_pct / 100, 2)  # S档5%仓位×止损距离
            _voice_lines.append(
                f'我的操作：空单埋伏在${_btc_hi:,.0f}附近等触发，'
                f'止损${_btc_sl:,.0f}上方——这不是预测，是等价格来找我。'
            )
            # [2026-12-01 苏摩111] 仓位管理差异化——赵财神只给价位，姓赵不宣给仓位逻辑
            _voice_lines.append(
                f'仓位S档5%，这笔单最多亏NAV的{_nav_loss:.2f}%——做合约先算亏多少，再算赚多少。'
            )
        else:
            _btc_wall_ref = float(_btc_d.get('liq_short',0) or _btc_d.get('liq_wall',0) or 0)
            if _btc_wall_ref > 0:
                _voice_lines.append(f'我的操作：等BTC反弹到${_btc_wall_ref:,.0f}收阴确认再空，止损放结构失效位上方。')
                _voice_lines.append('仓位S档5%，做合约先算亏多少，再算赚多少。')
            else:
                _voice_lines.append('我的操作：没有挂单，等止损墙被触碰后再说。')
        # 优先用LSR更极端的那个币提示猎杀
        _max_lsr = max(_btc_lsr, _eth_lsr)
        _lsr_sym = 'ETH' if _eth_lsr > _btc_lsr else 'BTC'
        if _eth_lsr > 65:
            _voice_lines.append(f'ETH散户{_eth_lsr:.0f}%多头——主力最喜欢的猎杀场景，空ETH优先。')
        elif _btc_lsr > 65:
            _voice_lines.append(f'BTC散户{_btc_lsr:.0f}%多头——这种拥挤程度，主力最爱的就是清洗这批止损。')
    elif n_bull == 2:  # 双多
        if _btc_pool > 0:
            _voice_lines.append(
                f'我的操作：等BTC回踩${_btc_pool:,.0f}支撑池，'
                f'1H收阳确认再入场——追第一波的人通常是被第二波收割的那批。'
            )
        else:
            _voice_lines.append('我的操作：等回踩支撑确认，不追第一波。')
    elif n_bear >= 1 and n_bull >= 1:  # 分歧
        _voice_lines.append('我的操作：只做方向明确的那一边，另一边今天不碰。')
        if _eth_lsr > 65:
            _voice_lines.append(f'ETH散户{_eth_lsr:.0f}%多头，猎杀目标清晰——这种时候空ETH比空BTC风险小。')
    else:  # 全WAIT
        _voice_lines.append('我的操作：空仓观望。不是没机会，是两侧都没给触发条件。')
        if _btc_wall > 0 and _btc_pool > 0:
            _voice_lines.append(
                f'盯住BTC：破${_btc_wall:,.0f}=跟多；破${_btc_pool:,.0f}=跟空。'
                f'等它先选，我再跟，不猜。'
            )

    if _voice_lines:
        lines.append('')
        for _vl in _voice_lines:
            lines.append(_vl)

    # [2026-11-28 苏摩111] 结尾升级：情绪钉子 + VIP引流CTA轮转
    # 诊断根因：结尾只有签名，无号召力，读者看完就滑走
    # 修复：「结论金句」→ VIP引流 → 互动CTA → 签名
    import random as _rnd_e
    # [2026-11-28 苏摩111] 移除VIP引流，防限流；保留情绪钉子
    _CLOSER_NAILS = [
        '提前知道的人，和事后看的人，结果完全不同。',
        '等的人往往赢最多——但等的前提是知道在等什么。',
        '合约真正赚钱靠的不是运气，靠的是你比别人早知道在哪里。',
        '行情不等人。等确认信号，不追第一根K线。',
        '系统说了，我说了，剩下的看你在不在。',
    ]
    _nail = _rnd_e.choice(_CLOSER_NAILS)

    # [2026-12-01 苏摩111] SOL/BNB价位速览（赵财神复盘：四标的覆盖=停留率+3倍）
    _alt_lines = []
    try:
        import urllib.request as _ureq, ssl as _ssl2, json as _json2
        _ctx2 = _ssl2.create_default_context(); _ctx2.check_hostname=False; _ctx2.verify_mode=_ssl2.CERT_NONE
        # [2026-12-20 苏摩111 P0] 动态计算支撑/压力，不用硬编码历史价位
        # 根因: 硬编码SOL=$70/BNB=$540在当前价上方，支撑/压力方向错误
        _alt_syms = ['SOL', 'BNB']
        _alt_prices = {}
        for _as in _alt_syms:
            try:
                _url2 = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={_as}USDT'
                _r2 = _json2.loads(_ureq.urlopen(_url2, timeout=4, context=_ctx2).read())
                _alt_prices[_as] = float(_r2['price'])
            except Exception:
                pass
        if _alt_prices:
            _alt_lines.append('──────────────────')
            _alt_lines.append('📡 山寨速览')
            for _as in _alt_syms:
                _ap = _alt_prices.get(_as, 0)
                if _ap > 0:
                    # 动态支撑/压力：±3%/±6%，确保方向正确
                    _dyn_sup = _ap * 0.97
                    _dyn_res = _ap * 1.06
                    _alt_lines.append(f'{_as} ${_ap:,.2f}  🛡️ 守住${_dyn_sup:,.0f} 目标${_dyn_res:,.0f}')
            _alt_lines.append('')
    except Exception:
        pass

    # [2026-12-24 苏摩111] 层1: 注入「今天我的操作」金句
    _stance = get_todays_stance('BTC')
    lines.extend([
        AI_WATERMARK,
        '',
        _nail,
        '',
    ])
    if _stance:
        lines.extend(['', _stance, ''])
    if _alt_lines:
        lines.extend(_alt_lines)
    lines.extend([
        LIVE_CTA,
        f'{BRAND_SUFFIX}',
        f'',
        f'{INTERACTION_HOOKS["battlefield"]}',
    ])
    return '\n'.join(lines)



def inject_vip_cta(content: str, post_type: str = '') -> str:
    """[2026-11-28 苏摩111 限流风险关闭] 自动帖不注入VIP引流
    原因: 自动化VIP引流会被平台限流
    VIP引流只在手动发帖/战绩帖时使用
    """
    return content

def _generate_viewpoint(sym, regime, score, fvg_dir, fvg_magnet, price,
                       liq_wall, liq_pool, oi_signal, cvd_1h,
                       big_long, retail_long, hurst, kappa, bias, vip_status):
    """生成核心观点：用交易员语言解读数据，不是罗列数据
    [2026-09-17 设计院修复] 方向跟随交易员大脑bias，不跟随FVG单维度"""
    # 交易员大脑方向优先 = 系统真实方向
    tb_dir = bias if bias and bias != 'NONE' else None

    # === 交易员大脑=SHORT ===
    if tb_dir == 'SHORT':
        _wall_pct = (liq_wall - price) / price * 100 if liq_wall and price else 0
        if oi_signal == 'SHORT_BUILD':
            return (f'{sym}在${price:,.0f}，空头在加码。'
                    f'上方止损墙${liq_wall:,.0f}({_wall_pct:+.1f}%)是反弹阻力，'
                    f'反弹到那附近空单集中，容易被猎杀。'
                    f'剧本很清楚：反弹到止损墙受阻→回落，不追多。')
        else:
            return (f'{sym} ${price:,.0f} ｜ 信号：看空 🔴\n'
                    f'  🚧 压力 ${liq_wall:,.0f}  →  反弹阻力，空单等这里\n'
                    f'  🎯 目标 ${liq_pool:,.0f}  →  支撑池，空单第一目标\n'
                    f'中间不追多，等反弹到压力位收阴再入场。')

    # === 交易员大脑=LONG ===
    if tb_dir == 'LONG':
        if oi_signal == 'SHORT_BUILD':
            return (f'{sym} ${price:,.0f} ｜ 信号：看多 🟢\n'
                    f'  🛡️ 支撑 ${liq_pool:,.0f}（-{(1-liq_pool/price)*100:.1f}%）→ 回踩买点\n'
                    f'  🎯 目标 ${liq_wall:,.0f}（+{(liq_wall/price-1)*100:.1f}%）→ 多单第一目标\n'
                    f'等${liq_pool:,.0f}企稳+1H收阳确认再试多。')
        else:
            return (f'{sym} ${price:,.0f} ｜ 信号：看多 🟢\n'
                    f'  🛡️ 支撑 ${liq_pool:,.0f}  →  回踩买点，等这里收阳\n'
                    f'  🎯 目标 ${liq_wall:,.0f}  →  止损墙，多单第一目标\n'
                    f'不追第一波，等回踩支撑+1H收阳确认。')

    # === 交易员大脑=NONE/WATCH → 双向观察 ===
    if vip_status == 'WAIT':
        return (f'{sym}在${price:,.0f}，判断为观察。'
                f'上方止损墙${liq_wall:,.0f}，下方支撑池${liq_pool:,.0f}。'
                f'没有明确方向，等走出来再跟——不赌方向。')

    # FVG辅助描述（不决定方向）
    if fvg_dir == 'BULL' and fvg_magnet > price:
        gap_pct = (fvg_magnet - price) / price * 100
        return (f'{sym}在${price:,.0f}，FVG磁铁在上方${fvg_magnet:,.0f}（{gap_pct:+.1f}%）。'
                f'等价格到磁铁位或止损墙/支撑池附近再看结构确认，中间不动。')
    elif fvg_dir == 'BEAR' and fvg_magnet < price:
        gap_pct = (price - fvg_magnet) / price * 100
        return (f'{sym}在${price:,.0f}，FVG磁铁在下方${fvg_magnet:,.0f}（{gap_pct:+.1f}%）。'
                f'等价格到磁铁位或支撑池附近再看结构确认，中间不动。')
    else:
        return (f'{sym}在${price:,.0f}，上方止损墙${liq_wall:,.0f}，下方支撑池${liq_pool:,.0f}。'
                f'等方向走出来再跟，中间不动。')


def _generate_action(fvg_dir, fvg_magnet, price, liq_wall, liq_pool,
                     oi_signal, entry_lo, entry_hi, sl, tp1, bias, vip_status):
    """生成可操作的建议
    [2026-09-17 设计院修复] 方向跟随交易员大脑bias，不跟随FVG单维度"""
    tb_dir = bias if bias and bias != 'NONE' else None

    if vip_status == 'ENTER' and entry_lo > 0:
        if tb_dir == 'SHORT' or bias == 'SHORT':
            return f'反弹到${entry_lo:,.0f}-${entry_hi:,.0f}+1H收阴 → 做空 | 止损${sl:,.0f} | 目标${tp1:,.0f}'
        elif tb_dir == 'LONG' or bias == 'LONG':
            return f'回调到${entry_lo:,.0f}-${entry_hi:,.0f}+1H收阳 → 做多 | 止损${sl:,.0f} | 目标${tp1:,.0f}'

    # WAIT状态：跟随交易员大脑方向给监控条件
    if tb_dir == 'SHORT':
        return f'今天偏空。等价格反弹到止损墙${liq_wall:,.0f}+1H收阴=做空确认；跌破支撑池${liq_pool:,.0f}+放量=追空确认。中间不追多。'
    elif tb_dir == 'LONG':
        return f'今天偏多。等价格回调到支撑池${liq_pool:,.0f}+1H收阳=做多确认；突破止损墙${liq_wall:,.0f}+放量=追多确认。中间不追空。'
    else:
        # 交易员大脑=NONE → 双向观察
        return f'等方向选择。破止损墙${liq_wall:,.0f}+放量=追多确认；破支撑池${liq_pool:,.0f}+放量=追空确认。横盘就不动。'


def _generate_contradiction(fvg_dir, oi_signal, big_long, retail_long, hurst, kappa):
    """生成矛盾/风险点：用人话解释数据矛盾"""
    contradictions = []
    if fvg_dir == 'BULL' and oi_signal in ('SHORT_BUILD', 'LONG_UNWIND'):
        contradictions.append('结构看多但资金在做空/撤资——磁铁拉上方，但有人在高位挂空单对冲')
    if fvg_dir == 'BEAR' and big_long > 58:
        contradictions.append(f'结构看空但大户{big_long:.0f}%偏多——主力可能知道什么，别太激进追空')
    if hurst < 0.45:
        contradictions.append('Hurst低于0.5，当前是随机游走，趋势信号随时可能翻转')
    if kappa < -0.1 and fvg_dir == 'BEAR':
        contradictions.append('期权市场在买Call（看多保险），但结构看空——大资金在押反弹')
    if kappa > 0.1 and fvg_dir == 'BULL':
        contradictions.append('期权市场在买Put（看空保险），但结构看多——大资金在防跌')
    if not contradictions:
        return ''
    return '\n'.join(contradictions)


def _fvg_direction(fvg_dir, fvg_magnet, price):
    """FVG磁铁方向简述"""
    if not fvg_magnet or not fvg_dir or fvg_dir == 'NEUTRAL':
        return '无方向'
    pct = (fvg_magnet - price) / price * 100 if price > 0 else 0
    if pct > 0.5:
        return f'拉上方{pct:+.1f}%'
    elif pct < -0.5:
        return f'拉下方{pct:+.1f}%'
    return '已在当前价'


# ═══════════════════════════════════════════════════════════════
# 2. 信号帖模板 — 异动捕捉（个案深度拆解版）

# [2026-09-27 苏摩111 P0-1] 「涨了N%」疲劳模板停用
# 复盘实锤：7天13连发0爆款（425-1823浏览），固定句式被算法判重复内容降权
# 改为单币个案深度拆解：事件钩子（轮换）→ 机制拆解 → 交易员判断 → 盯盘清单
# 接入位置：square_extreme_alert.py build_signal_post（唯一调用方，签名不变）
_EXTREME_HOOKS = (
    lambda c: f'${c["sym"]} 单日振幅{c["range_pct"]:.0f}%，成交额只有{c["vol_wan"]:.0f}万U。这个涨幅的含金量，值得算清楚。',
    lambda c: f'一天{c["chg"]:+.0f}%，${c["sym"]}这根K线你敢接吗？先别急着回答。',
    lambda c: f'${c["sym"]} {c["chg"]:+.0f}%的盘面里，有个细节大多数人不看。',
    lambda c: f'又是单日{c["chg"]:+.0f}%这种级别的波动。${c["sym"]}这波，和之前见过的剧本哪里像，哪里不像？',
    lambda c: f'${c["sym"]} 今天{c["chg"]:+.0f}%。追之前，先回答一个问题：这笔钱是谁赚走的？',
)

_EXTREME_CLOSINGS = (
    '这种单边暴动的行情，见过太多次了。结论从来不变：不追。',
    '行情越热闹，越要回到基本盘。流动性、费率、结构，三样看完再说。',
    '暴动之后必有清算。我的做法从来是等它落下来，再看谁在接。',
)


def _pick_hook(sym: str, pool) -> int:
    # [2026-10-11 苏摩111] 真随机替代确定性(日期+哈希)%5
    # 根因：同一天同一币种永远同一个开头，伪轮换无效
    import random as _rnd
    return _rnd.randrange(len(pool))
# ═══════════════════════════════════════════════════════════════

def build_signal_alert(sym, chg, price, high, low, vol, fr, ls,
                       fvg_dir='', fvg_magnet=0, fvg_mid=0,
                       ob_test='', oi_signal='', cvd=0,
                       liq_above=0, liq_below=0,
                       entry_cond='', sl_price=0, tp_price=0,
                       monitor_fr='', monitor_oi=''):
    """
    信号帖 v2.0：姓赵不宣KOL叙事风格，非数据堆砌
    [设计院封印 2026-09-15 苏摩111]
    改造点：去━━━分隔符 → 自然段落 | 数据→交易员语言 | 明确方向≠等回踩确认
    """
    now_str = datetime.now(CST).strftime('%m/%d %H:%M')

    # ── 构建叙事段落 ──
    lines = []

    # [P0-1 2026-09-27] 个案钩子（轮换库），替代「大多数人看到+X%心动」疲劳句式
    pullback = (high - price) / high * 100 if high > 0 else 0
    rebound = (price - low) / low * 100 if low > 0 else 0
    range_pct = (high - low) / low * 100 if low > 0 else 0
    _ctx = {'sym': sym, 'chg': chg, 'range_pct': range_pct,
            'vol_wan': vol / 1e6 if vol else 0}
    lines.append(_EXTREME_HOOKS[_pick_hook(sym, _EXTREME_HOOKS)](_ctx))
    lines.append('')

    # 第二段：事件机制拆解（数据背书，随涨跌变体）
    if chg > 0:
        lines.append(f'今天最低{low:.4f}拉到{high:.4f}，振幅{range_pct:.0f}%，成交额只有{vol/1e6:.0f}万U。池子浅，少量资金就能打出这个涨幅，出的时候未必有人接。')
    else:
        lines.append(f'今天最高{high:.4f}砸到{low:.4f}，振幅{range_pct:.0f}%，成交额{vol/1e6:.0f}万U。杀得凶不代表有人接货，先看谁在接。')
    lines.append('')

    # 第三段：结构读（自然段落，非清单）
    structure_parts = []
    if fvg_dir and fvg_magnet:
        if fvg_dir == 'BEAR':
            structure_parts.append(f'Bear FVG中点{fvg_mid:.4f}在上方，磁铁向下拉')
        elif fvg_dir == 'BULL':
            structure_parts.append(f'Bull FVG中点{fvg_mid:.4f}在下方，磁铁向上拉')
    if ob_test:
        structure_parts.append(ob_test)
    if oi_signal:
        structure_parts.append(f'OI {_oi_short(oi_signal)}')
    if liq_above and liq_below:
        structure_parts.append(f'上方空头止损{liq_above:.4f}，下方多头止损{liq_below:.4f}')

    if structure_parts:
        lines.append('结构上：' + '，'.join(structure_parts) + '。')
        lines.append('')

    # FR解读（交易员语言）
    if fr > 0.01:
        lines.append(f'FR {fr:.4f}%，多头每8小时在付费。这笔钱不是白付的，是市场在定价「这个方向拥挤了」。')
    elif fr < -0.01:
        lines.append(f'FR {fr:.4f}%，空头在付费。轧空的火药桶，一点火星就炸。')
    else:
        lines.append(f'FR {fr:.4f}%，多空均衡，没有拥挤。')
    lines.append('')

    # 第四段：我的判断（明确方向，非"等回踩确认"）
    if chg > 0:
        if fr < -0.1:
            lines.append(f'我的判断：不追。已从高点回落{pullback:.0f}%，轧空信号确认但肉已吃完了。')
        else:
            lines.append(f'我的判断：不追。+{chg:.0f}%追进去，你在给前面的人接盘。')
    else:
        if fr < -0.05:
            lines.append(f'我的判断：不抄底。跌了{abs(chg):.0f}%不代表便宜，FR告诉我们空头在加码。')
        else:
            lines.append(f'我的判断：观望。跌{abs(chg):.0f}%后反弹{rebound:.0f}%，但没到我的入场区。')

    # 入场条件（如果有）
    if entry_cond and sl_price and tp_price:
        lines.append(f'如果真要参与：{entry_cond}，止损{sl_price:.4f}，目标{tp_price:.4f}。但说实话，这种小标的的波动，不值得用大仓位去赌。')
    elif entry_cond:
        lines.append(f'如果真要参与：{entry_cond}。但说实话，这种波动不值得用大仓位去赌。')

    lines.append('')
    lines.append(_EXTREME_CLOSINGS[_pick_hook(sym, _EXTREME_CLOSINGS)])
    lines.append('')

    # 监控信号（如果有，自然段落）
    monitor_parts = []
    if monitor_fr:
        monitor_parts.append(monitor_fr)
    if monitor_oi:
        monitor_parts.append(monitor_oi)
    if monitor_parts:
        lines.append('要盯的话：' + '；'.join(monitor_parts) + '。')
        lines.append('')

    # 品牌后缀
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'${sym} #{sym}')  # [2026-10-20] BRAND_SUFFIX已含#合约，避免220095超限
    lines.append('')
    lines.append(f'{INTERACTION_HOOKS["signal"]}')
    return '\n'.join(lines)


# ═══════════════════════════════════════════════════════════════
# 3. 教育帖模板 — 实盘案例教学
# ═══════════════════════════════════════════════════════════════

def build_education_post(edu_id, concept, definition_lines, live_example, how_to_use, historical_case=''):
    """
    教育帖：实盘案例教学
    edu_id: 编号 #001
    concept: 'Bear FVG填补'
    definition_lines: ['价格急跌时留下的空白区间...', 'Bear FVG = 下跌中形成，回填时是阻力']
    live_example: 'ETH 4H Bear FVG $2,439-$2,478\n当前$2,458 = FVG中点\n磁铁向下，目标$2,403支撑池'
    how_to_use: 'Bear FVG中点+1H收阴 → 可空\n止损放FVG上沿$2,478之上'
    historical_case: '上周BTC也走了同样的FVG填补：8/28 BULL FVG $77,200-$78,400，9/2回填到$78,193后回落3.2%'
    """
    lines = [
        f'实盘教学 #{edu_id:03d}',
        f'',
        live_example.split(chr(10))[0],
        f'',
        f'什么是{concept}？',
    ]
    for d in definition_lines:
        lines.append(d)
    lines.append(f'')
    lines.append(f'实盘：{live_example}')
    lines.append(f'')
    lines.append(f'怎么用？')
    lines.append(how_to_use)
    if historical_case:
        lines.append(f'')
        lines.append(historical_case)
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'')
    lines.append(f'{INTERACTION_HOOKS["education"]}')
    return '\n'.join(lines)


# ═══════════════════════════════════════════════════════════════
# 4. 宏观帖模板 — 事件前瞻
# ═══════════════════════════════════════════════════════════════

def build_macro_outlook(event_name, event_time, expectations,
                         hot_script, cool_script,
                         btc_regime, btc_score, eth_hurst, oi_trend,
                         action_advice, hashtag='#CPIWatch'):
    """
    宏观帖：事件前瞻
    """
    lines = [
        f'宏观前瞻',
        f'',
        f'明日{event_name} | {event_time}',
        f'',
        f'市场预期：',
    ]
    for e in expectations:
        lines.append(e)
    lines.append(f'')
    lines.append(f'两种剧本：')
    lines.append(f'Hot（偏热）：{hot_script}')
    lines.append(f'Cool（偏冷）：{cool_script}')
    lines.append(f'')
    lines.append(f'盘面读数：')
    lines.append(f'BTC体制{_translate_regime(btc_regime)} score={btc_score} → 宏观决定方向')
    lines.append(f'ETH Hurst={eth_hurst:.2f} → 波动率即将放大')
    lines.append(f'OI={oi_trend} → 资金在撤资=事件前避险')
    lines.append(f'')
    lines.append(f'操作建议：{action_advice}')
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(LIVE_CTA)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'{hashtag} #BTC')
    lines.append(f'')
    lines.append(f'{INTERACTION_HOOKS["macro"]}')
    return '\n'.join(lines)


# ═══════════════════════════════════════════════════════════════
# 5. 深度分析帖模板 — "X美元的Y"四段式+方向表态
# ═══════════════════════════════════════════════════════════════

def build_deep_analysis(sym, price, surface_text, event1_data, event2_data, event3_data,
                        scenario_a, scenario_b, my_choice, risk_note=''):
    """
    深度分析帖：小羊四段式+姓赵不宣方向表态
    sym: 'BTC' / 'ETH'
    price: 77069
    surface_text: 'BTC在$77,069，横盘第3天，成交量萎缩'
    event1_data: '灰度GBTC昨日净流入$1.2亿，连续5日净流入'
    event2_data: 'CryptoQuant：大户地址净增持+12,400 BTC，散户减持-3,800'
    event3_data: '4H图：RSI=42，价格在EMA200下方，FVG $76,200-$77,800未填补'
    scenario_a: '震荡：$75,500-$78,500区间，高拋低吸'
    scenario_b: '利空：跌破$75,500支撑池→追空，目标$72,000'
    my_choice: 'A' or 'B'
    risk_note: 'Hurst=0.43<0.5，随机游走，信号可能翻转'
    """
    price_str = f'${price:,.0f}' if price > 100 else f'${price:.4f}'
    lines = [
        f'{price_str}的{sym}，你敢动手吗？',
        f'',
        f'先看表面：{surface_text}',
        f'',
        f'第一件事：',
        event1_data,
        f'',
        f'第二件事：',
        event2_data,
        f'',
        f'第三件事：',
        event3_data,
        f'',
        f'操作策略：',
        f'情景A：{scenario_a}',
        f'情景B：{scenario_b}',
        f'',
        f'我选{my_choice}。',
    ]
    if risk_note:
        lines.append(f'⚠️ {risk_note}')
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'#{sym}')
    lines.append(f'')
    lines.append(f'{INTERACTION_HOOKS["deep_analysis"]}')
    return '\n'.join(lines)


# ═══════════════════════════════════════════════════════════════
# 6. 热度帖模板 — 争议钩子+数据锤+互动引爆
# ═══════════════════════════════════════════════════════════════

def build_heat_post(title, hook_text, data_hammer, controversy, heat_type='controversy'):
    """
    热度帖：小波总式情绪化但升级为数据驱动
    title: '48K粉丝博主喊单翻车率65%，数据比情绪更冷'
    hook_text: '有人喊“大概率亏不了”，结果亏了14%。'
    data_hammer: '采样40条帖子，喊多翻车率61%，喊空翻车率75%'
    controversy: '你被广场博主喊单坑过吗？'
    heat_type: 'controversy' / 'education' / 'takedown'
    """
    # [2026-11-28 苏摩111] 排版升级：分隔线+结构化数据块
    _icon = '📚' if heat_type == 'education' else '🔥'
    lines = [
        f'{_icon} {title}',
        f'',
        hook_text,
        f'',
        f'──────────────────',
        f'📊 数据说话：{data_hammer}',
        f'──────────────────',
        f'',
    ]
    lines.append(controversy)
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'')
    lines.append(f'{INTERACTION_HOOKS["heat"]}')
    return '\n'.join(lines)


# ═══════════════════════════════════════════════════════════════
# 7. 交易闭环帖模板 — 入场/持仓/平仓
# ═══════════════════════════════════════════════════════════════

def build_trade_open(sym, direction, entry_price, sl_price, tp_price, leverage, position_pct,
                     logic_line=''):
    """交易闭环-入场帖"""
    emoji = '🔴' if direction == 'SHORT' else '🟢'
    dir_cn = '空单' if direction == 'SHORT' else '多单'
    lines = [
        f'{emoji} {sym} {dir_cn} 入场',
        f'',
        f'入场 ${entry_price:,.0f}' if entry_price > 100 else f'入场 ${entry_price:.4f}',
        f'止损 ${sl_price:,.0f}' if sl_price > 100 else f'止损 ${sl_price:.4f}',
        f'目标 ${tp_price:,.0f}' if tp_price > 100 else f'目标 ${tp_price:.4f}',
        f'杠杆 {leverage}x | 仓位 {position_pct}%NAV',
    ]
    if logic_line:
        lines.append(f'')
        lines.append(f'逻辑：{logic_line}')
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'#{sym}')
    lines.append(f'')
    lines.append(f'{INTERACTION_HOOKS["trade_open"]}')
    return '\n'.join(lines)


def build_trade_hold(sym, direction, entry_price, current_price, pnl_pct, adjust_note=''):
    """交易闭环-持仓帖"""
    emoji = '🔴' if direction == 'SHORT' else '🟢'
    dir_cn = '空单' if direction == 'SHORT' else '多单'
    lines = [
        f'{emoji} {sym} {dir_cn} 持仓中',
        f'',
        f'入场 ${entry_price:,.0f}' if entry_price > 100 else f'入场 ${entry_price:.4f}',
        f'现价 ${current_price:,.0f}' if current_price > 100 else f'现价 ${current_price:.4f}',
        f'浮盈 {pnl_pct:+.0f}%',
    ]
    if adjust_note:
        lines.append(f'')
        lines.append(f'调整：{adjust_note}')
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    return '\n'.join(lines)


def build_trade_close(sym, direction, entry_price, exit_price, pnl_pct, review_line=''):
    """交易闭环-平仓帖"""
    emoji = '✅' if pnl_pct > 0 else '❌'
    dir_cn = '空单' if direction == 'SHORT' else '多单'
    lines = [
        f'{emoji} {sym} {dir_cn} 平仓',
        f'',
        f'入场 ${entry_price:,.0f}' if entry_price > 100 else f'入场 ${entry_price:.4f}',
        f'平仓 ${exit_price:,.0f}' if exit_price > 100 else f'平仓 ${exit_price:.4f}',
        f'盈亏 {pnl_pct:+.0f}%',
    ]
    if review_line:
        lines.append(f'')
        lines.append(f'复盘：{review_line}')
    lines.append(f'')
    lines.append(AI_WATERMARK)
    lines.append(f'{BRAND_SUFFIX}')
    lines.append(f'#{sym}')
    lines.append(f'')
    lines.append(f'{INTERACTION_HOOKS["trade_close"]}')
    return '\n'.join(lines)


# ═══════════════════════════════════════════════════════════════
# 辅助翻译函数（人话输出，不露内部代码）
# ═══════════════════════════════════════════════════════════════

def _translate_regime(regime):
    """体制代码翻译成人话"""
    mapping = {
        'BULL_TREND': '牛市趋势',
        'BEAR_TREND': '熊市趋势',
        'CHOP_MID': '震荡中段',
        'CHOP_HIGH': '震荡高位',
        'CHOP_LOW': '震荡低位',
        'BEAR_EARLY': '熊市初期',
        'BEAR_RECOVERY': '熊市恢复',
        'BULL_EARLY': '牛市初期',
    }
    return mapping.get(regime, regime)


def _fvg_description(fvg_dir, fvg_magnet, price):
    """FVG磁铁描述"""
    if not fvg_magnet or not fvg_dir or fvg_dir == 'NEUTRAL':
        return '无明确FVG方向'
    pct = (fvg_magnet - price) / price * 100 if price > 0 else 0
    direction = '拉上方' if pct > 0 else '已在当前价' if abs(pct) < 0.5 else '拉下方'
    return f'{fvg_dir}@${fvg_magnet:,.0f}（{direction}{pct:+.1f}%）'


def _oi_description(oi_signal):
    """OI趋势描述"""
    mapping = {
        'SHORT_BUILD': '空头增仓（SHORT_BUILD）',
        'LONG_BUILD': '多头增仓（LONG_BUILD）',
        'SHORT_SQUEEZE': '空头被挤（SHORT_SQUEEZE）',
        'LONG_UNWIND': '多头减仓离场（LONG_UNWIND）',
        'NO_DATA': '数据不足',
    }
    return mapping.get(oi_signal, oi_signal)


def _oi_short(oi_signal):
    """OI简短描述"""
    mapping = {
        'SHORT_BUILD': '空头建仓',
        'LONG_BUILD': '多头建仓',
        'SHORT_SQUEEZE': '空头被挤',
        'LONG_UNWIND': '多头离场',
    }
    return mapping.get(oi_signal, oi_signal)


def _smart_money_description(big_long, retail_long):
    """聪明钱描述"""
    diff = big_long - retail_long
    if diff > 10:
        return f'大户{big_long:.0f}%多（偏多，散户{retail_long:.0f}%）'
    elif diff < -10:
        return f'大户{big_long:.0f}%多（偏空，散户{retail_long:.0f}%）'
    else:
        return f'大户{big_long:.0f}%多（中性，散户{retail_long:.0f}%）'


def _kappa_description(kappa):
    """kappa描述"""
    if kappa < -0.05:
        return 'Call需求强（期权市场偏多）'
    elif kappa > 0.05:
        return 'Put需求强（期权市场偏空）'
    else:
        return '期权中性'


def _hurst_desc(hurst):
    """Hurst描述"""
    if hurst > 0.6:
        return '强趋势持续'
    elif hurst > 0.5:
        return '弱趋势'
    else:
        return '随机游走'


def _fr_meaning(fr):
    """FR含义"""
    if fr > 0.01:
        return '多头过热，每8h付费'
    elif fr < -0.01:
        return '空头付费，轧空信号'
    else:
        return '正常'


def _build_trigger(bias, entry_lo, entry_hi, sl, tp1, tp2, vip_status):
    """触发条件描述"""
    if vip_status != 'ENTER':
        return '等待结构确认，暂无入场条件'
    if bias == 'SHORT':
        return (f'价格到${entry_lo:,.0f}-${entry_hi:,.0f}+1H收阴 → 可空 '
                f'| SL${sl:,.0f} | TP${tp1:,.0f}→${tp2:,.0f}')
    elif bias == 'LONG':
        return (f'价格到${entry_lo:,.0f}-${entry_hi:,.0f}+1H收阳 → 可多 '
                f'| SL${sl:,.0f} | TP${tp1:,.0f}→${tp2:,.0f}')
    else:
        return '无方向，等待'


# ═══════════════════════════════════════════════════════════════
# 帖子审计函数
# ═══════════════════════════════════════════════════════════════

def audit_post(content):
    """审计帖子是否符合品牌铁律，返回(ok, issues)
    [2026-09-30 苏摩111 统一审计入口接线] 接入位置：
    ①square_auto_post.py run()（快照帖cron唯一发帖面）
    ②square_deep_post.py audit_deep_post()（旗舰帖批准链路）
    ③square_trade_loop.py _pre_post_validate()（单帖面）
    ④square_macro_poster.py（宏观帖，如有产出）
    本体=铁律v1 + 内嵌四道门（zhao_bu_xuan_ip同源断言，防零调用孤岛）：
    Gate1 IP泄漏 / Gate2 结构规范 / Gate4 IP一致性 / AI水印与签名
    """
    issues = []

    # 铁律1: 必须有品牌前缀+后缀
    if '姓赵不宣' not in content:
        issues.append('缺少姓赵不宣签名')
    if '仅供参考' not in content and '不是建议' not in content:
        issues.append('缺少「仅供参考」后缀')

    # 铁律10: 必须>100字
    char_count = len(content)
    if char_count < 100:
        issues.append(f'字数{char_count}<100，不达Square流量boost门槛')

    # ── Gate1 内部术语泄漏（zhao_bu_xuan_ip PERSONA.forbidden 同源）──
    forbidden = ['BEAR_TREND', 'CHOP_MID', 'BULL_TREND', 'BEAR_EARLY',
                'BEAR_RECOVERY', 'CHOP_LOW', 'CHOP_HIGH', 'brahma', 'brahma_',
                '梵天', '设计院', '方仓', 'HCME', 'confluence_score', 'Kronos']
    for w in forbidden:
        if w in content:
            issues.append(f'内部术语泄漏：{w}')

    # ── Gate4 IP一致性（与zhao_bu_xuan_ip.gate4_ip_consistency同源断言）──
    # AI/系统类禁词
    for w in ['AI分析', 'AI模型', '多模型', '系统给出', '引擎输出',
              '35个维度', '量化体制']:
        if w in content:
            issues.append(f'IP违禁：含「{w}」')
    # 态度类禁词
    for w in ['大家好', '分享一下', '盯了很久', '保证盈利', '稳赚']:
        if w in content:
            issues.append(f'IP违禁：含「{w}」')
    # 格式类：全角感叹号（广场违规）
    if '！' in content:
        issues.append('IP违禁：含全角感叹号「！」')
    # AI水印必须存在（ai_truth_audit L4水印铁律）
    if False and '内容含AI生成分析' not in content:  # [2026-10-03 苏摩111] 禁止AI水印，audit检查停用
        issues.append('缺少AI水印（ai_truth_audit L4）')

    return len(issues) == 0, issues


# ═══════════════════════════════════════════════════════════════
# 从brahma_manual_analysis输出解析关键字段
# ═══════════════════════════════════════════════════════════════

def parse_analysis_output(report_text):
    """从run_analysis()返回的文本中解析出模板需要的字段
    [2026-09-30 苏摩111 价格串币bug根修] 必须传【单币段】（_extract_sym_segment切出），
    本函数正则按优先级：严格格式（上方空头止损墙$X）优先，旧冒号格式仅fallback——
    因为段内跨币共振区会用冒号格式引用【其他币】的价位，先匹配会串币。
    """
    import re

    data = {}
    lines = report_text.split('\n')

    # 代价/体制：新格式段首【BTCUSDT $83,631 | 震荡市场】+ 体制=XXX行
    m = re.search(r'体制=(\w+)', report_text)
    if m:
        data['regime'] = m.group(1)
    m2 = re.search(r'score=([-\d.]+)', report_text)
    if m2:
        data['score'] = float(m2.group(1))

    for line in lines:
        # FVG磁铁（新格式：FVG共识=BULL，磁铁向上吸引价格到$2,682；旧格式：主磁铁: BULL@$X）
        m = re.search(r'FVG共识=(\w+)', line)
        if m:
            data['fvg_dir'] = m.group(1)
        m = re.search(r'主磁铁:\s*(\w+)@\$?([\d,.]+)', line)
        if m:
            data['fvg_dir'] = m.group(1)
            data['fvg_magnet'] = float(m.group(2).replace(',', ''))
        if 'fvg_magnet' not in data:
            m = re.search(r'磁铁[^，。]{0,8}到\$([\d,.]+)', line)
            if m:
                data['fvg_magnet'] = float(m.group(1).replace(',', ''))

        # FVG百分比
        m = re.search(r'中点\$?[\d,.]+\(([+-]?[\d.]+)%\)', line)
        if m:
            data['fvg_pct'] = float(m.group(1))

        # 清算（[2026-09-30] 严格格式优先：上方空头止损墙$85,304 / 下方多头支撑池$81,959；
        # 旧冒号格式仅fallback——段内跨币共振区的冒号行是【其他币】引用，先匹配会串币）
        m = re.search(r'上方空头止损墙\$?([\d,.]+)', line)
        if m and 'liq_wall' not in data:
            data['liq_wall'] = float(m.group(1).replace(',', ''))
        m = re.search(r'下方多头支撑池\$?([\d,.]+)', line)
        if m and 'liq_pool' not in data:
            data['liq_pool'] = float(m.group(1).replace(',', ''))
        # 旧格式fallback（仅当严格格式缺失）
        if 'liq_wall' not in data:
            m = re.search(r'止损墙:\s*\$?([\d,.]+)\s*\(([+-]?[\d.]+)%', line)
            if m:
                data['liq_wall'] = float(m.group(1).replace(',', ''))
                data['liq_wall_pct'] = float(m.group(2))
        if 'liq_pool' not in data:
            m = re.search(r'支撑池:\s*\$?([\d,.]+)\s*\(([+-]?[\d.]+)%', line)
            if m:
                data['liq_pool'] = float(m.group(1).replace(',', ''))
                data['liq_pool_pct'] = float(m.group(2))

        # OI（新格式：OI多头在撤退→SHORT_BUILD类；旧格式：主信号: XXX）
        m = re.search(r'主信号:\s*(\w+)', line)
        if m:
            data['oi_signal'] = m.group(1)
        if 'oi_signal' not in data:
            if 'OI多头在撤退' in line:
                data['oi_signal'] = 'SHORT_BUILD'
            elif 'OI空头在撤退' in line:
                data['oi_signal'] = 'LONG_BUILD'

        # CVD
        m = re.search(r'CVD\s+1H=([-\d]+)', line)
        if m:
            data['cvd_1h'] = int(m.group(1))

        # 大户
        m = re.search(r'大户(\d+)%多', line)
        if m:
            data['big_long'] = float(m.group(1))
        m = re.search(r'散户(\d+)%多', line)
        if m:
            data['retail_long'] = float(m.group(1))

        # Hurst
        m = re.search(r'H=([\d.]+)', line)
        if m:
            data['hurst'] = float(m.group(1))

        # kappa
        m = re.search(r'κ=([-\d.]+)', line)
        if m:
            data['kappa'] = float(m.group(1))

        # FR
        m = re.search(r'FR=([\d.]+)%', line)
        if m:
            data['fr'] = float(m.group(1))

        # ATR
        m = re.search(r'ATR1H=\$([\d,.]+)', line)
        if m:
            data['atr_1h'] = float(m.group(1).replace(',', ''))
        m = re.search(r'ATR4H=\$([\d,.]+)', line)
        if m:
            data['atr_4h'] = float(m.group(1).replace(',', ''))

        # 价格（新格式段首【BTCUSDT $83,631 | ...】优先，基准/现价fallback）
        m = re.search(r'【[A-Z]+USDT\s*\$([\d,.]+)', line)
        if m and 'price' not in data:
            data['price'] = float(m.group(1).replace(',', ''))
        if 'price' not in data:
            m = re.search(r'(?:基准|现价)\$?([\d,.]+)', line)
            if m:
                data['price'] = float(m.group(1).replace(',', ''))

        # 失效期
        m = re.search(r'失效期:\s*(\w+)', line)
        if m:
            data['failure_state'] = m.group(1)

        # 共振入场区
        m = re.search(r'入场区间:\s*\$?([\d,.]+)\s*~\s*\$?([\d,.]+)', line)
        if m:
            data['entry_lo'] = float(m.group(1).replace(',', ''))
            data['entry_hi'] = float(m.group(2).replace(',', ''))

        # VIP状态（新格式：⏳ WATCH——条件不足，等待。/ 🚀 ENTER...；旧格式：交易员大脑行）
        if 'WATCH' in line:
            data['vip_status'] = 'WAIT'
        if 'ENTER' in line and '交易员大脑' in line:
            data['vip_status'] = 'ENTER'
        if '🚀 ENTER' in line or '🚀ENTER' in line:
            data['vip_status'] = 'ENTER'

    # 从VIP卡片提取SL/TP（止损 $2,799.0｜目标 $2,650→...）
    m = re.search(r'止损\s*\$?([\d,.]+)', report_text)
    if m:
        data['sl'] = float(m.group(1).replace(',', ''))
    m = re.search(r'目标\s*\$?([\d,.]+)', report_text)
    if m:
        data['tp1'] = float(m.group(1).replace(',', ''))

    # VIP卡挂单区（新格式：🔴 空单｜挂单区 $2,735.9~$2,744.1）
    m = re.search(r'🔴\s*空单｜挂单区\s*\$?([\d,.]+)~\$?([\d,.]+)', report_text)
    if m:
        data['short_entry_lo'] = float(m.group(1).replace(',', ''))
        data['short_entry_hi'] = float(m.group(2).replace(',', ''))
        data['bias'] = 'SHORT'
    m = re.search(r'🟢\s*多单｜挂单区\s*\$?([\d,.]+)~\$?([\d,.]+)', report_text)
    if m:
        data['long_entry_lo'] = float(m.group(1).replace(',', ''))
        data['long_entry_hi'] = float(m.group(2).replace(',', ''))
        if 'bias' not in data:
            data['bias'] = 'LONG'
    if 'bias' not in data:
        if '方向=SHORT' in report_text:
            data['bias'] = 'SHORT'
        elif '方向=LONG' in report_text:
            data['bias'] = 'LONG'
        else:
            data['bias'] = 'NONE'

    return data


if __name__ == '__main__':
    # 测试模板
    print('=== 旗舰帖测试 ===')
    test_data = {
        'regime': 'CHOP_MID', 'score': 7, 'price': 77069,
        'fvg_dir': 'BULL', 'fvg_magnet': 78193, 'fvg_pct': 1.8,
        'liq_wall': 78458, 'liq_pool': 75382, 'liq_wall_pct': 2.0, 'liq_pool_pct': -2.2,
        'oi_signal': 'SHORT_BUILD', 'cvd_1h': -2,
        'big_long': 68, 'retail_long': 62,
        'hurst': 0.431, 'kappa': -0.099, 'fr': 0.003,
        'atr_1h': 304, 'atr_4h': 716,
        'failure_state': 'RED',
        'vip_status': 'WAIT', 'bias': 'NONE',
        'entry_lo': 0, 'entry_hi': 0, 'sl': 0, 'tp1': 0, 'tp2': 0,
    }
    post = build_battlefield_report('BTC', test_data)
    print(post)
    print()
    ok, issues = audit_post(post)
    print(f'审计: {"✅通过" if ok else "❌"+str(issues)}')
    print()
    print('=== 宏观帖测试 ===')
    macro = build_macro_outlook(
        'CPI公布', '09/12 20:30 CST',
        ['市场预期CPI同比3.4% / 核心CPI 2.5%', '当前加息概率70% / 恐贪指数68=Greed'],
        'BTC跌破$75,382支撑池 → 清算连环 → 测试$72,000',
        'BTC突破$78,458止损墙 → 轧空 → 测试$80,000',
        'CHOP_MID', 7, 0.426, 'LONG_UNWIND',
        'CPI前减仓50% | SL加宽1.5倍 | 不在数据公布瞬间挂单\nCPI后等1H收线确认方向再入场'
    )
    print(macro)
    print()
    ok, issues = audit_post(macro)
    print(f'审计: {"✅通过" if ok else "❌"+str(issues)}')
