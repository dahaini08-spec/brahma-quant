"""
signal_lifecycle.py — 梵天信号生命周期管理 v1.0
[2026-11-22 苏摩111]

设计理念：
  信号不是裸参数，是有状态的对象
  state机器自动推进，推送层只读state，不做判断

状态机：
  PENDING  → ARMED:   GEX>0.5% + 铁律≥2 + score>80
  ARMED    → SL_HIT:  24H高 ≥ sl（止损触发）
  ARMED    → TP_HIT:  24H低 ≤ tp（止盈触发）
  ARMED    → EXPIRED: now > expires_at（过期）
  任何终态 → 推送层skip，等下次分析重建
"""
import json, time, os, pathlib
from typing import Optional, Dict

BASE = pathlib.Path(__file__).parent.parent
_SIGNAL_STATE_FILE = BASE / "data" / "signal_lifecycle.json"

# 信号有效期：4小时
SIGNAL_TTL = 4 * 3600

# 信号状态
PENDING = "PENDING"
ARMED   = "ARMED"
SL_HIT  = "SL_HIT"
TP_HIT  = "TP_HIT"
EXPIRED = "EXPIRED"

TERMINAL_STATES = {SL_HIT, TP_HIT, EXPIRED}


def _load() -> Dict:
    try:
        if _SIGNAL_STATE_FILE.exists():
            return json.loads(_SIGNAL_STATE_FILE.read_text())
    except Exception:
        pass
    return {}


def _save(data: Dict) -> None:
    _SIGNAL_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(_SIGNAL_STATE_FILE) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(_SIGNAL_STATE_FILE))


def upsert_signal(sym: str, direction: str, entry_lo: float, entry_hi: float,
                   sl: float, tp: float, rr: float, source: str = "manual_analysis") -> Dict:
    """
    创建或更新信号（若同sym+direction已存在且非终态，更新参数；否则新建）
    """
    data = _load()
    key = f"{sym.upper()}_{direction.upper()}"
    now = time.time()
    existing = data.get(key, {})
    
    # 若已存终态，清除后重建
    if existing.get("state") in TERMINAL_STATES:
        existing = {}
    
    signal = {
        "sym":        sym.upper(),
        "direction":  direction.upper(),
        "state":      existing.get("state", PENDING),
        "entry_lo":   entry_lo,
        "entry_hi":   entry_hi,
        "sl":         sl,
        "tp":         tp,
        "rr":         rr,
        "source":     source,
        "created_at": existing.get("created_at", now),
        "updated_at": now,
        "armed_at":   existing.get("armed_at"),
        "expires_at": existing.get("created_at", now) + SIGNAL_TTL,
        "terminal_at": None,
        "terminal_reason": None,
    }
    data[key] = signal
    _save(data)
    return signal


def tick(sym: str, hi24: float, lo24: float,
         gex_pct: float = 0.0, iron_n: int = 0, score: float = 0.0) -> Dict:
    """
    推进信号状态机（每次state_refresh时调用）
    hi24/lo24: 24H最高/最低价
    返回 {key: signal_state}
    """
    data = _load()
    now = time.time()
    changed = False

    for key, sig in list(data.items()):
        if sig.get("sym", "").upper() != sym.upper():
            continue
        state = sig.get("state", PENDING)
        if state in TERMINAL_STATES:
            continue

        sl = float(sig.get("sl", 0) or 0)
        tp = float(sig.get("tp", 0) or 0)
        direction = sig.get("direction", "")
        expires_at = float(sig.get("expires_at", 0) or 0)

        # 过期检查
        if now > expires_at:
            sig["state"] = EXPIRED
            sig["terminal_at"] = now
            sig["terminal_reason"] = f"EXPIRED after {SIGNAL_TTL/3600:.0f}h"
            changed = True
            continue

        # 止损/止盈检查
        if direction == "SHORT" and sl > 0 and hi24 >= sl:
            sig["state"] = SL_HIT
            sig["terminal_at"] = now
            sig["terminal_reason"] = f"SL_HIT: hi24={hi24:.0f} >= sl={sl:.0f}"
            changed = True
            continue

        if direction == "LONG" and sl > 0 and lo24 <= sl:
            sig["state"] = SL_HIT
            sig["terminal_at"] = now
            sig["terminal_reason"] = f"SL_HIT: lo24={lo24:.0f} <= sl={sl:.0f}"
            changed = True
            continue

        if direction == "SHORT" and tp > 0 and lo24 <= tp:
            sig["state"] = TP_HIT
            sig["terminal_at"] = now
            sig["terminal_reason"] = f"TP_HIT: lo24={lo24:.0f} <= tp={tp:.0f}"
            changed = True
            continue

        if direction == "LONG" and tp > 0 and hi24 >= tp:
            sig["state"] = TP_HIT
            sig["terminal_at"] = now
            sig["terminal_reason"] = f"TP_HIT: hi24={hi24:.0f} >= tp={tp:.0f}"
            changed = True
            continue

        # PENDING → ARMED 条件
        if state == PENDING:
            if gex_pct >= 0.5 and iron_n >= 2 and score >= 80:
                sig["state"] = ARMED
                sig["armed_at"] = now
                changed = True

    if changed:
        _save(data)

    return {k: v for k, v in data.items() if v.get("sym", "").upper() == sym.upper()}


def is_alive(sym: str, direction: str) -> bool:
    """信号是否有效（非终态）"""
    data = _load()
    key = f"{sym.upper()}_{direction.upper()}"
    sig = data.get(key, {})
    return sig.get("state") not in TERMINAL_STATES and bool(sig)


def get_signal(sym: str, direction: str) -> Optional[Dict]:
    """获取信号，终态信号返回None"""
    data = _load()
    key = f"{sym.upper()}_{direction.upper()}"
    sig = data.get(key)
    if not sig or sig.get("state") in TERMINAL_STATES:
        return None
    return sig


def print_status():
    data = _load()
    import datetime
    print("╔══════════════════════════════════════╗")
    print("║      梵天信号生命周期状态              ║")
    print("╚══════════════════════════════════════╝")
    for key, sig in data.items():
        state = sig.get("state", "?")
        sym = sig.get("sym", "?")
        direction = sig.get("direction", "?")
        created = datetime.datetime.utcfromtimestamp(sig.get("created_at",0)).strftime("%m/%d %H:%M")
        expires = datetime.datetime.utcfromtimestamp(sig.get("expires_at",0)).strftime("%H:%M")
        icon = {"PENDING":"⏳","ARMED":"🔥","SL_HIT":"❌","TP_HIT":"✅","EXPIRED":"⏰"}.get(state,"?")
        print(f"  {icon} {sym} {direction} [{state}] 建立{created} 到期{expires}")
        if sig.get("terminal_reason"):
            print(f"     终止原因: {sig['terminal_reason']}")
        elif sig.get("state") not in TERMINAL_STATES:
            print(f"     入场${sig.get('entry_lo',0):,.0f}~${sig.get('entry_hi',0):,.0f} SL${sig.get('sl',0):,.0f} RR{sig.get('rr',0):.1f}")


if __name__ == "__main__":
    print_status()
