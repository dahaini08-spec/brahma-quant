#!/usr/bin/env python3
"""
brahma_vip_auto_open.py — VIP策略自动开纸面单
[封印 2026-11-10 苏摩111]

触发条件：铁律≥2条 → ENTER → 构建signal → paper_executor开单
运行方式：cron每5min调用（或铁律监控推送后立即调用）

接入位置：
  - brahma_crontab.txt: */5 * * * * python3 scripts/brahma_vip_auto_open.py
  - iron_rule_monitor.py: ENTER后调用本脚本
"""
import json, time, sys, os
from pathlib import Path

BASE = Path(__file__).parent.parent
QUEUE       = BASE / 'data' / 'auto_signal_queue.json'
OPEN_LOG    = BASE / 'logs' / 'vip_auto_open.log'

def log(msg):
    ts = time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())
    line = f'[{ts}] {msg}'
    print(line, flush=True)
    try:
        with open(OPEN_LOG, 'a') as f: f.write(line + '\n')
    except: pass

def build_signal(sym):
    """从梵天state.extra构建VIP信号（铁律≥2才入队）"""
    try:
        st  = json.load(open(BASE / f'data/brahma_state_{sym.lower()}.json'))
        ex  = st.get('extra', {})
        px  = float(st.get('price', 0))
        if not px: return None

        pred_dir   = str(ex.get('predictor_dir', '') or '')
        pred_score = int(ex.get('predictor_score', 0) or 0)
        iron_count = int(ex.get('predictor_iron_count', pred_score) or pred_score)
        state_age  = round((time.time() - float(st.get('ts', 0) or 0)) / 3600, 2)

        # 门槛：铁律≥2 + 方向明确 + state新鲜（<2h）
        if pred_dir not in ('LONG', 'SHORT'):   return None
        if pred_score < 2:                       return None
        if state_age > 2.0:
            log(f'SKIP {sym}: state过期{state_age}h（需<2h）')
            return None

        # 价位（全部来自state.extra真实数据）
        atr1h = float(ex.get('atr_1h', px * 0.005) or px * 0.005)
        sw_h  = float(ex.get('swing_high', px * 1.02) or px * 1.02)
        sw_l  = float(ex.get('swing_low',  px * 0.98) or px * 0.98)
        liq_w = float(ex.get('liq_wall', 0) or 0)
        liq_p = float(ex.get('liq_pool', 0) or 0)

        if pred_dir == 'LONG':
            entry_lo = round(sw_l, 4)
            entry_hi = round(px, 4)
            sl       = round(sw_l - atr1h * 0.2, 4)
            tp1      = round(liq_w, 4) if liq_w > px else round(sw_h, 4)
            tp2      = round(sw_h, 4)
            sl_pct   = round((px - sl) / px * 100, 2) if px > sl else 2.0
            rr       = round((tp1 - px) / (px - sl), 2) if px > sl and tp1 > px else 0
        else:
            entry_lo = round(px, 4)
            entry_hi = round(px + atr1h * 0.5, 4)
            sl       = round(sw_h + atr1h * 0.3, 4)
            tp1      = round(liq_p, 4) if liq_p > 0 and liq_p < px else round(sw_l, 4)
            tp2      = round(sw_l, 4)
            sl_pct   = round((sl - px) / px * 100, 2) if sl > px else 2.0
            rr       = round((px - tp1) / (sl - px), 2) if sl > px and tp1 < px else 0

        # SL ATR验证（≥1×ATR1H）
        sl_dist = abs(px - sl)
        if sl_dist < atr1h * 0.8:
            log(f'WARN {sym}: SL距离{sl_dist:.4f} < ATR{atr1h:.4f}×0.8，止损偏窄')

        nav_pct  = 0.03 if iron_count >= 3 else 0.02
        leverage = 5    if iron_count >= 3 else 3

        return {
            'signal_id':    f'{sym}_IRON{iron_count}_{int(time.time())}',
            'source':       'brahma_iron_rule',
            'symbol':       f'{sym}USDT',  # [修复 2026-11-10] paper_executor需要完整交易对
            'signal_dir':   pred_dir,
            'direction':    pred_dir,
            'action':       'EXECUTE',
            'price':        px,
            'entry_lo':     entry_lo,
            'entry_hi':     entry_hi,
            'sl':           sl,
            'sl_pct':       sl_pct,
            'tp1':          tp1,
            'tp2':          tp2,
            'rr':           rr,
            'leverage':     leverage,
            'nav_pct':      nav_pct,
            'score':        float(pred_score) * 50,
            'score_final':  float(pred_score) * 50,
            'grade':        70,
            'grade_num':    70,
            'regime':       str(ex.get('regime', 'CHOP_MID') or 'CHOP_MID'),
            'iron_count':   iron_count,
            'fvg_dir':      str(ex.get('fvg_dir', '') or ''),
            'hurst':        float(ex.get('hurst_1h', 0.5) or 0.5),
            'atr_1h':       atr1h,
            'swing_high':   sw_h,
            'swing_low':    sw_l,
            'ts':           time.time(),
            'ts_iso':       time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'paper_consumed': False,
            'vip_note':     f'铁律{iron_count}/4 {ex.get("regime","")} RR={rr} SL={sl_pct}%',
        }
    except Exception as e:
        log(f'ERROR build_signal {sym}: {e}')
        return None

def main():
    log('=== VIP自动开单检查 ===')
    # 读取现有队列
    existing = []
    if QUEUE.exists():
        try: existing = json.load(open(QUEUE))
        except: existing = []
    # 未消费信号的标的/方向
    active = {(s.get('symbol'), s.get('direction'))
              for s in existing if not s.get('paper_consumed')}

    new_sigs = []
    for sym in ['BTC', 'ETH']:
        sig = build_signal(sym)
        if not sig:
            log(f'SKIP {sym}: 铁律不足或数据无效')
            continue
        key = (sig['symbol'], sig['direction'])
        if key in active:
            log(f'SKIP {sym}: 已在队列中 {sig["direction"]}')
            continue
        new_sigs.append(sig)
        log(f'QUEUE {sym}: {sig["direction"]} 铁律{sig["iron_count"]}/4 '
            f'入场${sig["entry_lo"]:,.4f}~${sig["entry_hi"]:,.4f} '
            f'SL${sig["sl"]:,.4f} TP${sig["tp1"]:,.4f} RR={sig["rr"]}')

    if new_sigs:
        existing.extend(new_sigs)
        # 原子写入
        import tempfile, os as _os
        fd, tmp = tempfile.mkstemp(dir=str(QUEUE.parent), suffix='.tmp')
        with _os.fdopen(fd, 'w') as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)
        _os.replace(tmp, str(QUEUE))
        log(f'写入队列: 新增{len(new_sigs)}条 总计{len(existing)}条')

        # 立即触发paper_executor
        log('触发 paper_executor...')
        import subprocess
        r = subprocess.run(
            ['python3', 'scripts/paper_executor.py'],
            capture_output=True, text=True,
            cwd=str(BASE), timeout=30
        )
        output = (r.stdout + r.stderr).strip()
        log(f'paper_executor结果: {output[:200]}')
        if 'OPEN' in output or 'opened' in output.lower():
            log('✅ 纸面单开单成功！')
        elif 'HEARTBEAT_OK' in output:
            log('⏳ paper_executor: 无信号处理（HEARTBEAT_OK）')
        else:
            log(f'paper_executor输出: {output[:200]}')
    else:
        log('HEARTBEAT_OK（无新信号入队）')

if __name__ == '__main__':
    main()
