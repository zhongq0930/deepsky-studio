"""旧布局迁移（第十二期）：把旧目录里的帧搬到 `目标/机身/夜/组/`。

支持两种旧布局：
- 第三~九期：`targets/<目标>/sessions/<夜>_<机身>/`
- 第十期：`targets/<目标>/<机身>/<夜>/`（帧直接放在夜目录）

纪律：
- 默认 dry-run；`--yes` 才移动文件；
- 组目录名由 FITS 头算出的 滤镜/曝光/gain/bin 决定（缺失值 UNKNOWN/0/1），
  不从旧目录名猜测；非 FITS 文件保持原地并报告；
- 0.7.1：叠加成品迁到 `目标/stacks/机身/组/`，不混进单帧组目录；
- 每个文件移动后立即写 JSONL 日志，并按新路径更新 DB 的 frame 路径；
  session 的 source_dir 更新到夜目录；
- `--undo` 按日志逆序搬回，并把 DB 路径改回旧前缀。
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl, read_jsonl
from ..domain.model.scan import FRAME_TYPE_STACK
from ..domain.organize import group_dir, normalize_device, slug_for, stack_group_dir
from .progress import is_cancelled
from .progress import report as emit

_NIGHT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)$")
_SLUG_RE = re.compile(r"^.+_[0-9.]+s_g[0-9.]+_b[0-9]+$")
_FITS_SUFFIXES = {".fit", ".fits", ".fts"}


@dataclass
class LayoutMove:
    old: Path
    new: Path
    target: str
    device: str
    night: str
    group: str = ""
    files: int = 1
    frame_type: str = "LIGHT"

    def as_dict(self) -> dict:
        return {"old": str(self.old), "new": str(self.new), "target": self.target,
                "device": self.device, "night": self.night,
                "group": self.group, "files": self.files,
                "frame_type": self.frame_type}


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
    def __init__(self, roots, frame_repo, session_repo, scanner=None):
        self._roots = roots
        self._frames = frame_repo
        self._sessions = session_repo
        self._scanner = scanner

    def plan(self) -> LayoutPlan:
        if self._scanner is None:
            raise RuntimeError("旧布局迁移需要 FITS 头读取器（scanner）")
        plan = LayoutPlan(root=self._roots.targets)
        for old_dir, target, night, device in self._legacy_dirs(plan):
            for path in sorted(p for p in old_dir.iterdir() if p.is_file()):
                if path.suffix.lower() not in _FITS_SUFFIXES:
                    plan.skipped.append({"path": str(path),
                                         "reason": "非 FITS 文件，保持原地"})
                    continue
                try:
                    frame = self._scanner.scan(path)
                except Exception as exc:  # noqa: BLE001 - 单帧读不出头就跳过并报告
                    plan.skipped.append({"path": str(path),
                                         "reason": f"读取 FITS 头失败：{exc}"})
                    continue
                slug = slug_for(frame)
                if frame.frame_type == FRAME_TYPE_STACK:
                    # 0.7.1：叠加成品迁到目标/stacks/机身/组/，不再混进单帧组目录。
                    base = stack_group_dir(self._roots.vault_root, target, device, slug)
                else:
                    base = group_dir(self._roots.vault_root, target, night, device, slug)
                new = base / path.name
                if new.exists():
                    plan.conflicts.append({"old": str(path), "new": str(new),
                                           "reason": "目标文件已存在，不覆盖"})
                    continue
                plan.moves.append(LayoutMove(
                    old=path, new=new, target=target,
                    device=normalize_device(device), night=night, group=slug,
                    frame_type=frame.frame_type))
        return plan

    def apply(self, plan: LayoutPlan, dry_run: bool = True,
              now: datetime | None = None, progress=None, cancel=None) -> LayoutReport:
        report = LayoutReport(dry_run=dry_run)
        journal = None if dry_run else self._journal_path(now)
        total = len(plan.moves)
        emit(progress, "layout", 0, total, "", f"开始迁移 {total} 个文件")
        processed = 0
        session_prefixes: set[tuple[str, str]] = set()
        for move in plan.moves:
            if is_cancelled(cancel):
                report.cancelled = True
                break
            processed += 1
            if move.new.exists():
                report.conflicts += 1
                report.errors.append({"path": str(move.old),
                                      "reason": "目标文件已存在"})
                emit(progress, "layout", processed, total, move.old, "目标已存在，跳过")
                continue
            if dry_run:
                emit(progress, "layout", processed, total, move.old, "预演")
                continue
            try:
                move.new.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(move.old), str(move.new))
            except OSError as exc:
                report.errors.append({"path": str(move.old), "reason": str(exc)})
                emit(progress, "layout", processed, total, move.old, f"失败：{exc}")
                continue
            if journal is not None:
                append_jsonl(journal, move.as_dict())
            self._frames.replace_path_prefix(str(move.old), str(move.new))
            if move.frame_type != FRAME_TYPE_STACK:
                # 叠加件不参加 session 的夜目录前缀改写（它的落点不在夜目录下）。
                prefix = (str(move.old.parent), str(move.new.parent.parent))
                if prefix not in session_prefixes:
                    session_prefixes.add(prefix)
                    self._sessions.replace_source_prefix(prefix[0], prefix[1])
            report.moved += 1
            report.files += move.files
            report.moves.append(move.as_dict())
            emit(progress, "layout", processed, total, move.old, "已迁移")
        if not dry_run:
            self._cleanup_empty_dirs()
            if report.moved:
                report.journal = journal
        message = ("已取消（已迁移文件仍可按日志回滚）" if report.cancelled
                   else "迁移完成")
        emit(progress, "layout", processed, total, "", message)
        return report

    def undo(self, journal: str | Path, now: datetime | None = None,
             progress=None, cancel=None) -> LayoutReport:
        path = Path(journal)
        if not path.is_file():
            raise FileNotFoundError(f"迁移日志不存在：{path}")
        entries = read_jsonl(path)
        report = LayoutReport(dry_run=False)
        total = len(entries)
        emit(progress, "layout", 0, total, "", f"开始回滚 {total} 个文件")
        processed = 0
        session_prefixes: set[tuple[str, str]] = set()
        for entry in reversed(entries):
            if is_cancelled(cancel):
                report.cancelled = True
                break
            processed += 1
            old = Path(entry["old"])
            new = Path(entry["new"])
            if old.exists():
                report.conflicts += 1
                report.errors.append({"path": str(old),
                                      "reason": "旧位置已被占用，无法回滚"})
                emit(progress, "layout", processed, total, old, "旧位置已占用，跳过")
                continue
            if not new.exists():
                report.errors.append({"path": str(new), "reason": "新位置文件不存在"})
                emit(progress, "layout", processed, total, new, "文件不存在，跳过")
                continue
            try:
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(new), str(old))
            except OSError as exc:
                report.errors.append({"path": str(new), "reason": str(exc)})
                emit(progress, "layout", processed, total, new, f"失败：{exc}")
                continue
            self._frames.replace_path_prefix(str(new), str(old))
            if str(entry.get("frame_type") or "LIGHT") != FRAME_TYPE_STACK:
                prefix = (str(new.parent.parent), str(old.parent))
                if prefix not in session_prefixes:
                    session_prefixes.add(prefix)
                    self._sessions.replace_source_prefix(prefix[0], prefix[1])
            report.moved += 1
            report.files += int(entry.get("files") or 1)
            report.moves.append({"old": str(new), "new": str(old),
                                 "target": entry.get("target"),
                                 "device": entry.get("device"),
                                 "night": entry.get("night"),
                                 "group": entry.get("group"),
                                 "frame_type": entry.get("frame_type") or "LIGHT"})
            emit(progress, "layout", processed, total, new, "已回滚")
        self._cleanup_empty_dirs()
        emit(progress, "layout", processed, total, "", "回滚完成")
        return report

    # --- 内部 ---
    def _legacy_dirs(self, plan: LayoutPlan):
        """产出 (旧目录, 目标, 夜, 机身)；已是新布局的目录不再处理。"""
        base = self._roots.targets
        if not base.exists():
            return []
        found: list[tuple[Path, str, str, str]] = []
        for target_dir in sorted(p for p in base.iterdir() if p.is_dir()):
            if target_dir.name == "screen":
                continue
            sessions_dir = target_dir / "sessions"
            if sessions_dir.is_dir():
                for old in sorted(p for p in sessions_dir.iterdir() if p.is_dir()):
                    parsed = _split_legacy_name(old.name)
                    if parsed is None:
                        plan.skipped.append({"path": str(old),
                                             "reason": "目录名不是 <夜>_<机身>"})
                        continue
                    night, device = parsed
                    found.append((old, target_dir.name, night, device))
            for device_dir in sorted(p for p in target_dir.iterdir()
                                     if p.is_dir() and p.name not in ("sessions", "stacks")):
                if _SLUG_RE.match(device_dir.name):
                    continue
                for night_dir in sorted(p for p in device_dir.iterdir() if p.is_dir()):
                    if _SLUG_RE.match(night_dir.name):
                        continue               # 组目录：已经是新布局
                    files = [p for p in night_dir.iterdir() if p.is_file()]
                    if any(p.suffix.lower() in _FITS_SUFFIXES for p in files):
                        found.append((night_dir, target_dir.name, night_dir.name,
                                      device_dir.name))
        return found

    def _cleanup_empty_dirs(self) -> None:
        """自底向上删空目录，保留 vault/targets 与 screen。"""
        base = self._roots.targets
        if not base.exists():
            return
        for path in sorted(base.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.name == "screen":
                continue
            try:
                if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                    path.rmdir()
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
