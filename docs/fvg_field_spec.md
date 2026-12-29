# FVG/OB字段规范文档
<!-- [字段接口契约 2026-12-29 苏摩111] 永久预防P1/P2类字段名不匹配 -->
<!-- 对应Grok University: Rules, Skills, and MCPs → 接口规范 -->

## 背景

今日(2026-12-29)三方联合排查发现：
- state_refresh 写入: `fvg_15m_lo` (旧格式)
- S7代码 读取: `fvg_15m_bear_lo` (新格式)
- 结果: S7 FVG多周期全部None，苏摩人工发现

**此文档为永久规范，所有员工必须遵守。**

---

## FVG字段规范（双格式并存）

| 周期 | 写入方 | 旧格式(P1) | 新格式(P0) | 说明 |
|------|--------|-----------|-----------|------|
| 5M  | #3数工(state_refresh) | fvg_5m_lo | fvg_5m_bear_lo | 0=无FVG合法 |
| 15M | #3数工 | fvg_15m_lo | fvg_15m_bear_lo | 0=无FVG合法 |
| 1H  | #3数工 | fvg_1h_lo  | fvg_1h_bear_lo  | 0=无FVG合法 |
| 4H  | #3数工 | fvg_4h_lo  | fvg_4h_bear_lo  | 0=无FVG合法 |
| 1D  | #3数工 | fvg_1d_lo  | fvg_1d_bear_lo  | 0=无FVG合法 |
| 1W  | #3数工 | fvg_1w_lo  | fvg_1w_bear_lo  | 0=无FVG合法 |

**BULL FVG（下方支撑）：**

| 周期 | 字段名 | 说明 |
|------|--------|------|
| 5M  | fvg_5m_bull_lo / fvg_5m_bull_hi  | 0=无BULL FVG合法 |
| 15M | fvg_15m_bull_lo / fvg_15m_bull_hi | |
| 1H  | fvg_1h_bull_lo / fvg_1h_bull_hi  | |
| 4H  | fvg_4h_bull_lo / fvg_4h_bull_hi  | |
| 1D  | fvg_1d_bull_lo / fvg_1d_bull_hi  | |

---

## OB字段规范

| 周期 | 写入方 | 旧格式 | 新格式 | 说明 |
|------|--------|--------|--------|------|
| 5M  | #3数工 | ob_5m_bear_lo | ob_5m_bear_lo | 一致✅ |
| 15M | #3数工 | - | ob_15m_bear_lo | 需新增写入 |
| 1H  | #3数工 | ob_1h_lo | ob_1h_bear_lo | 双写 |
| 4H  | #3数工 | ob_4h_lo | ob_4h_bear_lo | 双写 |

**BULL OB（下方支撑）：**

| 周期 | 字段名 |
|------|--------|
| 5M  | ob_5m_bull_lo / ob_5m_bull_hi |
| 1H  | ob_1h_bull_lo / ob_1h_bull_hi |
| 4H  | ob_4h_bull_lo / ob_4h_bull_hi |

---

## 铁律

1. **生产方(#3数工)**：写入时必须同时写旧格式+新格式(bear_lo/hi)
2. **消费方(#2信号员)**：读取时使用 `_fvg_lo(tf)` helper函数（兼容新旧）
3. **新增字段**：必须同步更新此文档 + brahma_field_contract.py
4. **0值处理**：FVG/OB字段0=无信号是合法值，契约检查用 `allow_zero=True`

---

## 兼容读取函数（S7代码使用）

```python
def _fvg_lo(tf):  return float(_s16.get(f'fvg_{tf}_bear_lo') or _s16.get(f'fvg_{tf}_lo') or 0)
def _fvg_hi(tf):  return float(_s16.get(f'fvg_{tf}_bear_hi') or _s16.get(f'fvg_{tf}_hi') or 0)
def _fvg_blo(tf): return float(_s16.get(f'fvg_{tf}_bull_lo') or 0)
def _fvg_bhi(tf): return float(_s16.get(f'fvg_{tf}_bull_hi') or 0)
def _ob_lo(tf, side): return float(_s16.get(f'ob_{tf}_{side}_lo') or _s16.get(f'ob_{tf}_lo') or 0)
def _ob_hi(tf, side): return float(_s16.get(f'ob_{tf}_{side}_hi') or _s16.get(f'ob_{tf}_hi') or 0)
```

---

## SLA协议（Grok University·AI Adoption for Teams）

| 员工 | 操作 | SLA要求 |
|------|------|---------|
| #3数工 | state_refresh写入FVG字段 | 7min内完成 |
| #2信号员 | 读取state生成S7分析 | 5min内完成 |
| #19合规官 | 推送前质检 | 1min内完成 |
| #21 SRE | sc崩溃复活 | 5min内完成 |
| #1幕僚长 | SLA超时告警 | 2min内告警 |

---

## 变更记录

| 日期 | 变更 | 负责人 |
|------|------|--------|
| 2026-12-29 | 初始创建，根因修复后建立规范 | 苏摩111 |
| 2026-12-29 | 新增OB字段规范 + SLA协议 | 三方联合 |
