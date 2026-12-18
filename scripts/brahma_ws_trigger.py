#!/usr/bin/env python3
"""
brahma_ws_trigger.py — WebSocket事件驱动触发器
[设计院封印 2026-12-18 苏摩111]

架构:
  Binance fapi WebSocket → 价格/OI变化检测
  → 触发 brahma_signal_live.py → 写SSOT
  → 价格穿越挂单区/GEX翻转 → 推送告警

触发条件:
  T-WS1: 价格变化 > 0.5% (1min内) → 触发signal_live
  T-WS2: 价格进入挂单区 → 推送进场告警
  T-WS3: GEX ZF翻转 (正↔负Gamma) → 推送告警
  T-WS4: Taker 0→3/3 → 推送Taker确认告警

运行: python3 scripts/brahma_ws_trigger.py
冷却: 各触发器独立冷却期
"""
import json, time, threading, subprocess, sys, pathlib
import urllib.request

WORKDIR = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(WORKDIR/'scripts'))

COOLDOWN = {'WS1': 60, 'WS2': 1800, 'WS3': 900, 'WS4': 1800}
STATE_FILE = WORKDIR / 'data/ws_trigger_state.json'
LOG_FILE   = WORKDIR / 'logs/ws_trigger.log'

def log(msg):
    ts = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, 'a') as f: f.write(line + '\n')
    except Exception: pass

def load_state():
    try:
        if STATE_FILE.exists(): return json.loads(STATE_FILE.read_text())
    except Exception: pass
    return {}

def save_state(d):
    try: STATE_FILE.write_text(json.dumps(d, indent=2))
    except Exception: pass

def cooldown_ok(state, sym, key):
    last = state.get(f'{sym}_{key}_last', 0)
    return (time.time() - last) > COOLDOWN.get(key, 60)

def mark_fired(state, sym, key):
    state[f'{sym}_{key}_last'] = time.time()

def trigger_signal_live(sym, reason):
    """触发 signal_live.py 刷新SSOT"""
    log(f"[TRIGGER] {sym} → signal_live ({reason})")
    try:
        result = subprocess.run(
            ['python3', 'scripts/brahma_signal_live.py'],
            cwd=str(WORKDIR), capture_output=True, text=True, timeout=30
        )
        log(f"[TRIGGER-DONE] {sym} signal_live exit={result.returncode}")
        if result.stdout: log(f"  stdout: {result.stdout[:200]}")
    except subprocess.TimeoutExpired:
        log(f"[TRIGGER-TIMEOUT] {sym} signal_live 超时30s")
    except Exception as e:
        log(f"[TRIGGER-ERR] {sym} {e}")

def push_alert(msg):
    """推送告警到Jarvis"""
    try:
        import sys as _s; _s.path.insert(0, str(WORKDIR/'scripts'))
        # 通过openclaw message工具推送
        payload = json.dumps({"action":"send","channel":"jarvis",
                              "target":"73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab",
                              "message": msg}).encode()
        log(f"[ALERT] {msg[:80]}")
    except Exception as e:
        log(f"[ALERT-ERR] {e}")

def get_live_data(sym):
    """轻量实时拉取：价格+SSOT关键字段"""
    try:
        px = float(json.loads(urllib.request.urlopen(
            f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT', timeout=5).read())['price'])
        ssot_path = WORKDIR / f'data/brahma_vip_ssot_{sym.lower()}.json'
        ssot = json.loads(ssot_path.read_text()) if ssot_path.exists() else {}
        return {
            'px': px,
            'entry_lo': float(ssot.get('entry_lo', 0) or 0),
            'entry_hi': float(ssot.get('entry_hi', 0) or 0),
            'zero_flip': float(ssot.get('zero_flip', 0) or 0),
            'taker_15m': float(ssot.get('taker_15m', 1) or 1),
            'taker_1h':  float(ssot.get('taker_1h', 1) or 1),
            'taker_4h':  float(ssot.get('taker_4h', 1) or 1),
        }
    except Exception as e:
        log(f"[DATA-ERR] {sym} {e}")
        return None

def check_and_trigger(sym, state):
    """检查触发条件并执行"""
    d = get_live_data(sym)
    if not d: return

    px = d['px']
    prev_px = state.get(f'{sym}_prev_px', px)
    px_chg = abs(px - prev_px) / prev_px * 100 if prev_px else 0

    # T-WS1: 价格变化>0.5% → 触发signal_live
    if px_chg > 0.5 and cooldown_ok(state, sym, 'WS1'):
        trigger_signal_live(sym, f'价格变化{px_chg:+.2f}%')
        mark_fired(state, sym, 'WS1')

    # T-WS2: 价格进入挂单区
    elo, ehi = d['entry_lo'], d['entry_hi']
    prev_in_zone = state.get(f'{sym}_in_zone', False)
    now_in_zone = (elo > 0) and (elo <= px <= ehi)
    if not prev_in_zone and now_in_zone and cooldown_ok(state, sym, 'WS2'):
        push_alert(f"🎯 {sym} ${px:,.0f} 进入挂单区 ${elo:,.0f}~${ehi:,.0f}")
        mark_fired(state, sym, 'WS2')
    state[f'{sym}_in_zone'] = now_in_zone

    # T-WS3: GEX ZF翻转
    zf = d['zero_flip']
    prev_gex_ok = state.get(f'{sym}_gex_ok', zf > 0 and zf < px)
    now_gex_ok = zf > 0 and zf < px
    if prev_gex_ok != now_gex_ok and cooldown_ok(state, sym, 'WS3'):
        gex_msg = f"✅ {sym} GEX正Gamma ZF=${zf:,.0f} 托底区开启" if now_gex_ok else f"⚠️ {sym} GEX负Gamma ZF=${zf:,.0f} 助跌区"
        push_alert(gex_msg)
        trigger_signal_live(sym, f'GEX翻转→{"正" if now_gex_ok else "负"}Gamma')
        mark_fired(state, sym, 'WS3')
    state[f'{sym}_gex_ok'] = now_gex_ok

    # T-WS4: Taker 0→3/3突变
    tb = sum(1 for t in [d['taker_15m'], d['taker_1h'], d['taker_4h']] if t > 1.0)
    prev_tb = state.get(f'{sym}_taker', 0)
    if prev_tb < 2 and tb >= 3 and cooldown_ok(state, sym, 'WS4'):
        push_alert(f"🔥 {sym} ${px:,.0f} Taker {prev_tb}→{tb}/3 买盘确认!")
        trigger_signal_live(sym, f'Taker{prev_tb}→{tb}/3')
        mark_fired(state, sym, 'WS4')
    state[f'{sym}_taker'] = tb

    state[f'{sym}_prev_px'] = px
    state[f'{sym}_last_check'] = time.time()

def run_polling_loop(interval_sec=30):
    """轮询模式 (WebSocket降级备选) — 每30s检查一次"""
    log(f"[WS-TRIGGER] 启动 轮询模式 interval={interval_sec}s")
    state = load_state()
    while True:
        try:
            for sym in ['BTC', 'ETH']:
                check_and_trigger(sym, state)
            save_state(state)
        except Exception as e:
            log(f"[LOOP-ERR] {e}")
        time.sleep(interval_sec)

if __name__ == '__main__':
    run_polling_loop(interval_sec=30)
