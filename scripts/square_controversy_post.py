#!/usr/bin/env python3
"""
square_controversy_post.py — 争议性立场帖
[2026-12-20 苏摩111] IP运营核心武器：「我今天的操作」驱动最高评论率
"""
try:
    from square_base import post_to_square as _sb_post, BRAND_SUFFIX as _sb_brand  # [P4-1]
except ImportError:
    _SQUARE_BASE_OK = False
import json, time, sys, urllib.request, ssl
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / 'square'))
sys.path.insert(0, str(Path(__file__).parent))

SQUARE_KEY = 'd9f19e3f6ba3480584db27b09bec0f27'
SQUARE_URL = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'
LOG = Path(__file__).parent.parent / 'data' / 'square_post_log.jsonl'
DEDUP = Path(__file__).parent.parent / 'data' / 'controversy_dedup.json'

def get_market_data():
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    result = {}
    for sym in ['BTC','ETH']:
        try:
            p = json.loads(urllib.request.urlopen(
                f'https://fapi.binance.com/fapi/v1/ticker/price?symbol={sym}USDT',timeout=5,context=ctx).read())
            result[sym] = float(p['price'])
        except: result[sym] = 0
    try:
        # [刀B 2026-12-22] brahma_state_btc.json → SSOT统一
        import sys as _scc; _scc.path.insert(0, str(Path(__file__).parent))
        from brahma_vip_ssot import read_ssot as _rs_cc
        st = _rs_cc('BTC')
        result['regime'] = st.get('regime','?')
        result['signal'] = st.get('signal_dir','?')
        result['lsr'] = float(st.get('lsr_retail',65) or 65)
        result['liq_wall'] = float(st.get('liq_wall',0) or 0)
        result['liq_pool'] = float(st.get('liq_pool',0) or 0)
    except: pass
    return result

def already_posted_today():
    if not DEDUP.exists(): return False
    d = json.loads(DEDUP.read_text())
    return d.get('last_date') == time.strftime('%Y-%m-%d')

def build_controversy(d):
    btc = d.get('BTC', 46000)
    lsr = d.get('lsr', 65)
    wall = d.get('liq_wall', 0)
    pool = d.get('liq_pool', 0)
    signal = d.get('signal','SHORT')

    if signal == 'SHORT' and wall > btc * 1.001:
        entry = round(btc * 1.005, 0)
        sl = round(wall * 1.015, 0)
        tp = round(pool, 0) if pool > 0 and pool < btc * 0.99 else round(btc * 0.975, 0)
        rr = round(abs(entry - tp) / max(abs(sl - entry), 1), 1)
        return f"""我今天在等一个空单，说出来你们来评判对不对。

BTC现在${btc:,.0f}，散户{lsr:.0f}%做多——止损墙就在${wall:,.0f}上方。

我的计划：
  等BTC反弹到${entry:,.0f}附近，1小时K线收阴确认
  空单入场，止损${sl:,.0f}（结构失效位）
  目标${tp:,.0f}（下方支撑池）
  RR≈{rr}，仓位S档5%，最多亏NAV的0.5%

你觉得这个计划对吗？
评论 A（对，我也这么看）B（错，止损位置不对）C（我的入场位不同——说出你的价位）

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
$BTC #合约交易 #永续合约"""
    elif signal == 'LONG' and pool > 0 and pool < btc * 0.999:
        entry = round(pool * 1.005, 0)
        sl = round(pool * 0.985, 0)
        tp = round(wall, 0) if wall > btc * 1.001 else round(btc * 1.025, 0)
        rr = round(abs(tp - entry) / max(abs(entry - sl), 1), 1)
        return f"""今天我空仓等一个多单，价位放出来大家评判。

BTC现在${btc:,.0f}，下方支撑池${pool:,.0f}，上方清算墙${wall:,.0f}。

我的等待计划：
  等BTC回踩${entry:,.0f}附近，1小时K线收阳+持仓量止跌
  多单入场，止损${sl:,.0f}（支撑失效位）
  目标${tp:,.0f}（上方清算墙）
  RR≈{rr}，仓位S档5%

现在不追，等价格来找我。

值得等吗？
评论 A（值得，我也在等这个位置）B（不值得，BTC还要继续跌）C（我的入场位不同，我在等XXX）

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
$BTC #合约交易 #永续合约"""
    else:
        return f"""今天我空仓，不是因为看不懂盘面，是因为看懂了但胜率不够。

BTC现在${btc:,.0f}，散户{lsr:.0f}%做多，上下两侧都有清算区间。

这种时候进场，不是勇气，是赌博。

我的原则：没有高确定性信号，不开仓。宁愿踏空一次，也不要爆仓一次。

你今天有仓位吗？
评论 A（有多单，仓位X%）B（有空单，仓位X%）C（我也空仓等）D（刚止损出场了）——说真实数字，我来看每一条。

关注我，每晚21:00直播+SMC教学
🌿 姓赵不宣 | 不是建议
$BTC #合约交易 #永续合约"""

def run(dry_run=False):
    if already_posted_today() and not dry_run:
        print('[controversy] 今日已发，跳过'); return
    d = get_market_data()
    content = build_controversy(d)
    try:
        from square_post_guard import guard_before_post
        ok, reason, detail = guard_before_post(content, sym='BTC', post_type='controversy')
        content = detail.get('patched_content', content)
        if not ok:
            print(f'[controversy] guard拦截: {reason}'); return
    except Exception as e:
        print(f'[controversy] guard跳过: {e}')
    if dry_run:
        print('[controversy DRY-RUN]')
        print(content[:300]); return
    ctx = ssl.create_default_context(); ctx.check_hostname=False; ctx.verify_mode=ssl.CERT_NONE
    payload = json.dumps({'bodyTextOnly': content}).encode()
    req = urllib.request.Request(SQUARE_URL, data=payload,
        headers={'X-Square-OpenAPI-Key': SQUARE_KEY,'Content-Type':'application/json','clienttype':'binanceSkill'})
    resp = None
    for _ in range(3):
        try:
            resp = json.loads(urllib.request.urlopen(req,timeout=15,context=ctx).read())
            if resp.get('code')=='000000' or resp.get('success'): break
        except Exception as e:
            time.sleep(2)
    if resp and (resp.get('code')=='000000' or resp.get('success')):
        pid = resp.get('data',{}).get('id','')
        print(f'[controversy] ✅ id={pid}')
        DEDUP.write_text(json.dumps({'last_date':time.strftime('%Y-%m-%d'),'pid':pid}))
        with open(LOG,'a') as f:
            f.write(json.dumps({'ts':time.time(),'post_type':'controversy','post_id':pid,
                'chars':len(content),'preview':content[:200]},ensure_ascii=False)+'\n')
    else:
        print(f'[controversy] ❌ 失败: {resp}')

if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run',action='store_true')
    args = ap.parse_args()
    run(dry_run=args.dry_run)
