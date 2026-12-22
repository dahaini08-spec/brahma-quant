# 梵天系统 · SSOT字段图谱
[正式版 2026-12-22 苏摩111 · 三方联合审核确认]

## 核心原则
- **唯一数据源**: brahma_vip_ssot.json (BTC/ETH各~229字段)
- **禁止AI推断**: 所有分析必须从SSOT读取，禁止主观数据
- **嵌套结构**: EMA/BB存在cycle_data嵌套，read_analysis用 `s.get('cycle_data',{}).get(tf,{}).get(field)`

## Layer1: cycle_data嵌套 (周期维度)
读取方式: `btc.get('cycle_data',{}).get('1H',{}).get('ema_trend')`

| 时间框架 | ema_trend | bb_width | rsi  | 说明 |
|---------|-----------|----------|------|------|
| 5M      | bull/bear | %        | 0-100 | 超短期 |
| 15M     | bull/bear | %        | 0-100 | 短期 |
| 1H      | bull/bear | %        | 0-100 | 主要合约周期 |
| 4H      | bull/bear | %        | 0-100 | 中期趋势 |
| 1D      | bull/bear | %        | 0-100 | 日线体制 |
| 1W      | bull/bear | %        | 0-100 | 超长期支撑 |

## Layer2: 顶级SSOT字段（直接读取）

### 技术面指标
| 字段 | 说明 | 合约视角 |
|------|------|---------|
| rsi_1h/4h/1d/1w | RSI多周期 | 1D≤30=超卖底部信号 |
| rsi_15m | 短期RSI | 入场时机 |
| stoch_rsi_1h/4h | 随机RSI | 超买超卖精度 |
| macd_hist_1h/4h/1d | MACD柱 | 正=买压，负=卖压 |
| macd_cross_1h/4h/1d | MACD交叉 | BULL/BEAR |
| atr_1h/4h | 真实波幅 | SL铁律: ≥1.5×ATR1H |
| iv_pct/iv_rank | 隐含波动率 | IV高=大波动临近 |
| hurst/hurst_1h | Hurst指数 | >0.6=趋势确认 |
| harv_lo/harv_hi | HAR-RV预测区间 | 波动率预测 |

### 合约专属
| 字段 | 说明 | 合约视角 |
|------|------|---------|
| oi_15m_chg/1h_chg/4h_chg | OI变化 | >0=多头建仓 |
| oi_consensus | OI共识 | LONG_BUILD/UNWIND |
| oi_velocity_signal | OI加速 | 趋势确认 |
| whale_oi_chg | 鲸鱼OI | 聪明钱方向 |
| multiex_bybit_oi | Bybit总OI | 跨交易所共识 |
| multiex_bybit_chg | Bybit OI变化 | +/-百分比 |
| fr/fr_now | 资金费率 | 负=空头主导 |
| fr_8h_avg/24h_avg | FR均值 | 趋势确认 |
| fr_trend | FR趋势 | RISING/FALLING |
| fr_whale/whale_fr_now | 鲸鱼FR | 分歧=预警 |
| cvd_1h/4h | 大单净差 | 买入主导=BUY_DOM |
| taker_1h/4h/15m | Taker比率 | >1.0=主动买入 |
| lsr_top_account | 大户账户多空 | >60%多=机构看多 |
| lsr_top_position | 大户持仓多空 | 仓位方向 |
| lsr_retail | 散户多空 | 反向指标 |
| lsr_divergence | 大户vs散户分歧 | 分歧大=反转信号 |
| zero_flip | GEX ZF翻转位 | 价格站上=托底 |
| gex_magnet_dist_pct | GEX距离% | <0.5%=预警 |

### SMC结构
| 字段 | 说明 | 合约视角 |
|------|------|---------|
| fvg_1h_lo/hi | 1H FVG区间 | 价格磁铁 |
| fvg_4h_lo/hi | 4H FVG区间 | 中期磁铁 |
| fvg_1h_bull_lo/hi | Bull FVG支撑 | 多头支撑区 |
| fvg_15m_bull_lo/hi | 15M Bull FVG | 短期支撑 |
| smc_bos_1h/4h | BOS方向 | DOWN=看空 |
| smc_choch_1h | CHOCH | 结构反转信号 |
| eql_hi/lo | EQL位置 | 未扫=轧空目标 |
| eql_hi_dist | EQL距离% | <2%=接近 |
| swing_high/low | Swing高低 | 结构参考 |
| ob_5m_bear_lo/hi | 5M Bear OB | 短期阻力 |
| l2_obi | 订单簿失衡 | 负=卖盘厚 |
| l2_ob_signal | L2信号 | BALANCED/BUY_DOM |

### 信号决策层
| 字段 | 说明 | 铁律 |
|------|------|------|
| signal_dir | 方向 | LONG/SHORT/WAIT |
| regime | 体制 | BEAR_TREND等 |
| entry_lo/hi | 入场区 | 挂单区间 |
| sl | 止损 | SHORT:>entry_hi / LONG:<entry_lo |
| tp1/2/3 | 止盈 | SHORT:<现价 / LONG:>现价 |
| rr | 风险回报 | ≥2.0=高质量 |
| ev_pct/val | 期望值 | 正EV才推送 |
| kelly_pct | 凯利仓位 | MC偏空→自动降仓 |
| mc_p_up | MC概率 | 5000路径×199根K线 |
| critic_score | Critic评分 | ≥7=高质量 |
| council_verdict | 议会裁决 | APPROVE/VETO/WAIT |
| fear_greed | 恐贪指数 | ≤20=底部豁免 |
| pyramid_gex_flipped | GEX已翻正 | True=加仓1触发 |

## 读取规范
```python
# 正确: 通过read_ssot()读取，不直接读文件
from brahma_vip_ssot import read_ssot
btc = read_ssot('BTC')

# cycle_data嵌套读取
cd = btc.get('cycle_data', {}) or {}
ema_1h = cd.get('1H', {}).get('ema_trend', '?')
bb_1h  = cd.get('1H', {}).get('bb_width', 0)

# 顶级字段直接读
oi_chg = btc.get('oi_1h_chg')   # 注意: oi_1h_chg 非 oi_chg_1h
bybit  = btc.get('multiex_bybit_oi')  # 注意: multiex_bybit_oi
```

## 禁止AI推断（防止旧数据渗透）
- 禁止: 用历史上下文价格当实时数据
- 禁止: 跳过 read_ssot() 直接AI主观输出
- 必须: 调用主链 brahma_read_analysis.py --sym BTC ETH --full
