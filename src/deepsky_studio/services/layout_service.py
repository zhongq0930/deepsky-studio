"""旧布局迁移（第十期）：`targets/<目标>/sessions/<夜>_<机身>/` →
`targets/<目标>/<机身>/<天文夜>/`。

纪律：
- 默认 dry-run；`--yes` 才移动目录；
- 每个目录移动后立即写 JSONL 日志并更新 DB 的 frame/session 路径；
- 目标已存在、同名冲突一律跳过并报告，不覆盖；
- `--undo` 按日志逆序搬回，并把 DB 路径改回旧前缀。
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl, read_jsonl
from ..domain.organize import normalize_device, session_dir
from .progress import is_cancelled
from .progress import report as emit

_NIGHT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)$")


@dataclass
class LayoutMove:
    old: Path
    new: Path
    target: str
    device: str
    night: str
    files: int = 0

    def as_dict(self) -> dict:
        return {"old": str(self.old), "new": str(self.new), "target": self.target,
                "device": self.device, "night": self.night, "files": self.files}


@dataclass
class LayoutPlan:
    root: Path
    moves: list[LayoutMove] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    def counts(self) -> dict:
        return {"move": len(self.moves), "conflict": len(self.conflicts),
                "skipped": len(self.skipped),
                "files": sum(m.files for m in self.moves)}

    def as_dict(self) -> dict:
        return {"root": str(self.root), "counts": self.counts(),
                "moves": [m.as_dict() for m in self.moves],
                "conflicts": self.conflicts, "skipped": self.skipped}


@dataclass
class LayoutReport:
    dry_run: bool
    moved: int = 0
    files: int = 0
    conflicts: int = 0
    cancelled: bool = False
    errors: list[dict] = field(default_factory=list)
    journal: Path | None = None
    moves: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {"dry_run": self.dry_run, "moved": self.moved, "files": self.files,
                "conflicts": self.conflicts, "cancelled": self.cancelled,
                "errors": self.errors,
                "journal": str(self.journal) if self.journal else None,
                "moves": self.moves}


class LayoutService:
    def __init__(self, roots, frame_repo, session_repo):
        self._roots = roots
        self._frames = frame_repo
        self._sessions = session_repo

    def plan(self) -> LayoutPlan:
        plan = LayoutPlan(root=self._roots.targets)
        base = self._roots.targets
        if not base.exists():
            return plan
        for target_dir in sorted(p for p in base.iterdir() if p.is_dir()):
            sessions_dir = target_dir / "sessions"
            if not sessions_dir.is_dir():
                continue
            for old in sorted(p for p in sessions_dir.iterdir() if p.is_dir()):
                parsed = _split_legacy_name(old.name)
                if parsed is None:
                    plan.skipped.append({"path": str(old),
                                         "reason": "目录名不是 <夜>_<机身>"})
                    continue
                night, device = parsed
                new = session_dir(self._roots.vault_root, target_dir.name, night, device)
                move = LayoutMove(old=old, new=new, target=target_dir.name,
                                  device=normalize_device(device), night=night,
                                  files=sum(1 for p in old.rglob("*") if p.is_file()))
                if new.exists():
                    plan.conflicts.append({"old": str(old), "new": str(new),
                                           "reason": "目标目录已存在，不覆盖"})
                else:
                    plan.moves.append(move)
        return plan

    def apply(self, plan: LayoutPlan, dry_run: bool = True,
              now: datetime | None = None, progress=None, cancel=None) -> LayoutReport:
        report = LayoutReport(dry_run=dry_run)
        journal = None if dry_run else self._journal_path(now)
        total = len(plan.moves)
        emit(progress, "layout", 0, total, "", f"开始迁移 {total} 个目录")
        processed = 0
        for move in plan.moves:
            if is_cancelled(cancel):
                report.cancelled = True
                break
            if move.new.exists():
                report.conflicts += 1
                report.errors.append({"path": str(move.old), "reason": "目标目录已存在"})
                processed += 1
                emit(progress, "layout", processed, total, move.old, "目标已存在，跳过")
                continue
            if dry_run:
                processed += 1
                emit(progress, "layout", processed, total, move.old, "预演")
                continue
            try:
                move.new.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(move.old), str(move.new))
            except OSError as exc:
                report.errors.append({"path": str(move.old), "reason": str(exc)})
                processed += 1
                emit(progress, "layout", processed, total, move.old, f"失败：{exc}")
                continue
            if journal is not None:
                append_jsonl(journal, move.as_dict())
            self._update_db(move.old, move.new)
            report.moved += 1
            report.files += move.files
            report.moves.append(move.as_dict())
            processed += 1
            emit(progress, "layout", processed, total, move.old, "已迁移")
        if not dry_run:
            self._cleanup_sessions_dirs()
            if report.moved:
                report.journal = journal
        message = "已取消（已迁移目录仍可按日志回滚）" if report.cancelled else "迁移完成"
        emit(progress, "layout", processed, total, "", message)
        return report

    def undo(self, journal: str | Path, now: datetime | None = None) -> LayoutReport:
        path = Path(journal)
        if not path.is_file():
            raise FileNotFoundError(f"迁移日志不存在：{path}")
        report = LayoutReport(dry_run=False)
        for entry in reversed(read_jsonl(path)):
            old = Path(entry["old"])
            new = Path(entry["new"])
            if old.exists():
                report.conflicts += 1
                report.errors.append({"path": str(old), "reason": "旧目录已被占用，无法回滚"})
                continue
            if not new.exists():
                report.errors.append({"path": str(new), "reason": "新目录不存在"})
                continue
            try:
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(new), str(old))
            except OSError as exc:
                report.errors.append({"path": str(new), "reason": str(exc)})
                continue
            self._update_db(new, old)
            report.moved += 1
            report.files += int(entry.get("files") or 0)
            report.moves.append({"old": str(new), "new": str(old),
                                 "target": entry.get("target"),
                                 "device": entry.get("device"),
                                 "night": entry.get("night")})
        return report

    def _update_db(self, old: Path, new: Path) -> None:
        self._frames.replace_path_prefix(str(old), str(new))
        self._sessions.replace_source_prefix(str(old), str(new))

    def _cleanup_sessions_dirs(self) -> None:
        base = self._roots.targets
        if not base.exists():
            return
        for sessions_dir in base.glob("*/sessions"):
            try:
                if not any(sessions_dir.iterdir()):
                    sessions_dir.rmdir()
            except OSError:
                continue

    def _journal_path(self, now: datetime | None = None) -> Path:
        stamp = (now or datetime.now(timezone.utc)).astimezone().strftime("%Y%m%d-%H%M%S")
        return self._roots.logs / f"layout-{stamp}.jsonl"


def _split_legacy_name(name: str) -> tuple[str, str] | None:
    """解析旧目录名 <夜>_<机身>；夜优先按 ISO 日期切分，避免机身含下划线。"""
    match = _NIGHT_RE.match(name)
    if match:
        return match.group(1), match.group(2)
    if "_" in name:
        night, device = name.rsplit("_", 1)
        return night, device
    return None
