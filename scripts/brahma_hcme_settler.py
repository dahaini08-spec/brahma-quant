#!/usr/bin/env python3
"""
brahma_hcme_settler.py — HCME历史信号批量结算
[P1-HCME 2027-01-01 苏摩111]

方案: 对每条有direction(非NONE)的信号
  1. 用信号ts从fapi拉取4H K线
  2. 用信号后4根K线判断结果
     - 4H高点 > entry×1.02 → WIN(多)/LOSS(空)
     - 4H低点 < entry×0.98 → LOSS(多)/WIN(空)
     - 否则 → NEUTRAL
  3. entry = 信号ts对应的K线收盘价
"""
import json, time, requests, sys
from pathlib import Path

BASE   = Path(__file__).parent.parent
HCME   = BASE / 'data' / 'hcme_index.json'
LOG    = BASE / 'logs' / 'hcme_settler.log'

def _log(msg):
    ts = time.strftime('%H:%M UTC')
    line = f"[HCME {ts}] {msg}"
    print(line)
    with open(LOG, 'a') as f: f.write(line + '\n')

def _get_klines_at(sym: str, ts: float, limit: int = 5) -> list:
    """获取ts时刻之后的4H K线"""
    try:
        r = requests.get(
            'https://fapi.binance.com/fapi/v1/klines',
            params={'symbol': sym, 'interval': '4h',
                    'startTime': int(ts*1000), 'limit': limit},
            timeout=8
        )
        return r.json() if r.status_code == 200 else []
    except: return []

def settle_record(r: dict) -> dict:
    """结算单条记录"""
    direction = r.get('direction', '')
    sym = r.get('symbol', '')
    ts  = float(r.get('ts', 0) or 0)

    if direction in ('NONE', '', None) or not sym or not ts:
        r['outcome'] = 'INVALID'
        return r

    # 已结算跳过
    if r.get('outcome') not in ('UNKNOWN', '', None):
        return r

    klines = _get_klines_at(sym, ts, limit=6)
    if not klines or len(klines) < 2:
        r['outcome'] = 'NO_DATA'
        return r

    # entry = 第一根K线收盘价
    entry = float(klines[0][4])
    r['entry_price'] = entry

    # 目标: 4根K线内 (约16H)
    highs = [float(k[2]) for k in klines[1:5]]
    lows  = [float(k[3]) for k in klines[1:5]]
    max_h = max(highs) if highs else entry
    min_l = min(lows) if lows else entry

    tp_mult = 1.02; sl_mult = 0.98
    r['tp'] = round(entry * tp_mult, 2)
    r['sl'] = round(entry * sl_mult, 2)

    if direction == 'LONG':
        if max_h >= r['tp']:    r['outcome']='WIN';  r['pnl_pct']=2.0
        elif min_l <= r['sl']:  r['outcome']='LOSS'; r['pnl_pct']=-2.0
        else:                   r['outcome']='NEUTRAL'; r['pnl_pct']=(max_h-entry)/entry*100
    elif direction == 'SHORT':
        if min_l <= r['tp']:    r['outcome']='WIN';  r['pnl_pct']=2.0
        elif max_h >= r['sl']:  r['outcome']='LOSS'; r['pnl_pct']=-2.0
        else:                   r['outcome']='NEUTRAL'; r['pnl_pct']=(entry-min_l)/entry*100

    r['is_win']  = r.get('outcome') == 'WIN'
    r['is_loss'] = r.get('outcome') == 'LOSS'
    return r

def main():
    hcme = json.loads(HCME.read_text())
    _log(f"开始结算 总{len(hcme)}条")

    # 找需要结算的（有direction 非NONE 且UNKNOWN）
    to_settle = [r for r in hcme
                 if r.get('direction','') not in ('NONE','','')
                 and r.get('outcome','UNKNOWN') in ('UNKNOWN','')]

    _log(f"需结算: {len(to_settle)}条（有方向且UNKNOWN）")

    # 批量结算（限速避免API限频）
    done = 0
    for r in to_settle[:200]:  # 首次最多200条
        settle_record(r)
        done += 1
        if done % 20 == 0:
            _log(f"进度: {done}/{len(to_settle)}")
            time.sleep(0.5)  # 限速

    HCME.write_text(json.dumps(hcme, ensure_ascii=False, indent=2))

    wins   = sum(1 for r in hcme if r.get('outcome')=='WIN')
    losses = sum(1 for r in hcme if r.get('outcome')=='LOSS')
    total_valid = wins + losses
    wr = wins/total_valid*100 if total_valid > 0 else 0

    _log(f"结算完成: WIN={wins} LOSS={losses} WR={wr:.1f}% (n={total_valid})")
    print(f"\n{'='*40}")
    print(f"HCME结算结果: WR={wr:.1f}% (n={total_valid})")
    print(f"WIN={wins} LOSS={losses} NEUTRAL={sum(1 for r in hcme if r.get('outcome')=='NEUTRAL')}")

if __name__ == '__main__':
    main()
