"""命令行入口（约定：cli 只做参数解析与展示，业务在 services）。

第二期：
  deepsky verify                初始化/检查数据根、数据库迁移与随包资源
  deepsky plan                  生成周/月计划（默认 dry-run，--apply 落库）
  deepsky import                递归导入素材，可附外部筛片清单
  deepsky channels              查看目标×通道进度，可导出 CSV

第三期：
  deepsky organize              按目标/夜/机身落位（默认 dry-run，--yes 执行，--undo 回滚）
  deepsky group                 目标×机身×滤镜×曝光×gain×bin 分组落盘
  deepsky pi                    WBPP 批次账本（默认 dry-run，--run 执行，--retry-failed 重试）
  deepsky mosaic                panels / inventory / solve / manifest / check（三断言）

第四期：
  deepsky plan --export DIR    计划版本化导出 CSV/JSON/PNG
  deepsky writeback            实际拍摄量回写 slot（DONE/PARTIAL/MISSED）
  deepsky reshoot              补拍清单（可 --apply 标记需补拍）
  deepsky artifact             成品 register / accept / reject / list

第七期（vault/workspace 双根）：
  deepsky cull                 读 PI/AstroStack 报告回写判定；--delete-rejected 默认 dry-run
  deepsky pi-subframe --all    批量 SubframeSelector：一次扫描所有组并调用 PI
  deepsky archive              workspace 副本与 master 归档回 vault（默认 dry-run）
  deepsky clean --workspace    清理 workspace/deliver

第十期（目录层级）：
  deepsky layout migrate       旧 sessions/<夜>_<机身>/ → <目标>/<机身>/<夜>/（默认 dry-run）

第十一期（进度与取消）：
  长操作（organize / layout migrate / cull --delete-rejected / clean --workspace）
  实时打印 `[phase] 已处理/总数 当前文件` 单行进度。

0.6.0（静态站点）：
  deepsky site export --out DIR       导出 data.json/data.js 并复制静态站点（默认 dist/site）
  deepsky site ingest --screening CSV 回填外部筛片结果后自动重导出站点数据
  站点前端在仓库 site/（纯静态、无 CDN/无构建）；本地 GUI 变为可选入口。

0.6.1（收口）：
  发布物只有 `deepsky` 一个入口；`deepsky-gui` 脚本已移除，GUI 源码只留在 src/ 里，
  `deepsky` 任何核心命令都不会 import Qt，也不要求安装 PySide6。

0.7.0（云盘入库链路）：
  deepsky cloud <网盘> <命令>   网盘工具（pan-cleaner 合并；可选依赖组 cloud）
  deepsky screen export        导出 screen_input.csv / screen_groups.csv（库内全部未删除帧）
  pi-subframe --all            以 screen_groups.csv 或 vault 组目录为输入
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
    "profiles/seestar-s50p.yaml",
    "profiles/seestar-s30p.yaml",
    "profiles/seestar-s30.yaml",
    "rule_tables/exposure_rules.yaml",
    "rules/filter_alias.yaml",
    "pi/wbpp_defaults.yaml",
    "pi/subframe_defaults.yaml",
)

_CSV_COLUMNS = (
    "target_id", "designation", "common_name", "channel", "ideal_h",
    "accumulated_h", "gap_minutes", "last_shot_date", "ideal_source", "note",
)


class _ProgressPrinter:
    """CLI 单行进度：`[organize] 12/300 /path/a.fit 已移动`（总量未知显示“进行中”）。"""

    def __init__(self) -> None:
        self.active = False

    def __call__(self, event) -> None:
        total = int(getattr(event, "total", 0) or 0)
        processed = int(getattr(event, "processed", 0) or 0)
        counter = f"{processed}/{total}" if total > 0 else f"{processed}/进行中"
        parts = [f"[{getattr(event, 'phase', '') or '-'}] {counter}"]
        current = str(getattr(event, "current_path", "") or "")
        if current:
            parts.append(current)
        message = str(getattr(event, "message", "") or "")
        if message:
            parts.append(message)
        text = " ".join(parts)
        print(f"\r{text[:180]}", end="", flush=True)
        self.active = True

    def finish(self) -> None:
        if self.active:
            print()
            self.active = False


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
        ("frame.vault_path", "vault_path" in columns("frame")),
        ("frame.workspace_path", "workspace_path" in columns("frame")),
        ("frame.storage_state", "storage_state" in columns("frame")),
        ("plan_slot.filter", "filter" in columns("plan_slot")),
        ("session.night_date", "night_date" in columns("session")),
    ]
    return checks, db.current_version()


def cmd_verify(args) -> int:
    roots = _roots(args)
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

    from ..app.environment import describe as describe_env

    environment = describe_env()
    ok = all(v for _, v in resource_checks) and all(v for _, v in schema_checks)

    if args.json:
        print(json.dumps({
            "version": __version__,
            "python": sys.version.split()[0],
            "python_bits": environment["python_bits"],
            "machine": environment["machine"],
            "bitness_warning": environment["warning"],
            "data_root": str(roots.root),
            "vault_root": str(roots.vault_root),
            "workspace_root": str(roots.workspace_root),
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
        print(f"Python: {sys.version.split()[0]} ({environment['python_bits']} 位，"
              f"{environment['machine']})")
        if environment["warning"]:
            print(f"  [警告] {environment['warning']}")
        print(f"数据根: {roots.root}")
        print(f"vault: {roots.vault_root}")
        print(f"workspace: {roots.workspace_root}")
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
def _roots(args) -> DataRoots:
    """双根解析：vault（云同步）+ workspace（本地临时），缺省都回落到 data-root。"""
    return DataRoots.resolve(
        getattr(args, "data_root", None),
        vault_root=getattr(args, "vault_root", None),
        workspace_root=getattr(args, "workspace_root", None),
    )


def _build_container(args):
    roots = _roots(args)
    roots.ensure()
    from ..app.composition import build_container
    return roots, build_container(roots.library_db, resources_dir=args.resources,
                                  roots=roots)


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


def _seed_base(container, args) -> int:
    """0.7.2：逐帧识别机身时只播种站点与星表；设备画像按识别出的机型逐个播种。"""
    from ..app.bootstrap import SiteSpec, seed_catalogs, seed_site

    site_id = seed_site(container, SiteSpec(
        name=args.site_name, lat=args.lat, lon=args.lon,
        elevation_m=args.elev, bortle=args.bortle, timezone=args.tz,
    ), site_id=1)
    seed_catalogs(container, args.catalog or [])
    return site_id


def _split_by_device(frames):
    """按 FITS 头证据把帧分成三堆：已识别机型 / 无机型字段 / 有字段但识别不了。"""
    from ..domain.organize import UNKNOWN_DEVICE

    groups: dict[str, list[Path]] = {}
    headless: list[Path] = []
    unknown: list[tuple[Path, str]] = []
    for frame in frames:
        path = Path(frame.path)
        if frame.device and frame.device != UNKNOWN_DEVICE:
            groups.setdefault(frame.device, []).append(path)
        elif frame.device_evidence:
            unknown.append((path, frame.device_evidence))
        else:
            headless.append(path)
    return groups, headless, unknown


def _merge_import_results(results):
    """把逐机身导入结果合并成一份总数（CLI 输出用）。"""
    from ..services.import_service import ImportResult

    total = ImportResult()
    for result in results:
        total.scanned_frames += result.scanned_frames
        total.new_frames += result.new_frames
        total.duplicate_frames += result.duplicate_frames
        total.accepted_frames += result.accepted_frames
        total.rejected_frames += result.rejected_frames
        total.stack_frames += result.stack_frames
        total.rehomed_frames += result.rehomed_frames
        total.created_sessions += result.created_sessions
        total.reused_sessions += result.reused_sessions
        total.matched_slots += result.matched_slots
        total.session_ids.extend(result.session_ids)
        total.target_ids.extend(result.target_ids)
        total.unreviewed = total.unreviewed or result.unreviewed
        total.note = total.note or result.note
        total.verdict_source = total.verdict_source or result.verdict_source
    total.session_ids = sorted(set(total.session_ids))
    total.target_ids = sorted(set(total.target_ids))
    return total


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
        exported = (container.plan_export_service.export(
                        args.device, args.export, tuple(args.formats))
                    if getattr(args, "export", None) else None)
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
    if exported:
        print("\n已导出：")
        for key in ("csv", "json", "png"):
            if key in exported:
                print(f"  [{key}] {exported[key]}")
    return 0


def cmd_import(args) -> int:
    roots, container = _build_container(args)
    results: list[tuple[str, object]] = []
    headless: list[Path] = []
    unknown: list[tuple[Path, str]] = []
    profile_errors: list[str] = []
    try:
        if args.device:
            site_id = _seed(container, args)
            result = container.import_service.import_tree(
                args.dir, device_id=args.device, site_id=site_id,
                verdict_path=args.verdict, recursive=not args.no_recursive,
                timezone=args.tz,
            )
            results.append((args.device, result))
        else:
            if args.profile:
                print("自动识别机身模式下不能用 --profile；请改用 --device 指定单一机身。",
                      file=sys.stderr)
                return 2
            if not Path(args.dir).exists():
                raise FileNotFoundError(f"素材目录不存在：{args.dir}")
            scanner = _scanner(args)
            frames = scanner.scan_tree(args.dir, recursive=not args.no_recursive)
            if not frames:
                raise FileNotFoundError(f"{args.dir} 下无 .fit/.fits/.fts 帧")
            groups, headless, unknown = _split_by_device(frames)
            if headless:
                groups.setdefault(args.fallback_device, []).extend(headless)
            site_id = _seed_base(container, args)
            for device in sorted(groups):
                try:
                    _ensure_device(container, device)
                except FileNotFoundError:
                    profile_errors.append(
                        f"{device}: 缺少设备画像 resources/profiles/{device}.yaml；"
                        f"请补充画像后用 --device 指定")
                    continue
                result = container.import_service.import_files(
                    groups[device], device_id=device, site_id=site_id,
                    source_dir=args.dir, verdict_path=args.verdict,
                    timezone=args.tz, rehome=True,
                )
                results.append((device, result))
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"导入失败：{exc}", file=sys.stderr)
        return 1
    finally:
        container.db.close()

    if not results and (profile_errors or unknown):
        for message in profile_errors:
            print(f"  [失败] {message}", file=sys.stderr)
        for path, reason in unknown:
            print(f"  [跳过] {path}: 无法识别机身（{reason}）", file=sys.stderr)
        return 1

    combined = _merge_import_results([result for _, result in results])
    mode = "未筛（无外部清单）" if combined.unreviewed else f"外部筛片：{combined.verdict_source}"
    print(f"数据根: {roots.root}")
    for device, result in results:
        extra = f"  纠偏旧索引 {result.rehomed_frames}" if result.rehomed_frames else ""
        print(f"机身 {device}: 扫描 {result.scanned_frames}  新入库 {result.new_frames}  "
              f"重复 {result.duplicate_frames}{extra}")
    if headless:
        print(f"无机型字段的帧 {len(headless)} 个：按 --fallback-device "
              f"{args.fallback_device} 入库（头里没有 CREATOR/TELESCOP/FOCALLEN/INSTRUME）")
    print(f"扫描帧: {combined.scanned_frames}  新入库: {combined.new_frames}  "
          f"重复跳过: {combined.duplicate_frames}")
    print(f"session: 新建 {combined.created_sessions} / 复用 {combined.reused_sessions}  "
          f"（{'、'.join(str(x) for x in combined.session_ids)}）")
    print(f"目标: {'、'.join(str(x) for x in combined.target_ids) or '无'}")
    print(f"通过帧: {combined.accepted_frames}  判废帧: {combined.rejected_frames}")
    if combined.stack_frames:
        print(f"叠加成品: {combined.stack_frames} 帧（role=STACK，不计入帧数/有效积分）")
    if combined.rehomed_frames:
        print(f"纠正旧索引: {combined.rehomed_frames} 帧按 FITS 头迁到对应机身的 session")
    print(f"筛片状态: {mode}")
    print(f"备注: {combined.note}")
    for message in profile_errors:
        print(f"  [失败] {message}", file=sys.stderr)
    for path, reason in unknown:
        print(f"  [跳过] {path}: 无法识别机身（{reason}）", file=sys.stderr)
    return 1 if profile_errors else 0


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


# --- 第三期：organize / group / pi / mosaic ---
def _scanner(args):
    from ..adapters.imaging import FilterAliasNormalizer, HeaderScanner

    resources = Path(args.resources) if getattr(args, "resources", None) else default_resources()
    alias_path = resources / "rules" / "filter_alias.yaml"
    normalizer = FilterAliasNormalizer(alias_path) if alias_path.exists() else None
    return HeaderScanner(device=getattr(args, "device", None),
                         timezone=getattr(args, "tz", None),
                         filter_normalizer=normalizer)


def cmd_organize(args) -> int:
    from ..domain.organize import UNKNOWN_DEVICE
    from ..services.organize_service import OrganizeService

    roots = _roots(args)
    roots.ensure()
    scanner = _scanner(args)

    if args.undo:
        service = OrganizeService(scanner, roots)
        report = service.undo(args.undo)
        print(f"回滚 {args.undo}")
        print(f"恢复 {report.restored} 个文件；缺失 {report.missing}；目标已占用 {report.conflicts}")
        for source, error in report.errors:
            print(f"  [失败] {source}: {error}", file=sys.stderr)
        return 0 if report.ok else 1

    source = Path(args.dir)
    if args.in_place or args.index_only:
        return _organize_index(args, roots, scanner, source)

    service = OrganizeService(scanner, roots)
    try:
        plan = service.plan(source, recursive=not args.no_recursive)
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"扫描失败：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(plan.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"数据根: {roots.root}")
        print(f"vault: {roots.vault_root}")
        print(f"扫描: {source}")
        counts = plan.counts()
        print(f"计划移动 {counts['move']}；重复 {counts['duplicate']}；"
              f"冲突 {counts['conflict']}；跳过 {counts['skipped']}")
        if counts.get("stack"):
            print(f"其中叠加成品 {counts['stack']} 个 → "
                  f"targets/<目标>/stacks/<机身>/<组>/（不混入单帧组目录）")
        unknown_devices = sum(1 for action in plan.actions
                              if action.device == UNKNOWN_DEVICE)
        if unknown_devices:
            print(f"警告：{unknown_devices} 帧无法识别机身（CREATOR/FOCALLEN/TELESCOP/INSTRUME "
                  f"缺失或未知），将落 targets/<目标>/unknown-device/；"
                  f"确认后可用 --device 指定，或补 resources/profiles/<id>.yaml。")
        for action in plan.actions:
            print(f"  {action.source}  ->  {action.destination}")
        for action, reason in plan.duplicates:
            print(f"  [重复] {action.source.name}: {reason}")
        for action, reason in plan.conflicts:
            print(f"  [冲突] {action.source.name}: {reason}")

    if not args.yes:
        print("\nDRY-RUN：未移动任何文件；确认后加 --yes 执行（落位只在 vault 内）。")
        return 0

    progress = None if args.json else _ProgressPrinter()
    report = service.apply(plan, progress=progress)
    if progress is not None:
        progress.finish()
    print(f"\n已移动 {report.moved} 个文件；日志: {report.journal}")
    if report.stacks_moved:
        print(f"其中叠加成品 {report.stacks_moved} 个（落 targets/<目标>/stacks/）")
    if report.conflicts:
        print(f"因目标已占用跳过 {report.conflicts} 个")
    for source_path, error in report.errors:
        print(f"  [失败] {source_path}: {error}", file=sys.stderr)
    print(f"回滚命令: deepsky organize --undo {report.journal}")
    return 0 if report.ok else 1


def _organize_index(args, roots, scanner, source: Path) -> int:
    """--in-place / --index-only：只入库，不动文件。

    0.7.2：不给 `--device` 时逐帧读 FITS 头识别机身，按机型分组入库（可选纠偏旧索引）；
    完全没有任何机型字段的帧按 `--fallback-device` 兜底，有字段但识别不了的帧跳过告警。
    """
    from ..services.organize_service import OrganizeService

    if args.in_place and not roots.under_vault(source):
        print(f"--in-place 要求素材已在 vault 内：{source}", file=sys.stderr)
        return 1
    if args.profile and not args.device:
        print("自动识别机身模式下不能用 --profile；请改用 --device 指定单一机身。",
              file=sys.stderr)
        return 2
    try:
        frames = scanner.scan_tree(source, recursive=not args.no_recursive)
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"扫描失败：{exc}", file=sys.stderr)
        return 1
    mode = "in-place（素材留在 vault 内）" if args.in_place else "index-only（只入库）"
    if not args.yes:
        print(f"数据根: {roots.root}")
        print(f"vault: {roots.vault_root}")
        device_label = args.device or f"逐帧识别（无机型字段兜底 {args.fallback_device}）"
        print(f"扫描: {source}  扫描帧 {len(frames)}  模式: {mode}  设备: {device_label}")
        print("\nDRY-RUN：未写数据库；确认后加 --yes 入库。")
        return 0

    roots, container = _build_container(args)
    reports: list[tuple[str, object]] = []
    headless: list[Path] = []
    unknown: list[tuple[Path, str]] = []
    try:
        service = OrganizeService(scanner, roots, indexer=container.import_service)
        if args.device:
            site_id = _ensure_device(container, args.device, args.profile)
            report = service.index(source, device=args.device, site_id=site_id,
                                   timezone=args.tz, recursive=not args.no_recursive)
            reports.append((args.device, report))
        else:
            groups, headless, unknown = _split_by_device(frames)
            if headless:
                groups.setdefault(args.fallback_device, []).extend(headless)
            site_id = 1
            for device in sorted(groups):
                try:
                    site_id = _ensure_device(container, device)
                except FileNotFoundError:
                    unknown.append((groups[device][0],
                                    f"缺少设备画像 resources/profiles/{device}.yaml"))
                    continue
                report = service.index_files(groups[device], device=device,
                                             site_id=site_id, timezone=args.tz,
                                             rehome=True)
                reports.append((device, report))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        container.db.close()
        print(f"入库失败：{exc}", file=sys.stderr)
        return 1
    container.db.close()

    print(f"数据根: {roots.root}")
    print(f"vault: {roots.vault_root}")
    print(f"模式: {mode}  设备: {args.device or '逐帧识别'}")
    for device, report in reports:
        extra = f"  纠偏旧索引 {report.rehomed_frames}" if report.rehomed_frames else ""
        print(f"机身 {device}: 扫描 {report.scanned} 帧；新入库 {report.new_frames}；"
              f"重复跳过 {report.duplicate_frames}{extra}")
    if headless:
        print(f"无机型字段的帧 {len(headless)} 个：按 --fallback-device "
              f"{args.fallback_device} 入库")
    print(f"扫描 {sum(r.scanned for _, r in reports)} 帧；"
          f"新入库 {sum(r.new_frames for _, r in reports)}；"
          f"重复跳过 {sum(r.duplicate_frames for _, r in reports)}")
    stacks = sum(r.stack_frames for _, r in reports)
    if stacks:
        print(f"叠加成品 {stacks} 帧（role=STACK，不计入帧数/有效积分）")
    rehomed = sum(r.rehomed_frames for _, r in reports)
    if rehomed:
        print(f"纠正旧索引 {rehomed} 帧：按 FITS 头迁到对应机身的 session")
    session_ids = sorted({sid for _, r in reports for sid in r.session_ids})
    target_ids = sorted({tid for _, r in reports for tid in r.target_ids})
    print(f"session: {'、'.join(str(x) for x in session_ids) or '无'}")
    print(f"目标: {'、'.join(str(x) for x in target_ids) or '无'}")
    for path, reason in unknown:
        print(f"  [跳过] {path}: 无法识别机身（{reason}）", file=sys.stderr)
    return 1 if (unknown and not reports) else 0


def _ensure_device(container, device: str, profile_path: str | None = None) -> int:
    """确保设备画像已播种（index 模式需要 session 的设备外键）。"""
    from ..app.bootstrap import ensure_device

    return ensure_device(container, device, profile_path)


def _frame_status_lookup(roots):
    """按路径查 DB 筛片结论；库不存在时返回 (None, None)。"""
    if not roots.library_db.is_file():
        return None, None
    from ..data import Database
    from ..data.repositories import FrameRepo

    db = Database(roots.library_db)
    db.migrate()
    index = FrameRepo(db).status_index()

    def lookup(path):
        p = Path(path)
        for key in (str(p).replace("\\", "/").lower(), p.name.lower()):
            hit = index.get(key)
            if hit is not None:
                return hit
        return (None, None)

    return lookup, db


def cmd_group(args) -> int:
    from ..adapters.verdict import VerdictManifest
    from ..services.group_service import GroupService

    roots = _roots(args)
    roots.ensure()
    source = Path(args.dir) if args.dir else roots.targets
    verdict = None
    if args.verdict:
        try:
            verdict = VerdictManifest.load(args.verdict)
        except (FileNotFoundError, ValueError) as exc:
            print(f"筛片清单读取失败：{exc}", file=sys.stderr)
            return 1

    lookup, db = (None, None) if verdict is not None else _frame_status_lookup(roots)
    service = GroupService(_scanner(args), roots)
    try:
        report = service.run(source, mode=args.mode, dry_run=args.dry_run,
                             verdict=verdict, recursive=not args.no_recursive,
                             by_night=args.by_night,
                             include_rejected=args.include_rejected,
                             status_lookup=lookup)
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"分组失败：{exc}", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.close()

    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        counts = report.counts()
        mode = "DRY-RUN（未写盘）" if report.dry_run else "已落盘"
        print(f"数据根: {roots.root}")
        print(f"vault: {roots.vault_root}")
        print(f"输出: {roots.grouped}")
        print(f"分组 {counts['groups']}；通过 {counts['approved']} 帧；"
              f"判废 {counts['flagged']} 帧；尺寸冲突 {counts['conflicts']} 组  {mode}")
        if counts["unscreened"]:
            print(f"未筛帧（无筛片结论，按保留计）: {counts['unscreened']}")
        if counts["excluded_rejected"]:
            print(f"默认排除判废帧: {counts['excluded_rejected']}（--include-rejected 可收进 flagged/）")
        if counts["excluded_deleted"]:
            print(f"已删除帧（不计入）: {counts['excluded_deleted']}")
        for group in report.groups:
            print(f"  {group['target']}/{group['device']}"
                  f"{'/' + group['night'] if group['night'] else ''}/{group['slug']}  "
                  f"{group['width']}×{group['height']}  "
                  f"{group['counts']['approved']}+{group['counts']['flagged']} 帧  "
                  f"{group['approved_integration_h']:.2f}h")
            if not report.dry_run:
                print(f"      产物: {group['dir']}")
        for conflict in report.conflicts:
            print(f"  [拒绝] {conflict['group']['target']}/{conflict['group']['slug']}: "
                  f"{conflict['reason']}", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_pi(args) -> int:
    from ..adapters.pi import load_params
    from ..domain.pi import ParamError
    from ..services.pi_service import PiService

    roots = _roots(args)
    roots.ensure()
    resources = Path(args.resources) if getattr(args, "resources", None) else default_resources()
    params_path = Path(args.params) if args.params else resources / "pi" / "wbpp_defaults.yaml"
    try:
        params = load_params(params_path)
    except ParamError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 1

    service = PiService(roots, params, output=args.output)
    try:
        report = service.run(dry_run=not args.run, retry_failed=args.retry_failed,
                             grouped_root=args.grouped_root, device=args.device)
    except ParamError as exc:
        print(f"参数/隔离断言失败：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"数据根: {roots.root}")
        print(f"批次输出根: {service.output_root}")
        print(f"参数: {params_path}")
        if not report.planned and not report.results:
            print("没有待处理的批次组（先整理素材到 targets/<目标>/<机身>/<夜>/<组>/）。")
        if report.dry_run:
            print(f"DRY-RUN：{len(report.planned)} 个批次待执行；确认后加 --run。")
            for item in report.planned:
                print(f"  [{item['device']}] {item['target']}/{item['group']}")
                print(f"    {' '.join(item['argv'])}")
                print(f"    输出: {item['output_dir']}")
        for result in report.results:
            print(f"  [{result['status']}] {result['device']} {result['target']}/{result['group']}"
                  f"  exit={result['exit_code']}  {result['error'] or ''}")
        counts = report.counts
        if counts:
            print("账本: " + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        for path in report.ledger_paths:
            print(f"账本文件: {path}")
    return 0 if report.ok else 1


# --- 第七期：cull / pi-subframe / archive / clean ---
def cmd_cull(args) -> int:
    from ..services.cull_service import CullService

    roots, container = _build_container(args)
    progress = None if args.json else _ProgressPrinter()
    try:
        service = CullService(roots, container.frame_repo,
                              rollup=container.import_service.rollup_hours,
                              session_repo=container.session_repo)
        report = service.run(args.report, delete_rejected=args.delete_rejected,
                             yes=args.yes, dry_run=args.dry_run,
                             progress=progress)
    except (FileNotFoundError, ValueError) as exc:
        container.db.close()
        print(f"筛片报告读取失败：{exc}", file=sys.stderr)
        return 1
    if progress is not None:
        progress.finish()
    container.db.close()

    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"数据根: {roots.root}")
        print(f"报告: {args.report}（匹配 DB 帧 {report.matched}/{report.reported}，"
              f"未匹配 {report.unmatched}）")
        state = "DRY-RUN（未改库）" if args.dry_run else "已回写 qc_status"
        print(f"通过 {report.accepted}；判废 {report.rejected}  {state}")
        if args.delete_rejected:
            if report.dry_run:
                print(f"删除预演：将删 {len(report.planned_deletes)} 个文件（加 --yes 执行）")
                for path in report.planned_deletes:
                    print(f"  [待删] {path}")
            else:
                print(f"已删除 {report.deleted} 帧的判废文件；日志: {report.log or '-'}")
        for item in report.skipped:
            print(f"  [跳过] {item.get('path') or item.get('frame_id')}: {item['reason']}")
        for error in report.errors:
            print(f"  [失败] {error}", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_pi_subframe(args) -> int:
    from ..adapters.pi import load_subframe_params
    from ..domain.pi import ParamError
    from ..services.pi_subframe_service import PiSubframeService

    if args.dry_run and args.run:
        print("--dry-run 与 --run 只能二选一", file=sys.stderr)
        return 2
    if args.background and not args.run:
        print("--background 需要与 --run 一起用", file=sys.stderr)
        return 2
    roots = _roots(args)
    roots.ensure()
    resources = Path(args.resources) if getattr(args, "resources", None) else default_resources()
    params_path = (Path(args.params) if args.params
                   else resources / "pi" / "subframe_defaults.yaml")
    try:
        params = load_subframe_params(params_path)
    except ParamError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 1

    service = PiSubframeService(roots, params, params_path=params_path)
    # --all --run 默认后台调用 PI（一条命令返回 PID 与日志）；--wait 才阻塞等 CSV。
    background = bool(args.all and args.run and not args.wait)
    report = service.run(grouped_root=args.grouped_root, device=args.device,
                         script=args.script, dry_run=args.dry_run,
                         execute=args.run, all_groups=args.all,
                         background=background, groups_csv=args.groups_csv)

    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"数据根: {roots.root}")
        print(f"输入: {report.input or roots.grouped}")
        print(f"参数: {params_path}")
        if not report.groups:
            print("没有待处理的分组（先 deepsky screen export 或整理素材到 vault/targets）。")
        if args.all and report.batch:
            print(f"批量脚本: {report.batch['script']}")
            print(f"批量启动: {report.batch['batch']}  组数 {report.batch['groups']}")
            if report.batch.get("pid"):
                print(f"PI 后台 PID: {report.batch['pid']}  日志: {report.batch['log']}")
                print("PI 正在后台执行；每组 subframe.csv 完成后出现在组目录。")
                print("需要立即校验时用 --wait 重新执行（会等待并检查 CSV）。")
        if args.all:
            for record in report.groups:
                flag = "已生成" if (report.batch and not report.mode == "dry-run") else "待生成"
                print(f"  [{flag}] {record['device']} {record['target']}/{record['group']}"
                      f"  -> {record['csv']}")
        else:
            for group in report.groups:
                flag = "已生成" if group["written"] else "待生成"
                print(f"  [{flag}] {group['device']} {group['target']}/{group['group']}")
                print(f"    脚本: {group['script']}（{group['script_source']}）")
                print(f"    批处理: {group['batch']}")
                print(f"    CSV: {group['csv']}")
        for result in report.results:
            print(f"  [{result['status']}] {result['target']}/{result['group']}"
                  f"  -> {result['csv']}")
        if report.counts:
            print("统计: " + "  ".join(f"{k}={v}" for k, v in sorted(report.counts.items())))
        for error in report.errors:
            print(f"  [失败] {error}", file=sys.stderr)
    return 0 if report.ok else 1


def cmd_archive(args) -> int:
    from ..services.archive_service import ArchiveService

    roots, container = _build_container(args)
    try:
        service = ArchiveService(roots, container.frame_repo,
                                 rollup=container.import_service.rollup_hours)
        report = service.run(dry_run=not args.yes, include_masters=not args.no_masters)
    finally:
        container.db.close()

    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        mode = "DRY-RUN（未复制/未删除）" if report.dry_run else "已归档"
        print(f"数据根: {roots.root}")
        print(f"vault: {roots.vault_root}  workspace: {roots.workspace_root}  {mode}")
        print(f"本地帧 {report.frames}；需复制到 vault {report.frames_copied}；"
              f"已归档 {report.frames_archived}")
        if not args.no_masters:
            print(f"master 复制 {report.masters_copied}；本地删除 {report.masters_removed}")
        for item in report.skipped:
            print(f"  [跳过] {item}")
        for error in report.errors:
            print(f"  [失败] {error}", file=sys.stderr)
        if report.dry_run:
            print("\n确认后加 --yes 执行归档（本地副本删除后 storage_state=VAULT）。")
        elif report.log:
            print(f"日志: {report.log}")
    return 0 if report.ok else 1


def cmd_layout(args) -> int:
    from ..services.layout_service import LayoutService

    roots, container = _build_container(args)
    service = LayoutService(roots, container.frame_repo, container.session_repo,
                            scanner=_scanner(args))
    progress = None if args.json else _ProgressPrinter()
    try:
        if args.undo:
            report = service.undo(args.undo)
            if args.json:
                print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
            else:
                print(f"回滚 {args.undo}")
                print(f"恢复 {report.moved} 个目录；冲突 {report.conflicts}")
                for error in report.errors:
                    print(f"  [失败] {error['path']}: {error['reason']}", file=sys.stderr)
            return 0 if report.ok else 1

        plan = service.plan()
        if not args.yes:
            if args.json:
                print(json.dumps(plan.as_dict(), ensure_ascii=False, indent=2))
            else:
                counts = plan.counts()
                print(f"vault: {roots.vault_root}")
                print(f"待迁移 {counts['files']} 个文件；"
                      f"冲突 {counts['conflict']}；跳过 {counts['skipped']}")
                for move in plan.moves:
                    print(f"  {move.old}\n    -> {move.new}")
                for conflict in plan.conflicts:
                    print(f"  [冲突] {conflict['old']}: {conflict['reason']}", file=sys.stderr)
                print("\nDRY-RUN：未移动任何目录；确认后加 --yes 执行。")
            return 0

        report = service.apply(plan, dry_run=False, progress=progress)
        if progress is not None:
            progress.finish()
        if args.json:
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"已迁移 {report.files} 个文件；"
                  f"冲突 {report.conflicts}")
            print(f"日志: {report.journal}")
            for error in report.errors:
                print(f"  [失败] {error['path']}: {error['reason']}", file=sys.stderr)
            if report.journal:
                print(f"回滚命令: deepsky layout migrate --undo {report.journal}")
        return 0 if report.ok else 1
    finally:
        container.db.close()


def cmd_clean(args) -> int:
    from ..services.archive_service import clean_workspace

    if not args.workspace:
        print("请指定 --workspace（清理 workspace/deliver）", file=sys.stderr)
        return 2
    roots = _roots(args)
    progress = None if args.json else _ProgressPrinter()
    payload = clean_workspace(roots, dry_run=not args.yes, progress=progress)
    if progress is not None:
        progress.finish()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        mode = "DRY-RUN（未删除）" if payload["dry_run"] else "已清理"
        size_mb = payload["bytes"] / (1024 * 1024)
        print(f"{payload['root']}")
        print(f"{mode}：{payload['files']} 个文件，{size_mb:.2f} MiB")
        if not payload["dry_run"]:
            print(f"已删除 {payload['deleted']} 个文件"
                  + ("（已取消）" if payload.get("cancelled") else ""))
        if payload["dry_run"]:
            print("确认后加 --yes 执行。")
    return 0


def cmd_path(args) -> int:
    """path check / rebase：库路径体检与根目录重新定位（第十二期）。"""
    from ..app.composition import build_container
    from ..services.path_service import PathService

    roots = _roots(args)
    db_path = roots.library_db
    container = None
    if db_path.is_file():
        container = build_container(db_path, resources_dir=args.resources, roots=roots)
    try:
        service = PathService(
            roots,
            container.session_repo if container else None,
            container.frame_repo if container else None,
            settings_repo=container.settings_repo if container else None,
            db_path=db_path,
        )
        if args.path_action == "undo":
            if container is None:
                print("没有数据库，无法回滚", file=sys.stderr)
                return 1
            if not args.journal:
                print("path undo 需要 --journal <JSONL>", file=sys.stderr)
                return 2
            payload = service.undo(args.journal)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"已回滚重新定位：帧 {payload['frames']} 条；"
                      f"session {payload['sessions']} 条")
            return 0

        if args.path_action == "rebase":
            if not args.old or not args.new:
                print("path rebase 需要 --old 与 --new", file=sys.stderr)
                return 2
            if container is None:
                print(f"没有数据库：{db_path}（先 deepsky verify）", file=sys.stderr)
                return 1
            progress = None if args.json else _ProgressPrinter()
            payload = service.rebase(args.old, args.new, dry_run=not args.yes,
                                     yes=args.yes, progress=progress)
            if progress is not None:
                progress.finish()
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"旧根: {payload['old']}")
                print(f"新根: {payload['new']}")
                print(f"命中 session {payload['sessions']} 条；帧 {payload['frames']} 条")
                for sample in payload["samples"]:
                    print(f"  {sample}")
                if payload["renamed_candidates"]:
                    print(f"子目录可能改名（仅报告，不改动）{len(payload['renamed_candidates'])} 条：")
                    for item in payload["renamed_candidates"]:
                        print(f"  [候选] {item['old']}\n    期望: {item['expected']}")
                if payload["dry_run"]:
                    print("\nDRY-RUN：未改库；确认后加 --yes 执行。")
                else:
                    print(f"已更新数据库；日志: {payload['journal']}")
                    print(f"回滚命令: deepsky path undo --journal {payload['journal']}")
            return 0

        report = service.check()
        if args.json:
            print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        else:
            print(f"数据根: {roots.root}")
            print(f"数据库: {report.db_path}"
                  f"（{'存在' if report.db_exists else '尚未创建'}）")
            print(f"vault: {report.vault_root}"
                  f"（{'存在' if report.vault_exists else '不存在'}）")
            print(f"session 路径缺失 {report.sessions_missing}/{report.sessions}；"
                  f"帧路径缺失 {report.frames_missing}/{report.frames}")
            for example in report.examples:
                print(f"  [缺失] {example}")
            for issue in report.issues:
                print(f"  [{issue.message}] {issue.path}")
                if issue.hint:
                    print(f"    建议：{issue.hint}")
            if not report.issues:
                print("路径检查通过。")
        return 1 if report.blocking else 0
    finally:
        if container is not None:
            container.db.close()


def cmd_mosaic(args) -> int:
    from ..domain.mosaic import PanelError
    from ..services.mosaic_service import MosaicService

    roots = _roots(args)
    roots.ensure()
    service = MosaicService(_scanner(args), roots, solver=args.solver)

    try:
        if args.action == "panels":
            rows = service.panels(args.dir)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            else:
                print(f"面板 {len(rows)} 个（{args.dir}）")
                for row in rows:
                    print(f"  #{row['panel']}  {row['frames']:>3} 帧  "
                          f"{row['width']}×{row['height']}  {row['integration_h']:.2f}h  "
                          f"{','.join(row['filters'])}")
            return 0
        if args.action == "inventory":
            payload = service.inventory(args.dir)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"目标 {payload['target'] or '-'}；面板 {len(payload['panels'])}；"
                      f"帧 {payload['total_frames']}；总积分 {payload['total_integration_h']:.2f}h")
                if payload["missing_panels"]:
                    print(f"缺失面板: {payload['missing_panels']}")
            return 0
        if args.action == "solve":
            payload = service.solve(args.dir).as_dict()
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"求解计划: {payload['plan_path']}")
                print(f"求解器 {payload['solver']}："
                      f"{'可用' if payload['solver_available'] else '未安装（仅生成计划）'}")
                for argv in payload["commands"]:
                    print("  " + " ".join(argv))
                print("未执行任何求解；请在外部运行上述命令。")
            return 0
        if args.action == "manifest":
            payload = service.manifest(args.dir)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(f"manifest: {payload['manifest_path']}")
                print(f"目标 {payload['target']}；面板 {len(payload['panels'])}；"
                      f"帧 {payload['total_frames']}")
            return 0
        payload = service.check(args.dir)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            state = "OK" if payload["ok"] else "FAILED"
            print(f"check: {state}")
            for name, ok in payload["checks"].items():
                print(f"  [{'ok' if ok else 'fail'}] {name}")
            print(f"  manifest: {payload['manifest'] or '（未生成）'}")
            for problem in payload["problems"]:
                print(f"  - {problem}", file=sys.stderr)
        return 0 if payload["ok"] else 1
    except PanelError as exc:
        print(f"马赛克断言失败：\n- " + "\n- ".join(exc.problems), file=sys.stderr)
        return 1
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"马赛克处理失败：{exc}", file=sys.stderr)
        return 1


# --- 第四期：writeback / reshoot / artifact ---
def cmd_writeback(args) -> int:
    roots, container = _build_container(args)
    try:
        if args.date:
            counts = container.slot_writeback_service.writeback_night(args.device, args.date)
        else:
            counts = container.slot_writeback_service.writeback_device(args.device)
    finally:
        container.db.close()

    if args.json:
        print(json.dumps({"device": args.device, "date": args.date, "counts": counts},
                         ensure_ascii=False, indent=2))
    else:
        print(f"数据根: {roots.root}")
        scope = args.date or "全部活跃计划夜"
        print(f"回写机身 {args.device}（{scope}）："
              f"DONE {counts['DONE']}  PARTIAL {counts['PARTIAL']}  MISSED {counts['MISSED']}")
    return 0


_REshoot_CSV = ("target_id", "designation", "channel", "ideal_h", "accumulated_h",
                "deficit_h", "gap_minutes", "last_shot_date")


def cmd_reshoot(args) -> int:
    roots, container = _build_container(args)
    try:
        rows = container.reshoot_service.suggest(min_gap_min=args.min_gap)
        changed = container.reshoot_service.apply(rows) if args.apply else []
    finally:
        container.db.close()

    if args.json:
        print(json.dumps({"rows": rows, "marked": changed}, ensure_ascii=False, indent=2))
        return 0
    if args.csv:
        out = Path(args.csv)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=_REshoot_CSV, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        print(f"已导出 {len(rows)} 条补拍建议：{out}")
        return 0

    print(f"数据根: {roots.root}")
    if not rows:
        print("无补拍需求（或先执行 deepsky import）。")
        return 0
    print(f"{'目标':<10} {'通道':<8} {'理想h':>7} {'已积累h':>8} {'缺口min':>8}  最后拍摄")
    for row in rows:
        print(f"{row['designation']:<10} {row['channel']:<8} "
              f"{row['ideal_h']:>7.2f} {row['accumulated_h']:>8.2f} "
              f"{row['gap_minutes']:>8.0f}  {row['last_shot_date'] or '-'}")
    if changed:
        print(f"已标记需补拍：{', '.join(str(x) for x in changed)}")
    elif not args.apply:
        print("\n未改计划状态；确认后加 --apply。")
    return 0


def cmd_artifact(args) -> int:
    roots, container = _build_container(args)
    try:
        service = container.artifact_service
        if args.action == "register":
            artifact_id = service.register(
                args.target, args.kind, args.file, args.parent, args.notes)
            payload = {"artifact_id": artifact_id, "target_id": args.target, "kind": args.kind}
        elif args.action == "accept":
            payload = service.accept(args.id, args.notes)
        elif args.action == "reject":
            payload = service.reject(args.id, args.reason,
                                     trigger_reshoot=not args.no_reshoot,
                                     deficit_min=args.deficit_min, notes=args.notes)
        else:
            payload = {"artifacts": service.list(args.target)}
    except ValueError as exc:
        print(f"操作失败：{exc}", file=sys.stderr)
        return 1
    finally:
        container.db.close()

    if args.json or args.action != "list":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    rows = payload["artifacts"]
    if not rows:
        print("暂无成品记录。")
        return 0
    print(f"{'id':>4} {'目标':<10} {'类型':<14} {'current':<8} 文件")
    for row in rows:
        print(f"{row['id']:>4} {row.get('designation') or row['target_id']:<10} "
              f"{row['kind']:<14} {bool(row['is_current'])!s:<8} {row['file_path'] or '-'}")
    return 0


def cmd_site(args) -> int:
    """0.6.0：静态站点数据导出 / 筛片回填后自动重导出（只读库，除回填判定）。"""
    from ..services.cull_service import CullService
    from ..services.screening_service import ScreeningService
    from ..services.site_service import SiteService

    roots, container = _build_container(args)
    printer = None
    payload: dict = {"action": args.site_action}
    try:
        site = SiteService(
            roots, container.target_repo, container.channel_repo,
            container.session_repo, container.plan_repo,
            container.device_repo, container.artifact_repo,
            settings_repo=container.settings_repo,
        )
        if args.site_action == "ingest":
            cull = CullService(roots, container.frame_repo,
                               rollup=container.import_service.rollup_hours,
                               session_repo=container.session_repo)
            screening = ScreeningService(roots, None,
                                         frame_repo=container.frame_repo, cull=cull)
            printer = None if args.json else _ProgressPrinter()
            payload["ingest"] = screening.backfill(
                args.screening,
                delete_rejected=args.delete_rejected,
                yes=args.yes,
                progress=printer,
            )
        exported = site.export(args.out, include_paths=args.include_paths)
        payload["export"] = exported.as_dict()
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"站点任务失败：{exc}", file=sys.stderr)
        return 1
    finally:
        if printer is not None:
            printer.finish()
        container.db.close()

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"数据根: {roots.root}")
    ingest = payload.get("ingest")
    if ingest is not None:
        print(f"筛片回填: 匹配 {ingest['matched']}/{ingest['reported']}，"
              f"通过 {ingest['accepted']}，判废 {ingest['rejected']}，"
              f"未匹配 {ingest['unmatched']}")
        if ingest.get("dry_run") and args.delete_rejected:
            print("判废文件删除为 DRY-RUN；加 --yes 执行删除")
        print(f"结果已归档: {ingest.get('archived_result', '-')}")
    exported = payload["export"]
    overview = exported["overview"]
    print(f"站点已导出: {exported['out_dir']}")
    print(f"  文件: {', '.join(exported['files'])}")
    print(f"  总览: 目标 {overview['targets']} · session {overview['sessions']} · "
          f"帧 {overview['frames']}（通过 {overview['accepted']} / "
          f"判废 {overview['rejected']} / 未筛 {overview['unscreened']}）· "
          f"有效 {overview['effective_hours']}h")
    print(f"  打开: {Path(exported['out_dir']) / 'index.html'}（可直接双击；"
          f"Trae 静态部署见 docs/site.md）")
    return 0


def cmd_screen(args) -> int:
    """0.7.0：按库内记录导出筛片清单与组清单。"""
    from ..services.screening_service import ScreeningService

    roots, container = _build_container(args)
    try:
        service = ScreeningService(roots, None, frame_repo=container.frame_repo)
        exported = service.export_library(args.out)
    except RuntimeError as exc:
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1
    finally:
        container.db.close()

    if args.json:
        print(json.dumps(exported.as_dict(), ensure_ascii=False, indent=2))
        return 0
    print(f"数据根: {roots.root}")
    print(f"输出目录: {exported.out_dir}")
    print(f"帧清单: {exported.input_path}（{exported.frames} 帧）")
    print(f"组清单: {exported.groups_path}（{exported.groups} 组）")
    if exported.frames == 0:
        print("提示：库内没有未删除的 LIGHT 帧；先 deepsky import --dir <vault>/targets "
              "入库（organize 的移动模式不会自动写库）。")
    return 0


def cmd_cloud(args) -> int:
    """`deepsky cloud <网盘> <命令>`：转发给 pan-cleaner 迁移来的 Provider。"""
    from ..cloud import CloudDependencyError, available, load_provider

    name = getattr(args, "provider", None)
    if not name:
        print("用法: deepsky cloud <网盘> <命令> [参数...]")
        print(f"可用网盘: {', '.join(available())}")
        print("首次使用需安装可选依赖: pip install -e \".[cloud]\"")
        return 0
    try:
        module = load_provider(name)
    except KeyError:
        print(f"不支持的网盘：{name}（可用: {', '.join(available())}）", file=sys.stderr)
        return 2
    except CloudDependencyError as exc:
        print(f"无法使用 deepsky cloud {name}：{exc}", file=sys.stderr)
        return 2

    roots = _roots(args)
    module.configure(roots.root / "cloud" / name)
    try:
        module.main(list(args.cloud_args))
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        if str(code).strip():
            print(str(code), file=sys.stderr)
        return 1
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
    parser.add_argument("--vault-root", default=None,
                        help="云同步素材根（缺省=data-root；可用 DEEPSKY_VAULT_ROOT）")
    parser.add_argument("--workspace-root", default=None,
                        help="本地临时工作区（缺省=data-root；与 vault 同盘才能硬链接）")
    parser.add_argument("--resources", default=None, help="资源目录（默认随包 resources/）")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-root", default=argparse.SUPPRESS)
    common.add_argument("--vault-root", default=argparse.SUPPRESS)
    common.add_argument("--workspace-root", default=argparse.SUPPRESS)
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
    plan.add_argument("--export", default=None, help="导出目录（写 CSV/JSON/PNG）")
    plan.add_argument("--formats", nargs="+", choices=("csv", "json", "png"),
                      default=["csv", "json", "png"], help="导出格式")
    _add_site_args(plan)
    plan.set_defaults(func=cmd_plan)

    imp = sub.add_parser("import", parents=[common], help="递归导入素材（可附外部筛片清单）")
    imp.add_argument("--dir", required=True, help="素材根目录（递归扫描）")
    imp.add_argument("--device", default=None,
                     help="强制单一机身 id；缺省逐帧读 FITS 头识别（S50/S50 Pro/S30/S30 Pro）")
    imp.add_argument("--fallback-device", default="seestar-s50",
                     help="头里没有任何机型字段时的兜底机身 id（默认 seestar-s50）")
    imp.add_argument("--profile", default=None, help="设备画像 YAML 路径（仅 --device 模式）")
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

    organize = sub.add_parser("organize", parents=[common],
                              help="按目标/夜/机身落位（默认 dry-run，只在 vault 内整理）")
    organize.add_argument("--dir", required=True, help="待整理素材根目录")
    organize.add_argument("--device", default=None, help="机身 id（缺省读 FITS 头识别；入库同样逐帧识别）")
    organize.add_argument("--fallback-device", default="seestar-s50",
                          help="头里没有任何机型字段时的兜底机身 id（默认 seestar-s50）")
    organize.add_argument("--profile", default=None, help="设备画像 YAML（index 模式 --device 时用）")
    organize.add_argument("--tz", default=None, help="时区（缺省按本地）")
    organize.add_argument("--no-recursive", action="store_true", help="只扫描第一层")
    organize.add_argument("--yes", action="store_true", help="确认执行（真移动文件或真入库）")
    organize.add_argument("--in-place", action="store_true",
                          help="素材已在 vault 内：只入库，不移动文件")
    organize.add_argument("--index-only", action="store_true",
                          help="只把素材索引入库，不做任何落位")
    organize.add_argument("--undo", default=None, help="按落位日志回滚：传 JSONL 日志路径")
    organize.add_argument("--json", action="store_true", help="以 JSON 输出")
    organize.set_defaults(func=cmd_organize)

    group = sub.add_parser("group", parents=[common],
                           help="按 目标×机身×滤镜×曝光×gain×binning 分组落盘（workspace）")
    group.add_argument("--dir", default=None, help="素材目录（缺省 vault/targets）")
    group.add_argument("--device", default=None, help="机身 id（缺省读 FITS 头）")
    group.add_argument("--tz", default=None, help="时区（缺省按本地）")
    group.add_argument("--mode", choices=("hardlink", "copy"), default="hardlink",
                       help="approved/flagged 落盘方式（默认硬链接，失败自动复制）")
    group.add_argument("--verdict", default=None, help="外部筛片清单（CSV/JSON）")
    group.add_argument("--by-night", action="store_true",
                       help="把 night 加入组键与路径层级")
    group.add_argument("--include-rejected", action="store_true",
                       help="把判废帧也收进 flagged/（默认只收通过或未筛帧）")
    group.add_argument("--dry-run", action="store_true", help="只算分组不写盘")
    group.add_argument("--no-recursive", action="store_true", help="只扫描第一层")
    group.add_argument("--json", action="store_true", help="以 JSON 输出")
    group.set_defaults(func=cmd_group)

    pi = sub.add_parser("pi", parents=[common],
                        help="WBPP 批次账本（默认 dry-run）")
    pi.add_argument("--params", default=None,
                    help="WBPP 参数 YAML（缺省 resources/pi/wbpp_defaults.yaml）")
    pi.add_argument("--device", default=None, help="只处理某个机身")
    pi.add_argument("--grouped-root", default=None,
                    help="分组产物根（可选；缺省直接读整理后的 targets/<目标>/<机身>/<夜>/<组>/）")
    pi.add_argument("--output", default=None,
                    help="批次输出根（缺省 vault）")
    pi.add_argument("--run", action="store_true", help="真正执行命令（默认 dry-run）")
    pi.add_argument("--retry-failed", action="store_true", help="重排未超过重试上限的 FAILED")
    pi.add_argument("--json", action="store_true", help="以 JSON 输出")
    pi.set_defaults(func=cmd_pi)

    subframe = sub.add_parser("pi-subframe", parents=[common],
                              help="SubframeSelector 批量：一次扫描所有组并调用 PI")
    subframe.add_argument("--params", default=None,
                          help="筛片参数 YAML（缺省 resources/pi/subframe_defaults.yaml）")
    subframe.add_argument("--grouped-root", default=None,
                          help="兼容旧流程：读分组产物 manifest（缺省按筛片组清单或 vault 组目录）")
    subframe.add_argument("--groups-csv", default=None,
                          help="筛片组清单 CSV（缺省 vault/targets/screen/screen_groups.csv）")
    subframe.add_argument("--device", default=None, help="只处理某个机身")
    subframe.add_argument("--script", default=None,
                          help="用自己的筛片脚本覆盖模板（PJSR 路径）")
    subframe.add_argument("--all", action="store_true",
                          help="批量模式：生成一个覆盖全部组的脚本（推荐）")
    subframe.add_argument("--dry-run", action="store_true", help="只列计划，不写脚本")
    subframe.add_argument("--run", action="store_true", help="生成后调用 PixInsight 执行")
    subframe.add_argument("--background", action="store_true",
                          help="配合 --run：PI 后台执行（--all 时默认即后台）")
    subframe.add_argument("--wait", action="store_true",
                          help="配合 --run：阻塞等待 PI 完成并校验每组 subframe.csv")
    subframe.add_argument("--json", action="store_true", help="以 JSON 输出")
    subframe.set_defaults(func=cmd_pi_subframe)

    cull = sub.add_parser("cull", parents=[common],
                          help="读 PI/AstroStack 报告，回写通过/判废（可删判废帧）")
    cull.add_argument("--report", required=True, help="筛片报告 CSV（PI SubframeSelector / AstroStack）")
    cull.add_argument("--delete-rejected", action="store_true",
                      help="删除判废帧（默认 dry-run，加 --yes 才删）")
    cull.add_argument("--yes", action="store_true", help="确认删除判废帧")
    cull.add_argument("--dry-run", action="store_true", help="只预览，不写库也不删除")
    cull.add_argument("--json", action="store_true", help="以 JSON 输出")
    cull.set_defaults(func=cmd_cull)

    archive = sub.add_parser("archive", parents=[common],
                             help="把 workspace 副本与 master 归档回 vault（默认 dry-run）")
    archive.add_argument("--no-masters", action="store_true", help="只归档帧，不处理 workspace/stacks")
    archive.add_argument("--yes", action="store_true", help="确认复制/移动并改 DB")
    archive.add_argument("--json", action="store_true", help="以 JSON 输出")
    archive.set_defaults(func=cmd_archive)

    clean = sub.add_parser("clean", parents=[common],
                           help="清理 workspace 工作产物（默认 dry-run）")
    clean.add_argument("--workspace", action="store_true", help="清理 workspace/deliver")
    clean.add_argument("--yes", action="store_true", help="确认删除")
    clean.add_argument("--json", action="store_true", help="以 JSON 输出")
    clean.set_defaults(func=cmd_clean)

    layout = sub.add_parser("layout", parents=[common], help="目录布局维护")
    layout_sub = layout.add_subparsers(dest="layout_action", required=True)
    layout_migrate = layout_sub.add_parser(
        "migrate", parents=[common],
        help="旧布局（sessions/<夜>_<机身>/ 或 目标/机身/夜/）迁到 目标/机身/夜/组/")
    layout_migrate.add_argument("--yes", action="store_true", help="确认执行迁移")
    layout_migrate.add_argument("--undo", default=None, help="按 JSONL 日志回滚迁移")
    layout_migrate.add_argument("--json", action="store_true", help="以 JSON 输出")
    layout_migrate.set_defaults(func=cmd_layout)

    path = sub.add_parser("path", parents=[common], help="库路径体检与根目录重新定位")
    path_sub = path.add_subparsers(dest="path_action", required=True)
    path_check = path_sub.add_parser("check", parents=[common],
                                     help="检查 vault 与 DB 路径（不自动新建 vault）")
    path_check.add_argument("--json", action="store_true", help="以 JSON 输出")
    path_check.set_defaults(func=cmd_path, old=None, new=None, journal=None, yes=False)
    path_rebase = path_sub.add_parser("rebase", parents=[common],
                                      help="替换旧根前缀并更新 DB（默认 dry-run）")
    path_rebase.add_argument("--old", required=True, help="旧根目录")
    path_rebase.add_argument("--new", required=True, help="新根目录")
    path_rebase.add_argument("--yes", action="store_true", help="确认写库")
    path_rebase.add_argument("--json", action="store_true", help="以 JSON 输出")
    path_rebase.set_defaults(func=cmd_path, journal=None)
    path_undo = path_sub.add_parser("undo", parents=[common],
                                    help="按 JSONL 日志回滚重新定位")
    path_undo.add_argument("--journal", required=True, help="path rebase 写出的 JSONL")
    path_undo.add_argument("--json", action="store_true", help="以 JSON 输出")
    path_undo.set_defaults(func=cmd_path, old=None, new=None, yes=False)

    mosaic = sub.add_parser("mosaic", parents=[common],
                            help="马赛克面板清单与三断言")
    mosaic.add_argument("action", choices=("panels", "inventory", "solve", "manifest", "check"))
    mosaic.add_argument("--dir", required=True, help="马赛克帧目录")
    mosaic.add_argument("--solver", default="astap", help="求解器可执行文件名（solve 阶段写计划用）")
    mosaic.add_argument("--json", action="store_true", help="以 JSON 输出")
    mosaic.set_defaults(func=cmd_mosaic)

    writeback = sub.add_parser("writeback", parents=[common],
                               help="实际拍摄量回写计划槽（DONE/PARTIAL/MISSED）")
    writeback.add_argument("--device", default="seestar-s50")
    writeback.add_argument("--date", default=None, help="只回写某夜 YYYY-MM-DD（缺省全部活跃夜）")
    writeback.add_argument("--json", action="store_true", help="以 JSON 输出")
    writeback.set_defaults(func=cmd_writeback)

    reshoot = sub.add_parser("reshoot", parents=[common], help="补拍清单（可标记需补拍）")
    reshoot.add_argument("--min-gap", type=float, default=30.0, help="缺口阈值（分钟）")
    reshoot.add_argument("--apply", action="store_true", help="把目标标记为需补拍")
    reshoot.add_argument("--csv", default=None, help="导出 CSV 路径")
    reshoot.add_argument("--json", action="store_true", help="以 JSON 输出")
    reshoot.set_defaults(func=cmd_reshoot)

    artifact = sub.add_parser("artifact", parents=[common], help="成品登记与验收")
    artifact_sub = artifact.add_subparsers(dest="action", required=True)
    art_reg = artifact_sub.add_parser("register", parents=[common])
    art_reg.add_argument("--target", type=int, required=True)
    art_reg.add_argument("--kind", required=True,
                         help="STACK_LINEAR / STRETCHED / FINAL / PREVIEW")
    art_reg.add_argument("--file", default=None)
    art_reg.add_argument("--parent", type=int, default=None)
    art_reg.add_argument("--notes", default=None)
    art_reg.add_argument("--json", action="store_true")
    art_acc = artifact_sub.add_parser("accept", parents=[common])
    art_acc.add_argument("--id", type=int, required=True)
    art_acc.add_argument("--notes", default=None)
    art_acc.add_argument("--json", action="store_true")
    art_rej = artifact_sub.add_parser("reject", parents=[common])
    art_rej.add_argument("--id", type=int, required=True)
    art_rej.add_argument("--reason", required=True)
    art_rej.add_argument("--deficit-min", type=float, default=0.0)
    art_rej.add_argument("--no-reshoot", action="store_true")
    art_rej.add_argument("--notes", default=None)
    art_rej.add_argument("--json", action="store_true")
    art_list = artifact_sub.add_parser("list", parents=[common])
    art_list.add_argument("--target", type=int, default=None)
    art_list.add_argument("--json", action="store_true")
    artifact.set_defaults(func=cmd_artifact)

    site = sub.add_parser("site", parents=[common],
                          help="静态站点：导出数据 / 回填筛片后自动更新")
    site_sub = site.add_subparsers(dest="site_action", required=True)
    site_export = site_sub.add_parser("export", parents=[common],
                                      help="导出 data.json/data.js 并复制静态站点")
    site_export.add_argument("--out", default="dist/site",
                             help="输出目录（默认 dist/site）")
    site_export.add_argument("--include-paths", action="store_true",
                             help="附带绝对路径（仅私有场景，默认只输出相对路径/聚合）")
    site_export.add_argument("--json", action="store_true", help="以 JSON 输出")
    site_export.set_defaults(func=cmd_site)
    site_ingest = site_sub.add_parser("ingest", parents=[common],
                                      help="回填外部筛片 CSV，并自动重导出站点数据")
    site_ingest.add_argument("--screening", required=True,
                             help="外部筛片结果 CSV（PI SubframeSelector / AstroStack）")
    site_ingest.add_argument("--out", default="dist/site",
                             help="导出目录（默认 dist/site）")
    site_ingest.add_argument("--include-paths", action="store_true",
                             help="附带绝对路径（仅私有场景）")
    site_ingest.add_argument("--delete-rejected", action="store_true",
                             help="同时清理判废文件（默认 dry-run，需再加 --yes）")
    site_ingest.add_argument("--yes", action="store_true",
                             help="确认真的删除判废文件")
    site_ingest.add_argument("--json", action="store_true", help="以 JSON 输出")
    site_ingest.set_defaults(func=cmd_site)

    screen = sub.add_parser("screen", parents=[common],
                            help="筛片清单：导出库内未删除帧与组（0.7.0）")
    screen_sub = screen.add_subparsers(dest="screen_action", required=True)
    screen_export = screen_sub.add_parser(
        "export", parents=[common],
        help="导出 screen_input.csv 与 screen_groups.csv（默认 vault/targets/screen）")
    screen_export.add_argument("--out", default=None, help="输出目录（默认 vault/targets/screen）")
    screen_export.add_argument("--json", action="store_true", help="以 JSON 输出")
    screen_export.set_defaults(func=cmd_screen)

    cloud = sub.add_parser("cloud", parents=[common],
                           help="网盘工具（百度/本地去重；需可选依赖组 cloud）")
    cloud.add_argument("provider", nargs="?", default=None,
                       help="网盘名：baidu / local / 115")
    cloud.add_argument("cloud_args", nargs=argparse.REMAINDER,
                       help="透传给网盘的命令与参数（如 staging-match --target /seestar ...）")
    cloud.set_defaults(func=cmd_cloud)

    return parser


def _add_site_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--site-name", default="默认站点")
    p.add_argument("--lat", type=float, default=39.9)
    p.add_argument("--lon", type=float, default=116.4)
    p.add_argument("--elev", type=float, default=50.0)
    p.add_argument("--bortle", type=int, default=7)
    p.add_argument("--tz", default="Asia/Shanghai")


def main(argv=None) -> int:
    """命令行入口。

    0.6.1：不带参数只打印帮助并返回 0；不 import/启动 Qt，也不需要 PySide6。
    """
    parser = build_parser()
    args_list = list(sys.argv[1:]) if argv is None else list(argv)
    if not args_list:
        parser.print_help()
        return 0
    args = parser.parse_args(args_list)
    handler = getattr(args, "func", None)
    if handler is None:
        parser.print_help()
        return 0
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
