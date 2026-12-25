#!/usr/bin/env python3
"""ws_trigger.py — 实时价格穿越监控 + 即时推送
[梵天设计院 P0根治 2026-12-25 苏摩111]

解决根因: EQL被扫=$48,145，系统静默7min未通知
本脚本: WebSocket订阅实时价格 → 价格穿越关键位 → 立即推送

监控的关键价位（从SSOT读取）:
  EQL  - 等价低点（被扫=触发A候选，最高优先级）
  OB4H - 4H Bull OB支撑区（触发C候选）
  GEX ZF - Gamma翻转位（做市商方向改变）
  liq_up - 上方止损墙（轧空完成信号）

运行模式:
  守护进程（持续运行，crontab @reboot启动）
  心跳检查：每60s验证连接活跃
  断线重连：指数退避，最大60s
"""
import json, time, threading, subprocess, sys, signal
from pathlib import Path
import urllib.request
import urllib.error

try:
    import websocket  # websocket-client
    HAS_WS = True
except ImportError:
    HAS_WS = False

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
LOG  = BASE / "logs" / "ws_trigger.log"
LOG.parent.mkdir(exist_ok=True)

PUSH_CMD = ['openclaw', 'message', 'send', '-t', '73295708', '--channel', 'jarvis', '-m']

# ── 状态文件 ─────────────────────────────────────────────
STATE_FILE = DATA / "ws_trigger_state.json"


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    except Exception:
        return {}


def _save_state(s: dict):
    try:
        STATE_FILE.write_text(json.dumps(s))
    except Exception:
        pass


def _log(msg: str):
    ts = time.strftime('%H:%M:%S')
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        with open(LOG, 'a') as f:
            f.write(line + '\n')
    except Exception:
        pass


def _push(msg: str) -> bool:
    try:
        r = subprocess.run(PUSH_CMD + [msg], capture_output=True, text=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def _fetch(url: str):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception:
        return {}


# ── 关键价位加载 ─────────────────────────────────────────
def load_watchlist() -> dict:
    """从SSOT读取所有需要监控的关键价位"""
    watchlist = {}
    sys.path.insert(0, str(BASE / "scripts"))
    try:
        from brahma_vip_ssot import read_ssot
        for sym in ['BTC', 'ETH']:
            s = read_ssot(sym)
            px = float(s.get('price', 0) or 0)
            fmt = ',.0f' if sym == 'BTC' else ',.2f'
            levels = {}

            eql = float(s.get('eql_lo', 0) or 0)
            if eql > 0:
                levels['EQL'] = {
                    'price': eql, 'dir': 'down',
                    'label': f'EQL${eql:{fmt}}被扫 触发A候选',
                    'priority': 'P0'
                }

            ob_lo = float(s.get('ob_4h_bull_lo', 0) or 0)
            if ob_lo > 0 and ob_lo < px:
                levels['OB4H'] = {
                    'price': ob_lo, 'dir': 'down',
                    'label': f'4H Bull OB${ob_lo:{fmt}}触及 触发C候选',
                    'priority': 'P1'
                }

            gex_zf = float(s.get('gex_zero_flip', 0) or s.get('zero_flip', 0) or 0)
            if gex_zf > 0:
                levels[f'GEX_ZF_up'] = {
                    'price': gex_zf, 'dir': 'up',
                    'label': f'GEX ZF${gex_zf:{fmt}}突破 做市商翻正Gamma',
                    'priority': 'P1'
                }
                levels[f'GEX_ZF_dn'] = {
                    'price': gex_zf, 'dir': 'down',
                    'label': f'GEX ZF${gex_zf:{fmt}}跌破 做市商翻负Gamma',
                    'priority': 'P1'
                }

            liq_up = float(s.get('liq_nearest_up', 0) or 0)
            if liq_up > px * 1.005:
                levels['LIQ_UP'] = {
                    'price': liq_up, 'dir': 'up',
                    'label': f'止损墙${liq_up:{fmt}}突破 轧空完成',
                    'priority': 'P1'
                }

            watchlist[sym] = {
                'levels': levels,
                'last_px': px,
                'fmt': fmt
            }
            _log(f"[watchlist] {sym} ${px:{fmt}} 监控{len(levels)}个价位: {list(levels.keys())}")
    except Exception as e:
        _log(f"[watchlist] 加载失败: {e}")
    return watchlist


# ── 价格穿越检测 ─────────────────────────────────────────
def check_cross(sym: str, prev_px: float, curr_px: float,
                levels: dict, state: dict, fmt: str) -> list:
    """检测价格是否穿越关键位，返回触发的alert列表"""
    alerts = []
    now = time.time()

    for key, lv in levels.items():
        price = lv['price']
        direction = lv['dir']
        cooldown_key = f"{sym}_{key}_last"
        last_alert = float(state.get(cooldown_key, 0) or 0)

        # 冷却期: P0=5min, P1=15min
        cooldown = 300 if lv['priority'] == 'P0' else 900
        if now - last_alert < cooldown:
            continue

        triggered = False
        if direction == 'down' and prev_px > price >= curr_px:
            triggered = True
        elif direction == 'up' and prev_px < price <= curr_px:
            triggered = True

        if triggered:
            alerts.append({
                'sym': sym, 'key': key,
                'price': curr_px, 'level': price,
                'label': lv['label'],
                'priority': lv['priority'],
                'cooldown_key': cooldown_key,
            })
            _log(f"⚡ {sym} 穿越触发! {lv['label']} prev=${prev_px:{fmt}} curr=${curr_px:{fmt}}")

    return alerts


def push_alert(alert: dict, state: dict):
    """推送穿越预警"""
    sym = alert['sym']; px = alert['price']
    fmt = ',.0f' if sym == 'BTC' else ',.2f'
    icon = '🚨' if alert['priority'] == 'P0' else '⚡'
    msg = (
        f"{icon} 梵天穿越预警 | {sym} ${px:{fmt}}\n"
        f"{alert['label']}\n"
        f"= 关键价位被触及，确认后考虑入场\n"
        f"确认条件: 15M阳包 + Taker反弹>1.1\n"
        f"🌿 姓赵不宣 | 不是建议"
    )
    ok = _push(msg)
    if ok:
        state[alert['cooldown_key']] = time.time()
        _save_state(state)
        _log(f"[push] {sym} {alert['key']} 推送✅")
    else:
        _log(f"[push] {sym} {alert['key']} 推送❌")


# ── 轮询模式（WebSocket不可用时的降级方案）──────────────
def run_polling(interval: float = 10.0):
    """每10s轮询价格，检测穿越"""
    _log("[ws_trigger] 启动轮询模式 (10s间隔)")
    watchlist = load_watchlist()
    state = _load_state()
    reload_interval = 300  # 每5min重新加载SSOT关键价位
    last_reload = time.time()

    while True:
        try:
            # 定期重新加载关键价位（SSOT会更新）
            if time.time() - last_reload > reload_interval:
                watchlist = load_watchlist()
                last_reload = time.time()

            for sym in ['BTC', 'ETH']:
                ticker = sym + 'USDT'
                r = _fetch(f"https://fapi.binance.com/fapi/v1/ticker/price?symbol={ticker}")
                curr_px = float(r.get('price', 0) or 0)
                if curr_px <= 0:
                    continue

                wl = watchlist.get(sym, {})
                prev_px = float(wl.get('last_px', curr_px) or curr_px)
                levels  = wl.get('levels', {})
                fmt     = wl.get('fmt', ',.0f')

                alerts = check_cross(sym, prev_px, curr_px, levels, state, fmt)
                for alert in alerts:
                    push_alert(alert, state)
                    # 写price_alert到SSOT供robot.py读取
                    ssot_path = DATA / f"brahma_ssot_{sym.lower()}.json"
                    if ssot_path.exists():
                        try:
                            ssot = json.loads(ssot_path.read_text())
                            ssot['price_alert'] = alert['label']
                            ssot['price_alert_ts'] = time.time()
                            ssot_path.write_text(json.dumps(ssot, ensure_ascii=False))
                        except Exception:
                            pass

                watchlist[sym]['last_px'] = curr_px

            time.sleep(interval)

        except KeyboardInterrupt:
            _log("[ws_trigger] 收到停止信号，退出")
            break
        except Exception as e:
            _log(f"[ws_trigger] 轮询异常: {e}")
            time.sleep(5)


# ── WebSocket模式 ────────────────────────────────────────
def run_websocket():
    """WebSocket实时订阅（零延迟）"""
    if not HAS_WS:
        _log("[ws_trigger] websocket-client未安装，降级轮询")
        run_polling()
        return

    _log("[ws_trigger] 启动WebSocket模式")
    watchlist = load_watchlist()
    state = _load_state()

    streams = "btcusdt@aggTrade/ethusdt@aggTrade"
    url = f"wss://fstream.binance.com/stream?streams={streams}"

    def on_message(ws_app, message):
        try:
            data = json.loads(message)
            stream = data.get('stream', '')
            trade = data.get('data', {})
            sym = 'BTC' if 'btcusdt' in stream else 'ETH'
            curr_px = float(trade.get('p', 0) or 0)
            if curr_px <= 0: return
            wl = watchlist.get(sym, {})
            prev_px = float(wl.get('last_px', curr_px) or curr_px)
            levels  = wl.get('levels', {})
            fmt     = wl.get('fmt', ',.0f')
            alerts  = check_cross(sym, prev_px, curr_px, levels, state, fmt)
            for alert in alerts:
                push_alert(alert, state)
            watchlist[sym]['last_px'] = curr_px
        except Exception as e:
            _log(f"[ws] on_message err: {e}")

    def on_error(ws_app, error):
        _log(f"[ws] error: {error}")

    def on_close(ws_app, code, msg):
        _log(f"[ws] closed: {code} {msg}")

    def on_open(ws_app):
        _log("[ws] 连接成功 BTC/ETH实时监控启动")

    retry = 1
    while True:
        try:
            ws_app = websocket.WebSocketApp(
                url, on_message=on_message,
                on_error=on_error, on_close=on_close, on_open=on_open
            )
            ws_app.run_forever(ping_interval=30, ping_timeout=10)
        except Exception as e:
            _log(f"[ws] 异常: {e}")
        _log(f"[ws] {retry*5}s后重连...")
        time.sleep(min(retry * 5, 60))
        retry += 1
        # 重连时重新加载关键价位
        watchlist = load_watchlist()


# ── 入口 ─────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['ws', 'poll', 'once'], default='poll')
    parser.add_argument('--interval', type=float, default=10.0)
    args = parser.parse_args()

    if args.mode == 'once':
        # 单次检测（crontab模式）
        _log("[ws_trigger] 单次检测模式")
        watchlist = load_watchlist()
        state = _load_state()
        for sym in ['BTC', 'ETH']:
            ticker = sym + 'USDT'
            r = _fetch(f"https://fapi.binance.com/fapi/v1/ticker/price?symbol={ticker}")
            curr_px = float(r.get('price', 0) or 0)
            if curr_px <= 0: continue
            wl = watchlist.get(sym, {})
            prev_px = float(wl.get('last_px', curr_px))
            levels = wl.get('levels', {}); fmt = wl.get('fmt', ',.0f')
            alerts = check_cross(sym, prev_px, curr_px, levels, state, fmt)
            for alert in alerts:
                push_alert(alert, state)
            state[f'{sym}_last_px'] = curr_px
            watchlist[sym]['last_px'] = curr_px
        # 保存最新价格供下次比较
        for sym in ['BTC', 'ETH']:
            wl = watchlist.get(sym, {})
            state[f'{sym}_last_px'] = wl.get('last_px', 0)
        _save_state(state)
    elif args.mode == 'ws':
        run_websocket()
    else:
        run_polling(args.interval)
