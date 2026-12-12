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
    """计算所有P2维度并写入SSOT"""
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

    # ── P1: StochRSI + OI多周期 ─────────────────
    try:
        stoch_1h = ip.calc_stoch_rsi(sym, '1h')
        stoch_4h = ip.calc_stoch_rsi(sym, '4h')
        oi_trend = ip.calc_oi_trend(sym)
        updates['stoch_rsi_1h']   = stoch_1h.get('stoch_rsi', 50)
        updates['stoch_rsi_4h']   = stoch_4h.get('stoch_rsi', 50)
        updates['stoch_signal_1h']= stoch_1h.get('signal', 'NEUTRAL')
        updates['stoch_signal_4h']= stoch_4h.get('signal', 'NEUTRAL')
        updates['oi_consensus']   = oi_trend.get('consensus', 'MIXED')
        updates['oi_15m_chg']     = oi_trend.get('15m', {}).get('chg', 0)
        updates['oi_1h_chg']      = oi_trend.get('1h', {}).get('chg', 0)
        updates['oi_4h_chg']      = oi_trend.get('4h', {}).get('chg', 0)
    except Exception as e:
        print(f'[p2_injector] {sym} P1 err: {e}')

    # ── P2: BOS/CHOCH结构突破 ───────────────────
    try:
        smc_4h = smc.analyze_structure(sym, '4h', 60)
        smc_1h = smc.analyze_structure(sym, '1h', 80)
        updates['smc_bos_4h']    = smc_4h.get('bos_dir', 'NONE')
        updates['smc_choch_4h']  = smc_4h.get('choch_dir', 'NONE')
        updates['smc_bias_4h']   = smc_4h.get('structure_bias', 'NEUTRAL')
        updates['smc_bos_1h']    = smc_1h.get('bos_dir', 'NONE')
        updates['smc_choch_1h']  = smc_1h.get('choch_dir', 'NONE')
        updates['smc_bias_1h']   = smc_1h.get('structure_bias', 'NEUTRAL')
        updates['smc_last_sh']   = smc_4h.get('last_sh', 0)
        updates['smc_last_sl']   = smc_4h.get('last_sl', 0)
        updates['smc_hh_count']  = smc_4h.get('hh_count', 0)
        updates['smc_ll_count']  = smc_4h.get('ll_count', 0)
    except Exception as e:
        print(f'[p2_injector] {sym} BOS/CHOCH err: {e}')

    # ── SMT背离(只在BTC计算一次，共用) ────────────────
    if sym == 'BTC':
        try:
            smt_4h = smc.calc_smt_divergence('4h', 20)
            smt_1d = smc.calc_smt_divergence('1d', 10)
            updates['smt_4h']          = smt_4h.get('smt', 'NONE')
            updates['smt_4h_strength'] = smt_4h.get('strength', 0)
            updates['smt_4h_desc']     = smt_4h.get('desc', '')
            updates['smt_1d']          = smt_1d.get('smt', 'NONE')
        except Exception as e:
            print(f'[p2_injector] SMT err: {e}')

    # ── 成交量OB强度 ────────────────────────────
    try:
        ob_vol = smc.analyze_ob_volume(sym, '4h', 60)
        strong = [o for o in ob_vol if o['quality'] == 'STRONG']
        weak   = [o for o in ob_vol if o['quality'] == 'WEAK']
        updates['ob_vol_strong'] = strong[:2]  # 最多2个STRONG OB
        updates['ob_vol_weak']   = weak[:2]
        updates['ob_vol_count']  = len(ob_vol)
    except Exception as e:
        print(f'[p2_injector] {sym} OB_VOL err: {e}')

    # ── P2: ToxicFlow近似 ───────────────────────
    try:
        toxic = ip.calc_toxic_score(sym)
        updates['toxic_score']   = toxic.get('toxic_score', 0)
        updates['toxic_level']   = toxic.get('level', '')
        updates['toxic_signal']  = toxic.get('signal', 'NORMAL')
        updates['toxic_oi']      = toxic.get('oi_score', 0)
        updates['toxic_taker']   = toxic.get('taker_score', 0)
        updates['toxic_cvd']     = toxic.get('cvd_score', 0)
    except Exception as e:
        print(f'[p2_injector] {sym} ToxicFlow err: {e}')

    # ── 写入SSOT ───────────────────────────────
    ssot.update(updates)
    write_ssot(sym, ssot, source='p2_injector')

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
