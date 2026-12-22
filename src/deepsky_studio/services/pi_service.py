"""pi 服务：批次账本、dry-run/--run、断点续跑与预期输出判定。

纪律（第三期）：
- 命令与参数全部来自 YAML（domain/pi/params），本层不做任何参数拼装决策；
- 型号隔离：账本按机身分文件（deliver/pi/<机身>/ledger.json），跨机身在准备阶段就被断言拦下；
- dry-run 只打印命令；--run 才真正调用外部进程；
- 预期输出缺失一律判 FAILED（即使进程返回 0）；
- 断点续跑只跑 PENDING；--retry-failed 额外重排 attempts < max_attempts 的 FAILED。
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..adapters.files import read_json, write_json
from ..domain.pi import (
    Ledger,
    LedgerEntry,
    PiGroup,
    PiParams,
    build_commands,
)


def subprocess_runner(argv: tuple[str, ...], timeout: float) -> int:
    result = subprocess.run(
        list(argv), timeout=timeout, check=False,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    return int(result.returncode)


def group_manifests(root: str | Path) -> list[tuple[Path, dict]]:
    """deliver/grouped 下的 (组目录, manifest.json 内容)，按路径排序。"""
    base = Path(root)
    if not base.exists():
        return []
    found: list[tuple[Path, dict]] = []
    for manifest_path in sorted(base.glob("*/*/*/manifest.json")) + \
            sorted(base.glob("*/*/*/*/manifest.json")):
        found.append((manifest_path.parent, read_json(manifest_path)))
    return found


def discover_groups(root: str | Path, device: str | None = None) -> list[PiGroup]:
    groups: list[PiGroup] = []
    for group_dir, data in group_manifests(root):
        group_device = str(data.get("device") or group_dir.parents[0].name)
        if device and group_device != device:
            continue
        groups.append(PiGroup(
            target=str(data.get("target") or group_dir.parents[1].name),
            device=group_device,
            group=str(data.get("slug") or group_dir.name),
            filter=str(data.get("filter") or "UNKNOWN"),
            binning=data.get("binning"),
            gain=data.get("gain"),
            exposure_s=float(data.get("exposure_s") or 0.0),
            frames=int(data.get("total_frames") or 0),
        ))
    return groups


@dataclass
class PiRunReport:
    dry_run: bool
    planned: list[dict] = field(default_factory=list)
    results: list[dict] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    ledger_paths: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.counts.get("FAILED", 0) == 0

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "counts": self.counts,
            "planned": self.planned,
            "results": self.results,
            "ledger_paths": self.ledger_paths,
        }


class PiService:
    def __init__(self, roots, params: PiParams, runner=None):
        self._roots = roots
        self._params = params
        self._runner = runner or subprocess_runner

    # --- 发现与准备 ---
    def groups(self, grouped_root: str | Path | None = None,
               device: str | None = None) -> list[PiGroup]:
        root = Path(grouped_root) if grouped_root else self._roots.grouped
        return discover_groups(root, device=device)

    def ledger_path(self, device: str) -> Path:
        return self._roots.pi / device / "ledger.json"

    def prepare(self, grouped_root: str | Path | None = None,
                device: str | None = None) -> dict[str, Ledger]:
        groups = self.groups(grouped_root=grouped_root, device=device)
        if not groups:
            return {}
        commands = build_commands(self._params, groups, self._roots.workspace_root)
        by_device: dict[str, Ledger] = {}
        for command in commands:
            path = self.ledger_path(command.device)
            ledger = by_device.get(command.device)
            if ledger is None:
                ledger = Ledger.from_dict(read_json(path)) if path.is_file() else Ledger()
                by_device[command.device] = ledger
            profile = self._params.profile(command.device)
            ledger.add(LedgerEntry(
                device=command.device, target=command.target, group=command.group,
                argv=command.argv, output_dir=str(command.output_dir),
                expected_outputs=tuple(str(p) for p in command.expected_outputs),
                max_attempts=profile.max_attempts,
            ))
        return by_device

    # --- 执行 ---
    def run(self, dry_run: bool = True, retry_failed: bool = False,
            grouped_root: str | Path | None = None,
            device: str | None = None) -> PiRunReport:
        ledgers = self.prepare(grouped_root=grouped_root, device=device)
        report = PiRunReport(dry_run=dry_run)

        for dev, ledger in ledgers.items():
            report.ledger_paths.append(str(self.ledger_path(dev)))
            pending = ledger.pending(retry_failed=retry_failed)
            for entry in pending:
                report.planned.append(entry.as_dict())
            if dry_run or not pending:
                continue
            profile = self._params.profile(dev)
            for entry in pending:
                result = self._run_entry(ledger, entry, profile, profile.timeout_s)
                report.results.append(result)
            self._save(dev, ledger)

        for ledger in ledgers.values():
            for key, value in ledger.counts().items():
                report.counts[key] = report.counts.get(key, 0) + value
        return report

    def _run_entry(self, ledger: Ledger, entry: LedgerEntry, profile, timeout: float) -> dict:
        ledger.mark_running(entry)
        self._save(entry.device, ledger)
        error: str | None = None
        exit_code: int | None = None
        try:
            exit_code = int(self._runner(entry.argv, timeout))
        except subprocess.TimeoutExpired:
            error = f"超时（>{timeout:.0f}s）"
        except OSError as exc:
            error = f"无法启动进程：{exc}"

        missing = [str(path) for path in entry.expected_outputs if not Path(path).exists()]
        if error is None and exit_code != 0:
            error = f"进程退出码 {exit_code}"
        if error is None and missing:
            error = f"预期输出缺失 {len(missing)} 项"
        if error is None:
            ledger.mark_done(entry)
        else:
            ledger.mark_failed(entry, exit_code, error, missing)
        self._save(entry.device, ledger)

        return {
            "device": entry.device, "target": entry.target, "group": entry.group,
            "status": entry.status, "exit_code": exit_code, "error": entry.error,
            "missing_outputs": list(entry.missing_outputs),
        }

    def _save(self, device: str, ledger: Ledger) -> None:
        write_json(self.ledger_path(device), ledger.to_dict())
