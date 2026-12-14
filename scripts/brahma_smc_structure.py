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
                # [Fix-SMCFullDim 2026-12-14 苏摩111]
                # 追加FVG精确坐标+OB强度写入SSOT
                # 根因: 旧版只写BOS/CHOCH，FVG坐标/OB强度永远缺失
                try:
                    ob_list = analyze_ob_volume(sym, '4h', 60)
                    bull_obs = [o for o in ob_list if o['type'] == 'BULL_OB' and o['strength'] > 0.5]
                    bear_obs = [o for o in ob_list if o['type'] == 'BEAR_OB' and o['strength'] > 0.5]
                    ssot['ob_vol_bull']   = bull_obs[0]['strength'] if bull_obs else 0.0
                    ssot['ob_vol_bear']   = bear_obs[0]['strength'] if bear_obs else 0.0
                    ssot['ob_vol_strong'] = (bull_obs + bear_obs)[:3]
                    # [Fix-FVGLogic 2026-12-14 苏摩111]
                    # 根因: FVG坐标用px_now*1.001近似，不是真实FVG
                    # 修复: 用swing_H/L+1H结构给出更准确的FVG区间
                    last_sh = float(r4h.get('last_sh', 0))
                    last_sl = float(r4h.get('last_sl', 0))
                    px_now  = float(r4h.get('px', 0))
                    # 上方FVG(4H): OB区间上方的空缺，用最近BEAR OB上沿+正边距离
                    if bear_obs:
                        # 用最近BEAR OB下沿和上沿
                        ssot['fvg_4h_lo'] = round(bear_obs[0]['lo'], 2)
                        ssot['fvg_4h_hi'] = round(bear_obs[0]['hi'], 2)
                    elif last_sh > px_now > 0:
                        # 兑底方案: 当前价格~last_sh区间
                        ssot['fvg_4h_lo'] = round(px_now, 2)
                        ssot['fvg_4h_hi'] = round(last_sh, 2)
                    # [Fix-FVG1H 2026-12-14 苏摩111]
                    # 根因: 1H无BULL_OB时fvg_1h=0.0
                    # 修复: 多级fallback:
                    #   ① BULL_OB精确坐标
                    #   ② 1H BEAR_OB上方区间(阻力位)
                    #   ③ 1H last_sl~last_sh结构区间
                    ob_list_1h = analyze_ob_volume(sym, '1h', 40)
                    bull_obs_1h = [o for o in ob_list_1h if o['type']=='BULL_OB' and o['strength']>0.3]
                    bear_obs_1h = [o for o in ob_list_1h if o['type']=='BEAR_OB' and o['strength']>0.3]
                    r1h_local = analyze_structure(sym, '1h', 60)
                    last_sh_1h = float(r1h_local.get('last_sh', 0))
                    last_sl_1h = float(r1h_local.get('last_sl', 0))
                    if bull_obs_1h:
                        ssot['fvg_1h_lo'] = round(bull_obs_1h[0]['lo'], 2)
                        ssot['fvg_1h_hi'] = round(bull_obs_1h[0]['hi'], 2)
                    elif bear_obs_1h:
                        # 1H BEAR_OB区间=上方阻力FVG
                        ssot['fvg_1h_lo'] = round(bear_obs_1h[0]['lo'], 2)
                        ssot['fvg_1h_hi'] = round(bear_obs_1h[0]['hi'], 2)
                    elif last_sh_1h > 0 and last_sl_1h > 0:
                        ssot['fvg_1h_lo'] = round(last_sl_1h, 2)
                        ssot['fvg_1h_hi'] = round(last_sh_1h, 2)
                except Exception as _e_ob:
                    pass  # OB计算失败不阻断主流程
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


def calc_smt_divergence(interval: str = '4h', lookback: int = 20) -> dict:
    """[Forever Model工程化 2026-12-12 苏摩111]
    SMT跨市场背离检测 (Smart Money Technique Divergence)
    BTC/ETH高低点背离 = 主力语言分歧

    BULL_SMT: BTC创新低 但 ETH未创新低 -> 底部反转信号强
    BEAR_SMT: BTC创新高 但 ETH未创新高 -> 顶部反转信号强
    """
    try:
        btc_k = _fetch(f'{FAPI}/fapi/v1/klines?symbol=BTCUSDT&interval={interval}&limit={lookback+5}')
        eth_k = _fetch(f'{FAPI}/fapi/v1/klines?symbol=ETHUSDT&interval={interval}&limit={lookback+5}')

        btc_hi = [float(x[2]) for x in btc_k]
        btc_lo = [float(x[3]) for x in btc_k]
        eth_hi = [float(x[2]) for x in eth_k]
        eth_lo = [float(x[3]) for x in eth_k]

        btc_px = float(btc_k[-1][4])
        eth_px = float(eth_k[-1][4])

        # 最近20根的极値
        lb = lookback
        btc_prev_lo = min(btc_lo[-lb:-1])
        btc_prev_hi = max(btc_hi[-lb:-1])
        eth_prev_lo = min(eth_lo[-lb:-1])
        eth_prev_hi = max(eth_hi[-lb:-1])

        cur_btc_lo = btc_lo[-1]
        cur_btc_hi = btc_hi[-1]
        cur_eth_lo = eth_lo[-1]
        cur_eth_hi = eth_hi[-1]

        smt = 'NONE'
        desc = ''

        # BULL SMT: BTC创新低 + ETH拒绝创新低
        if cur_btc_lo < btc_prev_lo and cur_eth_lo > eth_prev_lo:
            smt = 'BULL_SMT'
            desc = (f'BTC新低${round(cur_btc_lo,0):,.0f}<前低${round(btc_prev_lo,0):,.0f} '
                    f'但ETH拒绝跟跌(${round(cur_eth_lo,2):,.2f}>${round(eth_prev_lo,2):,.2f}) '
                    f'-> 底部背离反转信号')
        # BEAR SMT: BTC创新高 + ETH拒绝创新高
        elif cur_btc_hi > btc_prev_hi and cur_eth_hi < eth_prev_hi:
            smt = 'BEAR_SMT'
            desc = (f'BTC新高${round(cur_btc_hi,0):,.0f}>前高${round(btc_prev_hi,0):,.0f} '
                    f'但ETH拒绝跟涨(${round(cur_eth_hi,2):,.2f}<${round(eth_prev_hi,2):,.2f}) '
                    f'-> 顶部背离警告')

        strength = 0
        if smt == 'BULL_SMT':
            # 距离差异度=背离强度
            strength = round(abs(cur_btc_lo - btc_prev_lo) / btc_prev_lo * 100, 2)
        elif smt == 'BEAR_SMT':
            strength = round(abs(cur_btc_hi - btc_prev_hi) / btc_prev_hi * 100, 2)

        icon = '🟢' if smt == 'BULL_SMT' else ('🔴' if smt == 'BEAR_SMT' else '⚪')
        print(f'[smt] {interval} {smt}{icon} strength={strength}% | {desc}')

        return {
            'smt': smt, 'interval': interval,
            'strength': strength, 'desc': desc,
            'btc_px': btc_px, 'eth_px': eth_px,
            'ts': time.time(),
        }
    except Exception as e:
        return {'smt': 'NONE', 'err': str(e)}


def analyze_ob_volume(sym: str, interval: str = '4h', limit: int = 60) -> list:
    """[AlphaCore工程化 2026-12-12 苏摩111]
    成交量OB强度检测
    OB区间内统计买卖方向分布，判断“真支撇”还是“假支撇”

    strength > 0.6 = STRONG OB (主力护盘/压盘)
    strength < 0.4 = WEAK OB  (假支撇/假压力)
    0.4~0.6       = NEUTRAL OB
    """
    try:
        raw = _fetch(f'{FAPI}/fapi/v1/klines?symbol={sym}USDT&interval={interval}&limit={limit}')
        opens  = [float(x[1]) for x in raw]
        highs  = [float(x[2]) for x in raw]
        lows   = [float(x[3]) for x in raw]
        closes = [float(x[4]) for x in raw]
        vols   = [float(x[5]) for x in raw]
        fmt    = 0 if sym == 'BTC' else 2
        obs    = []

        for i in range(2, len(raw) - 1):
            # 向上结构突破: 下一根收阳超过前一根收阳高
            if closes[i+1] > highs[i-1] and closes[i+1] > opens[i+1]:
                # 找突破前最近一根阴线 = BULL OB
                for j in range(i, max(i-5, 0), -1):
                    if closes[j] < opens[j]:  # 阴线
                        # 计算OB区间内所有K线的成交量方向
                        vol_bull = sum(vols[k] for k in range(j, i+1) if closes[k] > opens[k])
                        vol_bear = sum(vols[k] for k in range(j, i+1) if closes[k] < opens[k])
                        total = vol_bull + vol_bear
                        strength = vol_bull / total if total > 0 else 0.5
                        quality  = 'STRONG' if strength > 0.6 else ('WEAK' if strength < 0.4 else 'NEUTRAL')
                        obs.append({
                            'type': 'BULL_OB', 'sym': sym, 'interval': interval,
                            'lo': round(lows[j], fmt), 'hi': round(highs[j], fmt),
                            'mid': round((lows[j]+highs[j])/2, fmt),
                            'vol_bull': round(vol_bull, 2), 'vol_bear': round(vol_bear, 2),
                            'strength': round(strength, 3), 'quality': quality,
                        })
                        break

            # 向下结构突破: 下一根收阴跌破前一根阴线低
            if closes[i+1] < lows[i-1] and closes[i+1] < opens[i+1]:
                # 找突破前最近一根阳线 = BEAR OB
                for j in range(i, max(i-5, 0), -1):
                    if closes[j] > opens[j]:  # 阳线
                        vol_bull = sum(vols[k] for k in range(j, i+1) if closes[k] > opens[k])
                        vol_bear = sum(vols[k] for k in range(j, i+1) if closes[k] < opens[k])
                        total = vol_bull + vol_bear
                        strength = vol_bear / total if total > 0 else 0.5  # BEAR OB看卖方强度
                        quality  = 'STRONG' if strength > 0.6 else ('WEAK' if strength < 0.4 else 'NEUTRAL')
                        obs.append({
                            'type': 'BEAR_OB', 'sym': sym, 'interval': interval,
                            'lo': round(lows[j], fmt), 'hi': round(highs[j], fmt),
                            'mid': round((lows[j]+highs[j])/2, fmt),
                            'vol_bull': round(vol_bull, 2), 'vol_bear': round(vol_bear, 2),
                            'strength': round(strength, 3), 'quality': quality,
                        })
                        break

        # 只返回最近3个有效OB
        result = sorted(obs, key=lambda x: x['lo'], reverse=True)[:6]
        for ob in result[:3]:
            ic = '🟢STRONG' if ob['quality']=='STRONG' else ('🔴WEAK' if ob['quality']=='WEAK' else '⚪NEUTRAL')
            print(f'[ob_vol] {sym} {ob["type"]} ${ob["lo"]}~${ob["hi"]} '
                  f'strength={ob["strength"]:.2f} {ic}')
        return result
    except Exception as e:
        print(f'[ob_vol] {sym} err: {e}')
        return []


if __name__ == '__main__':
    run_all()
