#!/usr/bin/env python3
"""
brahma_dream.py — 梵天做梦整理引擎
[设计院封印 2026-11-12 苏摩111]

论文洞见落地: Lance Martin "代理怎么记事：边做边记，做梦整理"
  做梦 = 每次分析完，把raw output(23142字) → LLM提炼 → 写入daily memory + 更新铁律命中统计

核心功能:
  1. 读 auto_analysis_latest.json → 提炼本次分析关键决策点
  2. 铁律命中/未命中统计 → 写入 data/iron_rule_stats.json
  3. 拒绝入场原因分类 → 写入 data/rejection_stats.json
  4. 写 memory/YYYY-MM-DD.md 日志

接入位置: brahma_crontab.txt + brahma_manual_analysis.py分析后自动触发
"""
import json, time, os, re, sys
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).parent.parent
DATA = BASE / 'data'
MEM  = BASE.parent / 'memory'  # /root/.openclaw/workspace/memory/

def _load(f): 
    try: return json.loads(Path(f).read_text())
    except: return {}

def extract_iron_rule_hits(output: str) -> dict:
    """从output提取铁律命中情况"""
    hits = {'iron1_oi': False, 'iron2_breach': False, 'iron4_lsr': False,
            'tri_A': False, 'tri_B': False, 'tri_C': False,
            'rr_ok': False, 'verdict': 'WAIT'}
    
    if '铁律1' in output and '✅' in output[output.find('铁律1'):output.find('铁律1')+30]:
        hits['iron1_oi'] = True
    if '砸穿' in output and '✅' in output[output.find('砸穿'):output.find('砸穿')+20]:
        hits['iron2_breach'] = True
    if 'A[聪明钱' in output and '✅' in output[output.find('A[聪明钱'):output.find('A[聪明钱')+30]:
        hits['tri_A'] = True
    if 'B[清算地图' in output and '✅' in output[output.find('B[清算地图'):output.find('B[清算地图')+30]:
        hits['tri_B'] = True
    if 'C[OI' in output and '✅' in output[output.find('C[OI'):output.find('C[OI')+30]:
        hits['tri_C'] = True
    
    # 提取RR
    rr_m = re.search(r'RR=(\d+\.\d+)', output)
    if rr_m and float(rr_m.group(1)) >= 1.5:
        hits['rr_ok'] = True
    
    # 提取最终裁决
    if 'ENTER' in output: hits['verdict'] = 'ENTER'
    elif 'WATCH' in output: hits['verdict'] = 'WATCH'
    
    return hits

def extract_rejection_reasons(output: str) -> list:
    """提取拒绝入场原因"""
    reasons = []
    reject_section = ''
    if '⚠️ 系统拒绝入场原因' in output:
        start = output.find('⚠️ 系统拒绝入场原因')
        reject_section = output[start:start+300]
    
    for pattern in ['铁律1.*?未触发', '铁律2.*?未', 'RR不足', '三角共振.*?/3']:
        m = re.search(pattern, reject_section)
        if m: reasons.append(m.group(0)[:50])
    return reasons

def update_iron_stats(hits: dict, sym: str):
    """累计铁律命中统计"""
    stats_file = DATA / 'iron_rule_stats.json'
    stats = _load(stats_file)
    if sym not in stats:
        stats[sym] = {'total': 0, 'iron1': 0, 'iron2': 0, 'tri_A': 0,
                      'tri_B': 0, 'tri_C': 0, 'rr_ok': 0, 'enters': 0}
    s = stats[sym]
    s['total'] += 1
    for k in ['iron1_oi','iron2_breach','tri_A','tri_B','tri_C','rr_ok']:
        sk = k.replace('_oi','').replace('_breach','')
        if hits.get(k): s[sk] = s.get(sk,0) + 1
    if hits.get('verdict') == 'ENTER': s['enters'] += 1
    stats[sym] = s
    Path(stats_file).write_text(json.dumps(stats, ensure_ascii=False, indent=2))
    return stats[sym]

def write_dream_log(summary: dict):
    """写入daily memory"""
    MEM.mkdir(parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    log_file = MEM / f'{today}.md'
    
    ts = time.strftime('%H:%M UTC', time.gmtime())
    lines = [f"\n## 🌙 做梦整理 {ts}\n"]
    
    for sym, data in summary.items():
        hits = data.get('hits', {})
        rejections = data.get('rejections', [])
        stats = data.get('stats', {})
        
        lines.append(f"### {sym}")
        lines.append(f"- 裁决: {hits.get('verdict','WAIT')}")
        lines.append(f"- 铁律命中: OI={'✅' if hits.get('iron1_oi') else '❌'} 砸穿={'✅' if hits.get('iron2_breach') else '❌'}")
        lines.append(f"- 三角共振: A={'✅' if hits.get('tri_A') else '❌'} B={'✅' if hits.get('tri_B') else '❌'} C={'✅' if hits.get('tri_C') else '❌'}")
        if rejections:
            lines.append(f"- 拒绝原因: {' | '.join(rejections[:3])}")
        total = stats.get('total', 1)
        iron1_rate = round(stats.get('iron1', 0) / total * 100, 1) if total else 0
        lines.append(f"- 累计分析{total}次 | 铁律1触发率={iron1_rate}% | ENTER={stats.get('enters',0)}次")
    
    with open(log_file, 'a', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return str(log_file)

def run_dream():
    """主入口：做梦整理"""
    al = _load(DATA / 'auto_analysis_latest.json')
    output = al.get('output', '')
    full_reports = al.get('full_reports', {})
    ts_utc = al.get('timestamp', '?')
    
    if not output or len(output) < 100:
        print('[brahma_dream] 无output，跳过', file=sys.stderr)
        return
    
    print(f'[brahma_dream] 开始做梦整理 | {ts_utc} | output={len(output)}字')
    
    # 按标的分割output
    parts = output.split('梵天80维全能力分析')
    summary = {}
    
    for i, sym in enumerate(['BTC','ETH']):
        part = parts[i+1] if i+1 < len(parts) else ''
        if not part: continue
        
        hits = extract_iron_rule_hits(part)
        rejections = extract_rejection_reasons(part)
        stats = update_iron_stats(hits, sym)
        
        summary[sym] = {'hits': hits, 'rejections': rejections, 'stats': stats}
        
        # 更新brahma_state的wiki字段
        state_file = DATA / f'brahma_state_{sym.lower()}.json'
        if state_file.exists():
            try:
                st = json.loads(state_file.read_text())
                st['last_rejection_reasons'] = rejections
                st['last_iron_hits'] = hits
                st['dream_ts'] = time.time()
                tmp = state_file.with_suffix('.dtmp')
                tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2))
                tmp.replace(state_file)
                print(f'[brahma_dream] {sym} wiki字段更新 ✅')
            except Exception as e:
                print(f'[brahma_dream] {sym} wiki更新失败: {e}', file=sys.stderr)
    
    # 写daily memory
    log_path = write_dream_log(summary)
    print(f'[brahma_dream] 写入daily memory: {log_path}')
    
    # 铁律统计推送（P2级，不阻断主流程）
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        import push_hub
        btc_s = summary.get('BTC', {}).get('stats', {})
        eth_s = summary.get('ETH', {}).get('stats', {})
        btc_hits = summary.get('BTC', {}).get('hits', {})
        eth_hits = summary.get('ETH', {}).get('hits', {})
        
        msg = [
            f'🌙 梵天做梦整理 | {ts_utc[:16]}',
            f'BTC: {btc_hits.get("verdict","WAIT")} | '
            f'铁律{"✅" if btc_hits.get("iron1_oi") else "❌"}{"✅" if btc_hits.get("iron2_breach") else "❌"} | '
            f'三角{"✅" if btc_hits.get("tri_A") else "❌"}{"✅" if btc_hits.get("tri_B") else "❌"}{"✅" if btc_hits.get("tri_C") else "❌"}',
            f'ETH: {eth_hits.get("verdict","WAIT")} | '
            f'铁律{"✅" if eth_hits.get("iron1_oi") else "❌"}{"✅" if eth_hits.get("iron2_breach") else "❌"} | '
            f'三角{"✅" if eth_hits.get("tri_A") else "❌"}{"✅" if eth_hits.get("tri_B") else "❌"}{"✅" if eth_hits.get("tri_C") else "❌"}',
            f'累计: BTC {btc_s.get("total",0)}次分析/{btc_s.get("enters",0)}次ENTER | '
            f'ETH {eth_s.get("total",0)}次分析/{eth_s.get("enters",0)}次ENTER',
        ]
        push_hub.push_jarvis('\n'.join(msg), priority='P4', source='dream')
        print('[brahma_dream] 推送完成 ✅')
    except Exception as e:
        print(f'[brahma_dream] 推送失败(不阻断): {e}', file=sys.stderr)
    
    return summary

if __name__ == '__main__':
    run_dream()
