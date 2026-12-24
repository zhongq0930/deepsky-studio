"""库路径检测与根目录重新定位（第十二期）。

`deepsky path check`：
- 已有 library.db 但配置的 vault 不存在 → 直接失败，**不自动新建空 vault**；
- 统计 DB 里缺失的 session / frame 路径，给出数量与示例；
- 抽样检查 vault 文件是否只读或云占位（OneDrive/Dropbox 等）。

`deepsky path rebase --old <旧根> --new <新根>`：
- 只替换路径前缀（frame.file_path/vault_path/workspace_path、session.source_dir）；
- 默认 dry-run，`--yes` 才写库并写 JSONL 日志，`--undo` 按日志反向替换；
- 子目录改名只报告（新根下找不到的路径列成候选），不猜测、不改名。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl, read_jsonl
from .progress import is_cancelled
from .progress import report as emit

_FILE_ATTRIBUTE_OFFLINE = 0x1000
_FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_SAMPLE_FILES = 20
_EXAMPLES = 5


@dataclass(frozen=True)
class PathIssue:
    code: str
    severity: str          # error | warning
    path: str
    message: str
    hint: str = ""

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "path": self.path,
                "message": self.message, "hint": self.hint}


@dataclass
class PathCheckReport:
    db_path: str
    db_exists: bool
    vault_root: str
    vault_exists: bool
    sessions: int = 0
    sessions_missing: int = 0
    frames: int = 0
    frames_missing: int = 0
    examples: list[str] = field(default_factory=list)
    issues: list[PathIssue] = field(default_factory=list)

    @property
    def blocking(self) -> bool:
        return any(issue.severity == "error" for issue in self.issues)

    @property
    def ok(self) -> bool:
        return not self.blocking

    def as_dict(self) -> dict:
        return {
            "db_path": self.db_path,
            "db_exists": self.db_exists,
            "vault_root": self.vault_root,
            "vault_exists": self.vault_exists,
            "sessions": self.sessions,
            "sessions_missing": self.sessions_missing,
            "frames": self.frames,
            "frames_missing": self.frames_missing,
            "examples": self.examples,
            "issues": [issue.as_dict() for issue in self.issues],
            "blocking": self.blocking,
            "ok": self.ok,
        }


class PathService:
    def __init__(self, roots, session_repo, frame_repo, settings_repo=None,
                 db_path: str | Path | None = None):
        self._roots = roots
        self._sessions = session_repo
        self._frames = frame_repo
        self._settings = settings_repo
        self._db_path = Path(db_path) if db_path else roots.library_db

    # --- check ---
    def check(self) -> PathCheckReport:
        vault = self._roots.vault_root
        report = PathCheckReport(
            db_path=str(self._db_path), db_exists=self._db_path.is_file(),
            vault_root=str(vault), vault_exists=vault.is_dir())

        if report.db_exists and not report.vault_exists:
            report.issues.append(PathIssue(
                code="vault_missing", severity="error", path=str(vault),
                message="已有数据库但 vault 目录不存在（不会自动新建空 vault）",
                hint="确认 vault 是否被移动/改名；或用 "
                     "`deepsky path rebase --old <旧根> --new <新根>` 重新定位。",
            ))

        for row in (self._sessions.list() if self._sessions is not None else []):
            report.sessions += 1
            source = row.get("source_dir")
            if source and not Path(source).is_dir():
                report.sessions_missing += 1
                _add_example(report.examples, str(source))
        for row in (self._frames.all_frames() if self._frames is not None else []):
            report.frames += 1
            path = _frame_path(row)
            if path and not Path(path).is_file():
                report.frames_missing += 1
                _add_example(report.examples, str(path))

        if report.sessions_missing or report.frames_missing:
            report.issues.append(PathIssue(
                code="paths_missing", severity="warning", path=str(vault),
                message=(f"数据库有 {report.frames_missing}/{report.frames} 个帧路径、"
                         f"{report.sessions_missing}/{report.sessions} 个 session 路径不存在"),
                hint="若根目录整体搬迁，用 `deepsky path rebase --old <旧根> --new <新根>`；"
                     "仅子目录改名时请手工处理（本工具不改名、不猜测）。",
            ))

        if report.vault_exists:
            report.issues.extend(self._storage_issues(vault))
        return report

    def _storage_issues(self, vault: Path) -> list[PathIssue]:
        issues: list[PathIssue] = []
        if not os.access(vault, os.W_OK):
            issues.append(PathIssue(
                code="vault_readonly", severity="error", path=str(vault),
                message="vault 目录不可写",
                hint="检查只读属性/权限，或换一个可写目录后 path rebase。",
            ))
        samples = [vault]
        for path in vault.rglob("*"):
            if len(samples) > _SAMPLE_FILES:
                break
            if path.is_file():
                samples.append(path)
        readonly: list[str] = []
        cloud: list[str] = []
        for path in samples[1:]:
            try:
                if not os.access(path, os.W_OK):
                    readonly.append(str(path))
                if _is_cloud_placeholder(path):
                    cloud.append(str(path))
            except OSError:
                continue
        if readonly:
            issues.append(PathIssue(
                code="file_readonly", severity="warning", path=readonly[0],
                message=f"{len(readonly)} 个样本文件只读（例如 {readonly[0]}）",
                hint="去掉只读属性后再整理/删除。",
            ))
        if cloud:
            issues.append(PathIssue(
                code="cloud_placeholder", severity="warning", path=cloud[0],
                message=f"{len(cloud)} 个样本文件是云占位（例如 {cloud[0]}）",
                hint="先让 OneDrive/Dropbox 下载到本地，否则移动或读取会失败。",
            ))
        return issues

    # --- rebase ---
    def rebase(self, old: str | Path, new: str | Path, dry_run: bool = True,
               yes: bool = False, now: datetime | None = None,
               progress=None, cancel=None) -> dict:
        if self._sessions is None or self._frames is None:
            raise RuntimeError("没有数据库，无法重新定位根目录（先 deepsky verify）")
        old_path = Path(str(old)).expanduser().resolve()
        new_path = Path(str(new)).expanduser().resolve()
        if str(old_path) == str(new_path):
            raise ValueError("旧根与新根相同，无需重新定位")
        if not str(old).strip() or not str(new).strip():
            raise ValueError("--old 与 --new 都必须给出")
        preview = dry_run or not yes
        rows = self._plan_rows(old_path)
        session_rows = [r for r in rows["sessions"]]
        frame_rows = [r for r in rows["frames"]]
        samples = ([f"session {r['id']}: {r['source_dir']}" for r in session_rows[:3]]
                   + [f"frame {r['id']}: {_frame_path(r)}" for r in frame_rows[:3]])
        candidates = self._renamed_candidates(frame_rows, old_path, new_path)

        payload = {
            "dry_run": preview, "old": str(old_path), "new": str(new_path),
            "sessions": len(session_rows), "frames": len(frame_rows),
            "samples": samples[:_EXAMPLES],
            "renamed_candidates": candidates[:10],
            "journal": None, "settings_updated": 0, "cancelled": False,
        }
        if preview:
            return payload

        journal = self._journal_path(now)
        emit(progress, "path", 0, 2, "", "开始重新定位根目录")
        if is_cancelled(cancel):
            payload["cancelled"] = True
            return payload
        count = self._frames.replace_path_prefix(str(old_path), str(new_path))
        emit(progress, "path", 1, 2, str(old_path), f"帧路径替换 {count} 条")
        if is_cancelled(cancel):
            append_jsonl(journal, {
                "old": str(old_path), "new": str(new_path), "frames": count,
                "sessions": 0,
                "at": datetime.now(timezone.utc).isoformat(),
            })
            payload.update(journal=str(journal), cancelled=True)
            return payload
        sessions = self._sessions.replace_source_prefix(str(old_path), str(new_path))
        emit(progress, "path", 2, 2, str(new_path), f"session 路径替换 {sessions} 条")
        append_jsonl(journal, {
            "old": str(old_path), "new": str(new_path), "frames": count,
            "sessions": sessions,
            "at": datetime.now(timezone.utc).isoformat(),
        })
        payload["journal"] = str(journal)
        payload["settings_updated"] = self._rebase_settings(old_path, new_path)
        return payload

    def undo(self, journal: str | Path) -> dict:
        if self._sessions is None or self._frames is None:
            raise RuntimeError("没有数据库，无法回滚重新定位")
        path = Path(journal)
        if not path.is_file():
            raise FileNotFoundError(f"重新定位日志不存在：{path}")
        entries = read_jsonl(path)
        restored_frames = 0
        restored_sessions = 0
        for entry in reversed(entries):
            restored_frames += self._frames.replace_path_prefix(entry["new"], entry["old"])
            restored_sessions += self._sessions.replace_source_prefix(
                entry["new"], entry["old"])
            self._rebase_settings(Path(entry["new"]), Path(entry["old"]))
        return {"journal": str(path), "frames": restored_frames,
                "sessions": restored_sessions}

    # --- 内部 ---
    def _plan_rows(self, old: Path) -> dict:
        prefix = str(old)
        sessions = [row for row in self._sessions.list()
                    if _under(row.get("source_dir"), prefix)]
        frames = [row for row in self._frames.all_frames()
                  if any(_under(row.get(key), prefix)
                         for key in ("file_path", "vault_path", "workspace_path"))]
        return {"sessions": sessions, "frames": frames}

    @staticmethod
    def _renamed_candidates(rows, old: Path, new: Path) -> list[dict]:
        """前缀替换后仍找不到的文件：只报告，不改名。"""
        found: list[dict] = []
        for row in rows:
            path = _frame_path(row)
            if not path:
                continue
            try:
                relative = Path(path).relative_to(old)
            except ValueError:
                continue
            target = new / relative
            if not target.exists():
                found.append({"frame_id": row.get("id"), "old": str(path),
                              "expected": str(target),
                              "reason": "新根下不存在，可能子目录已改名"})
        return found

    def _rebase_settings(self, old: Path, new: Path) -> int:
        if self._settings is None:
            return 0
        saved = self._settings.get_json("storage_roots") or {}
        changes = 0
        for key in ("vault_root", "workspace_root"):
            value = saved.get(key)
            if value and _under(value, str(old)):
                saved[key] = str(new) + str(value)[len(str(old)):]
                changes += 1
        if changes:
            self._settings.set_json("storage_roots", saved)
        return changes

    def _journal_path(self, now: datetime | None = None) -> Path:
        stamp = (now or datetime.now(timezone.utc)).astimezone().strftime("%Y%m%d-%H%M%S")
        return self._roots.logs / f"path-rebase-{stamp}.jsonl"


def _frame_path(row) -> str:
    for key in ("vault_path", "workspace_path", "file_path"):
        value = row.get(key)
        if value:
            return str(value)
    return ""


def _under(value, prefix: str) -> bool:
    if not value:
        return False
    text = str(value)
    return text == prefix or text.startswith(prefix + os.sep)


def _add_example(examples: list[str], path: str) -> None:
    if len(examples) < _EXAMPLES and path not in examples:
        examples.append(path)


def _is_cloud_placeholder(path: Path) -> bool:
    try:
        attributes = getattr(path.stat(), "st_file_attributes", 0)
    except OSError:
        return False
    flags = _FILE_ATTRIBUTE_OFFLINE | _FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
    return bool(attributes & flags)
