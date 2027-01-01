#!/usr/bin/env python3
"""brahma_fast_refresh.py — 5min轻量状态刷新
[梵天设计院 顶层全局系统化 2026-12-25 苏摩111]

解决瓶颈: state_refresh每7min运行，价格突破关键位时最大延迟7min
本脚本: 每5min只更新价格/Taker/OI三个高频字段，不跑全量分析

设计原则:
  - 只刷新变化快的字段: price/taker/oi/cvd/premium
  - 读写SSOT，不触碰state_refresh的完整流程
  - 检测价格穿越EQL/OB区域 → 写alert标记
  - 超轻量: 每次运行<3s，不阻塞主链
"""
import json, time, urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"


def _fetch(url: str):
    try:
        return json.loads(urllib.request.urlopen(url, timeout=6).read())
    except Exception:
        return {}


def fast_refresh(sym: str) -> dict:
    """
    轻量刷新三个高频字段到SSOT:
      price / taker_1h / oi_delta_1h / premium_pct
    同时检测价格穿越关键位，写 price_alert 标记
    """
    ticker = sym.upper() + "USDT"

    # ── 1. 实时价格 ──────────────────────────────────────
    px_r = _fetch(f"https://fapi.binance.com/fapi/v1/ticker/price?symbol={ticker}")
    px   = float(px_r.get("price", 0) or 0)
    if px <= 0:
        print(f"[fast_refresh] {sym}: 价格获取失败，跳过")
        return {}

    # ── 2. Taker比例（1H最新） ───────────────────────────
    tk_r = _fetch(f"https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={ticker}&period=1h&limit=1")
    taker = float(tk_r[-1].get("buySellRatio", 1.0)) if isinstance(tk_r, list) and tk_r else 1.0

    # ── 3. OI变化（1H） ──────────────────────────────────
    oi_r = _fetch(f"https://fapi.binance.com/futures/data/openInterestHist?symbol={ticker}&period=1h&limit=2")
    oi_delta = 0.0
    if isinstance(oi_r, list) and len(oi_r) >= 2:
        oi_now  = float(oi_r[-1].get("sumOpenInterest", 0) or 0)
        oi_prev = float(oi_r[0].get("sumOpenInterest",  0) or 0)
        oi_delta = round((oi_now - oi_prev) / max(oi_prev, 1) * 100, 3)

    # ── 4. Premium（Mark-Spot，FR方向预警） ──────────────
    prem_r = _fetch(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={ticker}")
    premium = 0.0
    if prem_r:
        mark  = float(prem_r.get("markPrice", 0)  or 0)
        index = float(prem_r.get("indexPrice", 0) or 0)
        premium = round((mark - index) / index * 100, 4) if index > 0 else 0.0

    # ── 5. 读SSOT，检测价格穿越关键位 ───────────────────
    ssot_path = DATA / f"brahma_ssot_{sym.lower()}.json"
    ssot = {}
    if ssot_path.exists():
        try:
            ssot = json.loads(ssot_path.read_text())
        except Exception:
            pass

    eql    = float(ssot.get("eql_lo",    0) or 0)
    ob4h_lo= float(ssot.get("ob_4h_bull_lo", 0) or 0)
    ob4h_hi= float(ssot.get("ob_4h_bull_hi", 0) or 0)
    gex_zf = float(ssot.get("gex_zero_flip", 0) or ssot.get("zero_flip", 0) or 0)
    prev_px= float(ssot.get("price", px) or px)

    # 穿越检测
    alerts = []
    if eql > 0 and prev_px > eql and px <= eql:
        alerts.append(f"EQL${eql:,.0f}被穿越↓ 触发A候选")
    if ob4h_lo > 0 and prev_px > ob4h_lo and px <= ob4h_lo:
        alerts.append(f"4H Bull OB${ob4h_lo:,.0f}被触及 触发C候选")
    if gex_zf > 0 and prev_px < gex_zf and px >= gex_zf:
        alerts.append(f"GEX ZeroFlip${gex_zf:,.0f}突破↑ 做市商翻正")
    if gex_zf > 0 and prev_px >= gex_zf and px < gex_zf:
        alerts.append(f"GEX ZeroFlip${gex_zf:,.0f}跌破↓ 做市商翻负")

    # ── 6. 写回SSOT（只更新高频字段） ───────────────────
    ssot["price"]       = px
    ssot["taker_1h"]    = taker
    ssot["oi_delta_1h"] = oi_delta
    ssot["premium_pct"] = premium
    ssot["fast_refresh_ts"] = time.time()
    if alerts:
        ssot["price_alert"] = "|".join(alerts)
        ssot["price_alert_ts"] = time.time()
    elif "price_alert_ts" in ssot:
        # alert超过30min自动清除
        if time.time() - float(ssot.get("price_alert_ts", 0)) > 1800:
            ssot.pop("price_alert", None)
            ssot.pop("price_alert_ts", None)

    try:
        ssot_path.write_text(json.dumps(ssot, ensure_ascii=False))
    except Exception as e:
        print(f"[fast_refresh] {sym}: 写SSOT失败: {e}")
        return {}

    result = {
        "sym": sym.upper(), "price": px,
        "taker": taker, "oi_delta": oi_delta, "premium": premium,
        "alerts": alerts, "ts": time.time(),
    }

    # 控制台输出
    alert_str = f" ⚡{'|'.join(alerts)}" if alerts else ""
    print(f"[fast_refresh] {sym} ${px:,.2f} Taker={taker:.3f} OI{oi_delta:+.3f}% Prem={premium:+.4f}%{alert_str}")

    return result


def run():
    """主入口：BTC+ETH并行快速刷新"""
    import concurrent.futures as cf
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(fast_refresh, s): s for s in ["BTC", "ETH"]}
        results = {}
        for fut, sym in futures.items():
            try:
                results[sym] = fut.result(timeout=10)
            except Exception as e:
                print(f"[fast_refresh] {sym} err: {e}")
                results[sym] = {}
    elapsed = time.time() - t0
    return results


if __name__ == "__main__":
    run()

# [P0-StochFix 2027-01-02 苏摩111] 补全缺失字段 stochrsi_k_1h
try:
    import json as _jf, requests as _rqf, time as _tf
    from pathlib import Path as _Pf
    _BASE_F = "https://fapi.binance.com/fapi/v1"
    for _sf_sym in ['BTC','ETH']:
        _sf_st_p = _Pf(__file__).parent.parent / 'data' / f'brahma_state_{_sf_sym.lower()}.json'
        if not _sf_st_p.exists(): continue
        _sf_st = _jf.loads(_sf_st_p.read_text())
        if _sf_st.get('stochrsi_k_1h'): continue  # 已有跳过
        # 实时计算stochrsi_k_1h
        _kl = _rqf.get(f"{_BASE_F}/klines?symbol={_sf_sym}USDT&interval=1h&limit=25", timeout=5).json()
        if isinstance(_kl, list) and len(_kl) >= 17:
            _c = [float(k[4]) for k in _kl]
            # RSI
            def _sr(arr, n=14):
                g=[max(arr[i]-arr[i-1],0) for i in range(1,len(arr))]
                l=[max(arr[i-1]-arr[i],0) for i in range(1,len(arr))]
                ag=sum(g[:n])/n; al=sum(l[:n])/n
                for i in range(n,len(g)): ag=(ag*(n-1)+g[i])/n; al=(al*(n-1)+l[i])/n
                return 100-(100/(1+ag/(al+1e-9)))
            _rs=[_sr(_c[:i+1]) for i in range(14,len(_c))]
            if len(_rs)>=3:
                mn,mx=min(_rs[-3:]),max(_rs[-3:])
                _k=((_rs[-1]-mn)/(mx-mn+1e-9))*100 if mx>mn else (100.0 if _rs[-1]>=70 else 0.0)
                _sf_st['stochrsi_k_1h'] = round(_k, 1)
                _sf_st_p.write_text(_jf.dumps(_sf_st))
                print(f'[StochFix] {_sf_sym} stochrsi_k_1h={round(_k,1)} 补全✅')
except Exception as _e:
    print(f'[StochFix] 跳过: {_e}')
# [P0-StochFix END]

# [P0-AutoCouncil 2027-01-01 苏摩111] AI议会自动刷新
# 检测aa_age>2H → 自动触发brahma_94d_engine.py
try:
    import subprocess as _sp
    _aa = Path(__file__).parent.parent / 'data' / 'auto_analysis_latest.json'
    _aa_age = 999
    if _aa.exists():
        try:
            _d = json.loads(_aa.read_text())
            _ts = float(_d.get('ts') or _d.get('timestamp') or 0)
            if _ts > 0: _aa_age = (time.time() - _ts) / 3600
        except: pass
    if _aa_age > 2.0:
        print(f'[AutoCouncil] 议会裁决过期{_aa_age:.1f}H > 2H 自动触发94d引擎...')
        import subprocess as subprocess  # noqa
        _sp.Popen(
            ['python3', str(Path(__file__).parent / 'brahma_94d_engine.py')],
            stdout=open(Path(__file__).parent.parent / 'logs' / 'auto_council.log', 'ab'),
            stderr=subprocess.STDOUT,
            start_new_session=True
        )
    else:
        print(f'[AutoCouncil] 议会新鲜 age={_aa_age:.1f}H ✅')
except Exception as _e:
    print(f'[AutoCouncil] 跳过: {_e}')
# [P0-AutoCouncil END]
