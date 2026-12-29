#!/usr/bin/env python3
"""
brahma_field_contract.py — 字段契约验证器
[封印 2026-12-22 苏摩111]

职责:
  · 验证SSOT字段是否满足分析层最低要求
  · 缺失字段 → 写入DLQ + 打印警告
  · 防止循环修复：一次定义，永久执行

运行: python3 scripts/brahma_field_contract.py
"""
import json, time, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))
from brahma_vip_ssot import read_ssot

# ━━━ 字段契约定义 ━━━
# 格式: (字段名, 类型, 描述, 重要性P0/P1/P2)
FIELD_CONTRACT = [
    # === 技术面 ===
    ("rsi_1h",           float, "1H RSI",           "P0"),
    ("rsi_4h",           float, "4H RSI",           "P0"),
    ("rsi_1d",           float, "1D RSI",           "P0"),
    ("rsi_1w",           float, "1W RSI",           "P0"),
    ("macd_hist_1h",     float, "1H MACD柱",        "P0"),
    ("macd_hist_4h",     float, "4H MACD柱",        "P0"),
    ("macd_hist_1d",     float, "1D MACD柱",        "P0"),
    ("atr_1h",           float, "1H ATR",           "P0"),
    ("hurst",            float, "Hurst指数",        "P0"),
    ("cycle_data",       dict,  "多周期EMA/BB/RSI", "P0"),
    # === 合约专属 ===
    ("oi_1h_chg",        float, "1H OI变化",        "P0"),
    ("oi_4h_chg",        float, "4H OI变化",        "P0"),
    ("oi_7d_chg_pct",    float, "7日OI变化",        "P1"),
    ("fr",               float, "资金费率",          "P0"),
    ("fr_7d_cum",        float, "7日FR累计",        "P1"),
    ("cvd_1h",           float, "1H CVD",           "P0"),
    ("cvd_4h",           float, "4H CVD",           "P0"),
    ("taker_1h",         float, "1H Taker",         "P0"),
    ("taker_4h",         float, "4H Taker",         "P0"),
    ("lsr_top_account",  float, "大户账户多空",      "P0"),
    ("lsr_retail",       float, "散户多空",          "P0"),
    ("zero_flip",        float, "GEX ZeroFlip",    "P0"),
    ("multiex_bybit_oi", float, "Bybit OI",         "P1"),
    # === SMC结构 ===
    ("fvg_1h_lo",        float, "1H Bear FVG低点(旧格式)",  "P1"),  # 0=无FVG，允许0值
    ("fvg_4h_lo",        float, "4H Bear FVG低点(旧格式)",  "P0"),
    ("fvg_1h_bull_lo",   float, "1H Bull FVG低点",  "P0"),
    ("fvg_15m_lo",       float, "15M Bear FVG旧格式 (0=无FVG合法值)", "P1"),
    # [字段契约升级 2026-12-29 苏摩111 #2信号员问责] S7读取用bear_lo新格式
    # FVG字段0=无信号是合法值，降为P1且用"exists_ok"标记跳过0值检查
    ("fvg_15m_bear_lo",  float, "15M Bear FVG新格式(0=无FVG)", "P1"),  # 允许0值
    ("fvg_1h_bear_lo",   float, "1H Bear FVG新格式(0=无FVG)",  "P1"),  # 允许0值
    ("fvg_4h_bear_lo",   float, "4H Bear FVG新格式(0=无FVG)",  "P1"),  # 允许0值降P1
    ("fvg_15m_bull_lo",  float, "15M Bull FVG低点(0=无FVG)",   "P1"),  # 允许0值
    ("fvg_5m_bull_lo",   float, "5M Bull FVG低点(0=无FVG)",    "P1"),  # 允许0值
    ("ob_4h_bear_lo",    float, "4H Bear OB低点",  "P0"),
    ("eql_hi",           float, "EQH价格",          "P0"),
    ("eql_lo",           float, "EQL价格",          "P0"),
    ("swing_high",       float, "Swing High",       "P0"),
    ("swing_low",        float, "Swing Low",        "P0"),
    # === 信号决策 ===
    ("signal_dir",       str,   "信号方向",          "P0"),
    ("regime",           str,   "体制",             "P0"),
    ("entry_lo",         float, "入场区下沿",        "P0"),
    ("entry_hi",         float, "入场区上沿",        "P0"),
    ("sl",               float, "止损",             "P0"),
    ("tp1",              float, "目标1",            "P0"),
    ("rr",               float, "风险回报",          "P0"),
    ("ev_pct",           float, "期望值",            "P0"),
    ("kelly_pct",        float, "凯利仓位",          "P0"),
    ("mc_p_up",          float, "MC概率",           "P0"),
    ("fear_greed",       float, "恐贪指数",          "P0"),
    ("council_verdict",  str,   "议会裁决",          "P1"),
]

def validate(sym: str) -> dict:
    s = read_ssot(sym)
    missing_p0, missing_p1 = [], []
    
    # FVG字段0=无信号是合法值，只检查key是否存在
    FVG_ALLOW_ZERO = {f for f,_,d,_ in FIELD_CONTRACT if '(0=' in d or '允许0' in d}
    for field, ftype, desc, prio in FIELD_CONTRACT:
        v = s.get(field)
        if field in FVG_ALLOW_ZERO:
            is_missing = (v is None)  # 只检查key存在
        else:
            is_missing = (v is None or v == 0 or v == 0.0 or v == "" or 
                         (isinstance(v, list) and len(v) == 0))
            if ftype == float and v is not None:
                try:
                    is_missing = float(v) == 0.0
                except: pass
        if is_missing:
            (missing_p0 if prio == "P0" else missing_p1).append((field, desc))
    
    return {
        "sym": sym,
        "total": len(FIELD_CONTRACT),
        "missing_p0": missing_p0,
        "missing_p1": missing_p1,
        "pass": len(missing_p0) == 0,
        "ts": time.time(),
    }

if __name__ == "__main__":
    results = {}
    for sym in ["BTC", "ETH"]:
        r = validate(sym)
        results[sym] = r
        status = "✅PASS" if r["pass"] else f"❌FAIL({len(r['missing_p0'])}个P0缺失)"
        print(f"[contract] {sym}: {status} P0缺失={len(r['missing_p0'])} P1缺失={len(r['missing_p1'])}")
        if r["missing_p0"]:
            print("  P0缺失字段:")
            for f,d in r["missing_p0"]: print(f"    ❌ {f}: {d}")
        if r["missing_p1"][:3]:
            print("  P1缺失字段:")
            for f,d in r["missing_p1"][:3]: print(f"    ⚠️ {f}: {d}")
    
    # 写DLQ
    dlq = Path(BASE / "data/dlq_field_contract.json")
    dlq.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    print(f"\nDLQ写入: {dlq}")
