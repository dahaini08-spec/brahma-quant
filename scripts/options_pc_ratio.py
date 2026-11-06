#!/usr/bin/env python3
"""
options_pc_ratio.py
[P0四维新增 2026-11-06 苏摩111] 期权Put/Call比率（PCR）
从Binance期权API拉取PCR，写入 data/options_pc_ratio.json

接入位置：brahma_full_analysis.py step0_fetch_all -> ctx['pcr'] / ctx['pcr_signal']

用法：
  python3 scripts/options_pc_ratio.py --symbol BTC
  python3 scripts/options_pc_ratio.py  # 默认BTC
"""

import sys, json, ssl, time, urllib.request, argparse
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
EAPI = 'https://eapi.binance.com'


def _fetch(url, timeout=8):
    ctx = ssl.create_default_context()
    return json.loads(urllib.request.urlopen(url, timeout=timeout, context=ctx).read())


def fetch_pcr(symbol='BTC'):
    """获取期权Put/Call Ratio"""
    try:
        # Binance期权统计API
        data = _fetch(f'{EAPI}/eapi/v1/openInterest?underlyingAsset={symbol}&expiration=ALL')
        put_oi = sum(float(x.get('sumOpenInterest', 0)) for x in data if x.get('side') == 'PUT')
        call_oi = sum(float(x.get('sumOpenInterest', 0)) for x in data if x.get('side') == 'CALL')
        if call_oi > 0:
            pc_ratio = round(put_oi / call_oi, 4)
        else:
            pc_ratio = 0
        signal = '看跌信号' if pc_ratio > 1.2 else ('看涨信号' if pc_ratio < 0.8 else '中性')
        return {
            'symbol': symbol,
            'put_oi': put_oi,
            'call_oi': call_oi,
            'pc_ratio': pc_ratio,
            'signal': signal,
            'ts': time.time(),
            'source': 'eapi/v1/openInterest'
        }
    except Exception as e:
        # Fallback: 尝试期权ticker统计
        try:
            tickers = _fetch(f'{EAPI}/eapi/v1/ticker?underlyingAsset={symbol}')
            put_vol = sum(float(x.get('volume', 0)) for x in tickers if x.get('symbol', '').endswith('P'))
            call_vol = sum(float(x.get('volume', 0)) for x in tickers if x.get('symbol', '').endswith('C'))
            if call_vol > 0:
                pc_ratio = round(put_vol / call_vol, 4)
            else:
                pc_ratio = 0
            signal = '看跌信号' if pc_ratio > 1.2 else ('看涨信号' if pc_ratio < 0.8 else '中性')
            return {
                'symbol': symbol,
                'put_vol': put_vol,
                'call_vol': call_vol,
                'pc_ratio': pc_ratio,
                'signal': signal,
                'ts': time.time(),
                'source': 'eapi/v1/ticker(volume)'
            }
        except Exception as e2:
            print(f'[PCR] 拉取失败: {e} / {e2}', flush=True)
            return None


def main():
    parser = argparse.ArgumentParser(description='PCR期权Put/Call比率获取器')
    parser.add_argument('--symbol', default='BTC', help='底层资产，默认BTC')
    args = parser.parse_args()

    symbol = args.symbol.upper()
    print(f'[PCR] 拉取 {symbol} 期权数据...', flush=True)
    result = fetch_pcr(symbol)

    if result:
        out_path = BASE / 'data' / 'options_pc_ratio.json'
        out_path.parent.mkdir(exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(f'[PCR] 写入 {out_path}', flush=True)
        print(f'[PCR] {symbol} PCR={result["pc_ratio"]:.4f} [{result["signal"]}] (source={result["source"]})', flush=True)
        return result
    else:
        print(f'[PCR] 获取失败，跳过写入', flush=True)
        return None


if __name__ == '__main__':
    main()
