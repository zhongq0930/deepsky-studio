"""organize 服务：扫描 → 生成落位计划 → 确认后执行 → 按日志回滚。

纪律（第三期）：
- 计划与执行分离：默认只出计划，`--yes` 才真正移动文件；
- 每次执行写 JSONL 日志（data_root/logs/organize-<时间>.jsonl），undo 按日志逆序搬回；
- 目标冲突（同名不同尺寸）一律不覆盖，进冲突清单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import append_jsonl, move_file, read_jsonl
from ..domain.organize import OrganizePlan, build_plan, invert_actions


@dataclass
class OrganizeReport:
    moved: int = 0
    skipped: int = 0
    conflicts: int = 0
    errors: list[tuple[Path, str]] = field(default_factory=list)
    journal: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.errors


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
    def __init__(self, scanner, roots):
        self._scanner = scanner
        self._roots = roots

    def plan(self, source: str | Path, recursive: bool = True,
             source_root: str | Path | None = None) -> OrganizePlan:
        frames = self._scanner.scan_tree(source, recursive=recursive)
        return build_plan(frames, self._roots.root, source_root=source_root or source)

    def apply(self, plan: OrganizePlan, journal: str | Path | None = None,
              now: datetime | None = None) -> OrganizeReport:
        report = OrganizeReport(skipped=len(plan.duplicates) + len(plan.skipped))
        report.journal = Path(journal) if journal else self._default_journal(now)
        for action in plan.actions:
            if action.destination.exists():
                report.conflicts += 1
                continue
            try:
                move_file(action.source, action.destination)
            except OSError as exc:
                report.errors.append((action.source, str(exc)))
                continue
            append_jsonl(report.journal, action.as_dict())
            report.moved += 1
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
