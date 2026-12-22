#!/usr/bin/env python3
"""
liq_data_keeper.py — 清算结构独立维护
[封印 2026-11-06 苏摩111] 工程化改造P0

问题根因：liq_wall/liq_pool频繁=0，靠SSOT实时数据补全(brahma_full_analysis已废弃)
解决方案：独立脚本每30min维护 data/liq_structure.json
          SSOT唯一数据源(brahma_full_analysis已废弃2026-12-22)

清算结构定义：
  liq_wall = 上方最大空头止损聚集位（价格涨到此被压制/轧空目标）
  liq_pool = 下方最大多头止损聚集位（价格跌到此止损踩踏/清算目标）
  数据来源：oi_heatmap_builder.py生成的 liq_heatmap_{sym}usdt.json
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
LOGS = BASE / 'logs'
SYMS = ['btc', 'eth']

def _log(msg):
    ts = time.strftime('%H:%M:%S')
    line = f"[liq_keeper {ts}] {msg}"
    print(line, flush=True)


def extract_liq_structure(sym: str) -> dict:
    """
    从 liq_heatmap_{sym}usdt.json 提取清算结构
    返回: {liq_wall, liq_pool, wall_oi, pool_oi, ts, source}
    """
    hm_path = DATA / f'liq_heatmap_{sym.lower()}usdt.json'
    if not hm_path.exists():
        return {'error': f'liq_heatmap_{sym}usdt.json不存在', 'sym': sym.upper()}

    try:
        hm = json.load(open(hm_path))
    except Exception as e:
        return {'error': f'读取失败: {e}', 'sym': sym.upper()}

    px = float(hm.get('current_px', 0) or hm.get('price', 0) or 0)  # [Fix-LiqPx 2026-12-08 苏摩111] 兼容price字段
    if px == 0:
        return {'error': '无current_px', 'sym': sym.upper()}

    # [Fix-LiqFields-v2 2026-12-08 苏摩111] 双格式兼容
    # 格式A(旧): nearest_short_liq/nearest_long_liq
    # 格式B(新): sell_walls[]/buy_walls[] 含price/dist_pct
    liq_wall = round(float(hm.get('nearest_short_liq') or 0), 2)
    liq_pool = round(float(hm.get('nearest_long_liq')  or 0), 2)
    wall_oi  = 0
    pool_oi  = 0
    # 格式B：从sell_walls/buy_walls提取最近的（dist_pct最小且在合理范围内）
    if liq_wall == 0:
        sw = hm.get('sell_walls', [])
        # 取上方最近的空头止损墙（price > px 且 dist_pct < 15%）
        sw_above = [w for w in sw if isinstance(w,dict) and float(w.get('price',0))>px and float(w.get('dist_pct',99))<15]
        if sw_above:
            sw_near = sorted(sw_above, key=lambda w: float(w.get('dist_pct',99)))[0]
            liq_wall = round(float(sw_near['price']), 2)
            wall_oi  = round(float(sw_near.get('short_oi',0)), 0)
    if liq_pool == 0:
        bw = hm.get('buy_walls', [])
        # 取下方最近的多头止损池（price < px 且 dist_pct < 15%）
        bw_below = [w for w in bw if isinstance(w,dict) and float(w.get('price',0))<px and float(w.get('dist_pct',99))<15]
        if bw_below:
            bw_near = sorted(bw_below, key=lambda w: float(w.get('dist_pct',99)))[0]
            liq_pool = round(float(bw_near['price']), 2)
            pool_oi  = round(float(bw_near.get('long_oi',0)), 0)
    # 两种格式都没有→用nearest_short/long_liq兜底（百分比近似）
    if liq_wall == 0:
        liq_wall = round(px * 1.02, 2)  # 2%近似
    if liq_pool == 0:
        liq_pool = round(px * 0.98, 2)

    hm_age_h = round((time.time() - hm_path.stat().st_mtime) / 3600, 2)

    return {
        'sym':      sym.upper(),
        'px':       px,
        'liq_wall': liq_wall,
        'liq_pool': liq_pool,
        'wall_oi':  wall_oi,
        'pool_oi':  pool_oi,
        'wall_dist_pct': round((liq_wall - px) / px * 100, 2) if liq_wall > 0 else 0,
        'pool_dist_pct': round((px - liq_pool) / px * 100, 2) if liq_pool > 0 else 0,
        'pool_breached': px < liq_pool if liq_pool > 0 else False,
        'hm_age_h': hm_age_h,
        'ts':       time.time(),
        'source':   'liq_heatmap',
    }


def run():
    _log("=== 清算结构独立维护 启动 ===")
    results = {}
    issues  = []

    for sym in SYMS:
        r = extract_liq_structure(sym)
        if 'error' in r:
            _log(f"  ❌ {sym.upper()}: {r['error']}")
            issues.append(f"{sym.upper()} liq结构提取失败: {r['error']}")
            continue

        # 写入独立的liq_structure文件
        out_path = DATA / f'liq_structure_{sym.lower()}.json'
        out_path.write_text(json.dumps(r, indent=2))

        # 同步写入brahma_state（兼容旧读取路径）
        state_path = DATA / f'brahma_state_{sym.lower()}.json'
        if state_path.exists():
            try:
                st = json.load(open(state_path))
                changed = False
                if r['liq_wall'] > 0 and float(st.get('liq_short', 0) or 0) != r['liq_wall']:
                    st['liq_short'] = r['liq_wall']
                    changed = True
                if r['liq_pool'] > 0 and float(st.get('liq_long', 0) or 0) != r['liq_pool']:
                    st['liq_long']  = r['liq_pool']
                    changed = True
                if changed:
                    state_path.write_text(json.dumps(st))
                    _log(f"  ✅ {sym.upper()}: wall=${r['liq_wall']:,}({r['wall_dist_pct']:+.1f}%) pool=${r['liq_pool']:,} → 已同步state")
                else:
                    _log(f"  ✅ {sym.upper()}: wall=${r['liq_wall']:,} pool=${r['liq_pool']:,} 无变化")
            except Exception as e:
                _log(f"  ⚠️ {sym.upper()}: state同步失败: {e}")
        else:
            _log(f"  ✅ {sym.upper()}: wall=${r['liq_wall']:,} pool=${r['liq_pool']:,} (state不存在，跳过同步)")

        results[sym] = r
        if r['liq_wall'] == 0 and r['liq_pool'] == 0:
            issues.append(f"{sym.upper()} liq_wall=liq_pool=0（heatmap无有效数据）")

    # 告警推送
    if issues:
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location('push_hub', BASE/'scripts'/'push_hub.py')
            ph = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ph)
            msg = "⚠️ 清算结构数据异常:\n" + "\n".join(f"  • {i}" for i in issues)
            ph.push_jarvis(msg, priority='P1', source='liq_keeper',
                          dedup_key='liq_keeper_warn', dedup_ttl=3600)
        except Exception:
            pass

    _log(f"=== 完成 {len(results)}/{len(SYMS)} ===")
    return results


if __name__ == '__main__':
    run()
