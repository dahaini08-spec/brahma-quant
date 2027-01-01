"""
stock_scheduler.py
美股23小时在线 — 24时点调度主控
接入位置: cron触发 -> 本脚本 -> stock_post_generator -> stock_publisher
用法: python3 stock_scheduler.py --slot <slot_key>
      python3 stock_scheduler.py --slot all   (测试用，不实际发布)
      python3 stock_scheduler.py --status      (查看今日台账)
      python3 stock_scheduler.py --refresh-whitelist  (刷新白名单)
苏摩111 封印版 2026-12-14
"""
import sys
import argparse
from pathlib import Path

# 把stock_square目录加入path
sys.path.insert(0, str(Path(__file__).parent))

from stock_data_fetcher import refresh_whitelist_by_volume
from stock_post_generator import (
    gen_data_snapshot, gen_data_single, gen_data_premarket,
    gen_data_close_recap, gen_evergreen
)
from stock_publisher import publish_post, get_today_summary

# ═══════════════════════════════════════════════
# 24个时点配置表
# slot_key → {type, generator, args}
# ═══════════════════════════════════════════════
SLOT_TABLE = {
    # ─── 数据型帖（12条）────────────────────────
    "data_22:00":   {"type": "data", "gen": lambda: gen_data_single("NVDA", "综合"),      "desc": "NVDA亚盘早报"},
    "data_23:30":   {"type": "data", "gen": lambda: gen_data_single("TSLA", "资金费率"),   "desc": "TSLA资金费率早报"},
    "data_01:00":   {"type": "data", "gen": lambda: gen_data_snapshot(),                   "desc": "全板块Top10速报"},
    "data_13:00":   {"type": "data", "gen": lambda: gen_data_premarket("NVDA"),            "desc": "NVDA开盘前快报"},
    "data_13:30":   {"type": "data", "gen": lambda: gen_data_premarket("TSLA"),            "desc": "TSLA开盘前快报"},
    "data_14:00":   {"type": "data", "gen": lambda: gen_data_single("COIN", "综合"),       "desc": "COIN/MSTR开盘信号"},
    "data_15:00":   {"type": "data", "gen": lambda: gen_data_single("AMD", "盘中"),        "desc": "AMD/NVDA算力双雄盘中"},
    "data_16:00":   {"type": "data", "gen": lambda: gen_data_single("TSLA", "盘中"),       "desc": "TSLA盘中半程追踪"},
    "data_18:00":   {"type": "data", "gen": lambda: gen_data_single("META", "综合"),       "desc": "META/AMZN大型科技盘中"},
    "data_19:30":   {"type": "data", "gen": lambda: gen_data_single("NVDA", "OI"),         "desc": "临近收盘OI变化"},
    "data_20:30":   {"type": "data", "gen": lambda: gen_data_close_recap(),                "desc": "美股收盘复盘"},
    "data_21:30":   {"type": "data", "gen": lambda: gen_data_snapshot(),                   "desc": "隔夜外盘预判"},

    # ─── 常青型帖（8条）— 均匀分布在全天 ────────
    "eg_00:30":     {"type": "evergreen", "gen": lambda: gen_evergreen(0),  "desc": "认知建立"},
    "eg_02:00":     {"type": "evergreen", "gen": lambda: gen_evergreen(1),  "desc": "ETF vs合约"},
    "eg_04:00":     {"type": "evergreen", "gen": lambda: gen_evergreen(2),  "desc": "NVDA逻辑"},
    "eg_06:00":     {"type": "evergreen", "gen": lambda: gen_evergreen(3),  "desc": "TSLA估值"},
    "eg_08:00":     {"type": "evergreen", "gen": lambda: gen_evergreen(4),  "desc": "MSTR逻辑"},
    "eg_10:00":     {"type": "evergreen", "gen": lambda: gen_evergreen(5),  "desc": "COIN逻辑"},
    "eg_11:30":     {"type": "evergreen", "gen": lambda: gen_evergreen(6),  "desc": "23H意义"},
    "eg_12:00":     {"type": "evergreen", "gen": lambda: gen_evergreen(7),  "desc": "交易计划结构"},

    # ─── 观点型帖（4条）— 需要交易员确认后手动触发 ─
    # 调度器不自动触发观点型，由 --slot opinion_* 手动触发（人工审阅后执行）
    "opinion_13:00": {"type": "opinion", "gen": lambda: gen_evergreen(8),  "desc": "开盘前核心押注（人工审阅）"},
    "opinion_16:30": {"type": "opinion", "gen": lambda: gen_evergreen(9),  "desc": "盘中观点更新（人工审阅）"},
    "opinion_20:00": {"type": "opinion", "gen": lambda: gen_evergreen(10), "desc": "收盘后深度复盘（人工审阅）"},
    "opinion_10:00": {"type": "opinion", "gen": lambda: gen_evergreen(11), "desc": "次日前瞻（人工审阅）"},
}


def run_slot(slot_key: str, dry_run: bool = False) -> dict:
    """执行一个时点"""
    if slot_key not in SLOT_TABLE:
        return {"success": False, "reason": f"未知slot: {slot_key}"}

    cfg    = SLOT_TABLE[slot_key]
    ptype  = cfg["type"]
    desc   = cfg["desc"]

    # 观点型必须人工触发，调度器不自动运行
    if ptype == "opinion" and not dry_run:
        print(f"[{slot_key}] 观点型帖需人工审阅后执行: {desc}")
        return {"success": False, "reason": "观点型帖需人工确认"}

    print(f"[{slot_key}] 生成 {desc}...")
    try:
        result = cfg["gen"]()
    except Exception as e:
        return {"success": False, "reason": f"生成异常: {e}"}

    gate_status = "✅ 通过" if result["passed"] else f"❌ {result['reason']}"
    print(f"  五道闸: {gate_status}")

    if dry_run:
        print(f"  [DRY-RUN] 内容预览:\n{result['content'][:300]}...\n")
        return {"success": True, "dry_run": True}

    pub_result = publish_post(
        content=result["content"],
        slot_key=slot_key,
        post_type=ptype,
        gate_passed=result["passed"],
        gate_reason=result.get("reason", ""),
    )
    icon = "✅" if pub_result["success"] else "⚠️"
    print(f"  发布: {icon} status={pub_result['status']} id={pub_result.get('post_id','-')}")
    return pub_result


def main():
    parser = argparse.ArgumentParser(description="美股23小时在线 — 调度主控")
    parser.add_argument("--slot",             help="执行指定时点 slot_key，或 'list' 列出所有")
    parser.add_argument("--dry-run",          action="store_true", help="不实际发布，只预览内容")
    parser.add_argument("--status",           action="store_true", help="查看今日台账")
    parser.add_argument("--refresh-whitelist",action="store_true", help="刷新白名单（每天00:00UTC执行）")
    parser.add_argument("--viral-check",      action="store_true", help="检查异动标的并发布爆款帖")
    parser.add_argument("--weekly-recap",     action="store_true", help="周五收盘复盘帖")
    args = parser.parse_args()

    if args.status:
        print(get_today_summary())
        return

    if args.refresh_whitelist:
        new_wl = refresh_whitelist_by_volume()
        print("白名单已刷新:", new_wl)
        return

    if args.slot == "list":
        print("=== 24时点配置表 ===")
        for k, v in SLOT_TABLE.items():
            print(f"  {k:<20} [{v['type']:<10}] {v['desc']}")
        return

    if args.slot:
        result = run_slot(args.slot, dry_run=args.dry_run)
        sys.exit(0 if result.get("success") else 1)

    if getattr(args, 'viral_check', False):
        run_viral_check()
        return

    if getattr(args, 'weekly_recap', False):
        run_weekly_recap()
        return

    # 无参数：打印帮助
    parser.print_help()


def run_viral_check():
    """
    P2 爆款触发器：检查白名单涨跌 > ±3% 的标的，自动生成爆款钩子帖
    建议cron: 每2小时检查一次（美股交易时段内）
    [梵天400全局保障 2026-12-14 苏摩111]
    """
    from stock_post_generator import gen_viral_hook
    from stock_publisher import publish_post, get_today_summary
    from stock_data_fetcher import get_all_whitelist
    import time

    stocks = get_all_whitelist()
    hot    = [s for s in stocks if abs(s["chg_pct"]) >= 3.0]

    if not hot:
        print(f"[viral_check] 无异动标的（阈值±3%），跳过")
        return

    # 取涨跌幅最大的一只
    hot.sort(key=lambda x: abs(x["chg_pct"]), reverse=True)
    target = hot[0]
    slot_key = f"viral_{target['symbol']}_{int(time.time())}"

    print(f"[viral_check] 发现异动: {target['symbol']} {target['chg_pct']:+.2f}%，生成爆款帖...")
    result = gen_viral_hook(target["symbol"])
    icon   = "✅" if result["passed"] else f"❌ {result['reason']}"
    print(f"  五道闸: {icon}")

    if result["passed"]:
        pub = publish_post(
            content=result["content"],
            slot_key=slot_key,
            post_type="viral",
            gate_passed=True,
            gate_reason="",
        )
        print(f"  发布: {'✅' if pub['success'] else '⚠️'} {pub['status']} id={pub.get('post_id','-')}")
    print(f"  {get_today_summary()}")


def run_weekly_recap():
    """
    周复盘帖（周五收盘后触发）
    [梵天400全局保障 2026-12-14 苏摩111]
    """
    from stock_post_generator import gen_weekly_recap
    from stock_publisher import publish_post
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    if now.weekday() != 4:  # 非周五
        print("[weekly_recap] 非周五，跳过")
        return

    result = gen_weekly_recap()
    slot_key = f"weekly_recap_{now.strftime('%Y%m%d')}"
    print(f"[weekly_recap] 生成... 五道闸: {'✅' if result['passed'] else '❌'}")

    if result["passed"]:
        pub = publish_post(
            content=result["content"],
            slot_key=slot_key,
            post_type="weekly_recap",
            gate_passed=True,
            gate_reason="",
        )
        print(f"  发布: {'✅' if pub['success'] else '⚠️'} {pub.get('status')} id={pub.get('post_id','-')}")


if __name__ == "__main__":
    main()
