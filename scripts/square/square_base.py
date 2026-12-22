"""square_base.py — Square发帖统一底座
[刀C-2 2026-12-22 苏摩111]
接入位置: square_hot_poster/extreme_alert/controversy/deep_post/auto_post
功能: 消除5个脚本中的重复代码(API调用/去重/签名)
"""
import json, ssl, time, hashlib
from pathlib import Path
import urllib.request as _ur

# ── API端点 ───────────────────────────────────────────────────
SQUARE_API = 'https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add'

# ── 品牌签名常量 [刀C-2 统一] ──────────────────────────────────
# 所有帖子结尾自动植入，包含苏摩邀请链接
BRAND_SUFFIX = "\n\n关注我，每晚21:00直播+SMC教学\n🌿 姓赵不宣 | 不是建议\n邀请码: XZBX666 | https://www.bsmkweb.cc/register?ref=XZBX666"
INVITE_LINK  = "https://www.bsmkweb.cc/register?ref=XZBX666"
INVITE_CODE  = "XZBX666"

# ── 去重数据库 ────────────────────────────────────────────────
_DEDUP_FILE = Path(__file__).parent.parent.parent / 'data' / 'square_dedup.json'

def _load_dedup() -> dict:
    try: return json.loads(_DEDUP_FILE.read_text())
    except: return {}

def _save_dedup(d: dict):
    tmp = str(_DEDUP_FILE) + '.tmp'
    Path(tmp).write_text(json.dumps(d, ensure_ascii=False, indent=2))
    Path(tmp).replace(_DEDUP_FILE)

def is_duplicate(title: str, ttl_hours: int = 168) -> bool:
    """检查标题是否在TTL内已发过 (默认7天)"""
    d = _load_dedup()
    key = hashlib.md5(title.encode()).hexdigest()[:16]
    ts  = float(d.get(key, {}).get('ts', 0) or 0)
    return (time.time() - ts) < ttl_hours * 3600

def mark_posted(title: str, post_id: str = ''):
    """标记已发布"""
    d = _load_dedup()
    key = hashlib.md5(title.encode()).hexdigest()[:16]
    d[key] = {'ts': time.time(), 'title': title[:80], 'post_id': post_id}
    _save_dedup(d)

# ── 核心发帖函数 ──────────────────────────────────────────────
def post_to_square(content: str, key: str, dry_run: bool = False) -> dict:
    """统一Square API发帖入口
    Args:
        content: 帖子内容(自动追加BRAND_SUFFIX)
        key: Square API Key
        dry_run: True时只打印不发布
    Returns:
        {'success': bool, 'post_id': str, 'error': str}
    """
    # 自动追加品牌签名(如果还没有)
    if '姓赵不宣' not in content and BRAND_SUFFIX:
        full_content = content + BRAND_SUFFIX
    else:
        full_content = content

    if dry_run:
        print(f"[square_base DRY-RUN] {len(full_content)}字\n{full_content[:200]}...")
        return {'success': True, 'post_id': 'dry_run', 'error': ''}

    headers = {
        'X-Square-OpenAPI-Key': key,
        'Content-Type': 'application/json',
        'clienttype': 'binanceSkill',
    }
    body = json.dumps({'bodyTextOnly': full_content}, ensure_ascii=False).encode()
    try:
        ctx = ssl.create_default_context()
        req = _ur.Request(SQUARE_API, data=body,
                          headers=headers, method='POST')
        resp = json.loads(_ur.urlopen(req, timeout=15, context=ctx).read())
        post_id = str(resp.get('data', {}).get('id', '') or resp.get('code', ''))
        return {'success': True, 'post_id': post_id, 'error': ''}
    except Exception as e:
        return {'success': False, 'post_id': '', 'error': str(e)[:100]}

def post_with_dedup(content: str, title: str, key: str,
                    ttl_hours: int = 168, dry_run: bool = False) -> dict:
    """带去重的发帖 — 主推荐接口"""
    if is_duplicate(title, ttl_hours):
        return {'success': False, 'post_id': '', 'error': f'duplicate:{title[:30]}'}
    result = post_to_square(content, key, dry_run)
    if result['success'] and not dry_run:
        mark_posted(title, result.get('post_id', ''))
    return result
