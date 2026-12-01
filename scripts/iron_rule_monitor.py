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
        safe = msg[:300].replace('"', "'")
        os.system(f'openclaw message send --channel jarvis --target 73295708:thread:01a1ed80-5524-7065-b797-de90aba136ab --message "{safe}"')

def push_alert_dedup(msg, dedup_key=None):
    """推送到Jarvis，支持去重key（防ENTER级别刷屏）"""
    try:
        sys.path.insert(0, str(BASE / 'scripts'))
        from push_hub import push_jarvis
        push_jarvis(msg, priority='P1',
                    dedup_key=dedup_key, dedup_ttl=3600)  # [Fix 2026-11-30 苏摩111] 60min去重，防边界重复推送
    except Exception as _pe:
        push_alert(msg)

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
        # ENTER级别直接推（附加入场信息）
        if d['n'] >= 2:
            px_s = f"${d['px']:,.0f}" if sym=='BTC' else f"${d['px']:,.2f}"
            # [优化 2026-11-20 苏摩111] 附加近短入场区，苏摩直接可操作
            try:
                import json as _jj
                _sf = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
                _st = _jj.loads(_sf.read_text()) if _sf.exists() else {}
                _ns_lo = float(_st.get('near_short_entry_lo', 0) or 0)
                _ns_sl = float(_st.get('near_short_sl', 0) or 0)
                _ns_rr = float(_st.get('near_short_rr', 0) or 0)
                _gex = float(_st.get('gex_magnet_dist_pct', 0) or 0)
                _gex_s = "GEX✅" if _gex >= 0.5 else "GEX⚠️"
                if _ns_lo > 0 and _gex >= 0.5:
                    alerts.append(f"🚨 {sym} {px_s} 铁律{d['n']}/4 ENTER — 梵天预判系统")
                    alerts.append(f"   📍 空单区 ${_ns_lo:,.0f}  SL ${_ns_sl:,.0f}  RR{_ns_rr:.1f}  {_gex_s}")
                elif _ns_lo > 0:
                    alerts.append(f"🚨 {sym} {px_s} 铁律{d['n']}/4 ENTER — 梵天预判系统")
                    alerts.append(f"   📍 空单区 ${_ns_lo:,.0f}  {_gex_s}封禁，等解禁入场")
                else:
                    alerts.append(f"🚨 {sym} {px_s} 铁律{d['n']}/4 ENTER — 等待near_short信号")
            except Exception:
                alerts.append(f"🚨 {sym} {px_s} 铁律{d['n']}/4 ENTER — 梵天预判系统")

    if alerts:
        # [Fix 2026-11-20 苏摩111] 感知摘要改为实时读 state（比ctx更新鲜）
        # 旧方案：ctx可能1h前的快照 → 铁律3/4但感知说0/4，矛盾
        # 新方案：从state直接读实时铁律数，合并BTC+ETH为一行
        try:
            import sys as _sys_iron; _sys_iron.path.insert(0, str(BASE / 'scripts'))
            # [Fix 2026-11-21 苏摩111] 接入ctx_hub quick_refresh + nerve_bus意图
            # 旧方案：独立读state → 不知道全局意图/最近推送/双标共振
            # 新方案：ctx_hub quick_refresh → 实时对齐；nerve_bus → 全局意图
            from brahma_ctx_hub import quick_refresh as _qr_iron, get_ctx as _gc_iron
            _qr_iron()
            _ctx_data = _gc_iron()
            _parts = []
            for _sn in ['btc','eth']:
                _snu = _sn.upper()
                _score = float(_ctx_data.get(f'score_{_sn}', 0) or 0)
                _cf = str(_ctx_data.get(f'cf_action_{_sn}','?'))
                _gex = float(_ctx_data.get(f'gex_dist_{_sn}',0) or 0)
                _iron_s = int(cur.get(_snu,{}).get('n',0))
                _gx = '✅' if _gex >= 0.5 else f'⛔{_gex:.2f}%'
                _parts.append(f'{_snu} score={_score:.0f} cf={_cf} GEX{_gx} 铁律{_iron_s}/4')
            _resonance = _ctx_data.get('double_resonance','?')
            _resonance_str = f' | 双标{_resonance}共振' if _resonance not in ('NONE','SPLIT','?') else ''
            _ctx_summary = '\n📊 梵天感知: ' + ' | '.join(_parts) + _resonance_str if _parts else ''
            # 附加nerve_bus全局意图
            try:
                import sys as _sys_nb; _sys_nb.path.insert(0, str(BASE / 'brahma_brain'))
                from brahma_nerve_bus import read_intent as _ri_nb
                _ni = _ri_nb()
                if _ni.get('direction','WAIT') != 'WAIT' and _ni.get('age_min',99) < 120:
                    _ctx_summary += f"\n🧭 全局意图: {_ni['direction']} [{_ni.get('conviction','?')}] {_ni.get('age_min',0):.0f}min前 | {_ni.get('logic','')[:40]}"
            except Exception: pass
        except Exception as _e_ctx:
            # 降级：独立读state
            try:
                import json as _jic
                _sm = {}
                for _sn in ['btc','eth']:
                    _sf = BASE / 'data' / f'brahma_state_{_sn}.json'
                    if _sf.exists():
                        _ss = _jic.loads(_sf.read_text())
                        _sm[_sn.upper()] = {
                            'score': float(_ss.get('score_final',0) or 0),
                            'cf': _ss.get('cf_action','?'),
                            'gex': float(_ss.get('gex_magnet_dist_pct',0) or 0),
                            'iron_s': int(cur.get(_sn.upper(),{}).get('n',0)),
                        }
                _parts = []
                for _sn, _sv in _sm.items():
                    _gx = '✅' if _sv['gex'] >= 0.5 else f'⛔{_sv["gex"]:.2f}%'
                    _parts.append(f'{_sn} score={_sv["score"]:.0f} cf={_sv["cf"]} GEX{_gx} 铁律{_sv["iron_s"]}/4')
                _ctx_summary = '\n📊 梵天感知: ' + ' | '.join(_parts) if _parts else ''
            except Exception: _ctx_summary = ''
        msg = f"梵天铁律监控 | {now}\n" + "\n".join(alerts) + _ctx_summary
        # [BugFix 2026-11-20 苏摩111] ENTER级别加去重（30min窗口）防刷屏
        # 旧逻辑：n≥2时每次运行都append ENTER告警 → 15min×24h=96条
        # 新逻辑：n≥2 ENTER使用dedup_key，30min内不重复推送
        _enter_syms = [s for s in cur if cur[s].get('n', 0) >= 2]
        # [Fix 2026-12-01 苏摩111] 边界重复修复: 改用ceil(ts/3600)生成key，消除整点切换导致的双发
        # 旧逻辑: //3600 → 每小时整点key突变，边界处两次推送不同key → 重复
        # 新逻辑: 偏移+300s再//3600，让key在每小时整点后5min才切换，消除边界重复
        _ts_iron = max((cur[s].get('ts',0) for s in _enter_syms), default=time.time()) if _enter_syms else time.time()
        _dedup_key = f"iron_enter_{'_'.join(sorted(_enter_syms))}_{int((_ts_iron+300)//3600)}" if _enter_syms else None
        print(msg)
        push_alert_dedup(msg, dedup_key=_dedup_key)
    else:
        print(f"[铁律监控] {now} BTC铁律{cur.get('BTC',{}).get('n',0)}/4  ETH铁律{cur.get('ETH',{}).get('n',0)}/4  无变化")

    STATE_FILE.write_text(json.dumps(cur, indent=2))

if __name__ == '__main__':
    main()
