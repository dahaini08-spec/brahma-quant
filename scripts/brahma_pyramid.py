#!/usr/bin/env python3
"""brahma_pyramid.py — 金字塔加仓自动触发
[P3-4 2026-12-21 苏摩111]

加仓规则:
  初仓(已有): Kelly自动(0.1~5%NAV)
  加仓1: GEX翻正(价格站回ZF) → Kelly×3倍上限1%NAV
  加仓2: Hurst>0.65 + MC>0.52 → Kelly×5倍上限3%NAV
  
触发机制: cron每5min检查状态变化，推送加仓信号
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
STATE_FILE = DATA / "pyramid_state.json"

def _load_state():
    if STATE_FILE.exists():
        try: return json.loads(STATE_FILE.read_text())
        except: pass
    return {}

def _save_state(s):
    tmp = str(STATE_FILE) + ".tmp"
    Path(tmp).write_text(json.dumps(s, ensure_ascii=False, indent=2))
    Path(tmp).replace(STATE_FILE)

def check_pyramid(sym: str, ssot: dict) -> dict:
    """检查金字塔加仓条件"""
    px   = float(ssot.get("price", 0) or 0)
    zf   = float(ssot.get("zero_flip", 0) or 0)
    h4   = float(ssot.get("hurst", 0) or 0)
    mc   = float(ssot.get("mc_p_up", 0) or 0)
    kf   = float(ssot.get("kelly_pct", 0) or 0)
    sig  = ssot.get("signal_dir", "WAIT")
    fear = int(ssot.get("fear_greed", 50) or 50)

    state = _load_state()
    sym_state = state.get(sym.upper(), {})
    now = time.time()
    
    result = {
        "sym": sym.upper(), "ts": now,
        "gex_flip": False, "pyramid1": False, "pyramid2": False,
        "trigger_msg": "",
    }
    
    if sig not in ("LONG", "SHORT"):
        return result

    # 加仓1: GEX翻正（价格站上ZF）
    gex_flipped = zf > 0 and px > zf
    was_flipped  = sym_state.get("gex_flipped", False)
    # [P0-360③ ZF静默守卫 2026-12-24 苏摩111]
    # 根因: px仅比ZF高$32(0.07%)=噪声穿越，不是真翻正
    # 修复: 需要突破ZF+1.5%才触发（与P1-E静默区一致）
    _zf_break = zf > 0 and px > zf * 1.015  # 需站上ZF+1.5%才算真翻正
    if gex_flipped and not was_flipped and kf > 0 and not _zf_break:
        # 在ZF±1.5%静默区内，更新状态但不触发加仓
        pass
    elif gex_flipped and not was_flipped and kf > 0 and _zf_break:
        add_pct = min(kf * 3, 1.0)  # 凯利×3 上限1%NAV
        result["gex_flip"] = True
        result["pyramid1"] = True
        result["trigger_msg"] = (
            f"⚡ 金字塔加仓1 | {sym}\n"
            f"GEX翻正: 价格${px:,.0f} > ZF${zf:,.0f}\n"
            f"→ 加仓至 {add_pct:.1f}%NAV (凯利×3)"
        )
    
    # 加仓2: Hurst+MC双确认
    cond2 = h4 > 0.65 and mc > 0.52 and kf > 0
    was_cond2 = sym_state.get("pyramid2_triggered", False)
    if cond2 and not was_cond2:
        add_pct2 = min(kf * 5, 3.0)
        result["pyramid2"] = True
        if not result["pyramid1"]:  # 避免重复推送
            result["trigger_msg"] = (
                f"🔥 金字塔加仓2 | {sym}\n"
                f"Hurst={h4:.3f}>0.65 + MC={mc:.3f}>0.52\n"
                f"→ 加仓至 {add_pct2:.1f}%NAV (凯利×5)"
            )
    
    # 更新状态
    sym_state.update({
        "gex_flipped": gex_flipped,
        "pyramid2_triggered": cond2,
        "last_check": now,
    })
    state[sym.upper()] = sym_state
    _save_state(state)
    
    return result

def run_all():
    sys.path.insert(0, str(BASE / "scripts"))
    from brahma_vip_ssot import read_ssot
    from push_hub import push_jarvis
    
    for sym in ["BTC", "ETH"]:
        try:
            ssot = read_ssot(sym)
            r = check_pyramid(sym, ssot)
            if r.get("trigger_msg"):
                push_jarvis(r["trigger_msg"], priority="P1",
                            dedup_key=f"pyramid_{sym}_{int(time.time()//3600)}",
                            dedup_ttl=3600)
                print(f"[pyramid] {sym} 加仓触发推送✅")
            else:
                print(f"[pyramid] {sym} 无触发条件")
        except Exception as e:
            print(f"[pyramid] {sym} 错误: {e}")

if __name__ == "__main__":
    run_all()
