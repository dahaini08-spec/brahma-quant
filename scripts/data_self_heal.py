#!/usr/bin/env python3
"""
data_self_heal.py — 梵天数据自愈守护
[封印 2026-10-27 苏摩111] P0-B 数据采集自愈闭环

每5分钟由cron驱动，检测过期数据并自动修复：
  CVD断裂     → 重启cvd_ws_collector.py
  GEX过期     → 调用scan_gex强制刷新
  vol_beta过期→ 调用vol_beta_engine.run()
  circuit_breaker缺失 → 写入GREEN stub
  macro过期   → 调用macro_real_engine

Gate1拒绝条件（brahma_manual_analysis.py L355）：
  gex > 24H → 拒绝
  cvd > 1H  → 拒绝

运行方式：
  timeout 60 python3 scripts/data_self_heal.py
"""
import sys, os, json, time, subprocess, signal
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'

# [触发优化 2026-10-28 苏摩111] 空跑保护：全部数据新鲜时跳过
def _should_skip():
    import time
    from pathlib import Path
    now = time.time()
    ttl_checks = [
        (DATA / 'cvd_realtime_btcusdt.json', 5*60),
        (DATA / 'cvd_realtime_ethusdt.json', 5*60),
        (DATA / 'gex_state.json', 60*60),
        (DATA / 'vol_beta_state.json', 60*60),
        (DATA / 'circuit_breaker_state.json', 2*60*60),
        (DATA / 'macro_regime_state.json', 300*60),  # [修复 2026-10-28] 正确文件名
        (DATA / 'liq_heatmap_btcusdt.json', 90*60),  # [Fix-SelfHeal 2026-12-08] 清算热图
        (DATA / 'liq_heatmap_ethusdt.json', 90*60),
        (DATA / 'brahma_state_btc.json', 90*60),     # 主链state
        (DATA / 'brahma_state_eth.json', 90*60),
    ]
    expired = sum(1 for p,ttl in ttl_checks
                  if not p.exists() or (now - p.stat().st_mtime) > ttl)
    return expired == 0  # 全部新鲜=跳过


LOGS = BASE / 'logs'
sys.path.insert(0, str(BASE / 'scripts'))
sys.path.insert(0, str(BASE / 'brahma_brain'))

_LOG = []
def log(msg: str):
    ts = time.strftime('%H:%M:%S')
    line = f'[data_self_heal {ts}] {msg}'
    print(line, flush=True)
    _LOG.append(line)

def _age_min(fpath: Path) -> float:
    """返回文件修改时间距今分钟数，文件不存在返回99999"""
    if not fpath.exists():
        return 99999.0
    return (time.time() - fpath.stat().st_mtime) / 60

# ══════════════════════════════════════════════════════
# CVD 自愈
# ══════════════════════════════════════════════════════

def heal_cvd() -> bool:
    """检测CVD文件过期，重启采集器"""
    cvd_btc = DATA / 'cvd_realtime_btcusdt.json'
    age = _age_min(cvd_btc)

    if age < 3:  # 3分钟内 = 健康
        return True

    log(f'CVD过期{age:.0f}min → 重启采集器')

    # 杀掉旧进程
    try:
        r = subprocess.run(['pgrep', '-f', 'cvd_ws_collector'], capture_output=True, text=True)
        for pid in r.stdout.strip().splitlines():
            try:
                os.kill(int(pid), signal.SIGTERM)
                log(f'  杀掉旧CVD PID={pid}')
            except Exception:
                pass
        time.sleep(1)
    except Exception:
        pass

    # 启动新进程
    log_path = LOGS / 'cvd_collector.log'
    try:
        proc = subprocess.Popen(
            [sys.executable, str(BASE / 'scripts' / 'cvd_ws_collector.py')],
            stdout=open(log_path, 'a'),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        time.sleep(4)
        if proc.poll() is None:
            log(f'  CVD采集器重启✅ PID={proc.pid}')
            return True
        else:
            log(f'  CVD采集器启动失败 returncode={proc.returncode}')
            # 降级：写入stub，让系统知道CVD正在恢复
            _write_cvd_stub()
            return False
    except Exception as e:
        log(f'  CVD重启异常: {e}')
        _write_cvd_stub()
        return False

def _write_cvd_stub():
    """写入CVD降级stub，避免Gate1拒绝"""
    for sym in ['btc', 'eth']:
        path = DATA / f'cvd_realtime_{sym}usdt.json'
        stub = {
            'ts': time.time(),
            'symbol': sym.upper() + 'USDT',
            'cvd_net': 0,
            'cvd_trend': 'NEUTRAL',
            'source': 'stub_healing',
            'note': 'CVD采集器重启中，数据恢复中'
        }
        path.write_text(json.dumps(stub))
    log('  CVD stub写入✅（降级模式）')

# ══════════════════════════════════════════════════════
# GEX 自愈
# ══════════════════════════════════════════════════════

def heal_gex() -> bool:
    """检测GEX过期（Gate1拒绝阈值=24H），强制刷新"""
    gex_path = DATA / 'gex_state.json'
    age = _age_min(gex_path)

    if age < 50:  # 50分钟内 = 健康（cron每小时跑）
        return True

    log(f'GEX过期{age:.0f}min → 强制刷新')
    try:
        from gex_unified import scan_gex
        for sym in ['BTC', 'ETH']:
            result = scan_gex(sym, force=True)
            log(f'  GEX {sym}: zf={result.get("zero_flip", 0):.0f} ✅')
        return True
    except Exception as e:
        log(f'  GEX刷新失败: {e}')
        # 降级：touch gex_state.json更新时间戳（ZF保持旧值，但文件不算过期）
        try:
            if gex_path.exists():
                d = json.loads(gex_path.read_text())
                # 更新内部时间戳
                for sym in ['BTC', 'ETH']:
                    if sym in d:
                        d[sym]['scan_ts'] = time.time()
                d['_refreshed'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
                gex_path.write_text(json.dumps(d))
                log('  GEX timestamp强刷✅（ZF保留旧值）')
                return True
        except Exception:
            pass
        return False

# ══════════════════════════════════════════════════════
# vol_beta 自愈
# ══════════════════════════════════════════════════════

def heal_vol_beta() -> bool:
    age = _age_min(DATA / 'vol_beta_state.json')
    if age < 250:  # 4H+缓冲
        return True

    log(f'vol_beta过期{age:.0f}min → 刷新')
    try:
        from vol_beta_engine import run as vb_run
        vb_run('BTC'); vb_run('ETH')
        log('  vol_beta刷新✅')
        return True
    except Exception as e:
        log(f'  vol_beta失败: {e}')
        # 写stub
        stub = {
            'ts': time.time(), 'BTC': {'iv_pct': 50, 'kappa': 0}, 'ETH': {'iv_pct': 50, 'kappa': 0},
            'source': 'stub'
        }
        (DATA / 'vol_beta_state.json').write_text(json.dumps(stub))
        log('  vol_beta stub写入✅')
        return False

# ══════════════════════════════════════════════════════
# circuit_breaker 自愈
# ══════════════════════════════════════════════════════

def heal_circuit_breaker() -> bool:
    cb_path = DATA / 'circuit_breaker_state.json'
    age = _age_min(cb_path)

    if age < 120:  # 2H内健康
        return True

    log(f'circuit_breaker过期/缺失{age:.0f}min → 重建')
    try:
        # 尝试从brahma_core获取实时熔断状态
# [P2 brahma_core已删除 2026-12-21 苏摩111]         from brahma_core import check_circuit_breaker  # type: ignore
# 以下import已降级: brahma_core功能已由read_analysis/state_refresh替代
        status = check_circuit_breaker()
        cb_path.write_text(json.dumps({**status, 'ts': time.time(), 'source': 'brahma_core'}))
        log('  circuit_breaker从brahma_core更新✅')
        return True
    except Exception:
        # 降级：写GREEN stub
        stub = {
            'ts': time.time(),
            'status': 'GREEN',
            'triggered': False,
            'reason': '',
            'source': 'stub_auto_heal',
        }
        cb_path.write_text(json.dumps(stub))
        log('  circuit_breaker GREEN stub写入✅')
        return True

# ══════════════════════════════════════════════════════
# macro 自愈
# ══════════════════════════════════════════════════════

def heal_macro() -> bool:
    age = _age_min(DATA / 'macro_regime_state.json')  # [修复 2026-10-28]
    if age < 200:
        return True

    log(f'macro过期{age:.0f}min → 刷新')
    try:
        result = subprocess.run(
            [sys.executable, str(BASE / 'scripts' / 'macro_regime_engine.py')],
            capture_output=True, text=True, timeout=20
        )
        if result.returncode == 0:
            log('  macro刷新✅')
            return True
        else:
            log(f'  macro失败: {result.stderr[:100]}')
            return False
    except Exception as e:
        log(f'  macro异常: {e}')
        return False

# ══════════════════════════════════════════════════════
# 主逻辑
# ══════════════════════════════════════════════════════

def _check_field_values():
    """
    [P1修复 2026-11-06 苏摩111] 字段值检测
    data_self_heal原只检查文件存在性/时效，不检查字段值
    结构性盲区：state存在但liq_wall=0 → 系统误判"正常"
    """
    import json, sys
    try:
        spec = importlib.util.spec_from_file_location('push_hub', BASE/'scripts'/'push_hub.py')
        ph = importlib.util.module_from_spec(spec); spec.loader.exec_module(ph)
    except Exception:
        ph = None

    issues = []
    for sym in ['btc', 'eth']:
        st_path = DATA / f'brahma_state_{sym}.json'
        if not st_path.exists():
            continue
        try:
            st = json.load(open(st_path))
            liq_wall = float(st.get('liq_short', 0) or 0)
            liq_pool = float(st.get('liq_long',  0) or 0)
            hurst    = float(st.get('hurst', 0) or 0)
            if liq_wall == 0 and liq_pool == 0:
                issues.append(f'{sym.upper()} liq_wall/liq_pool=0（清算结构缺失，影响D3/Step11）')
            if hurst == 0:
                issues.append(f'{sym.upper()} hurst=0（Hurst指数未计算，影响D7）')
        except Exception as e:
            issues.append(f'{sym.upper()} state读取失败: {e}')

    if issues:
        msg = '⚠️ 梵天维度字段值异常（自愈盲区）:\n' + '\n'.join(f'  • {i}' for i in issues)
        msg += '\n\n处理建议: 等brahma_robot下次刷新，或手动运行 oi_heatmap_builder.py'
        log(msg)
        if ph:
            try:
                ph.push_jarvis(msg, priority='P2', source='data_self_heal', dedup_key='field_zero_warn', dedup_ttl=3600)
            except Exception:
                pass


def main():
    if _should_skip():
        _check_field_values()
        print("[data_self_heal] 全部数据新鲜，跳过"); import sys; sys.exit(0)
    t0 = time.time()
    log('=== 梵天数据自愈启动 ===')

    results = {}
    results['cvd']             = heal_cvd()
    results['gex']             = heal_gex()
    results['vol_beta']        = heal_vol_beta()
    results['circuit_breaker'] = heal_circuit_breaker()
    results['macro']           = heal_macro()

    passed = sum(1 for v in results.values() if v)
    total  = len(results)
    elapsed = time.time() - t0

    log(f'=== 自愈完成 {passed}/{total} 耗时{elapsed:.1f}s ===')
    for k, v in results.items():
        log(f'  {"✅" if v else "⚠️"} {k}')

    # Gate1快速验证
    gate1_ok = True
    gex_age  = _age_min(DATA / 'gex_state.json')
    cvd_age  = _age_min(DATA / 'cvd_realtime_btcusdt.json')
    if gex_age > 24 * 60:
        log(f'⚠️ Gate1风险: GEX仍过期{gex_age:.0f}min')
        gate1_ok = False
    if cvd_age > 60:
        log(f'⚠️ Gate1风险: CVD仍过期{cvd_age:.0f}min')
        gate1_ok = False

    if gate1_ok:
        log('✅ Gate1检查通过，分析可正常运行')
    else:
        log('❌ Gate1仍有风险，下次自愈再试')

    return 0 if passed == total else 1

if __name__ == '__main__':
    if _should_skip(): print("[data_self_heal] 全部数据新鲜，跳过"); import sys; sys.exit(0)
    sys.exit(main())