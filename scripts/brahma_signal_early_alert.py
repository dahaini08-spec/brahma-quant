#!/usr/bin/env python3

# ═══════════════════════════════════════════════════════
# [DECOMMISSIONED 2026-12-01 苏摩111 V5唯一路径清理]
# 此脚本已停用 - 所有推送统一走梵天V5主链
# ═══════════════════════════════════════════════════════
import sys as _dc_sys
if __name__ == '__main__' or True:
    _dc_caller = _dc_sys.argv[0] if _dc_sys.argv else ''
    import os as _dc_os
    _is_cron = not _dc_os.isatty(0) if hasattr(_dc_os,'isatty') else True
    if _is_cron:
        print('[DECOMMISSIONED] 此脚本已停用，梵天V5唯一路径生效，退出')
        _dc_sys.exit(0)

"""
brahma_signal_early_alert.py — 梵天先行信号层
[封印 2026-10-19 苏摩111]

核心理念：预判型系统，而非描述型系统
  描述型：看到大跌 → 说"跌了"
  预判型：在大跌前 → 检测到"CVD背离+Session切换+OI加速"共振 → 发出预警

触发逻辑（三维共振）：
  单维度不触发，两维度警告，三维度立即推送

监控的先行指标：
  A. BB squeeze + 方向信号（布林带极度收窄后必有爆发）
  B. CVD背离（价格上涨但CVD下降 = 主力在出货）
  C. LSR加速（散户极度偏多 = 猎杀池已满）
  D. OI速率（短时间内OI急变 = 主力建仓方向确认）
  E. Session切换（欧洲盘/美国盘开盘 = 流动性注入时刻）
  F. 清算池距离（价格距清算池<1% = 穿越在即）
"""
import sys, json, time, urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'brahma_brain'))
sys.path.insert(0, str(BASE / 'scripts'))

ALERT_STATE_FILE = BASE / 'data' / 'early_alert_state.json'


def fetch(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=6) as r:
            return json.loads(r.read())
    except Exception:
        return {}


def get_signal_snapshot(sym: str) -> dict:
    """拉取先行信号所需的多维快照"""
    s = sym.upper() + 'USDT'
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {
            'price':  ex.submit(fetch, f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={s}'),
            'k15m':   ex.submit(fetch, f'https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=15m&limit=8'),
            'k1h':    ex.submit(fetch, f'https://fapi.binance.com/fapi/v1/klines?symbol={s}&interval=1h&limit=6'),
            'oi_h':   ex.submit(fetch, f'https://fapi.binance.com/futures/data/openInterestHist?symbol={s}&period=15m&limit=4'),
            # [封印 2026-10-28 苏摩111] Taker升级: 15m主信号+1h权威确认
            'taker':    ex.submit(fetch, f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={s}&period=15m&limit=4'),
            'taker_1h': ex.submit(fetch, f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={s}&period=1h&limit=3'),
            'lsr':    ex.submit(fetch, f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={s}&period=5m&limit=3'),
            'lsr_big': ex.submit(fetch, f'https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={s}&period=5m&limit=3'),
            'depth':  ex.submit(fetch, f'https://fapi.binance.com/fapi/v1/depth?symbol={s}&limit=10'),
        }
        raw = {k: f.result(timeout=10) for k, f in futs.items()}

    px = float(raw['price'].get('price', 0))

    # BB宽度（用15M K线估算）
    k15m = raw['k15m'] if isinstance(raw['k15m'], list) else []
    bb_width = 2.0
    if len(k15m) >= 5:
        closes = [float(k[4]) for k in k15m]
        mean = sum(closes) / len(closes)
        std = (sum((c - mean)**2 for c in closes) / len(closes)) ** 0.5
        bb_width = round(std * 4 / mean * 100, 3) if mean > 0 else 2.0  # 简化BB宽度

    # RSI 15M
    rsi_15m = 50.0
    if len(k15m) >= 4:
        cl = [float(k[4]) for k in k15m]
        df = [cl[i] - cl[i-1] for i in range(1, len(cl))]
        g = [max(d, 0) for d in df]; l = [max(-d, 0) for d in df]
        ag = sum(g)/len(g) or 0.001; al = sum(l)/len(l) or 0.001
        rsi_15m = round(100 - 100/(1+ag/al), 1)

    # ATR 1H
    k1h = raw['k1h'] if isinstance(raw['k1h'], list) else []
    atr1h = 0.0
    if len(k1h) >= 2:
        trs = [max(float(k[2])-float(k[3]),
                   abs(float(k[2])-float(k1h[i-1][4])),
                   abs(float(k[3])-float(k1h[i-1][4])))
               for i, k in enumerate(k1h[1:], 1)]
        atr1h = sum(trs)/len(trs) if trs else 0

    # OI速率（最近15分钟变化率）
    oi_h = raw['oi_h'] if isinstance(raw['oi_h'], list) else []
    oi_rate = 0.0
    if len(oi_h) >= 2:
        p = float(oi_h[-2].get('sumOpenInterest', 0))
        c = float(oi_h[-1].get('sumOpenInterest', 0))
        oi_rate = round((c - p) / p * 100, 3) if p > 0 else 0

    # Taker趋势
    tak_list = raw['taker'] if isinstance(raw['taker'], list) else []
    tak_vals = [round(float(x.get('buySellRatio', 1)), 3) for x in tak_list]
    tak_now = tak_vals[-1] if tak_vals else 1
    tak_trend = round(tak_vals[-1] - tak_vals[0], 3) if len(tak_vals) >= 2 else 0

    # LSR趋势 [修复 2026-11-06 苏摩111]
    # lsr_now = longAccount百分比（0~100），不是ratio
    # ratio=longShortRatio=多/空比；longAccount=多头占比（Binance直接提供）
    lsr_list = raw['lsr'] if isinstance(raw['lsr'], list) else []
    if lsr_list and 'longAccount' in lsr_list[-1]:
        lsr_now = round(float(lsr_list[-1]['longAccount']) * 100, 1)   # 0~100%
        lsr_trend = round(float(lsr_list[-1]['longAccount']) - float(lsr_list[0]['longAccount']), 3) * 100
    elif lsr_list and 'longShortRatio' in lsr_list[-1]:
        # fallback: ratio转百分比
        ratio = float(lsr_list[-1]['longShortRatio'])
        lsr_now = round(ratio / (1 + ratio) * 100, 1)
        r0 = float(lsr_list[0]['longShortRatio'])
        lsr0 = r0 / (1 + r0) * 100
        lsr_trend = round(lsr_now - lsr0, 3)
    else:
        lsr_now = 50.0; lsr_trend = 0.0

    # 盘口深度比
    depth = raw['depth']
    ba = 1.0
    if depth:
        bids = [(float(p), float(q)) for p, q in depth.get('bids', [])]
        asks = [(float(p), float(q)) for p, q in depth.get('asks', [])]
        bw = sum(p*q for p, q in bids); aw = sum(p*q for p, q in asks)
        ba = round(bw/aw, 2) if aw > 0 else 1

    # 从state读清算距离
    sd = {}
    sf = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
    if sf.exists():
        try: sd = json.load(open(sf))
        except: pass
    liq_up = float(sd.get('liq_short', 0) or 0)
    liq_dn = float(sd.get('liq_long', 0) or 0)
    # [P0-B Fix 2026-11-20 苏摩111] liq=0时从liq_heatmap补充（防猎杀目标=$0）
    if liq_up <= 0 or liq_dn <= 0:
        try:
            import json as _lhj
            _lh_f = BASE / 'data' / f'liq_heatmap_{sym.lower()}usdt.json'
            if _lh_f.exists():
                _lh = _lhj.loads(_lh_f.read_text())
                if liq_up <= 0: liq_up = float(_lh.get('nearest_short_liq', 0) or 0)
                if liq_dn <= 0: liq_dn = float(_lh.get('nearest_long_liq', 0) or 0)
        except Exception: pass
    # 最终兜底：用价格估算
    if liq_up <= 0 and px > 0: liq_up = round(px * 1.015, 1)
    if liq_dn <= 0 and px > 0: liq_dn = round(px * 0.985, 1)
    liq_up_pct = round((liq_up - px) / px * 100, 2) if liq_up > px > 0 else 99
    liq_dn_pct = round((px - liq_dn) / px * 100, 2) if 0 < liq_dn < px else 99

    # Session
    utc_h = time.gmtime().tm_hour
    session = ('EU_OPEN' if 6<=utc_h<10 else
               'US_OPEN' if 13<=utc_h<17 else
               'ASIA_LATE' if 0<=utc_h<4 else
               'US_CLOSE' if 21<=utc_h<24 else 'NORMAL')

    # [Fix 2026-11-20 苏摩111] 加入 liq_pool / liq_wall，猎杀目标不再是$0
    liq_pool = float(sd.get('liq_long', 0) or 0)   # 多头止损池（空单目标）
    liq_wall = float(sd.get('liq_short', 0) or 0)  # 空头止损墙（多单目标）
    return {
        'ts': time.time(), 'sym': sym.upper(), 'px': px,
        'bb_width': bb_width, 'rsi_15m': rsi_15m, 'atr1h': round(atr1h, 1),
        'oi_rate': oi_rate,
        'tak': tak_now, 'tak_trend': tak_trend,
        'lsr': lsr_now, 'lsr_trend': lsr_trend,
        'lsr_big': round(float(raw.get('lsr_big', [{}])[-1].get('longAccount', 0.5)) * 100, 1) if isinstance(raw.get('lsr_big'), list) and raw['lsr_big'] else lsr_now,
        'ba': ba, 'session': session,
        'liq_up_pct': liq_up_pct, 'liq_dn_pct': liq_dn_pct,
        'liq_pool': liq_pool,   # 空单猎杀目标（多头止损池）
        'liq_wall': liq_wall,   # 多单猎杀目标（空头止损墙）
    }


def detect_early_signals(curr: dict, prev: dict) -> list:
    """
    先行信号检测（预判型，不是描述型）
    返回: [(信号名, 严重程度1-3, 描述)]
    """
    signals = []
    sym = curr['sym']
    px = curr['px']

    # A. BB squeeze爆发预警
    if curr['bb_width'] < 0.5:
        signals.append(('BB_SQUEEZE_CRITICAL', 3,
            f"BB宽度={curr['bb_width']:.3f}(极度收窄⚡⚡⚡) = 即将爆发性突破，方向未知"))
    elif curr['bb_width'] < 1.0:
        signals.append(('BB_SQUEEZE', 2,
            f"BB宽度={curr['bb_width']:.3f}(收窄⚡) = 突破临近，Taker={curr['tak']}决定方向"))

    # B. LSR猎杀池满溢
    if curr['lsr'] >= 70.0:  # [P0-A修复] longAccount百分比，原ratio>3.0=75%
        signals.append(('LSR_HUNT_CRITICAL', 3,
            f"LSR散户={curr['lsr']:.1f}%(>70%⚡⚡⚡) = 猎杀燃料充足，散户止损池高度集中"))
    elif curr['lsr'] >= 65.0 and curr['lsr_trend'] > 0.5:  # [P0-A修复] 65%+上升趋势
        signals.append(('LSR_HUNT_BUILDING', 2,
            f"LSR散户={curr['lsr']:.1f}%↑趋势+{curr['lsr_trend']:.1f}pt = 散户做多持续加仓"))

    # C. OI速率异常（主力快速建仓）
    if abs(curr['oi_rate']) >= 0.5:
        dir_str = '空单' if curr['oi_rate'] > 0 and curr['tak'] < 0.8 else '多单'
        signals.append(('OI_SPIKE', 2,
            f"OI速率={curr['oi_rate']:+.3f}%(15min⚡) = 主力快速建{dir_str}，跟进信号"))

    # D. 清算池近距离预警
    if curr['liq_dn_pct'] < 1.0:
        signals.append(('LIQ_POOL_NEAR_SHORT', 3,
            f"多单止损池距今{curr['liq_dn_pct']:.2f}%⚡⚡⚡ = 清算穿越在即，D计划待命"))
    elif curr['liq_dn_pct'] < 1.5:
        signals.append(('LIQ_POOL_NEAR', 2,
            f"多单止损池距今{curr['liq_dn_pct']:.2f}%⚡ = 接近清算区，注意穿越后反手"))

    if curr['liq_up_pct'] < 1.0:
        signals.append(('LIQ_POOL_NEAR_LONG', 3,
            f"空单止损墙距今{curr['liq_up_pct']:.2f}%⚡⚡⚡ = 逼空在即，注意穿越反转"))

    # E_ob. OB穿越预警（从state检测）
    sd = {}
    sf = BASE / 'data' / f'brahma_state_{curr["sym"].lower()}.json'
    if sf.exists():
        try: sd = json.load(open(sf))
        except: pass
    ob_1h_lo = sd.get('ob_1h_lo', 0)
    ob_4h_lo = sd.get('ob_4h_lo', 0)
    if ob_1h_lo > 0 and px < ob_1h_lo * 0.998:
        signals.append(('OB1H_BREACHED', 3,
            f"1H OB下沿${ob_1h_lo:,.0f}被穿越⚡⚡⚡ = 多头支撑失守，下一支撑OB4H${ob_4h_lo:,.0f}/GEX ZF"))
    elif ob_4h_lo > 0 and px < ob_4h_lo * 0.998:
        signals.append(('OB4H_BREACHED', 3,
            f"4H OB下沿${ob_4h_lo:,.0f}被穿越⚡⚡⚡ = 主力成本区失守，趋势性下跌信号"))

    # IV低位预警
    iv_rank = sd.get('iv_rank', 50)
    if 0 < iv_rank < 8 and curr['bb_width'] < 1.0:
        signals.append(('IV_BB_COIL', 2,
            f"IV排名={iv_rank:.1f}(极低)+BB收窄={curr['bb_width']:.3f} = 双重收缩，爆发性突破临近"))

    # E. Session切换预警
    if curr['session'] in ('EU_OPEN', 'US_OPEN') and prev:
        if prev.get('session') not in ('EU_OPEN', 'US_OPEN'):
            signals.append(('SESSION_SWITCH', 2,
                f"Session切换→{curr['session']}⚡ = 流动性注入，大波动高发期开始"))

    # F. Taker急转（方向切换）
    if prev and abs(curr['tak'] - prev.get('tak', 1)) >= 0.5:
        dir_str = '买→卖' if curr['tak'] < prev.get('tak', 1) else '卖→买'
        signals.append(('TAKER_FLIP', 2,
            f"Taker{prev.get('tak',1):.2f}→{curr['tak']:.2f}({dir_str}⚡) = 主动资金方向切换"))

    # G. RSI超买超卖临界
    if curr['rsi_15m'] >= 78:
        signals.append(('RSI_OVERBOUGHT', 2,
            f"RSI_15M={curr['rsi_15m']}(超买⚡) = 短线回调压力高"))
    elif curr['rsi_15m'] <= 22:
        signals.append(('RSI_OVERSOLD', 2,
            f"RSI_15M={curr['rsi_15m']}(超卖⚡) = 反弹机会临近"))

    # H. 盘口极端失衡（大单突然压盘）
    if curr['ba'] < 0.25:
        signals.append(('DEPTH_SELL_CRUSH', 2,
            f"盘口BA={curr['ba']}x(卖盘压倒性) = 大单砸盘，价格承压"))
    elif curr['ba'] > 5.0:
        signals.append(('DEPTH_BUY_WALL', 2,
            f"盘口BA={curr['ba']}x(买盘极厚) = 大单托盘，价格支撑强"))

    return signals


def run_early_alert():
    """主运行（每15分钟由cron触发）"""
    state = {}
    if ALERT_STATE_FILE.exists():
        try: state = json.load(open(ALERT_STATE_FILE))
        except: pass

    now_str = time.strftime('%H:%M UTC')
    all_alerts = []

    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(get_signal_snapshot, sym): sym for sym in ['BTC', 'ETH']}
        snapshots = {}
        for fut in as_completed(futs):
            sym = futs[fut]
            try: snapshots[sym] = fut.result()
            except Exception as e: print(f'[early_alert] {sym} 快照失败: {e}')

    for sym, curr in snapshots.items():
        prev = state.get(sym, {})
        signals = detect_early_signals(curr, prev)
        state[sym] = curr

        if signals:
            all_alerts.append((sym, curr, signals))
            for name, severity, desc in signals:
                stars = '⚡' * severity
                print(f'[{sym}] {stars} {name}: {desc}')
        else:
            print(f'[{sym}] ${curr["px"]:,.2f}  BB={curr["bb_width"]:.3f}  '
                  f'LSR={curr["lsr"]:.3f}  OI速率={curr["oi_rate"]:+.3f}%  无先行信号')

    # 保存状态
    json.dump(state, open(ALERT_STATE_FILE, 'w'), ensure_ascii=False)

    # 推送高优先级信号
    if all_alerts:
        _push_alerts(all_alerts, now_str)


def _push_alerts(alerts: list, now_str: str):
    """推送先行信号"""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location('push_hub', BASE/'scripts'/'push_hub.py')
        ph = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ph)

        for sym, curr, signals in alerts:
            max_severity = max(s[1] for s in signals)
            if max_severity < 2:
                continue

            # [2026-11-06 苏摩111 统一模板封印] 要求①方向裁决 ②猎杀目标明确 ③统一模板
            lsr_val  = curr.get("lsr", 50)
            tak_val  = curr.get("tak", 1.0)
            oi_rate  = curr.get("oi_rate", 0)
            bb_val   = curr.get("bb_width", 1.0)
            px       = curr.get("px", 0)
            lsr_big  = curr.get("lsr_big", lsr_val)
            liq_pool = curr.get("liq_pool", 0)
            liq_wall = curr.get("liq_wall", 0)
            ba_ratio = curr.get("ba_ratio", 1.0)   # 盘口买卖比

            # ── 方向裁决（资金流四维投票）──
            sv = 0; lv = 0
            if lsr_val > 70:    sv += 3   # 散户极拥挤做多=猎杀燃料充足
            elif lsr_val < 35:  lv += 3   # 散户极拥挤做空=轧空燃料充足
            if oi_rate > 0.1:   sv += 2   # 空方持续建仓
            elif oi_rate < -0.5: lv += 2  # 多头出逃=反弹预兆
            if tak_val < 0.90:  sv += 1   # 卖方主导
            elif tak_val > 1.10: lv += 1
            if ba_ratio < 0.5:  sv += 2   # 盘口卖盘压倒性
            elif ba_ratio > 2.0: lv += 2
            rsi_now = curr.get("rsi_1h", 50)
            if rsi_now < 20:    sv = max(sv-3, 0)  # RSI极端超卖，封锁做空
            if rsi_now > 80:    lv = max(lv-3, 0)  # RSI极端超买，封锁做多

            if sv >= 4:   direction = 'SHORT'; dir_icon = '🔴'
            elif lv >= 4: direction = 'LONG';  dir_icon = '🟢'
            elif sv > lv+1: direction = 'SHORT'; dir_icon = '🔴'
            elif lv > sv+1: direction = 'LONG';  dir_icon = '🟢'
            else:           direction = 'WAIT';  dir_icon = '⚪'

            # ── 猎杀目标计算 ──
            atr_est = px * 0.007  # 1H ATR近似（约0.7%）
            if direction == 'SHORT':
                # [P0-B 修复] liq=0时禁止用固定比例伪造目标
                if liq_pool > 0 and liq_pool < px:
                    hunt1 = round(liq_pool, 0)
                    hunt2 = round(liq_pool * 0.985, 0)
                    liq_ok = True
                else:
                    hunt1 = 0; hunt2 = 0; liq_ok = False
                entry_hi = round(px * 1.018, 0)  # 等反弹至FVG阻力
                entry_lo = round(px * 1.016, 0)
                sl       = round(entry_hi * 1.015, 0)
                rr       = round((entry_lo - hunt1)/(sl - entry_lo), 1) if sl > entry_lo > hunt1 else '—'
                hunt_desc = (f"空方猎杀下方多头止损池 ${hunt1:,.0f}"
                            f"（散户{lsr_val:.0f}%多头止损聚集地）")
                if liq_ok:
                    op_line  = (f"\n🔴 做空方向（空{sv}:多{lv}票）"
                               f"\n   等反弹至FVG阻力 ${entry_lo:,}~${entry_hi:,}"
                               f"\n   止损 ${sl:,} | 目标① ${hunt1:,}→② ${hunt2:,}"
                               f"\n   RR={rr} | 杠杆3x | 仓位2%")
                else:
                    op_line  = (f"\n🔴 做空预警（空{sv}:多{lv}票）"
                               f"\n   等清算池数据刷新后确认目标 | 等反弹至FVG阻力入场"
                               f"\n   ⚠️ 运行梵天完整分析获取精确清算结构")
            elif direction == 'LONG':
                # [P0-B 修复] liq=0时禁止用固定比例伪造目标
                if liq_wall > px:
                    hunt1 = round(liq_wall, 0)
                    hunt2 = round(liq_wall * 1.015, 0)
                    liq_ok = True
                else:
                    hunt1 = 0; hunt2 = 0; liq_ok = False
                entry_hi = round(px, 0)
                entry_lo = round(px * 0.997, 0)
                sl       = round(entry_lo * 0.985, 0)
                rr       = round((hunt1 - entry_hi)/(entry_hi - sl), 1) if entry_hi > sl and hunt1 > entry_hi else '—'
                hunt_desc = (f"多头轧空上方空头止损墙 ${hunt1:,.0f}"
                            f"（散户{lsr_val:.0f}%空头止损聚集地）")
                if liq_ok:
                    op_line  = (f"\n🟢 做多方向（多{lv}:空{sv}票）"
                               f"\n   当前价附近 ${entry_lo:,}~${entry_hi:,}"
                               f"\n   止损 ${sl:,} | 目标① ${hunt1:,}→② ${hunt2:,}"
                               f"\n   RR={rr} | 杠杆3x | 仓位2%")
                else:
                    op_line  = (f"\n🟢 做多预警（多{lv}:空{sv}票）"
                               f"\n   等清算池数据刷新后确认目标"
                               f"\n   ⚠️ 运行梵天完整分析获取精确清算结构")
            else:
                hunt_desc = "信号冲突，方向未明确"
                op_line   = f"\n⚪ 信号冲突（空{sv}:多{lv}），WAIT等待对齐"

            # ── 统一模板构建 ──
            sig_lines = []
            for name, severity, desc in sorted(signals, key=lambda x: -x[1]):
                sig_lines.append(f"{'⚡'*severity} {name}: {desc}")

            lsr_div = round(lsr_big - lsr_val, 1)
            # [Fix 2026-11-20 苏摩111] 附加入场信息 + 过滤$0无效猎杀目标
            try:
                import json as _jh; _sf = Path(__file__).parent.parent/'data'/f'brahma_state_{sym.lower()}.json'
                _st = _jh.loads(_sf.read_text()) if _sf.exists() else {}
                _ns_lo = float(_st.get('near_short_entry_lo',0) or 0)
                _ns_sl = float(_st.get('near_short_sl',0) or 0)
                _ns_rr = float(_st.get('near_short_rr',0) or 0)
                _gex_d = float(_st.get('gex_magnet_dist_pct',0) or 0)
                _gex_s = "GEX✅" if _gex_d >= 0.5 else f"GEX⚠️{_gex_d:.2f}%"
                if _ns_lo > 0:
                    _entry_line = f"\n📍 入场区 ${_ns_lo:,.0f}  SL ${_ns_sl:,.0f}  RR{_ns_rr:.1f}  {_gex_s}"
                else:
                    _entry_line = "\n📍 等梵天完整分析获取入场区"
            except Exception: _entry_line = ""
            # 过滤 $0 猎杀目标
            # [Fix-LiqZero 2026-12-01 苏摩111] $0猎杀目标强化过滤
            import re as _re_lz0
            if _re_lz0.search(r'\$\s*0', hunt_desc) or (hunt1==0 and hunt2==0):
                hunt_desc = f'清算池更新中（散户{lsr_val:.0f}%多头，等liq刷新）'
            lsr_div = round(lsr_big - lsr_val, 1)
            msg = (
                f"📡 梵天先行信号 | {sym} ${px:,.2f} | {now_str}\n"
                f"{'─'*40}\n"
                + "\n".join(sig_lines) +
                f"\n\n🎯 猎杀目标：{hunt_desc}"
                + _entry_line +
                f"\n   逻辑：散户{lsr_val:.0f}%做多|大户{lsr_big:.0f}%|分歧{lsr_div:+.1f}pt"
                f"|OI{oi_rate:+.3f}%|Taker{tak_val:.3f}"
                + op_line +
                f"\n\n⚠️ 先行预警≠入场单 | 触发后运行梵天完整分析确认"
            )

            # [信号分级 2026-11-06 苏摩111] A/B/C三级
            # A级(≥6/7共振): 立即推送+完整入场参数
            # B级(4~5/7共振): 推送+等确认条件
            # C级(≤3/7共振): 仅记录，不推送（减少噪音）
            # 当前用信号数量和严重度联合判断
            if max_severity >= 3 and (sv >= 4 or lv >= 4):
                grade = 'A'   # 多维度高置信
                priority = 'P0'
                should_push = True
            elif max_severity >= 2 and (sv >= 2 or lv >= 2):
                grade = 'B'   # 中等置信，需确认
                priority = 'P1'
                should_push = True
            else:
                grade = 'C'   # 弱信号，仅记录
                priority = 'P2'
                should_push = False   # C级不推送

            print(f'[early_alert] {grade}级 {sym} {max_severity}信号 {direction} {dir_icon} push={should_push}')

            if should_push:
                # [感知中枢 2026-11-20 苏摩111] 推送前方向门控
                try:
                    import sys as _sys_ea; _sys_ea.path.insert(0, str(Path(__file__).parent))
                    from brahma_ctx_hub import should_push as _sp_ea
                    _ea_allow, _ea_reason = _sp_ea(sym, direction, 'early_alert')
                    if not _ea_allow:
                        print(f'[early_alert] ctx方向拦截 {sym} {direction}: {_ea_reason}')
                        should_push = False
                except Exception: pass

            if should_push:
                # A级附加完整参数，B级附加等待条件
                if grade == 'B' and direction != 'WAIT':
                    msg += f"\n\n【B级信号】需等确认: OI企稳+Taker持续{'>1.1' if lv>sv else '<0.9'}+1H收{'阳' if lv>sv else '阴'}后入场"
                ph.push_jarvis(
                    msg, priority=priority,
                    dedup_key=f'early_{sym}_{int(time.time()//3600)}',  # [Fix 2026-11-20] 60min窗口防重复推送
                    dedup_ttl=3600,
                    source='early_alert', sym=sym,
                    direction=direction.lower())
                print(f'[early_alert] {priority} 推送 {sym} {grade}级 {direction} {dir_icon} ✅')
            else:
                print(f'[early_alert] C级信号（弱）不推送，已记录')

    except Exception as e:
        print(f'[early_alert] 推送失败: {e}')


if __name__ == '__main__':
    run_early_alert()
