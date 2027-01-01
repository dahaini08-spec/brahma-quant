#!/usr/bin/env python3
"""
brahma_momentum_alert.py — 梵天3%行情前置预警系统
[P0-MomentumAlert 2027-01-01 苏摩111]

90天回测结论:
  窄幅横盘<0.3% = 83%命中率（最强信号）
  动量接近零<0.15% = 50%
  GEX ZF跌破 = 结构性触发

四层权重评分(满100分):
  Layer1 结构层(30) + Layer2 资金层(25) + Layer3 动量层(25) + Layer4 技术层(20)

推送阈值:
  ≥30 → 🚨一级预警（立即推送）
  ≥20 → ⚠️二级预警
  ≥12 → 🟡三级关注（静默记录）

运行: python3 scripts/brahma_momentum_alert.py
cron: */5 * * * * cd /root/.openclaw/workspace/trading-system && python3 scripts/brahma_momentum_alert.py
"""

import json, time, sys, os, requests
from pathlib import Path
from datetime import datetime, timezone

# ─── 路径 ───────────────────────────────────────────────────
ROOT = Path(__file__).parent.parent
DATA = ROOT / "data"
LOGS = ROOT / "logs"
STATE_FILE = DATA / "momentum_alert_state.json"
LOGS.mkdir(exist_ok=True)

# ─── Jarvis推送目标 ─────────────────────────────────────────
JARVIS_TO = "73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab"

# ─── 防噪声配置 ──────────────────────────────────────────────
COOLDOWN_SAME_DIR_SEC = 2 * 3600   # 同方向预警间隔≥2H
COOLDOWN_PRICE_PCT    = 0.005      # 价格未移动0.5%不重推
MIN_SCORE_L1          = 30         # 一级预警阈值
MIN_SCORE_L2          = 20         # 二级预警阈值
MIN_SCORE_L3          = 12         # 三级静默记录
CONSECUTIVE_FOR_L1    = 2          # 连续2次≥30才推一级

SYMBOLS = ["BTC", "ETH"]

# ─── 辅助 ────────────────────────────────────────────────────
def now_utc():
    return datetime.now(tz=timezone.utc)

def log(msg):
    ts = now_utc().strftime("%H:%M:%S")
    print(f"[momentum_alert] {ts} {msg}")
    try:
        with open(LOGS / "momentum_alert.log", "a") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass

def load_state():
    try:
        return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    except Exception:
        return {}

def save_state(st):
    import time as _t
    st['ts'] = _t.time()  # [P0-TsFix 2027-01-01 苏摩111]
    STATE_FILE.write_text(json.dumps(st, indent=2))

# ─── 数据获取 ─────────────────────────────────────────────────
def get_klines_15m(symbol: str, limit: int = 8):
    """获取最近N根15M K线"""
    url = "https://fapi.binance.com/fapi/v1/klines"
    params = {"symbol": f"{symbol}USDT", "interval": "15m", "limit": limit}
    try:
        r = requests.get(url, params=params, timeout=6)
        klines = r.json()
        if not isinstance(klines, list): return []
        result = []
        for k in klines:
            result.append({
                "ts": int(k[0]) / 1000,
                "o": float(k[1]), "h": float(k[2]),
                "l": float(k[3]), "c": float(k[4]),
                "v": float(k[5]),
            })
        return result
    except Exception as e:
        log(f"klines_15m {symbol} 失败: {e}")
        return []

def get_cvd_history(symbol: str):
    """从state获取CVD历史"""
    try:
        sym = symbol.lower()
        f = DATA / f"cvd_realtime_{sym}usdt.json"
        if not f.exists():
            # 回退到state
            st = json.loads((DATA / f"brahma_state_{sym}.json").read_text())
            return [float(st.get("cvd_1h", 0)), float(st.get("cvd_4h", 0) or 0)]
        data = json.loads(f.read_text())
        if isinstance(data, list):
            return [float(d.get("cvd", 0)) for d in data[-4:]]
        return [float(data.get("cvd_1h", 0))]
    except Exception:
        return [0]

def get_state(symbol: str) -> dict:
    try:
        sym = symbol.lower()
        return json.loads((DATA / f"brahma_state_{sym}.json").read_text())
    except Exception:
        return {}

# ─── 四层评分引擎 ────────────────────────────────────────────
def score_symbol(symbol: str) -> dict:
    """
    返回: {
      score: int, direction: str (UP/DOWN/NEUTRAL),
      layer1: int, layer2: int, layer3: int, layer4: int,
      signals: list[str], price: float
    }
    """
    st = get_state(symbol)
    klines = get_klines_15m(symbol, limit=8)
    cvd_hist = get_cvd_history(symbol)

    px = float(st.get("last_price", 0) or st.get("price", 0) or 0)
    if px == 0 and klines:
        px = klines[-1]["c"]

    layer1 = 0; layer2 = 0; layer3 = 0; layer4 = 0
    signals = []
    bear_votes = 0; bull_votes = 0

    # ══ Layer1 结构层 (max 30) ══════════════════════════════
    gex_zf  = float(st.get("gex_zero_flip", 0) or 0)
    eql_lo  = float(st.get("eql_lo", 0) or 0)
    eql_swept = bool(st.get("eql_lo_swept", False))
    eqh_hi  = float(st.get("eqh_hi", 0) or 0)
    bybit_oi = float(st.get("multiex_bybit_chg", 0) or 0)
    bn_oi    = float(st.get("oi_1h_chg", 0) or 0)

    # GEX ZF跌破 (max +15)
    if gex_zf > 0 and px > 0:
        dist_pct = (px - gex_zf) / px
        if dist_pct < -0.005:          # 跌破ZF>0.5%
            layer1 += 15
            signals.append(f"GEX跌破ZF${gex_zf:,.0f}({dist_pct*100:.1f}%)")
            bear_votes += 2
        elif dist_pct < 0:             # 刚跌破
            layer1 += 10
            signals.append(f"GEX刚跌破ZF${gex_zf:,.0f}")
            bear_votes += 1
        elif dist_pct < 0.005:         # 距ZF上方<0.5% 危险区
            layer1 += 5
            signals.append(f"GEX临界ZF距{dist_pct*100:.2f}%")
        elif dist_pct > 0.005:         # 站在ZF上方>0.5% 正Gamma托底
            layer1 += 5
            signals.append(f"GEX正Gamma+{dist_pct*100:.1f}%")
            bull_votes += 1

    # EQL/EQH距现价<1% (max +10)
    if eql_lo > 0 and not eql_swept and px > 0:
        eql_dist = abs(px - eql_lo) / px
        if eql_dist < 0.005:
            layer1 += 10
            signals.append(f"EQL极近{eql_dist*100:.2f}%")
            bear_votes += 1
        elif eql_dist < 0.01:
            layer1 += 6
            signals.append(f"EQL近{eql_dist*100:.2f}%")
            bear_votes += 1
    if eql_swept:
        layer1 += 5
        signals.append("EQL已扫✅底部确认")
        bull_votes += 1

    # 双所OI方向背离 (max +5)
    if abs(bybit_oi - bn_oi) > 1.0:
        layer1 += 5
        signals.append(f"双所背离BN{bn_oi:+.1f}%/Bybit{bybit_oi:+.1f}%")
        # 方向：谁更大就跟谁（Bybit更大被认为更准）
        if bybit_oi > bn_oi:
            bull_votes += 1
        else:
            bear_votes += 1

    # ══ Layer2 资金层 (max 25) ══════════════════════════════
    cvd_1h  = float(st.get("cvd_1h", 0) or 0)
    cvd_4h  = float(st.get("cvd_4h", 0) or 0)
    taker   = float(st.get("taker_ratio_1h", 1.0) or 1.0)
    taker_4h= float(st.get("taker_4h", 1.0) or 1.0)
    whale   = str(st.get("whale_signal", "") or "")
    oi_cls  = str(st.get("oi_class", "") or "")

    # CVD连续负值 (max +10)
    neg_cvd_count = sum(1 for c in cvd_hist if c < -300)
    pos_cvd_count = sum(1 for c in cvd_hist if c > 300)
    if neg_cvd_count >= 2:
        pts = min(10, neg_cvd_count * 3 + (5 if cvd_1h < -700 else 0))
        layer2 += pts
        signals.append(f"CVD连续负{neg_cvd_count}周期({cvd_1h:.0f})")
        bear_votes += 2
    elif pos_cvd_count >= 2:
        pts = min(10, pos_cvd_count * 3 + (5 if cvd_1h > 700 else 0))
        layer2 += pts
        signals.append(f"CVD连续正{pos_cvd_count}周期({cvd_1h:.0f})")
        bull_votes += 2

    # Taker急跌/急升 (max +8)
    if taker < 0.88:
        layer2 += 8
        signals.append(f"Taker崩{taker:.2f}")
        bear_votes += 2
    elif taker < 0.93:
        layer2 += 5
        signals.append(f"Taker弱{taker:.2f}")
        bear_votes += 1
    elif taker > 1.12:
        layer2 += 8
        signals.append(f"Taker强{taker:.2f}")
        bull_votes += 2
    elif taker > 1.05:
        layer2 += 5
        signals.append(f"Taker偏强{taker:.2f}")
        bull_votes += 1

    # 鲸鱼信号 (max +7)
    if whale == "WHALE_BEAR":
        layer2 += 7; signals.append("鲸鱼空WHALE_BEAR"); bear_votes += 2
    elif whale == "WHALE_BULL":
        layer2 += 7; signals.append("鲸鱼多WHALE_BULL"); bull_votes += 2
    elif whale == "MILD_BEAR":
        layer2 += 3; signals.append("鲸鱼偏空"); bear_votes += 1
    elif whale == "MILD_BULL":
        layer2 += 3; signals.append("鲸鱼偏多"); bull_votes += 1

    # ══ Layer3 动量层 (max 25) ══════════════════════════════
    if len(klines) >= 6:
        recent = klines[-6:]
        # 15M振幅(H-L)/O 连续4根<0.3%
        ranges = [(k["h"] - k["l"]) / k["o"] * 100 for k in recent[-4:]]
        avg_range = sum(ranges) / len(ranges) if ranges else 1.0
        narrow_count = sum(1 for r in ranges if r < 0.30)

        if narrow_count >= 4:
            layer3 += 15
            signals.append(f"15M窄幅横盘{narrow_count}/4根(均{avg_range:.2f}%)")
        elif narrow_count >= 3:
            layer3 += 8
            signals.append(f"15M趋窄{narrow_count}/4根(均{avg_range:.2f}%)")

        # 动量接近零：前2根变化<0.15%
        if len(recent) >= 2:
            m1 = abs(recent[-1]["c"] - recent[-2]["c"]) / recent[-2]["c"] * 100
            m2 = abs(recent[-2]["c"] - recent[-3]["c"]) / recent[-3]["c"] * 100 if len(recent) >= 3 else 1
            momentum = (m1 + m2) / 2
            if momentum < 0.10:
                layer3 += 10
                signals.append(f"动量几乎零{momentum:.3f}%")
            elif momentum < 0.15:
                layer3 += 6
                signals.append(f"动量极低{momentum:.3f}%")

        # 成交量突变：最后1根是前4根均值2倍
        vols = [k["v"] for k in recent]
        avg_vol_pre = sum(vols[:-1]) / len(vols[:-1]) if len(vols) > 1 else 1
        last_vol = vols[-1]
        vol_ratio = last_vol / avg_vol_pre if avg_vol_pre > 0 else 1
        if vol_ratio > 3.0:
            layer3 += 5
            signals.append(f"15M成交量爆发{vol_ratio:.1f}x")
            # 方向跟最后一根
            if recent[-1]["c"] > recent[-1]["o"]:
                bull_votes += 1
            else:
                bear_votes += 1

    # ══ Layer4 技术层 (max 20) ══════════════════════════════
    pips = str(st.get("pips_pattern", "") or "")
    macd_1h = float(st.get("macd_1h", 0) or 0)
    macd_4h = float(st.get("macd_4h", 0) or st.get("macd_hist_4h", 0) or 0)
    stoch_1h = float(st.get("stoch_rsi_1h", 50) or 50)
    stoch_4h = float(st.get("stoch_rsi_4h", 50) or 50)
    regime  = str(st.get("regime", "") or "")
    hurst   = float(st.get("hurst", 0.5) or 0.5)

    # DOUBLE_TOP / DOUBLE_BOTTOM (max +8)
    if "DOUBLE_TOP" in pips.upper():
        layer4 += 8; signals.append("双顶DOUBLE_TOP"); bear_votes += 2
    elif "DOUBLE_BOTTOM" in pips.upper():
        layer4 += 8; signals.append("双底DOUBLE_BOTTOM"); bull_votes += 2
    elif "HEAD_SHOULDER" in pips.upper():
        layer4 += 6; signals.append("头肩顶"); bear_votes += 2
    elif "INV_HEAD" in pips.upper():
        layer4 += 6; signals.append("头肩底"); bull_votes += 2

    # MACD 1H趋势 (max +7)
    if macd_1h < -50 and macd_4h < -100:
        layer4 += 7; signals.append(f"MACD双死叉1H={macd_1h:.0f}/4H={macd_4h:.0f}"); bear_votes += 1
    elif macd_1h > 50 and macd_4h > 100:
        layer4 += 7; signals.append(f"MACD双金叉1H={macd_1h:.0f}/4H={macd_4h:.0f}"); bull_votes += 1
    elif macd_1h < -30:
        layer4 += 4; signals.append(f"MACD1H死叉{macd_1h:.0f}"); bear_votes += 1
    elif macd_1h > 30:
        layer4 += 4; signals.append(f"MACD1H金叉{macd_1h:.0f}"); bull_votes += 1

    # StochRSI极值 (max +5)
    if stoch_1h < 10 and stoch_4h < 15:
        layer4 += 5; signals.append(f"StochRSI双超卖1H={stoch_1h:.0f}/4H={stoch_4h:.0f}"); bull_votes += 2
    elif stoch_1h > 90 and stoch_4h > 80:
        layer4 += 5; signals.append(f"StochRSI双超买1H={stoch_1h:.0f}/4H={stoch_4h:.0f}"); bear_votes += 2
    elif stoch_1h < 15:
        layer4 += 3; signals.append(f"StochRSI1H超卖{stoch_1h:.0f}"); bull_votes += 1
    elif stoch_1h > 85:
        layer4 += 3; signals.append(f"StochRSI1H超买{stoch_1h:.0f}"); bear_votes += 1

    # ══ 综合评分 ══════════════════════════════════════════════
    total = layer1 + layer2 + layer3 + layer4
    # 方向投票
    if bear_votes > bull_votes + 1:
        direction = "DOWN"
    elif bull_votes > bear_votes + 1:
        direction = "UP"
    else:
        direction = "NEUTRAL"

    return {
        "score": total,
        "direction": direction,
        "layer1": layer1, "layer2": layer2,
        "layer3": layer3, "layer4": layer4,
        "bear_votes": bear_votes, "bull_votes": bull_votes,
        "signals": signals,
        "price": px,
        "regime": regime,
        "hurst": hurst,
    }

# ─── 推送 ────────────────────────────────────────────────────
def push_alert(symbol: str, result: dict, level: int, state: dict):
    px    = result["price"]
    score = result["score"]
    dir_  = result["direction"]
    sigs  = result["signals"]
    regime= result["regime"]

    dir_emoji = {"DOWN": "🔴📉", "UP": "🟢📈", "NEUTRAL": "🟡"}.get(dir_, "🟡")
    level_str = {1: "🚨一级预警", 2: "⚠️二级预警", 3: "🟡三级关注"}.get(level, "")
    dir_cn = {"DOWN": "下跌", "UP": "上涨", "NEUTRAL": "方向待定"}.get(dir_, "")

    # 目标价位
    st = get_state(symbol)
    gex_zf  = float(st.get("gex_zero_flip", 0) or 0)
    eql_lo  = float(st.get("eql_lo", 0) or 0)
    swing_hi = float(st.get("swing_high", 0) or 0)
    swing_lo = float(st.get("swing_low", 0) or 0)
    atr_1h  = float(st.get("atr_1h", 0) or 0)

    target_lines = []
    if dir_ == "DOWN":
        if eql_lo > 0 and eql_lo < px:
            target_lines.append(f"  下行目标: EQL=${eql_lo:,.0f} ({(eql_lo-px)/px*100:.1f}%)")
        if gex_zf > 0 and gex_zf < px:
            target_lines.append(f"  支撑警戒: GEX ZF=${gex_zf:,.0f} ({(gex_zf-px)/px*100:.1f}%)")
        if swing_lo > 0:
            target_lines.append(f"  下方结构: swing_lo=${swing_lo:,.0f} ({(swing_lo-px)/px*100:.1f}%)")
    else:
        if gex_zf > 0 and gex_zf > px:
            target_lines.append(f"  上行目标: GEX ZF=${gex_zf:,.0f} ({(gex_zf-px)/px*100:+.1f}%)")
        if swing_hi > 0:
            target_lines.append(f"  上方结构: swing_hi=${swing_hi:,.0f} ({(swing_hi-px)/px*100:+.1f}%)")

    sig_text = "\n".join(f"  [{i+1}] {s}" for i, s in enumerate(sigs[:8]))

    msg = f"""{level_str} · {symbol} {dir_emoji} {dir_cn} · {now_utc().strftime('%H:%M UTC')}

{symbol} ${px:,.0f} | {regime} | 评分={score}/100
L1结构={result['layer1']} L2资金={result['layer2']} L3动量={result['layer3']} L4技术={result['layer4']}

触发信号({len(sigs)}个):
{sig_text}

{chr(10).join(target_lines) if target_lines else ''}
ATR1H=${atr_1h:,.0f} → 预期波动±{atr_1h/px*100:.1f}%

⚠️ 3%+行情启动条件成熟 苏摩注意监控
⚠️ AI预警 苏摩自行决策 不是建议
🌿 姓赵不宣 | brahma_momentum_alert"""

    try:
        import subprocess, shlex
        # openclaw cron message 模式：通过环境变量OPENCLAW_CHANNEL + OPENCLAW_TO
        # 或直接写入推送队列文件让publisher捡起
        push_file = Path(__file__).parent.parent / "data" / "momentum_alert_queue.jsonl"
        payload = {
            "ts": now_utc().isoformat(),
            "channel": "jarvis",
            "to": JARVIS_TO,
            "message": msg.strip(),
            "symbol": symbol,
            "score": score,
            "level": level,
        }
        with open(push_file, "a") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        log(f"✅ {symbol} {level_str} 写入推送队列 score={score}")
        # 同时尝试直接调用brahma_publisher推送
        pub = Path(__file__).parent / "brahma_publisher.py"
        if pub.exists():
            cmd_result = subprocess.run(
                ["python3", str(pub), "--push-raw",
                 "--to", JARVIS_TO, "--message", msg.strip()],
                capture_output=True, text=True, timeout=15,
                cwd=str(Path(__file__).parent.parent)
            )
            if cmd_result.returncode == 0:
                log(f"✅ publisher推送成功")
                return True
            log(f"publisher返回{cmd_result.returncode}: {cmd_result.stderr[:80]}")
        return True  # 队列写入成功视为推送成功
    except Exception as e:
        log(f"❌ push异常: {e}")
        return False

# ─── 防噪声判断 ───────────────────────────────────────────────
def should_push(symbol: str, result: dict, level: int, state: dict) -> bool:
    key = f"{symbol}_{result['direction']}"
    now_ts = time.time()

    # 一级预警需连续2次≥30
    if level == 1:
        consec_key = f"{key}_consec"
        consec = state.get(consec_key, 0)
        if consec < CONSECUTIVE_FOR_L1 - 1:
            state[consec_key] = consec + 1
            log(f"{symbol} 一级预警蓄积 {consec+1}/{CONSECUTIVE_FOR_L1}")
            return False
        state[consec_key] = 0
    else:
        # 非一级重置连续计数
        state[f"{key}_consec"] = 0

    # 同方向冷却
    last_push_ts = state.get(f"{key}_last_push", 0)
    if now_ts - last_push_ts < COOLDOWN_SAME_DIR_SEC:
        remain = int((COOLDOWN_SAME_DIR_SEC - (now_ts - last_push_ts)) / 60)
        log(f"{symbol} 同向冷却中({remain}min剩余)")
        return False

    # 价格未移动
    last_price = state.get(f"{symbol}_last_price", 0)
    if last_price > 0 and abs(result["price"] - last_price) / last_price < COOLDOWN_PRICE_PCT:
        log(f"{symbol} 价格未移动({abs(result['price']-last_price)/last_price*100:.2f}%<{COOLDOWN_PRICE_PCT*100}%)")
        return False

    return True

# ─── 主流程 ──────────────────────────────────────────────────
def main():
    state = load_state()
    now_ts = time.time()
    pushed_any = False

    for sym in SYMBOLS:
        try:
            result = score_symbol(sym)
            score = result["score"]
            direction = result["direction"]
            px = result["price"]

            log(f"{sym} ${px:,.0f} score={score} dir={direction} "
                f"L1={result['layer1']} L2={result['layer2']} "
                f"L3={result['layer3']} L4={result['layer4']} "
                f"sigs={len(result['signals'])}")

            # 记录到jsonl
            record = {
                "ts": now_utc().isoformat(),
                "symbol": sym, "score": score,
                "direction": direction, "price": px,
                "layer1": result["layer1"], "layer2": result["layer2"],
                "layer3": result["layer3"], "layer4": result["layer4"],
                "signals": result["signals"],
            }
            with open(LOGS / "momentum_score.jsonl", "a") as f:
                f.write(json.dumps(record) + "\n")

            # 判断级别
            if score >= MIN_SCORE_L1:
                level = 1
            elif score >= MIN_SCORE_L2:
                level = 2
            elif score >= MIN_SCORE_L3:
                level = 3
            else:
                # 低于阈值 重置连续计数
                state[f"{sym}_{direction}_consec"] = 0
                state[f"{sym}_last_price"] = px
                continue

            # 防噪声
            if level <= 2 and should_push(sym, result, level, state):
                if push_alert(sym, result, level, state):
                    key = f"{sym}_{direction}"
                    state[f"{key}_last_push"] = now_ts
                    state[f"{sym}_last_price"] = px
                    pushed_any = True
            elif level == 3:
                log(f"{sym} 三级关注(静默) score={score}")

            state[f"{sym}_last_price"] = px
            state[f"{sym}_last_score"] = score
            state[f"{sym}_last_dir"] = direction

        except Exception as e:
            log(f"{sym} 评分异常: {e}")
            import traceback; traceback.print_exc()

    save_state(state)
    if not pushed_any:
        log("本轮无预警推送")

if __name__ == "__main__":
    main()
