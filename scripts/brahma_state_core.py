#!/usr/bin/env python3
"""brahma_state_core.py — 轻量实时快刷
[P0内存优化 2026-12-21 苏摩111]
根因: state_refresh 3781行×4次/小时=800MB并发峰值
解法: 高频调用(13min/43min)改用本脚本(~200行,无numpy)
     完整版(state_refresh)只跑每小时1次
功能: 价格/FR/Taker/fear/GEX快速更新，30秒内完成
接入: cron 13/43分钟 替换state_refresh
"""
import json, urllib.request, time, ssl, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / 'data'

try:
    SSL_CTX = ssl.create_default_context()
except Exception:
    SSL_CTX = None

def fetch(url, timeout=5):
    try:
        ctx = SSL_CTX or ssl.create_default_context()
        return json.loads(urllib.request.urlopen(url, timeout=timeout, context=ctx).read())
    except Exception:
        return None

def fetch_price(sym):
    r = fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT')
    return float(r['price']) if r else 0.0

def fetch_fr(sym):
    r = fetch(f'https://fapi.binance.com/fapi/v1/premiumIndex?symbol={sym}USDT')
    return float(r.get('lastFundingRate', 0)) if r else 0.0

def fetch_taker(sym):
    r = fetch(f'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol={sym}USDT&period=1h&limit=3')
    if not r or len(r) < 1:
        return 1.0
    return float(r[-1].get('buySellRatio', 1.0))

def fetch_fear():
    r = fetch('https://api.alternative.me/fng/?limit=1')
    if r and r.get('data'):
        return int(r['data'][0].get('value', 50))
    return 50

def atomic_write(path, obj):
    tmp = str(path) + '.tmp'
    Path(tmp).write_text(json.dumps(obj, ensure_ascii=False, indent=2))
    Path(tmp).replace(path)

def refresh_sym(sym, fear):
    state_f = DATA / f'brahma_state_{sym.lower()}.json'
    if not state_f.exists():
        print(f'[state_core] {sym} state文件不存在，跳过')
        return False

    state = json.loads(state_f.read_text())
    t0 = time.time()

    # 价格
    px = fetch_price(sym)
    if px > 0:
        state['price'] = px
        state['price_ts'] = t0

    # FR资金费率
    fr = fetch_fr(sym)
    state['fr_rate'] = round(fr, 6)
    state['fr_now']  = round(fr * 100, 4)

    # Taker主动成交
    tk = fetch_taker(sym)
    state['taker_1h'] = round(tk, 4)

    # fear
    state['fear_greed'] = fear

    # 快刷时间戳
    state['state_core_ts'] = t0

    atomic_write(state_f, state)
    elapsed = round(time.time() - t0, 1)
    print(f'[state_core] ✅ {sym} px=${px:,.0f} FR={fr*100:.4f}% Taker={tk:.2f} ({elapsed}s)')
    return True

def main():
    t_start = time.time()

    # fear全局一次
    fear = fetch_fear()

    # 读取L1标的列表
    syms = ['BTC', 'ETH']
    try:
        ac = json.loads((DATA / 'asset_config.json').read_text())
        syms = [k for k, v in ac.items()
                if not k.startswith('_') and isinstance(v, dict) and v.get('tier') == 'L1']
    except Exception:
        pass

    ok = 0
    for sym in syms:
        try:
            if refresh_sym(sym, fear):
                ok += 1
        except Exception as e:
            print(f'[state_core] ❌ {sym}: {e}')

    total = round(time.time() - t_start, 1)
    print(f'[state_core] 完成 {ok}/{len(syms)}个标的 fear={fear} 总耗时={total}s')

if __name__ == '__main__':
    main()

def run_94d_inject(syms=None):
    """[P2-3 94维引擎接主链 2026-12-21 苏摩111]
    在state_core完成后可选调用，把94d_score注入SSOT
    接入位置: cron 7 * * * * (与state_refresh同时，每小时一次)
    """
    import sys as _s, time as _t
    _s.path.insert(0, str(Path(__file__).parent))
    if syms is None: syms = ['BTC', 'ETH']
    try:
        from brahma_vip_ssot import read_ssot, write_ssot
        # 动态import 94d_engine
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'brahma_94d_engine',
            Path(__file__).parent / 'brahma_94d_engine.py')
        eng = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(eng)
        for sym in syms:
            try:
                result = eng.analyze(sym.upper())
                score  = float(result.get('score_final', 0) or 0)
                regime = result.get('regime', '')
                s12    = result.get('s12', {})
                ssot = read_ssot(sym.upper())
                ssot['score_94d']       = score
                ssot['regime_94d']      = regime
                ssot['mid_dir_94d']     = s12.get('mid_dir', 'WAIT')
                ssot['score_94d_ts']    = _t.time()
                write_ssot(sym.upper(), ssot, source='94d_engine')
                print(f'[94d_inject] ✅ {sym} score={score:.0f} regime={regime}')
            except Exception as e:
                print(f'[94d_inject] ❌ {sym}: {e}')
    except Exception as e:
        print(f'[94d_inject] 导入失败: {e}')

