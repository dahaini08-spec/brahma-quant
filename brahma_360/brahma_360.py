#!/usr/bin/env python3
"""
brahma_360.py — 梵天360全自动代码安全检测
基于Cloudflare security-audit-skill六阶段方法论
2026-11-07 苏摩111

接入位置：standalone CLI / cron job / import from scripts/
用法:
  python brahma_360.py                          # 扫描 trading-system/
  python brahma_360.py --output /tmp/out.json   # 自定义输出路径
  python brahma_360.py --push                   # 扫描后自动推送摘要(Binance Square)
"""

import argparse
import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).parent.parent          # trading-system/
SKILL_DIR = BASE / '.agents/skills/security-audit'
OUTPUT_DIR = Path(__file__).parent           # brahma_360/

# ─── 子模块导入（graceful fallback 若子模块未就绪）──────────────────────────
try:
    from brahma_360.attack_rules import BRAHMA_ATTACK_RULES, validate_candidate
except ImportError:
    from attack_rules import BRAHMA_ATTACK_RULES, validate_candidate

try:
    from brahma_360.report_gen import generate_report, print_summary
except ImportError:
    from report_gen import generate_report, print_summary


# ══════════════════════════════════════════════════════════════════════════════
# Phase 1: Reconnaissance — 架构侦察
# 对标 .agents/skills/security-audit/RECONNAISSANCE.md
# ══════════════════════════════════════════════════════════════════════════════
def phase1_reconnaissance() -> dict:
    """
    扫描系统架构：
    - 活跃Python文件总数
    - 核心模块行数（作为复杂度/攻击面代理指标）
    - 外部API域名（信任边界）
    - 检测到的信任边界类型
    """
    import re

    result: dict = {
        'phase': 'reconnaissance',
        'files': [],
        'core_modules': {},
        'external_apis': [],
        'trust_boundaries': [],
        'file_count': 0,
    }

    # 扫描所有活跃Python文件（排除archive/venv/__pycache__/wheelhouse）
    EXCLUDE_DIRS = {'archive', '__pycache__', 'venv', 'wheelhouse',
                    '.git', 'node_modules', 'pip_cache', 'brahma_quant.egg-info',
                    'brahma_360'}  # exclude self to prevent self-scan false positives
    py_files = []
    for f in BASE.rglob('*.py'):
        parts = set(f.parts)
        if not parts.intersection(EXCLUDE_DIRS):
            py_files.append(f)

    result['files'] = [str(f.relative_to(BASE)) for f in py_files]
    result['file_count'] = len(py_files)

    # 核心模块规模（按梵天宪法优先级排序）
    CORE_MODULES = [
        'scripts/brahma_full_analysis.py',
        'scripts/brahma_state_refresh.py',
        'brahma_brain/brahma_core.py',
        'scripts/market_snapshot.py',
        'brahma_flow_orchestrator.py',
        'brahma_gate.py',
        'scripts/ta_engine.py',
        'scripts/hcme_engine.py',
    ]
    for fname in CORE_MODULES:
        p = BASE / fname
        if p.exists():
            try:
                lines = len(p.read_text(errors='ignore').split('\n'))
                result['core_modules'][fname] = lines
            except Exception:
                pass

    # 外部API域名扫描（前150个文件）
    API_RE = re.compile(r'https?://([a-zA-Z0-9.\-]+)')
    seen_apis: set = set()
    for f in py_files[:150]:
        try:
            content = f.read_text(errors='ignore')
            for m in API_RE.finditer(content):
                seen_apis.add(m.group(1))
        except Exception:
            pass
    result['external_apis'] = sorted(seen_apis)[:30]

    # 信任边界类型推断
    boundaries = []
    if any('binance' in a for a in result['external_apis']):
        boundaries.append('Binance API (外部交易所)')
    if any('openai' in a or 'openrouter' in a for a in result['external_apis']):
        boundaries.append('LLM API (AI服务)')
    if any('telegram' in a for a in result['external_apis']):
        boundaries.append('Telegram Bot (消息推送)')
    if (BASE / 'brahma_mcp_server.py').exists():
        boundaries.append('MCP Server (工具调用协议)')
    if (BASE / 'web').exists():
        boundaries.append('Web Dashboard (HTTP)')
    result['trust_boundaries'] = boundaries

    return result


# ══════════════════════════════════════════════════════════════════════════════
# Phase 2: Coverage-led Hunting — 覆盖率驱动猎取
# 对标 ATTACK-CLASSES.md + 梵天专属规则
# ══════════════════════════════════════════════════════════════════════════════
def phase2_hunting(recon_result: dict) -> list:
    """
    对每条攻击规则全库扫描，返回候选漏洞列表。
    使用 BRAHMA_ATTACK_RULES 中的正则模式，每条规则独立扫描。
    """
    import re

    candidates = []
    files = [BASE / f for f in recon_result['files']]

    for rule_id, rule in BRAHMA_ATTACK_RULES.items():
        hits = []
        pattern = re.compile(rule['pattern'], re.MULTILINE | re.DOTALL
                             if rule.get('multiline') else re.MULTILINE)

        for fpath in files:
            try:
                content = fpath.read_text(errors='ignore')
                lines = content.split('\n')
                for i, line in enumerate(lines):
                    if re.search(rule['pattern'], line):
                        hits.append({
                            'file': str(fpath.relative_to(BASE)),
                            'line': i + 1,
                            'snippet': line.strip()[:120],
                        })
            except Exception:
                pass

        if hits:
            candidates.append({
                'rule_id': rule_id,
                'name': rule['name'],
                'severity': rule['severity'],
                'cwe': rule['cwe'],
                'cf_class': rule['cf_class'],
                'description': rule.get('description', ''),
                'hit_count': len(hits),
                'hits': hits[:10],   # 最多10个样本
                'total_hits': len(hits),
            })

    return candidates


# ══════════════════════════════════════════════════════════════════════════════
# Phase 3: Candidate Validation — 独立验证
# 对标 VALIDATION-AND-REPORTING.md
# ══════════════════════════════════════════════════════════════════════════════
def phase3_validation(candidates: list) -> dict:
    """
    独立验证：对每个候选漏洞调用 attack_rules.validate_candidate()
    返回 {confirmed, needs_validation, rejected}
    """
    confirmed = []
    needs_validation = []
    rejected = []

    for c in candidates:
        verdict, enriched = validate_candidate(c, BASE)
        if verdict == 'confirmed':
            confirmed.append(enriched)
        elif verdict == 'needs_validation':
            needs_validation.append(enriched)
        else:
            rejected.append(enriched)

    return {
        'confirmed': confirmed,
        'needs_validation': needs_validation,
        'rejected': rejected,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Phase 4–6: Output / Verification / Reporting
# ══════════════════════════════════════════════════════════════════════════════
def run_brahma_360(output_path: Path | None = None, push: bool = False) -> dict:
    """梵天360主入口 — 6阶段编排"""
    ts_start = time.time()
    now_str = time.strftime('%Y-%m-%d %H:%M UTC')
    print(f'🔍 梵天360 启动  [{now_str}]')

    # ── Phase 1 ──────────────────────────────────────────
    print('  [1/6] 架构侦察...')
    recon = phase1_reconnaissance()
    print(f'       文件: {recon["file_count"]}  外部API域: {len(recon["external_apis"])}  信任边界: {len(recon["trust_boundaries"])}')

    # ── Phase 2 ──────────────────────────────────────────
    print('  [2/6] 覆盖率驱动猎取...')
    candidates = phase2_hunting(recon)
    print(f'       命中规则: {len(candidates)}/{len(BRAHMA_ATTACK_RULES)}  候选总数: {sum(c["total_hits"] for c in candidates)}处')

    # ── Phase 3 ──────────────────────────────────────────
    print('  [3/6] 独立验证...')
    findings = phase3_validation(candidates)
    c_cnt = len(findings['confirmed'])
    nv_cnt = len(findings['needs_validation'])
    r_cnt = len(findings['rejected'])
    print(f'       confirmed={c_cnt}  needs_validation={nv_cnt}  rejected={r_cnt}')

    # ── Phase 4: 写 findings.json ─────────────────────────
    print('  [4/6] 生成结构化报告...')
    report = generate_report(findings, recon, now_str,
                             rules_count=len(BRAHMA_ATTACK_RULES))

    if output_path is None:
        output_path = OUTPUT_DIR / 'findings.json'
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f'       → {output_path}')

    # ── Phase 5: 验证报告合规 ─────────────────────────────
    print('  [5/6] 验证报告格式...')
    _verify_report(report)

    # ── Phase 6: 摘要输出 ────────────────────────────────
    print('  [6/6] 输出摘要...')
    elapsed = time.time() - ts_start
    print_summary(report, elapsed)

    # ── 可选推送 ─────────────────────────────────────────
    if push:
        _push_summary(report)

    return report


def _verify_report(report: dict) -> None:
    """基本格式验证（离线，不依赖外部工具）"""
    required_keys = {'meta', 'summary', 'findings', 'architecture'}
    missing = required_keys - set(report.keys())
    if missing:
        print(f'       ⚠️  报告缺少字段: {missing}')
    else:
        print('       ✅ 报告格式验证通过')


def _push_summary(report: dict) -> None:
    """推送摘要到Binance Square（使用TOOLS.md中配置的SQUARE_KEY_0）"""
    try:
        import urllib.request
        s = report['summary']
        tl = s['traffic_light']
        text = (
            f"🔍 梵天360 安全扫描报告\n"
            f"状态: {tl}\n"
            f"🔴HIGH={s['HIGH']}  🟡MEDIUM={s['MEDIUM']}  🟢LOW={s['LOW']}\n"
            f"扫描文件: {report['architecture']['file_count']}  "
            f"规则: {report['meta']['rules']}\n"
            f"梵天量化系统 | 自动安全审计"
        )
        # 实际推送需要从环境变量/配置读取KEY，此处为stub
        # TODO: 接入 square_post skill
        print(f'       📤 推送摘要 (stub): {text[:60]}...')
    except Exception as e:
        print(f'       ❌ 推送失败: {e}')


# ══════════════════════════════════════════════════════════════════════════════
# CLI 入口
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description='梵天360 — 全自动代码安全检测 (基于Cloudflare security-audit-skill)'
    )
    parser.add_argument('--output', '-o', type=Path, default=None,
                        help='输出JSON路径 (默认: brahma_360/findings.json)')
    parser.add_argument('--push', action='store_true',
                        help='扫描完成后推送摘要到Binance Square')
    parser.add_argument('--json-only', action='store_true',
                        help='静默模式，仅输出JSON到stdout')
    args = parser.parse_args()

    if args.json_only:
        # 重定向所有print到stderr
        import io
        _old_stdout = sys.stdout
        sys.stdout = sys.stderr
        report = run_brahma_360(output_path=args.output, push=args.push)
        sys.stdout = _old_stdout
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        report = run_brahma_360(output_path=args.output, push=args.push)
        # 退出码：HIGH漏洞→2, MEDIUM→1, 无→0
        s = report['summary']
        if s.get('HIGH', 0) > 0:
            sys.exit(2)
        elif s.get('MEDIUM', 0) > 0:
            sys.exit(1)
        else:
            sys.exit(0)
