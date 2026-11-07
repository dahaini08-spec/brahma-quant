"""
report_gen.py — 交通灯报告生成
对标 Cloudflare security-audit-skill/VALIDATION-AND-REPORTING.md
2026-11-07 苏摩111

输出格式：
  - generate_report() → dict  (与 report-schema.json 对齐的扩展格式)
  - print_summary()   → None  (终端彩色摘要)
  - findings.json     — 写入由 brahma_360.py 负责
"""

from __future__ import annotations
import time


# ══════════════════════════════════════════════════════════════════════════════
# Traffic Light 评分逻辑
# ══════════════════════════════════════════════════════════════════════════════
def _traffic_light(high: int, medium: int, low: int) -> str:
    if high > 0:
        return '🔴 RED'
    if medium > 0:
        return '🟡 YELLOW'
    return '🟢 GREEN'


def _severity_counts(confirmed: list) -> dict:
    counts = {'HIGH': 0, 'MEDIUM': 0, 'LOW': 0}
    for f in confirmed:
        sev = f.get('severity', f.get('severity_label', 'LOW'))
        counts[sev] = counts.get(sev, 0) + 1
    return counts


# ══════════════════════════════════════════════════════════════════════════════
# 主报告生成
# ══════════════════════════════════════════════════════════════════════════════
def generate_report(
    findings: dict,
    recon: dict,
    timestamp: str,
    rules_count: int = 0,
) -> dict:
    """
    生成结构化安全报告。
    对标 Cloudflare report-schema.json，同时包含梵天专属元数据。
    """
    confirmed = findings.get('confirmed', [])
    needs_val = findings.get('needs_validation', [])
    rejected = findings.get('rejected', [])

    sev = _severity_counts(confirmed)
    tl = _traffic_light(sev['HIGH'], sev['MEDIUM'], sev['LOW'])

    # ── 核心摘要 ─────────────────────────────────────────────────────────
    summary = {
        'traffic_light': tl,
        'HIGH': sev['HIGH'],
        'MEDIUM': sev['MEDIUM'],
        'LOW': sev['LOW'],
        'NEEDS_VALIDATION': len(needs_val),
        'REJECTED': len(rejected),
        'TOTAL_CONFIRMED': len(confirmed),
    }

    # ── Top Issues (前5个confirmed，按severity排序) ───────────────────────
    sev_order = {'HIGH': 0, 'MEDIUM': 1, 'LOW': 2}
    top_issues = sorted(
        confirmed,
        key=lambda x: sev_order.get(x.get('severity', x.get('severity_label', 'LOW')), 2)
    )[:5]

    top_issue_list = []
    for issue in top_issues:
        sev_label = issue.get('severity', issue.get('severity_label', 'LOW'))
        icon = {'HIGH': '🔴', 'MEDIUM': '🟡', 'LOW': '🟢'}.get(sev_label, '⚪')
        top_issue_list.append({
            'icon': icon,
            'rule_id': issue.get('rule_id', ''),
            'name': issue.get('name', ''),
            'severity': sev_label,
            'hit_count': issue.get('hit_count', 0),
            'impact': issue.get('impact', ''),
            'fix': issue.get('fix', ''),
            'sample_file': issue['hits'][0]['file'] if issue.get('hits') else '',
            'sample_line': issue['hits'][0]['line'] if issue.get('hits') else 0,
        })

    # ── 完整报告结构 ─────────────────────────────────────────────────────
    report = {
        'meta': {
            'tool': 'brahma-360',
            'version': '1.0.0',
            'based_on': 'cloudflare/security-audit-skill',
            'method': '6-phase: recon → hunting → validation → output → verify → report',
            'timestamp': timestamp,
            'target': 'trading-system',
            'files_scanned': recon.get('file_count', 0),
            'rules': rules_count,
        },
        'summary': summary,
        'top_issues': top_issue_list,
        'findings': {
            'confirmed': _serialize_findings(confirmed),
            'needs_validation': _serialize_findings(needs_val),
            'rejected': _serialize_findings(rejected),
        },
        'architecture': {
            'core_modules': recon.get('core_modules', {}),
            'external_apis': recon.get('external_apis', [])[:10],
            'trust_boundaries': recon.get('trust_boundaries', []),
            'file_count': recon.get('file_count', 0),
        },
    }

    return report


def _serialize_findings(findings: list) -> list:
    """序列化findings列表，确保JSON安全"""
    result = []
    for f in findings:
        entry = {}
        for k, v in f.items():
            if isinstance(v, list):
                entry[k] = v
            elif isinstance(v, dict):
                entry[k] = v
            else:
                entry[k] = v
        result.append(entry)
    return result


# ══════════════════════════════════════════════════════════════════════════════
# 终端摘要输出
# ══════════════════════════════════════════════════════════════════════════════
def print_summary(report: dict, elapsed: float = 0.0) -> None:
    """打印交通灯格式的终端摘要"""
    s = report['summary']
    meta = report['meta']
    tl = s['traffic_light']

    sep = '=' * 58
    print(f'\n  {sep}')
    print(f'  梵天360 安全扫描结果')
    print(f'  {sep}')
    print(f'  状态:  {tl}')
    print(f'  时间:  {meta["timestamp"]}  ({elapsed:.1f}s)')
    print(f'  文件:  {meta["files_scanned"]}个  规则: {meta["rules"]}条')
    print(f'  {sep}')
    print(f'  🔴 HIGH   = {s["HIGH"]}')
    print(f'  🟡 MEDIUM = {s["MEDIUM"]}')
    print(f'  🟢 LOW    = {s["LOW"]}')
    print(f'  ⚠️  需验证 = {s["NEEDS_VALIDATION"]}')
    print(f'  ✅ 已排除 = {s["REJECTED"]}')
    print(f'  {sep}')

    top = report.get('top_issues', [])
    if top:
        print(f'  📋 已确认漏洞:')
        for issue in top:
            hits = issue.get('hit_count', 0)
            print(f'     {issue["icon"]} [{issue["rule_id"]}] {issue["name"]}')
            print(f'        命中: {hits}处  示例: {issue["sample_file"]}:{issue["sample_line"]}')
            if issue.get('impact'):
                print(f'        影响: {issue["impact"][:70]}')
            if issue.get('fix'):
                print(f'        修复: {issue["fix"][:70]}')

    if s['NEEDS_VALIDATION'] > 0:
        print(f'  {sep}')
        nv = report['findings']['needs_validation']
        print(f'  ⚠️  待验证项 ({len(nv)}):')
        for item in nv[:3]:
            print(f'     [{item.get("rule_id", "?")}] {item.get("name", "")}  ({item.get("hit_count", 0)}处)')
            print(f'        {item.get("unresolved", "")[:80]}')

    print(f'  {sep}')
    print(f'  📄 完整报告: brahma_360/findings.json')
    print(f'  {sep}\n')
