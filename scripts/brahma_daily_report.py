#!/usr/bin/env python3
# [DEPRECATED 2026-12-17 苏摩111] 请使用 brahma_read_analysis.py --sym BTC ETH --full
# 此脚本已被主链取代，保留仅供紧急回滚，禁止在新逻辑中调用
"""
brahma_daily_report.py — P0-H 日报Bot
借鉴 Polymarket Bot "诚实回测+闭环验证" 工程精神
每日UTC 09:00 自动运行：
  1. 读取昨日ENTER信号（iron_rule_log / auto_analysis_latest）
  2. 对每个信号查当前价格验证盈亏
  3. 计算信号数/WR/平均RR/最大止损
  4. 写入 data/paper_ledger_log.jsonl
  5. 推送Jarvis日报

[P0-H 2026-11-11 苏摩111]
"""
import json, os, sys, time, requests
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'brahma_brain'))

FAPI        = "https://fapi.binance.com"
LEDGER_PATH = BASE / "data" / "paper_ledger_log.jsonl"
LOG_DIR     = BASE / "data"
JARVIS_USER = os.getenv("JARVIS_USER_ID", "73295708")
THREAD_ID   = os.getenv("BRAHMA_THREAD_ID", "01a1ed80-5524-7065-b797-de90aba136ab")

# ── 铁律置信度计算（P1 借鉴集合预报概率分布）──────────────────
def iron_confidence(ctx: dict) -> dict:
    """
    铁律4条 → 置信度分布（0~100%）
    借鉴: Polymarket Bot 31成员集合预报 → 每档位命中概率
    梵天版: 4条铁律各自输出强度值 → 加权置信度
    """
    # 铁律1 OI三周期强度（去杠杆幅度越大越可信）
    o1h = abs(float(ctx.get('oi_1h_chg', 0) or 0))
    o4h = abs(float(ctx.get('oi_4h_chg', 0) or 0))
    r1_conf = min((o1h / 0.30 + o4h / 0.50) / 2, 1.0)  # 0.3%=50%, 0.6%=100%

    # 铁律2 清算池砸穿幅度（穿越越深越可信）
    swl     = float(ctx.get('swing_low', 0) or 0)
    l24     = float(ctx.get('price_low_24h', ctx.get('price', 0)) or 0)
    pierce  = max((swl - l24) / swl, 0) if swl > 0 else 0
    r2_conf = min(pierce / 0.003, 1.0)  # 0.3%砸穿=100%

    # 铁律3 Taker三级持续性（P0-G三级）
    lvl_sum = int(ctx.get('taker_lvl_sum', 0) or 0)   # 0/1/2/3级
    r3_conf = lvl_sum / 3.0

    # 铁律4 大户偏空幅度
    div = abs(float(ctx.get('lsr_div_pos', 0) or 0))
    r4_conf = min(div / 15.0, 1.0)  # 15pt=100%

    conf = round((r1_conf + r2_conf + r3_conf + r4_conf) / 4 * 100, 1)

    # 动态仓位 = 基础仓位 × 置信度 × SMC共振加成
    smc_score  = int(ctx.get('smc_space', 0) or 0)
    smc_boost  = 1.0 + (smc_score - 2) * 0.1 if smc_score >= 3 else 1.0  # 3/5→+10% 4/5→+20%
    base_nav   = 0.05  # 基础5%NAV
    position   = round(base_nav * (conf / 100) * smc_boost * 100, 2)  # 百分比

    return {
        'confidence': conf,
        'r1_conf': round(r1_conf * 100, 1),
        'r2_conf': round(r2_conf * 100, 1),
        'r3_conf': round(r3_conf * 100, 1),
        'r4_conf': round(r4_conf * 100, 1),
        'smc_boost': round(smc_boost, 2),
        'position_pct': position,
    }


# ── 获取当前价格 ──────────────────────────────────────────────
def get_price(symbol: str) -> float:
    try:
        r = requests.get(f"{FAPI}/fapi/v1/ticker/price?symbol={symbol}USDT", timeout=5)
        return float(r.json()['price'])
    except Exception:
        return 0.0


# ── 读取昨日信号 ──────────────────────────────────────────────
def load_yesterday_signals() -> list:
    """
    从 auto_analysis_latest.json 读取最近ENTER信号
    格式: [{symbol, dir, entry_price, sl, tp, timestamp, iron_count, confidence}]
    """
    signals = []

    # 来源1: auto_analysis_latest
    for sym in ['btc', 'eth']:
        f = BASE / f"data/auto_analysis_latest_{sym}.json"
        if not f.exists():
            f = BASE / "data/auto_analysis_latest.json"
        if not f.exists():
            continue
        try:
            data = json.loads(f.read_text())
            pred = data.get('predictor_dir', '')
            if 'ENTER' not in pred and data.get('iron_count', 0) < 2:
                continue
            ts = data.get('timestamp', 0) or 0
            age_h = (time.time() - ts) / 3600 if ts > 1e9 else 999
            if age_h > 26:  # 只看26H内的信号
                continue
            px = float(data.get('price', 0) or 0)
            if px <= 0:
                continue

            # 计算置信度
            conf_data = iron_confidence(data)

            signals.append({
                'symbol':     sym.upper(),
                'dir':        'LONG' if 'LONG' in pred else 'SHORT',
                'entry_price': px,
                'sl':          float(data.get('predictor_sl_long', px * 0.98) or px * 0.98),
                'tp':          float(data.get('predictor_tp_long', px * 1.02) or px * 1.02),
                'timestamp':   ts,
                'iron_count':  int(data.get('iron_count', data.get('predictor_score', 0)) or 0),
                'confidence':  conf_data['confidence'],
                'position_pct': conf_data['position_pct'],
                'rr':          float(data.get('predictor_rr_long', 0) or 0),
                'source':      'auto_analysis',
            })
        except Exception as e:
            print(f"[日报] 读取{sym}信号失败: {e}")

    # 来源2: paper_ledger_log（已有open单）
    if LEDGER_PATH.exists():
        try:
            with open(LEDGER_PATH) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    rec = json.loads(line)
                    if rec.get('status') == 'OPEN':
                        ts = rec.get('timestamp', 0) or 0
                        age_h = (time.time() - ts) / 3600 if ts > 1e9 else 999
                        if age_h <= 26:
                            signals.append(rec)
        except Exception:
            pass

    return signals


# ── 验证信号结果 ──────────────────────────────────────────────
def evaluate_signal(sig: dict) -> dict:
    """对每个信号查当前价，计算假设盈亏"""
    sym    = sig['symbol']
    cur_px = get_price(sym)
    if cur_px <= 0:
        return {**sig, 'result': 'ERROR', 'pnl_pct': 0}

    entry = float(sig.get('entry_price', 0) or 0)
    sl    = float(sig.get('sl', 0) or 0)
    tp    = float(sig.get('tp', 0) or 0)
    drct  = sig.get('dir', 'LONG')

    if entry <= 0:
        return {**sig, 'result': 'ERROR', 'pnl_pct': 0}

    if drct == 'LONG':
        pnl_pct = (cur_px - entry) / entry * 100
        hit_sl  = sl > 0 and cur_px <= sl
        hit_tp  = tp > 0 and cur_px >= tp
    else:
        pnl_pct = (entry - cur_px) / entry * 100
        hit_sl  = sl > 0 and cur_px >= sl
        hit_tp  = tp > 0 and cur_px <= tp

    if hit_sl:
        result = 'LOSS'
    elif hit_tp:
        result = 'WIN'
    elif pnl_pct > 0:
        result = 'PROFIT'
    else:
        result = 'DRAWDOWN'

    rr_actual = 0.0
    if tp > 0 and sl > 0 and entry > 0:
        risk = abs(entry - sl)
        reward = abs(tp - entry)
        rr_actual = round(reward / risk, 2) if risk > 0 else 0

    return {
        **sig,
        'cur_price':  cur_px,
        'pnl_pct':    round(pnl_pct, 3),
        'result':     result,
        'hit_sl':     hit_sl,
        'hit_tp':     hit_tp,
        'rr_actual':  rr_actual,
        'eval_time':  int(time.time()),
    }


# ── 写入账本 ──────────────────────────────────────────────────
def write_ledger(records: list):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LEDGER_PATH, 'a') as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')


# ── 计算WR统计 ────────────────────────────────────────────────
def calc_stats(evaluated: list) -> dict:
    wins   = [r for r in evaluated if r['result'] in ('WIN', 'PROFIT')]
    losses = [r for r in evaluated if r['result'] in ('LOSS', 'DRAWDOWN')]
    total  = len(evaluated)
    wr     = round(len(wins) / total * 100, 1) if total > 0 else 0
    avg_pnl= round(sum(r['pnl_pct'] for r in evaluated) / total, 3) if total > 0 else 0
    avg_rr = round(sum(r.get('rr_actual', 0) for r in evaluated) / total, 2) if total > 0 else 0
    max_dd = round(min((r['pnl_pct'] for r in evaluated), default=0), 3)
    avg_conf=round(sum(r.get('confidence', 0) for r in evaluated) / total, 1) if total > 0 else 0
    return dict(total=total, wins=len(wins), losses=len(losses),
                wr=wr, avg_pnl=avg_pnl, avg_rr=avg_rr, max_dd=max_dd, avg_conf=avg_conf)


# ── 推送Jarvis ────────────────────────────────────────────────
def push_report(stats: dict, evaluated: list, conf_examples: list):
    now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    lines = [
        f"📊 梵天日报 | {now_str}",
        f"{'─'*40}",
        f"信号总数: {stats['total']}  WR: {stats['wr']}%  平均PnL: {stats['avg_pnl']:+.3f}%",
        f"平均RR: {stats['avg_rr']}  最大回撤: {stats['max_dd']:.3f}%  平均置信度: {stats['avg_conf']}%",
        f"{'─'*40}",
    ]

    # 各信号明细
    for r in evaluated[:6]:
        icon = '✅' if r['result'] in ('WIN','PROFIT') else '❌'
        conf = r.get('confidence', 0)
        pos  = r.get('position_pct', 0)
        lines.append(
            f"{icon} {r['symbol']} {r['dir']} 入场${r['entry_price']:,.2f} "
            f"→ 现${r.get('cur_price',0):,.2f} ({r['pnl_pct']:+.2f}%) "
            f"置信{conf}% 仓位{pos}%NAV"
        )

    # 置信度示例
    if conf_examples:
        lines.append(f"{'─'*40}")
        lines.append("🎯 铁律置信度示例（P1）:")
        for ex in conf_examples[:2]:
            lines.append(
                f"  {ex['symbol']}: 铁律{ex['iron_count']}/4 置信{ex['confidence']}% "
                f"→ 建议仓位{ex['position_pct']}%NAV"
            )

    lines += [
        f"{'─'*40}",
        f"🌿 梵天闭环验证 | 诚实回测 | 不是建议",
    ]

    msg = '\n'.join(lines)
    target = f"{JARVIS_USER}:thread:{THREAD_ID}"

    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from push_hub import push
        push(msg, level='P2')
        print(f"[日报] 推送完成 → {target}")
    except Exception as e_push:
        print(f"[日报] push_hub失败: {e_push}")
        print(msg)


# ── 主入口 ───────────────────────────────────────────────────
def main():
    print(f"[日报] 启动 | {datetime.now(timezone.utc).strftime('%H:%M UTC')}")

    # 1. 读取昨日信号
    signals = load_yesterday_signals()
    print(f"[日报] 读取信号 {len(signals)} 条")

    if not signals:
        # 无信号也推送（诚实报告：今日无ENTER）
        msg = (f"📊 梵天日报 | {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n"
               f"今日无ENTER信号\n铁律门控正常运作，系统选择等待\n"
               f"🌿 梵天闭环验证 | 不是建议")
        try:
            from push_hub import push
            push(msg, level='P2')
        except Exception:
            print(msg)
        return

    # 2. 计算置信度
    conf_examples = []
    for sig in signals[:3]:
        c = iron_confidence(sig)
        conf_examples.append({**sig, **c})

    # 3. 评估每个信号
    evaluated = []
    for sig in signals:
        ev = evaluate_signal(sig)
        evaluated.append(ev)
        print(f"[日报] {ev['symbol']} {ev['dir']} 入场${ev['entry_price']:,.2f} "
              f"→ 现${ev.get('cur_price',0):,.2f} {ev['pnl_pct']:+.3f}% [{ev['result']}]")

    # 4. 写账本
    write_ledger(evaluated)
    print(f"[日报] 写入账本 {len(evaluated)} 条")

    # 5. 统计
    stats = calc_stats(evaluated)
    print(f"[日报] WR={stats['wr']}% 平均PnL={stats['avg_pnl']:+.3f}% 平均置信={stats['avg_conf']}%")

    # 6. 推送
    push_report(stats, evaluated, conf_examples)
    print(f"[日报] 完成")


if __name__ == '__main__':
    main()
