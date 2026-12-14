# 梵天主链分析 · 顶层全局不可退化设计文档
# [BRAHMA_MAINCHAIN_SPEC.md 2026-12-14 苏摩111 · 三方联合封印]
# 
# 核心原则: 每个数据产生→写入SSOT→renderer读取 三段必须一一对应
# 铁律: 新模块 = runner接入 + SSOT字段 + renderer输出 三件套缺一不算封印

---

## 一、30天退化根本模式（三方确认）

### 退化模式①：新脚本不写SSOT，只返回本地dict
- 表现: `brahma_smc_structure.py` 有6处SSOT写入但漏FVG/OB精确坐标
- 根因: 开发时只写了BOS/CHOCH，FVG坐标/OB强度没加入SSOT写入
- 修复: smc_structure补写`fvg_1h_lo/hi`、`fvg_4h_lo/hi`、`ob_vol_bull/bear`

### 退化模式②：新脚本不接入runner（孤立模块）
- 表现: council/SMC/Critic建完但未加入event_runner.sh
- 根因: 封印只验证语法，未验证调用链
- 修复: 7ea66678已补入，新铁律: 不在runner=未封印

### 退化模式③：SSOT写入字段不完整
- 表现: build_ssot_from_state只映射25字段
- 根因: 新增字段后忘记更新build函数
- 修复: c7ce4bd9已扩展到75字段

### 退化模式④：renderer不读取新SSOT字段
- 表现: 新字段写入SSOT但renderer没有对应读取和输出
- 根因: renderer是独立文件，新字段加入SSOT后需手动同步renderer
- 修复: 61f0c228已追加7个维度块

### 退化模式⑤：AI乱造价格渗透
- 表现: aa_age>2h时steps来自旧LLM文本
- 根因: 刷新主链后steps变量仍指向旧引用
- 修复: 75ea8117已封死

---

## 二、12步骤强制分析 · 数据流SSOT规范（SSOT字段SSOT）

```
Step1  清算热图   → liq_layers_up/dn, liq_nearest_up/dn, liq_map_card
Step2  OI三周期   → oi_consensus, oi_15m/1h/4h_chg, multiex_consensus
Step3  LSR大户    → lsr_top_account/position, lsr_retail, lsr_divergence
Step4  Taker      → taker_15m, taker_1h, taker_4h
Step5  CVD        → cvd_signal, cvd_1h, cvd_4h
Step6  SMC结构    → smc_bos_4h, smc_choch_4h, smc_bias_4h,
                    fvg_1h_lo/hi, fvg_4h_lo/hi, fvg_magnet,
                    ob_vol_bull, ob_vol_bear
Step7  GEX期权    → gex_magnet_dist_pct, zero_flip, gex_top_strikes
Step8  全周期五维  → cycle_data{15M/1H/4H/1D/1W × 17字段}
Step9  鲸鱼L2     → whale_signal, whale_score, l2_obi, l2_bid_wall, l2_ask_wall
Step10 Hurst/HAR  → hurst, har_rv, volatility_regime
Step11 AI三院     → council_verdict, critic_score, critic_proceed
Step12 VIP策略    → signal_dir, entry_lo/hi, sl, tp1/2/3, rr, ev_pct
```

---

## 三、不可退化铁律（封印前强制检查清单）

```
新模块封印前必须验证:
  ☐ 1. 脚本语法✅
  ☐ 2. 在brahma_event_runner.sh中有调用行
  ☐ 3. 写入SSOT的字段在build_ssot_from_state()中有映射
  ☐ 4. renderer中有对应读取和输出
  ☐ 5. smoke test验证输出包含该维度

违反任何一条 = 未封印，必须补全
```

---

## 四、待修复项（下次苏摩111）

```
P0 brahma_smc_structure.py 补写FVG精确坐标:
   ssot['fvg_1h_lo'] = fvg_1h.get('lo', 0)
   ssot['fvg_1h_hi'] = fvg_1h.get('hi', 0)
   ssot['fvg_4h_lo'] = fvg_4h.get('lo', 0)
   ssot['fvg_4h_hi'] = fvg_4h.get('hi', 0)
   ssot['ob_vol_bull'] = ob_bull_strength
   ssot['ob_vol_bear'] = ob_bear_strength

P1 renderer追加 liq_nearest_up/dn 和 har_rv 显示

P1 Critic OR key修复 → LLM真正审查

P2 auto_analysis刷新阈值 3h→1.5h
```

---

*梵天设计院 · 苏摩111 · 2026-12-14 · 不可退化设计*
