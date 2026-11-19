#!/usr/bin/env python3
"""
铁律实时监控 [2026-11-10 苏摩111]
每15分钟运行，检测4条铁律状态变化，触发推送Jarvis
"""
import json, urllib.request, ssl, sys, os, time
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'brahma_brain'))

ctx = ssl.create_default_context()
def fetch(u):
    return json.loads(urllib.request.urlopen(u, context=ctx, timeout=8).read())

STATE_FILE = BASE / 'data' / 'iron_rule_state.json'

def get_iron_rules(sym):
    """拉取铁律实时状态"""
    try:
        oi   = fetch(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}USDT&period=1h&limit=4')
        tk   = fetch(f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={sym}USDT&period=1h&limit=1')
        lp   = fetch(f'https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={sym}USDT&period=1h&limit=1')
        lg   = fetch(f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=1')
        px_d = fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')
        px   = float(px_d['price'])
        oi1h = round((float(oi[-1]['sumOpenInterest'])-float(oi[-2]['sumOpenInterest']))/float(oi[-2]['sumOpenInterest'])*100,3)
        oi4h = round((float(oi[-1]['sumOpenInterest'])-float(oi[-4]['sumOpenInterest']))/float(oi[-4]['sumOpenInterest'])*100,3)
        t1h  = round(float(tk[-1]['buySellRatio']), 3)
        div  = round(float(lp[-1]['longAccount'])*100 - float(lg[-1]['longAccount'])*100, 1)
        # 清算池：从heatmap读
        liq_file = BASE / 'data' / f'liq_heatmap_{sym.lower()}usdt.json'
        pool_breached = False
        if liq_file.exists():
            liq = json.loads(liq_file.read_text())
            pools = sorted([float(w['price']) for w in liq.get('buy_walls',[]) if float(w['price']) < px], reverse=True)
            walls = sorted([float(w['price']) for w in liq.get('sell_walls',[]) if float(w['price']) > px])
            liq_wall = walls[0] if walls else 0
            pool_breached = True  # 若无pool在下方则已穿
        r1 = oi1h < -0.05 and oi4h < -0.05
        r2 = pool_breached
        r3 = t1h > 1.1
        r4 = div < -8.0
        n  = sum([r1, r2, r3, r4])
        return dict(px=px, oi1h=oi1h, oi4h=oi4h, t1h=t1h, div=div,
                    r1=r1, r2=r2, r3=r3, r4=r4, n=n, ts=time.time())
    except Exception as e:
        return None

def push_alert(msg):
    """推送到Jarvis"""
    try:
        sys.path.insert(0, str(BASE / 'scripts'))
        from push_hub import push_jarvis
        push_jarvis(msg, priority='P1')
    except Exception as _pe:
        # fallback: openclaw CLI
        safe = msg[:300].replace('"', "'")
        os.system(f'openclaw message send --channel jarvis --target 73295708:thread:01a1f316-6c4a-7df5-9074-149a328b0613 --message "{safe}"')

def main():
    now = time.strftime('%H:%M UTC')
    # 加载上次状态
    prev = {}
    if STATE_FILE.exists():
        try: prev = json.loads(STATE_FILE.read_text())
        except: pass

    alerts = []
    cur = {}
    for sym in ['BTC', 'ETH']:
        d = get_iron_rules(sym)
        if not d:
            continue
        cur[sym] = d
        p = prev.get(sym, {})
        prev_n = p.get('n', 0)
        # 铁律数量变化 → 推送
        if d['n'] != prev_n:
            sig = '🟢ENTER' if d['n'] >= 2 else ('🟡WATCH' if d['n'] >= 1 else '⚪WAIT')
            change = f"+{d['n']-prev_n}" if d['n']>prev_n else str(d['n']-prev_n)
            alerts.append(f"⚡{sym} 铁律{prev_n}→{d['n']}/4 {sig} ({change})")
            # 铁律详情
            if not p.get('r3') and d['r3']:
                alerts.append(f"  ✅ 铁律3触发: Taker1H={d['t1h']} > 1.1")
            if not p.get('r4') and d['r4']:
                alerts.append(f"  ✅ 铁律4触发: 大户分歧={d['div']:+.1f}pt < -8pt")
            if not p.get('r1') and d['r1']:
                alerts.append(f"  ✅ 铁律1触发: OI去杠杆 1H={d['oi1h']:+.3f}%")
        # ENTER级别直接推
        if d['n'] >= 2:
            px_s = f"${d['px']:,.0f}" if sym=='BTC' else f"${d['px']:,.2f}"
            alerts.append(f"🚨 {sym} {px_s} 铁律{d['n']}/4 ENTER — 梵天预判系统")

    if alerts:
        msg = f"梵天铁律监控 | {now}\n" + "\n".join(alerts)
        print(msg)
        push_alert(msg)
    else:
        print(f"[铁律监控] {now} BTC铁律{cur.get('BTC',{}).get('n',0)}/4  ETH铁律{cur.get('ETH',{}).get('n',0)}/4  无变化")

    STATE_FILE.write_text(json.dumps(cur, indent=2))

if __name__ == '__main__':
    main()
