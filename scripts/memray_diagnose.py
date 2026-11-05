#!/usr/bin/env python3
"""
[三仓库落地 P0 2026-11-05 苏摩111] Memray内存诊断脚本
彭博开源工具 → 梵天内存热点定位

用法:
    python3 scripts/memray_diagnose.py [--install] [--run] [--report]

流程:
    1. pip install memray
    2. memray run → 采集内存分配
    3. memray flamegraph → 生成可视化报告
"""
import subprocess, sys, os
from pathlib import Path

BASE = Path(__file__).parent.parent
REPORT_DIR = BASE / 'reports'
REPORT_DIR.mkdir(exist_ok=True)

BIN_FILE  = '/tmp/brahma_memray.bin'
HTML_FILE = str(REPORT_DIR / 'brahma_memray_flame.html')

def install():
    print('[memray] 安装中...')
    subprocess.run([sys.executable, '-m', 'pip', 'install', 'memray', '-q'], check=True)
    print('[memray] 安装完成 ✅')

def run_diagnose():
    print('[memray] 开始采集内存... (约60s)')
    cmd = [
        sys.executable, '-m', 'memray', 'run',
        '-o', BIN_FILE, '--force',
        str(BASE / 'scripts/brahma_manual_analysis.py'),
        '--symbols', 'BTC', '--no-push',
    ]
    env = {**os.environ, 'BRAHMA_NO_LLM': '1', 'BRAHMA_NO_PUSH': '1'}
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
    print('[memray] 采集完成:', result.returncode)
    if result.stderr: print(result.stderr[-500:])

def gen_report():
    print('[memray] 生成火焰图...')
    subprocess.run([
        sys.executable, '-m', 'memray', 'flamegraph',
        BIN_FILE, '-o', HTML_FILE, '--force'
    ], check=True)
    print(f'[memray] 报告生成: {HTML_FILE}')
    print(f'[memray] 访问: http://james-bond:8899/reports/brahma_memray_flame.html')

if __name__ == '__main__':
    args = sys.argv[1:]
    if '--install' in args: install()
    if '--run' in args: run_diagnose()
    if '--report' in args: gen_report()
    if not args:
        print('用法: python3 scripts/memray_diagnose.py --install --run --report')
        print('  --install  安装memray')
        print('  --run      采集内存（约60s）')
        print('  --report   生成火焰图HTML')
