"""命令行入口（约定：cli 只做参数解析与展示，业务在 services）。

第二期：
  deepsky verify                初始化/检查数据根、数据库迁移与随包资源
  deepsky plan                  生成周/月计划（默认 dry-run，--apply 落库）
  deepsky import                递归导入素材，可附外部筛片清单
  deepsky channels              查看目标×通道进度，可导出 CSV
"""
from __future__ import annotations

import argparse
import calendar
import csv
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import __version__
from ..app.paths import DataRoots, default_resources
from ..data import Database

_REQUIRED_RESOURCES = (
    "catalogs/messier.csv",
    "profiles/seestar-s50.yaml",
    "rule_tables/exposure_rules.yaml",
    "rules/filter_alias.yaml",
)

_CSV_COLUMNS = (
    "target_id", "designation", "common_name", "channel", "ideal_h",
    "accumulated_h", "gap_minutes", "last_shot_date", "ideal_source", "note",
)


def _schema_report(db: Database) -> tuple[list[tuple[str, bool]], int]:
    conn = db.conn

    def table_exists(name: str, kind: str = "table") -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type=? AND name=?", (kind, name)
        ).fetchone()
        return row is not None

    def columns(table: str) -> set[str]:
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    checks = [
        ("表 target_channel", table_exists("target_channel")),
        ("视图 v_channel_progress", table_exists("v_channel_progress", "view")),
        ("frame.gain", "gain" in columns("frame")),
        ("frame.binning", "binning" in columns("frame")),
        ("frame.target_id", "target_id" in columns("frame")),
        ("frame.panel", "panel" in columns("frame")),
        ("plan_slot.filter", "filter" in columns("plan_slot")),
        ("session.night_date", "night_date" in columns("session")),
    ]
    return checks, db.current_version()


def cmd_verify(args) -> int:
    roots = DataRoots.resolve(args.data_root)
    created = roots.ensure()

    resources_dir = Path(args.resources) if args.resources else default_resources()
    resource_checks = [
        (rel, (resources_dir / rel).is_file()) for rel in _REQUIRED_RESOURCES
    ]

    db = Database(roots.library_db)
    try:
        applied = db.migrate()
        schema_checks, version = _schema_report(db)
    finally:
        db.close()

    ok = all(v for _, v in resource_checks) and all(v for _, v in schema_checks)

    if args.json:
        print(json.dumps({
            "version": __version__,
            "python": sys.version.split()[0],
            "data_root": str(roots.root),
            "database": str(roots.library_db),
            "schema_version": version,
            "applied_migrations": applied,
            "directories": [str(p) for p in created],
            "resources": {rel: v for rel, v in resource_checks},
            "schema": {name: v for name, v in schema_checks},
            "ok": ok,
        }, ensure_ascii=False, indent=2))
    else:
        print(f"DeepSky Studio {__version__} · verify")
        print(f"Python: {sys.version.split()[0]}")
        print(f"数据根: {roots.root}")
        print(f"数据库: {roots.library_db}")
        if applied:
            print(f"本次应用迁移: {', '.join(f'{v:04d}' for v in applied)}")
        print(f"schema_version: {version}")
        print(f"\n目录树: {len(created)} 个固定目录已就绪")
        print(f"资源目录: {resources_dir}")
        for rel, exists in resource_checks:
            print(f"  [{'ok' if exists else '缺失'}] {rel}")
        print("数据库结构:")
        for name, exists in schema_checks:
            print(f"  [{'ok' if exists else '缺失'}] {name}")
        print(f"\n结果: {'OK' if ok else 'FAILED'}")
    return 0 if ok else 1


# --- 公共装配 ---
def _build_container(args):
    roots = DataRoots.resolve(args.data_root)
    roots.ensure()
    from ..app.composition import build_container
    return roots, build_container(roots.library_db, resources_dir=args.resources)


def _seed(container, args) -> int:
    from ..app.bootstrap import SiteSpec, seed_catalogs, seed_device, seed_site

    site_id = seed_site(container, SiteSpec(
        name=args.site_name, lat=args.lat, lon=args.lon,
        elevation_m=args.elev, bortle=args.bortle, timezone=args.tz,
    ), site_id=1)
    profile = (Path(args.profile) if args.profile
               else container.resources_dir / "profiles" / f"{args.device}.yaml")
    seed_device(container, profile, site_id)
    seed_catalogs(container, args.catalog or [])
    return site_id


def _parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def _plan_window(args) -> tuple[date, int, str]:
    if args.month:
        try:
            year, month = (int(x) for x in args.month.split("-", 1))
            start = date(year, month, 1)
        except (TypeError, ValueError) as exc:
            raise ValueError("--month 格式应为 YYYY-MM") from exc
        return start, calendar.monthrange(year, month)[1], f"{year:04d}-{month:02d}"
    if args.week:
        try:
            start = _parse_date(args.week)
        except ValueError as exc:
            raise ValueError("--week 格式应为 YYYY-MM-DD") from exc
    else:
        today = date.today()
        start = today - timedelta(days=today.weekday())
    return start, max(1, args.nights), f"{start.isoformat()} 起 {max(1, args.nights)} 晚"


def cmd_plan(args) -> int:
    from ..domain.planning import PlanConstraints

    try:
        start, nights, label = _plan_window(args)
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    roots, container = _build_container(args)
    try:
        _seed(container, args)
        constraints = PlanConstraints(
            per_night_cap=args.cap,
            switch_time_min=args.switch_time,
            altitude_window=(args.alt_min, args.alt_max),
            moon_separation_min=args.moon_sep_min,
            min_useful_exposure_min=args.min_exposure,
        )
        week = container.planning_service.generate_week(
            device_id=args.device,
            catalog_ids=args.catalog or None,
            week_start=start,
            constraints=constraints,
            nights=nights,
            persist=args.apply,
        )
    finally:
        container.db.close()

    mode = "已写入数据库" if args.apply else "DRY-RUN（未写入数据库；加 --apply 落库）"
    print(f"数据根: {roots.root}")
    print(f"设备: {args.device}  范围: {label}  模式: {mode}")
    total_slots = sum(len(pn.slots) for pn in week)
    print(f"共 {len(week)} 晚、{total_slots} 个时间槽\n")
    for pn in week:
        if not pn.slots:
            print(f"{pn.night_date}  月面 {pn.moon_illum_pct:.0f}%  （无可排目标）")
            continue
        print(f"{pn.night_date}  月面 {pn.moon_illum_pct:.0f}%  "
              f"夜窗 {pn.night_window_start:%H:%M}–{pn.night_window_end:%H:%M} UTC  "
              f"{len(pn.slots)} 槽")
        for slot in pn.slots:
            frame_warning = f" [{slot.framing_warning}]" if slot.framing_warning else ""
            print(f"    {slot.start_utc:%H:%M}–{slot.end_utc:%H:%M}  "
                  f"{slot.designation:<8} {slot.filter or 'UNKNOWN':<8} "
                  f"{slot.planned_exposure_min:5.0f}min  最高 {slot.max_alt_deg:4.1f}°"
                  f"{frame_warning}")
    if not args.apply:
        print("\n未写入计划；确认后加 --apply 重跑。")
    return 0


def cmd_import(args) -> int:
    roots, container = _build_container(args)
    try:
        site_id = _seed(container, args)
        result = container.import_service.import_tree(
            args.dir, device_id=args.device, site_id=site_id,
            verdict_path=args.verdict, recursive=not args.no_recursive,
            timezone=args.tz,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"导入失败：{exc}", file=sys.stderr)
        return 1
    finally:
        container.db.close()

    mode = "未筛（无外部清单）" if result.unreviewed else f"外部筛片：{result.verdict_source}"
    print(f"数据根: {roots.root}")
    print(f"扫描帧: {result.scanned_frames}  新入库: {result.new_frames}  "
          f"重复跳过: {result.duplicate_frames}")
    print(f"session: 新建 {result.created_sessions} / 复用 {result.reused_sessions}  "
          f"（{'、'.join(str(x) for x in result.session_ids)}）")
    print(f"目标: {'、'.join(str(x) for x in result.target_ids) or '无'}")
    print(f"通过帧: {result.accepted_frames}  判废帧: {result.rejected_frames}")
    print(f"筛片状态: {mode}")
    print(f"备注: {result.note}")
    return 0


def write_channels_csv(rows: list[dict], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in _CSV_COLUMNS})
    return out


def cmd_channels(args) -> int:
    roots, container = _build_container(args)
    try:
        rows = container.channel_service.progress_detailed(target_id=args.target)
    finally:
        container.db.close()

    if args.csv:
        out = write_channels_csv(rows, args.csv)
        print(f"已导出 {len(rows)} 条通道进度：{out}")
        return 0
    if not rows:
        print("无通道进度（先 deepsky import 导入素材）。")
        return 0
    print(f"数据根: {roots.root}")
    print(f"{'目标':<10} {'通道':<8} {'理想h':>7} {'已积累h':>8} {'缺口min':>8}  {'最后拍摄日':<10} 来源")
    for row in rows:
        print(f"{row['designation'] or row['target_id']:<10} {row['channel']:<8} "
              f"{_num(row['ideal_h'], 2):>7} {_num(row['accumulated_h'], 2):>8} "
              f"{_num(row['gap_minutes'], 0):>8}  {row['last_shot_date'] or '-':<10} "
              f"{row['ideal_source'] or '-'}")
    return 0


def _num(value, digits: int) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deepsky",
        description="DeepSky Studio — 深空摄影素材管理与巡星计划",
    )
    parser.add_argument("--version", action="version", version=f"deepsky {__version__}")
    parser.add_argument("--data-root", default=None,
                        help="数据根目录（默认 .deepsky-studio 或 DEEPSKY_DATA_ROOT）")
    parser.add_argument("--resources", default=None, help="资源目录（默认随包 resources/）")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-root", default=argparse.SUPPRESS)
    common.add_argument("--resources", default=argparse.SUPPRESS)

    verify = sub.add_parser("verify", parents=[common],
                            help="检查数据根、数据库迁移与随包资源")
    verify.add_argument("--json", action="store_true", help="以 JSON 输出")
    verify.set_defaults(func=cmd_verify)

    plan = sub.add_parser("plan", parents=[common], help="生成周/月计划（默认 dry-run）")
    plan.add_argument("--device", default="seestar-s50")
    plan.add_argument("--profile", default=None, help="设备画像 YAML 路径")
    plan.add_argument("--catalog", nargs="+", default=[], help="星表 id（缺省全部）")
    window = plan.add_mutually_exclusive_group()
    window.add_argument("--week", default=None, help="周起始日 YYYY-MM-DD")
    window.add_argument("--month", default=None, help="整月 YYYY-MM")
    plan.add_argument("--nights", type=int, default=7, help="--week 时连续排几晚")
    plan.add_argument("--apply", action="store_true", help="写入数据库（默认 dry-run）")
    plan.add_argument("--cap", type=int, default=3, help="每晚最多 target×channel 数")
    plan.add_argument("--switch-time", type=float, default=5.0)
    plan.add_argument("--alt-min", type=float, default=30.0)
    plan.add_argument("--alt-max", type=float, default=85.0)
    plan.add_argument("--moon-sep-min", type=float, default=30.0)
    plan.add_argument("--min-exposure", type=float, default=30.0)
    _add_site_args(plan)
    plan.set_defaults(func=cmd_plan)

    imp = sub.add_parser("import", parents=[common], help="递归导入素材（可附外部筛片清单）")
    imp.add_argument("--dir", required=True, help="素材根目录（递归扫描）")
    imp.add_argument("--device", default="seestar-s50")
    imp.add_argument("--profile", default=None, help="设备画像 YAML 路径")
    imp.add_argument("--catalog", nargs="+", default=[], help="星表 id（缺省全部）")
    imp.add_argument("--verdict", default=None,
                     help="外部筛片清单：PI SubframeSelector CSV / AstroStack CSV")
    imp.add_argument("--no-recursive", action="store_true", help="只扫描 --dir 第一层")
    _add_site_args(imp)
    imp.set_defaults(func=cmd_import)

    channels = sub.add_parser("channels", parents=[common],
                              help="查看目标×通道进度，可导出 CSV")
    channels.add_argument("--target", type=int, default=None, help="只看某个 target_id")
    channels.add_argument("--csv", default=None, help="导出 CSV 路径")
    channels.set_defaults(func=cmd_channels)

    return parser


def _add_site_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--site-name", default="默认站点")
    p.add_argument("--lat", type=float, default=39.9)
    p.add_argument("--lon", type=float, default=116.4)
    p.add_argument("--elev", type=float, default=50.0)
    p.add_argument("--bortle", type=int, default=7)
    p.add_argument("--tz", default="Asia/Shanghai")


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
