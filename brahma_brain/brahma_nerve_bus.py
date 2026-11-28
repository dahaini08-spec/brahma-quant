"""
brahma_nerve_bus.py — 梵天神经总线 v1.0 [2026-11-21 苏摩111]

设计目标：
  解决「孤岛推送」问题：所有推送模块共享同一全局意图SSOT
  每次推送前read_intent()获取全局主逻辑
  每次重大信号后write_intent()更新全局方向

核心数据文件：
  data/brahma_nerve.json  = 神经总线状态（全局感知）

神经总线包含：
  intent        = 当前主策略意图（SHORT/LONG/WAIT + 核心逻辑）
  last_signal   = 最近一次有效信号（来源/方向/价格/时间）
  active_watches= 当前监控中的关键价位（入场区/SL/TP）
  push_log      = 最近10条推送摘要（防重复/感知上下文）
  consensus     = BTC/ETH多模型共识方向
"""

import json
import os
import time
import pathlib
import threading
from typing import Optional, Dict, Any, List

_NERVE_FILE = pathlib.Path(__file__).parent.parent / 'data' / 'brahma_nerve.json'
_LOCK = threading.Lock()

# ─── 默认骨架 ────────────────────────────────────────────────────────────────
_DEFAULT = {
    "v": "1.0",
    "updated_at": 0,
    "updated_by": "init",

    # 全局策略意图
    "intent": {
        "direction": "WAIT",          # SHORT / LONG / WAIT
        "conviction": "LOW",          # HIGH / MED / LOW
        "logic": "系统初始化，等待首次分析",
        "btc_bias": "WAIT",
        "eth_bias": "WAIT",
        "updated_at": 0,
        "updated_by": "init",
    },

    # 最近有效信号
    "last_signal": {
        "sym": None,
        "direction": None,
        "score": None,
        "entry_lo": None,
        "entry_hi": None,
        "sl": None,
        "tp1": None,
        "rr": None,
        "ev_pct": None,
        "regime": None,
        "source": None,     # 哪个模块产生
        "ts": 0,
    },

    # 当前监控价位
    "active_watches": {
        "BTC": {"entry_lo": None, "entry_hi": None, "sl": None, "tp1": None, "armed": False},
        "ETH": {"entry_lo": None, "entry_hi": None, "sl": None, "tp1": None, "armed": False},
    },

    # 多模型共识
    "consensus": {
        "BTC": {"dir": "WAIT", "score": 0, "models_agree": 0, "models_total": 0},
        "ETH": {"dir": "WAIT", "score": 0, "models_agree": 0, "models_total": 0},
        "updated_at": 0,
    },

    # 推送日志（最近10条，防重复+感知上下文）
    "push_log": [],

    # 市场感知快照（最后一次state_refresh写入）
    "market_snap": {
        "BTC": {"price": None, "regime": None, "lsr": None, "by_oi_30D": None, "pcr_signal": None},
        "ETH": {"price": None, "regime": None, "lsr": None, "by_oi_30D": None, "pcr_signal": None},
        "updated_at": 0,
    },
}


# ─── 读写基础层 ───────────────────────────────────────────────────────────────
def _load() -> Dict:
    try:
        if _NERVE_FILE.exists():
            d = json.loads(_NERVE_FILE.read_text())
            # 合并缺失字段
            for k, v in _DEFAULT.items():
                if k not in d:
                    d[k] = v
            return d
    except Exception:
        pass
    return dict(_DEFAULT)


def _save(data: Dict) -> None:
    _NERVE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(_NERVE_FILE) + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(_NERVE_FILE))


# ─── 公开API ──────────────────────────────────────────────────────────────────
def read_intent() -> Dict:
    """
    读取全局策略意图。
    每个推送模块在生成内容前调用，获取当前主方向和核心逻辑。
    
    返回示例：
    {
        "direction": "SHORT",
        "conviction": "HIGH",
        "logic": "BTC/ETH双空共识，OI连续建仓，散户75%多=猎杀燃料",
        "btc_bias": "SHORT",
        "eth_bias": "SHORT",
        "updated_at": 1234567890,
        "age_min": 12.3,   # 意图产生多少分钟前
    }
    """
    d = _load()
    intent = dict(d.get('intent', _DEFAULT['intent']))
    intent['age_min'] = round((time.time() - intent.get('updated_at', 0)) / 60, 1)
    return intent


def read_nerve() -> Dict:
    """读取完整神经总线状态（供推送模块注入上下文）"""
    return _load()


def write_intent(
    direction: str,
    logic: str,
    conviction: str = "MED",
    btc_bias: str = None,
    eth_bias: str = None,
    source: str = "unknown",
    # [Fix 2026-11-21 苏摩111] 扩展达摩院裁决字段
    ev_btc: float = None,       # 达摩院EV（BTC），负数=不入场
    ev_eth: float = None,       # 达摩院EV（ETH）
    exec_state: str = None,     # ENTER/WAIT_GEX/WAIT_EV/WAIT
    entry_btc: float = None,    # BTC入场位lo
    entry_eth: float = None,    # ETH入场位lo
    layer2_btc: int = None,     # Layer2质量门（0/4=不开单）
    layer2_eth: int = None,
) -> None:
    """
    更新全局策略意图（含达摩院裁决）。
    由分析链（brahma_manual_analysis / auto_analysis）在产生新信号后调用。
    """
    with _LOCK:
        d = _load()
        # 推断执行状态
        _exec = exec_state or ('ENTER' if ev_btc is not None and ev_btc > 0 else
                               'WAIT_GEX' if ev_btc is not None and ev_btc <= 0 else 'WAIT')
        d['intent'] = {
            "direction":    direction.upper(),
            "conviction":   conviction.upper(),
            "logic":        logic[:100],
            "btc_bias":     (btc_bias or direction).upper(),
            "eth_bias":     (eth_bias or direction).upper(),
            "updated_at":   int(time.time()),
            "updated_by":   source,
            # 达摩院裁决字段
            "ev_btc":       ev_btc,
            "ev_eth":       ev_eth,
            "ev_ok":        (ev_btc is not None and ev_btc > 0) or (ev_eth is not None and ev_eth > 0),
            "exec_state":   _exec,   # ENTER/WAIT_GEX/WAIT_EV/WAIT
            "entry_btc":    entry_btc,
            "entry_eth":    entry_eth,
            "layer2_btc":   layer2_btc,
            "layer2_eth":   layer2_eth,
        }
        d['updated_at'] = int(time.time())
        d['updated_by'] = source
        _save(d)


def write_signal(sym: str, signal_data: Dict, source: str = "unknown") -> None:
    """
    写入最新有效信号到神经总线。
    由信号生成模块（brahma_core / manual_analysis）调用。
    """
    with _LOCK:
        d = _load()
        d['last_signal'] = {
            "sym":       sym.upper().replace('USDT', ''),
            "direction": signal_data.get('signal_dir') or signal_data.get('cf_action', 'WAIT'),
            "score":     signal_data.get('score'),
            "entry_lo":  signal_data.get('entry_lo'),
            "entry_hi":  signal_data.get('entry_hi'),
            "sl":        signal_data.get('sl'),
            "tp1":       signal_data.get('tp1'),
            "rr":        signal_data.get('rr'),
            "ev_pct":    signal_data.get('ev_pct'),
            "regime":    signal_data.get('regime'),
            "source":    source,
            "ts":        int(time.time()),
        }

        # 同步到 active_watches
        sym_key = sym.upper().replace('USDT', '')
        if sym_key in ('BTC', 'ETH'):
            d['active_watches'][sym_key] = {
                "entry_lo": signal_data.get('entry_lo'),
                "entry_hi": signal_data.get('entry_hi'),
                "sl":       signal_data.get('sl'),
                "tp1":      signal_data.get('tp1'),
                "armed":    signal_data.get('cf_action') in ('ENTER', 'ENTER_WATCH'),
            }

        d['updated_at'] = int(time.time())
        d['updated_by'] = source
        _save(d)


def write_market_snap(sym: str, state: Dict, source: str = "state_refresh") -> None:
    """
    更新市场感知快照（state_refresh每次运行后调用）
    """
    with _LOCK:
        d = _load()
        sym_key = sym.upper().replace('USDT', '')
        if sym_key in ('BTC', 'ETH'):
            d['market_snap'][sym_key] = {
                "price":     state.get('price'),
                "regime":    state.get('regime'),
                # [Fix 2026-11-28 苏摩111] lsr字段名统一：优先读lsr_long_pct
                "lsr":       state.get('lsr_long_pct') or state.get('lsr_big_pos') or state.get('lsr'),
                "by_oi_30D": state.get('by_oi_30D') or state.get('oi_30d'),
                "pcr_signal":state.get('pcr_signal'),
                "score":     state.get('score'),
                "signal_dir":state.get('signal_dir'),
            }
            d['market_snap']['updated_at'] = int(time.time())
        d['updated_at'] = int(time.time())
        d['updated_by'] = source
        _save(d)


def write_consensus(sym: str, direction: str, score: float,
                    models_agree: int, models_total: int,
                    source: str = "council") -> None:
    """更新多模型共识（AI议会投票结果）"""
    with _LOCK:
        d = _load()
        sym_key = sym.upper().replace('USDT', '')
        if sym_key in d.get('consensus', {}):
            d['consensus'][sym_key] = {
                "dir":          direction.upper(),
                "score":        score,
                "models_agree": models_agree,
                "models_total": models_total,
            }
            d['consensus']['updated_at'] = int(time.time())
        d['updated_at'] = int(time.time())
        d['updated_by'] = source
        _save(d)


def log_push(source: str, content_summary: str, channel: str = "jarvis") -> None:
    """
    记录推送日志（每次推送后调用，防重复 + 感知上下文）
    最多保留最近20条。
    """
    with _LOCK:
        d = _load()
        entry = {
            "ts":      int(time.time()),
            "source":  source,
            "summary": content_summary[:120],
            "channel": channel,
        }
        log = d.get('push_log', [])
        log.insert(0, entry)
        d['push_log'] = log[:20]
        d['updated_at'] = int(time.time())
        _save(d)


def get_context_for_push(source: str = "unknown") -> str:
    """
    生成推送上下文字符串（注入到每个推送的前置说明中）
    
    示例输出：
    [梵天上下文 · SHORT HIGH] BTC/ETH双空共识，OI连续建仓，散户75%多=猎杀燃料
    入场区: BTC $60,795~$61,103 | ETH $1,720~$1,740 | 距上次分析: 23分钟
    """
    d = _load()
    intent = d.get('intent', _DEFAULT['intent'])
    watches = d.get('active_watches', {})
    snap = d.get('market_snap', {})

    direction = intent.get('direction', 'WAIT')
    conviction = intent.get('conviction', 'LOW')
    logic = intent.get('logic', '等待分析')
    age_min = round((time.time() - intent.get('updated_at', 0)) / 60, 1)

    # BTC/ETH价格
    btc_px = snap.get('BTC', {}).get('price')
    eth_px = snap.get('ETH', {}).get('price')
    px_str = ""
    if btc_px: px_str += f"BTC${btc_px:,.0f} "
    if eth_px: px_str += f"ETH${eth_px:,.0f}"

    # 入场区
    watch_parts = []
    for sym, w in watches.items():
        if w.get('armed') and w.get('entry_lo'):
            watch_parts.append(f"{sym} ${w['entry_lo']:,.0f}~${w['entry_hi']:,.0f}")

    lines = [f"[梵天·{direction} {conviction}·{age_min:.0f}分前] {logic}"]
    if px_str: lines.append(f"现价: {px_str.strip()}")
    if watch_parts: lines.append(f"入场区: {' | '.join(watch_parts)}")

    # 最近推送（防重复参考）
    recent_pushes = d.get('push_log', [])[:3]
    if recent_pushes:
        recent_str = " / ".join([f"{p['source']}({round((time.time()-p['ts'])/60)}min前)" for p in recent_pushes])
        lines.append(f"近期推送: {recent_str}")

    return "\n".join(lines)


def get_push_dedup_key(source: str, direction: str, price_level: float = 0) -> str:
    """
    生成防重复key（同source+同方向+同价位区间内不重复推送）
    """
    price_bucket = int(price_level / 100) * 100  # 100美元桶
    return f"{source}_{direction}_{price_bucket}"


def check_push_duplicate(source: str, direction: str,
                          price_level: float = 0,
                          dedup_min: int = 30) -> bool:
    """
    检查是否重复推送（同source+同方向在dedup_min分钟内）
    返回True = 重复，应跳过
    """
    d = _load()
    key = get_push_dedup_key(source, direction, price_level)
    cutoff = time.time() - dedup_min * 60
    for entry in d.get('push_log', []):
        if entry.get('ts', 0) < cutoff:
            break
        if entry.get('source') == source and direction in entry.get('summary', ''):
            return True  # 重复
    return False


# ─── 状态展示 ─────────────────────────────────────────────────────────────────
def print_status() -> None:
    """打印神经总线当前状态（调试用）"""
    import datetime
    d = _load()
    intent = d.get('intent', {})
    snap = d.get('market_snap', {})
    consensus = d.get('consensus', {})

    print("╔══════════════════════════════════════════════════╗")
    print("║           梵天神经总线状态                        ║")
    print("╚══════════════════════════════════════════════════╝")

    age = round((time.time() - intent.get('updated_at', 0)) / 60, 1)
    print(f"\n  全局策略意图: {intent.get('direction','?')} [{intent.get('conviction','?')}] ({age}分钟前)")
    print(f"  BTC偏向: {intent.get('btc_bias','?')}  ETH偏向: {intent.get('eth_bias','?')}")
    print(f"  核心逻辑: {intent.get('logic','?')}")

    print(f"\n  市场快照:")
    for sym in ['BTC', 'ETH']:
        s = snap.get(sym, {})
        if s.get('price'):
            print(f"    {sym}: ${s['price']:,.2f}  regime={s.get('regime','?')}  "
                  f"score={s.get('score','?')}  lsr={s.get('lsr','?')}%多  "
                  f"PCR={s.get('pcr_signal','?')}")

    watches = d.get('active_watches', {})
    print(f"\n  监控价位:")
    for sym, w in watches.items():
        if w.get('entry_lo'):
            armed = "🔥ARMED" if w.get('armed') else "待机"
            print(f"    {sym}: 入场 ${w['entry_lo']:,.0f}~${w['entry_hi']:,.0f}  "
                  f"SL=${w.get('sl',0):,.0f}  TP=${w.get('tp1',0):,.0f}  [{armed}]")

    print(f"\n  多模型共识:")
    for sym in ['BTC', 'ETH']:
        c = consensus.get(sym, {})
        if c.get('dir'):
            agree = c.get('models_agree', 0)
            total = c.get('models_total', 0)
            print(f"    {sym}: {c['dir']}  {agree}/{total}模型同意  score={c.get('score','?')}")

    logs = d.get('push_log', [])
    print(f"\n  推送日志（最近{len(logs)}条）:")
    for entry in logs[:5]:
        ts = datetime.datetime.utcfromtimestamp(entry['ts']).strftime('%H:%M')
        print(f"    [{ts}] {entry['source']:25} {entry['summary'][:60]}")


if __name__ == '__main__':
    print_status()
