"""cull 服务：读 PI SubframeSelector / AstroStack 报告，回写通过/判废。

纪律（第七期）：
- 筛片结论与存储位置分离：先写 qc_status，再处理删除；
- `--delete-rejected` 默认 dry-run，只有 `--yes` 才真正删文件；
- 删除只作用于 vault_root / workspace_root 内的路径，越界一律拒绝；
- 删除写 JSONL 日志，DB 标 storage_state='DELETED'，但保留 qc_status 历史；
- 判废/删除的帧不参与进度与缺口统计。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl
from ..adapters.verdict import VerdictManifest
from ..app.paths import FrameLocation
from .progress import is_cancelled
from .progress import report as emit


@dataclass
class CullReport:
    dry_run: bool
    delete_rejected: bool
    reported: int = 0
    matched: int = 0
    accepted: int = 0
    rejected: int = 0
    deleted: int = 0
    cancelled: bool = False
    planned_deletes: list[str] = field(default_factory=list)
    unmatched: int = 0
    skipped: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    log: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "delete_rejected": self.delete_rejected,
            "reported": self.reported,
            "matched": self.matched,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "deleted": self.deleted,
            "cancelled": self.cancelled,
            "planned_deletes": self.planned_deletes,
            "unmatched": self.unmatched,
            "skipped": self.skipped,
            "errors": self.errors,
            "log": str(self.log) if self.log else None,
        }


class CullService:
    def __init__(self, roots, frame_repo, rollup=None, session_repo=None):
        self._roots = roots
        self._frames = frame_repo
        self._rollup = rollup
        self._sessions = session_repo

    def run(self, report_path: str | Path, delete_rejected: bool = False,
            yes: bool = False, dry_run: bool = False,
            mark_accepted: bool = True,
            now: datetime | None = None, progress=None, cancel=None) -> CullReport:
        manifest = VerdictManifest.load(report_path)
        preview = dry_run
        report = CullReport(dry_run=preview or (delete_rejected and not yes),
                            delete_rejected=delete_rejected, reported=manifest.count)
        touched_sessions: set[int] = set()
        journal = None if preview else self._journal_path(now)
        total = manifest.count
        emit(progress, "cull", 0, total, "",
             f"开始回填筛片结果（清单 {total} 帧）")

        for row in self._frames.all_frames():
            verdict = self._verdict_for(manifest, row)
            if verdict is None:
                continue
            if is_cancelled(cancel):
                report.cancelled = True
                break
            report.matched += 1
            path_label = (row.get("vault_path") or row.get("workspace_path")
                          or row.get("file_path") or "")
            status = "ACCEPTED" if verdict.accepted else "EXTERNAL_REJECTED"
            if verdict.accepted:
                report.accepted += 1
            else:
                report.rejected += 1
            # GUI 回填只标判废（mark_accepted=False），通过帧保持导入时的 ACCEPTED。
            if not preview and row.get("session_id") is not None:
                touched_sessions.add(int(row["session_id"]))
            if not preview and (mark_accepted or not verdict.accepted):
                self._frames.set_verdict(int(row["id"]), status, verdict.reason)

            if verdict.accepted or not delete_rejected:
                emit(progress, "cull", report.matched, total, path_label, status)
                continue
            before = report.deleted
            self._delete_frame(row, verdict.reason, report, journal,
                               dry_run=preview or not yes)
            message = "已删除判废帧" if report.deleted > before else "判废（未删除）"
            emit(progress, "cull", report.matched, total, path_label, message)

        report.unmatched = max(0, manifest.count - report.matched)
        note = (f"外部筛片：{manifest.source}（清单 {manifest.count} 帧，"
                f"判废 {manifest.rejected_count} 帧）")
        for session_id in sorted(touched_sessions):
            if not preview and self._sessions is not None:
                self._sessions.set_notes(session_id, note)
            if self._rollup is not None:
                self._rollup(session_id)
        if report.deleted and journal is not None:
            report.log = journal
        message = (f"已取消，已删除 {report.deleted} 帧"
                   if report.cancelled else f"回填完成，已删除 {report.deleted} 帧")
        emit(progress, "cull", report.matched, total, "", message)
        return report

    # --- 内部 ---
    @staticmethod
    def _verdict_for(manifest: VerdictManifest, row) -> object | None:
        for key in ("vault_path", "workspace_path", "file_path"):
            value = row.get(key)
            if not value:
                continue
            verdict = manifest.status_for(value)
            if verdict is not None:
                return verdict
        return None

    def _delete_frame(self, row, reason: str | None, report: CullReport,
                      journal: Path | None, dry_run: bool) -> None:
        if str(row.get("storage_state") or "") == "DELETED":
            return
        location = FrameLocation.from_row(row)
        files = location.existing_files()
        if not files:
            report.skipped.append({
                "frame_id": row.get("id"), "reason": "文件不存在，仅标记判废",
            })
            return
        deletable = [p for p in files
                     if self._roots.under_vault(p) or self._roots.under_workspace(p)]
        for path in [p for p in files if p not in deletable]:
            report.skipped.append({
                "frame_id": row.get("id"), "path": str(path),
                "reason": "不在 vault/workspace 内，拒绝删除",
            })
        if not deletable:
            return
        if dry_run:
            report.planned_deletes.extend(str(path) for path in deletable)
            return

        removed: list[Path] = []
        for path in deletable:
            try:
                path.unlink()
            except OSError as exc:
                report.errors.append(f"{path}: {exc}")
                continue
            removed.append(path)
            if journal is not None:
                append_jsonl(journal, {
                    "frame_id": row.get("id"), "path": str(path),
                    "qc_status": "EXTERNAL_REJECTED", "reason": reason,
                    "deleted_at": datetime.now(timezone.utc).isoformat(),
                })
        if len(removed) == len(deletable):
            self._frames.mark_deleted(int(row["id"]))
            report.deleted += 1

    def _journal_path(self, now: datetime | None = None) -> Path:
        stamp = (now or datetime.now(timezone.utc)).astimezone().strftime("%Y%m%d-%H%M%S")
        return self._roots.logs / f"cull-{stamp}.jsonl"
