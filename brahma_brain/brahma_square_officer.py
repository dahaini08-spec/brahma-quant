#!/usr/bin/env python3
"""
brahma_square_officer.py — #22 广场运营官
[2026-12-29 苏摩111] 23员工新成员
职责:
  1. 发帖前KOL质量门控（≥4/8才放行，<4分给改进建议）
  2. 发帖后60秒自动置顶神评（Stanley图07铁律）
  3. 每日质量报告（今日KOL均分/最强帖/改进建议）
接入位置: square_post_guard.py(已有kol_score) + cron 23:50每日报告
"""
import json, time, re, ssl, urllib.request
from pathlib import Path

BASE = Path(__file__).parent.parent
LOG  = BASE / 'data' / 'square_post_log.jsonl'
SQUARE_URL = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'
SQUARE_KEY = 'd9f19e3f6ba3480584db27b09bec0f27'

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE

# ── KOL评分（4维×2分=8分满分）──
BANS = ['系统判','系统今天','系统看','系统沉默','体制:','熊初↘','BEAR_EARLY','CHOP_MID']

def kol_score(content: str) -> tuple:
    """返回 (score, detail_dict)"""
    has_ban  = any(w in content for w in BANS)
    has_hook = bool(re.search(r'谁在|你敢|反而|最危险|等的人|先死|散户.*多头|猎杀|看不懂|看懂了|但数据', content))
    has_cta  = bool(re.search(r'评论.*A[（(]', content))
    has_op   = bool(re.search(r'▎我的操作|止损\$|仓位|S档|空仓等|等.*收阳|等.*收阴', content))
    score = (2 if not has_ban else 0) + (2 if has_hook else 0) + (2 if has_cta else 0) + (2 if has_op else 0)
    return score, {'ban': has_ban, 'hook': has_hook, 'cta': has_cta, 'op': has_op}


def gate_check(content: str, post_type: str = '') -> tuple:
    """KOL质量软门控：<4分给改进建议，不硬拦截"""
    score, detail = kol_score(content)
    missing = []
    if detail['ban']:      missing.append('有禁词')
    if not detail['hook']: missing.append('缺反直觉钩子')
    if not detail['cta']:  missing.append('缺强迫选择CTA')
    if not detail['op']:   missing.append('缺今日操作立场(▎我的操作)')
    if score < 4:
        suggestion = (f'KOL:{score}/8⚠️ 缺失:{"+".join(missing)}\n'
                      f'建议: 在结尾前加「▎我的操作：今天空仓/等X价位入场」和「评论A/B/C」')
        return False, suggestion
    return True, f'KOL:{score}/8✅ ({"+".join([k for k,v in detail.items() if v and k!="ban"])})'


# ── 置顶神评库（Stanley图07：发布后60秒内手动/自动评论）──
PINNED_COMMENTS = [
    '🔖 补充一个数据没说的细节：这个位置的止损墙是链上数据算出来的，不是画线猜的。你觉得主力会怎么用它？',
    '🔖 有人问入场条件是什么。我的标准：1H K线收阴/收阳确认 + 持仓量同步变化。两个都满足才执行。',
    '🔖 有人问为什么不追——因为追进去的位置，止损放不下去。宁可踏空，不要在错误的价位开枪。',
    '🔖 今天的关键价位放在这里：上方止损密集区 / 下方支撑池。你更关注哪个方向？评论告诉我。',
    '🔖 有一个条件我正文没写完——等BTC 1H收盘确认之后，我才会考虑执行这个计划。你猜会收阳还是收阴？',
]


def post_pinned_comment(post_id: str, btc_price: float = 0) -> bool:
    """发布置顶神评（发帖后60秒内调用）"""
    import hashlib
    idx = int(hashlib.md5(str(post_id).encode()).hexdigest(), 16) % len(PINNED_COMMENTS)
    comment = PINNED_COMMENTS[idx]
    if btc_price > 0:
        comment = comment.replace('BTC 1H', f'BTC(${btc_price:,.0f}) 1H')

    payload = json.dumps({'bodyTextOnly': comment, 'replyToId': str(post_id)}).encode()
    req = urllib.request.Request(SQUARE_URL, data=payload,
        headers={'X-Square-OpenAPI-Key': SQUARE_KEY,
                 'Content-Type': 'application/json',
                 'clienttype': 'binanceSkill'})
    try:
        resp = json.loads(urllib.request.urlopen(req, timeout=10, context=_ctx).read())
        ok = resp.get('code') == '000000' or resp.get('success')
        if ok:
            print(f'[#22] ✅ 置顶神评发布 post_id={post_id}')
        else:
            print(f'[#22] ❌ 置顶神评失败: {resp}')
        return ok
    except Exception as e:
        print(f'[#22] 置顶神评异常: {e}')
        return False


# ── 每日质量报告 ──
def daily_quality_report() -> str:
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    posts = []
    for l in LOG.read_text(errors='ignore').splitlines():
        try:
            d = json.loads(l)
            day = datetime.fromtimestamp(float(d.get('ts', 0)), tz=timezone.utc).strftime('%Y-%m-%d')
            if day == today:
                posts.append(d)
        except: pass

    if not posts:
        return '[#22] 今日无发帖记录'

    scores = []
    type_scores = {}
    best = None
    best_score = -1
    for p in posts:
        score, _ = kol_score(p.get('preview', ''))
        scores.append(score)
        t = p.get('post_type', '?')
        type_scores.setdefault(t, []).append(score)
        if score > best_score:
            best_score = score
            best = p

    avg = sum(scores) / len(scores) if scores else 0
    top3 = sorted(type_scores.items(), key=lambda x: -sum(x[1])/len(x[1]))[:3]

    lines = [
        f'[#22 广场运营官] {today} 质量报告',
        f'发帖: {len(posts)}条 | KOL均分: {avg:.1f}/8 | 目标: 6/8',
        f'最强帖: {best.get("post_type","?")} ({best_score}/8) — {best.get("preview","")[:40].replace(chr(10)," ")}',
        'Top帖型: ' + ' / '.join(f'{t}({sum(v)/len(v):.1f})' for t, v in top3),
    ]

    if avg < 4:
        lines.append('🔴 质量告警: 均分<4，立即检查钩子+▎操作立场注入')
    elif avg < 6:
        lines.append('🟡 质量提升空间: 目标6/8，重点加反直觉钩子+具体止损价位')
    else:
        lines.append('✅ 质量达标 KOL人设稳定')

    return '\n'.join(lines)


if __name__ == '__main__':
    import sys
    if '--report' in sys.argv:
        print(daily_quality_report())
    elif '--gate' in sys.argv:
        test = '▎我的操作：今天空仓，散户66%做多，胜率不够不开枪。\n评论 A（我也空仓）B（我有仓位）'
        ok, msg = gate_check(test)
        print(f'gate: {ok}\n{msg}')
    else:
        print(daily_quality_report())
