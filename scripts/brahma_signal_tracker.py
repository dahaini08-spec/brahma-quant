"""
brahma_signal_tracker.py — 信号正答率实时监控
[梵天300-P2 正答率监控 2026-12-13 苏摩111]

机构标准(Balyasny): 实时追踪AI误差率
梵天现状: wins=0 losses=0 无任何记录
本模块: 建立信号→验证→记录完整闭环

逻辑:
  1. 记录每次推送信号(方向+entry+SL+TP)
  2. 每小时检查: 价格是否触发entry/SL/TP
  3. 自动更新wins/losses/WR
  4. 写入forecast_state供后续优化

接入位置: brahma_publisher.py推送成功后调用
"""
import json, urllib.request, time
from pathlib import Path

BASE = Path(__file__).parent.parent
FAPI = 'https://fapi.binance.com'

def _fetch(u):
    return json.loads(urllib.request.urlopen(u, timeout=5).read())

def _load_tracker() -> dict:
    p = BASE / 'data' / 'brahma_signal_tracker.json'
    if p.exists():
        try: return json.loads(p.read_text())
        except: pass
    return {'BTC': {'signals': [], 'wins': 0, 'losses': 0, 'pending': 0},
            'ETH': {'signals': [], 'wins': 0, 'losses': 0, 'pending': 0}}

def _save_tracker(data: dict):
    p = BASE / 'data' / 'brahma_signal_tracker.json'
    p.write_text(json.dumps(data, indent=2))

def record_signal(sym: str, signal_dir: str, entry_hi: float, entry_lo: float,
                  sl: float, tp1: float, ev_pct: float):
    """推送时记录信号（由publisher调用）"""
    tracker = _load_tracker()
    sym_data = tracker.setdefault(sym, {'signals': [], 'wins': 0, 'losses': 0, 'pending': 0})

    signal = {
        'ts': int(time.time()),
        'dir': signal_dir,
        'entry_hi': entry_hi,
        'entry_lo': entry_lo,
        'sl': sl,
        'tp1': tp1,
        'ev_pct': ev_pct,
        'status': 'pending',   # pending/win/loss/expired
        'triggered': False,
        'trigger_px': 0.0,
        'result_px': 0.0,
    }
    sym_data['signals'].append(signal)
    sym_data['pending'] = sum(1 for s in sym_data['signals'] if s['status'] == 'pending')

    # 只保留最近100条
    if len(sym_data['signals']) > 100:
        sym_data['signals'] = sym_data['signals'][-100:]

    _save_tracker(tracker)
    print(f'[tracker] {sym} 记录信号: {signal_dir} entry={entry_lo}~{entry_hi} sl={sl} tp1={tp1}')

def check_pending_signals():
    """检查所有pending信号的结果（每小时调用）"""
    tracker = _load_tracker()
    now = time.time()
    updated = 0

    for sym in ['BTC', 'ETH']:
        sym_data = tracker.get(sym, {})
        signals = sym_data.get('signals', [])

        try:
            px = float(_fetch(f'{FAPI}/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
        except:
            continue

        # 获取24H高低价
        try:
            ticker = _fetch(f'{FAPI}/fapi/v1/ticker/24hr?symbol={sym}USDT')
            px_high = float(ticker['highPrice'])
            px_low  = float(ticker['lowPrice'])
        except:
            px_high = px * 1.05
            px_low  = px * 0.95

        for sig in signals:
            if sig['status'] != 'pending':
                continue

            age_h = (now - sig['ts']) / 3600
            dir_ = sig['dir']
            entry_hi = float(sig['entry_hi'])
            entry_lo = float(sig['entry_lo'])
            sl = float(sig['sl'])
            tp1 = float(sig['tp1'])

            # 超过48H未触发 = 过期
            if age_h > 48:
                sig['status'] = 'expired'
                updated += 1
                continue

            # 检查是否触发entry（价格穿越entry区间）
            entry_triggered = (dir_ == 'LONG' and px_low <= entry_hi) or \
                              (dir_ == 'SHORT' and px_high >= entry_lo)

            if not sig['triggered'] and entry_triggered:
                sig['triggered'] = True
                sig['trigger_px'] = entry_hi if dir_ == 'LONG' else entry_lo
                updated += 1

            if sig['triggered']:
                # 检查结果
                if dir_ == 'LONG':
                    if px_low <= sl:
                        sig['status'] = 'loss'
                        sig['result_px'] = sl
                        sym_data['losses'] = sym_data.get('losses', 0) + 1
                        updated += 1
                    elif px_high >= tp1:
                        sig['status'] = 'win'
                        sig['result_px'] = tp1
                        sym_data['wins'] = sym_data.get('wins', 0) + 1
                        updated += 1
                elif dir_ == 'SHORT':
                    if px_high >= sl:
                        sig['status'] = 'loss'
                        sym_data['losses'] = sym_data.get('losses', 0) + 1
                        updated += 1
                    elif px_low <= tp1:
                        sig['status'] = 'win'
                        sym_data['wins'] = sym_data.get('wins', 0) + 1
                        updated += 1

        # 更新统计
        wins = sym_data.get('wins', 0)
        losses = sym_data.get('losses', 0)
        total = wins + losses
        wr = round(wins / total * 100, 1) if total > 0 else 0
        pending = sum(1 for s in signals if s['status'] == 'pending')
        sym_data['pending'] = pending
        sym_data['wr'] = wr
        sym_data['total'] = total

        print(f'[tracker] {sym}: wins={wins} losses={losses} WR={wr}% pending={pending} px=${px:,.2f}')

    if updated > 0:
        _save_tracker(tracker)
        print(f'[tracker] ✅ 更新{updated}条信号状态')

    return tracker

def get_summary() -> dict:
    """获取正答率摘要"""
    tracker = _load_tracker()
    summary = {}
    for sym in ['BTC', 'ETH']:
        d = tracker.get(sym, {})
        wins = d.get('wins', 0)
        losses = d.get('losses', 0)
        total = wins + losses
        summary[sym] = {
            'wins': wins, 'losses': losses,
            'wr': round(wins/total*100, 1) if total > 0 else 0,
            'total': total,
            'pending': d.get('pending', 0),
        }
    return summary

if __name__ == '__main__':
    check_pending_signals()
    s = get_summary()
    for sym, d in s.items():
        print(f'{sym}: WR={d["wr"]}% wins={d["wins"]} losses={d["losses"]} n={d["total"]} pending={d["pending"]}')
