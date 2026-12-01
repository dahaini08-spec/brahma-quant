#!/usr/bin/env python3
"""
push_hub.py — 梵天统一推送模块（subprocess CLI，稳定可靠）
设计院封印 2026-09-07 苏摩111（二次修复）

历史：
  v1: subprocess CLI → 偶尔阻塞崩溃
  v2: 直接HTTP localhost:3000 → port 3000不通，全部推送失败！
  v3(本版): subprocess CLI + nohup非阻塞 → 稳定，不阻塞脚本主线程

修复方案：
  subprocess.Popen（非阻塞）调用 openclaw message send CLI
  不等待返回，主脚本继续运行，彻底解决阻塞问题

接入位置：
  scripts/oi_watchlist_monitor.py      → from push_hub import push_jarvis
  scripts/signal_change_detector.py   → from push_hub import push_jarvis
  scripts/brahma_daily_report.py      → from push_hub import push_jarvis
  scripts/morning_battlefield.py      → from push_hub import push_jarvis
  scripts/square/square_*.py          → from push_hub import push_jarvis
  brahma_brain/brahma_analysis_runner.py → from push_hub import push_jarvis
"""
import json, sys, time, subprocess
from pathlib import Path
import sys

# 推送配置（SSOT来自 MEMORY.md）
JARVIS_USER_ID   = "73295708"
# [V2.3 2026-09-27 苏摩111] 线程SSOT外置alerts/.env（会话级易变资产禁硬编码）
# 优先级: alerts/.env(新值) > 9.23封印值(兜底) > P4静默
def _load_thread_id() -> str:
    try:
        env = Path(__file__).parent.parent / "alerts" / ".env"
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("JARVIS_THREAD_ID="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return "01a1ed80-5524-7065-b797-de90aba136ab"  # 9.23封印值兜底
JARVIS_THREAD_ID = _load_thread_id()
_TARGET          = f"{JARVIS_USER_ID}:thread:{JARVIS_THREAD_ID}"

# [V2.1 2026-09-23] P2/P3伪UUID线程(019f15c9/019f04e3)从未实现，统一走主线程
# 保留分级语义：消息前缀由调用方携带，不按线程分裂
_PRIORITY_THREADS = {
    'P0': JARVIS_THREAD_ID,           # 主线程（VIP信号/清算事件/止损触发）
    'P1': JARVIS_THREAD_ID,           # 主线程（体制切换/重要告警）
    'P2': JARVIS_THREAD_ID,           # 次要（OI报告/市场概况）→ 主线程
    'P3': JARVIS_THREAD_ID,           # 低优先（健康检查/日常播报）→ 主线程
    'P4': JARVIS_THREAD_ID,           # P4=静默OK，不推送
}


def push_jarvis(msg: str, timeout: int = 8, retries: int = 3, priority: str = 'P1',
                dedup_key: str = None, dedup_ttl: int = 0,
                groq_comment: str = None,  # [P1 2026-10-10 苏摩111] Groq
                direction: str = None,     # [v3.0 2026-10-29 苏摩111] 显式方向（优先于文本解析）
                sym: str = None,           # [v3.0] 显式标的
                rr: float = None,          # [v3.0] Risk/Reward ratio
                sl_dist: float = None,     # [v3.0] 止损距离（价格点数）
                liq_gap_pct: float = None, # [v3.0] 清算位间距百分比
                source: str = None,        # [v3.0] 信号源（M1/M4/M7等）
                **kwargs) -> bool:
    """
    推送到Jarvis主线程（subprocess CLI非阻塞）。
    V3.0: 接入梵天信号治理架构——所有推送经过4层漏斗仲裁。
    V2.1: 接受dedup_key/dedup_ttl等历史kwargs（原先TypeError静默丢消息）
    dedup_key非空时启用文件去重：TTL内同key只推一次。
    """
    if not msg or not msg.strip():
        return False

    # ══ [V3.0 2026-10-29 苏摩111] 梵天信号治理4层漏斗 ══
    # 接入位置：push_jarvis入口，所有M1/M4/M7/vip_watcher/M8统一经过
    try:
        import sys as _sys
        import os as _os
        _gov_dir = _os.path.dirname(_os.path.abspath(__file__))
        if _gov_dir not in _sys.path:
            _sys.path.insert(0, _gov_dir)
        from signal_govern import gate as _sg_gate
        _src = source or (dedup_key.split('_')[0] if dedup_key else 'auto')
        _ok, _reason = _sg_gate(
            msg,
            direction=direction,
            sym=sym,
            source=_src,
            rr=rr,
            sl_dist=sl_dist,
            liq_gap_pct=liq_gap_pct,
        )
        if not _ok:
            print(f'[govern] 拦截 {_src} {sym} {direction}: {_reason}', file=__import__("sys").stderr)
            return False
    except ImportError:
        pass  # signal_govern未就绪时不阻塞推送（安全降级）
    except Exception as _ge:
        print(f'[govern] 仲裁异常(不阻塞): {_ge}', file=__import__("sys").stderr)
    # ══ 仲裁结束 ══
    # [P1 2026-10-10] groq_comment
    if groq_comment and groq_comment.strip():
        msg = msg + f'\n💡 {groq_comment.strip()[:60]}'

    # [V2.2 2026-09-25 苏摩111] 哨兵校验：拒绝「target裸奔」异常消息体
    # 根因: 9.25复盘推送把 target(73295708:thread:uuid) + 用户原话当消息体发送
    # 模式: 行首裸 target 格式 ^\d+:thread:[0-9a-f-]{36}（或消息仅由target组成）
    import re as _re
    if _re.search(r'^\s*\d+:thread:[0-9a-f]{8}-[0-9a-f-]{27,}\s*$', msg, _re.M) or \
       _re.fullmatch(r'(?:\s*\d+:thread:[0-9a-f-]{36}\s*)+', msg):
        print(f'[push_hub] 哨兵拦截: 消息体含裸target格式，疑似参数错位，拒绝发送: {msg[:80]!r}', file=sys.stderr)
        return False

    # [V2.1] dedup去重：TTL内同key直接吞掉（防重复轰炸）
    if dedup_key:
        try:
            _dd = Path(__file__).parent.parent / "data" / "push_dedup.json"
            _now = time.time()
            _state = {}
            try:
                _state = json.loads(_dd.read_text(encoding='utf-8'))
            except Exception:
                pass
            _last = float(_state.get(dedup_key, 0) or 0)
            if _now - _last < float(dedup_ttl or 3600):
                return True  # 已在TTL内推过 → 视为成功但不重复推
            _state[dedup_key] = _now
            # 只保留最近500个key防膨胀
            if len(_state) > 500:
                _state = dict(sorted(_state.items(), key=lambda x: x[1])[-500:])
            _dd.parent.mkdir(parents=True, exist_ok=True)
            _dd.write_text(json.dumps(_state), encoding='utf-8')
        except Exception as _e:
            print(f'[push_hub] dedup检查异常(不阻塞推送): {_e}', file=sys.stderr)


    # [感知中枢 v2 2026-11-21 苏摩111] push_hub统一注入ctx感知摘要
    # 旧方案：只在P0/P1+sym+direction时注入 → 26个孤岛脚本永远跳过
    # 新方案：所有P0~P2推送都注入；有sym→标的感知；无sym→双标合并感知
    if priority in ('P0', 'P1', 'P2') and '📊 梵天感知' not in msg and source not in ('full_analysis', 'vip_preempt', 'step_analysis'):  # [Fix-NoiseSummary 2026-12-01] VIP卡片已完整，不追加感知摘要
        try:
            import sys as _sys_ctx2; _sys_ctx2.path.insert(0, str(Path(__file__).parent))
            from brahma_ctx_hub import get_push_context as _gpc_hub
            if sym and sym.upper().replace('USDT','') in ('BTC','ETH'):
                # 有明确标的 → 标的感知摘要
                _ctx_line_hub = _gpc_hub(sym.upper().replace('USDT',''))
            else:
                # 无标的 → 双标合并感知（BTC为主）
                _btc_ctx = _gpc_hub('BTC')
                _eth_ctx = _gpc_hub('ETH')
                # 提取ETH铁律数，合并成一行
                import re as _re_ctx
                _btc_iron = _re_ctx.search(r'铁律参考(\d+/\d+)', _btc_ctx or '') or _re_ctx.search(r'铁律空(\d+/\d+)', _btc_ctx or '')
                _eth_iron = _re_ctx.search(r'铁律参考(\d+/\d+)', _eth_ctx or '') or _re_ctx.search(r'铁律空(\d+/\d+)', _eth_ctx or '')
                _eth_score = _re_ctx.search(r'score=(\d+)', _eth_ctx or '')
                if _btc_ctx:
                    _extra = ''
                    if _eth_iron: _extra += f' | ETH铁律{_eth_iron.group(1)}'
                    if _eth_score: _extra += f' ETH_score={_eth_score.group(1)}'
                    _ctx_line_hub = _btc_ctx + _extra
                else:
                    _ctx_line_hub = ''
            if _ctx_line_hub and _ctx_line_hub.strip() and _ctx_line_hub not in msg:
                msg = msg + f'\n{_ctx_line_hub}'
        except Exception: pass

    # P4=静默，不推送
    if priority == 'P4':
        return True

    # [V2.0 2026-09-20] 按优先级路由线程
    _thread_id = _PRIORITY_THREADS.get(priority, JARVIS_THREAD_ID)
    _target = f"{JARVIS_USER_ID}:thread:{_thread_id}"

    # 方式1: subprocess Popen非阻塞CLI推送
    # [P0 2026-11-16 苏摩111] 根因: msg[:2000]把3800字段截断为2000字
    # 修复: 超长消息拆分发送，每条<=1800字，防止CLI arg超限截断
    try:
        _MAX_CLI = 1800
        _chunks_cli = []
        if len(msg) <= _MAX_CLI:
            _chunks_cli = [msg]
        else:
            _lines_cli = msg.split('\n')
            _cur_cli = ''
            for _line_cli in _lines_cli:
                if len(_cur_cli) + len(_line_cli) + 1 > _MAX_CLI and _cur_cli:
                    _chunks_cli.append(_cur_cli)
                    _cur_cli = _line_cli
                else:
                    _cur_cli += ('\n' if _cur_cli else '') + _line_cli
            if _cur_cli: _chunks_cli.append(_cur_cli)
        for _chunk_cli in _chunks_cli:
            subprocess.Popen(
                ['openclaw', 'message', 'send',
                 '-t', _target,
                 '--channel', 'jarvis',
                 '--message', _chunk_cli],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        return True
    except Exception as e:
        print(f"[push_hub] CLI推送异常: {e}", file=sys.stderr)

    # 方式2: fallback — 写入本地文件（保证不丢消息）
    try:
        fallback_path = Path(__file__).parent.parent / "data" / "push_failed_queue.jsonl"
        fallback_path.parent.mkdir(parents=True, exist_ok=True)
        with open(fallback_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts":  time.time(),
                "msg": msg[:500],
            }, ensure_ascii=False) + "\n")
        print(f"[push_hub] 降级写入失败队列: {str(fallback_path)}", file=sys.stderr)
    except Exception as _e: print(f'[WARN] {__name__}: {_e}', file=sys.stderr)
    return False


# [2026-09-09 苏摩111] _jarvis别名 — 大量旧脚本import _jarvis，与push_jarvis等价
_jarvis = push_jarvis

def push_signal_card_v3(r_raw: dict) -> bool:
    """
    推送梵天VIP信号卡片v3（事件驱动，score≥110时触发）
    接收brahma_1hao_analysis的r_raw字典，构造VIP卡片格式推送到Jarvis。
    
    接入位置：brahma_1hao_analysis.py line 2043
    设计院封印 2026-09-10 苏摩111
    """
    import datetime
    try:
        sym       = str(r_raw.get('symbol', '')).replace('USDT', '')
        score     = float(r_raw.get('score_final', r_raw.get('score', 0)) or 0)
        grade     = float(r_raw.get('grade', 0) or 0)
        direction = str(r_raw.get('direction', 'LONG'))
        regime    = str(r_raw.get('regime', '') or '')
        entry_lo  = float(r_raw.get('entry_lo', 0) or 0)
        entry_hi  = float(r_raw.get('entry_hi', 0) or 0)
        sl_price  = float(r_raw.get('stop_loss', 0) or 0)
        tp1       = float(r_raw.get('tp1', 0) or 0)
        tp2       = float(r_raw.get('tp2', 0) or 0)
        rr        = float(r_raw.get('rr', r_raw.get('rr1', 1.0)) or 1.0)
        sl_pct    = float(r_raw.get('sl_pct', 0) or 0)
        hcme_wr   = float(r_raw.get('hcme_wr', 0) or 0)
        price     = float(r_raw.get('price', 0) or 0)
        
        # 计算SL百分比（如果没提供）
        if sl_pct == 0 and entry_hi > 0 and sl_price > 0:
            sl_pct = abs(entry_hi - sl_price) / entry_hi * 100
        
        emoji = '🟢' if direction == 'LONG' else '🔴'
        tier  = 'TIER1 🔴' if score >= 155 else 'TIER2 🟠'
        ts    = datetime.datetime.utcnow().strftime('%m-%d %H:%M')
        
        # VIP卡片格式（姓赵不宣封印格式）
        msg = (
            f'🚨 梵天VIP信号 · {tier}\n'
            f'——————————————\n'
            f'{emoji} {sym}/USDT {direction} | score={score:.0f} grade={grade:.0f}\n'
            f'信号: {regime}\n'
            f'入场: ${entry_lo:,.2f} ~ ${entry_hi:,.2f}\n'
            f'止损: ${sl_price:,.2f} ({sl_pct:.1f}%)\n'
            f'TP1:  ${tp1:,.2f}  RR={rr:.1f}x\n'
        )
        if tp2 > 0:
            msg += f'TP2:  ${tp2:,.2f}\n'
        if hcme_wr > 0:
            msg += f'HCME: WR={hcme_wr:.0f}%\n'
        msg += (
            f'——————————————\n'
            f'{ts} UTC [事件驱动]'
        )
        
        dedup_key = f'vip_v3_{sym}_{direction}_{int(entry_lo)}_{int(score)}'
        return _jarvis(msg, dedup_key=dedup_key, dedup_ttl=14400)
    except Exception as e:
        print(f'[push_hub] push_signal_card_v3异常: {e}', file=sys.stderr)
        return False


def push_jarvis_silent(msg: str) -> bool:
    """不打印错误日志的静默版本，用于高频调用场景"""
    try:
        return push_jarvis(msg, timeout=8, retries=2)
    except Exception:
        return False


if __name__ == "__main__":
    # 冒烟测试
    print("=== push_hub 冒烟测试 ===")
    test_msg = "🧪 [push_hub] 梵天推送模块测试 — 直接HTTP方案"
    result = push_jarvis(test_msg, timeout=8, retries=2)
    print(f"推送结果: {'✅ 成功' if result else '❌ 失败（检查openclaw是否运行）'}")

    # 测试push_signal_card_v3
    print("\n=== push_signal_card_v3 冒烟测试 ===")
    test_r = {
        'symbol': 'BTCUSDT', 'score_final': 142, 'grade': 90,
        'direction': 'LONG', 'regime': 'BULL_TREND',
        'entry_lo': 78000, 'entry_hi': 78500, 'stop_loss': 77000,
        'tp1': 80000, 'tp2': 82000, 'rr': 2.0, 'sl_pct': 1.5,
        'hcme_wr': 85, 'price': 78353
    }
    result2 = push_signal_card_v3(test_r)
    print(f"VIP卡片推送: {'✅ 成功' if result2 else '❌ 失败'}")


# ══ [P1 2026-11-01 苏摩111] 精细化审批推送格式（OpenMausBot启发）══
def push_approval_card(sym: str, direction: str, entry: float, sl: float,
                        tp1: float, rr: float, confidence: float = 0,
                        regime: str = '', score: int = 0,
                        logic: str = '', source: str = 'auto') -> bool:
    """
    推送带审批选项的VIP信号卡片。
    苏摩可回复：111=执行 / 改$XXXX=改价执行 / 忽略=跳过
    """
    dir_emoji = '🔴' if direction == 'SHORT' else '🟢'
    conf_str = f'{confidence:.0f}%' if confidence > 0 else f'score={score}'
    logic_str = f'\n⚡ {logic[:40]}' if logic else ''
    sl_dist = round(abs(entry - sl) / entry * 100, 2)

    msg = (
        f'{dir_emoji} {sym} {direction} 信号\n'
        f'入场 ${entry:,.1f}  SL ${sl:,.1f}  TP ${tp1:,.1f}\n'
        f'RR={rr}  {conf_str}  SL距={sl_dist}%'
        f'{logic_str}\n'
        f'───────────────\n'
        f'▶ 回复 "111" → 按原参数执行\n'
        f'▶ 回复 "改${int(entry*0.998):,}" → 改价执行\n'
        f'▶ 回复 "忽略" → 跳过本次\n'
        f'🌿 姓赵不宣 | 不是建议'
    )
    return push_jarvis(msg, priority='P0', source=source,
                       direction=direction, sym=sym, rr=rr,
                       dedup_key=f'approval_{sym}_{direction}_{int(entry)}',
                       dedup_ttl=3600)
