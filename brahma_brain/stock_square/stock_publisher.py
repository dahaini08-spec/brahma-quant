"""
stock_publisher.py
美股23小时在线 — 发布层 + 台账管理
接入位置: stock_scheduler.py -> 本模块 -> Binance Square API
铁律: 台账先落盘再调用API；unknown不重试不补发
苏摩111 封印版 2026-12-14
"""
import os
import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

# ═══════════════════════════════════════════════
# KEY管理 — 只从环境变量读取，绝不硬编码
# ═══════════════════════════════════════════════
def _get_api_key() -> str:
    key = os.environ.get("SQUARE_KEY_STOCK", "")
    if not key:
        raise EnvironmentError(
            "[stock_publisher] SQUARE_KEY_STOCK 未设置。"
            "请将密钥放入服务器环境变量 SQUARE_KEY_STOCK，不要硬编码。"
        )
    return key

SQUARE_API_URL = "https://www.binance.com/bapi/composite/v1/public/pgc/openApi/content/add"
LEDGER_PATH    = Path(__file__).parent / "ledger.json"
MAX_DAILY      = 24  # 平台硬上限100，业务上限24

# ═══════════════════════════════════════════════
# 台账操作
# ═══════════════════════════════════════════════
def _load_ledger() -> dict:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if LEDGER_PATH.exists():
        ledger = json.loads(LEDGER_PATH.read_text())
        if ledger.get("date") == today:
            return ledger
    # 新建今日台账
    return {
        "date":        today,
        "daily_count": 0,
        "slots":       {},
        "fallback_pool": {
            "used":      [],
            "available": list(range(24))
        }
    }

def _save_ledger(ledger: dict):
    LEDGER_PATH.write_text(json.dumps(ledger, indent=2, ensure_ascii=False))

def _mark_slot(ledger: dict, slot_key: str, status: str,
               post_type: str = "", post_id: str = "",
               gate_result: str = "", reason: str = ""):
    ledger["slots"][slot_key] = {
        "status":       status,
        "type":         post_type,
        "post_id":      post_id,
        "gate_result":  gate_result,
        "reason":       reason,
        "updated_at":   datetime.now(timezone.utc).isoformat()
    }
    _save_ledger(ledger)

# ═══════════════════════════════════════════════
# 发布核心
# ═══════════════════════════════════════════════
def publish_post(content: str, slot_key: str, post_type: str,
                 gate_passed: bool, gate_reason: str,
                 fallback_index: int = -1) -> dict:
    """
    发布一条帖子
    Returns: {"success": bool, "post_id": str, "status": str, "reason": str}
    """
    ledger = _load_ledger()

    # 日上限检查
    if ledger["daily_count"] >= MAX_DAILY:
        reason = f"日上限 {MAX_DAILY} 已达，拒绝发布"
        _mark_slot(ledger, slot_key, "skipped", post_type, reason=reason)
        return {"success": False, "post_id": "", "status": "skipped", "reason": reason}

    # 闸门未过
    if not gate_passed:
        # 触发兜底
        return _publish_fallback(ledger, slot_key, post_type, gate_reason)

    # 台账预写（pending → publishing）
    _mark_slot(ledger, slot_key, "publishing", post_type, gate_result="pass")

    # 调用API
    try:
        api_key = _get_api_key()
        data    = json.dumps({"bodyTextOnly": content}).encode("utf-8")
        req     = urllib.request.Request(
            SQUARE_API_URL,
            data=data,
            headers={
                "X-Square-OpenAPI-Key": api_key,
                "Content-Type":         "application/json",
                "clienttype":           "binanceSkill"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            resp    = json.loads(r.read())
            post_id = str(resp.get("data", {}).get("id", ""))
            success = resp.get("success", False)

        if success and post_id:
            ledger["daily_count"] += 1
            _mark_slot(ledger, slot_key, "published", post_type, post_id=post_id, gate_result="pass")
            return {"success": True, "post_id": post_id, "status": "published", "reason": ""}
        else:
            msg = resp.get("message") or resp.get("code") or "API返回非success"
            _mark_slot(ledger, slot_key, "unknown", post_type, gate_result="pass", reason=msg)
            return {"success": False, "post_id": "", "status": "unknown", "reason": msg}

    except urllib.error.HTTPError as e:
        if e.code == 504:
            _mark_slot(ledger, slot_key, "unknown", post_type, reason="504超时")
            return {"success": False, "status": "unknown", "reason": "504超时，不重试"}
        _mark_slot(ledger, slot_key, "unknown", post_type, reason=str(e))
        return {"success": False, "status": "unknown", "reason": str(e)}
    except Exception as e:
        _mark_slot(ledger, slot_key, "unknown", post_type, reason=str(e))
        return {"success": False, "status": "unknown", "reason": str(e)}


def _publish_fallback(ledger: dict, slot_key: str, post_type: str, original_reason: str) -> dict:
    """首稿被拒时，从兜底池取常青帖发布"""
    from stock_post_generator import gen_evergreen, gate_check

    pool = ledger["fallback_pool"]
    if not pool["available"]:
        reason = f"兜底池已耗尽（已用{len(pool['used'])}条）"
        _mark_slot(ledger, slot_key, "skipped", "fallback", reason=reason)
        return {"success": False, "status": "skipped", "reason": reason}

    idx    = pool["available"].pop(0)
    pool["used"].append(idx)
    result = gen_evergreen(idx)

    if not result["passed"]:
        # 极端情况：兜底稿也未过闸（极罕见）
        reason = f"兜底稿#{idx}也未过闸: {result['reason']}"
        _mark_slot(ledger, slot_key, "skipped", "fallback", reason=reason)
        return {"success": False, "status": "skipped", "reason": reason}

    # 发布兜底稿（递归调用，但type标记为fallback避免无限递归）
    _mark_slot(ledger, slot_key, "publishing", "fallback",
               gate_result=f"fallback#{idx}，原因:{original_reason}")
    _save_ledger(ledger)

    try:
        api_key = _get_api_key()
        data    = json.dumps({"bodyTextOnly": result["content"]}).encode("utf-8")
        req     = urllib.request.Request(
            SQUARE_API_URL,
            data=data,
            headers={
                "X-Square-OpenAPI-Key": api_key,
                "Content-Type":         "application/json",
                "clienttype":           "binanceSkill"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            resp    = json.loads(r.read())
            post_id = str(resp.get("data", {}).get("id", ""))
            success = resp.get("success", False)

        if success and post_id:
            ledger["daily_count"] += 1
            _mark_slot(ledger, slot_key, "published", "fallback", post_id=post_id,
                       gate_result=f"fallback#{idx}")
            _save_ledger(ledger)
            return {"success": True, "post_id": post_id, "status": "fallback_published", "reason": f"idx={idx}"}
        else:
            msg = resp.get("message") or "兜底稿API非success"
            _mark_slot(ledger, slot_key, "unknown", "fallback", reason=msg)
            _save_ledger(ledger)
            return {"success": False, "status": "unknown", "reason": msg}
    except Exception as e:
        _mark_slot(ledger, slot_key, "unknown", "fallback", reason=str(e))
        _save_ledger(ledger)
        return {"success": False, "status": "unknown", "reason": str(e)}


def get_today_summary() -> str:
    """返回今日台账摘要"""
    ledger  = _load_ledger()
    total   = ledger["daily_count"]
    slots   = ledger["slots"]
    published  = sum(1 for s in slots.values() if s["status"] in ("published", "fallback_published"))
    unknown    = sum(1 for s in slots.values() if s["status"] == "unknown")
    skipped    = sum(1 for s in slots.values() if s["status"] == "skipped")
    fallback_used = len(ledger["fallback_pool"]["used"])
    fallback_left = len(ledger["fallback_pool"]["available"])

    return (f"📊 {ledger['date']} 台账 | "
            f"已发:{published} 未知:{unknown} 跳过:{skipped} "
            f"兜底池:已用{fallback_used}/剩余{fallback_left} | "
            f"日计数:{total}/{MAX_DAILY}")


if __name__ == "__main__":
    print("=== stock_publisher 自检 ===")
    print("台账路径:", LEDGER_PATH)
    ledger = _load_ledger()
    print("今日台账:", json.dumps(ledger, indent=2, ensure_ascii=False)[:300])
    print(get_today_summary())
    # KEY检查（不打印key值）
    try:
        k = _get_api_key()
        print("SQUARE_KEY_STOCK: ✅ 已设置")
    except EnvironmentError as e:
        print(f"SQUARE_KEY_STOCK: ❌ {e}")
