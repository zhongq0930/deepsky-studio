"""GUI 门面：把容器里的服务收敛成页面直接可用的读写视图（第八期）。

刻意不 import PySide6：门面可以脱离 Qt 单独测试，GUI 只是它的消费者。
GUI 只做展示与确认，所有业务判断都在 services：
- 整理：OrganizeService（预览/执行/撤销）+ ImportService（入库/索引）
- 筛片：ScreeningService（导出输入/回填结果）+ CullService（判废/删除）
- 计划：PlanningService / PlanExportService
- 补拍：ReshootService
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from ..app.paths import DataRoots
from ..services.preflight_service import PreflightError, PreflightService

_STORAGE_KEY = "storage_roots"


@dataclass
class SetupSpec:
    site_name: str = "默认站点"
    lat: float = 39.9
    lon: float = 116.4
    elevation_m: float = 50.0
    bortle: int = 7
    timezone: str = "Asia/Shanghai"
    device: str = "seestar-s50"
    catalogs: tuple[str, ...] = ()


class GuiFacade:
    def __init__(self, container):
        self._container = container
        self._preflight = PreflightService()
        self._vault_missing = False
        initial = container.roots
        self._explicit_roots = (initial.vault_root != initial.root
                                or initial.workspace_root != initial.root)
        saved = container.settings_repo.get_json(_STORAGE_KEY) or {}
        self._storage_configured = bool(saved) or self._explicit_roots
        if saved and not self._explicit_roots:
            try:
                # 第十二期：主链路只有 vault；旧配置里的 workspace 忽略。
                vault = saved.get("vault_root")
                self._apply_roots(DataRoots.resolve(initial.root, vault_root=vault,
                                                    workspace_root=vault),
                                  ensure=False)
            except OSError:
                self._storage_configured = False
        vault_root = self.roots.vault_root
        has_data = bool(container.session_repo.list()) or bool(
            container.frame_repo.all_frames())
        if has_data and not vault_root.is_dir():
            # 已有库但 vault 不存在：不自动新建空 vault，交给「检查库路径」报错。
            self._vault_missing = True
        else:
            container.roots.ensure()
        self._plan_preview: list[dict] | None = None
        self._plan_device: str | None = None
        self._last_journal: Path | None = None

    # --- 首启向导 ---
    def needs_setup(self) -> bool:
        return not self._container.device_repo.list()

    def setup(self, spec: SetupSpec) -> dict:
        from .bootstrap_helpers import seed_defaults

        return seed_defaults(self._container, spec)

    @property
    def roots(self):
        return self._container.roots

    # --- 双根配置（第九期） ---
    def storage_configured(self) -> bool:
        return self._storage_configured

    def storage_settings(self) -> dict:
        return {
            "vault_root": str(self.roots.vault_root),
            "workspace_root": str(self.roots.workspace_root),
            "configured": self.storage_configured(),
            "vault_missing": self._vault_missing,
        }

    def save_vault_root(self, vault_root: str) -> dict:
        """第十二期主链路：只保存 vault（源目录每次整理时选择）。"""
        return self.save_storage_roots(vault_root, vault_root)

    def save_storage_roots(self, vault_root: str, workspace_root: str) -> dict:
        vault_root = str(Path(vault_root).expanduser().resolve())
        workspace_root = str(Path(workspace_root or vault_root).expanduser().resolve())
        issues = []
        issues += self._preflight.validate_root(vault_root, "vault")
        issues += self._preflight.validate_root(workspace_root, "workspace")
        if issues:
            raise ValueError("\n".join(issue.text() for issue in issues))
        new_roots = DataRoots.resolve(self.roots.root, vault_root=vault_root,
                                      workspace_root=workspace_root)
        self._apply_roots(new_roots)
        self._container.settings_repo.set_json(_STORAGE_KEY, {
            "vault_root": str(new_roots.vault_root),
            "workspace_root": str(new_roots.workspace_root),
        })
        self._storage_configured = True
        self._vault_missing = False
        return self.storage_settings()

    def preflight_storage(self, source: str) -> dict:
        return self._preflight.check(
            source, self.roots.vault_root, self.roots.workspace_root).as_dict()

    def _apply_roots(self, roots: DataRoots, ensure: bool = True) -> None:
        self._container.roots = roots
        self._container.import_service.set_roots(roots)
        if ensure:
            roots.ensure()

    # --- 旧布局迁移（第十期） ---
    def layout_preview(self) -> dict:
        service = self._layout_service()
        return service.plan().as_dict()

    def layout_migrate(self, confirm: bool = False, undo: str | None = None) -> dict:
        service = self._layout_service()
        if undo:
            return service.undo(undo).as_dict()
        plan = service.plan()
        if not confirm:
            return {"dry_run": True, **plan.as_dict()}
        return service.apply(plan, dry_run=False).as_dict()

    def layout_undo(self, journal: str | None = None) -> dict:
        path = journal or self.layout_last_journal()
        if not path:
            raise FileNotFoundError("没有可回滚的布局迁移日志")
        return self._layout_service().undo(path).as_dict()

    def layout_last_journal(self) -> str | None:
        logs = sorted(self.roots.logs.glob("layout-*.jsonl"))
        return str(logs[-1]) if logs else None

    def _layout_service(self):
        from ..services.layout_service import LayoutService

        return LayoutService(self.roots, self._container.frame_repo,
                             self._container.session_repo, scanner=self._scanner())

    # --- 库路径体检与重新定位（第十二期） ---
    def path_check(self) -> dict:
        return self._path_service().check().as_dict()

    def path_rebase_preview(self, old: str, new: str) -> dict:
        return self._path_service().rebase(old, new, dry_run=True)

    def path_rebase_apply(self, old: str, new: str) -> dict:
        payload = self._path_service().rebase(old, new, dry_run=False, yes=True)
        # 重新定位后把主链路切到新根，后续整理/筛片直接写新位置。
        self.save_vault_root(new)
        return payload

    def path_rebase_undo(self, journal: str | None = None) -> dict:
        path = journal or self.path_last_rebase_journal()
        if not path:
            raise FileNotFoundError("没有可回滚的重新定位日志")
        return self._path_service().undo(path)

    def path_last_rebase_journal(self) -> str | None:
        logs = sorted(self.roots.logs.glob("path-rebase-*.jsonl"))
        return str(logs[-1]) if logs else None

    def _path_service(self):
        from ..services.path_service import PathService

        return PathService(self.roots, self._container.session_repo,
                           self._container.frame_repo,
                           settings_repo=self._container.settings_repo,
                           db_path=self._container.db.path)

    def device_ids(self) -> list[str]:
        return [device.id for device in self._container.device_repo.list()]

    # --- 素材整理（写） ---
    def organize_preview(self, source: str, device: str | None = None) -> dict:
        preflight = self._preflight.check(
            source, self.roots.vault_root, self.roots.workspace_root)
        service = self._organize_service(device)
        preview = service.preview(source) if not preflight.blocking else {
            "source": str(source), "counts": {}, "groups": [], "plan": None}
        plan = preview["plan"]
        moves = [{"source": str(a.source), "destination": str(a.destination)}
                 for a in (plan.actions[:200] if plan else [])]
        return {
            "source": preview["source"],
            "vault_root": str(self.roots.vault_root),
            "workspace_root": str(self.roots.workspace_root),
            "preflight": preflight.as_dict(),
            "counts": preview["counts"],
            "groups": preview["groups"],
            "moves": moves,
            "conflicts": [{"source": str(a.source), "reason": reason}
                          for a, reason in (plan.conflicts if plan else [])],
        }

    def organize_apply(self, source: str, device: str, index: bool = True) -> dict:
        device = device or (self.device_ids()[0] if self.device_ids() else "seestar-s50")
        preflight = self._preflight.check(
            source, self.roots.vault_root, self.roots.workspace_root)
        if preflight.blocking:
            raise PreflightError(preflight)
        service = self._organize_service(device)
        plan = service.plan(source)
        report = service.apply(plan)
        self._last_journal = report.journal
        payload = {
            "moved": report.moved,
            "moved_files": report.moved_files,
            "skipped": report.skipped,
            "conflicts": report.conflicts,
            "journal": str(report.journal) if report.journal else None,
            "errors": [f"{path}: {error}" for path, error in report.errors],
            "index": None,
        }
        if index and report.ok:
            payload["index"] = self.index_files(
                [item["destination"] for item in report.moved_files], device,
                source=str(self.roots.targets))
        return payload

    def organize_undo(self, journal: str | None = None) -> dict:
        path = journal or (str(self._last_journal) if self._last_journal else None)
        if not path:
            path = self.organize_last_journal()
        if not path:
            raise FileNotFoundError("没有可回滚的整理日志")
        report = self._organize_service(None).undo(path)
        return {"journal": str(path), "restored": report.restored,
                "missing": report.missing, "conflicts": report.conflicts,
                "errors": [f"{src}: {err}" for src, err in report.errors]}

    def organize_last_journal(self) -> str | None:
        logs = sorted(self.roots.logs.glob("organize-*.jsonl"))
        return str(logs[-1]) if logs else None

    def index_material(self, source: str, device: str,
                       verdict_path: str | None = None) -> dict:
        from ..app.bootstrap import ensure_device

        device = device or (self.device_ids()[0] if self.device_ids() else "seestar-s50")
        ensure_device(self._container, device,
                      Path(self._container.resources_dir) / "profiles" / f"{device}.yaml")
        result = self._container.import_service.import_tree(
            source, device_id=device, site_id=1, verdict_path=verdict_path)
        return self._index_payload(result)

    def index_files(self, paths, device: str, source: str | None = None,
                    progress=None, cancel=None) -> dict:
        """只入库给定文件（0.5.2：整理后只索引本批落位，不再全库重扫）。"""
        from ..app.bootstrap import ensure_device

        device = device or (self.device_ids()[0] if self.device_ids() else "seestar-s50")
        ensure_device(self._container, device,
                      Path(self._container.resources_dir) / "profiles" / f"{device}.yaml")
        result = self._container.import_service.import_files(
            paths, device_id=device, site_id=1,
            source_dir=source, progress=progress, cancel=cancel)
        return self._index_payload(result)

    @staticmethod
    def _index_payload(result) -> dict:
        return {
            "scanned": result.scanned_frames,
            "new": result.new_frames,
            "duplicate": result.duplicate_frames,
            "accepted": result.accepted_frames,
            "rejected": result.rejected_frames,
            "stacks": result.stack_frames,
            "sessions": result.session_ids,
            "targets": result.target_ids,
            "matched_slots": result.matched_slots,
            "note": result.note,
        }

    # --- 后台任务工厂（第十一期）：GUI 线程只更新 UI，工作线程自建 DB 连接 ---
    def organize_task(self, source: str, device: str, index: bool = True):
        """返回 `task(progress, cancel)`：整理 + 可选入库，全部在后台线程执行。"""
        source = str(source)
        device = device or "seestar-s50"

        def task(progress, cancel):
            from ..app.bootstrap import ensure_device
            from ..services.organize_service import OrganizeService

            preflight = self._preflight.check(
                source, self.roots.vault_root, self.roots.workspace_root)
            if preflight.blocking:
                raise PreflightError(preflight)
            with self._worker() as container:
                ensure_device(container, device,
                              Path(container.resources_dir) / "profiles" / f"{device}.yaml")
                service = OrganizeService(self._scanner(device), container.roots,
                                          indexer=container.import_service)
                plan = service.plan(source)
                report = service.apply(plan, progress=progress, cancel=cancel)
                payload = {
                    "moved": report.moved,
                    "moved_files": report.moved_files,
                    "skipped": report.skipped,
                    "conflicts": report.conflicts,
                    "cancelled": report.cancelled,
                    "journal": str(report.journal) if report.journal else None,
                    "errors": [f"{path}: {error}" for path, error in report.errors],
                    "index": None,
                }
                if index and report.ok and not report.cancelled:
                    # 0.5.2：只入库本次落位文件，不再 import_tree(roots.targets) 全库重扫。
                    destinations = [item["destination"] for item in report.moved_files]
                    if destinations:
                        result = container.import_service.import_files(
                            destinations, device_id=device, site_id=1,
                            source_dir=container.roots.targets,
                            progress=progress, cancel=cancel)
                        payload["index"] = {
                            "scanned": result.scanned_frames,
                            "new": result.new_frames,
                            "duplicate": result.duplicate_frames,
                            "matched_slots": result.matched_slots,
                            "note": result.note,
                        }
                return payload

        return task

    def index_task(self, source: str, device: str, verdict_path: str | None = None):
        """「仅入库/索引」后台任务：带进度与取消，不在 GUI 主线程同步跑。"""
        source = str(source)
        device = device or "seestar-s50"
        verdict = str(verdict_path) if verdict_path else None

        def task(progress, cancel):
            from ..app.bootstrap import ensure_device

            with self._worker() as container:
                ensure_device(container, device,
                              Path(container.resources_dir) / "profiles" / f"{device}.yaml")
                result = container.import_service.import_tree(
                    source, device_id=device, site_id=1, verdict_path=verdict,
                    progress=progress, cancel=cancel)
                return self._index_payload(result)

        return task

    def layout_task(self, undo: str | None = None):
        """旧布局迁移 / 回滚任务（后台线程内新建 DB 连接）。"""
        undo_path = str(undo) if undo else None

        def task(progress, cancel):
            from ..services.layout_service import LayoutService

            with self._worker() as container:
                service = LayoutService(container.roots, container.frame_repo,
                                        container.session_repo,
                                        scanner=self._scanner())
                if undo_path:
                    return service.undo(undo_path, progress=progress,
                                        cancel=cancel).as_dict()
                plan = service.plan()
                return service.apply(plan, dry_run=False, progress=progress,
                                     cancel=cancel).as_dict()

        return task

    def cull_task(self, report_path: str, delete_rejected: bool = False,
                  confirm: bool = False, dry_run: bool = False):
        """回填筛片结果 + 可选删除判废帧（后台线程内新建 DB 连接）。"""
        report_path = str(report_path)

        def task(progress, cancel):
            from ..services.cull_service import CullService
            from ..services.screening_service import ScreeningService

            with self._worker() as container:
                cull = CullService(container.roots, container.frame_repo,
                                   session_repo=container.session_repo,
                                   rollup=container.import_service.rollup_hours)
                service = ScreeningService(container.roots, self._scanner(),
                                           frame_repo=container.frame_repo, cull=cull)
                return service.backfill(report_path, delete_rejected=delete_rejected,
                                        yes=confirm, dry_run=dry_run,
                                        progress=progress, cancel=cancel)

        return task

    def clean_task(self, dry_run: bool = False):
        """清理 workspace/deliver（不读写 DB，只回报已删除数量）。"""
        from ..services.archive_service import clean_workspace

        def task(progress, cancel):
            return clean_workspace(self.roots, dry_run=dry_run,
                                   progress=progress, cancel=cancel)

        return task

    @contextmanager
    def _worker(self):
        from ..app.composition import build_container

        container = build_container(self._container.db.path,
                                    self._container.resources_dir,
                                    roots=self.roots)
        try:
            yield container
        finally:
            container.db.close()

    # --- 筛片（写） ---
    def screen_paths(self) -> dict:
        return {
            "dir": str(self.roots.screen),
            "input": str(self.roots.screen / "screen_input.csv"),
            "result": str(self.roots.screen / "screen_result.csv"),
        }

    def screen_export(self, source: str | None = None,
                      destination: str | None = None) -> dict:
        service = self._screen_service()
        exported = service.export_input(source or None, destination or None)
        return exported.as_dict()

    def screen_backfill(self, report_path: str, delete_rejected: bool = False,
                        confirm: bool = False, dry_run: bool = False) -> dict:
        service = self._screen_service()
        return service.backfill(report_path, delete_rejected=delete_rejected,
                                yes=confirm, dry_run=dry_run)

    def screen_pi_subframe(self) -> dict:
        """可选（高级页）：按分组产物批量调用 PI SubframeSelector；主链路不经过这里。"""
        from ..adapters.pi import load_subframe_params
        from ..services.pi_subframe_service import PiSubframeService

        params_path = Path(self._container.resources_dir) / "pi" / "subframe_defaults.yaml"
        params = load_subframe_params(params_path)
        service = PiSubframeService(self.roots, params, params_path=params_path)
        return service.run(all_groups=True, execute=True, background=True).as_dict()

    # --- 计划（写） ---
    def _night_rows(self, nights) -> list[dict]:
        rows: list[dict] = []
        for night in nights:
            for slot in night.slots:
                target = self._container.target_repo.get(slot.target_id)
                rows.append({
                    "night_date": night.night_date,
                    "version": night.version,
                    "start": slot.start_utc.strftime("%H:%M"),
                    "end": slot.end_utc.strftime("%H:%M"),
                    "target": target.designation if target else str(slot.target_id),
                    "filter": slot.filter or "UNKNOWN",
                    "planned_min": round(slot.planned_exposure_min, 1),
                    "max_alt": round(slot.max_alt_deg, 1),
                    "status": slot.status,
                })
        return rows

    def generate_plan(self, device: str, week_start: str, nights: int = 7,
                      catalog_ids: list[str] | None = None,
                      persist: bool = False) -> dict:
        from ..domain.planning import PlanConstraints

        start = (week_start if isinstance(week_start, date)
                 else datetime.strptime(str(week_start), "%Y-%m-%d").date())
        week = self._container.planning_service.generate_week(
            device_id=device, catalog_ids=catalog_ids or None,
            week_start=start, constraints=PlanConstraints(),
            nights=max(1, int(nights)), persist=persist,
        )
        rows = self._night_rows(week)
        self._plan_device = device
        self._plan_preview = None if persist else rows
        return {"rows": rows, "nights": len(week), "slots": len(rows),
                "mode": "已写入数据库" if persist else "DRY-RUN（未写库）"}

    def export_plan(self, device: str, out_dir: str,
                    formats: tuple[str, ...] = ("csv", "json", "png")) -> dict:
        return self._container.plan_export_service.export(device, out_dir, formats)

    def plan_rows(self, device_id: str | None = None) -> list[dict]:
        if self._plan_preview is not None:
            return self._plan_preview
        device = (device_id or self._plan_device or
                  (self.device_ids()[0] if self.device_ids() else "seestar-s50"))
        return self._night_rows(self._container.plan_repo.load_active(device))

    # --- 统计 / 补拍（写） ---
    def channel_summary(self) -> dict:
        rows = self.channel_rows()
        return {
            "channels": len(rows),
            "ideal_h": round(sum(float(r["ideal_h"] or 0.0) for r in rows), 2),
            "accumulated_h": round(sum(float(r["accumulated_h"] or 0.0) for r in rows), 2),
            "gap_h": round(sum(float(r["gap_min"] or 0.0) for r in rows) / 60.0, 2),
        }

    def reshoot_apply(self, min_gap_min: float = 30.0) -> dict:
        rows = self.reshoot_rows(min_gap_min)
        changed = self._container.reshoot_service.apply(rows)
        return {"rows": len(rows), "changed": changed}

    # --- 只读页面 ---
    def channel_rows(self) -> list[dict]:
        return [{
            "target": row.get("designation") or str(row["target_id"]),
            "channel": row.get("channel"),
            "ideal_h": row.get("ideal_h"),
            "accumulated_h": round(float(row.get("accumulated_h") or 0.0), 2),
            "gap_min": row.get("gap_minutes"),
            "last_shot": row.get("last_shot_date") or "-",
        } for row in self._container.channel_service.progress_detailed()]

    def library_rows(self) -> list[dict]:
        rows: list[dict] = []
        for session in self._container.session_repo.list():
            target = (self._container.target_repo.get(session["target_id"])
                      if session.get("target_id") else None)
            rows.append({
                "session_id": session["id"],
                "target": target.designation if target else "-",
                "night": session.get("night_date") or "-",
                "filter": session.get("filter") or "UNKNOWN",
                "frames": session.get("total_frames") or 0,
                "accepted": session.get("accepted_frames") or 0,
                "effective_h": round(float(session.get("effective_exposure_h") or 0.0), 2),
            })
        return rows

    def reshoot_rows(self, min_gap_min: float = 30.0) -> list[dict]:
        return [{
            "target_id": row["target_id"],
            "target": row["designation"],
            "channel": row["channel"],
            "deficit_h": row["deficit_h"],
            "gap_min": row["gap_minutes"],
            "last_shot": row["last_shot_date"] or "-",
        } for row in self._container.reshoot_service.suggest(min_gap_min=min_gap_min)]

    def config_rows(self) -> list[dict]:
        rows: list[dict] = []
        for device in self._container.device_repo.list():
            site = self._container.site_repo.get(device.site_id) if device.site_id else None
            rows.append({
                "kind": "设备",
                "name": device.id,
                "detail": f"{device.display_name} · {device.focal_length_mm:.0f}mm · "
                          f"{device.res_x}×{device.res_y}",
                "site": site.name if site else "-",
            })
        for site_id in range(1, 10):
            site = self._container.site_repo.get(site_id)
            if site is None:
                continue
            rows.append({
                "kind": "站点", "name": site.name,
                "detail": f"{site.lat:.3f}, {site.lon:.3f} · Bortle {site.bortle} · {site.timezone}",
                "site": "-",
            })
        rows.append({
            "kind": "数据根", "name": "library.db",
            "detail": str(self._container.db.path), "site": "-",
        })
        rows.append({"kind": "vault", "name": "vault_root",
                     "detail": str(self.roots.vault_root), "site": "-"})
        rows.append({"kind": "workspace", "name": "workspace_root",
                     "detail": str(self.roots.workspace_root), "site": "-"})
        return rows

    def data_root(self) -> Path:
        return Path(self._container.db.path).parent

    def catalog_ids(self) -> list[str]:
        directory = Path(self._container.resources_dir) / "catalogs"
        return sorted(p.stem for p in directory.glob("*.csv"))

    # --- 高级入口（可选，不影响主链路） ---
    def advanced_pi_preview(self) -> dict:
        from ..adapters.pi import load_params
        from ..services.pi_service import PiService

        params_path = Path(self._container.resources_dir) / "pi" / "wbpp_defaults.yaml"
        service = PiService(self.roots, load_params(params_path))
        ledgers = service.prepare()
        return {
            "devices": {
                device: {
                    "groups": len(ledger.entries),
                    "pending": sum(1 for e in ledger.entries if e.status == "PENDING"),
                } for device, ledger in ledgers.items()
            },
            "ledger_root": str(self.roots.pi),
        }

    def advanced_hint(self) -> str:
        return ("group / pi / mosaic 是可选高级入口，主链路不需要先分组。\n"
                "整理后的 targets/<目标>/<机身>/<夜>/<组>/ 已可直接做 WBPP 批次，"
                "也不要求硬链接交付包。\n"
                "需要的仍可用 CLI：\n"
                "  deepsky pi --run [--output DIR]\n"
                "  deepsky mosaic check --dir <马赛克目录>")

    # --- 内部装配 ---
    def _scanner(self, device: str | None = None):
        from ..adapters.imaging import FilterAliasNormalizer, HeaderScanner

        alias = Path(self._container.resources_dir) / "rules" / "filter_alias.yaml"
        normalizer = FilterAliasNormalizer(alias) if alias.exists() else None
        return HeaderScanner(device=device or None, filter_normalizer=normalizer)

    def _organize_service(self, device: str | None):
        from ..services.organize_service import OrganizeService

        return OrganizeService(self._scanner(device), self.roots,
                               indexer=self._container.import_service)

    def _screen_service(self):
        from ..services.cull_service import CullService
        from ..services.screening_service import ScreeningService

        cull = CullService(self.roots, self._container.frame_repo,
                           session_repo=self._container.session_repo,
                           rollup=self._container.import_service.rollup_hours)
        return ScreeningService(self.roots, self._scanner(),
                                frame_repo=self._container.frame_repo, cull=cull)

    def close(self) -> None:
        self._container.db.close()


def now_label() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
