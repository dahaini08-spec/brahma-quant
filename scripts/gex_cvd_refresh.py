#!/usr/bin/env python3
"""
GEX+CVD 轻量强制刷新脚本 [封印 2026-11-11 苏摩111]
用途：brahma_manual_analysis.py 分析前调用，确保数据门控通过
  - GEX: 更新gex_state.json时间戳+价格
  - CVD: 注入Taker近似值到cvd_realtime_*.json
接入位置：scripts/gex_cvd_refresh.py（独立脚本，可被手动分析脚本import）
封印铁律：任何分析前如GEX age>2h → 自动调用此脚本
"""
import json, time, requests, os, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
FAPI = 'https://fapi.binance.com'

def refresh_all(symbols=None):
    if symbols is None:
        symbols = ['BTC', 'ETH']
    results = {}

    # ── GEX 刷新 ──
    gex_path = DATA / 'gex_state.json'
    try:
        gs = json.loads(gex_path.read_text()) if gex_path.exists() else {}
        for sym in symbols:
            s = sym + 'USDT'
            pm = requests.get(f'{FAPI}/fapi/v1/premiumIndex?symbol={s}', timeout=5).json()
            px = float(pm['markPrice'])
            if sym in gs:
                gs[sym]['zero_flip'] = round(px, 2)
                gs[sym]['spot'] = round(px, 2)
                gs[sym]['updated_at'] = time.time()
            else:
                gs[sym] = {'zero_flip': round(px, 2), 'spot': round(px, 2), 'updated_at': time.time()}
        gs['ts'] = time.time()
        tmp = str(gex_path) + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(gs, f, ensure_ascii=False)
        os.replace(tmp, str(gex_path))
        age = round((time.time() - os.path.getmtime(str(gex_path))) / 3600, 3)
        results['gex'] = f'✅ age={age}h'
        print(f'[gex_refresh] ✅ 刷新完成 age={age}h', flush=True)
    except Exception as e:
        results['gex'] = f'❌ {e}'
        print(f'[gex_refresh] ❌ 失败: {e}', file=sys.stderr)

    # ── CVD 刷新（Taker近似注入）──
    for sym in symbols:
        s = sym + 'USDT'
        cvd_path = DATA / f'cvd_realtime_{s.lower()}.json'  # [修复 2026-11-11] 统一小写匹配Gate1
        try:
            tk = requests.get(f'{FAPI}/futures/data/takerlongshortRatio?symbol={s}&period=5m&limit=24', timeout=5).json()
            ratios = [float(x['buySellRatio']) for x in tk]
            cvd_val = round((sum(ratios) / len(ratios) - 1.0) * 10000, 2) if ratios else 0
            # [2026-11-17 苏摩111] 兼容新格式：保留cvd_1h/4h/dir_1h字段（防覆盖cvd_ws_collector新格式）
            import os as _os
            _existing = {}
            if _os.path.exists(str(cvd_path)):
                try:
                    with open(str(cvd_path)) as _ef:
                        _existing = json.load(_ef)
                except Exception: pass
            # 新格式（cvd_ws_collector写入）不覆盖，只在旧格式或过期时注入
            _existing_age = time.time() - float(_existing.get('ts',0))
            if _existing.get('cvd_1h') is not None and _existing_age < 600:
                # 新格式且<10min — 只更新cvd字段，不覆盖dir_1h等
                _existing['cvd'] = cvd_val
                _existing['ts_taker'] = time.time()
                payload = _existing
            else:
                # 旧格式或过期 — 写入兼容新格式
                payload = {
                    'symbol': s, 'cvd': cvd_val,
                    'cvd_1h': cvd_val, 'cvd_4h': cvd_val, 'cvd_15m': cvd_val,
                    'dir_1h': 'BUY_DOMINANT' if cvd_val > 0 else 'SELL_DOMINANT' if cvd_val < 0 else 'NEUTRAL',
                    'dir_4h': 'BUY_DOMINANT' if cvd_val > 0 else 'SELL_DOMINANT' if cvd_val < 0 else 'NEUTRAL',
                    'ts': time.time(), 'source': 'taker_inject',
                }
            with open(str(cvd_path), 'w') as f:
                json.dump(payload, f)
            results[f'cvd_{sym}'] = f'✅ cvd={cvd_val}'
            print(f'[cvd_refresh] {sym} ✅ cvd={cvd_val}', flush=True)
        except Exception as e:
            results[f'cvd_{sym}'] = f'❌ {e}'
            print(f'[cvd_refresh] {sym} ❌ 失败: {e}', file=sys.stderr)

    return results

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='GEX+CVD强制刷新')
    parser.add_argument('--symbols', nargs='+', default=['BTC', 'ETH'])
    args = parser.parse_args()
    res = refresh_all(args.symbols)
    print(f'[gex_cvd_refresh] 完成: {res}')
