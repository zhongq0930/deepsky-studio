"""organize 服务：扫描 → 生成落位计划 → 确认后执行 → 按日志回滚。

纪律（第十二期）：
- 落位目录只在 vault 内：`<vault_root>/targets/<目标>/<机身>/<天文夜>/<组>/`，
  组目录名 `<滤镜>_<曝光>s_g<gain>_b<bin>`（缺失值 UNKNOWN/0/1）；
- 0.7.1：叠加成品（STACK）不混进单帧组目录，改落
  `<vault_root>/targets/<目标>/stacks/<机身>/<组>/`（与 PI master 约定一致）；
- 默认 dry-run，`--yes` 才移动，绝不把素材移出 vault；
- `--in-place` / `--index-only` 只入库不改文件（in-place 要求素材已在 vault 内）；
- 每次执行写 JSONL 日志（data_root/logs/organize-<时间>.jsonl），undo 按日志逆序搬回；
- 目标冲突（同名不同尺寸）一律不覆盖，进冲突清单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl, move_file, read_jsonl
from ..domain.model.scan import FRAME_TYPE_STACK
from ..domain.organize import OrganizePlan, build_plan, invert_actions, slug_for
from .progress import is_cancelled
from .progress import report as emit


@dataclass
class OrganizeReport:
    moved: int = 0
    skipped: int = 0
    conflicts: int = 0
    stacks_moved: int = 0
    cancelled: bool = False
    errors: list[tuple[Path, str]] = field(default_factory=list)
    journal: Path | None = None
    moved_files: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass
class IndexReport:
    scanned: int = 0
    new_frames: int = 0
    duplicate_frames: int = 0
    stack_frames: int = 0
    rehomed_frames: int = 0
    session_ids: list[int] = field(default_factory=list)
    target_ids: list[int] = field(default_factory=list)
    note: str = ""


@dataclass
class UndoReport:
    restored: int = 0
    missing: int = 0
    conflicts: int = 0
    errors: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class OrganizeService:
    def __init__(self, scanner, roots, indexer=None):
        self._scanner = scanner
        self._roots = roots
        self._indexer = indexer

    def plan(self, source: str | Path, recursive: bool = True,
             source_root: str | Path | None = None) -> OrganizePlan:
        frames = self._scanner.scan_tree(source, recursive=recursive)
        return build_plan(frames, self._roots.vault_root,
                          source_root=source_root or source)

    def scan_count(self, source: str | Path, recursive: bool = True) -> int:
        return len(self._scanner.scan_tree(source, recursive=recursive))

    def preview(self, source: str | Path, recursive: bool = True) -> dict:
        """GUI 预览：一次扫描，同时给出落位计划与 目标×机身×夜×组 汇总。"""
        frames = self._scanner.scan_tree(source, recursive=recursive)
        plan = build_plan(frames, self._roots.vault_root, source_root=source)
        buckets: dict[tuple[str, str, str, str, str], int] = {}
        for frame in frames:
            key = (frame.target or "UNKNOWN", frame.night or "UNKNOWN_NIGHT",
                   frame.device or "unknown-device", slug_for(frame), frame.frame_type)
            buckets[key] = buckets.get(key, 0) + 1
        rows = [{"target": t, "night": n, "device": d, "group": g, "kind": k,
                 "frames": c}
                for (t, n, d, g, k), c in sorted(buckets.items())]
        return {"plan": plan, "counts": plan.counts(), "groups": rows,
                "source": str(Path(source))}

    def index(self, source: str | Path, device: str, site_id: int | None = None,
              timezone: str | None = None, recursive: bool = True,
              rehome: bool = False) -> IndexReport:
        """只入库、不动文件（--in-place / --index-only）。"""
        if self._indexer is None:
            raise RuntimeError("未装配导入索引器，无法执行 index-only")
        result = self._indexer.import_tree(
            source, device_id=device, site_id=site_id, recursive=recursive,
            timezone=timezone, rehome=rehome,
        )
        return self._report(result)

    def index_files(self, paths, device: str, site_id: int | None = None,
                    timezone: str | None = None, rehome: bool = False) -> IndexReport:
        """只入库指定的这批文件（0.7.2：逐机身后按设备分组调用）。"""
        if self._indexer is None:
            raise RuntimeError("未装配导入索引器，无法执行 index-only")
        result = self._indexer.import_files(
            paths, device_id=device, site_id=site_id,
            timezone=timezone, rehome=rehome,
        )
        return self._report(result)

    @staticmethod
    def _report(result) -> IndexReport:
        return IndexReport(
            scanned=result.scanned_frames,
            new_frames=result.new_frames,
            duplicate_frames=result.duplicate_frames,
            stack_frames=result.stack_frames,
            rehomed_frames=result.rehomed_frames,
            session_ids=list(result.session_ids),
            target_ids=list(result.target_ids),
            note=result.note,
        )

    def apply(self, plan: OrganizePlan, journal: str | Path | None = None,
              now: datetime | None = None, progress=None, cancel=None) -> OrganizeReport:
        report = OrganizeReport(skipped=len(plan.duplicates) + len(plan.skipped))
        report.journal = Path(journal) if journal else self._default_journal(now)
        total = len(plan.actions)
        emit(progress, "organize", 0, total, "", f"开始整理 {total} 个文件")
        processed = 0
        for action in plan.actions:
            if is_cancelled(cancel):
                report.cancelled = True
                break
            if action.destination.exists():
                report.conflicts += 1
                processed += 1
                emit(progress, "organize", processed, total, action.source,
                     "目标已存在，跳过")
                continue
            try:
                move_file(action.source, action.destination)
            except OSError as exc:
                report.errors.append((action.source, str(exc)))
                processed += 1
                emit(progress, "organize", processed, total, action.source,
                     f"失败：{exc}")
                continue
            append_jsonl(report.journal, action.as_dict())
            report.moved += 1
            if action.frame_type == FRAME_TYPE_STACK:
                report.stacks_moved += 1
            report.moved_files.append({"source": str(action.source),
                                       "destination": str(action.destination)})
            processed += 1
            emit(progress, "organize", processed, total, action.source, "已移动")
        message = "已取消（已移动文件仍可按日志撤销）" if report.cancelled else "整理完成"
        emit(progress, "organize", processed, total, "", message)
        return report

    def undo(self, journal: str | Path) -> UndoReport:
        report = UndoReport()
        entries = read_jsonl(journal)
        for action in invert_actions(entries):
            if not action.source.exists():
                report.missing += 1
                continue
            if action.destination.exists():
                report.conflicts += 1
                continue
            try:
                move_file(action.source, action.destination)
            except OSError as exc:
                report.errors.append((action.source, str(exc)))
                continue
            report.restored += 1
        return report

    def _default_journal(self, now: datetime | None = None) -> Path:
        stamp = (now or datetime.now(timezone.utc)).astimezone().strftime("%Y%m%d-%H%M%S")
        return self._roots.logs / f"organize-{stamp}.jsonl"
