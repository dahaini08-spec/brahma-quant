#!/usr/bin/env python3
"""brahma_signal_settler.py — 信号结算+WR自动追踪
[P4-2 2026-12-22 苏摩111]

功能:
  每30min检查tracker中的待结算信号
  对比实际价格与SL/TP判断胜负
  自动更新WR(Win Rate)统计
  
接入位置: brahma_crontab.txt */30 * * * *
"""
import json, sys, time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
TRACK_LOG = DATA / "signal_track_log.json"
WR_STATE  = DATA / "wr_state.json"

sys.path.insert(0, str(BASE / "scripts"))

def load_track() -> list:
    if TRACK_LOG.exists():
        try: return json.loads(TRACK_LOG.read_text())
        except: pass
    return []

def save_track(records: list):
    tmp = str(TRACK_LOG) + ".tmp"
    Path(tmp).write_text(json.dumps(records, ensure_ascii=False, indent=2))
    Path(tmp).replace(TRACK_LOG)

def load_wr() -> dict:
    if WR_STATE.exists():
        try: return json.loads(WR_STATE.read_text())
        except: pass
    return {"btc": {"n": 0, "wins": 0}, "eth": {"n": 0, "wins": 0}, "total": {"n": 0, "wins": 0}}

def save_wr(wr: dict):
    tmp = str(WR_STATE) + ".tmp"
    Path(tmp).write_text(json.dumps(wr, ensure_ascii=False, indent=2))
    Path(tmp).replace(WR_STATE)

def get_current_price(sym: str) -> float:
    """从SSOT获取实时价格"""
    try:
        from brahma_vip_ssot import read_ssot
        s = read_ssot(sym)
        return float(s.get("price", 0) or 0)
    except:
        return 0.0

def settle_signal(record: dict, current_px: float) -> str:
    """判断信号结果: WIN/LOSS/PENDING/EXPIRED"""
    sig   = record.get("signal_dir", "WAIT")
    sl    = float(record.get("sl", 0) or 0)
    tp1   = float(record.get("tp1", 0) or 0)
    entry = float(record.get("entry_hi", 0) or 0)
    ts    = float(record.get("ts", 0) or 0)
    age_h = (time.time() - ts) / 3600

    if age_h > 48:  # 48H过期
        return "EXPIRED"
    if not current_px or not sl or not tp1:
        return "PENDING"

    if sig == "LONG":
        if current_px >= tp1: return "WIN"
        if current_px <= sl:  return "LOSS"
    elif sig == "SHORT":
        if current_px <= tp1: return "WIN"
        if current_px >= sl:  return "LOSS"
    return "PENDING"

def run_settler():
    records = load_track()
    wr = load_wr()
    settled = 0

    for r in records:
        if r.get("result") in ("WIN", "LOSS", "EXPIRED"):
            continue  # 已结算
        sym = r.get("sym", "BTC").upper()
        px  = get_current_price(sym)
        result = settle_signal(r, px)

        if result in ("WIN", "LOSS", "EXPIRED"):
            r["result"]    = result
            r["settle_px"] = px
            r["settle_ts"] = time.time()
            settled += 1

            # 更新WR
            sym_key = sym.lower()
            if sym_key not in wr: wr[sym_key] = {"n": 0, "wins": 0}
            if result != "EXPIRED":
                wr[sym_key]["n"] += 1
                wr["total"]["n"] += 1
                if result == "WIN":
                    wr[sym_key]["wins"] += 1
                    wr["total"]["wins"]  += 1

    if settled:
        save_track(records)
        save_wr(wr)

    # 计算WR汇报
    total = wr["total"]
    n = total["n"]; wins = total["wins"]
    wr_pct = wins/n*100 if n>0 else 0
    print(f"[settler] 本轮结算: {settled}笔 | 总计: n={n} WR={wr_pct:.1f}% wins={wins}")

    # WR达到100笔才推送(防止小样本偏差)
    if n >= 10 and n % 10 == 0:
        try:
            from push_hub import push_jarvis
            btc_wr = wr.get("btc", {})
            eth_wr = wr.get("eth", {})
            msg = (f"📊 梵天实盘WR更新 | n={n}\n"
                   f"综合WR: {wr_pct:.1f}% ({wins}/{n})\n"
                   f"BTC: {btc_wr.get('wins',0)}/{btc_wr.get('n',0)} "
                   f"ETH: {eth_wr.get('wins',0)}/{eth_wr.get('n',0)}")
            push_jarvis(msg, priority="P2",
                        dedup_key=f"wr_update_{n}",
                        dedup_ttl=86400)
        except Exception as e:
            print(f"[settler] 推送失败: {e}")

if __name__ == "__main__":
    run_settler()
