"""
brahma_smc_structure.py — BOS/CHOCH结构突破检测
[梵天300-P2 2026-12-11 苏摩111]

SMC最核心入场确认:
  BOS(Break of Structure): 结构突破
    - 上升: 价格突破前高 = HH确认 = 看涨
    - 下降: 价格跌破前低 = LL确认 = 看跌
  CHOCH(Change of Character): 性质改变
    - 下跌中出现更高低点(HL) = 底部反转信号
    - 上涨中出现更低高点(LH) = 顶部反转信号

输出写入SSOT: bos_dir / choch_signal / structure_bias
接入: brahma_signal_live.py 方向修正参考
<100行 · 独立文件 · 主链不动
"""
import json, time, urllib.request
from pathlib import Path

BASE = Path(__file__).parent.parent
FAPI = 'https://fapi.binance.com'


def _fetch(url: str):
    return json.loads(urllib.request.urlopen(url, timeout=6).read())


def detect_swing_points(highs: list, lows: list, lookback: int = 3) -> list:
    """检测摆动高低点，返回[(idx, type, price)]"""
    points = []
    for i in range(lookback, len(highs) - lookback):
        # 摆动高点: 左右各lookback根都低于它
        if all(highs[i] > highs[i-j] for j in range(1, lookback+1)) and \
           all(highs[i] > highs[i+j] for j in range(1, lookback+1)):
            points.append((i, 'SH', highs[i]))
        # 摆动低点
        if all(lows[i] < lows[i-j] for j in range(1, lookback+1)) and \
           all(lows[i] < lows[i+j] for j in range(1, lookback+1)):
            points.append((i, 'SL', lows[i]))
    return sorted(points, key=lambda x: x[0])


def analyze_structure(sym: str, interval: str = '4h', limit: int = 60) -> dict:
    """
    分析BOS/CHOCH结构
    返回:
      bos_dir: 'UP'(看涨) / 'DOWN'(看跌) / 'NONE'
      choch: True/False
      choch_dir: 'BULL_REVERSAL' / 'BEAR_REVERSAL' / 'NONE'
      structure_bias: 'BULL' / 'BEAR' / 'NEUTRAL'
      last_sh: 最近摆动高点价格
      last_sl: 最近摆动低点价格
      hh_count: 近期连续HH数量
      ll_count: 近期连续LL数量
    """
    try:
        k = _fetch(f'{FAPI}/fapi/v1/klines?symbol={sym.upper()}USDT&interval={interval}&limit={limit}')
        highs = [float(x[2]) for x in k]
        lows  = [float(x[3]) for x in k]
        closes= [float(x[4]) for x in k]
        px    = closes[-1]
    except Exception as e:
        return {'bos_dir': 'NONE', 'choch': False, 'choch_dir': 'NONE',
                'structure_bias': 'NEUTRAL', 'err': str(e)}

    # 检测摆动点
    swings = detect_swing_points(highs, lows, lookback=2)
    if len(swings) < 4:
        return {'bos_dir': 'NONE', 'choch': False, 'choch_dir': 'NONE',
                'structure_bias': 'NEUTRAL', 'note': '摆动点不足'}

    # 分离高低点序列
    shs = [(i, p) for i, t, p in swings if t == 'SH']  # 摆动高点
    sls = [(i, p) for i, t, p in swings if t == 'SL']  # 摆动低点

    # 最近4个高低点
    last_sh = shs[-1][1] if shs else 0
    prev_sh = shs[-2][1] if len(shs) >= 2 else 0
    last_sl = sls[-1][1] if sls else 0
    prev_sl = sls[-2][1] if len(sls) >= 2 else 0

    # BOS检测: 当前价突破最近摆动高/低点
    bos_dir = 'NONE'
    fmt = 0 if sym == 'BTC' else 2
    if last_sh > 0 and px > last_sh:
        bos_dir = 'UP'    # 突破前高 = 看涨BOS
    elif last_sl > 0 and px < last_sl:
        bos_dir = 'DOWN'  # 跌破前低 = 看跌BOS

    # CHOCH检测: 结构性质改变
    choch = False
    choch_dir = 'NONE'
    # 下跌结构中(LL+LH)出现更高低点HL → BULL CHOCH
    if prev_sl > 0 and last_sl > 0 and last_sl > prev_sl:
        # 低点抬高 = 买方接管 = BULL CHOCH
        choch = True
        choch_dir = 'BULL_REVERSAL'
    # 上涨结构中(HH+HL)出现更低高点LH → BEAR CHOCH
    elif prev_sh > 0 and last_sh > 0 and last_sh < prev_sh:
        # 高点降低 = 卖方接管 = BEAR CHOCH
        choch = True
        choch_dir = 'BEAR_REVERSAL'

    # HH/HL连续性 (近4个高低点)
    hh_count = 0; ll_count = 0
    for i in range(1, min(len(shs), 4)):
        if shs[-i][1] > shs[-(i+1)][1]: hh_count += 1
        else: break
    for i in range(1, min(len(sls), 4)):
        if sls[-i][1] < sls[-(i+1)][1]: ll_count += 1
        else: break

    # 整体结构偏向
    if hh_count >= 2 or bos_dir == 'UP':
        structure_bias = 'BULL'
    elif ll_count >= 2 or bos_dir == 'DOWN':
        structure_bias = 'BEAR'
    elif choch_dir == 'BULL_REVERSAL':
        structure_bias = 'BULL'
    elif choch_dir == 'BEAR_REVERSAL':
        structure_bias = 'BEAR'
    else:
        structure_bias = 'NEUTRAL'

    return {
        'sym': sym, 'interval': interval, 'px': px,
        'bos_dir':        bos_dir,
        'choch':          choch,
        'choch_dir':      choch_dir,
        'structure_bias': structure_bias,
        'last_sh':        round(last_sh, fmt),
        'prev_sh':        round(prev_sh, fmt),
        'last_sl':        round(last_sl, fmt),
        'prev_sl':        round(prev_sl, fmt),
        'hh_count':       hh_count,
        'll_count':       ll_count,
        'ts':             time.time(),
    }


def run_all() -> dict:
    """计算BTC+ETH BOS/CHOCH并写入SSOT"""
    results = {}
    try:
        from brahma_vip_ssot import read_ssot, write_ssot
    except Exception:
        write_ssot = None

    for sym in ['BTC', 'ETH']:
        try:
            # 双周期分析: 4H(波段) + 1H(短线)
            r4h = analyze_structure(sym, '4h', 60)
            r1h = analyze_structure(sym, '1h', 80)
            fmt = 0 if sym == 'BTC' else 2
            px  = r4h.get('px', 0)

            # 综合结构偏向: 4H优先
            final_bias = r4h.get('structure_bias', 'NEUTRAL')
            bos_4h     = r4h.get('bos_dir', 'NONE')
            choch_4h   = r4h.get('choch_dir', 'NONE')
            bos_1h     = r1h.get('bos_dir', 'NONE')
            choch_1h   = r1h.get('choch_dir', 'NONE')

            result = {
                'sym': sym,
                'structure_bias_4h': r4h.get('structure_bias'),
                'structure_bias_1h': r1h.get('structure_bias'),
                'bos_4h': bos_4h, 'bos_1h': bos_1h,
                'choch_4h': choch_4h, 'choch_1h': choch_1h,
                'last_sh_4h': r4h.get('last_sh', 0),
                'last_sl_4h': r4h.get('last_sl', 0),
                'hh_4h': r4h.get('hh_count', 0),
                'll_4h': r4h.get('ll_count', 0),
                'ts': time.time(),
            }
            results[sym] = result

            # 写入SSOT
            if write_ssot:
                ssot = read_ssot(sym)
                ssot['smc_bos_4h']    = bos_4h
                ssot['smc_choch_4h']  = choch_4h
                ssot['smc_bias_4h']   = final_bias
                ssot['smc_bos_1h']    = bos_1h
                ssot['smc_last_sh']   = r4h.get('last_sh', 0)
                ssot['smc_last_sl']   = r4h.get('last_sl', 0)
                write_ssot(sym, ssot, source='smc_structure')

            bias_icon = '🟢' if final_bias == 'BULL' else ('🔴' if final_bias == 'BEAR' else '⚪')
            print(f'[smc] {sym} ${px:,.{fmt}f}: 4H={final_bias}{bias_icon} BOS={bos_4h} CHOCH={choch_4h}')
            print(f'  4H SwingH=${r4h.get("last_sh",0):,.{fmt}f} SwingL=${r4h.get("last_sl",0):,.{fmt}f}')
            print(f'  HH_count={r4h.get("hh_count")} LL_count={r4h.get("ll_count")}')
            print(f'  1H: {r1h.get("structure_bias")} BOS={bos_1h} CHOCH={choch_1h}')
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f'[smc] {sym} err: {e}')

    return results


if __name__ == '__main__':
    run_all()
