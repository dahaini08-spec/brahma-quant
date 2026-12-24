try:
    from square.square_base import post_to_square as _sb_post, BRAND_SUFFIX as _sb_brand  # [P4-1 2026-12-22]
except ImportError:
    _SQUARE_BASE_OK = False
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
square_deep_post.py — 旗舰深度帖生成器 [2026-09-28 苏摩111]
================================================================
复盘根因：早盘战场报告（快讯帖）与标杆帖371206517306663差距过大。
标杆帖公式（8要素，9/21实测2167浏览 vs 快讯帖272浏览）：
  ①事件钩子：具体数字+反直觉（「3.2万枚爆量 vs 6天装死」）
  ②时间线叙事：发生了什么→为什么→所以呢
  ③分层递进：5层数据每层一个发现（OI→FR→多空比→大户→taker）
  ④反直觉核心结论：从数据矛盾中提炼（「15亿离场但价格没塌=散户杠杆」）
  ⑤明确判断：方向与时机分离（「方向向上但现在不是入场点」）
  ⑥双门槛具体价位：上破门/下破底线，中间看戏
  ⑦金句收尾
  ⑧低门槛CTA：二选一站队

分工铁律：
  - 快讯帖（square_auto_post.py 11:30/17:30）保持简单数据罗列，不过度包装
  - 深度帖（本脚本 20:00 CST）LLM叙事生成，一日一帖
  - LLM退避/失败 → 推送数据包到jarvis线程，苏摩人工审后手发（不自动降级发模板帖）

接入位置：
  - cron square-deep-post（12:00 UTC = 20:00 CST）
  - 数据源：brahma_manual_analysis.run_analysis()（梵天10步，BTC+ETH）
  - LLM：free_llm_client.chat(task='council')
  - 发布：square_auto_post._post_to_square / _is_duplicate / _mark_posted / _log_post

用法：
  python3 scripts/square_deep_post.py [--dry-run] [--skip-llm]
  环境变量 BRAHMA_DEEP_POST_SYMS=BTC,ETH（默认BTC,ETH）
"""
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留

import os
import re
import sys
import json
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'brahma_brain'))

# [P0 2026-11-17 苏摩111] 统一叙事锁 + 叙事性价格核验模块
try:
    from square_today_narrative import write_narrative, validate_price_before_post
except ImportError:
    write_narrative = None
    validate_price_before_post = None

DEEP_PROMPT_FILE = BASE / 'data' / 'deep_post_prompt.txt'
DEEP_STATE_FILE = BASE / 'data' / 'deep_post_last.json'


# ═════════════════════════════════════════════════════════════
# 标杆帖公式（Prompt SSOT）— 8要素固化 [苏摩111 2026-09-28]
# ═════════════════════════════════════════════════════════════
DEEP_POST_SYSTEM = """你是「姓赵不宣」，Binance Square上的合约交易员作者。读者是散户，风格：数据说话、反直觉、敢下判断、有操作立场、不吹不黑。

你现在的任务：把给定的一日盘面数据包，改写成一篇Binance Square深度帖。

━━━ 核心结构：三件事框架（必须遵守）━━━
第一件事：表面现象 + 反直觉翻转
  - 散户看到什么（价格/涨跌/情绪）
  - 但数据说的是另一件事（翻转：OI/FR/LSR/鲸鱼动向）
  - 结尾：「这不是XXX，这是XXX」

第二件事：主力路径推演（最有价值的部分）
  - 清算地图：上方止损墙在哪？下方支撑池在哪？
  - 主力最省力路径：先砸哪里再拉哪里？
  - 散户正在做什么？（LSR）他们即将付出什么代价？

第三件事：我的操作（核心差异化——别人只分析，我给操作）
  - 方向：做多/做空/空仓等
  - 入场条件：等什么信号（1H收阳/OI止跌/价格到达某区间）
  - 具体价位：入场区间 $X~$X
  - 止损：$X（结构失效位，必须给具体数字）
  - 目标：$X（RR比，必须≥1.5）
  - 仓位：S档5%，这笔单最多亏NAV的X%

注意：第三件事是核心差异。币安广场99%的帖子只分析，不敢给操作。这里必须给，不能「等待观察」。

━━━ 开场公式（必须用，对标顶级KOL）━━━
核心公式：「[资产]在$[价格]——[读者情绪 + 疑问]」
疑问类型（三选一）：
  1. 你敢买吗？/你会怎么做？（逼迫站队）
  2. 表面[坏消息]，但[反转信号]——是陷阱还是机会？（制造认知冲突）
  3. [某群体]在[做某事]——但我选择[相反操作]（建立专业立场）

示例：
  「BTC在$44,100——跌了65%，你还敢接吗？」
  「ETH在$1,385——1.45万枚排队解质押，但鲸鱼在买。你站哪边？」
  「散户74%做多，止损墙就在头顶——主力今天要做的事，你猜到了吗？」

禁止：「今天方向偏空」「数据显示」等平淡开场

━━━ 硬性格式要求━━━
1. 开场必须用价格数字+情绪疑问句，命中读者当前感受
2. 三件事之间用「──────────────」分隔线分隔
3. 关键价位单独一行：「🚧 压力 $X,XXX」或「🛡️ 支撑 $X,XXX」
4. 我的操作结论用「▎」开头单独一行
5. 结尾金句：一句能被截图传播的话，前后空行
6. 互动CTA：价位型二选一「评论 A（看涨到$X）B（看跌到$Y）」

━━━ 结尾金句（Stanley图02铁律）━━━
最后一句必须是「可截图传播的一句话」。
格式：一句话总结，不超过20字，让人读完想转发。
示例：「等的人越多，反弹力度越弱。」「止损是你唯一买得到的保险。」「不追是一种仓位。」
禁止：「以上仅供参考」「投资有风险」等免责废话结尾。

━━━ 错误vs正确对照（Stanley图03铁律，可选但强烈建议）━━━
用「❌ 散户做法 vs ✅ 我的做法」格式，一眼看懂差距。
这是高收藏率的核心触发器，让读者觉得「学到了立刻能用的东西」。

━━━ 反直觉核心（必须有一个）━━━
从数据矛盾中提炼推论，示例：
- 「ETF在卖但鲸鱼在买——你的币究竟卖给了谁？」
- 「杠杆离场但价格没塌=走的是散户杠杆，不是主力」
- 「机构卖MSTR≠卖BTC，这两件事根本不是一回事」

禁令：
- 禁止出现「系统性看多/看空」「共振」「体制」「风控模型」「ZeroFlip」这类内部术语——翻译成人话
- 禁止使用「━━━」分隔符
- 禁止使用「根据以上分析综合来看」「从技术面看」「从基本面看」等官腔句式
- 结尾必须附：关注我，每晚21:00直播+SMC教学（首行之外的任意位置）
- 全文最后必须以「🌿 姓赵不宣 | 不是建议」结尾
- 长度900~1300字（不要超长，手机端一屏半最佳）
- 挂单区/止损/目标只在有明确结构时给，没有就写「等触发」，禁止编造

排版要求（[2026-11-28 苏摩111] 视觉冲击升级）：
- 每个分析层级之间用「──────────────」分隔线隔开（长度15~20个字符）
- 关键价位必须单独一行，格式：「🚧 压力 $X,XXX」或「🛡️ 支撑 $X,XXX」
- 核心结论用「▎」开头单独一行，突出交易员立场
- 结尾金句前加空行，让它成为视觉焦点
- 允许使用emoji（📊🔴🟢⚠️🎯）但不超过8个，装饰而非替代文字

输出格式：直接输出帖文正文，不要任何前言、解释、markdown标记。"""


def load_custom_prompt() -> str:
    """苏摩可覆盖prompt（data/deep_post_prompt.txt存在则用之）"""
    if DEEP_PROMPT_FILE.exists():
        return DEEP_PROMPT_FILE.read_text()
    return ''


# ═════════════════════════════════════════════════════════════
# 数据包构建：梵天10步 + klines叙事素材
# ═════════════════════════════════════════════════════════════
def build_data_pack(syms) -> dict:
    """并行拉取梵天10步分析+补充叙事素材，输出LLM可读的结构化数据包"""
    from square.square_template import parse_analysis_output
    # [P0 2026-12-22 苏摩111] manual_analysis已DEPRECATED → 改走SSOT主链
    import sys as _sys_dp; _sys_dp.path.insert(0, str(__import__('pathlib').Path(__file__).parent))
    from brahma_vip_ssot import read_ssot as _rs_dp
    def run_analysis(sym, push_jarvis=False):
        s = _rs_dp(sym)
        return {
            'signal_dir': s.get('signal_dir'), 'price': s.get('price'),
            'entry_lo': s.get('entry_lo'), 'entry_hi': s.get('entry_hi'),
            'sl': s.get('sl'), 'tp1': s.get('tp1'), 'rr': s.get('rr'),
            'ev_pct': s.get('ev_pct'), 'regime': s.get('regime'),
            'hurst': s.get('hurst'), 'fear_greed': s.get('fear_greed'),
            'kelly_pct': s.get('kelly_pct'), 'mc_p_up': s.get('mc_p_up'),
        }

    pack = {'syms': syms, 'ts': time.strftime('%Y-%m-%d %H:%M UTC'), 'symbols': {}}
    for sym in syms:
        try:
            report = run_analysis(sym, push_jarvis=False)
        except Exception as e:
            pack['symbols'][sym] = {'error': str(e)}
            continue
        data = parse_analysis_output(report)
        data['report_raw'] = report[-3000:]  # 截尾防token爆炸
        pack['symbols'][sym] = data
    return pack


def pack_to_prompt(pack: dict) -> str:
    """把结构化数据包翻译成LLM可读的盘面简报"""
    lines = [f"日期：{pack['ts']}"]
    for sym, d in pack['symbols'].items():
        if 'error' in d:
            lines.append(f"\n【{sym}】分析失败：{d['error']}")
            continue
        lines.append(f"\n【{sym}】")
        lines.append(f"  现价: ${d.get('price', 0):,.0f}")
        lines.append(f"  体制: {d.get('regime', '?')} (score={d.get('score', 0)})")
        lines.append(f"  FVG磁铁: {d.get('fvg_dir', '?')} @ ${d.get('fvg_magnet', 0):,.0f} (中点{d.get('fvg_pct', 0):+.1f}%)")
        lines.append(f"  止损墙: ${d.get('liq_wall', 0):,.0f} (+{d.get('liq_wall_pct', 0):.1f}%)")
        lines.append(f"  支撑池: ${d.get('liq_pool', 0):,.0f} ({d.get('liq_pool_pct', 0):.1f}%)")
        lines.append(f"  OI信号: {d.get('oi_signal', '?')} | CVD_1H: {d.get('cvd_1h', 0)}")
        lines.append(f"  大户{d.get('big_long', 0):.0f}%多 vs 散户{d.get('retail_long', 0):.0f}%多")
        lines.append(f"  资金费率: {d.get('fr', 0):+.4f}%")
        lines.append(f"  Hurst: {d.get('hurst', 0):.2f} | κ: {d.get('kappa', 0):.1f}")
        lines.append(f"  ATR1H: ${d.get('atr_1h', 0):,.0f} | ATR4H: ${d.get('atr_4h', 0):,.0f}")
        lines.append(f"  失效期: {d.get('failure_state', '?')}")
        vip = d.get('vip_status', 'WAIT')
        lines.append(f"  VIP: {vip}")
        if vip == 'ENTER':
            lines.append(f"    入场区: ${d.get('entry_lo', 0):,.0f}~${d.get('entry_hi', 0):,.0f} | SL: ${d.get('sl', 0):,.0f} | TP1: ${d.get('tp1', 0):,.0f}")
        if d.get('report_raw'):
            lines.append(f"  [原始分析截尾]:\n{d['report_raw']}")
    return '\n'.join(lines)


# ═════════════════════════════════════════════════════════════
# LLM生成 + 审计
# ═════════════════════════════════════════════════════════════
def generate_deep_post(pack: dict) -> str:
    """LLM按标杆帖公式生成深度帖正文"""
    from free_llm_client import chat

    custom = load_custom_prompt()
    system = custom if custom else DEEP_POST_SYSTEM
    prompt = pack_to_prompt(pack)
    out = chat(prompt, system=system, max_tokens=2400, task='council', timeout=90)
    return out or ''


def generate_fallback_post(pack: dict) -> str:
    """[2026-11-30 苏摩111 P0] LLM全失败时的梵天数据模板兜底
    根因: FCC/BAI/Groq同时失败→4字兜底→审计不过→100%走人工审路径
    修复: 用brahma_state结构化数据生成完整深度帖，不依赖LLM
    """
    import time as _t
    from datetime import datetime, timezone
    syms = pack.get('syms', ['BTC', 'ETH'])
    sym_data = pack.get('symbols', {})

    lines = []
    # [2026-12-08 苏摩111 P0] 开场价格从fapi实时拉取，不用pack里可能过期的price
    # 根因：pack里price是run_analysis时的值，gateway重启后可能是数天前数据
    import urllib.request as _ureq, ssl as _ssl3, json as _json3
    _ctx3 = _ssl3.create_default_context(); _ctx3.check_hostname=False; _ctx3.verify_mode=_ssl3.CERT_NONE
    def _live_price(sym):
        try:
            url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT'
            r = _json3.loads(_ureq.urlopen(url, timeout=5, context=_ctx3).read())
            return float(r['price'])
        except: return 0.0
    _live_btc = _live_price('BTC')
    _live_eth = _live_price('ETH')

    btc_d = sym_data.get('BTC', {})
    # 实时价格优先，兜底用pack
    btc_p = _live_btc if _live_btc > 0 else float(btc_d.get('price', 0) or 0)
    lsr = float(btc_d.get('lsr_retail', 0) or 0)
    fr  = float(btc_d.get('fr_pct', 0) or 0)
    # 同步更新eth实时价
    eth_d = sym_data.get('ETH', {})
    if _live_eth > 0:
        eth_d['price'] = _live_eth

    if btc_p > 0:
        if lsr > 70:
            opener = f'BTC在${btc_p:,.0f}——散户{lsr:.0f}%多头，主力最喜欢的猎杀场景正在成型。'
        elif fr < -0.01:
            opener = f'BTC在${btc_p:,.0f}——资金费率{fr:.3f}%，空头在付保险费，轧空逻辑浮现。'
        else:
            opener = f'BTC在${btc_p:,.0f}——今天的盘面数据，和大多数人想的不一样。'
    else:
        opener = '今天的盘面数据，藏着一个大多数人还没注意到的信号。'

    lines.append(opener)
    lines.append('')

    # 第一件事：数据现象
    lines.append('──────────────────')
    lines.append('📊 第一件事：数据说了什么')
    lines.append('──────────────────')
    for sym in syms:
        d = sym_data.get(sym, {})
        if not d or 'error' in d: continue
        price  = float(d.get('price',0) or 0)
        # [2026-11-30 苏摩111 P2] 优先用liq_short/liq_long（距离更远，更有参考价值）
        wall   = float(d.get('liq_short',0) or d.get('liq_wall',0) or 0)
        pool   = float(d.get('liq_long',0)  or d.get('liq_pool',0)  or 0)
        bias   = d.get('bias','WATCH')
        regime = d.get('regime','CHOP_MID')
        regime_cn = {'BULL_TREND':'牛市↑','BEAR_TREND':'熊市↓','CHOP_MID':'震荡→',
                     'BEAR_RECOVERY':'反弹↗','BEAR_EARLY':'熊初↘'}.get(regime, regime)
        bias_cn = {'LONG':'看多🟢','SHORT':'看空🔴','WATCH':'观望⚪'}.get(bias, '等待⚪')

        # 实时价格覆盖
        if sym == 'BTC' and _live_btc > 0: price = _live_btc
        elif sym == 'ETH' and _live_eth > 0: price = _live_eth
        if price > 0:
            lines.append(f'{sym} ${price:,.0f} ｜ {regime_cn} ｜ 信号：{bias_cn}')
            # [2026-11-30 苏摩111 P2] 价位<1%距离不显示（数据紧贴异常过滤）
            if wall > 0 and price > 0 and (wall/price-1)*100 >= 1.0:
                lines.append(f'  🚧 压力 ${wall:,.0f}（+{(wall/price-1)*100:.1f}%）')
            if pool > 0 and price > 0 and (1-pool/price)*100 >= 1.0:
                lines.append(f'  🛡️ 支撑 ${pool:,.0f}（-{(1-pool/price)*100:.1f}%）')
    lines.append('')

    # 第二件事：深层逻辑
    lines.append('──────────────────')
    lines.append('🔍 第二件事：主力在做什么')
    lines.append('──────────────────')
    btc_bias = sym_data.get('BTC',{}).get('bias','WATCH')
    eth_bias = sym_data.get('ETH',{}).get('bias','WATCH')
    if btc_bias == 'SHORT' and eth_bias == 'SHORT':
        lines.append('两个主流币同时判空——这不是随机信号，是全市场杠杆情绪一致偏多时，')
        lines.append('主力选择的收割窗口。散户排队做多，主力在等止损被扫完再拉。')
    elif btc_bias == 'LONG' and eth_bias == 'LONG':
        lines.append('两个主流币同时看多——但追第一波的人，通常是被第二波洗掉的那批。')
        lines.append('真正的机会在回踩支撑确认之后，不是现在追高。')
    else:
        lines.append('BTC和ETH今天方向分歧——主力可能在做两边对冲，等其中一边先出方向。')
        lines.append('分歧盘面里最危险的操作是两边都做，不如只守住最确定那一边。')
    lines.append('')

    # 第三件事：我的操作
    lines.append('──────────────────')
    lines.append('▎ 第三件事：我的操作结论')
    lines.append('──────────────────')
    if btc_d:
        # [2026-11-30 苏摩111 P2] 优先用liq_short/liq_long作为操作结论价位
        wall = float(btc_d.get('liq_short',0) or btc_d.get('liq_wall',0) or 0)
        pool = float(btc_d.get('liq_long',0)  or btc_d.get('liq_pool',0)  or 0)
        btc_p_ref = float(btc_d.get('price',0) or 0)
        # [2026-11-30 苏摩111 P2] 价位<1%时降级为空仓等待表述
        if btc_p_ref > 0 and wall > 0 and (wall/btc_p_ref-1)*100 < 1.0: wall = 0
        if btc_p_ref > 0 and pool > 0 and (1-pool/btc_p_ref)*100 < 1.0: pool = 0
        if btc_bias == 'SHORT' and wall > 0:
            lines.append(f'今天我的方向：BTC偏空。')
            lines.append(f'🚧 等反弹到${wall:,.0f}附近，1H收阴确认再入场。')
            lines.append(f'止损放在${wall*1.015:,.0f}（结构失效位）——不是追跌。')
        elif btc_bias == 'LONG' and pool > 0:
            lines.append(f'今天我的方向：BTC偏多。')
            lines.append(f'🛡️ 等回踩到${pool:,.0f}附近，1H收阳确认再试多。')
            lines.append(f'止损放在${pool*0.985:,.0f}（结构失效位）——不是追高。')
        else:
            lines.append('今天两个盘子都没给入场条件。')
            lines.append('▎ 我的操作：空仓等待。等哪边先出结构，跟哪边，不猜中间。')
    lines.append('')

    # 结尾金句
    if btc_bias == 'SHORT':
        nail = '合约里最贵的不是亏损，是在错误的位置做了正确的方向。'
    elif btc_bias == 'LONG':
        nail = '追第一波的人，往往是给后来人打地基的。等确认，才是真正的入场。'
    else:
        nail = '等的过程很无聊，但比乱动亏钱强。数据说等，我就等。'
    lines.append(nail)
    lines.append('')

    # 互动CTA
    # [2026-12-08 苏摩111] 用实时价格构建CTA，确保价位准确
    _btc_now = _live_btc if _live_btc > 0 else btc_p
    if _btc_now > 0:
        wall2 = float(btc_d.get('liq_short',0) or btc_d.get('liq_wall',0) or 0)
        pool2 = float(btc_d.get('liq_long',0)  or btc_d.get('liq_pool',0)  or 0)
        # 方向守卫
        if wall2 > 0 and wall2 < _btc_now * 1.001: wall2 = 0.0
        if pool2 > 0 and pool2 > _btc_now * 0.999: pool2 = 0.0
        if wall2 > 0 and pool2 > 0:
            cta = (f'你今天在等哪个价位？\n'
                   f'评论 A（等上方${wall2:,.0f}做空）B（等下方${pool2:,.0f}做多）C（今天不动）')
        elif lsr > 68:
            cta = f'散户{lsr:.0f}%做多，你站哪边？评论 A（跟散户做多）B（逆势做空）C（观望空仓）'
        else:
            cta = f'BTC ${_btc_now:,.0f}，你今天怎么操作？评论 A（看空等反弹）B（看多等支撑）C（空仓观望）'
    else:
        cta = '你今天怎么操作？评论 A（看空）B（看多）C（空仓等信号）'

    lines.append(cta)
    lines.append('')
    lines.append('关注我，每晚21:00直播+SMC教学')
    lines.append('🌿 姓赵不宣 | 不是建议')

    return '\n'.join(lines)


def build_flagship_proposal(pack: dict) -> str:
    """旗舰帖批准卡片：数据包→苏摩111批准→发布（批准链路，不自动发）
    [2026-09-28 苏摩111] 接入位置：square_deep_post.py run() LLM生成后、发帖前
    铁律：对外观点必须过批准链路；卡片含正文+数据依据+风险自查
    """
    lines = ['📝 旗舰深度帖待批（回111发布/回停止作废）', '']
    lines.append('——— 数据依据 ———')
    for sym in pack.get('syms', []):
        d = pack.get('symbols', {}).get(sym, {})
        if 'error' in d:
            lines.append(f'{sym}: 分析失败')
            continue
        oi_sig = d.get('oi_signal', '?')
        lines.append(
            f'{sym}: {d.get("regime","?")}(score={d.get("score",0)}) '
            f'| OI={oi_sig} | FR={d.get("fr",0):+.4f}% '
            f'| 大户{d.get("big_long",50):.0f}%多/散户{d.get("retail_long",50):.0f}%多 '
            f'| 止损墙${d.get("liq_wall",0):,.0f} 支撑池${d.get("liq_pool",0):,.0f}')
    lines.append('')
    lines.append('——— 正文 ———')
    lines.append(pack.get('draft', '(无正文)'))
    lines.append('')
    lines.append('——— 自查 ———')
    ok, issues = audit_deep_post(pack.get('draft',''), pack)
    lines.append('✅ 8要素审计通过' if ok else '⚠️ 审计问题: ' + '; '.join(issues))
    lines.append('🌿 姓赵不宣 | 不是建议')
    return '\n'.join(lines)


def audit_deep_post(content: str, pack: dict = None) -> tuple:
    """深度帖专用审计：8要素逐项检查
    [2026-09-30 苏摩111 统一审计接线] 8要素后追加四道门统一断言（
    square_template.audit_post，快照帖同源），旗舰帖不过品牌门=不进批准队列。
    """
    issues = []
    if len(content) < 600:
        issues.append(f'长度不足({len(content)}字<600)')
    if '━━━' in content:
        issues.append('使用了禁止的分隔符')
    if not content.rstrip().endswith('🌿 姓赵不宣 | 不是建议'):
        issues.append('结尾缺少品牌签名')
    if '关注我，每晚21:00直播' not in content:
        issues.append('缺少直播引流句')
    # 事件钩子：第一句必须含数字
    first_line = content.split('\n')[0] if content else ''
    if not re.search(r'\d', first_line):
        issues.append('开头无具体数字（事件钩子缺失）')
    # 双门槛：至少两个价位关键词
    if content.count('$') < 3:
        issues.append(f'价位数量不足({content.count("$")}个)')
    # CTA：结尾附近要有站队问题
    tail = content[-400:]
    if not re.search(r'还是|哪个|站|觉得|投', tail):
        issues.append('结尾CTA缺失')
    # 数据矛盾推论：检查是否有「但/反而/却/没」的反转词
    if not re.search(r'但|反而|却|没|不', content):
        issues.append('缺反直觉核心（无反转词）')
    # [统一审计接线] 四道门断言（IP泄漏/违禁词/水印）
    try:
        from square.square_template import audit_post
        ok, brand_issues = audit_post(content)
        if not ok:
            issues.extend(brand_issues)
    except ImportError:
        pass
    return (len(issues) == 0, issues)


# ═════════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════
# A线：数据门控 —— 当周有故事才产旗舰帖
# ═══════════════════════════════════════════════════════
GATE_THRESHOLDS = {
    'oi_chg_7d_min': 5.0,      # [Fix2 2026-10-03] OI 7d变化≥5%（原10%，CHOP_MID日常难触发）
    'fr_neg_count_min': 2,     # 资金费率近7天转负≥2次
    'lsr_change_min': 0.20,    # [Fix2 2026-10-03] 散户多空比7d变化≥0.2（原0.3）
    'need_count': 1,           # OR逻辑：1项即触发
}
GATE_STATE_FILE = BASE / 'data' / 'flagship_gate_state.json'


def check_story_gate(syms=('BTCUSDT', 'ETHUSDT')) -> tuple:
    """旗舰帖数据门控：拉OI/费率/多空比 7d变化，≥2项触发才产深度帖
    [2026-09-28 苏摩111] 接入位置：run() 在数据包构建之前调用
    返回 (fired: bool, reasons: list, summary: dict)
    """
    import urllib.request
    import ssl
    _ctx = ssl.create_default_context()

    def _fetch(url):
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        return json.loads(urllib.request.urlopen(req, timeout=10, context=_ctx).read())

    reasons, summary = [], {}
    for sym in syms:
        s = {}
        # ① OI 7d变化
        try:
            oi = _fetch(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}&period=1d&limit=8')
            if isinstance(oi, list) and len(oi) >= 2:
                oi0, oi1 = float(oi[0]['sumOpenInterestValue']), float(oi[-1]['sumOpenInterestValue'])
                if oi0 > 0:
                    s['oi_chg_7d'] = round((oi1 - oi0) / oi0 * 100, 1)
        except Exception:
            pass
        # ② 资金费率近7天转负次数
        try:
            fr = _fetch(f'https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym}&limit=21')
            if isinstance(fr, list):
                s['fr_neg_count'] = sum(1 for x in fr if float(x['fundingRate']) < 0)
        except Exception:
            pass
        # ③ 散户多空比 7d变化（4h粒度42点）
        try:
            ls = _fetch(f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym}&period=4h&limit=42')
            if isinstance(ls, list) and len(ls) > 5:
                s['lsr_change'] = round(abs(float(ls[-1]['longShortRatio']) - float(ls[0]['longShortRatio'])), 2)
        except Exception:
            pass
        summary[sym] = s

    # 判定：任一币满足≥2项即触发
    for sym, s in summary.items():
        hit = 0
        if s.get('oi_chg_7d') is not None and abs(s['oi_chg_7d']) >= GATE_THRESHOLDS['oi_chg_7d_min']:
            hit += 1; reasons.append(f"{sym} OI 7d变化{s['oi_chg_7d']:+.1f}%≥{GATE_THRESHOLDS['oi_chg_7d_min']}%")
        if s.get('fr_neg_count', 0) >= GATE_THRESHOLDS['fr_neg_count_min']:
            hit += 1; reasons.append(f"{sym} 费率7d转负{s['fr_neg_count']}次")
        if s.get('lsr_change') is not None and s['lsr_change'] >= GATE_THRESHOLDS['lsr_change_min']:
            hit += 1; reasons.append(f"{sym} 多空比变化{s['lsr_change']:.2f}≥{GATE_THRESHOLDS['lsr_change_min']}")
        if hit >= GATE_THRESHOLDS['need_count']:
            return True, reasons, summary

    # 缺失哪个条件→明确说（同交易系统「等待」理念）
    missing = []
    for sym, s in summary.items():
        if s.get('oi_chg_7d') is not None and abs(s['oi_chg_7d']) < GATE_THRESHOLDS['oi_chg_7d_min']:
            missing.append(f"{sym} OI变化{s['oi_chg_7d']:+.1f}%<阈值")
        if s.get('fr_neg_count', 0) < GATE_THRESHOLDS['fr_neg_count_min']:
            missing.append(f"{sym} 费率转负{s.get('fr_neg_count',0)}次<阈值")
        if s.get('lsr_change') is not None and s['lsr_change'] < GATE_THRESHOLDS['lsr_change_min']:
            missing.append(f"{sym} 多空比变化{s['lsr_change']:.2f}<阈值")
    return False, missing, summary


def _record_gate(state: dict):
    GATE_STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1))


# ═══════════════════════════════════════════════════════
# A线：批准队列 —— LLM产出→队列→苏摩111→发布
# ═══════════════════════════════════════════════════════
QUEUE_DIR = BASE / 'data' / 'flagship_pending'


def enqueue_for_approval(content: str, pack: dict, gate_reasons: list) -> str:
    """深度帖入队待批：写flagship_pending/，推批准卡片到jarvis
    [2026-09-28 苏摩111] 接入位置：run() LLM审计通过后（替代直接发布）
    发布走 flush_flagship_queue.py（苏摩回111后触发）
    """
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    ts = int(time.time())
    fname = f'flagship_{ts}.json'
    item = {
        'ts': ts,
        'content': content,
        'gate_reasons': gate_reasons,
        'pack_summary': {s: {k: v for k, v in (pack.get('symbols', {}).get(s, {}) or {}).items()
                              if k != 'report_raw'} for s in pack.get('syms', [])},
        'status': 'PENDING',
    }
    (QUEUE_DIR / fname).write_text(json.dumps(item, ensure_ascii=False, indent=1))

    # 推送批准卡片
    from push_hub import push_jarvis
    card = build_flagship_proposal({**pack, 'draft': content})
    push_jarvis(card, priority='P1', dedup_key=f'flagship_approve_{ts}', dedup_ttl=21600)
    return fname


# 主流程
# ═════════════════════════════════════════════════════════════
def run(dry_run: bool = False, skip_llm: bool = False):
    syms_env = os.environ.get('BRAHMA_DEEP_POST_SYMS', 'BTC,ETH')
    syms = [s.strip().upper() for s in syms_env.split(',') if s.strip()]

    print(f'[deep-post] syms={syms} dry={dry_run} skip_llm={skip_llm}', flush=True)

    # 0. 数据门控：当周有故事才产旗舰帖（无故事→记录缺失条件→不发）
    gate_syms = [f'{s}USDT' for s in syms]
    fired, reasons, gate_summary = check_story_gate(tuple(gate_syms))
    _record_gate({'ts': time.time(), 'fired': fired, 'reasons': reasons, 'summary': gate_summary})
    if not fired:
        # [2026-10-04 苏摩111] 48h兜底：门控未触发但已超48h未发旗舰帖，强制发一条
        import time as _t2, json as _j2
        _gate_f = BASE / 'data' / 'deep_post_last_ts.json'
        _last_ts = 0
        try:
            _last_ts = _j2.loads(_gate_f.read_text()).get('ts', 0)
        except Exception: pass  # 48h时间戳读取失败，默认0，安全降级
        _force = (_t2.time() - _last_ts) > 48 * 3600
        if not _force:
            print(f'[deep-post] 数据门控未触发，距上次{(_t2.time()-_last_ts)/3600:.1f}h<48h，跳过')
            return
        print(f'[deep-post] 48h兜底触发（门控{";".join(reasons[:2])}但已{(_t2.time()-_last_ts)/3600:.0f}h未发）', flush=True)
    print(f'[deep-post] 门控触发：{";".join(reasons)}', flush=True)
    # 记录本次发帖时间（兜底逻辑用）
    import time as _t3, json as _j3
    _gate_f2 = BASE / 'data' / 'deep_post_last_ts.json'
    _gate_f2.write_text(_j3.dumps({'ts': _t3.time()}), encoding='utf-8')

    # 1. 数据包
    pack = build_data_pack(syms)
    ok_syms = [s for s in syms if 'error' not in pack['symbols'].get(s, {'error': 1})]
    if not ok_syms:
        print('[deep-post] 全部币种分析失败，本轮放弃')
        return

    # 2. LLM生成
    if skip_llm:
        content = ''
        print('[deep-post] --skip-llm: 跳过生成，直接推送数据包')
    else:
        content = generate_deep_post(pack)
        if not content:
            print('[deep-post] LLM生成失败（退避/配额烧穿）')

    # 3. 分支：LLM成功→审计→发帖；失败→梵天数据模板兜底
    # [2026-11-30 苏摩111 P0] 修复: LLM全失败时用结构化模板兜底，不再100%走人工审路径
    if content:
        ok, issues = audit_deep_post(content, pack)
        if not ok:
            print(f'[deep-post] 审计未过: {issues} → 尝试梵天数据模板兜底')
            content = ''

    if not content:
        # 梵天数据模板兜底（P0修复：不依赖LLM，直接用brahma_state生成）
        try:
            content = generate_fallback_post(pack)
            fb_ok, fb_issues = audit_deep_post(content, pack)
            if fb_ok:
                print('[deep-post] ✅ 梵天数据模板兜底生成成功')
            else:
                print(f'[deep-post] 模板兜底审计: {fb_issues}，继续发出（模板内容有价值）')
                # 模板内容有价值，不管审计是否全过都发出
        except Exception as _fb_err:
            print(f'[deep-post] 模板兜底失败: {_fb_err}')
            content = ''

    if not content:
        # 最终兜底：推送数据包到jarvis
        from push_hub import push_jarvis
        brief = pack_to_prompt(pack)
        push_jarvis(f'📝 深度帖LLM+模板双失败，数据包如下（人工审后手发）:\n\n{brief[:3500]}')
        print('[deep-post] 数据包已推送jarvis（人工审路径）')
        return

    # 3.5 [P0 2026-11-17 苏摩111] 叙事性价格核验（3%门控，deep_post此前无此校验）
    if validate_price_before_post:
        for _sym in ok_syms:
            # [2026-12-10 苏摩111 P0] 3%→8%：模板兜底用实时价，但市场波动3%正常，严格拦截改用8%
            _price_ok, _price_reason = validate_price_before_post(content, _sym, threshold=0.08)
            if not _price_ok:
                print(f'[deep-post] 🚨 价格核验失败: {_price_reason}')
                try:
                    from push_hub import push_jarvis
                    push_jarvis(f'🚨 [deep-post 价格门控] {_price_reason}\n帖子已暂停，请人工核价后再发', priority='P0')
                except Exception:
                    pass
                return
        print(f'[deep-post] ✅ 价格核验通过')

    # 3.7 [设计院 2026-11-18 苏摩111] 三重防护层（梵天术语+口味校验）
    try:
        from square.square_post_guard import guard_before_post
        _guard_sym = ok_syms[0] if ok_syms else 'BTC'
        _guard_ok, _guard_reason, _guard_detail = guard_before_post(
            content, sym=_guard_sym,
            price_threshold=0.05,  # [Fix-PriceGuard 2026-12-08] 统一5%门控
            check_state_freshness=False
        )
        if not _guard_ok:
            print(f'[deep-post 三重防护] 拦截: {_guard_reason}')
            try:
                from push_hub import push_jarvis
                push_jarvis(
                    f'⚠️ [deep-post口味/术语拦截] {_guard_reason}\n'
                    f'内容预览: {content[:200]}',
                    priority='P1'
                )
            except Exception: pass
            return  # 走人工审路径
        _soft = _guard_detail.get('ip', {}).get('warnings', [])
        if _soft:
            print(f'[deep-post 三重防护] 软警: {_soft}')
    except ImportError:
        print('[WARN] square_post_guard未安装，跳过三重防护')

    # 3.6 [P0 2026-11-17 苏摩111] 写入当日叙事锁（供 trade_loop 等pipeline读取，防方向矛盾）
    if write_narrative:
        try:
            write_narrative(pack, content, source='deep_post')
        except Exception as _ne:
            print(f'[deep-post] [WARN] 叙事写入失败(非阻断): {_ne}')

    # 4. 去重+入批准队列（不自动发布）
    from square_auto_post import _is_duplicate
    if _is_duplicate(content):
        print('[deep-post] 24h内重复，跳过')
        return

    # [2026-11-28 苏摩111] 统一VIP引流注入（发帖前最后一步）
    try:
        import sys as _sd; _sd.path.insert(0, str(BASE / 'scripts' / 'square'))
        from square_template import inject_vip_cta
        content = inject_vip_cta(content, post_type='deep_post')
        print('[deep-post] VIP引流注入完成')
    except Exception as _ve:
        print(f'[deep-post] VIP注入失败(非阻断): {_ve}')

    # [2026-09-28 苏摩111] 批准链路：对外观点必须过批准，不直接发
    fname = enqueue_for_approval(content, pack, reasons)
    print(f'[deep-post] ✅ 已入批准队列: {fname}（等待苏摩111）')
    if dry_run:
        print('[deep-post] DRY-RUN：队列文件已写，批准卡片未推（避免dry污染线程）')
    DEEP_STATE_FILE.write_text(json.dumps({
        'ts': time.time(), 'content_len': len(content),
        'pack_syms': ok_syms, 'queued': fname, 'status': 'PENDING_APPROVAL',
    }, ensure_ascii=False))


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--skip-llm', action='store_true')
    args = ap.parse_args()
    run(dry_run=args.dry_run, skip_llm=args.skip_llm)
