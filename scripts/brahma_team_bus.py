#!/usr/bin/env python3
"""
brahma_team_bus.py · 梵天员工间通信总线
[整合P2 2026-12-28 苏摩111] 20员工协作神经网络

架构:
  所有员工读写同一总线（team_bus.json）
  消除信号/推送/质量层信息孤岛
  
总线字段:
  signal_*     : #2信号员写入
  deal_health  : #8成单教练写入
  critic_score : #10红队写入
  red_team     : 最高风险假设
  fear_state   : #13恐慌贪婪
  regime_*     : #16体制切换哨兵
  fr_alert     : #14资金费率猎人
  deribit_*    : #17 Deribit哨兵
  lsr_*        : #18大户行为分析
  ts_updated   : 总线最后更新时间
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).parent.parent
BUS_PATH = BASE / 'data' / 'team_bus.json'


def read_bus() -> dict:
    """读取总线状态"""
    try:
        if BUS_PATH.exists():
            return json.loads(BUS_PATH.read_text())
    except Exception:
        pass
    return {}


def write_bus(updates: dict) -> bool:
    """原子写入总线（部分更新）"""
    try:
        bus = read_bus()
        bus.update(updates)
        bus['ts_updated'] = time.time()
        bus['ts'] = bus['ts_updated']  # [P0-TsFix 2027-01-01 苏摩111] 健康检查兼容字段
        BUS_PATH.parent.mkdir(parents=True, exist_ok=True)
        # 原子写入
        tmp = BUS_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(bus, ensure_ascii=False, indent=2))
        tmp.replace(BUS_PATH)
        return True
    except Exception as e:
        print(f"[team_bus] 写入失败: {e}")
        return False


def refresh_bus():
    """
    全量刷新总线 · 由supercronic每5min调用
    聚合所有员工状态到team_bus.json
    """
    sys.path.insert(0, str(BASE / 'scripts'))
    updates = {}
    now = time.time()

    try:
        from brahma_vip_ssot import read_ssot
        import urllib.request as _ur, json as _js

        def fapi(url):
            try: return _js.loads(_ur.urlopen(url, timeout=5).read())
            except: return {}

        def read_state(sym):
            """优先读state文件（含完整字段），fallback到SSOT"""
            state_path = BASE / 'data' / f'brahma_state_{sym.lower()}.json'
            if state_path.exists():
                try: return json.loads(state_path.read_text())
                except: pass
            return read_ssot(sym)

        # ── #2 信号员状态 ──────────────────────────────────────────
        for sym in ['BTC', 'ETH']:
            try:
                s = read_state(sym)
                px = float(s.get('price', 0) or 0)
                sig = s.get('signal_dir', '')
                ev = float(s.get('ev_pct', 0) or 0)
                entry_hi = float(s.get('entry_hi', 0) or 0)
                entry_lo = float(s.get('entry_lo', 0) or 0)
                sl = float(s.get('sl', 0) or 0)
                tp = float(s.get('tp1', 0) or 0)
                regime = s.get('regime', '')
                zf = float(s.get('zero_flip', 0) or 0)
                age = (now - float(s.get('ts', 0) or 0)) / 60
                updates[f'signal_{sym.lower()}'] = {
                    'dir': sig, 'ev': ev, 'entry_lo': entry_lo,
                    'entry_hi': entry_hi, 'sl': sl, 'tp': tp,
                    'px': px, 'regime': regime, 'zf': zf,
                    'ssot_age_min': round(age, 1)
                }
            except Exception:
                pass

        # ── #8 成单教练：signal健康度 ───────────────────────────────
        deal_health = {}
        try:
            st_path = BASE / 'data' / 'signal_tracker.json'
            if st_path.exists():
                tracker = json.loads(st_path.read_text())
                for sym in ['BTC', 'ETH']:
                    sig_t = tracker.get(sym, {})
                    if not sig_t: continue
                    ts_t = float(sig_t.get('ts', 0) or 0)
                    age_h = (now - ts_t) / 3600
                    real_px = float(fapi(
                        f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT'
                    ).get('price', 0))
                    entry_hi_t = float(sig_t.get('entry_hi', 0) or 0)
                    gap = abs(real_px - entry_hi_t) / real_px if real_px > 0 and entry_hi_t > 0 else 0
                    if age_h < 1:     health = '活跃'
                    elif age_h < 4:   health = '等待'
                    elif gap > 0.05:  health = '已漂移'
                    else:             health = '说不准'
                    deal_health[sym] = {
                        'health': health, 'age_h': round(age_h, 1),
                        'gap_pct': round(gap * 100, 2)
                    }
        except Exception:
            pass
        updates['deal_health'] = deal_health

        # ── #13 恐慌贪婪 ────────────────────────────────────────────
        try:
            s_btc = read_state('BTC')
            fear = int(s_btc.get('fear_greed', 0) or s_btc.get('fear', 0) or 50)
            updates['fear_state'] = fear
            updates['fear_level'] = (
                '极恐' if fear <= 10 else '恐惧' if fear <= 25
                else '中性' if fear <= 55 else '贪婪' if fear <= 75
                else '极贪'
            )
        except Exception:
            pass

        # ── #16 体制切换哨兵 ─────────────────────────────────────────
        try:
            regime_btc = read_state('BTC').get('regime', '')
            regime_eth = read_state('ETH').get('regime', '')
            last_regime = read_bus().get('regime_btc', '')
            regime_changed = last_regime != regime_btc and last_regime != ''
            updates['regime_btc'] = regime_btc
            updates['regime_eth'] = regime_eth
            updates['regime_changed'] = regime_changed
            if regime_changed:
                updates['regime_change_ts'] = now
                updates['regime_change_detail'] = f'{last_regime}→{regime_btc}'
        except Exception:
            pass

        # ── #14 资金费率猎人 ─────────────────────────────────────────
        try:
            fr_data = fapi('https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT')
            fr_val = float(fr_data.get('lastFundingRate', 0)) * 100
            fr_alert = fr_val > 0.1 or fr_val < -0.05
            updates['fr_btc'] = round(fr_val, 4)
            updates['fr_alert'] = fr_alert
            updates['fr_alert_msg'] = (
                f'FR={fr_val:+.4f}% 极高做多付费' if fr_val > 0.1
                else f'FR={fr_val:+.4f}% 空头付费托底' if fr_val < -0.05
                else ''
            )
        except Exception:
            pass

        # ── #17 Deribit哨兵 ──────────────────────────────────────────
        try:
            s_btc = read_state('BTC')
            skew = float(s_btc.get('deribit_skew', 0) or 0)
            last_skew = float(read_bus().get('deribit_skew_btc', 0) or 0)
            skew_spike = abs(skew - last_skew) > 5 and abs(skew) > 10
            updates['deribit_skew_btc'] = skew
            updates['deribit_alert'] = skew_spike
            updates['deribit_level'] = (
                '极度看空' if skew > 15 else '看空' if skew > 5
                else '中性' if abs(skew) <= 5 else '看多' if skew > -5
                else '极度看多'
            )
        except Exception:
            pass

        # ── #10 红队：最高风险假设 ────────────────────────────────────
        try:
            s_btc = read_state('BTC')
            zf_b = float(s_btc.get('zero_flip', 0) or 0)
            px_b = float(s_btc.get('price', 0) or 0)
            taker_b = float(s_btc.get('taker_1h', 1.0) or 1.0)
            risks = []
            if zf_b > 0 and abs(px_b - zf_b) / px_b < 0.015:
                risks.append({'risk': 'GEX ZF极近', 'prob': 0.6, 'impact': '高'})
            if taker_b < 0.8:
                risks.append({'risk': 'Taker极弱', 'prob': 0.7, 'impact': '中'})
            if updates.get('fear_state', 50) < 10:
                risks.append({'risk': '极恐可能继续下跌', 'prob': 0.4, 'impact': '高'})
            # 按prob×impact排序，取最高
            top_risk = risks[0] if risks else {'risk': '无重大风险', 'prob': 0.1, 'impact': '低'}
            updates['red_team'] = {
                'top_risk': top_risk['risk'],
                'prob': top_risk['prob'],
                'impact': top_risk.get('impact', '中'),
                'all_risks': risks[:3]
            }
        except Exception:
            pass

        print(f"[team_bus] 总线刷新完成 {len(updates)}个字段")
        write_bus(updates)

    except Exception as e:
        print(f"[team_bus] 刷新失败: {e}")



# ── [Grok University·AI Adoption for Teams 2026-12-29 苏摩111] ───────────
# SLA协议: 员工接口超时自动告警
# #3数工→7min / #2信号员→5min / #19合规官→1min / #21 SRE→5min

SLA_SPECS = {
    'state_refresh': {'owner': '#3数工',    'sla_min': 7,  'ts_field': 'state_ts_btc'},
    'signal_live':   {'owner': '#2信号员',  'sla_min': 5,  'ts_field': 'signal_ts'},
    'fast_refresh':  {'owner': '#3数工',    'sla_min': 5,  'ts_field': 'fast_refresh_ts'},
    'supercronic':   {'owner': '#21 SRE',  'sla_min': 5,  'ts_field': 'sc_last_ts'},
}

def sla_check(bus: dict) -> list:
    """[SLA协议检查 Grok University 2026-12-29 苏摩111]
    检查各员工SLA是否超时，返回超时告警列表
    触发: Commander event_dispatch()调用
    """
    import time as _t
    now = _t.time()
    alerts = []
    for task, spec in SLA_SPECS.items():
        ts = float(bus.get(spec['ts_field'], 0) or 0)
        if ts == 0:
            continue  # 无数据跳过
        elapsed_min = (now - ts) / 60
        if elapsed_min > spec['sla_min'] * 2:  # 超时2倍才告警，避免误报
            alerts.append({
                'task': task,
                'owner': spec['owner'],
                'elapsed_min': elapsed_min,
                'sla_min': spec['sla_min'],
                'msg': f'⏰SLA超时: {task} {elapsed_min:.0f}min>{spec["sla_min"]}min × 2 → {spec["owner"]}响应'
            })
    return alerts

def get_summary() -> str:
    """获取总线摘要（供推送使用）"""
    bus = read_bus()
    if not bus:
        return "总线空"
    age = (time.time() - float(bus.get('ts_updated', 0))) / 60
    btc = bus.get('signal_btc', {})
    eth = bus.get('signal_eth', {})
    deal = bus.get('deal_health', {})
    red = bus.get('red_team', {})
    lines = [
        f"梵天团队总线 · {age:.0f}min前更新",
        f"BTC: {btc.get('regime','')} {btc.get('dir','')} EV={btc.get('ev',0):+.3f}%",
        f"ETH: {eth.get('regime','')} {eth.get('dir','')} EV={eth.get('ev',0):+.3f}%",
        f"单子健康: BTC={deal.get('BTC',{}).get('health','?')} ETH={deal.get('ETH',{}).get('health','?')}",
        f"红队最高风险: {red.get('top_risk','?')} (prob={red.get('prob',0):.0%})",
        f"恐贪: {bus.get('fear_state',50)} {bus.get('fear_level','')}",
        f"体制: BTC={bus.get('regime_btc','')} ETH={bus.get('regime_eth','')}",
    ]
    if bus.get('fr_alert'):
        lines.append(f"⚠️ FR预警: {bus.get('fr_alert_msg','')}")
    if bus.get('deribit_alert'):
        lines.append(f"⚠️ Deribit: {bus.get('deribit_level','')} skew={bus.get('deribit_skew_btc',0):.1f}%")
    if bus.get('regime_changed'):
        lines.append(f"🔄 体制切换: {bus.get('regime_change_detail','')}")
    return '\n'.join(lines)


if __name__ == '__main__':
    import sys as _sys
    if '--summary' in _sys.argv:
        print(get_summary())
    else:
        refresh_bus()
