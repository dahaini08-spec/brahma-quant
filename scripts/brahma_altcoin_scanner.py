#!/usr/bin/env python3
"""
brahma_altcoin_scanner.py
多标的山寨币异动扫描 [P2-Alt 2026-12-04 苏摩111]
标的：SOL BNB XRP DOGE
触发：RSI超买/超卖 | FR极值 | OI异动 | 量能突破
"""
import sys, os, json, time, urllib.request
from pathlib import Path

WORKDIR = Path('/root/.openclaw/workspace/trading-system')
STATE_FILE = WORKDIR / 'data/altcoin_alert_state.json'
SYMBOLS = ['SOL', 'BNB', 'XRP', 'DOGE']
COOLDOWN_H = 1  # 每标的冷却1H

def fetch(url, timeout=6):
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())

def load_state():
    if STATE_FILE.exists():
        try: return json.loads(STATE_FILE.read_text())
        except: pass
    return {}

def save_state(s):
    STATE_FILE.write_text(json.dumps(s))

def get_rsi(symbol, interval='1h', period=14, limit=50):
    """计算RSI"""
    try:
        klines = fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={symbol}USDT&interval={interval}&limit={limit}')
        closes = [float(k[4]) for k in klines]
        gains, losses = [], []
        for i in range(1, len(closes)):
            d = closes[i] - closes[i-1]
            gains.append(max(d,0)); losses.append(max(-d,0))
        avg_g = sum(gains[-period:])/period
        avg_l = sum(losses[-period:])/period
        if avg_l == 0: return 100.0
        rs = avg_g/avg_l
        return round(100 - 100/(1+rs), 2)
    except: return None

def scan_symbol(sym, alert_state):
    now = time.time()
    last_alert = alert_state.get(sym, 0)
    if now - last_alert < COOLDOWN_H * 3600:
        return None  # 冷却中

    try:
        # 价格
        px = float(fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')['price'])
        # RSI 1H
        rsi = get_rsi(sym)
        # 资金费率
        fr_data = fetch(f'https://fapi.binance.com/fapi/v1/fundingRate?symbol={sym}USDT&limit=1')
        fr = float(fr_data[0]['fundingRate']) if fr_data else 0
        # OI变化
        oi_hist = fetch(f'https://fapi.binance.com/futures/data/openInterestHist?symbol={sym}USDT&period=1h&limit=2')
        oi_chg = 0
        if len(oi_hist) >= 2:
            oi_new = float(oi_hist[-1]['sumOpenInterest'])
            oi_old = float(oi_hist[-2]['sumOpenInterest'])
            oi_chg = (oi_new-oi_old)/oi_old*100 if oi_old else 0
        # 成交量比
        klines = fetch(f'https://fapi.binance.com/fapi/v1/klines?symbol={sym}USDT&interval=1h&limit=25')
        vols = [float(k[5]) for k in klines]
        vol_ratio = vols[-1] / (sum(vols[:-1])/len(vols[:-1])) if vols else 0

        # 触发条件
        triggers = []
        if rsi and rsi < 20: triggers.append(f'RSI1H={rsi}🔴极度超卖')
        if rsi and rsi > 80: triggers.append(f'RSI1H={rsi}🟢极度超买')
        if fr > 0.0008: triggers.append(f'FR={fr*100:.4f}%🔴极高(多头付费→看空)')
        if fr < -0.0008: triggers.append(f'FR={fr*100:.4f}%🟢极低(空头付费→看多)')
        if abs(oi_chg) > 3.0: triggers.append(f'OI1H={oi_chg:+.2f}%{"🔴" if oi_chg<0 else "🟢"}异动')
        if vol_ratio > 1.5: triggers.append(f'成交量{vol_ratio:.1f}x均量🔴量能突破')

        if not triggers:
            return None

        return {
            'sym': sym, 'px': px, 'rsi': rsi,
            'fr': fr, 'oi_chg': oi_chg, 'vol_ratio': vol_ratio,
            'triggers': triggers
        }
    except Exception as e:
        print(f'[scanner] {sym} error: {e}')
        return None

def push_alert(hits):
    """推送到JARVIS线程"""
    if not hits: return
    lines = ['🔍 梵天山寨异动扫描', f'{time.strftime("%H:%M UTC", time.gmtime())}', '━━━━━━━━━━━━━━━']
    for h in hits:
        sym, px = h['sym'], h['px']
        lines.append(f'\n📌 {sym}/USDT ${px:,.4f}')
        lines.append(f'   RSI1H={h["rsi"]} | FR={h["fr"]*100:.4f}% | OI1H={h["oi_chg"]:+.2f}% | Vol={h["vol_ratio"]:.1f}x')
        for t in h['triggers']:
            lines.append(f'   ⚡ {t}')
    lines.append('\n→ 苏摩自主判断入场，梵天仅提供信号')
    msg = '\n'.join(lines)

    # 通过openclaw发送 [Fix-P0 2026-12-08 苏摩111] --to→-t --target + thread-id分开
    import subprocess
    cmd = ['openclaw', 'message', 'send',
           '--channel', 'jarvis',
           '-t', '73295708',
           '--thread-id', '01a1ed80-5524-7065-b797-de90aba136ab',
           '--message', msg]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        print(f'[scanner] 推送成功: {len(hits)}个标的')
    else:
        print(f'[scanner] 推送失败: {result.stderr.strip()}')

if __name__ == '__main__':
    alert_state = load_state()
    hits = []
    now = time.time()
    for sym in SYMBOLS:
        result = scan_symbol(sym, alert_state)
        if result:
            hits.append(result)
            alert_state[sym] = now
            print(f'[scanner] {sym} 触发: {result["triggers"]}')
        else:
            print(f'[scanner] {sym} 无异动')
    if hits:
        push_alert(hits)
        save_state(alert_state)
    else:
        print('[scanner] 全标的无异动')
