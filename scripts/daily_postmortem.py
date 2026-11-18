#!/usr/bin/env python3
"""
daily_postmortem.py — 24小时复盘量化分析引擎
[设计院封印 2026-10-01 苏摩111]

核心能力：
  1. OI变化趋势（价格涨+OI跌=派发信号）
  2. LSR连续漂移方向（大户减多速率）
  3. K线量能结构（放量阴线=机构出货）
  4. 信号漂移频率（方向翻转次数=体制置信度指标）
  5. 24h博弈格局综合评分 → 下一时段方向概率

接入位置：brahma_crontab.txt 每日 23:30 UTC（日复盘）
输出：推送苏摩线程 + 写 data/postmortem_latest.json
"""
from __future__ import annotations
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留

import json, time, sys, os, subprocess, urllib.request, ssl
# [封印 2026-10-07 苏摩111 P0-1] _CTX模块级声明，不能在函数内第一次使用时未定义
_CTX = ssl.create_default_context()
from pathlib import Path
from datetime import datetime, timezone

# push_hub统一入口 [Fix 2026-10-03 苏摩111]
try:
    import push_hub
except ImportError:
    import sys as _ph_sys, pathlib as _ph_pl
    _ph_sys.path.insert(0, str(_ph_pl.Path(__file__).parent))
    import push_hub


BASE = Path(__file__).parent.parent
DATA = BASE / 'data'

try:
    from dotenv import dotenv_values
    _env = dotenv_values(BASE / 'alerts' / '.env')
except Exception:
    _env = {}
_USER   = os.environ.get('JARVIS_USER_ID', _env.get('JARVIS_USER_ID', '73295708'))
_THREAD = os.environ.get('JARVIS_THREAD_ID', _env.get('JARVIS_THREAD_ID', ''))
if not _THREAD:
    try:
        import re as _re
        _cs = (BASE / 'brahma_brain' / 'brahma_cpu.py').read_text()
        _m = _re.search(r"_JARVIS_THREAD\s*=\s*'([^']{30,})'", _cs)
        if _m: _THREAD = _m.group(1)
    except Exception as _te:
        import sys; print(f'[WARN] daily_postmortem thread detect: {_te}', file=sys.stderr)

def _get(url: str, timeout: int = 8):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=timeout, context=_CTX).read())
    except Exception as e:
        print(f'[postmortem] API失败 {url[:50]}: {e}', file=sys.stderr)
        return None


# ══════════════════════════════════════════════
# 核心分析函数
# ══════════════════════════════════════════════

def analyze_oi_pattern(oi_hist: list[dict]) -> dict:
    """
    OI变化模式分析
    价格涨+OI跌 = 多头获利离场（派发）
    价格涨+OI涨 = 新多入场（真突破）
    价格跌+OI涨 = 新空入场（做空）
    价格跌+OI跌 = 空头获利离场
    """
    if len(oi_hist) < 2:
        return {'pattern': 'UNKNOWN', 'bias': 'NEUTRAL'}
    
    oi_vals = [float(o['sumOpenInterest']) for o in oi_hist]
    oi_chg_total = oi_vals[-1] - oi_vals[0]
    oi_chg_pct = oi_chg_total / oi_vals[0] * 100
    
    # 连续减仓计数
    consecutive_down = 0
    for i in range(len(oi_vals)-1, 0, -1):
        if oi_vals[i] < oi_vals[i-1]:
            consecutive_down += 1
        else:
            break
    
    pattern = 'DISTRIBUTION' if oi_chg_pct < -0.5 else \
              'ACCUMULATION' if oi_chg_pct > 0.5 else 'NEUTRAL'
    bias = 'BEARISH' if consecutive_down >= 3 else \
           'BULLISH' if consecutive_down == 0 and oi_chg_pct > 0.3 else 'NEUTRAL'
    
    return {
        'pattern': pattern, 'bias': bias,
        'oi_start': round(oi_vals[0], 1),
        'oi_end': round(oi_vals[-1], 1),
        'oi_chg_pct': round(oi_chg_pct, 3),
        'consecutive_down': consecutive_down,
    }


def analyze_lsr_drift(lsr_hist: list[dict], role: str = 'big') -> dict:
    """
    LSR连续漂移方向分析
    大户连续减多 = 派发信号
    散户连续加多 > 70% = 猎杀临界
    """
    key = 'longAccount'
    vals = [float(l[key]) * 100 for l in lsr_hist]
    if not vals:
        return {'drift': 'UNKNOWN', 'crowded': False}
    
    drift_total = vals[-1] - vals[0]
    # 单调性检测
    direction_changes = sum(1 for i in range(1, len(vals)) if (vals[i]-vals[i-1]) * (vals[i-1]-vals[i-2] if i>1 else 0) < 0)
    
    crowded = vals[-1] > 70.0 if role == 'retail' else False
    exhausted = vals[-1] < 50.0 and drift_total < -3.0  # 大户快速减多
    
    return {
        'start': round(vals[0], 1),
        'end': round(vals[-1], 1),
        'drift_total': round(drift_total, 2),
        'direction_changes': direction_changes,
        'crowded': crowded,
        'exhausted': exhausted,
        'trend': 'REDUCING_LONG' if drift_total < -2 else
                 'ADDING_LONG'   if drift_total > 2  else 'STABLE',
    }


def analyze_kline_structure(klines: list) -> dict:
    """
    K线量能结构分析
    放量阴线 = 机构出货
    缩量横盘 = 等待方向
    放量阳线 = 真实突破
    """
    if not klines:
        return {'structure': 'UNKNOWN'}
    
    vols = [float(k[5]) for k in klines]
    avg_vol = sum(vols) / len(vols)
    latest_vol = vols[-1]
    
    bodies = [(float(k[4]) - float(k[1])) / float(k[1]) * 100 for k in klines]
    
    # 找放量阴线（机构出货信号）
    distribution_bars = [(i, v, bodies[i]) for i, v in enumerate(vols)
                         if v > avg_vol * 1.5 and bodies[i] < -0.3]
    
    # 最近K线量能比
    vol_ratio = latest_vol / avg_vol if avg_vol > 0 else 0
    
    # 价格结构：高点是否递进
    highs = [float(k[2]) for k in klines]
    higher_high = highs[-1] > highs[-2] if len(highs) >= 2 else False
    
    structure = 'DISTRIBUTION' if distribution_bars and len(distribution_bars) >= 2 else \
                'CONSOLIDATION' if vol_ratio < 0.3 else \
                'BREAKOUT' if vol_ratio > 2.0 and bodies[-1] > 0.3 else \
                'NORMAL'
    
    return {
        'structure': structure,
        'vol_ratio': round(vol_ratio, 2),
        'avg_vol': round(avg_vol, 0),
        'latest_vol': round(latest_vol, 0),
        'distribution_bars': len(distribution_bars),
        'higher_high': higher_high,
        'latest_body_pct': round(bodies[-1], 3),
    }


def analyze_signal_drift(symbol: str) -> dict:
    """
    24h信号方向漂移频率
    翻转次数 > 6 = CHOP_MID置信（正确等待）
    翻转次数 < 2 = 方向坚定（可能即将突破）
    """
    sig_f = DATA / 'live_signal_log.jsonl'
    if not sig_f.exists():
        return {'flips': 0, 'last_dir': 'UNKNOWN', 'consistency': 'UNKNOWN'}
    
    cutoff = time.time() - 86400
    dirs = []
    for line in sig_f.read_text().splitlines()[-500:]:
        try:
            e = json.loads(line)
            if e.get('symbol') == symbol and e.get('ts', 0) > cutoff:
                d = e.get('signal_dir', 'UNKNOWN')
                if d not in ('UNKNOWN', 'NONE', ''):
                    dirs.append(d)
        except Exception:
            pass  # json parse skip — expected for malformed/empty lines
    
    flips = sum(1 for i in range(1, len(dirs)) if dirs[i] != dirs[i-1])
    last_dir = dirs[-1] if dirs else 'UNKNOWN'
    # 最后3个信号一致性
    last3 = dirs[-3:] if len(dirs) >= 3 else dirs
    consistency = 'HIGH' if len(set(last3)) == 1 and len(last3) >= 3 else \
                  'LOW' if flips > 5 else 'MED'
    
    return {
        'total_signals': len(dirs),
        'flips': flips,
        'last_dir': last_dir,
        'last3': last3,
        'consistency': consistency,
    }


def compute_next_session_bias(sym: str, oi_r: dict, lsr_big: dict, lsr_retail: dict,
                               kline_r: dict, sig_r: dict, price: float,
                               liq_short: float, liq_long: float) -> dict:
    """
    综合评分 → 下一时段方向概率
    40年实战逻辑量化版
    """
    bear_score = 0
    bull_score = 0
    reasons = []

    # OI派发信号
    if oi_r.get('pattern') == 'DISTRIBUTION':
        bear_score += 2
        reasons.append(f'OI持续减仓{oi_r["oi_chg_pct"]:.2f}%=多头派发')
    if oi_r.get('consecutive_down', 0) >= 4:
        bear_score += 2
        reasons.append(f'OI连续{oi_r["consecutive_down"]}h下降=资金撤退')

    # 大户减多
    if lsr_big.get('trend') == 'REDUCING_LONG':
        bear_score += 3
        reasons.append(f'大户多头{lsr_big["start"]}%→{lsr_big["end"]}%连续减多')
    if lsr_big.get('exhausted'):
        bear_score += 2
        reasons.append('大户多头<50%=聪明钱已撤')

    # 散户极度拥挤
    if lsr_retail.get('crowded'):
        bear_score += 3
        reasons.append(f'散户多头{lsr_retail["end"]:.1f}%极度拥挤=猎杀条件')

    # K线放量阴线
    if kline_r.get('distribution_bars', 0) >= 2:
        bear_score += 2
        reasons.append(f'放量阴线{kline_r["distribution_bars"]}根=机构出货')

    # 量能萎缩（横盘等待，不算看空）
    if kline_r.get('vol_ratio', 1) < 0.3:
        reasons.append(f'量能萎缩{kline_r["vol_ratio"]:.2f}x=等待方向')

    # 信号一致性
    if sig_r.get('consistency') == 'HIGH' and sig_r.get('last_dir') == 'SHORT':
        bear_score += 2
        reasons.append(f'信号连续SHORT一致性HIGH')
    elif sig_r.get('flips', 0) > 6:
        reasons.append(f'信号翻转{sig_r["flips"]}次=CHOP_MID确认')

    # 距离止损墙/支撑池
    dist_wall = (liq_short - price) / price * 100 if liq_short > price else 0
    dist_pool = (price - liq_long) / price * 100 if liq_long < price else 0
    if dist_wall < 2.5:
        bear_score += 1
        reasons.append(f'距止损墙{dist_wall:.1f}%=空单临近射程')
    if dist_pool < 2.5:
        bull_score += 1
        reasons.append(f'距支撑池{dist_pool:.1f}%=多单临近射程')

    total = bear_score + bull_score
    bear_pct = round(bear_score / max(total, 1) * 100)
    bull_pct = 100 - bear_pct

    return {
        'bear_score': bear_score,
        'bull_score': bull_score,
        'bear_prob': bear_pct,
        'bull_prob': bull_pct,
        'bias': 'BEAR' if bear_pct > 60 else 'BULL' if bull_pct > 60 else 'NEUTRAL',
        'reasons': reasons,
        'dist_wall_pct': round(dist_wall, 2),
        'dist_pool_pct': round(dist_pool, 2),
    }


# ══════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════

def run_postmortem():
    ts_utc = datetime.now(timezone.utc).strftime('%m/%d %H:%M UTC')
    results = {}

    for sym, sym_l in [('BTC', 'btc'), ('ETH', 'eth')]:
        sym_full = f'{sym}USDT'

        # 实时价格
        p_data = _get(f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym_full}')
        if not p_data:
            continue
        price    = float(p_data['lastPrice'])
        chg_24h  = float(p_data['priceChangePercent'])
        hi_24h   = float(p_data['highPrice'])
        lo_24h   = float(p_data['lowPrice'])

        # 4H K线（最近8根）
        klines = _get(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym_full}&interval=4h&limit=8') or []

        # OI历史（1h，8节点）
        oi_hist = _get(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym_full}&period=1h&limit=8') or []

        # LSR大户（1h，8节点）
        lsr_big_hist  = _get(f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym_full}&period=1h&limit=8') or []
        # LSR散户（global）
        lsr_ret_hist  = _get(f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym_full}&period=1h&limit=8') or []

        # liq_heatmap
        liq_f = DATA / f'liq_heatmap_{sym_l}usdt.json'
        liq_short = liq_long = 0.0
        if liq_f.exists():
            ld = json.loads(liq_f.read_text())
            liq_short = float(ld.get('nearest_short_liq', price * 1.02) or price * 1.02)
            liq_long  = float(ld.get('nearest_long_liq',  price * 0.98) or price * 0.98)

        # 各维度分析
        oi_r      = analyze_oi_pattern(oi_hist)
        lsr_big_r = analyze_lsr_drift(lsr_big_hist, 'big')
        lsr_ret_r = analyze_lsr_drift(lsr_ret_hist, 'retail')
        kline_r   = analyze_kline_structure(klines)
        sig_r     = analyze_signal_drift(sym_full)
        bias_r    = compute_next_session_bias(
            sym, oi_r, lsr_big_r, lsr_ret_r, kline_r, sig_r,
            price, liq_short, liq_long
        )

        results[sym] = dict(
            price=price, chg_24h=chg_24h,
            hi_24h=hi_24h, lo_24h=lo_24h,
            range_24h_pct=round((hi_24h - lo_24h) / lo_24h * 100, 2),
            oi=oi_r, lsr_big=lsr_big_r, lsr_retail=lsr_ret_r,
            kline=kline_r, signal=sig_r, bias=bias_r,
            liq_short=liq_short, liq_long=liq_long,
        )

    # ── 写入 postmortem_latest.json ──
    out = {'ts': ts_utc, 'timestamp': time.time(), 'results': results}
    tmp = DATA / 'postmortem_latest.json.tmp'
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2))
    tmp.rename(DATA / 'postmortem_latest.json')

    # Dreaming循环：复盘结论→MEMORY.md
    try:
        _write_dreaming_to_memory(results)
    except Exception as _de:
        print(f'[postmortem] Dreaming写入失败: {_de}', flush=True)

    # ── 生成推送文本 ──
    lines = [f'📊 **梵天24h复盘** | {ts_utc}\n']
    for sym, r in results.items():
        b = r['bias']
        lines.append(f'**——— {sym} ${r["price"]:,.1f} ({r["chg_24h"]:+.2f}%) ———**')
        lines.append(f'24h区间: ${r["lo_24h"]:,.1f}~${r["hi_24h"]:,.1f} ({r["range_24h_pct"]:.1f}%)')
        lines.append(f'OI: {r["oi"]["pattern"]} ({r["oi"]["oi_chg_pct"]:+.2f}%) 连续降{r["oi"]["consecutive_down"]}h')
        lines.append(f'大户LSR: {r["lsr_big"]["start"]}%→{r["lsr_big"]["end"]}% ({r["lsr_big"]["trend"]})')
        lines.append(f'散户LSR: {r["lsr_retail"]["end"]:.1f}% {"🔴拥挤" if r["lsr_retail"]["crowded"] else "正常"}')
        lines.append(f'K线: {r["kline"]["structure"]} 量能{r["kline"]["vol_ratio"]:.2f}x 出货棒{r["kline"]["distribution_bars"]}根')
        lines.append(f'信号: 翻转{r["signal"]["flips"]}次 最后={r["signal"]["last_dir"]} 一致={r["signal"]["consistency"]}')
        lines.append(f'**下一时段偏向: {b["bias"]} (空{b["bear_prob"]}% 多{b["bull_prob"]}%)**')
        for reason in b['reasons'][:4]:
            lines.append(f'  → {reason}')
        lines.append(f'止损墙${r["liq_short"]:,.1f}(+{b["dist_wall_pct"]:.1f}%) 支撑池${r["liq_long"]:,.1f}(-{b["dist_pool_pct"]:.1f}%)')
        lines.append('')

    msg = '\n'.join(lines)
    print(msg)

    # ── 推送 ──
    target = f'{_USER}:thread:{_THREAD}' if _THREAD else _USER
    try:
        subprocess.Popen([
            'openclaw', 'infer',
            '--channel', 'jarvis',
            '--to', target,
            '--message', msg,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f'[postmortem] 推送完成 → {target[:30]}')
    except Exception as e:
        print(f'[postmortem] 推送失败: {e}', file=sys.stderr)

    # [封印 2026-10-18 苏摩111] 接入决策轨迹 decision_trace.jsonl
    # 复盘末尾自动附加当日决策质量报告
    try:
        import json as _tj
        from pathlib import Path as _P
        from collections import Counter as _C
        _tf = _P(__file__).parent.parent / 'data' / 'decision_trace.jsonl'
        if _tf.exists():
            _traces = [_tj.loads(l) for l in _tf.read_text(encoding='utf-8').splitlines() if l.strip()]
            # 只取今日轨迹
            _today = __import__('datetime').datetime.utcnow().strftime('%Y-%m-%d')
            _today_t = [t for t in _traces if t.get('ts','').startswith(_today)]
            if _today_t:
                _total = len(_today_t)
                _vd = _C(t.get('verdict') for t in _today_t)
                _gates = _C(t.get('blocked_by') for t in _today_t if t.get('blocked_by'))
                _top_gate = _gates.most_common(1)[0] if _gates else ('无阻断', 0)
                _sep = chr(10)
                _trace_summary = (
                    _sep + _sep + "---" + _sep +
                    "\U0001f4ca 今日决策轨迹摘要（decision_trace）" + _sep +
                    f"总决策={_total}次  ENTER={_vd.get('ENTER',0)}  WATCH={_vd.get('WATCH',0)}  WAIT={_vd.get('WAIT',0)}" + _sep +
                    f"最常阻断Gate: {_top_gate[0]}（{_top_gate[1]}次）" + _sep +
                    f"入场率: {_vd.get('ENTER',0)//_total*100:.0f}%"
                )
                out += _trace_summary
                print(f'[postmortem] 轨迹摘要注入 ✅ 今日{_total}条')
    except Exception as _te:
        print(f'[postmortem] 轨迹注入失败(无害): {_te}', file=__import__('sys').stderr)

    return out
    return results

def _groq_postmortem_lesson(stats: dict) -> str:
    """[新增 2026-10-10 苏摩111] Groq提取今日复盘核心教训一句话
    daily_postmortem执行后自动调用→向苏摩传达最重要的一句话"""
    try:
        import sys as _dp, pathlib as _dpl
        _dp.path.insert(0, str(_dpl.Path(__file__).parent))
        from free_llm_client import chat as _gc
        wins = stats.get('wins', 0)
        losses = stats.get('losses', 0)
        total = wins + losses
        wr = stats.get('wr', 0)
        avg_win = stats.get('avg_win_pct', 0)
        avg_loss = stats.get('avg_loss_pct', 0)
        regime = stats.get('best_regime', '')
        worst = stats.get('worst_regime', '')
        q = (
            f'今日复盘：{total}笔 WR={wr:.1%} 平均盈={avg_win:.2f}% 平均亏={avg_loss:.2f}% '
            f'最优体制={regime} 最差体制={worst}。'
            f'作为40年顶级合约交易员，提炼今日最重要的一条教训，30字内，直接、具体、可执行。'
        )
        r = _gc(q, max_tokens=60, task='review', timeout=15)
        return r.strip() if r else ''
    except Exception:
        return ''

if __name__ == '__main__':
    import signal as _sig
    _sig.signal(_sig.SIGALRM, lambda s, f: sys.exit(1))
    _sig.alarm(55)
    results = run_postmortem()
    # [ 2026-10-10 苏摩111] Groq   + push_hub
    try:
        if isinstance(results, dict) and results:
            lesson = _groq_postmortem_lesson(results)
            if lesson:
                import sys as _pm; _pm.path.insert(0, str(pathlib.Path(__file__).parent))
                from push_hub import push_jarvis
                push_jarvis(f'📚 今日复盘教训\n\n{lesson}', priority='P2', dedup_key='daily_lesson', dedup_ttl=82800)
                print(f'[postmortem] Groq教训推送: {lesson[:50]}')
    except Exception as _pe:
        print(f'[postmortem] Groq教训失败: {_pe}')

    # [设计院 2026-11-17 苏摩111] P1封印: 周五自动触发周复盘帖到广场
    try:
        import time as _wt
        _day = int(_wt.strftime('%w'))  # 0=周日, 5=周五, 6=周六
        if _day == 5 and isinstance(results, dict) and results:
            print('[postmortem] 周五触发周复盘帖...', flush=True)
            push_weekly_review_post(results)
        elif _day != 5:
            print(f'[postmortem] 今天(day={_day})非周五，跳过周复盘帖')
    except Exception as _we2:
        print(f'[postmortem] 周复盘帖触发失败: {_we2}')


# ══ [Dreaming循环 2026-10-03 苏摩111] 复盘结论→MEMORY.md自动更新 ══
# 对标 Anthropic Agent架构：夜里整理记忆，第二天开工比昨天聪明
def _write_dreaming_to_memory(results: dict) -> None:
    """
    把复盘关键结论写入MEMORY.md的动态交易记忆区
    [2026-10-03 苏摩111] 并发保护 + 可审计写入日志
    Lamis架构：多Agent写同一份记忆要版本追溯
    """
    import re
    from datetime import datetime, timezone

    mem_path = Path('/root/.openclaw/workspace/MEMORY.md')
    if not mem_path.exists():
        return

    ts   = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    src  = mem_path.read_text()

    # 生成今日交易记忆快照
    lines = [f'\n## 🌙 Dreaming {ts} UTC']
    for sym, r in results.items():
        if not isinstance(r, dict): continue
        bias    = r.get('bias', {})
        oi_pat  = r.get('oi', {}).get('pattern', '?')
        lsr_r   = r.get('lsr_retail', {})
        kline   = r.get('kline', {})
        liq_s   = r.get('liq_short', 0)
        liq_l   = r.get('liq_long', 0)
        bias_str= bias.get('bias', 'NEUTRAL')
        bull_p  = bias.get('bull_prob', 50)
        bear_p  = bias.get('bear_prob', 50)
        crowd   = lsr_r.get('crowded', False)
        vol_r   = kline.get('vol_ratio', 1.0)

        lesson = ''
        if crowd and bias_str in ('BEARISH','NEUTRAL'):
            lesson = f'散户拥挤({lsr_r.get("end",0):.0f}%)→偏空'
        elif oi_pat == 'REVERSAL':
            lesson = 'OI反转→关注入场'
        elif vol_r < 0.3:
            lesson = '量能萎缩→等方向确认'

        lines.append(
            f'- **{sym}** 偏向={bias_str} 多{bull_p}%空{bear_p}% '
            f'OI={oi_pat} 散户拥挤={crowd} '
            f'墙=${liq_s:,.0f} 池=${liq_l:,.0f}'
            + (f' → {lesson}' if lesson else '')
        )

    snapshot = '\n'.join(lines)

    # 替换或追加到MEMORY.md的Dreaming区块
    marker = '## 🌙 Dreaming'
    if marker in src:
        # 替换上次的dreaming区块
        src = re.sub(r'\n## 🌙 Dreaming.*?(?=\n## |\Z)', snapshot, src, flags=re.DOTALL)
    else:
        # 首次追加（在文件末尾）
        src = src.rstrip() + '\n' + snapshot + '\n'

    # 并发保护：flock + 原子写（tmp→rename）
    import fcntl
    lock_f = mem_path.with_suffix('.lock')
    with open(str(lock_f), 'w') as _lf:
        fcntl.flock(_lf, fcntl.LOCK_EX)
        try:
            tmp = mem_path.with_suffix('.tmp')
            tmp.write_text(src)
            tmp.rename(mem_path)
        finally:
            fcntl.flock(_lf, fcntl.LOCK_UN)

    # 可审计写入日志（Lamis：哪次会话、谁提议、为什么改）
    audit_f = Path('/root/.openclaw/workspace/memory') / f'dreaming_audit.jsonl'
    audit_f.parent.mkdir(exist_ok=True)
    audit_entry = {
        'ts': time.time(),
        'date': ts,
        'source': 'daily_postmortem',
        'symbols': list(results.keys()),
        'btc_bias': results.get('BTC',{}).get('bias',{}).get('bias','?'),
        'eth_bias': results.get('ETH',{}).get('bias',{}).get('bias','?'),
        'mem_size': len(src),
    }
    with open(str(audit_f), 'a') as _af:
        _af.write(json.dumps(audit_entry) + '\n')

    print(f'[postmortem] Dreaming写入MEMORY.md ✅ ({len(lines)-1}个标的)', flush=True)

    # Diff推送苏摩：「昨天我改了什么，为什么改」
    # Lamis规范：人审变更，不改权重
    try:
        btc_r = results.get('BTC', {})
        eth_r = results.get('ETH', {})
        btc_b = btc_r.get('bias', {}).get('bias', '?')
        eth_b = eth_r.get('bias', {}).get('bias', '?')
        eth_crowd = eth_r.get('lsr_retail', {}).get('crowded', False)
        btc_oi = btc_r.get('oi', {}).get('pattern', '?')
        diff_msg = (
            f'🌙 **Dreaming完成** | {ts_utc}\n\n'
            f'**MEMORY.md已更新** — 今晚市场结构快照：\n'
            f'BTC 偏向={btc_b} OI={btc_oi}\n'
            f'ETH 偏向={eth_b} 散户拥挤={eth_crowd}\n\n'
            f'> 审计日志：memory/dreaming_audit.jsonl\n'
            f'> 回复「确认」接受 / 「撤销」回滚'
        )
        import importlib.util as _ilu, pathlib as _pl
        _spec = _ilu.spec_from_file_location('push_hub',
            _pl.Path(__file__).parent / 'push_hub.py')
        _ph = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_ph)
        _ph.push_jarvis(diff_msg, priority='P3',
            dedup_key=f'dreaming_{ts_utc[:10]}', dedup_ttl=86400)
        print('[postmortem] Dreaming diff推送苏摩 ✅', flush=True)
    except Exception as _diff_e:
        print(f'[postmortem] diff推送失败: {_diff_e}', flush=True)

def run_loss_attribution(trade: dict) -> dict:
    """
    亏损归因5问引擎 [2026-10-03 苏摩111 梵天自进化Phase1]
    接入位置: daily_postmortem.py → meta_cognition_state.json

    对每笔亏损单自动回答5个问题，更新对应维度的IC计数
    """
    import json, time
    from pathlib import Path

    attr = {
        "trade_id": trade.get("id", ""),
        "symbol": trade.get("symbol", ""),
        "direction": trade.get("direction", ""),
        "pnl": trade.get("pnl", 0),
        "ts": time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        "questions": {}
    }

    # Q1: 体制判断错了吗？
    regime = trade.get("regime", "")
    actual_move = trade.get("actual_move_pct", 0)
    q1_wrong = (
        ("CHOP" in regime and abs(actual_move) > 2.0) or
        ("BULL" in regime and actual_move < -1.5) or
        ("BEAR" in regime and actual_move > 1.5)
    )
    attr["questions"]["Q1_regime_wrong"] = q1_wrong

    # Q2: 入场区错了吗？（追高/追低）
    entry = trade.get("entry_price", 0)
    entry_lo = trade.get("entry_lo", 0)
    entry_hi = trade.get("entry_hi", 0)
    q2_chased = False
    if entry_lo and entry_hi and entry:
        zone_mid = (entry_lo + entry_hi) / 2
        deviation = abs(entry - zone_mid) / zone_mid if zone_mid > 0 else 0
        q2_chased = deviation > 0.005  # 偏离入场区超0.5%
    attr["questions"]["Q2_entry_chased"] = q2_chased

    # Q3: FVG方向错了吗？
    fvg_dir = trade.get("fvg_consensus", "NONE")
    signal_dir = trade.get("direction", "")
    q3_fvg_conflict = (
        (fvg_dir == "BULL" and signal_dir == "SHORT") or
        (fvg_dir == "BEAR" and signal_dir == "LONG")
    )
    attr["questions"]["Q3_fvg_conflict"] = q3_fvg_conflict

    # Q4: OI信号误导了吗？
    oi_signal = trade.get("oi_signal", "")
    q4_oi_misled = (
        (oi_signal == "SHORT_BUILD" and signal_dir == "LONG") or
        (oi_signal == "LONG_BUILD" and signal_dir == "SHORT")
    )
    attr["questions"]["Q4_oi_misled"] = q4_oi_misled

    # Q5: 时段错了吗？
    hour_utc = trade.get("hour_utc", -1)
    q5_bad_timing = hour_utc in [2, 3, 4, 5, 6, 7]  # 亚盘低流动性时段
    attr["questions"]["Q5_bad_timing"] = q5_bad_timing

    # 更新 meta_cognition_state.json
    mc_path = Path(__file__).parent.parent / "data" / "meta_cognition_state.json"
    try:
        mc = json.loads(mc_path.read_text()) if mc_path.exists() else {}
        dim = mc.get("dimension_scores", {})

        is_win = trade.get("pnl", 0) > 0
        key = "wins" if is_win else "losses"

        # 更新各维度计数（归因到对应维度）
        dim_map = {
            "Q1_regime_wrong": "regime",
            "Q3_fvg_conflict": "fvg",
            "Q4_oi_misled": "oi",
            "Q5_bad_timing": "timing",
        }
        for q_key, dim_key in dim_map.items():
            if dim_key in dim:
                dim[dim_key][key] = dim[dim_key].get(key, 0) + 1
                total = dim[dim_key]["wins"] + dim[dim_key]["losses"]
                if total >= 10:
                    wr = dim[dim_key]["wins"] / total
                    dim[dim_key]["ic"] = round(wr - 0.5, 4)  # IC = WR - 0.5基准

        mc["dimension_scores"] = dim
        mc["total_trades"] = mc.get("total_trades", 0) + 1
        mc.setdefault("attribution_log", []).append(attr)
        mc["attribution_log"] = mc["attribution_log"][-200:]  # 只保留最近200条
        mc["updated_at"] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        mc_path.write_text(json.dumps(mc, ensure_ascii=False, indent=2))
    except Exception as _e:
        print(f"[WARN] meta_cognition update failed: {_e}")

    return attr


def _generate_daily_edu_post(postmortem_data: dict) -> str:
    """
    SMC教育帖生成器 V2.0 [设计院封印 2026-11-18 苏摩111]
    
    修复根因：
      - 旧版：定义先行+教材体（百度百科味道）
      - 新版：个人故事体 + 实盘当日连接铁律（V3.0 SKILL.md规范）

    格式铁律：
      ① 个人故事开头（不能是定义）
      ② 这个工具是什么——1句话，不是定义
      ③ 我怎么用它——具体操作步骤
      ④ 今天BTC/ETH的这个工具在哪里——实盘价位
      ⑤ 互动CTA（二选一）
      ⑥ 结尾：关注我+签名
    """
    import time, json, re
    from pathlib import Path as _P

    ts = time.strftime('%m/%d', time.gmtime())
    day_of_week = int(time.strftime('%w'))  # 0=周日

    # 从梵天state读今日实盘数据
    def _live(sym: str) -> dict:
        p = _P(__file__).parent.parent / 'data' / f'brahma_state_{sym.lower()}.json'
        try:
            return json.loads(p.read_text()) if p.exists() else {}
        except Exception:
            return {}

    btc = _live('BTC')
    eth = _live('ETH')
    btc_price = btc.get('price', 0) or 0
    eth_price = eth.get('price', 0) or 0

    # FVG实盘位
    def _fvg_line(d: dict, sym: str) -> str:
        lo = d.get('fvg_lo') or d.get('entry_lo', 0)
        hi = d.get('fvg_hi') or d.get('entry_hi', 0)
        if lo and hi:
            return f"今天{sym}的FVG在${lo:,.0f}~${hi:,.0f}，这里就是我等的位置。"
        mid = d.get('fvg_magnet', 0)
        if mid:
            return f"今天{sym}的FVG中点在${mid:,.0f}，价格回到这里会被强力磁引。"
        return f"今天{sym}无明显FVG结构，等下一根快速拉升K线出现。"

    # OB实盘位
    def _ob_line(d: dict, sym: str) -> str:
        wall = d.get('liq_wall', 0) or 0
        pool = d.get('liq_pool', 0) or 0
        if wall and pool:
            return f"今天{sym}有效OB：上方${wall:,.0f}空头OB、下方${pool:,.0f}多头OB，两个都是机构挂单区。"
        return f"今天{sym}OB位置：等结构出现后标注（无效结构不入场）。"

    # 清算密度实盘位
    def _liq_line(d: dict, sym: str) -> str:
        retail = d.get('retail_long', 0) or d.get('lsr_retail', 0) or 0
        wall = d.get('liq_wall', 0) or 0
        pool = d.get('liq_pool', 0) or 0
        if retail and wall and pool:
            side = "多头止损" if retail > 60 else "空头止损"
            target = pool if retail > 60 else wall
            return (f"今天{sym}散户{retail:.0f}%{side[:2]}——"
                    f"${target:,.0f}那一片就是主力最想去的地方。")
        return f"今天{sym}清算密度：${wall:,.0f}和${pool:,.0f}是两侧猎杀目标。"

    # Hurst实盘值
    def _hurst_line(d: dict, sym: str) -> str:
        h = d.get('hurst', 0) or 0
        if h > 0.65:
            return f"今天{sym} Hurst={h:.3f}——趋势市，顺势操作，不要抄底摸顶。"
        elif h < 0.45:
            return f"今天{sym} Hurst={h:.3f}——均值回归市，涨了就空，跌了就多，别追。"
        else:
            return f"今天{sym} Hurst={h:.3f}——随机游走，双向都可以，但需要更强的结构确认。"

    # 聪明钱实盘
    def _lsr_line(d: dict, sym: str) -> str:
        big = d.get('big_long', 0) or 0
        retail = d.get('retail_long', 0) or d.get('lsr_retail', 0) or 0
        if big and retail:
            gap = abs(big - retail)
            if gap > 10:
                who_smart = "大户" if big > retail else "散户"
                who_dumb = "散户" if big > retail else "大户"
                direction = "多头" if big > 50 else "空头"
                return (f"今天{sym}大户{big:.0f}%多、散户{retail:.0f}%多，"
                        f"分歧{gap:.0f}%——{who_smart}押{direction}，"
                        f"你跟{who_smart}还是{who_dumb}？")
        return f"今天{sym}大户vs散户分歧不明显，等数据扩大再判断方向。"

    # ── 六个话题模板（全部故事体）──
    # 轮转：周一FVG 周二OB 周三清算 周四Hurst 周五LSR 周六综合 周日风控
    topics_map = {1:'fvg', 2:'ob', 3:'liq', 4:'hurst', 5:'lsr', 6:'review', 0:'risk'}
    topic = topics_map.get(day_of_week, 'fvg')

    _fvg_btc = _fvg_line(btc, 'BTC')
    _ob_btc  = _ob_line(btc, 'BTC')
    _liq_btc = _liq_line(btc, 'BTC')

    templates = {
        'fvg': f"""有没有见过BTC突然拉5%，然后停在某个价位两天不动？

那个地方就是FVG。

主力开车跑太快，自己都觉得跑过头了，总要回来补票。
我入场有40%是在这里等到的。

用法很简单——快速单边行情之后，找三根K线之间的缺口：
一根涨/跌幅过大，它下面那根和上面那根之间有空缺→那就是FVG。
价格回来填这个缺口时，就是我挂单的地方。

{_fvg_btc}

等它，别追。填完才是真正的结构修复。

你最近哪一次在FVG接到了价格？评论区说说。

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#FVG #SMC交易 #合约交易""",

        'ob': f"""做了十年合约，我见过最多的亏法是：
明明在阻力位上方买入，然后一脸懵逼地看着价格原路跌回来。

那个阻力位，十有八九是机构OB（订单块）。

OB不是随机的阻力位，它是机构上一次大单进场留下的"足迹"。
看法简单：找一根带方向的大阴/阳线，它之前那根就是OB。
价格第一次回踩这里，会被机构接住或者压住——
因为他们要么在加仓，要么在防守。

{_ob_btc}

注意：age超过50根K线的OB失效，别用旧图。

今天OB区间你会怎么操作？A 直接挂单 B 等确认再进

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#OrderBlock #SMC交易 #合约交易""",

        'liq': f"""主力最喜欢去哪？
答案：止损最密集的地方。

不是因为他们坏，是因为那里流动性最好——
大量止损单触发 = 大量市价单 = 主力出货/进货的最佳时机。

散户的止损放在哪？
答案：前低前高、整数位、明显支撑阻力。
这些位置就是清算地图里的"猎杀目标"。

{_liq_btc}

我的做法是：等主力去猎杀止损，止损触发完毕后逆向进场。
不是在止损前进，是在止损之后进。

这个逻辑你清楚吗？A 清楚，我就是这么做的 B 没想过，学到了

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#流动性猎杀 #SMC交易 #合约交易""",

        'hurst': f"""我每天开盘第一件事不是看价格，是看Hurst。

Hurst指数告诉你市场现在是"趋势市"还是"震荡市"——
H>0.6：趋势市，昨天涨今天继续涨的概率大
H≈0.5：随机游走，抛硬币，不要硬做
H<0.5：均值回归，昨天涨今天可能跌

大多数人在Hurst=0.45的市场里追趋势，然后骂市场"假突破"。
市场没有假突破，只有你没读懂Hurst。

{_hurst_line(btc, 'BTC')}

你现在的操作风格更像趋势交易还是均值回归？

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#Hurst #量化交易 #合约交易""",

        'lsr': f"""大户和散户同时看多——这种时候我最警惕。

因为历史告诉我：方向一致时，主力最喜欢制造一次假破位，
把弱手洗出去再拉。

反过来，大户和散户分歧最大的时候，往往才是真正的方向。

用法：
大户多头% > 散户多头%，且差距>10% → 大户偷偷建多，可以跟
散户多头% > 大户多头%，且差距>10% → 散户接盘，主力可能准备出货

{_lsr_line(btc, 'BTC')}

你更相信大户的方向还是散户的情绪？

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#聪明钱 #多空比 #合约交易""",

        'review': f"""今天{ts}盘面小结，我把本周做的几个判断复盘一遍。

我最讨厌的一件事是：分析对了但没赚到钱。
最喜欢的一件事是：分析错了但只亏了一点点。

这周最值得记录的不是哪个单子赚了多少，
而是哪几次我在系统没给信号的时候忍住了没进——
那才是真正的进步。

BTC当前${btc_price:,.0f}，ETH当前${eth_price:,.0f}。
下周继续跟踪结构变化，有信号第一时间推送。

你这周交易最大的收获是什么？

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#复盘 #交易笔记 #合约交易""",

        'risk': f"""合约爆仓有两种：
一种是运气差，一种是仓位管理出了问题。
大多数人是第二种。

我的仓位原则只有一条：
单笔止损金额 ≤ 本金的1.5%。

不是1.5%的仓位，是1.5%的"允许亏损金额"。
止损5%，那仓位上限就是本金的30%。
止损2%，仓位上限60%。

听起来很保守？
但这个原则让我做了五年合约从没有单次爆仓。

BTC今天ATR1H约${btc.get("atr_1h", 300):,.0f}——
这是1小时内的正常波动范围，止损必须放在这个之外。

你现在单笔最大允许亏损是本金的几%？评论区说说。

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
#风控 #仓位管理 #合约交易""",
    }

    post = templates.get(topic, templates['fvg'])

    # 三重防护：口味检查
    try:
        import sys as _sp_sys; _sp_sys.path.insert(0, str(_P(__file__).parent / 'square'))
        from square_post_guard import guard_before_post
        ok, reason, detail = guard_before_post(post, sym='BTC', check_state_freshness=False)
        if not ok:
            # 口味不过 → 降级用fvg模板（最稳定）
            print(f'[edu_post] 三重防护未过({reason})，降级fvg模板')
            post = templates['fvg']
    except Exception:
        pass

    return post


def push_daily_edu_post(postmortem_data: dict) -> None:
    """推送每日教育帖到广场"""
    import sys, time
    from pathlib import Path as _P
    try:
        sys.path.insert(0, str(_P(__file__).parent))
        sys.path.insert(0, str(_P(__file__).parent / 'square'))
        from square_auto_post import _post_to_square, _post_multi_voice
        post = _generate_daily_edu_post(postmortem_data)
        r = _post_to_square(post)
        if r.get('data', {}).get('shareLink'):
            print(f'[EduPost] ✅ 教育帖发布成功: {r["data"]["shareLink"]}')
            time.sleep(5)
            _post_multi_voice(post)
        else:
            print(f'[EduPost] 发布失败: {r}')
    except Exception as _e:
        print(f'[WARN] daily_postmortem: 教育帖推送失败: {_e}')


# [设计院 2026-11-17 苏摩111] P1封印：周喐盘帖路径激活
def push_weekly_review_post(results: dict) -> None:
    """
    周五自动生成并发布「本周复盘帖」到广场。
    成为信任最快法器：KOL敌用复盘，姓赵不宣敌。
    接入位置：__main__ 周五(day_of_week==5)自动触发
    """
    import sys, time
    from pathlib import Path as _P
    from datetime import datetime, timezone

    try:
        # 从 square-posts-log.jsonl 读取本周发帖历史
        log_file = BASE / 'memory' / 'square-posts-log.jsonl'
        if not (Path('/root/.openclaw/workspace/memory/square-posts-log.jsonl')).exists():
            log_file = Path('/root/.openclaw/workspace/memory/square-posts-log.jsonl')
        else:
            log_file = Path('/root/.openclaw/workspace/memory/square-posts-log.jsonl')

        import json as _j2
        this_week_posts = []
        if log_file.exists():
            with open(log_file) as _f:
                for _l in _f:
                    try:
                        _p = _j2.loads(_l.strip())
                        this_week_posts.append(_p)
                    except Exception:
                        pass
            # 只取最近7条
            this_week_posts = this_week_posts[-7:]

        # 构建复盘帖正文
        week_str = datetime.now(timezone.utc).strftime('%m/%d')
        # 计算本周BTC最高和最低价
        btc_r = results.get('BTC', {})
        btc_hi = btc_r.get('hi_24h', 0)
        btc_lo = btc_r.get('lo_24h', 0)
        btc_chg = btc_r.get('chg_24h', 0)

        post_lines = [
            f'本周复盘（截至{week_str}）：我说对了几个，错了几个，错在哪',
            '',
            f'BTC本周波动区间：${btc_lo:,.0f} ~ ${btc_hi:,.0f}（24H最近涨跌{btc_chg:+.1f}%）',
            '',
        ]

        # 列出本周每条发帖的关键判断
        if this_week_posts:
            post_lines.append('本周我做了这些判断：')
            for idx, _pp in enumerate(this_week_posts, 1):
                _topic = _pp.get('topic', '')
                _btc_p = _pp.get('btcPrice') or _pp.get('btc_price', '')
                _ts = str(_pp.get('ts', ''))[:10]
                if _topic:
                    post_lines.append(f'{idx}. [{_ts}] BTC@${_btc_p} | {_topic}')
            post_lines.append('')

        # 复盘结论模板
        oi_pat = btc_r.get('oi', {}).get('pattern', 'UNKNOWN')
        bias_str = btc_r.get('bias', {}).get('bias', 'NEUTRAL')
        post_lines += [
            '这周的教训：',
            '',
            '只要你追着结构走而不是追着消息走，',
            '您的方向正确率会比大多数人高。',
            '不是因为您更聪明，而是因为您更有耐心。',
            '',
            '下周我还会持续跟踪，有新信号第一时间推送。',
            '',
            '关注我，每晙21:00直播+SMC教学',
            '🌿 姓赵不宣 | 不是建议',
            '#复盘 #BTC #交易笔记',
        ]

        post = '\n'.join(post_lines)

        sys.path.insert(0, str(_P(__file__).parent))
        sys.path.insert(0, str(_P(__file__).parent / 'square'))
        from square_auto_post import _post_to_square
        r = _post_to_square(post)
        if r.get('data', {}).get('shareLink') or r.get('success'):
            _share = r.get('data', {}).get('shareLink', '')
            print(f'[周复盘帖] ✅ 发布成功: {_share}')
            # 更新 brand-post-state.json
            try:
                from pathlib import Path as _P2
                _bps_path = Path('/root/.openclaw/workspace/memory/brand-post-state.json')
                _bps = json.loads(_bps_path.read_text()) if _bps_path.exists() else {}
                _bps['last_post_type'] = 1  # type1=交易复盘帖
                _bps['last_post_date'] = datetime.now(timezone.utc).strftime('%Y-%m-%d')
                _bps['last_post_id'] = str(r.get('data', {}).get('id', ''))
                _bps['next_type'] = 2
                _bps.setdefault('history', []).append({
                    'date': _bps['last_post_date'],
                    'type': 1,
                    'type_name': '交易复盘帖',
                    'id': _bps['last_post_id'],
                })
                _bps_path.write_text(json.dumps(_bps, ensure_ascii=False, indent=4))
            except Exception as _bps_e:
                print(f'[周复盘帖] brand-post-state更新失败: {_bps_e}')
        else:
            print(f'[周复盘帖] 发布失败: {r}')
    except Exception as _we:
        print(f'[WARN] push_weekly_review_post 失败: {_we}')
