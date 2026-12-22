"""批次账本（纯数据 + 状态机，零 IO）。

状态：PENDING → RUNNING → DONE / FAILED；SKIPPED 表示人工跳过。
断点续跑只处理 PENDING；--retry-failed 额外重排 attempts < max_attempts 的 FAILED。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

STATUSES = ("PENDING", "RUNNING", "DONE", "FAILED", "SKIPPED")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class LedgerEntry:
    device: str
    target: str
    group: str
    argv: tuple[str, ...]
    output_dir: str
    expected_outputs: tuple[str, ...]
    status: str = "PENDING"
    attempts: int = 0
    max_attempts: int = 2
    exit_code: int | None = None
    error: str | None = None
    missing_outputs: tuple[str, ...] = ()
    started_at: str | None = None
    finished_at: str | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.device, self.target, self.group)

    def as_dict(self) -> dict:
        return {
            "device": self.device,
            "target": self.target,
            "group": self.group,
            "argv": list(self.argv),
            "output_dir": self.output_dir,
            "expected_outputs": list(self.expected_outputs),
            "status": self.status,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "exit_code": self.exit_code,
            "error": self.error,
            "missing_outputs": list(self.missing_outputs),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "LedgerEntry":
        return cls(
            device=str(data.get("device") or ""),
            target=str(data.get("target") or ""),
            group=str(data.get("group") or ""),
            argv=tuple(data.get("argv") or ()),
            output_dir=str(data.get("output_dir") or ""),
            expected_outputs=tuple(data.get("expected_outputs") or ()),
            status=str(data.get("status") or "PENDING"),
            attempts=int(data.get("attempts") or 0),
            max_attempts=int(data.get("max_attempts") or 2),
            exit_code=data.get("exit_code"),
            error=data.get("error"),
            missing_outputs=tuple(data.get("missing_outputs") or ()),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
        )


@dataclass
class Ledger:
    schema_version: int = 1
    entries: list[LedgerEntry] = field(default_factory=list)

    def add(self, entry: LedgerEntry) -> LedgerEntry:
        """按 (device,target,group) 去重；已存在则保留原状态，只刷新命令信息。"""
        existing = self.find(*entry.key)
        if existing is not None:
            existing.argv = entry.argv
            existing.output_dir = entry.output_dir
            existing.expected_outputs = entry.expected_outputs
            existing.max_attempts = entry.max_attempts
            return existing
        self.entries.append(entry)
        return entry

    def find(self, device: str, target: str, group: str) -> LedgerEntry | None:
        for entry in self.entries:
            if entry.key == (device, target, group):
                return entry
        return None

    def pending(self, retry_failed: bool = False) -> list[LedgerEntry]:
        out = []
        for entry in self.entries:
            if entry.status in ("PENDING", "RUNNING"):
                out.append(entry)
            elif retry_failed and entry.status == "FAILED" and entry.attempts < entry.max_attempts:
                out.append(entry)
        return out

    def mark_running(self, entry: LedgerEntry) -> None:
        entry.status = "RUNNING"
        entry.attempts += 1
        entry.started_at = _now()
        entry.finished_at = None
        entry.error = None
        entry.exit_code = None
        entry.missing_outputs = ()

    def mark_done(self, entry: LedgerEntry) -> None:
        entry.status = "DONE"
        entry.finished_at = _now()
        entry.error = None
        entry.missing_outputs = ()

    def mark_failed(self, entry: LedgerEntry, exit_code: int | None,
                    error: str | None, missing: list[str] | tuple[str, ...] = ()) -> None:
        entry.status = "FAILED"
        entry.exit_code = exit_code
        entry.error = error
        entry.missing_outputs = tuple(missing)
        entry.finished_at = _now()

    def mark_skipped(self, entry: LedgerEntry, reason: str = "人工跳过") -> None:
        entry.status = "SKIPPED"
        entry.error = reason
        entry.finished_at = _now()

    def counts(self) -> dict[str, int]:
        result = {status: 0 for status in STATUSES}
        for entry in self.entries:
            result[entry.status] = result.get(entry.status, 0) + 1
        return result

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "entries": [entry.as_dict() for entry in self.entries],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Ledger":
        entries = [LedgerEntry.from_dict(item) for item in data.get("entries") or []]
        return cls(schema_version=int(data.get("schema_version", 1)), entries=entries)
