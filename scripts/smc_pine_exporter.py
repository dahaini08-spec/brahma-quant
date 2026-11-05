#!/usr/bin/env python3
"""
[三仓库落地 P1 2026-11-05 苏摩111] SMC Pine Script导出器
SMC Marks仓库启发 → 梵天后端计算结果 → TradingView Pine Script可用格式

功能：
  - 从brahma_state读取FVG/OB/EQH/EQL/清算墙
  - 导出为 data/smc_pine_{btc,eth}.json
  - TradingView Pine Script可通过API读取并绘制

cron: */30 * * * * cd /root/.openclaw/workspace/trading-system && python3 scripts/smc_pine_exporter.py
"""
import json, time
from pathlib import Path

BASE = Path(__file__).parent.parent

def export_smc_for_sym(sym: str) -> dict:
    """
    梵天SMC数据 → Pine Script可用JSON
    包含：FVG + OB + EQH/EQL + 清算墙 + GEX磁铁
    """
    try:
        st = json.loads((BASE / f'data/brahma_state_{sym.lower()}.json').read_text())
    except Exception as e:
        return {'sym': sym, 'error': str(e)}

    extra   = st.get('extra', {}) or {}
    conf    = st.get('confluence', {}) or {}
    bd      = conf.get('breakdown', {}) or {}
    liq_snap = extra.get('liq_snap', {}) or {}

    # FVG数据（多周期，P1-⑤失效逻辑在state_refresh已处理）
    fvg_map = bd.get('_fvg_map', {}) or {}
    fvgs = []
    for tf, fvg_list in fvg_map.items():
        items = fvg_list if isinstance(fvg_list, list) else [fvg_list]
        for f in items:
            if not isinstance(f, dict): continue
            if f.get('filled'): continue
            fvgs.append({
                'tf':    tf,
                'type':  f.get('type', ''),        # BULL / BEAR
                'lo':    f.get('lo', 0),
                'hi':    f.get('hi', 0),
                'mid':   f.get('mid', 0),
                'filled': bool(f.get('filled', False)),
                'dist_pct': f.get('dist_pct', 0),
                'color': '#00e676' if f.get('type') == 'BULL' else '#ff4757',
            })

    # OB订单块（age<50且未穿越）
    ob_list = extra.get('ob_list', []) or []
    valid_obs = []
    for o in ob_list:
        if not isinstance(o, dict): continue
        age = int(o.get('age_bars', 99) or 99)
        if age < 50 and o.get('valid', True):
            valid_obs.append({
                'type':    o.get('type', ''),
                'lo':      o.get('lo', 0),
                'hi':      o.get('hi', 0),
                'age':     age,
                'color':   '#38bdf8' if o.get('type') == 'BULL' else '#f97316',
            })
    valid_obs = valid_obs[:5]  # 最近5个

    # 清算地图
    px = float(st.get('price', 0) or 0)
    liq_up  = float(st.get('liq_short', 0) or 0)
    liq_dn  = float(st.get('liq_long', 0) or 0)
    liq_5p  = float(liq_snap.get('liq_short_5pct', 0) or 0)
    liq_5p_dn = float(liq_snap.get('liq_long_5pct', 0) or 0)
    hl_50x  = float(liq_snap.get('hl_liq_50x_short', 0) or 0)
    hl_50x_l = float(liq_snap.get('hl_liq_50x_long', 0) or 0)

    result = {
        'symbol':       sym.upper(),
        'price':        px,
        'ts':           time.time(),
        'ts_str':       time.strftime('%H:%M UTC', time.gmtime()),
        # FVG
        'fvgs':         fvgs,
        'fvg_count':    len(fvgs),
        # OB
        'valid_obs':    valid_obs,
        'ob_count':     len(valid_obs),
        # 清算地图（Pine最重要的层）
        'liq_wall_up':  liq_up,    # 清算墙（做空止损密集）
        'liq_pool_dn':  liq_dn,    # 清算池（做多止损密集）
        'liq_5pct_up':  liq_5p,    # 5%空头清算区
        'liq_5pct_dn':  liq_5p_dn, # 5%多头清算区
        'hl_liq_up':    hl_50x,    # HL 50x空头清算
        'hl_liq_dn':    hl_50x_l,  # HL 50x多头清算
        'liq_breached': bool(st.get('liq_wall_breached', False)),
        # GEX磁铁
        'gex_zf':       float(st.get('gex_zf', 0) or 0),
        # v4.0字段
        'trend_day':    st.get('trend_day_type', ''),
        'oi_shock':     int(st.get('oi_shock_count_4h', 0) or 0),
        'wave_conf':    round(float(st.get('wave_confidence', 1.0) or 1.0), 2),
        # 关键价位（Pine直接用）
        'atr_1h':       float(st.get('atr_1h', 0) or 0),
        'hurst':        float(st.get('hurst', 0.5) or 0.5),
        'regime':       st.get('regime', ''),
    }
    return result

def main():
    for sym in ['BTC', 'ETH']:
        data = export_smc_for_sym(sym)
        out_f = BASE / f'data/smc_pine_{sym.lower()}.json'
        out_f.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        print(f'[smc_pine] {sym}: {data.get("fvg_count",0)}个FVG, {data.get("ob_count",0)}个有效OB → {out_f.name}')
        if 'error' in data:
            print(f'[smc_pine] {sym} 错误: {data["error"]}')

if __name__ == '__main__':
    main()
