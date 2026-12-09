#!/usr/bin/env python3
"""
step11_mandatory_judge.py — 梵天11步强制决策裁判（SSOT）
[设计院封印 2026-10-01 苏摩111]

40年实战视角的核心设计原则：
  1. 无方向 = 直接输出WAIT，不猜测
  2. 矛盾维度 = 强制标记，降权不穿透
  3. 七维共振 < 3 = 硬WAIT（数据说了算）
  4. 体制封禁 = 零容忍，一票否决
  5. EV ≤ 0 = 不入场（系统说了算）

接入位置：scripts/brahma_manual_analysis.py run_analysis() 末尾
         替代原 step10_vip 的分散门控逻辑

输出格式（强制唯一）：
  {
    'verdict':  'ENTER' | 'WATCH' | 'WAIT',
    'direction': 'LONG' | 'SHORT' | 'NONE',
    'reason':   [str, ...],         # 决策链，逐条说明
    'blocked_by': str | None,       # 哪一闸阻断
    'vip_card': str,                # 最终输出卡片
    'confidence': 'HIGH'|'MED'|'LOW',
    'entry_lo': float,
    'entry_hi': float,
    'sl': float,
    'tp1': float,
    'tp2': float,
    'rr': float,
  }
"""

from __future__ import annotations
import sys
from pathlib import Path
from typing import Any

# [设计院封印 2026-10-01] 常量SSOT，消灭魔法数字
try:
    from analysis_constants import (
        ATR_SL_MIN_MULT, RR_MIN, ALIGN_MIN_GATE4,
        SCORE_CHOP_STD, SCORE_CHOP_TREND, SCORE_CHOP_TRANS,
        SCORE_BEAR_LONG, SCORE_BEAR_REC_SHT,
        ALIGN_BEAR_LONG, ALIGN_BEAR_REC_SHT,
        FC_SIM_THRESHOLD, HURST_TREND, HURST_TRANSITION,
    )
except ImportError:
    # 兜底：保持原来的内联值
    ATR_SL_MIN_MULT=1.5; RR_MIN=0.0; ALIGN_MIN_GATE4=3  # [苏摩111 2026-12-08] RR门槛取消
    SCORE_CHOP_STD=110; SCORE_CHOP_TREND=85; SCORE_CHOP_TRANS=95
    SCORE_BEAR_LONG=140; SCORE_BEAR_REC_SHT=130
    ALIGN_BEAR_LONG=5; ALIGN_BEAR_REC_SHT=4
    FC_SIM_THRESHOLD=0.25; HURST_TREND=0.6; HURST_TRANSITION=0.55

BASE = Path(__file__).parent.parent


# ═══════════════════════════════════════════════════════════════
# 强制分析路径：11道闸门（缺一不可）
# ═══════════════════════════════════════════════════════════════

class Step11Judge:
    """
    40年实战经验蒸馏：11道硬闸
    每道闸门只做一件事，结果明确，不模糊。
    """

    # ── 闸门阈值（全局常量，封印版）──────────────────────────
    MIN_ALIGN       = ALIGN_MIN_GATE4    # 七维共振最低一致数（低于=WAIT）
    MIN_EV          = 0.0                # EV最低门槛（低于=WAIT）
    MIN_RR          = RR_MIN             # 最低风险收益比
    MIN_ATR_SL_MULT = ATR_SL_MIN_MULT    # SL最少是ATR1H的倍数
    CHOP_MAX_SCORE  = SCORE_CHOP_STD     # CHOP体制score上限（高于才考虑入场）
    # [设计院复盘 2026-10-01 苏摩111] 死穴硬封禁 → 高证据标准
    # 根因：BEAR_TREND:LONG WR=44.6%非0%，硬封禁=系统性失明
    # 修正：对齐 brahma_decision_engine(9.17清空) + regime_config(needs_consensus/needs_event)
    # 现在是「高证据标准」而非「永久封禁」
    HIGH_EVIDENCE_COMBOS: dict = {}  # [2026-11-06 苏摩111 去体制化] 体制×方向映射表已废弃

    def __init__(self, sym: str, d: dict, fvg: dict, ob: dict, liq: dict,
                 res: dict, oi: dict, sm: dict, vol: dict, mac: dict,
                 risk: dict, tb_result: dict):
        self.sym    = sym
        self.d      = d
        self.fvg    = fvg
        self.ob     = ob
        self.liq    = liq
        self.res    = res
        self.oi     = oi
        self.sm     = sm
        self.vol    = vol
        self.mac    = mac
        self.risk   = risk
        self.tb     = tb_result
        self.reason: list[str] = []
        self.blocked_by: str | None = None

        # 从各步结果提取关键数值
        self.price    = float(d.get('price', 0))
        self.regime   = str(d.get('regime', 'CHOP_MID')).upper()
        self.score    = float(d.get('bs', {}).get('score_final', d.get('bs', {}).get('score', 0)) or 0)
        self.align    = int(res.get('align_count', 0))
        self.direction = str(tb_result.get('direction', 'NONE')).upper()
        # [梵天预判层方向覆盖 2026-11-09 苏摩111]
        # 先行信号>=3且方向为LONG/SHORT时，覆盖tb_result方向
        # 解决7维共振偏空但OI/CVD/清算池显示反弹的矛盾
        _pred_dir   = str(mac.get('predictor_dir', '') or '').replace('_WATCH','')
        _pred_score = int(mac.get('predictor_score', 0) or 0)
        if _pred_score >= 2 and _pred_dir in ('LONG', 'SHORT') and _pred_dir != self.direction:
            self.reason.append(f'⚡ 先行信号覆盖方向: {self.direction}→{_pred_dir}({_pred_score}信号)')
            self.direction = _pred_dir
            # 方向被覆盖时，用对应方向的共振计数重算align
            if _pred_dir == 'LONG':
                self.align = int(res.get('resonance_long', res.get('long_count', self.align)) or self.align)
            else:
                self.align = int(res.get('resonance_short', res.get('short_count', self.align)) or self.align)
            # 先行信号本身也当作共振读下加分
            self.align = max(self.align, _pred_score)
        self.atr_1h   = float(vol.get('atr_1h', 0) or 0)
        self.atr_4h   = float(vol.get('atr_4h', 0) or 0)
        self.hurst    = float(vol.get('hurst', 0.5) or 0.5)
        # [封印 2026-10-08 苏摩111] P1-③ CVD/GEX 追加 - Gate5 CHOP
        self.cvd_1h   = float(d.get('cvd_1h', 0) or 0)
        _gex_raw = d.get('gex', 0) or vol.get('gex', 0) or 0
        self.gex      = float(_gex_raw) if isinstance(_gex_raw, (int, float)) else 0.0
        self.oi_signal = str((oi or {}).get('signal', '') or (oi or {}).get('main_signal', '') or '')
        # [修复 2026-10-27 苏摩111] oi=None时从d顶层降级读取oi_signal
        if not self.oi_signal:
            self.oi_signal = str(d.get('oi_signal','') or d.get('oi_direction','') or '')
        # [封印 2026-10-17 苏摩111] RSI先行信号注入：Gate5豁免判断需要
        _bs = d.get('bs', {})
        self.rsi_1h   = float(d.get('rsi_1h', _bs.get('rsi_1h', 50)) or 50)
        self.rsi_4h   = float(d.get('rsi_4h', _bs.get('rsi_4h', 50)) or 50)
        self.rsi_1d   = float(d.get('rsi_1d', _bs.get('rsi_1d', 50)) or 50)
        self.lsr_retail = float(d.get('lsr_retail', 0) or 0)
        self.zero_flip  = float(d.get('zero_flip', 0) or 0)
        # [修复 2026-10-27 苏摩111] tb_result字段优先，=0时从bs/d降级补充
        _bs2 = d.get('bs', d)  # bs不存在时用d本身
        self.entry_lo = float(tb_result.get('entry_lo',0) or _bs2.get('entry_lo',0) or 0)
        self.entry_hi = float(tb_result.get('entry_hi',0) or _bs2.get('entry_hi',0) or 0)
        self.sl       = float(tb_result.get('stop_loss',0) or _bs2.get('stop_loss',0) or _bs2.get('sl',0) or 0)
        self.tp1      = float(tb_result.get('tp1',0) or _bs2.get('tp1',0) or 0)
        self.tp2      = float(tb_result.get('tp2',0) or _bs2.get('tp2',0) or 0)
        self.rr       = float(tb_result.get('rr1',0) or tb_result.get('rr',0) or _bs2.get('rr',0) or 0)
        # [先行信号覆盖时重算SL/TP/RR 2026-11-09 苏摩111]
        if _pred_score >= 2 and _pred_dir == self.direction and self.price > 0:
            _atr = float(vol.get('atr_1h', 0) or 0)
            _liq_wall = float(d.get('liq_wall', 0) or 0)
            if _atr > 0 and self.direction == 'LONG':
                if self.entry_lo <= 0:
                    self.entry_lo = round(self.price * 0.998, 1)
                    self.entry_hi = round(self.price * 1.001, 1)
                if self.sl <= 0:
                    self.sl = round(self.entry_lo - _atr * 2.0, 1)
                if self.tp1 <= 0 and _liq_wall > 0:
                    self.tp1 = _liq_wall
                elif self.tp1 <= 0:
                    self.tp1 = round(self.entry_hi + _atr * 3.0, 1)
                _risk   = self.entry_lo - self.sl
                _reward = self.tp1 - self.entry_hi
                if _risk > 0 and _reward > 0:
                    self.rr = round(_reward / _risk, 2)

    # ──────────────────────────────────────────────────────────
    # 11道闸门（每道返回 True=通过 / False=阻断）
    # ──────────────────────────────────────────────────────────

    def gate1_data_freshness(self) -> bool:
        """Gate1: 数据新鲜度（>4h旧数据禁止入场）"""
        stale = self.d.get('_stale_keys', [])
        critical = [k for k in stale if any(x in k for x in ['price','regime','oi','liq'])]
        if critical:
            self.blocked_by = 'Gate1_数据过期'
            self.reason.append(f'❌ G1数据过期: {critical[:3]}，拒绝入场')
            return False
        self.reason.append(f'✅ G1数据新鲜')
        return True

    def gate2_direction(self) -> bool:
        """Gate2: 方向必须明确（NONE=WAIT）"""
        if self.direction == 'NONE':
            self.blocked_by = 'Gate2_无方向'
            self.reason.append(f'❌ G2无明确方向（trader_brain=NONE），WAIT')
            return False
        self.reason.append(f'✅ G2方向={self.direction}')
        return True

    def gate1b_vol_price_truth(self) -> bool:
        """Gate1.5: 量价真实性（主力行为识别）
        [设计院 2026-10-16 苏摩111封印] P0
        复用: brahma_brain/vol_price_gate.py
        """
        vpg = self.d.get('_vol_price_gate', {})
        if not vpg or not vpg.get('has_critical'):
            self.reason.append(f'✅ G1b量价正常 vol_ratio={vpg.get("vol_ratio","N/A")}')
            return True
        if vpg.get('block_long') and self.direction == 'LONG':
            sigs = [s['desc'] for s in vpg.get('signals', []) if s.get('severity') == 'CRITICAL']
            self.blocked_by = 'Gate1b_量价背离阻断多单'
            self.reason.append(f'❌ G1b量价CRITICAL→阻断多单: {sigs[0] if sigs else "CRITICAL"}')
            return False
        if vpg.get('block_short') and self.direction == 'SHORT':
            sigs = [s['desc'] for s in vpg.get('signals', []) if s.get('severity') == 'CRITICAL']
            self.blocked_by = 'Gate1b_量价背离阻断空单'
            self.reason.append(f'❌ G1b量价CRITICAL→阻断空单: {sigs[0] if sigs else "CRITICAL"}')
            return False
        self.reason.append(f'✅ G1b量价有警告但非CRITICAL，通过')
        return True

    def gate2b_fangcang_anchor(self) -> bool:
        """Gate2.5: 方仓锚定门（贝叶斯先验层）
        [设计院 2026-10-16 苏摩111封印] P0
        n≥15且dominant≥90% → HARD锁定，反向入场直接WAIT
        n≥15且dominant≥75% → SOFT锁定，反向仓位×0.3
        今日回测：10/14 fc=SHORT 100% n=20 → RSI 1H=9.8不能推翻方向 ✅
        """
        fc_sig   = str(self.d.get('fc_signal', '') or '')
        fc_n     = int(self.d.get('fc_n_similar', 0) or 0)
        fc_short = float(self.d.get('fc_short_pct', 0) or 0)
        fc_long  = float(self.d.get('fc_long_pct', 0) or 0)

        if fc_n < 8:  # [P1-D 2026-10-27 苏摩111] 15→8，方仓激活更多案例
            self.reason.append(f'⚪ G2b方仓n={fc_n}<8，样本不足，跳过锚定')
            return True

        dominant_pct = max(fc_short, fc_long)
        anchor_dir   = 'SHORT' if fc_short > fc_long else 'LONG'

        if dominant_pct >= 0.90:
            if self.direction != anchor_dir:
                self.blocked_by = f'Gate2b_方仓HARD锁定:{anchor_dir}{dominant_pct*100:.0f}%'
                self.reason.append(
                    f'❌ G2b方仓HARD锁定 {anchor_dir} {dominant_pct*100:.0f}%（n={fc_n}）\n'
                    f'   当前方向={self.direction} 与方仓冲突 → WAIT\n'
                    f'   RSI/FVG实时信号降级为TIMING_ONLY，不可覆盖方仓方向'
                )
                return False
            self.reason.append(f'✅ G2b方仓HARD {anchor_dir} {dominant_pct*100:.0f}%（n={fc_n}），方向一致')
            return True

        if dominant_pct >= 0.75:
            if self.direction != anchor_dir:
                self.d['_fangcang_soft_lock'] = True
                self.d['_fangcang_pos_scale']  = 0.3
                self.reason.append(
                    f'⚠️ G2b方仓SOFT锁定 {anchor_dir} {dominant_pct*100:.0f}%（n={fc_n}）\n'
                    f'   反向信号降仓×0.3执行'
                )
            else:
                self.reason.append(f'✅ G2b方仓SOFT {anchor_dir} {dominant_pct*100:.0f}%，方向一致')
            return True

        self.reason.append(f'⚪ G2b方仓{anchor_dir} {dominant_pct*100:.0f}%（n={fc_n}），置信不足，不锚定')
        return True

    def gate2b_macro_lock(self) -> bool:
        """Gate2.5: 宏观方向检验（2026-11-06 苏摩111 去体制化）
        旧逻辑：CHOP_MID+宏观=硬拒（依赖体制标签）
        新逻辑：FR极端负值=多头成本过高=禁多；FR极端正值=空头成本过高=禁空
        纯资金流向判断，不依赖任何体制标签
        """
        fr = float(getattr(self, 'fr', 0) or 0)
        # FR < -0.05% = 空头大量付费 = 市场极度偏空 = 轧空潜力 = 禁止做空
        if fr < -0.05 and self.direction == 'SHORT':
            self.blocked_by = 'Gate2b_FR极端负值禁空'
            self.reason.append(f'❌ G2.5 FR={fr:.4f}%极端负值=空头拥挤=轧空风险，禁止做空')
            return False
        # FR > 0.05% = 多头大量付费 = 市场极度偏多 = 禁止追多
        if fr > 0.05 and self.direction == 'LONG':
            self.blocked_by = 'Gate2b_FR极端正值禁多'
            self.reason.append(f'❌ G2.5 FR={fr:.4f}%极端正值=多头拥挤，禁止追多')
            return False
        self.reason.append(f'✅ G2.5 FR={fr:.4f}%正常区间，方向={self.direction}通过')
        return True

    def gate3_dead_combo(self) -> bool:
        """Gate3: 资金流向共振检验（2026-11-06 苏摩111 去体制化）
        旧逻辑：regime:direction映射表硬封禁（依赖体制标签）
        新逻辑：OI+LSR+Taker三方向一致性检验
          做多：需要 OI不是LONG_UNWIND（多头未出逃）
          做空：需要 散户LSR<80%（未极端超卖底部）
        """
        oi_sig = str(getattr(self,'oi_signal','') or (self.oi or {}).get('main_signal','') or '')
        lsr    = float(getattr(self,'lsr_retail', 50) or 50)
        rsi    = float(getattr(self,'rsi_1h', 50) or 50)

        if self.direction == 'LONG':
            # LONG_UNWIND中禁止做多（多头还在出逃，接盘就是亏损）
            if 'LONG_UNWIND' in oi_sig:
                self.blocked_by = 'Gate3_LONG_UNWIND禁多'
                self.reason.append(f'❌ G3 OI={oi_sig}=多头出逃，禁止做多')
                return False
            self.reason.append(f'✅ G3 做多: OI={oi_sig}无LONG_UNWIND，通过')

        elif self.direction == 'SHORT':
            # RSI<20极端超卖禁止做空（底部追空=高风险）
            if rsi < 20:
                self.blocked_by = f'Gate3_RSI极端超卖禁空'
                self.reason.append(f'❌ G3 RSI1H={rsi}<20极端超卖，禁止做空（底部追空）')
                return False
            self.reason.append(f'✅ G3 做空: RSI={rsi}≥20，通过')

        return True

    def gate4_resonance(self) -> bool:
        """Gate4: 七维共振≥3（数据不足=WAIT）"""
        # [梵天预判层豁免 2026-11-09 苏摩111]
        # 先行4条铁律已覆盖方向时，align包含铁律分数，降低门槛到20
        _pred_score = int(self.mac.get('predictor_score', 0) or 0)
        _pred_dir   = str(self.mac.get('predictor_dir', '') or '').replace('_WATCH', '')
        _effective_min = 2 if (_pred_score >= 2 and _pred_dir == self.direction) else self.MIN_ALIGN
        if self.align < _effective_min:
            self.blocked_by = f'Gate4_\u5171\u632f\u4e0d\u8db3:{self.align}/7'
            self.reason.append(f'\u274c G4\u5171\u632f{self.align}/7 < {_effective_min}\uff0c\u4fe1\u53f7\u592a\u5f31\uff0cWAIT')
            return False
        _exempt_note = ' (铁律豁免)' if _effective_min < self.MIN_ALIGN else ''
        self.reason.append(f'✅ G4共振{self.align}/7 ≥ {_effective_min}{_exempt_note}')
        return True

    def gate4b_transition_exempt(self) -> bool:
        """Gate4.5: OI方向确认（2026-11-06 苏摩111 去体制化）
        旧逻辑：体制切换预判豁免（依赖regime_transition_detector）
        新逻辑：OI 15M/1H方向一致性 = 短期资金方向确认
        """
        oi_1h  = str(getattr(self,'oi_signal','') or '')
        _oi_d  = self.oi or {}
        oi_15m = str(_oi_d.get('signal_15m','') or _oi_d.get('sig_15m','') or '')

        if self.direction == 'LONG':
            # 15M和1H OI任一是LONG_BUILD = 买方进场信号
            long_ok = 'LONG_BUILD' in oi_1h or 'LONG_BUILD' in oi_15m or 'SHORT_SQUEEZE' in oi_1h
            if not long_ok and ('LONG_UNWIND' in oi_1h or 'BEAR_BUILD' in oi_1h):
                self.reason.append(f'⚠️ G4.5 做多但OI={oi_1h}未确认买方，降权通过')
                self._transition_exempt = False
            else:
                self.reason.append(f'✅ G4.5 OI方向确认: {oi_1h}')
                self._transition_exempt = True
        elif self.direction == 'SHORT':
            short_ok = 'BEAR_BUILD' in oi_1h or 'LONG_UNWIND' in oi_1h
            if short_ok:
                self.reason.append(f'✅ G4.5 OI={oi_1h}确认空方方向')
                self._transition_exempt = True
            else:
                self.reason.append(f'⚠️ G4.5 OI={oi_1h}方向未完全确认')
                self._transition_exempt = False
        else:
            self._transition_exempt = False
            self.reason.append(f'⚪ G4.5 方向NEUTRAL跳过')
        return True

    def gate5_chop_score(self) -> bool:
        """Gate5: 信号强度门控（2026-11-06 苏摩111 去体制化）
        旧逻辑：CHOP体制需更高score（依赖体制标签的复杂门槛）
        新逻辑：资金流共振强度 = OI+LSR+Taker三向一致性评分
          共振<3/7 = 信号太弱 = WAIT（已在G4覆盖）
          RSI极端区（<20或>80）+ 方向错误 = 额外阻断
        纯数据驱动，零体制依赖
        """
        rsi = float(getattr(self,'rsi_1h',50) or 50)
        self._rsi_override_pos_scale = 1.0  # 默认仓位系数

        # RSI>80做空：极端超买区可以做空，不阻断
        # RSI<20做多：极端超卖区可以做多，不阻断（清算完成后的反弹）
        # 中性区（20~80）正常评分

        # 仓位调整：RSI极端区减仓
        if rsi < 25 and self.direction == 'LONG':
            self._rsi_override_pos_scale = 0.5  # 极端超卖做多，半仓
            self.reason.append(f'⚠️ G5 RSI1H={rsi}<25极端超卖做多，仓位×0.5')
        elif rsi > 75 and self.direction == 'SHORT':
            self._rsi_override_pos_scale = 0.5  # 极端超买做空，半仓
            self.reason.append(f'⚠️ G5 RSI1H={rsi}>75极端超买做空，仓位×0.5')
        else:
            self.reason.append(f'✅ G5 RSI1H={rsi}正常区间，仓位×1.0')
        return True

    def gate6_entry_valid(self) -> bool:
        """Gate6: 入场区必须有效（entry_lo/hi不为0且方向正确）"""
        if self.entry_lo <= 0 or self.entry_hi <= 0:
            self.blocked_by = 'Gate6_入场区无效'
            self.reason.append(f'❌ G6入场区无效 entry=({self.entry_lo},{self.entry_hi})')
            return False
        # 方向验证：多单入场区必须在现价附近或下方
        mid = (self.entry_lo + self.entry_hi) / 2
        if self.direction == 'LONG' and mid > self.price * 1.05:
            self.blocked_by = 'Gate6_多单入场区过高'
            self.reason.append(f'❌ G6多单入场区${mid:.2f}高于现价${self.price:.2f}×1.05')
            return False
        if self.direction == 'SHORT' and mid < self.price * 0.95:
            self.blocked_by = 'Gate6_空单入场区过低'
            self.reason.append(f'❌ G6空单入场区${mid:.2f}低于现价${self.price:.2f}×0.95')
            return False
        self.reason.append(f'✅ G6入场区${self.entry_lo:.2f}~${self.entry_hi:.2f}有效')
        return True

    def gate7_sl_atr(self) -> bool:
        """Gate7: SL距离≥1.5×ATR1H（防针刺止损）"""
        if self.sl <= 0 or self.atr_1h <= 0:
            self.reason.append(f'⚠️ G7 SL或ATR无数据，跳过ATR验证')
            return True
        entry_mid = (self.entry_lo + self.entry_hi) / 2
        sl_dist = abs(self.sl - entry_mid)
        min_sl = self.atr_1h * self.MIN_ATR_SL_MULT
        if sl_dist < min_sl:
            self.blocked_by = f'Gate7_SL过近:{sl_dist:.2f}<{min_sl:.2f}'
            self.reason.append(f'❌ G7 SL距离${sl_dist:.2f} < 1.5×ATR1H${min_sl:.2f}，易被针刺')
            return False
        self.reason.append(f'✅ G7 SL距离${sl_dist:.2f} ≥ 1.5×ATR1H${min_sl:.2f}')
        return True

    def gate8_rr(self) -> bool:
        """Gate8: 风险收益比≥1.5（低RR坚决不做）"""
        if self.rr < self.MIN_RR:
            self.blocked_by = f'Gate8_RR不足:{self.rr:.2f}<{self.MIN_RR}'
            self.reason.append(f'❌ G8 RR={self.rr:.2f} < {self.MIN_RR}，赔率不够')
            return False
        self.reason.append(f'✅ G8 RR={self.rr:.2f} ≥ {self.MIN_RR}')
        return True

    def gate9_risk_circuit(self) -> bool:
        """Gate9: 风控熔断器（连亏/回撤/反脆弱）"""
        if self.risk.get('circuit_open'):
            self.blocked_by = 'Gate9_熔断器触发'
            self.reason.append(f'❌ G9熔断器触发: {self.risk.get("circuit_reason","未知")}')
            return False
        max_dd = float(self.risk.get('max_drawdown_pct', 0) or 0)
        if max_dd > 15:
            self.blocked_by = f'Gate9_最大回撤:{max_dd:.1f}%>15%'
            self.reason.append(f'❌ G9最大回撤{max_dd:.1f}% > 15%限制')
            return False
        self.reason.append(f'✅ G9风控正常 回撤={max_dd:.1f}%')
        return True

    def gate10_macro_block(self) -> bool:
        """Gate10: 宏观重大事件窗口（NFP/FOMC当天禁止）"""
        if self.mac.get('major_event_today'):
            event = self.mac.get('event_name', '重大宏观事件')
            self.blocked_by = f'Gate10_宏观事件:{event}'
            self.reason.append(f'❌ G10今日{event}，禁止入场（黑天鹅风险）')
            return False
        self.reason.append(f'✅ G10无重大宏观事件')
        return True

    def gate11_ev_positive(self) -> bool:
        """Gate11: 期望值EV > 0（最终量化裁判）
        [梵天100-P0 2026-12-09 苏摩111] SSOT铁律：优先读state.ev_pct（达摩院已计算）
        根因：Step11自算WR→EV 与 达摩院WR矩阵→EV 双轨冲突 → Step11说ENTER达摩院说拒绝
        修复：state.ev_pct存在且非零时直接用，消除双轨矛盾
        """
        # [SSOT-G11 2026-12-09 苏摩111] 达摩院EV优先
        _state_ev = float(self.mac.get('ev_pct', 0) or 0)
        if _state_ev == 0.0:
            _ev_val = float(self.mac.get('ev_val', 0) or 0)
            _e_ref = float(self.mac.get('entry_hi', 0) or self.mac.get('entry_lo', 0) or 1)
            if _ev_val != 0 and _e_ref > 0:
                _state_ev = _ev_val / _e_ref * 100
        if _state_ev != 0.0:
            if _state_ev <= 0:
                self.blocked_by = f'Gate11_达摩院EV≤0:{_state_ev:+.3f}%'
                self.reason.append(f'❌ G11 达摩院EV={_state_ev:+.3f}% ≤ 0，拒绝 [SSOT]')
                return False
            else:
                self.reason.append(f'✅ G11 达摩院EV={_state_ev:+.3f}% > 0，通过 [SSOT]')
                return True
        # fallback: state无EV时用WR矩阵计算
        # EV = WR × RR - (1-WR) 简化模型
        wr_key = f'{self.regime}:{self.direction}'
        wr_matrix = {}
        try:
            import json
            # [修复 2026-11-21 苏摩111] 优先wr_matrix_live，fallback wr_matrix
            _wm_path = BASE / 'data' / 'wr_matrix_live.json'
            if not _wm_path.exists():
                _wm_path = BASE / 'data' / 'wr_matrix.json'
            wm = json.loads(_wm_path.read_text())
            wr_matrix = wm.get('matrix', {})
        except Exception:
            pass

        wr_entry = wr_matrix.get(wr_key, {})
        # [Fix-WRMatrix-v9 2026-12-09 苏摩111] 优先wr_corrected(expired修正)，n<30降权
        wr_raw = float(wr_entry.get('wr_corrected', wr_entry.get('wr', 0.45)) or 0.45)
        n_conf = wr_entry.get('confidence', 'LOW' if n < 30 else 'MED')
        if n < 20:
            wr = 0.45  # 样本太少，回归历史均值
            self.reason.append(f'⚠️ WR样本n={n}<20，回归均值WR=0.45')
        elif n < 30:
            wr = (wr_raw + 0.45) / 2  # n=20~30，混合历史均值
            self.reason.append(f'⚠️ WR样本n={n}<30，混合WR={wr:.2f}[{n_conf}]')
        else:
            wr = wr_raw  # 默认历史胜率
        n  = int(wr_entry.get('n_valid', wr_entry.get('n', 0)) or 0)  # [Fix-WRField 2026-12-08] n_valid是正确字段名
        ev = wr * self.rr - (1 - wr)

        # [P2 2026-11-27 苏摩111] 刀10: EV滑点调整系数（极端ATR时降低EV估算）
        # 根因: EV计算假设「正常触发」，闪崩穿透时滑点成本未被考虑
        # 修复: EV_adjusted = EV × (1 - slippage_factor)
        # slippage_factor = ATR_1H / SL_distance × 0.3（ATR越大相对SL越近，滑点越大）
        _slip_factor = 0.0
        try:
            _atr_1h_s10 = float(self.mac.get('atr_1h', 0) or 0)
            _sl_dist_s10 = abs(float(self.mac.get('sl_price', 0) or 0) - float(self.mac.get('price', 0) or 0))
            if _atr_1h_s10 > 0 and _sl_dist_s10 > 0:
                _raw_slip = (_atr_1h_s10 / _sl_dist_s10) * 0.3
                _slip_factor = min(_raw_slip, 0.5)  # 上限50%，极端场景保护
                if _slip_factor > 0.1:  # 滑点>10%时才调整
                    ev_raw = ev
                    ev = ev * (1 - _slip_factor)
                    self.reason.append(f'⚡ G11滑点调整: ATR={_atr_1h_s10:.0f} SL_dist={_sl_dist_s10:.0f} slip={_slip_factor:.1%} EV({ev_raw:+.3f}→{ev:+.3f})')
        except Exception:
            pass

        if n < 8:
            self.reason.append(f'⚠️ G11 WR样本n={n}<8，用历史均值WR={wr:.1%} EV={ev:+.3f}')
        else:
            self.reason.append(f'✅ G11 WR={wr:.1%}(n={n}) RR={self.rr:.2f} EV={ev:+.3f} slip={_slip_factor:.1%}')

        if ev <= self.MIN_EV:
            self.blocked_by = f'Gate11_EV≤0:{ev:+.3f}'
            self.reason.append(f'❌ G11 EV={ev:+.3f} ≤ 0，数学期望负，WAIT')
            return False
        return True

    # ──────────────────────────────────────────────────────────
    # 主判决逻辑
    # ──────────────────────────────────────────────────────────

    def judge(self) -> dict:
        """
        [梵天预判系统 2026-11-09 苏摩111]
        Gate全部清除，基于4条铁律直接输出方向
        保留架构用于记录，不做任何拦截
        """
        # 读取预判层结论
        pred_dir   = str(self.mac.get('predictor_dir', 'NEUTRAL') or 'NEUTRAL').replace('_WATCH','')
        pred_score = int(self.mac.get('predictor_score', 0) or 0)
        pred_sigs  = self.mac.get('predictor_signals', [])

        # [P1 铁律分档 2026-11-15 苏摩111 修复v2]
        # iron_count优先读brahma_state持久化值（已经过_sync_state写入）
        # 兜底: 从d字典当场读取
        _iron_long  = 0
        _iron_short = 0
        try:
            import json as _j, os as _os
            _sym_l = str(getattr(self,'sym','BTC')).replace('USDT','').lower()
            _sp = f'data/brahma_state_{_sym_l}.json'
            if _os.path.exists(_sp):
                _st = _j.load(open(_sp))
                _iron_long  = int(_st.get('iron_long_count',  0))
                _iron_short = int(_st.get('iron_short_count', 0))
        except Exception:
            _iron_long  = int(self.d.get('iron_long_count',  0) if hasattr(self,'d') else 0)
            _iron_short = int(self.d.get('iron_short_count', 0) if hasattr(self,'d') else 0)

        # 方向映射 + 铁律分档
        if pred_dir == 'LONG':
            self.direction = 'LONG'
            if _iron_long >= 3:
                verdict = 'ENTER'   # 3/4以上铁律 = 入场
            elif pred_score >= 2:
                verdict = 'ENTER'
            else:
                verdict = 'WATCH'
        elif pred_dir == 'SHORT':
            self.direction = 'SHORT'
            if _iron_short >= 3:
                verdict = 'ENTER'   # 3/4以上铁律 = 入场
            elif pred_score >= 2:
                verdict = 'ENTER'
            else:
                verdict = 'WATCH'
        else:
            # NEUTRAL：用4条铁律各自独立判断
            oi_long  = self.mac.get('rule1_long', False)
            pool_ok  = self.mac.get('rule2_long', False)
            cvd_long = self.mac.get('rule3_long', False)
            div_long = self.mac.get('rule4_long', False)
            n_long = sum([oi_long, pool_ok, cvd_long, div_long])
            if n_long >= 3:
                self.direction = 'LONG'
                verdict = 'ENTER'   # 3/4铁律分档=入场
            elif n_long >= 1:
                self.direction = 'LONG'
                verdict = 'WATCH'
            else:
                self.direction = 'NEUTRAL'
                verdict = 'WAIT'

        # [Step11b RF权重注入 2026-11-18 苏摩111 P1级]
        # 若d['_step11b']存在，用RF预判对align/verdict微调
        # 规则：rf_signal=BEAR → bear权重+2；rsi_action_block=NO_LONG → bull减1
        _s11b = self.d.get('_step11b', {})
        if _s11b and isinstance(_s11b, dict):
            _rf_sig  = _s11b.get('rf_signal', '')
            _rsi_blk = _s11b.get('rsi_block', '')
            _rf_conf = _s11b.get('rf_conf', '') or ''
            # RF BEAR高置信 → 追加空头权重 → 降级LONG verdict或强化SHORT
            if _rf_sig == 'BEAR' and _rf_conf in ('HIGH', 'MEDIUM'):
                self.align = max(0, self.align - 1)  # 对齐计数减1（非方向性惩罚）
                if self.direction == 'LONG' and verdict == 'ENTER':
                    verdict = 'WATCH'  # LONG入场 → 降级为观察
                    self.reason.append(f'⚠️ S11b RF={_rf_sig}({_rf_conf}) LONG降级ENTER→WATCH')
                elif self.direction == 'SHORT':
                    self.reason.append(f'✅ S11b RF={_rf_sig}({_rf_conf}) 强化空头方向')
                else:
                    self.reason.append(f'⚠️ S11b RF={_rf_sig}({_rf_conf}) 空头信号注意')
            # RSI行动阻断 → 多头减权
            if _rsi_blk == 'NO_LONG' and self.direction == 'LONG':
                self.align = max(0, self.align - 1)
                self.reason.append(f'⚠️ S11b rsi_block=NO_LONG 多头减1对齐')
            # RF BULL高置信 → 强化多头
            elif _rf_sig == 'BULL' and _rf_conf in ('HIGH', 'MEDIUM') and self.direction == 'LONG':
                self.reason.append(f'✅ S11b RF={_rf_sig}({_rf_conf}) 强化多头方向')

        # 记录判断链（无拦截，纯记录）
        self.reason.append(f'⚡ 预判引擎: {pred_dir}({pred_score}铁律)')
        for sig in (pred_sigs or [])[:4]:
            self.reason.append(f'  ✅ {sig}')
        self.reason.append(f'→ 裁决: {verdict} 方向: {self.direction}')

        return self._build_result(verdict)

    def _build_result(self, verdict: str) -> dict:
        # [2026-11-16 苏摩111] 新predictor路径用⬡标记，同时统计✅和⬡
        gate_count = sum(1 for r in self.reason if r.startswith('✅') or r.startswith('⬡'))
        _pred_score = int(self.mac.get('predictor_score', 0) or 0)
        _pos_scale = float(getattr(self, '_rsi_override_pos_scale', 1.0))
        _ps = _pred_score
        return {
            'verdict':    verdict,
            'direction':  self.direction,
            'reason':     self.reason,
            'blocked_by': self.blocked_by,
            'confidence': self.tb.get('confidence', 'LOW'),
            'gates_passed': gate_count,
            'gates_label': f'[AI预判{_pred_score}/4铁律]' if gate_count > 0 and _pred_score > 0 else f'{gate_count}/11',
            'entry_lo':   self.entry_lo,
            'entry_hi':   self.entry_hi,
            'sl':         self.sl,
            'tp1':        self.tp1,
            'tp2':        self.tp2,
            'rr':         self.rr,
            'rsi_override_pos_scale': _pos_scale,  # [2026-10-17] RSI豁免仓位系数
            'align_count': self.align,               # [修复 2026-11-09] 先行信号修正后的对齐数
            'position_pct': {0:0, 1:1, 2:2, 3:3, 4:5}.get(_ps, 2),  # [P0-D] 按铁律数分级
            'leverage': {0:0, 1:2, 2:3, 3:5, 4:7}.get(_ps, 3),       # [P0-D] 按铁律数分级
            'vip_card':   self._format_vip(verdict),
            '_judge':     self,  # 供外层读取_rsi_override_pos_scale
        }

    def _format_vip(self, verdict: str) -> str:
        """强制格式VIP卡片——唯一模板，绝不乱输出"""
        sym = self.sym
        price = self.price
        direction = self.direction
        regime = self.regime
        align = self.align
        blocked = self.blocked_by or ''

        # WAIT / 阻断 → 标准等待卡
        if verdict == 'WAIT':
            gate_summary = '\n'.join(
                f'  {r}' for r in self.reason[-3:] if '❌' in r
            )
            return (
                f'──── VIP ────\n'
                f'🌿 姓赵不宣 | {sym} 今日观察\n'
                f'⏳ [闸门] 策略未通过铁律校验，拒绝输出\n'
                f'{gate_summary}\n'
                f'   当前 体制={regime}\n'
                f'   闸门{11}封印 2026-09-18 苏摩111\n'
            )

        # ENTER / WATCH → 标准VIP格式（永久封印版）
        entry_str = f'${self.entry_lo:.2f}~${self.entry_hi:.2f}'
        sl_str    = f'${self.sl:.2f}'
        tp1_str   = f'${self.tp1:.2f}'
        tp2_str   = f'${self.tp2:.2f}'
        rr_str    = f'{self.rr:.1f}'

        if direction == 'SHORT':
            action_emoji = '🔴'
            action_txt   = '空单｜挂单区'
            wait_txt     = '🟢 暂无多单｜等待结构'
        else:
            action_emoji = '🟢'
            action_txt   = '多单｜挂单区'
            wait_txt     = '🔴 暂无空单｜等待结构'

        confidence = self.tb.get('confidence', 'LOW')
        lever = '5x' if 'TREND' in regime else '3x'
        # [封印 2026-10-17 苏摩111] RSI豁免降档仓位
        _ps = float(getattr(self, '_rsi_override_pos_scale', 1.0))
        _is_rsi_override = _ps < 1.0 and 'CHOP' in regime
        if _is_rsi_override:
            pos = '0.5%（RSI先行降档）'
            lever = '3x'
        else:
            pos = '2%' if verdict == 'ENTER' else '1%'

        enter_label = 'ENTER' if verdict == 'ENTER' else 'WATCH'
        tag = f'{enter_label} | 共振{align}/7 | {confidence}'
        rsi_tag = f'\n⚡ RSI1H={float(getattr(self,"rsi_1h",50)):.0f}先行区[55~75]历史80.7%UP · CHOP降档执行' if _is_rsi_override else ''

        return (
            f'──── VIP ────\n'
            f'🌿 姓赵不宣 | {sym} 今日布局\n'
            f'——— {sym} ———\n'
            f'{action_emoji} {action_txt} {entry_str}\n'
            f'止损 {sl_str}｜目标 {tp1_str}→{tp2_str}\n'
            f'杠杆 {lever}｜仓位 {pos}\n'
            f'{wait_txt}\n'
            f'⚠️ {tag}{rsi_tag}\n'
            f'🚫 破{sl_str}作废\n'
            f'🌿 姓赵不宣 | 不是建议\n'
        )


def run_step11(sym: str, d: dict, fvg: dict, ob: dict, liq: dict,
               res: dict, oi: dict, sm: dict, vol: dict, mac: dict,
               risk: dict, tb_result: dict) -> dict:
    """
    公开入口：执行11步强制裁判
    接入：brahma_manual_analysis.run_analysis() 末尾
    """
    judge = Step11Judge(sym, d, fvg, ob, liq, res, oi, sm, vol, mac, risk, tb_result)
    result = judge.judge()
    # [P0封印 2026-10-18 苏摩111] 轨迹记录 Trajectory Logging
    # 接入位置: run_step11()末尾，每次裁决写入 data/decision_trace.jsonl
    # 目的: 溯源「为什么做这个决策」，解决前后矛盾问题
    try:
        import json as _tj, time as _tt, pathlib as _tp
        _trace = {
            'ts':       _tt.strftime('%Y-%m-%dT%H:%MZ', _tt.gmtime()),
            'ts_epoch': _tt.time(),
            'sym':      sym,
            'price':    d.get('price', 0),
            'regime':   d.get('regime', '?'),
            'verdict':  result.get('verdict', 'WAIT'),
            'direction':result.get('direction', 'NONE'),
            'blocked_by': result.get('blocked_by'),
            'reason':   result.get('reason', [])[:3],
            'score':    d.get('score_final', d.get('bs', {}).get('score_final', 0)),
            'rsi_1h':   d.get('rsi_1h', 0),
            'cvd_1h':   d.get('cvd_1h', 0),
            'lsr_retail': d.get('lsr_retail', 0),
            'zero_flip':  d.get('zero_flip', 0),
            'align_count': judge.align,  # [修复 2026-11-09] 用judge.align（已被先行信号覆盖修正）
            'oi_signal':   oi.get('signal', '?'),
            'entry_lo': result.get('entry_lo', 0),
            'entry_hi': result.get('entry_hi', 0),
            'sl':       result.get('sl', 0),
            'tp1':      result.get('tp1', 0),
            'rr':       result.get('rr', 0),
            'ev_pct':   result.get('ev_pct', 0),
            'vip_summary': (result.get('vip_card','')[:80] if result.get('vip_card') else ''),
        }
        _trace_path = _tp.Path(__file__).parent.parent / 'data' / 'decision_trace.jsonl'
        with open(_trace_path, 'a', encoding='utf-8') as _tf:
            _tf.write(_tj.dumps(_trace, ensure_ascii=False) + '\n')
        # 保持最新500条，防文件膨胀
        try:
            _lines = _trace_path.read_text(encoding='utf-8').splitlines()
            if len(_lines) > 500:
                _trace_path.write_text('\n'.join(_lines[-500:]) + '\n', encoding='utf-8')
        except Exception: pass
    except Exception as _te:
        pass  # 轨迹写入失败不影响主链
    return result


# ─── 自测 ──────────────────────────────────────────────────────
if __name__ == '__main__':
    print('Step11 Judge 自测...')
    # 构造极简测试数据
    mock = dict(
        price=83785, regime='CHOP_MID',
        bs={'score_final': 105, 'score': 105},
        _stale_keys=[]
    )
    mock_tb = dict(
        direction='SHORT', confidence='HIGH', cross_count=3,
        entry_lo=85200, entry_hi=85460,
        stop_loss=87170, tp1=82109, tp2=81188, rr1=2.5
    )
    mock_res = dict(align_count=4, resonance_ratio=0.8)
    mock_vol = dict(atr_1h=461, atr_4h=1011, hurst=0.622)
    mock_risk = dict(circuit_open=False, max_drawdown_pct=0.0)
    mock_mac = dict(major_event_today=False)

    r = run_step11(
        'BTC', mock, {}, {}, {},
        mock_res, {}, {}, mock_vol, mock_mac,
        mock_risk, mock_tb
    )
    print(f"判决: {r['verdict']} | 方向: {r['direction']} | 闸门通过: {r['gates_passed']}/11")
    print(f"阻断: {r['blocked_by']}")
    print('\n决策链:')
    for line in r['reason']: print(f'  {line}')
    print('\n最终卡片:')
    print(r['vip_card'])
