#!/usr/bin/env python3
"""
coinglass_setup.py — CoinGlass API key配置 + 连通性测试
用法:
  python3 scripts/coinglass_setup.py --key <YOUR_API_KEY>   # 保存key并测试
  python3 scripts/coinglass_setup.py --test                 # 仅测试当前key
  python3 scripts/coinglass_setup.py --demo                 # 演示数据（不需要key）

设计院封印 2026-11-20 苏摩111
"""

import sys, os, argparse, json, time, datetime
sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent / 'brahma_brain'))

def save_key(key: str):
    """保存API key到 alerts/.env"""
    env_path = __import__('pathlib').Path(__file__).parent.parent / 'alerts' / '.env'
    env_path.parent.mkdir(exist_ok=True)

    # 读取现有内容
    lines = []
    if env_path.exists():
        lines = env_path.read_text().splitlines()

    # 替换或追加
    key_line = f'COINGLASS_API_KEY={key}'
    replaced = False
    for i, line in enumerate(lines):
        if line.startswith('COINGLASS_API_KEY='):
            lines[i] = key_line
            replaced = True
            break
    if not replaced:
        lines.append(key_line)

    env_path.write_text('\n'.join(lines) + '\n')
    print(f'✅ API key已保存到 {env_path}')


def test_connection(key: str = None):
    """测试CoinGlass API连通性"""
    from coinglass_client import CoinGlassClient
    c = CoinGlassClient(api_key=key)

    if not c.api_key:
        print('❌ 未找到API key。请先运行:')
        print('   python3 scripts/coinglass_setup.py --key <YOUR_KEY>')
        return False

    print(f'🔑 API key: {c.api_key[:8]}...{c.api_key[-4:]}')
    print('测试连接中...\n')

    # Test 1: OI历史
    print('① OI历史 (BTC/USDT, Binance, h1, 10条):')
    try:
        bars = c.get_oi_ohlc('BTCUSDT', exchange='Binance', interval='h1', limit=10)
        if bars:
            ts = datetime.datetime.utcfromtimestamp(bars[0]['t']//1000).strftime('%Y-%m-%d %H:%M')
            print(f'   ✅ 返回{len(bars)}条  最新: {ts}  OI_close={bars[0]["c"]:,.2f} USD')
        else:
            print('   ⚠️ 返回空数据')
    except Exception as e:
        print(f'   ❌ 失败: {e}')

    # Test 2: OI全历史（多周期变化）
    print('\n② OI多周期变化 (BTC, 7d/30d/90d):')
    try:
        chgs = c.get_oi_changes(['BTCUSDT', 'ETHUSDT'],
                                 intervals=['7d','30d','90d'])
        for sym, v in chgs.items():
            print(f'   {sym}: 7d={v.get("7d","N/A"):+.1f}%  '
                  f'30d={v.get("30d","N/A"):+.1f}%  '
                  f'90d={v.get("90d","N/A"):+.1f}%  ✅')
    except Exception as e:
        print(f'   ❌ 失败: {e}')

    # Test 3: LSR历史
    print('\n③ LSR散户多空历史 (BTC, h1, 48条):')
    try:
        lsr = c.get_lsr_history('BTCUSDT', exchange='Binance', interval='h1', limit=48)
        if lsr:
            latest = lsr[0]['c']
            retail_long = latest / (1 + latest) * 100 if latest > 0 else latest
            ts = datetime.datetime.utcfromtimestamp(lsr[0]['t']//1000).strftime('%H:%M UTC')
            print(f'   ✅ 返回{len(lsr)}条  最新({ts}): 散户{retail_long:.1f}%做多')
        else:
            print('   ⚠️ 返回空数据')
    except Exception as e:
        print(f'   ❌ 失败: {e}')

    # Test 4: 全市场LSR扫描
    print('\n④ 全市场LSR扫描 (Binance, TOP5空头拥挤):')
    try:
        scan = c.scan_lsr_all(exchange='Binance', top_n=10)
        if scan:
            print(f'   ✅ 返回{len(scan)}个标的')
            for item in scan[:5]:
                sym = item.get('symbol','?')
                pct = item.get('retail_long_pct', 50)
                print(f'   {sym:15} 散户{pct:.1f}%做多')
        else:
            print('   ⚠️ 返回空（免费版可能不支持全量扫描）')
    except Exception as e:
        print(f'   ❌ 失败: {e}')

    # Test 5: 聚合OI历史
    print('\n⑤ 全交易所聚合OI历史 (BTC, all):')
    try:
        agg = c.get_oi_history_agg('BTC', time_type='all')
        if isinstance(agg, dict) and agg.get('dateList'):
            dates = agg['dateList']
            oldest = datetime.datetime.utcfromtimestamp(dates[-1]//1000).strftime('%Y-%m-%d')
            newest = datetime.datetime.utcfromtimestamp(dates[0]//1000).strftime('%Y-%m-%d')
            exchanges = list(agg.get('dataMap', {}).keys())
            print(f'   ✅ 历史{oldest}~{newest}  交易所: {exchanges}')
        else:
            print(f'   ⚠️ 返回: {str(agg)[:100]}')
    except Exception as e:
        print(f'   ❌ 失败: {e}')

    print('\n🏁 测试完成')
    return True


def show_demo():
    """演示无需key的功能说明"""
    print("""
=== CoinGlass 梵天接入方案演示 ===

模块位置: brahma_brain/coinglass_client.py

使用方式:
  from brahma_brain.coinglass_client import CoinGlassClient, lsr_scan, oi_changes_multi

  # 1. OI多周期变化（解决Binance只有31天历史的问题）
  cg = CoinGlassClient()
  oi = cg.get_oi_changes(['BTCUSDT','ETHUSDT'], intervals=['4h','1d','30d','90d'])
  # 返回: {'BTC': {'4h': +0.6, '30d': -1.3, '90d': -2.8}, 'ETH': {...}}

  # 2. LSR全市场扫描（解决Binance只有103个标的的问题）
  top_short = lsr_scan(exchange='Binance', top_n=20)
  # 返回: [{symbol:'BTCUSDT', retail_long_pct:75.5}, ...]

  # 3. 单标的LSR历史1年
  lsr_hist = cg.get_lsr_history('BTCUSDT', interval='h1', limit=8760)
  # 返回: [{t:timestamp, o, h, l, c:longRatio}, ...]

  # 4. 资金费率历史
  fr_hist = cg.get_funding_history('BTCUSDT', interval='h8', limit=1095)
  # 覆盖1年8H资金费率历史

  # 5. 清算热图
  heatmap = cg.get_liq_heatmap('BTC', interval='1h')

配置API key:
  方案A（推荐）: python3 scripts/coinglass_setup.py --key <YOUR_KEY>
  方案B（环境变量）: export COINGLASS_API_KEY=<YOUR_KEY>
  方案C（.env文件）: 在alerts/.env中添加 COINGLASS_API_KEY=<YOUR_KEY>

获取API key:
  免费版: https://www.coinglass.com/pro/apiKey (免注册，30次/分)
  Pro+:  $79/月 → 1年历史 + 300次/分 + 全量数据
""")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='CoinGlass API配置工具')
    parser.add_argument('--key', help='设置API key')
    parser.add_argument('--test', action='store_true', help='测试当前key')
    parser.add_argument('--demo', action='store_true', help='演示功能（无需key）')
    args = parser.parse_args()

    if args.key:
        save_key(args.key)
        test_connection(args.key)
    elif args.test:
        test_connection()
    elif args.demo:
        show_demo()
    else:
        show_demo()
