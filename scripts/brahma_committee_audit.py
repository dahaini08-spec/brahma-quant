#!/usr/bin/env python3
"""
brahma_committee_audit.py — 24委员积分自动审计
[P1-CommitteeAudit 2027-01-02 苏摩111]

正确字段名映射 + 积分自动计算
"""
import json, time
from pathlib import Path

BASE = Path(__file__).parent.parent
NOW  = time.time()

COMMITTEE = {
    "#1  宏观哨兵":  {"fields":["fear_greed","btc_dominance"],       "weight":100, "role":"宏观/情绪"},
    "#2  FVG信号员": {"fields":["fvg_1h_bear_lo","fvg_4h_bull_lo","fvg_1h_bull_lo"],"weight":100,"role":"FVG全周期"},
    "#3  Stoch专员": {"fields":["stochrsi_k_1h","stochrsi_k_4h","macd_hist_4h"],    "weight":100,"role":"动量指标"},
    "#4  OB数工":    {"fields":["bos_4h","choch_4h","bos_1h"],        "weight":100, "role":"SMC结构"},
    "#5  风控官":    {"fields":["atr_1h","swing_low","har_rv_lo"],     "weight":100, "role":"风控边界"},
    "#6  CVD专员":   {"fields":["cvd_1h","cvd_4h"],                   "weight":100, "role":"大单流向"},
    "#7  时序哨兵":  {"fields":["volume_1h","volume_4h"],              "weight":100, "role":"量能结构"},
    "#8  GEX哨兵":   {"fields":["gex_zero_flip","gex_net_gamma"],      "weight":100, "role":"GEX做市商"},
    "#9  Hurst专员": {"fields":["hurst","ema50_4h","ema200_1d"],       "weight":100, "role":"趋势/均线"},
    "#10 CVD大单":   {"fields":["cvd_1h","whale_signal"],              "weight":100, "role":"鲸鱼信号"},
    "#11 EQL猎手":   {"fields":["eql_lo","eql_hi","liq_above"],        "weight":100, "role":"流动性猎杀"},
    "#12 FR猎人":    {"fields":["fr_rate","fr_8h"],                    "weight":100, "role":"资金费率"},
    "#13 OB专员":    {"fields":["ob_bid_usd","ob_ask_usd","ob_imbalance"],"weight":100,"role":"订单簿深度"},
    "#14 LSR专员":   {"fields":["lsr_top_account","lsr_global"],       "weight":100, "role":"多空比"},
    "#15 PIPs形态":  {"fields":["bos_1h","choch_1h"],                  "weight":100, "role":"SMC微观"},
    "#16 体制哨兵":  {"fields":["hurst","ema_trend_4h"],               "weight":100, "role":"体制参数"},
    "#17 Deribit":   {"fields":["kappa","iv_30d"],                     "weight":100, "role":"期权物理"},
    "#18 OI分析师":  {"fields":["oi_change_15m","oi_change_1h","oi_value"],"weight":100,"role":"OI多周期"},
    "#19 合规官":    {"fields":["kelly_fraction","mc_prob_up_4h"],     "weight":100, "role":"凯利/MC"},
    "#20 SRE运维":   {"fields":["ts"],                                 "weight":100, "role":"系统健康"},
    "#21 议会裁决":  {"fields":["aa_direction","aa_score"],            "weight":100, "role":"三院裁决"},
    "#22 EMA专员":   {"fields":["ema50_4h","ema200_1d"],               "weight":100, "role":"均线绝对值"},
    "#23 GEX区间":   {"fields":["gex_zero_flip","gex_direction"],      "weight":100, "role":"GEX方向区"},
    "#24 MC/Kelly":  {"fields":["kelly_fraction","kelly_pct","mc_prob_up_4h"],"weight":100,"role":"量化仓位"},
}

# 特殊字段别名（state中实际存储名）
ALIASES = {
    # fr_rate → 实际字段名 fr
    "fr_rate":        "fr",
    # oi字段 → 实际存储名
    "oi_change_15m":  "oi_15m_chg",
    "oi_change_1h":   "oi_1h_chg",
    # lsr → 直接用实际字段（不需要映射）
    "lsr_top_account": "lsr_top_account",   # 0.7041直接有效
    "lsr_global":      "lsr_global",         # 0.679直接有效
    # btc_dominance → 直接用原字段（不是btc_dom）
    "btc_dominance":   "btc_dominance",
    # aa来自auto_analysis_latest.json
    "aa_direction":   "aa_direction_btc",   # council写入的字段
    "aa_score":       "aa_score_btc",
}

def get_val(state, aa, field):
    # aa_开头字段：从auto_analysis_latest.json读（不是state）
    if field.startswith("aa_"):
        if aa is None: return None
        real = ALIASES.get(field, field)   # aa_direction→aa_direction_btc
        return aa.get(real)
    real = ALIASES.get(field, field)
    v = state.get(real) if real else state.get(field)
    return v

def check_field(state, aa, field):
    v = get_val(state, aa, field)
    if v is None: return False, v
    if v in ('?', ''): return False, v
    if isinstance(v, (int,float)):
        if v == 0.0:
            # 0.0是真实底部值的字段白名单
            zero_valid = any(f in field for f in [
                'stoch','fear','bos','choch','kelly','fr','cvd',
                'macd','oi','lsr','ob_','vol','atr','swing',
                'btc_dom','usdt_dom','kappa'
            ])
            return zero_valid, v
        return True, v  # 非零数字直接有效
    if isinstance(v, str):
        # 'NONE'是SMC结构的合法值（代表无突破/无逆转）
        if v in ('NONE','BULL','BEAR','BULL_REVERSAL','BEAR_REVERSAL','WAIT',
                 'MILD_BULL','MILD_BEAR','STRONG_BULL','STRONG_BEAR',
                 'TRENDING','BULL_TREND','BEAR_TREND','CHOP',
                 'BEAR_RECOVERY','NORMAL','EXTREME_LONG','EXTREME_SHORT',
                 'ADD_LONG','ADD_SHORT','BOTH_BUILD','BY_INFLOW',
                 'BUY_DOM','SELL_DOM','NEUTRAL'):
            return True, v  # 这些字符串都是合法枚举值
        if v in ('','?','null','None'):
            return False, v
        return True, v  # 其他非空字符串有效
    return False, v

def run_audit(verbose=True):
    btc_path = BASE/'data'/'brahma_state_btc.json'
    eth_path = BASE/'data'/'brahma_state_eth.json'
    aa_path  = BASE/'data'/'auto_analysis_latest.json'

    if not btc_path.exists():
        print("ERROR: btc state不存在"); return {}

    btc = json.loads(btc_path.read_text())
    eth = json.loads(eth_path.read_text()) if eth_path.exists() else {}
    aa  = None
    aa_age_h = 99
    if aa_path.exists():
        try:
            aa = json.loads(aa_path.read_text())
            aa_age_h = (NOW - float(aa.get('ts', aa.get('timestamp',0)) or 0))/3600
        except: pass

    state_age_min = (NOW - float(btc.get('ts',0) or 0))/60

    total_pt = 0; max_pt = 0
    results = {}

    if verbose:
        print("="*65)
        print(f"  梵天24委员积分审计 · {time.strftime('%Y-%m-%d %H:%M UTC',time.gmtime())}")
        print(f"  state_age={state_age_min:.0f}min  aa_age={aa_age_h:.1f}H")
        print("="*65)
        print(f"  {'委员':12s} {'职责':10s} {'BTC':12s} {'ETH':12s} {'积分':6s}")
        print(f"  {'-'*60}")

    for name, cfg in COMMITTEE.items():
        fields = cfg['fields']; w = cfg['weight']
        max_pt += w

        btc_results = [check_field(btc, aa, f) for f in fields]
        eth_results = [check_field(eth, aa, f) for f in fields]
        b_ok = sum(1 for ok,_ in btc_results if ok)
        e_ok = sum(1 for ok,_ in eth_results if ok)
        n = len(fields)

        # 积分计算
        ratio = (b_ok + e_ok) / (2*n)
        if ratio == 1.0:   pts = w;     flag = "✅"
        elif ratio >= 0.5: pts = w//2;  flag = "⚠️"
        else:               pts = 0;     flag = "❌"

        # 特殊规则
        if name.startswith("#21"):  # 议会裁决：age>2H直接0分
            if aa_age_h > 2:
                pts = 0; flag = "❌"
        if name.startswith("#20"):  # SRE：检查sc
            import subprocess
            sc_alive = bool(subprocess.run(['pgrep','-x','supercronic'],capture_output=True).stdout)
            if not sc_alive: pts = 0; flag = "❌"

        total_pt += pts

        btc_str = "".join("✓" if ok else "✗" for ok,_ in btc_results)
        eth_str = "".join("✓" if ok else "✗" for ok,_ in eth_results)

        results[name] = {"pts":pts,"max":w,"flag":flag,"btc":btc_str,"eth":eth_str,"role":cfg['role']}

        if verbose:
            print(f"  {name:12s} {cfg['role']:10s} {btc_str:12s} {eth_str:12s} {flag}{pts:3d}pt")

    pct = total_pt/max_pt*100
    grade = "S" if pct>=97 else "A+" if pct>=94 else "A" if pct>=90 else "A-" if pct>=85 else "B+" if pct>=80 else "B"

    if verbose:
        print(f"\n  总积分: {total_pt}/{max_pt} = {pct:.1f}% → {grade}")
        fails = [(n,r) for n,r in results.items() if r['flag']!="✅"]
        if fails:
            print(f"\n  扣分明细:")
            for n,r in fails:
                diff = r['max']-r['pts']
                print(f"    {n}: -{diff}pt ({r['role']})")

    return {"total":total_pt,"max":max_pt,"pct":pct,"grade":grade,"details":results,
            "state_age_min":state_age_min,"aa_age_h":aa_age_h}

if __name__ == '__main__':
    run_audit(verbose=True)
