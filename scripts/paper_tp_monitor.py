# ═══════════════════════════════════════════════════════
# [DECOMMISSIONED 2026-12-01 苏摩111]
# 此脚本已停用 - 梵天V5唯一路径清理
# 所有分析推送统一走 brahma_manual_analysis → format_full_report
# 本文件保留备查，push_jarvis调用已全部屏蔽
# ═══════════════════════════════════════════════════════

#!/usr/bin/env python3
# [2026-10-04 优化] 无持仓时直接退出，节省算力
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留

import sys, json
from pathlib import Path
_BASE = Path(__file__).parent.parent
try:
    import sys as _s; _s.path.insert(0, str(_BASE/'scripts'))
    import paper_ledger as _pl
    _acct = json.loads((_BASE/_pl.PAPER_ACCOUNT).read_text()) if Path(_BASE/_pl.PAPER_ACCOUNT).exists() else {}
    _open = _acct.get('open_positions', {})
    if not _open:
        print('HEARTBEAT_OK (no positions)', file=sys.stderr)
        sys.exit(0)
except Exception as _e:
    pass  # 无法检查→继续正常运行

"""
paper_tp_monitor.py — 纸面系统止盈追踪器
设计院封印 2026-09-03 苏摩111

功能：
  - 每10分钟检查纸面持仓的TP1/TP2是否触达
  - TP1触达 → 推送建议平仓50%，标记 partial_tp1=True
  - TP2触达 → 推送全平建议，移入 closed 记录
  - SL触达 → 止损平仓，记录亏损
  - 72H超时 → 强制平仓
  - 结算写入 paper_positions.json，供 paper_daily_report 统计WR

接入位置：
  - scripts/paper_tp_monitor.py（本文件）
  - supercronic: */10 * * * * python3 scripts/paper_tp_monitor.py
"""
import json, sys, time, urllib.request
from pathlib import Path
from datetime import datetime, timezone
import sys

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))

PAPER_POS_FILE = BASE / 'data' / 'paper_positions.json'
PAPER_LOG      = BASE / 'logs' / 'paper_tp_monitor.log'
TIMEOUT_HOURS  = 72


def load_positions() -> dict:
    if PAPER_POS_FILE.exists():
        try:
            return json.loads(PAPER_POS_FILE.read_text())
        except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
    return {'positions': [], 'closed': [], 'stats': {'total': 0, 'win': 0, 'pnl': 0.0}}


def save_positions(data: dict):
    # [P0-2加固 2026-09-30 苏摩111] 原子写（与paper_ledger._save同款，防崩溃截断=SL监控失明）
    tmp = PAPER_POS_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(PAPER_POS_FILE)


def get_price(symbol: str) -> float:
    try:
        url = f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={symbol}'
        r = json.loads(urllib.request.urlopen(url, timeout=5).read())
        return float(r['price'])
    except Exception:
        return 0.0


def log(msg: str):
    ts = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    line = f'[{ts}] {msg}'
    print(line)
    try:
        with open(PAPER_LOG, 'a') as f:
            f.write(line + '\n')
    except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
def push_alert(msg: str):
    """推送到Jarvis主线程"""
    try:
        sys.path.insert(0, str(BASE / 'scripts'))
        from push_hub import _jarvis as _pj
        _pj(msg, level='P1')
    except Exception:
        log(f'[PUSH] {msg}')


def calc_pnl_pct(pos: dict, current_price: float) -> float:
    entry = pos['entry_price']
    if pos['side'] == 'LONG':
        return (current_price - entry) / entry * 100
    else:
        return (entry - current_price) / entry * 100


def close_position(pos: dict, reason: str, current_price: float, positions_data: dict):
    """平仓并记录"""
    pnl = calc_pnl_pct(pos, current_price)
    pos['close_price']  = current_price
    pos['close_reason'] = reason
    pos['close_ts']     = int(time.time())
    pos['pnl_pct']      = round(pnl, 3)
    pos['status']       = 'closed'

    # [B线记账闭环 2026-09-26 苏摩111] 平仓必经SSOT账本（唯一合法出口）
    # 幻影教训：pnl只存positions不回写NAV = 双账本断链（复盘D2根因）
    try:
        import paper_ledger as _pl
        _closed = _pl.close_position(
            {'id': pos.get('ledger_id', f"legacy-{pos['symbol']}"),
             'symbol': pos['symbol'], 'side': pos['side'],
             'entry_price': pos['entry_price'],
             'qty': float(pos.get('qty', 0)) or None,
             'notional': float(pos.get('notional', 0)) or None,
             'nav_pct': pos.get('nav_pct', 0.05),
             'leverage': pos.get('leverage', 5.0),
             'ts': float(pos.get('open_ts', time.time()))},
            exit_price=current_price, reason=reason,
        )
        pos['net_pnl'] = _closed['net_pnl']
        pos['costs'] = _closed['costs']
        log(f"LEDGER+ CLOSE {pos['symbol']} net={_closed['net_pnl']:+.2f} NAV_after={_pl.nav():,.2f}")
    except Exception as _le:
        # [梵天2.0 T1 error_ledger接线 2026-09-27 苏摩111] settlement关键路径异常必记账
        try:
            from brahma_brain import error_ledger as _el
            _el.count('settlement', error=_le,
                      context={'phase': 'paper_close', 'symbol': pos.get('symbol'),
                               'ledger_id': pos.get('ledger_id')})
        except Exception:
            pass
        log(f"⚠️ 账本平仓失败: {_le} — positions记录已存，但NAV未回写(需人工对账)")

    positions_data['positions'] = [
        p for p in positions_data['positions']
        if not (p['symbol'] == pos['symbol'] and p['open_ts'] == pos['open_ts'])
    ]
    positions_data.setdefault('closed', []).append(pos)

    # 更新统计
    stats = positions_data.setdefault('stats', {'total': 0, 'win': 0, 'pnl': 0.0})
    stats['pnl'] = round(stats.get('pnl', 0) + pnl, 3)
    if pnl > 0:
        stats['win'] = stats.get('win', 0) + 1
    total = stats.get('total', 1)
    wr = stats['win'] / total * 100 if total else 0

    msg = (f'📊 纸面系统{reason}\n'
           f'{pos["symbol"]} {pos["side"]} @{current_price:.2f}\n'
           f'入场:{pos["entry_price"]:.2f} PnL:{pnl:+.2f}%\n'
           f'累计WR:{wr:.0f}% ({stats["win"]}/{total}) 总PnL:{stats["pnl"]:+.2f}%')
    push_alert(msg)
    log(f'CLOSE {pos["symbol"]} {pos["side"]} {reason} PnL={pnl:+.2f}%')


def main():
    # [B线单实例锁 2026-09-27 苏摩111] tp_monitor与executor共用锁（SL/TP监控不吃竞态）
    try:
        from paper_lock import paper_lock
    except ImportError:
        # [2026-11-28 苏摩111] paper_lock不存在→静默exit0
        import sys as _sys; _sys.exit(0)
    with paper_lock('paper_tp_monitor') as ok:
        if not ok:
            print('HEARTBEAT_OK (lock busy, skip)')
            return
        _main_locked()


def _main_locked():
    data = load_positions()
    positions = data.get('positions', [])

    if not positions:
        print('HEARTBEAT_OK')
        return

    now_ts = int(time.time())
    alerts = []

    for pos in list(positions):
        sym   = pos['symbol']
        side  = pos['side']
        price = get_price(sym)
        if not price:
            continue

        pnl = calc_pnl_pct(pos, price)
        open_ts = pos.get('open_ts', now_ts)
        hours_open = (now_ts - open_ts) / 3600

        # [修复 2026-11-10 苏摩111] 止损判断必须用价格轨迹（高/低），不能只用当前价
        # 24H低点<止损 = 止损已触发（即使当前价已反弹）
        low_24h  = data.get('low_24h',  price)   # 24H最低价（含插针）
        high_24h = data.get('high_24h', price)   # 24H最高价（含插针）
        # 1H低/高点（更精确）
        low_1h   = data.get('low_1h',   low_24h)
        high_1h  = data.get('high_1h',  high_24h)
        # 止损检查用 min(当前价, 1H低点) / max(当前价, 1H高点)
        price_low  = min(price, low_1h)
        price_high = max(price, high_1h)

        # 72H超时平仓
        if hours_open >= TIMEOUT_HOURS:
            close_position(pos, f'⏰72H超时平仓', price, data)
            continue

        # SL触达 [修复 2026-11-10 苏摩111] 用price_low/high而非当前价
        # 止损=价格路径问题：持仓期间任意低点<=SL即触发，不管当前价反弹到哪
        sl = pos.get('sl_price', 0)
        if sl:
            if side == 'LONG' and price_low <= sl:
                close_price = min(price, sl)  # 实际止损价=止损位（滑点保守估计）
                close_position(pos, f'🔴SL止损(低点${price_low:.4f}<=SL${sl:.4f})', close_price, data)
                continue
            elif side == 'SHORT' and price_high >= sl:
                close_price = max(price, sl)
                close_position(pos, f'🔴SL止损(高点${price_high:.4f}>=SL${sl:.4f})', close_price, data)
                continue

        # TP2触达（全平）
        tp2 = pos.get('tp2_price', 0)
        if tp2:
            if side == 'LONG' and price >= tp2:
                close_position(pos, '🎯TP2全平', price, data)
                continue
            elif side == 'SHORT' and price <= tp2:
                close_position(pos, '🎯TP2全平', price, data)
                continue

        # TP1触达（半仓平，推送提醒）
        tp1 = pos.get('tp1_price', 0)
        if tp1 and not pos.get('partial_tp1'):
            hit = (side == 'LONG' and price >= tp1) or (side == 'SHORT' and price <= tp1)
            if hit:
                pos['partial_tp1'] = True
                # 移动SL到保本
                pos['sl_price'] = round(pos['entry_price'], 2)
                msg = (f'✅ 纸面系统 TP1触达\n'
                       f'{sym} {side} @{price:.2f} PnL:{pnl:+.2f}%\n'
                       f'建议平仓50%，SL移至保本 {pos["entry_price"]:.2f}')
                push_alert(msg)
                log(f'TP1 {sym} {side} @{price:.2f} PnL={pnl:+.2f}%')

    save_positions(data)

    remaining = len(data.get('positions', []))
    if remaining == 0 and not alerts:
        print('HEARTBEAT_OK')
    else:
        log(f'监控完成，剩余持仓 {remaining} 个')


if __name__ == '__main__':
    main()