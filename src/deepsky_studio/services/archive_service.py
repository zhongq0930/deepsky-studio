"""archive / clean：把本地工作副本收回到 vault（第七期）。

- archive 默认 dry-run；`--yes` 才复制/移动并改 DB：
  * workspace 有副本、vault 缺失 → 复制到 vault_path，再删本地副本；
  * 删除本地副本后 storage_state='VAULT'、workspace_path 清空；
  * workspace/stacks 下的 master 复制到 vault/stacks，成功后删本地。
- clean --workspace：清空 workspace/deliver（默认 dry-run）。
- 删除范围只限 vault_root / workspace_root 内，越界一律拒绝。
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl
from ..app.paths import FrameLocation
from .progress import is_cancelled
from .progress import report as emit


@dataclass
class ArchiveReport:
    dry_run: bool
    frames: int = 0
    frames_copied: int = 0
    frames_archived: int = 0
    masters_copied: int = 0
    masters_removed: int = 0
    skipped: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    log: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "frames": self.frames,
            "frames_copied": self.frames_copied,
            "frames_archived": self.frames_archived,
            "masters_copied": self.masters_copied,
            "masters_removed": self.masters_removed,
            "skipped": self.skipped,
            "errors": self.errors,
            "log": str(self.log) if self.log else None,
        }


class ArchiveService:
    def __init__(self, roots, frame_repo, rollup=None):
        self._roots = roots
        self._frames = frame_repo
        self._rollup = rollup

    def run(self, dry_run: bool = True, include_masters: bool = True,
            now: datetime | None = None) -> ArchiveReport:
        report = ArchiveReport(dry_run=dry_run)
        journal = None if dry_run else self._journal_path(now)
        touched_sessions: set[int] = set()

        for row in self._frames.all_frames():
            if str(row.get("storage_state") or "") == "DELETED":
                continue
            location = FrameLocation.from_row(row)
            workspace = location.workspace
            if workspace is None or not workspace.is_file():
                continue
            vault = location.vault
            if vault is None:
                report.errors.append(f"frame {row.get('id')} 缺少 vault_path，无法归档")
                continue
            if not self._roots.under_vault(vault) or not self._roots.under_workspace(workspace):
                report.errors.append(f"frame {row.get('id')} 路径越界，拒绝归档")
                continue
            if vault.is_file() and vault.stat().st_size != workspace.stat().st_size:
                report.errors.append(
                    f"frame {row.get('id')} vault 与 workspace 尺寸不一致，拒绝覆盖")
                continue
            if vault.exists() and vault.resolve() == workspace.resolve():
                # vault 与 workspace 同路径（单根模式）：只清 DB 指针，不删文件。
                if not dry_run:
                    self._frames.set_storage(int(row["id"]), str(vault), None, "VAULT")
                    touched_sessions.add(int(row["session_id"]))
                    report.frames_archived += 1
                continue

            report.frames += 1
            if not vault.is_file():
                report.frames_copied += 1
                if not dry_run:
                    try:
                        vault.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(workspace, vault)
                    except OSError as exc:
                        report.errors.append(f"{workspace} -> {vault}: {exc}")
                        continue
            if dry_run:
                continue
            try:
                workspace.unlink()
            except OSError as exc:
                report.errors.append(f"{workspace}: {exc}")
                continue
            self._frames.set_storage(int(row["id"]), str(vault), None, "VAULT")
            touched_sessions.add(int(row["session_id"]))
            report.frames_archived += 1
            if journal is not None:
                append_jsonl(journal, {
                    "kind": "FRAME", "frame_id": row.get("id"),
                    "vault_path": str(vault), "workspace_path": str(workspace),
                    "archived_at": datetime.now(timezone.utc).isoformat(),
                })

        if include_masters:
            self._archive_masters(report, journal, dry_run)

        for session_id in sorted(touched_sessions):
            if self._rollup is not None:
                self._rollup(session_id)
        if journal is not None and (report.frames_archived or report.masters_removed):
            report.log = journal
        return report

    # --- 内部 ---
    def _archive_masters(self, report: ArchiveReport, journal: Path | None,
                         dry_run: bool) -> None:
        source_root = self._roots.stacks
        if not source_root.exists():
            return
        for path in sorted(p for p in source_root.rglob("*") if p.is_file()):
            relative = path.relative_to(source_root)
            # 第十二期：master 归档到 vault/targets/<目标>/stacks/（相对路径含 机身/目标/组）。
            parts = relative.parts
            if len(parts) >= 2:
                target, rest = parts[1], (parts[0],) + parts[2:]
            else:
                target, rest = "UNKNOWN", parts
            destination = self._roots.target_stacks(target).joinpath(*rest)
            if destination.is_file() and destination.stat().st_size != path.stat().st_size:
                report.errors.append(f"master 尺寸不一致，拒绝覆盖：{destination}")
                continue
            if not destination.is_file():
                report.masters_copied += 1
                if not dry_run:
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, destination)
                    except OSError as exc:
                        report.errors.append(f"{path} -> {destination}: {exc}")
                        continue
            if destination.resolve() == path.resolve():
                continue
            if dry_run:
                continue
            try:
                path.unlink()
            except OSError as exc:
                report.errors.append(f"{path}: {exc}")
                continue
            report.masters_removed += 1
            if journal is not None:
                append_jsonl(journal, {
                    "kind": "MASTER", "source": str(path),
                    "vault_path": str(destination),
                    "archived_at": datetime.now(timezone.utc).isoformat(),
                })

    def _journal_path(self, now: datetime | None = None) -> Path:
        stamp = (now or datetime.now(timezone.utc)).astimezone().strftime("%Y%m%d-%H%M%S")
        return self._roots.logs / f"archive-{stamp}.jsonl"


def clean_workspace(roots, dry_run: bool = True, progress=None, cancel=None) -> dict:
    """清空 workspace/deliver；默认只统计不删除。

    第十一期：逐文件删除并回报进度，取消后立即停手；返回已删除数量。
    """
    root = roots.deliver
    files = sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []
    total = len(files)
    emit(progress, "clean", 0, total, "", f"开始清理 {root}")
    size = 0
    deleted = 0
    cancelled = False
    errors: list[str] = []
    processed = 0
    for path in files:
        if is_cancelled(cancel):
            cancelled = True
            break
        processed += 1
        try:
            size += path.stat().st_size
        except OSError:
            pass
        if dry_run:
            emit(progress, "clean", processed, total, path, "预演")
            continue
        try:
            path.unlink()
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            emit(progress, "clean", processed, total, path, f"失败：{exc}")
            continue
        deleted += 1
        emit(progress, "clean", processed, total, path, "已删除")
    if not dry_run:
        _remove_empty_dirs(root)
        root.mkdir(parents=True, exist_ok=True)
    message = (f"已取消，已删除 {deleted} 个文件 / {size} 字节"
               if cancelled else f"清理完成，已删除 {deleted} 个文件 / {size} 字节")
    emit(progress, "clean", processed, total, "", message)
    return {
        "root": str(root),
        "dry_run": dry_run,
        "files": total,
        "bytes": size,
        "deleted": deleted,
        "cancelled": cancelled,
        "errors": errors,
    }


def _remove_empty_dirs(root: Path) -> None:
    """自底向上删空目录，保留 root 本身（workspace/deliver 仍可用）。"""
    if not root.exists():
        return
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            try:
                path.rmdir()
            except OSError:
                continue
