from __future__ import annotations
import sys as _sdc, os as _sdc_os; _sdc_os.isatty(0) or (print('[DECOMMISSIONED] structure_sentinel 已停用'), _sdc.exit(0))
#!/usr/bin/env python3

# ═══════════════════════════════════════════════════════
# 此脚本已停用 - 所有推送统一走梵天V5主链
# ═══════════════════════════════════════════════════════
import sys as _dc_sys
if __name__ == '__main__' or True:
    _dc_caller = _dc_sys.argv[0] if _dc_sys.argv else ''
    import os as _dc_os
    _is_cron = not _dc_os.isatty(0) if hasattr(_dc_os,'isatty') else True
    if _is_cron:
        print('[DECOMMISSIONED] 此脚本已停用，梵天V5唯一路径生效，退出')
        _dc_sys.exit(0)

"""
structure_sentinel.py — 梵天2.0 结构感知哨兵
[设计院封印 2026-10-01 苏摩111]

设计目标：
  1️⃣ BTC/ETH 果蝇结构感知 → 满足VIP条件自动推送
  2️⃣ 轻量：只读已有data/缓存，不重跑完整80维分析，延迟<3s
  3️⃣ 稳定：每15分钟一次，替代低效的30min breakout_watch轮询

感知维度（7项，任意触发推送）：
  D1: Hurst 越过 0.6 趋势区（从随机区进入趋势区）
  D2: OI方向翻转（SHORT_BUILD → LONG_BUILD，空头出局）
  D3: CVD累积突破 ±800（实质性资金流向）
  D4: 散户LSR ≥ 70%（多头拥挤=猎杀信号）
  D5: 价格触碰止损墙±0.3%（空单触发区）
  D6: 价格触碰支撑池±0.3%（多单触发区）
  D7: 果蝇三条件 score≥2（CHOP盲区突破前兆）
  D8: OI突变 15min>0.5%（新仓位建立=方向性资金事件）

触发后行为：
  - 直接从已有state文件读VIP点位（不重跑分析）
  - 推送精简VIP卡片到苏摩线程
  - 写触发记录防重复推送（同方向6小时内不重复）

接入位置：brahma_crontab.txt 每15分钟
"""
# [2026-10-05 P1 苏摩111] 统一路径管理，替代裸 sys.path.insert
try:
    import brahma_path_setup  # noqa
except ImportError:
    pass  # 兜底：原有 sys.path.insert 仍保留

import json, sys, time, urllib.request, ssl, os, subprocess
from pathlib import Path
from datetime import datetime, timezone

# push_hub统一入口 [Fix 2026-10-03 苏摩111]
try:
    import push_hub
except ImportError:
    import sys as _ph_sys, pathlib as _ph_pl
    _ph_sys.path.insert(0, str(_ph_pl.Path(__file__).parent))
    import push_hub


BASE = Path(__file__).parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / 'brahma_brain'))
sys.path.insert(0, str(BASE / 'scripts'))

DATA   = BASE / 'data'
LOGS   = BASE / 'logs'
LOGS.mkdir(exist_ok=True)

# ── 推送配置 ─────────────────────────────────────────
try:
    from dotenv import dotenv_values
    _env = dotenv_values(BASE / 'alerts' / '.env')
except Exception:
    _env = {}

_JARVIS_USER   = os.environ.get('JARVIS_USER_ID', _env.get('JARVIS_USER_ID', '73295708'))
_JARVIS_THREAD = os.environ.get('JARVIS_THREAD_ID', _env.get('JARVIS_THREAD_ID', ''))
# [Fix 2026-10-01] 从 brahma_cpu 同源读线程ID
if not _JARVIS_THREAD:
    try:
        import re as _re2
        _cpu_src = (BASE / 'brahma_brain' / 'brahma_cpu.py').read_text()
        _tm = _re2.search(r"_JARVIS_THREAD\s*=\s*['\"]([^'\"]{8,})['\"]", _cpu_src)
        if _tm:
            _JARVIS_THREAD = _tm.group(1)
    except Exception:
        pass  # [WARN] structure_sentinel: silent
# ── 触发记录（防重复推送） ────────────────────────────
_TRIGGER_STATE = DATA / 'structure_sentinel_state.json'
_COOLDOWN_S    = 2 * 3600   # 默认冷却 2h [2026-11-06 苏摩111] 旧6h导致D1_HURST锁死151次
_COOLDOWN_D4   = 30 * 60    # D4_LSR冷却 30min [2026-11-06 苏摩111] 旧2h锁死115次→30min确保关键时段不漏推
_COOLDOWN_D5D6 = 3 * 3600   # D5/D6冷却 3h（止损墙接近，需持续警觉）

# ── 阈值（对齐 analysis_constants.py） ───────────────
try:
    from analysis_constants import (
        HURST_TREND, LSR_RETAIL_CROWDED,
        ATR_SL_MIN_MULT,
    )
except ImportError:
    HURST_TREND = 0.6
    LSR_RETAIL_CROWDED = 67.0  # [修正2026-10-02] 原70%太严，ETH散户实际在68~72区间，67%=进入拥挤区预警
    ATR_SL_MIN_MULT = 1.5

HURST_PREV_THRESHOLD = 0.55   # 从此值以下触发（确保是从随机区跨越）
CVD_BURST_THRESHOLD  = 800    # CVD绝对值突破阈值
PRICE_WALL_PCT       = 0.015  # 价格距离止损墙/支撑池 1.5%以内触发（进入射程预警）
OI_FLIP_LOOKBACK     = 3      # OI翻转需要连续N根15M确认


def _ssl_ctx():
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def _fetch(url: str, timeout: int = 5) -> any:
    try:
        # [Fix 2026-10-03] brahma_http统一入口
        try:
            from brahma_http import fetch as _bfetch
            result = _bfetch(url, timeout=timeout)
            if result is not None:
                return result
        except Exception:
            pass  # fallback到urllib
        return json.loads(urllib.request.urlopen(url, timeout=timeout, context=_ssl_ctx()).read())
    except Exception as e:
        print(f'[sentinel] fetch失败 {url[:60]}: {e}', file=sys.stderr)
        return None


def _load_state() -> dict:
    try:
        if _TRIGGER_STATE.exists():
            return json.loads(_TRIGGER_STATE.read_text())
    except Exception:
        pass  # [WARN] structure_sentinel: silent
    return {}


def _save_state(state: dict) -> None:
    try:
        tmp = _TRIGGER_STATE.with_suffix('.tmp')
        tmp.write_text(json.dumps(state, ensure_ascii=False))
        tmp.rename(_TRIGGER_STATE)
    except Exception as e:
        print(f'[sentinel] 状态保存失败: {e}', file=sys.stderr)


def _is_cooled_down(state: dict, sym: str, dim: str) -> bool:
    """检查是否在冷却期内（差异化冷却：D4=2h/D5D6=3h/其他=6h）"""
    key = f'{sym}:{dim}'
    last_ts = state.get(key, 0)
    if dim == 'D4_LSR':
        cooldown = _COOLDOWN_D4
    elif dim in ('D5_WALL', 'D6_POOL'):
        cooldown = _COOLDOWN_D5D6
    else:
        cooldown = _COOLDOWN_S
    return (time.time() - last_ts) < cooldown


def _mark_triggered(state: dict, sym: str, dim: str) -> None:
    state[f'{sym}:{dim}'] = time.time()


# ══════════════════════════════════════════════════════
# 7维感知检查
# ══════════════════════════════════════════════════════

def sense_btc_eth() -> list[dict]:
    """
    读已有状态文件+实时API，返回触发列表。
    不重跑完整分析，延迟<3s。
    """
    triggers = []
    ts_utc = datetime.now(timezone.utc).strftime('%H:%M UTC')

    for sym in ['BTC', 'ETH']:
        sym_full = f'{sym}USDT'
        state_file = DATA / f'brahma_state_{sym.lower()}.json'

        # ── 读已有state（上次分析结果） ──────────────────
        if not state_file.exists():
            continue
        try:
            bs = json.loads(state_file.read_text())
        except Exception:
            continue

        # 实时价格
        price_data = _fetch(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym_full}')
        price = float(price_data['price']) if price_data else float(bs.get('price', 0))
        if price <= 0:
            continue

        # ── 从state提取关键维度 ──────────────────────────
        momentum    = bs.get('momentum', {})
        sentiment   = bs.get('sentiment', {})
        smc         = bs.get('smc', {}) or {}
        key_levels  = bs.get('key_levels', {})

        hurst_raw   = str(bs.get('_breakdown_full94', {}) or {})
        # Hurst从breakdown提取
        import re
        hm = re.search(r'H=([\d.]+)', str(bs))
        hurst_now = float(hm.group(1)) if hm else 0.5

        oi_now      = float(sentiment.get('oi', 0) or 0)
        lsr_big     = float(sentiment.get('long_short_ratio', 50) or 50)
        regime      = str(bs.get('regime', 'CHOP_MID'))

        # 止损墙/支撑池（来自上次分析的清算地图）
        liq_data = DATA / f'liq_heatmap_{sym.lower()}.json'
        liq_short = 0.0
        liq_long  = 0.0
        try:
            if liq_data.exists():
                ld = json.loads(liq_data.read_text())
                liq_short = float(ld.get('nearest_short', 0) or 0)
                liq_long  = float(ld.get('nearest_long', 0) or 0)
        except Exception:
            pass  # [WARN] structure_sentinel: silent
        # 从key_levels回退
        if liq_short <= 0:
            liq_short = price * 1.02
        if liq_long <= 0:
            liq_long  = price * 0.98

        # CVD：先读realtime文件，不存在则从brahma_state.extra读
        cvd_file = DATA / f'cvd_realtime_{sym.lower()}.json'
        cvd_1h = 0.0
        try:
            if cvd_file.exists():
                cvd_d = json.loads(cvd_file.read_text())
                cvd_1h = float(cvd_d.get('cvd_1h', 0) or 0)
            else:
                # fallback: brahma_state.extra.order_flow or extra._snap_for_xgb
                _of = (bs.get('extra', {}) or {}).get('order_flow', {}) or {}
                cvd_1h = float(_of.get('cvd_1h', _of.get('cvd', 0)) or 0)
        except Exception:
            pass  # [WARN] structure_sentinel: silent
        # 实时OI（轻量拉取）
        oi_data = _fetch(f'https://fapi.binance.com/fapi/v1/openInterest?symbol={sym_full}')
        oi_live = float(oi_data['openInterest']) if oi_data else oi_now

        # 实时LSR
        # [Fix 2026-10-02] D4散户拥挤用globalLongShortAccountRatio(全市场)
        # 原topLongShortAccountRatio=大户比例，永远不超65%，D4永远不触发
        lsr_data = _fetch(
            f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio'
            f'?symbol={sym_full}&period=5m&limit=1'
        )
        lsr_live = float(lsr_data[0]['longAccount']) * 100 if lsr_data else lsr_big

        # ── D1: Hurst越过趋势区 ──────────────────────────
        if hurst_now >= HURST_TREND and hurst_now < 0.75:
            # 只在从随机区跨越时触发（避免持续趋势重复推送）
            triggers.append({
                'sym': sym, 'dim': 'D1_HURST', 'price': price,
                'title': f'🔥 {sym} Hurst={hurst_now:.3f} 越过趋势区',
                'detail': f'Hurst={hurst_now:.3f}≥{HURST_TREND} · 体制切换前兆 · {regime}',
                'priority': 'HIGH',
            })

        # ── D4: 散户LSR拥挤 ──────────────────────────────
        if lsr_live >= LSR_RETAIL_CROWDED:
            triggers.append({
                'sym': sym, 'dim': 'D4_LSR', 'price': price,
                'title': f'⚠️ {sym} 散户多头拥挤 {lsr_live:.1f}%',
                'detail': f'散户LSR={lsr_live:.1f}%≥{LSR_RETAIL_CROWDED}% · 猎杀信号激活',
                'priority': 'HIGH',
            })

        # ── D5: 价格触碰止损墙 ───────────────────────────
        wall_dist_pct = abs(price - liq_short) / price if liq_short > 0 else 1
        if wall_dist_pct <= PRICE_WALL_PCT and liq_short > price:
            triggers.append({
                'sym': sym, 'dim': 'D5_WALL', 'price': price,
                'title': f'🎯 {sym} 触碰空头止损墙 ${liq_short:,.0f}',
                'detail': f'当前${price:,.0f} 距止损墙{wall_dist_pct*100:.2f}% · 空单触发区',
                'priority': 'CRITICAL',
            })

        # ── D6: 价格触碰支撑池 ───────────────────────────
        pool_dist_pct = abs(price - liq_long) / price if liq_long > 0 else 1
        if pool_dist_pct <= PRICE_WALL_PCT and liq_long < price:
            triggers.append({
                'sym': sym, 'dim': 'D6_POOL', 'price': price,
                'title': f'🟢 {sym} 触碰多头支撑池 ${liq_long:,.0f}',
                'detail': f'当前${price:,.0f} 距支撑池{pool_dist_pct*100:.2f}% · 多单触发区',
                'priority': 'CRITICAL',
            })

        # ── D3: CVD突破 ──────────────────────────────────
        if abs(cvd_1h) >= CVD_BURST_THRESHOLD:
            direction = '买方' if cvd_1h > 0 else '卖方'
            triggers.append({
                'sym': sym, 'dim': 'D3_CVD', 'price': price,
                'title': f'📊 {sym} CVD突破 {cvd_1h:+.0f}',
                'detail': f'CVD 1H={cvd_1h:+.0f} · {direction}主导突破阈值{CVD_BURST_THRESHOLD}',
                'priority': 'MED',
            })


    # ── D2: OI方向反转（连续下跌→连续上涨，最强入场信号）──
    # [2026-10-02 苏摩111 封印] 今日错过BTC多单根因——OI反转未感知
    oi_hist = _fetch(
        f'https://fapi.binance.com/futures/data/openInterestHist'
        f'?symbol={sym_full}&period=1h&limit=5'
    )
    try:
        if oi_hist and len(oi_hist) >= 4:
            oi_vals = [float(o['sumOpenInterest']) for o in oi_hist]
            # 检测：前N根连续下跌，最新1~2根转为上涨
            recent_up   = oi_vals[-1] > oi_vals[-2]          # 最新1h在涨
            prev_down   = all(oi_vals[i] < oi_vals[i-1]      # 之前连续下跌
                              for i in range(1, len(oi_vals)-1))
            chg_pct     = (oi_vals[-1] - oi_vals[-3]) / oi_vals[-3] * 100
            if recent_up and prev_down and chg_pct > 0.05:   # 反转+小幅增仓确认
                oi_seq_str = ' → '.join(f'{v:.0f}' for v in oi_vals)
                triggers.append({
                    'sym': sym, 'dim': 'D2_OI_REVERSAL', 'price': price,
                    'title': f'🔄 {sym} OI反转！连跌后首次上涨 +{chg_pct:.2f}%',
                    'detail': f'OI序列: {oi_seq_str} | 多头入场信号激活',
                    'priority': 'CRITICAL',
                })
    except Exception as _oi_e:
        print(f'[sentinel] D2_OI_REVERSAL失败: {_oi_e}', file=sys.stderr)

    # ── D7: 果蝇三条件 score≥2（breakout_watch结果文件，零API消耗）──
    bw_file = DATA / 'breakout_watch_latest.json'
    try:
        if bw_file.exists():
            import time as _t2
            bw_age = _t2.time() - bw_file.stat().st_mtime
            if bw_age < 1800:  # 30min内的结果有效
                bw_data = json.loads(bw_file.read_text())
                for sym_full, result in bw_data.get('results', {}).items():
                    sym_short = sym_full[:-4] if sym_full.endswith('USDT') and sym_full in ('BTCUSDT','ETHUSDT') else None
                    if not sym_short: continue
                    score = result.get('score', 0)
                    level = result.get('level', 'NORMAL')
                    if score >= 2:
                        c1 = result.get('c1_volume', {})
                        c2 = result.get('c2_lsr', {})
                        c3 = result.get('c3_chop', {})
                        detail = f"量能{c1.get('vol_ratio',0):.1f}x / 轧空{'✅' if c2.get('ok') else '❌'} / 弹簧{'✅' if c3.get('ok') else '❌'}"
                        triggers.append({
                            'sym': sym_short, 'dim': 'D7_BREAKOUT', 'price': c1.get('cur_price', 0),
                            'title': f'🚀 {sym_short} 果蝇突破 {score}/3条件满足',
                            'detail': f'level={level} · {detail}',
                            'priority': 'CRITICAL' if score >= 3 else 'HIGH',
                        })
    except Exception as _bw_e:
        print(f'[sentinel] D7果蝇读取失败: {_bw_e}', file=sys.stderr)

    # ── D8: OI突变（15min内变化>0.5%）──────────────────────────────
    # [封印 2026-10-07 苏摩111] 触发器改造：OI突变=新仓位建立事件
    try:
        oi_15m = _fetch(
            f'https://fapi.binance.com/futures/data/openInterestHist'
            f'?symbol={sym_full}&period=15m&limit=3'
        )
        if oi_15m and len(oi_15m) >= 2:
            _oi_vals15 = [float(o['sumOpenInterest']) for o in oi_15m]
            _oi_chg_pct = abs(_oi_vals15[-1] - _oi_vals15[0]) / _oi_vals15[0] * 100
            if _oi_chg_pct >= 0.5:
                _oi_dir = '建多' if _oi_vals15[-1] > _oi_vals15[0] else '建空'
                triggers.append({
                    'sym': sym, 'dim': 'D8_OI_SPIKE', 'price': price,
                    'title': f'🚨 {sym} OI突变 +{_oi_chg_pct:.2f}%/15min',
                    'detail': f'OI 15min变化{_oi_chg_pct:.2f}% · {_oi_dir}信号 · 建议实时分析',
                    'priority': 'HIGH',
                })
    except Exception as _oi8_e:
        print(f'[sentinel] D8_OI_SPIKE失败: {_oi8_e}', file=sys.stderr)

    # ── [2026-11-06 苏摩111] 四个预判缺口封印 ──────────────────────────────
    # 根因：11-05止损事故完整根因链 = 下列四个信号均未推送

    # ── 缺口①: OI量价背离（顶部提前12H预警）────────────────────────
    # 价格创新高 + OI不创新高 = 空头止损推涨末段 = 顶部
    try:
        _k1h_d = _fetch(
            f'https://fapi.binance.com/fapi/v1/klines'
            f'?symbol={sym_full}&interval=1h&limit=24'
        )
        _oi_d = _fetch(
            f'https://fapi.binance.com/futures/data/openInterestHist'
            f'?symbol={sym_full}&period=1h&limit=24'
        )
        if _k1h_d and _oi_d and len(_k1h_d) >= 12 and len(_oi_d) >= 12:
            _px_vals  = [float(x[4]) for x in _k1h_d]
            _oi_vals  = [float(x['sumOpenInterest']) for x in _oi_d]
            _px_max6  = max(_px_vals[-6:]);  _px_max12 = max(_px_vals[-12:])
            _oi_max6  = max(_oi_vals[-6:]);  _oi_max12 = max(_oi_vals[-12:])
            # 近6H价格新高 但 OI未创新高 = 背离
            _px_new_high = _px_max6 >= _px_max12 * 0.999
            _oi_no_high  = _oi_max6 < _oi_max12 * 0.998
            if _px_new_high and _oi_no_high:
                _div_pct = round((_oi_max12 - _oi_max6) / _oi_max12 * 100, 2)
                triggers.append({
                    'sym': sym, 'dim': 'D9_OI_DIVERGE', 'price': price,
                    'title': f'⚠️ {sym} OI量价背离预警！价格新高但OI落{_div_pct:.2f}%',
                    'detail': f'6H价格高=${_px_max6:,.0f} OI低于12H高{_div_pct:.2f}% = 空头止损推涨末段，减仓预警',
                    'priority': 'HIGH',
                })
    except Exception as _d9e:
        print(f'[sentinel] D9_OI_DIVERGE失败: {_d9e}', file=sys.stderr)

    # ── 缺口②: 4H OI<-3% 止多警报 ────────────────────────────────────
    # 单朹4H OI下降>3% = 機构去杠杆事件 = 立即止损所有多单
    try:
        _oi4h = _fetch(
            f'https://fapi.binance.com/futures/data/openInterestHist'
            f'?symbol={sym_full}&period=4h&limit=3'
        )
        if _oi4h and len(_oi4h) >= 2:
            _oi4h_vals = [float(x['sumOpenInterest']) for x in _oi4h]
            _oi4h_chg  = (_oi4h_vals[-1] - _oi4h_vals[-2]) / _oi4h_vals[-2] * 100
            if _oi4h_chg < -3.0:
                triggers.append({
                    'sym': sym, 'dim': 'D10_OI_4H_CRASH', 'price': price,
                    'title': f'🚨 {sym} 4H OI急降{_oi4h_chg:.2f}%！机构去杠杆事件',
                    'detail': f'4H OI变化{_oi4h_chg:.2f}% < -3%阈值 = 履历级大规模平仓 → 立即止损所有多单！',
                    'priority': 'CRITICAL',
                })
    except Exception as _d10e:
        print(f'[sentinel] D10_OI_4H_CRASH失败: {_d10e}', file=sys.stderr)

    # ── 缺口③: LSR单小时变化率>5% 加速信号 ─────────────────────────────
    # 散户LSR单小时急升>5% = 散户恐慰追多 = 下跌加速信号
    try:
        _lsr_hist = _fetch(
            f'https://fapi.binance.com/futures/data/globalLongShortAccountRatio'
            f'?symbol={sym_full}&period=1h&limit=4'
        )
        if _lsr_hist and len(_lsr_hist) >= 2:
            _lsr_vals = [round(float(x['longAccount'])*100, 1) for x in _lsr_hist]
            _lsr_delta = _lsr_vals[-1] - _lsr_vals[-2]  # 单小时变化
            _lsr_delta2= _lsr_vals[-1] - _lsr_vals[0]   # 3小时内累计
            if _lsr_delta >= 5.0 or _lsr_delta2 >= 8.0:
                triggers.append({
                    'sym': sym, 'dim': 'D11_LSR_SPIKE', 'price': price,
                    'title': f'⚠️ {sym} 散户LSR急升+{_lsr_delta:.1f}%/H！恐慷追多加速',
                    'detail': (
                        f'散户LSR: {" → ".join(str(v) for v in _lsr_vals)}'
                        f' | 1H内+{_lsr_delta:.1f}% 3H累计+{_lsr_delta2:.1f}%'
                        f' = 散户大量涌入做多 = 主力猎杀燃料被充'
                    ),
                    'priority': 'HIGH',
                })
    except Exception as _d11e:
        print(f'[sentinel] D11_LSR_SPIKE失败: {_d11e}', file=sys.stderr)

    # ── 缺口④: Taker持续偏空预警 ─────────────────────────────────────
    # [2026-11-06 模拟测试100次修正] 5M单根<0.70噪音多(精准率25%)
    # 修正：1H Taker连续2根<0.85 + OI同向下降 = 机构持续卖出信号
    try:
        _tk1h = _fetch(
            f'https://fapi.binance.com/futures/data/takerlongshortRatio'
            f'?symbol={sym_full}&period=1h&limit=4'
        )
        _oi1h_tk = _fetch(
            f'https://fapi.binance.com/futures/data/openInterestHist'
            f'?symbol={sym_full}&period=1h&limit=3'
        )
        if _tk1h and len(_tk1h) >= 2:
            _tk1h_vals = [round(float(x.get('buySellRatio', 1)), 3) for x in _tk1h]
            _tk1h_last = _tk1h_vals[-1]
            _tk1h_prev = _tk1h_vals[-2]
            _consec_bear = _tk1h_last < 0.85 and _tk1h_prev < 0.90
            _oi_falling = False
            if _oi1h_tk and len(_oi1h_tk) >= 2:
                _oi_falling = float(_oi1h_tk[-1]['sumOpenInterest']) < float(_oi1h_tk[-2]['sumOpenInterest'])
            if _consec_bear and _oi_falling:
                _avg2 = round((_tk1h_last + _tk1h_prev) / 2, 3)
                triggers.append({
                    'sym': sym, 'dim': 'D12_TAKER_EXTREME', 'price': price,
                    'title': f'🔴 {sym} Taker持续偏空{_tk1h_last}+OI下降=卖方主导',
                    'detail': (
                        f'1H Taker序列: {_tk1h_vals}'
                        f' | 连续偏空均值={_avg2} + OI同向下降'
                        f' = 机构持续1H主动卖出，非短暂噪音'
                        f' = 运行brahma_full_analysis确认方向'
                    ),
                    'priority': 'HIGH',
                })
    except Exception as _d12e:
        print(f'[sentinel] D12_TAKER_EXTREME失败: {_d12e}', file=sys.stderr)

    return triggers


def _read_latest_vip(sym: str) -> str:
    """从 state_btc/eth（near_short优先）+ liq_heatmap 读精确VIP关键点位
    [Fix 2026-11-20 苏摩111] 优先读 state.near_short，不再依赖 liq_heatmap 更新
    根因：ETH near_short=None时 liq_heatmap 格式变化导致永远返回fallback文字
    """
    try:
        sym_lower = sym.lower()
        price_now = 0.0
        state_file = DATA / f'brahma_state_{sym_lower}.json'
        bs = {}
        if state_file.exists():
            bs = json.loads(state_file.read_text())
            price_now = float(bs.get('price', 0) or 0)

        # 优先1：state.near_short（最准确）
        ns_lo = float(bs.get('near_short_entry_lo', 0) or 0)
        ns_sl = float(bs.get('near_short_sl', 0) or 0)
        ns_rr = float(bs.get('near_short_rr', 0) or 0)
        ns_tp = float(bs.get('near_short_tp', 0) or 0)
        # [Step0铁律 2026-11-22 苏摩111] SHORT: 24H高>=SL → 信号已死，不显示
        if ns_lo > 0 and ns_sl > 0:
            try:
                import requests as _rq_vip
                _24h = _rq_vip.get(f'https://fapi.binance.com/fapi/v1/ticker/24hr?symbol={sym_lower.upper()}USDT',timeout=3).json()
                _hi24 = float(_24h.get('highPrice',0) or 0)
                if _hi24 >= ns_sl:
                    ns_lo = ns_sl = ns_rr = ns_tp = 0  # 信号已死，清零
            except Exception: pass
        gex = float(bs.get('gex_magnet_dist_pct', 0) or 0)
        gex_s = 'GEX✅' if gex >= 0.5 else f'GEX⚠️{gex:.2f}%'
        if ns_lo > 0:
            tp_s = f'TP ${ns_tp:,.0f}' if ns_tp > 0 else ''
            return (
                f'🔴 空单区 ${ns_lo:,.0f}  SL ${ns_sl:,.0f}  RR{ns_rr:.1f}  {tp_s}\n'
                f'现价=${price_now:,.0f} | {gex_s}'
            )

        # 优先2：liq_heatmap 计算（state无near_short时）
        # [时效门控 2026-11-27 苏摩111] liq_heatmap超过240min不用于生成入场区
        import os as _os_sen, time as _t_sen
        liq_file_tmp = DATA / f'liq_heatmap_{sym_lower}usdt.json'
        if liq_file_tmp.exists():
            _liq_age_min = (_t_sen.time() - _os_sen.path.getmtime(str(liq_file_tmp))) / 60
            if _liq_age_min > 240:
                return f'⏰ 清算热图数据过期({_liq_age_min:.0f}min)，等待刷新后推送精确入场区'
        liq_short, liq_long = 0.0, 0.0
        liq_file = DATA / f'liq_heatmap_{sym_lower}usdt.json'
        if liq_file.exists():
            ld = json.loads(liq_file.read_text())
            if not price_now:
                price_now = float(ld.get('price', 0) or 0)
            liq_short = float(ld.get('nearest_short_liq', 0) or 0)
            liq_long  = float(ld.get('nearest_long_liq', 0) or 0)

        # 兜底：用价格估算
        if liq_short <= 0 and price_now > 0:
            liq_short = round(price_now * 1.02, 1)
            liq_long  = round(price_now * 0.98, 1)

        if liq_short > 0:
            entry_s_lo = round(liq_short * 0.995, 1)
            sl_s = round(liq_short * 1.012, 1)
            return (
                f'🔴 空单区 ${entry_s_lo:,.0f}~${liq_short:,.0f}  SL ${sl_s:,.0f}\n'
                f'🟢 多单区 ${liq_long:,.0f}  现价=${price_now:,.0f} | {gex_s}'
            )
    except Exception:
        pass
    return '（waiting for state_refresh）'


def _quick_three_party(sym: str, dim: str, price: float) -> str:
    """
    Astra模式精简三方快评 [2026-10-02 苏摩111封印]
    CRITICAL级信号触发时的5s内快评，不跑80维，纯读缓存
    对标 @thedelost 架构：主力持续跑，架构师只在关键节点介入
    """
    try:
        sym_l = sym.lower()
        # [state_store 2026-10-02 苏摩111] 统一读取接口，带30s缓存
        import sys as _ss_sys
        _ss_sys.path.insert(0, str(Path(__file__).parent.parent / 'brahma_brain'))
        try:
            from state_store import get_state as _gs, get_liq as _gl
            bs = _gs(sym)
            _sl, _ll = _gl(sym)
            ld = {'nearest_short_liq': _sl, 'nearest_long_liq': _ll}
        except Exception:
            bs_f  = DATA / f'brahma_state_{sym_l}.json'
            liq_f = DATA / f'liq_heatmap_{sym_l}usdt.json'
            bs  = json.loads(bs_f.read_text()) if bs_f.exists() else {}
            ld  = json.loads(liq_f.read_text()) if liq_f.exists() else {}
        bw_f  = DATA / 'breakout_watch_latest.json'
        bw  = json.loads(bw_f.read_text()) if bw_f.exists() else {}

        regime  = bs.get('regime', 'CHOP_MID')
        # hurst读取：优先market_state_raw.hurst_4h，再ensemble.raw_vec.hurst，再顶层hurst_4h/hurst，再兜底0.5
        # [Fix 2026-12-01 苏摩111] 增加顶层字段读取，与state_store.get_hurst()保持一致
        _ms = bs.get('market_state_raw', {})
        _ens = bs.get('extra', {}).get('ensemble', {}).get('raw_vec', {})
        hurst   = float(_ms.get('hurst_4h') or _ens.get('hurst')
                        or bs.get('hurst_4h') or bs.get('hurst') or 0.5)  # 兜底0.5(随机游走)
        kl      = bs.get('key_levels', {})
        resist  = kl.get('resistance', [price*1.02])
        support = kl.get('support', [price*0.98])
        r1      = resist[0] if resist else price * 1.02
        s1      = support[0] if support else price * 0.98
        liq_s   = float(ld.get('nearest_short_liq', price*1.02) or price*1.02)
        liq_l   = float(ld.get('nearest_long_liq',  price*0.98) or price*0.98)
        bw_sym  = bw.get('results', {}).get(f'{sym}USDT', {})
        bw_score= bw_sym.get('score', 0)

        # 方向逻辑（纯规则，0 LLM）
        dist_wall = (liq_s - price) / price * 100
        dist_pool = (price - liq_l) / price * 100

        if dim == 'D2_OI_REVERSAL':
            quant = f'OI反转=多头入场先行指标。距止损墙{dist_wall:.1f}%，现在是低位布多的窗口。'
            damo  = f'统计上OI反转后2h内价格跟涨概率>65%。'
            trader= f'等1H收阳确认，止损支撑池${liq_l:,.1f}下方。'
            bias  = '🟢 偏多'
        elif dim in ('D5_WALL', 'D4_LSR'):
            quant = f'价格触碰止损墙${liq_s:,.1f}，空头止损密集区激活。'
            damo  = f'止损墙附近做空EV历史正值，RR≥2.0。'
            trader= f'挂空单${liq_s*0.995:,.1f}~${liq_s:,.1f}，止损${liq_s*1.02:,.1f}。'
            bias  = '🔴 偏空'
        elif dim == 'D6_POOL':
            quant = f'价格触碰支撑池${liq_l:,.1f}，多头清算区入场点。'
            damo  = f'支撑池接多历史WR≈60%，需量能确认。'
            trader= f'挂多单${liq_l:,.1f}~${liq_l*1.005:,.1f}，止损${liq_l*0.98:,.1f}。'
            bias  = '🟢 偏多'
        else:
            quant = f'H={hurst:.3f} 果蝇{bw_score}/3 方向待确认。'
            damo  = f'等主方向确认后入场。'
            trader= f'当前观察，不追价。'
            bias  = '⚪ 中性'

        return (
            f'━━━ 🏛️ 精简三方快评（Astra模式）━━━\n'
            f'🔬 量化：{quant}\n'
            f'📐 达摩院：{damo}\n'
            f'⚔️ 交易员：{trader}\n'
            f'**方向：{bias}** | H={hurst:.3f}\n'
            f'━━━ 发 `分析{sym}` 获取完整D1~D10 ━━━'
        )
    except Exception as e:
        return f'（快评读取失败: {e}）'


def _push_alert(trigger: dict) -> None:
    """推送触发信号到苏摩线程（含Astra精简三方快评）"""
    sym      = trigger['sym']
    price    = trigger['price']
    title    = trigger['title']
    detail   = trigger['detail']
    priority = trigger['priority']
    dim      = trigger['dim']
    ts_utc   = datetime.now(timezone.utc).strftime('%m/%d %H:%M UTC')

    # [Fix 2026-12-01 苏摩111] 根据信号方向选择VIP点位
    # OI反转/支撑池等多头信号 → 显示多单点位，不显示空单
    _long_dims = ('D2_OI_REVERSAL', 'D6_POOL')
    _short_dims = ('D5_WALL', 'D4_LSR', 'D1_LSR_CROWD', 'D3_OI_BURST')
    if dim in _long_dims:
        # 多头信号：读多单点位（liq_pool支撑附近）
        import json as _jvip
        try:
            _st_vip = _jvip.load(open(str(DATA / f'brahma_state_{sym.lower()}.json')))
            _liq_p = float(_st_vip.get('liq_pool',0) or 0)
            _liq_w = float(_st_vip.get('liq_wall',0) or 0)
            _atr_v = float(_st_vip.get('atr_1h',0) or 0)
            if _liq_p > 0 and _atr_v > 0:
                _sl_long = round(_liq_p * 0.985, 1)
                _rr_long = round((_liq_w - _liq_p) / (_liq_p - _sl_long), 1) if _liq_p > _sl_long else 0
                vip_hint = (f'🟢 多单区 ${_liq_p:,.0f}~${_liq_p*1.005:,.0f}  SL ${_sl_long:,.0f}  RR{_rr_long:.1f}\n'
                           f'🔴 空单区（非当前方向，仅参考）${_liq_w:,.0f}\n'
                           f'现价=${price:,.2f} | GEX{"✅" if float(_st_vip.get("gex_magnet_dist_pct",0) or 0)>=0.5 else "⛔"}\n')
            else:
                vip_hint = _read_latest_vip(sym)
        except Exception:
            vip_hint = _read_latest_vip(sym)
    else:
        vip_hint = _read_latest_vip(sym)
    priority_icon = {'CRITICAL': '🚨', 'HIGH': '⚠️', 'MED': '📡'}.get(priority, '📡')

    # [清理 2026-12-01 苏摩111] 三方快评/Astra模式已清理，不再追加
    astra_block = ''

    # [Fix-v2 2026-11-30 苏摩111] cf/score实时读取，与感知行同源
    import json as _jss, requests as _rqss
    try:
        _st_ss = _jss.load(open(str(DATA / f'brahma_state_{sym.lower()}.json')))
        _cf_ss = _st_ss.get('cf_action','WAIT')
        _sc_ss = float(_st_ss.get('score_final',0) or 0)
        _ns_lo_ss = float(_st_ss.get('near_short_entry_lo',0) or 0)
        # 实时验证near_short距离（与state_refresh同一套逻辑）
        if _ns_lo_ss > 0:
            try:
                _px_ss = float(_rqss.get(f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym.upper()}USDT',timeout=2).json().get('price',0) or 0)
                _dist_ss = (_ns_lo_ss - _px_ss) / _px_ss * 100 if _px_ss > 0 else 0
                if _dist_ss > 5.0 or _dist_ss < -2.0:
                    _cf_ss = 'WAIT'  # 距离失效，强制标注WAIT
            except Exception: pass
        _vip_label = '━━━ 参考VIP点位（当前无入场信号，cf=WAIT）━━━' if _cf_ss == 'WAIT' or _sc_ss < 80 else '━━━ 参考VIP点位 ━━━'
    except Exception:
        _vip_label = '━━━ 参考VIP点位 ━━━'
    msg = (
        f'{priority_icon} **结构感知触发** | {ts_utc}\n\n'
        f'**{title}**\n'
        f'{detail}\n\n'
        f'{_vip_label}\n'
        f'{vip_hint}'
        f'{astra_block}'
    )

    try:
        # [2026-10-02 苏摩111] 统一到push_hub单入口，不再裸Popen
        _ph_path = Path(__file__).parent / 'push_hub.py'
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location('push_hub', _ph_path)
        _ph = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_ph)
        # [Fix 2026-11-20 苏摩111] 加 dedup_key 防 */5min 重复推同一猎杀信号
        _dedup_dim = trigger.get('dim','?').replace(' ','_')
        _dedup_k = f'sentinel_{sym}_{_dedup_dim}_{int(__import__("time").time()//3600)}'
        _ph.push_jarvis(msg, priority='P1' if priority=='CRITICAL' else 'P2',
                       dedup_key=_dedup_k, dedup_ttl=3600)
        print(f'[sentinel] 推送成功: {sym} {trigger["dim"]} {priority}', flush=True)
    except Exception as e:
        print(f'[sentinel] 推送失败: {e}', file=sys.stderr)


def main():
    import signal as _sig
    _sig.signal(_sig.SIGALRM, lambda s, f: sys.exit(1))
    _sig.alarm(25)  # 25s强制超时

    state = _load_state()
    triggers = sense_btc_eth()

    if not triggers:
        print('[sentinel] 无触发 HEARTBEAT_OK', flush=True)
        return

    fired = 0
    for t in triggers:
        sym, dim = t['sym'], t['dim']
        if _is_cooled_down(state, sym, dim):
            print(f'[sentinel] {sym} {dim} 冷却中，跳过', flush=True)
            continue
        _push_alert(t)
        _mark_triggered(state, sym, dim)
        fired += 1

    _save_state(state)

    # [2026-10-02 苏摩111] VIP点位漂移检测 — 止损墙变化>0.5%推送版本更替通知
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location('vip_signal_tracker',
            Path(__file__).parent / 'vip_signal_tracker.py')
        _vt = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_vt)
        _vt.run(['BTC', 'ETH'])
    except Exception as _vte:
        pass  # [WARN] structure_sentinel: silent
    print(f'[sentinel] 本轮触发推送 {fired}/{len(triggers)} 条', flush=True)


if __name__ == '__main__':
    main()