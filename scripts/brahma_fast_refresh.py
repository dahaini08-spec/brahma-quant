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

# [P0-FieldPatch 2027-01-02 苏摩111] 9个缺失字段批量补全
# 追责: S1/#3 S2/#11 S6/#14 S7/#3 S8/#17
try:
    import json as _jp, requests as _rjp, time as _tjp
    from pathlib import Path as _Pjp
    _BASE_JP = "https://fapi.binance.com/fapi/v1"
    _FBAS_JP = "https://fapi.binance.com/futures/data"

    def _rsi_jp(c, n=14):
        if len(c)<n+2: return 50.0
        g=[max(c[i]-c[i-1],0) for i in range(1,len(c))]
        l=[max(c[i-1]-c[i],0) for i in range(1,len(c))]
        ag=sum(g[:n])/n; al=sum(l[:n])/n
        for i in range(n,len(g)): ag=(ag*(n-1)+g[i])/n; al=(al*(n-1)+l[i])/n
        return round(100-(100/(1+ag/(al+1e-9))),1)

    def _stochrsi_jp(c, n=14):
        rs=[_rsi_jp(c[:i+1]) for i in range(n,len(c))]
        if len(rs)<3: return 50.0
        mn,mx=min(rs[-3:]),max(rs[-3:])
        k=((rs[-1]-mn)/(mx-mn+1e-9))*100 if mx>mn else (100.0 if rs[-1]>=70 else 0.0)
        return round(k,1)

    for _sf in ['BTC','ETH']:
        _sp = _Pjp(__file__).parent.parent / 'data' / f'brahma_state_{_sf.lower()}.json'
        if not _sp.exists(): continue
        _st = _jp.loads(_sp.read_text())
        _S  = _sf+'USDT'
        _px = float(_rjp.get(f"{_BASE_JP}/ticker/price?symbol={_S}",timeout=4).json()['price'])
        _changed = False

        # S1: stochrsi 4H
        if not _st.get('stochrsi_k_4h'):
            _kl = _rjp.get(f"{_BASE_JP}/klines?symbol={_S}&interval=4h&limit=30",timeout=4).json()
            if isinstance(_kl,list) and len(_kl)>=17:
                _c=[float(k[4]) for k in _kl]
                _st['stochrsi_k_4h'] = _stochrsi_jp(_c)
                _changed=True

        # S2: liq_above / liq_below
        if not _st.get('liq_above'):
            try:
                _dep = _rjp.get(f"{_BASE_JP}/depth?symbol={_S}&limit=500",timeout=4).json()
                _bids=[[float(p),float(q)] for p,q in _dep.get('bids',[])]
                _asks=[[float(p),float(q)] for p,q in _dep.get('asks',[])]
                _st['liq_above']=round(sum(p*q for p,q in _asks if _px<p<=_px*1.05)/1e6,2)
                _st['liq_below']=round(sum(p*q for p,q in _bids if _px*0.95<=p<_px)/1e6,2)
                _changed=True
            except: pass

        # S6: lsr_top_account / lsr_top_position
        if not _st.get('lsr_top_account'):
            try:
                _acc=_rjp.get(f"{_FBAS_JP}/topLongShortAccountRatio?symbol={_S}&period=1h&limit=1",timeout=4).json()
                _pos=_rjp.get(f"{_FBAS_JP}/topLongShortPositionRatio?symbol={_S}&period=1h&limit=1",timeout=4).json()
                if _acc: _st['lsr_top_account']=round(float(_acc[0]['longAccount']),4)
                if _pos: _st['lsr_top_position']=round(float(_pos[0]['longAccount']),4)
                _changed=True
            except: pass

        # S7: ob_4h_bull_lo/hi (fallback from existing ob fields)
        if not _st.get('ob_4h_bull_lo'):
            _ob_lo = _st.get('ob_4h_lo') or _st.get('ob_4h_bear_lo') or 0
            _ob_hi = _st.get('ob_4h_hi') or _st.get('ob_4h_bear_hi') or 0
            if _ob_lo: _st['ob_4h_bull_lo']=float(_ob_lo); _changed=True
            if _ob_hi: _st['ob_4h_bull_hi']=float(_ob_hi); _changed=True

        # S8: iv_30d 估算
        if not _st.get('iv_30d'):
            _atr=float(_st.get('atr_1h',0) or 0)
            if _atr and _px: _st['iv_30d']=round(_atr/_px*100*(365**0.5),1); _changed=True

        if _changed:
            _sp.write_text(_jp.dumps(_st, ensure_ascii=False))
            print(f'[FieldPatch] {_sf} 字段补全✅')
except Exception as _ep:
    print(f'[FieldPatch] 跳过: {_ep}')
# [P0-FieldPatch END]

# [P0-OBStability 2027-01-02 苏摩111] 买墙稳定性追踪+OI转向检测
try:
    import json as _jt, time as _tt, requests as _rt
    from pathlib import Path as _Pt
    _BASE_T = "https://fapi.binance.com/fapi/v1"
    _FBAS_T = "https://fapi.binance.com/futures/data"
    _hist_p = _Pt(__file__).parent.parent / 'data' / 'ob_stability_hist.json'
    _hist = _jt.loads(_hist_p.read_text()) if _hist_p.exists() else {'BTC':[],'ETH':[]}
    for _sf in ['BTC','ETH']:
        _S = _sf+'USDT'
        _dep = _rt.get(f"{_BASE_T}/depth?symbol={_S}&limit=500",timeout=5).json()
        _bids = [[float(a),float(b)] for a,b in _dep.get('bids',[])]
        _asks = [[float(a),float(b)] for a,b in _dep.get('asks',[])]
        _bw   = sorted(_bids,key=lambda x:-x[0]*x[1])
        _aw   = sorted(_asks,key=lambda x:-x[0]*x[1])
        _bid_w1_usd = _bw[0][0]*_bw[0][1]/1e6 if _bw else 0
        _ask_w1_usd = _aw[0][0]*_aw[0][1]/1e6 if _aw else 0
        _now = _tt.time()
        _hist[_sf].append({'ts':_now,'bid_w1':_bid_w1_usd,'ask_w1':_ask_w1_usd})
        _hist[_sf] = _hist[_sf][-10:]  # 保留最近10次
        # OI15M连续转向检测
        _oi_r = _rt.get(f"{_FBAS_T}/openInterestHist?symbol={_S}&period=15m&limit=4",timeout=5).json()
        _oi_vals = []
        if _oi_r and len(_oi_r)>=3:
            for i in range(len(_oi_r)-1):
                _v0=float(_oi_r[i]['sumOpenInterestValue']); _v1=float(_oi_r[i+1]['sumOpenInterestValue'])
                _oi_vals.append((_v0-_v1)/(_v1+1)*100)
        _oi_declining = all(v < 0 for v in _oi_vals[-2:]) if len(_oi_vals)>=2 else False
        # 买墙稳定性（连续3次>$2M）
        _recent = _hist[_sf][-3:]
        _wall_stable = len(_recent)>=3 and all(e['bid_w1']>2.0 for e in _recent)
        # 写入state
        _sp = _Pt(__file__).parent.parent / 'data' / f'brahma_state_{_sf.lower()}.json'
        if _sp.exists():
            _st = _jt.loads(_sp.read_text())
            _st['ob_bid_wall_stable'] = _wall_stable
            _st['oi_15m_declining']   = _oi_declining
            _st['ob_bid_wall_1_usd']  = round(_bid_w1_usd,3)
            _st['ob_ask_wall_1_usd']  = round(_ask_w1_usd,3)
            _sp.write_text(_jt.dumps(_st,ensure_ascii=False))
        _status = f"wall_stable={_wall_stable}(${_bid_w1_usd:.2f}M) oi_declining={_oi_declining}"
        print(f'[OBStability] {_sf}: {_status}')
    _hist_p.write_text(_jt.dumps(_hist,ensure_ascii=False))
except Exception as _et:
    print(f'[OBStability] 跳过: {_et}')
# [P0-OBStability END]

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
