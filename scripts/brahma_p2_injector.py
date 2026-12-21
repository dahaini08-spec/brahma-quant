"""
brahma_p2_injector.py — P2维度系统化注入主链SSOT
[梵天300-P2融合 2026-12-11 苏摩111]

解决根因: P2维度各自独立运行，从未系统化写入SSOT主链
本模块一次性计算全部P2维度并写入SSOT，使主链分析完整融合

融合维度:
  P0: 5层清算密集带 (brahma_liq_map)
  P1: StochRSI 1H/4H / OI多周期 / 清算摘要
  P2: BOS/CHOCH结构突破 / ToxicFlow近似 / MacroGuard大周期

接入位置: brahma-event-trigger每5min调用链路末尾
  regime_live → core_data → signal_live → p2_injector → publisher
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE / 'scripts'))


def inject_all(sym: str) -> dict:
    """[Fix-P2-Parallel 2026-12-12 苏摩111]
    并行计算所有P2维度并写入SSOT
    旧: StochRSI→OI→SMC→Toxic串行 1.2s+
    新: 四组并行计算 ~0.4s
    """
    import concurrent.futures
    from brahma_vip_ssot import read_ssot, write_ssot
    import brahma_indicators_plus as ip
    import brahma_smc_structure as smc
    import brahma_liq_map as lm
    import importlib
    importlib.reload(ip)
    importlib.reload(smc)

    ssot = read_ssot(sym)
    updates = {}

    # ── P0: 5层清算密集带 ───────────────────────
    try:
        lm_data = json.loads((BASE / 'data' / 'brahma_liq_map.json').read_text())
        sym_lm = lm_data.get(sym, {})
        updates['liq_layers_up'] = sym_lm.get('up', [])[:5]
        updates['liq_layers_dn'] = sym_lm.get('dn', [])[:5]
        updates['liq_map_card']  = sym_lm.get('card', '')
        updates['nearest_liq_up'] = sym_lm.get('nearest_up', {})
        updates['nearest_liq_dn'] = sym_lm.get('nearest_dn', {})
    except Exception as e:
        print(f'[p2_injector] {sym} liq_map err: {e}')

    # ── P1+P2 并行计算（[Fix-P2-Parallel 2026-12-12 苏摩111]）─────────
    # 旧串行 1.2s+ → 并行 ~0.4s
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        fs = ex.submit(ip.calc_stoch_rsi, sym, '1h')
        fs4 = ex.submit(ip.calc_stoch_rsi, sym, '4h')
        foi = ex.submit(ip.calc_oi_trend, sym)
        fsmc4 = ex.submit(smc.analyze_structure, sym, '4h', 60)
        fsmc1 = ex.submit(smc.analyze_structure, sym, '1h', 80)
        ftox = ex.submit(ip.calc_toxic_score, sym)
        fob = ex.submit(smc.analyze_ob_volume, sym, '4h', 60)
        fsmt4 = ex.submit(smc.calc_smt_divergence, '4h', 20) if sym=='BTC' else None
        fsmt1 = ex.submit(smc.calc_smt_divergence, '1d', 10) if sym=='BTC' else None

        try:
            s1h = fs.result(timeout=10); s4h = fs4.result(timeout=10)
            updates['stoch_rsi_1h']    = s1h.get('stoch_rsi', 50)
            updates['stoch_rsi_4h']    = s4h.get('stoch_rsi', 50)
            updates['stoch_signal_1h'] = s1h.get('signal', 'NEUTRAL')
            updates['stoch_signal_4h'] = s4h.get('signal', 'NEUTRAL')
        except Exception as e: print(f'[p2_injector] {sym} stoch err: {e}')

        try:
            oi = foi.result(timeout=10)
            updates['oi_consensus'] = oi.get('consensus','MIXED')
            updates['oi_15m_chg']   = oi.get('15m',{}).get('chg',0)
            updates['oi_1h_chg']    = oi.get('1h',{}).get('chg',0)
            updates['oi_4h_chg']    = oi.get('4h',{}).get('chg',0)
            # [Fix-OIConsensusRealtime 2026-12-14 苏摩111]
            # 根因: oi.consensus可能缓存旧数据 导致ADD_LONG vs 实时全负矛盾
            # 修复: 用实时chg值重新计算共识
            _c15 = updates['oi_15m_chg']
            _c1h = updates['oi_1h_chg']
            _c4h = updates['oi_4h_chg']
            _pos = sum(1 for v in [_c15,_c1h,_c4h] if v > 0.1)
            _neg = sum(1 for v in [_c15,_c1h,_c4h] if v < -0.1)
            if _pos >= 2:   updates['oi_consensus'] = 'ADD_LONG'
            elif _neg >= 2: updates['oi_consensus'] = 'UNWIND'
            else:           updates['oi_consensus'] = 'MIXED'
        except Exception as e: print(f'[p2_injector] {sym} oi err: {e}')

        try:
            r4h = fsmc4.result(timeout=10); r1h = fsmc1.result(timeout=10)
            updates['smc_bos_4h']   = r4h.get('bos_dir','NONE')
            updates['smc_choch_4h'] = r4h.get('choch_dir','NONE')
            updates['smc_bias_4h']  = r4h.get('structure_bias','NEUTRAL')
            updates['smc_bos_1h']   = r1h.get('bos_dir','NONE')
            updates['smc_choch_1h'] = r1h.get('choch_dir','NONE')
            updates['smc_bias_1h']  = r1h.get('structure_bias','NEUTRAL')
            updates['smc_last_sh']  = r4h.get('last_sh',0)
            updates['smc_last_sl']  = r4h.get('last_sl',0)
            updates['smc_hh_count'] = r4h.get('hh_count',0)
            updates['smc_ll_count'] = r4h.get('ll_count',0)
        except Exception as e: print(f'[p2_injector] {sym} smc err: {e}')

        try:
            tox = ftox.result(timeout=10)
            updates['toxic_score']  = tox.get('toxic_score',0)
            updates['toxic_level']  = tox.get('level','')
            updates['toxic_signal'] = tox.get('signal','NORMAL')
            updates['toxic_oi']     = tox.get('oi_score',0)
            updates['toxic_taker']  = tox.get('taker_score',0)
            updates['toxic_cvd']    = tox.get('cvd_score',0)
        except Exception as e: print(f'[p2_injector] {sym} toxic err: {e}')

        try:
            ob = fob.result(timeout=10)
            updates['ob_vol_strong'] = [o for o in ob if o['quality']=='STRONG'][:2]
            updates['ob_vol_weak']   = [o for o in ob if o['quality']=='WEAK'][:2]
            updates['ob_vol_count']  = len(ob)
        except Exception as e: print(f'[p2_injector] {sym} ob err: {e}')

        if sym == 'BTC' and fsmt4:
            try:
                smt4 = fsmt4.result(timeout=10); smt1 = fsmt1.result(timeout=10)
                updates['smt_4h']          = smt4.get('smt','NONE')
                updates['smt_4h_strength'] = smt4.get('strength',0)
                updates['smt_4h_desc']     = smt4.get('desc','')
                updates['smt_1d']          = smt1.get('smt','NONE')
            except Exception as e: print(f'[p2_injector] SMT err: {e}')

    # ── D6 LSR三层 + D10 lock_src ─────────────────
    # [Fix-SSOT-D6D10 2026-12-12 苏摩111]
    # D6 LSR三层未写SSOT / D10 lock_src每次覆盖
    try:
        import urllib.request as _ur
        def _f(u): return json.loads(_ur.urlopen(u,timeout=5).read())
        top = _f(f'https://fapi.binance.com/futures/data/topLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=1')
        pos = _f(f'https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol={sym}USDT&period=1h&limit=1')
        ret = _f(f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio?symbol={sym}USDT&period=1h&limit=1')
        updates['lsr_top_account'] = round(float(top[0]['longAccount'])*100, 1)
        updates['lsr_top_position']= round(float(pos[0]['longAccount'])*100, 1)
        updates['lsr_retail']      = round(float(ret[0]['longAccount'])*100, 1)
        updates['lsr_divergence']  = round(updates['lsr_top_account']-updates['lsr_retail'], 1)
    except Exception as e:
        print(f'[p2_injector] {sym} LSR err: {e}')

    # D10 lock_src 从当前SSOT继承（signal_live已写，p2不覆盖）
    if ssot.get('lock_src') and 'lock_src' not in updates:
        updates['lock_src'] = ssot['lock_src']

    # [Fix-SSOTCoreData 2026-12-13 苏摩111] core_data字段补入SSOT
    try:
# [P2 brahma_core已删除 2026-12-21 苏摩111]         from brahma_core_data import read_core
# 以下import已降级: brahma_core功能已由read_analysis/state_refresh替代
        cd = read_core(sym)
        if cd:
            for field in ['fr_now','lsr_top_acct','oi_chg_1h','taker_now',
                          'cvd_1h','cvd_4h','lsr_retail','rsi_1w']:
                if field not in updates and cd.get(field) not in [None,'']:
                    updates[field] = cd[field]
    except Exception as e:
        print(f'[p2_injector] {sym} core_data合并失败: {e}')

    # [Fix-SSOTRsi1h 2026-12-13 苏摩111] rsi_1h从实时state读取写入SSOT
    try:
        sym_low = sym.lower()
        state_file = BASE / 'data' / f'brahma_state_{sym_low}.json'
        if state_file.exists():
            st = json.loads(state_file.read_text())
            for rf in ['rsi_1h','rsi_4h','rsi_1d','rsi_15m']:
                if rf not in updates and st.get(rf) not in [None,'',0]:
                    updates[rf] = round(float(st[rf]), 1)
    except Exception as e:
        print(f'[p2_injector] {sym} rsi合并失败: {e}')

    # ── 写入SSOT ───────────────────────────────
    ssot.update(updates)
    write_ssot(sym, ssot, source='p2_injector')

    # ── 多所至算增强层 [Fix-MultiEx 2026-12-13 苏摩111] ──
    try:
        from brahma_multiex_liq import aggregate_oi
        mx = aggregate_oi(sym)
        ssot['multiex_bybit_oi']  = mx.get('bybit_oi_usd', 0)
        ssot['multiex_bybit_chg'] = mx.get('bybit_oi_1h_chg', 0)
        ssot['multiex_consensus'] = mx.get('multiex_consensus', 'MIXED')
        ssot['multiex_coverage']  = mx.get('coverage', 1)
        write_ssot(sym, ssot, source='p2_multiex')
    except Exception as _mex:
        pass  # 多所失败不阻断主链

    # ── L2订单簿+鲸鱼融合层 [Fix-MainChain5Step 2026-12-14 苏摩111] ──
    # 授权分析层读取实时L2深度+鲸鱼指标，写入SSOT
    try:
        from brahma_orderbook import read_orderbook
        ob_data = read_orderbook(sym)
        if ob_data:
            d1 = ob_data.get('depth', {}).get('1.0pct', {})
            d05 = ob_data.get('depth', {}).get('0.5pct', {})
            bid_wall = ob_data.get('top_buy_wall', {})
            ask_wall = ob_data.get('top_sell_wall', {})
            ssot['l2_obi']           = round((d05.get('ratio',1)-1)/(d05.get('ratio',1)+1)*100, 1) if d05.get('ratio') else 0
            ssot['l2_bid_wall']      = bid_wall.get('price', 0)
            ssot['l2_ask_wall']      = ask_wall.get('price', 0)
            ssot['l2_bid_wall_qty']  = bid_wall.get('qty', 0)
            ssot['l2_ask_wall_qty']  = ask_wall.get('qty', 0)
            ssot['l2_depth_ratio_1'] = d1.get('ratio', 1.0)  # 1%内买卖比
            ssot['l2_ob_signal']     = ob_data.get('ob_signal', 'BALANCED')
            ssot['l2_n_buy_walls']   = ob_data.get('n_buy_walls', 0)
            ssot['l2_n_sell_walls']  = ob_data.get('n_sell_walls', 0)
            ssot['l2_age_min']       = round((time.time() - float(ob_data.get('ts', time.time())))/60, 1)
            write_ssot(sym, ssot, source='p2_l2')
            print(f'[p2_injector] {sym} L2注入: OBI={ssot["l2_obi"]:+.1f}% '
                  f'ob={ssot["l2_ob_signal"]} '
                  f'买墙={bid_wall.get("qty",0):.0f} 卖墙={ask_wall.get("qty",0):.0f}')
        else:
            print(f'[p2_injector] {sym} L2订单簿过期（>10min），跳过')
    except Exception as _l2:
        print(f'[p2_injector] {sym} L2融合失败: {_l2}')

    try:
        from brahma_whale_tracker import read_whale
        wh_data = read_whale(sym)
        if wh_data:
            ssot['whale_signal']     = wh_data.get('whale_signal', 'NEUTRAL')
            ssot['whale_score']      = wh_data.get('score', 0)
            ssot['whale_oi_chg']     = wh_data.get('oi_chg_1h', 0)
            ssot['whale_fr_now']     = wh_data.get('fr_now', 0)
            write_ssot(sym, ssot, source='p2_whale')
            print(f'[p2_injector] {sym} 鲸鱼注入: signal={ssot["whale_signal"]} '
                  f'score={ssot["whale_score"]} oi_chg={ssot["whale_oi_chg"]:+.3f}%')
    except Exception as _wh:
        print(f'[p2_injector] {sym} 鲸鱼融合失败: {_wh}')

    fmt = 0 if sym == 'BTC' else 2
    px  = float(ssot.get('price', 0) or 0)
    print(f'[p2_injector] {sym} ✅ 注入完成')
    print(f'  Stoch4H={updates.get("stoch_rsi_4h")} {updates.get("stoch_signal_4h")}')
    print(f'  TOXIC={updates.get("toxic_score")} {updates.get("toxic_level")}')
    print(f'  SMC_4H: {updates.get("smc_bias_4h")} BOS={updates.get("smc_bos_4h")} CHOCH={updates.get("smc_choch_4h")}')
    print(f'  OI共识={updates.get("oi_consensus")} liq_up={len(updates.get("liq_layers_up",[]))}层')

    return updates


def run_all() -> dict:
    """注入BTC+ETH全部P2维度"""
    results = {}
    for sym in ['BTC', 'ETH']:
        try:
            results[sym] = inject_all(sym)
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f'[p2_injector] {sym} FAILED: {e}')
    return results


if __name__ == '__main__':
    run_all()
