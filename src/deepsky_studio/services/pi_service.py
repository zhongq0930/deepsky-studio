"""pi 服务：批次账本、dry-run/--run、断点续跑与预期输出判定。

纪律（第十二期）：
- 命令与参数全部来自 YAML（domain/pi/params），本层不做任何参数拼装决策；
- 组来源是**整理后的组目录** `targets/<目标>/<机身>/<夜>/<组>/`，不再依赖 group 产物；
  需要旧行为时仍可显式传 `grouped_root`（manifest 发现，可选高级入口）；
- 输出根默认 vault（可用 `output` 覆盖），不再依赖全局 workspace；
- 型号隔离：账本按机身分文件（vault/deliver/pi/<机身>/ledger.json），跨机身直接断言拦下；
- dry-run 只打印命令；--run 才真正调用外部进程；
- 预期输出缺失一律判 FAILED（即使进程返回 0）；
- 断点续跑只跑 PENDING；--retry-failed 额外重排 attempts < max_attempts 的 FAILED。
"""
from __future__ import annotations

import re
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

_FITS_SUFFIXES = {".fit", ".fits", ".fts"}
_SLUG_RE = re.compile(r"^(?P<filter>.+)_(?P<exp>[0-9]+(?:\.[0-9]+)?)s"
                      r"_g(?P<gain>[0-9]+(?:\.[0-9]+)?)_b(?P<bin>[0-9]+)$")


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


def discover_organized_group_dirs(targets_root: str | Path,
                                  device: str | None = None) -> list[tuple[Path, PiGroup]]:
    """从整理后的组目录发现批次，返回 (组目录, 组参数)。"""
    base = Path(targets_root)
    if not base.exists():
        return []
    groups: list[tuple[Path, PiGroup]] = []
    for slug_dir in sorted(p for p in base.glob("*/*/*/*") if p.is_dir()):
        match = _SLUG_RE.match(slug_dir.name)
        if match is None:
            continue
        parts = slug_dir.relative_to(base).parts
        if len(parts) != 4:
            continue
        target, group_device = parts[0], parts[1]
        if group_device == "stacks":
            # 0.7.1：targets/<目标>/stacks/<机身>/<组>/ 是叠加成品，不是待叠加的单帧批次。
            continue
        if device and group_device != device:
            continue
        frames = sum(1 for p in slug_dir.iterdir()
                     if p.is_file() and p.suffix.lower() in _FITS_SUFFIXES)
        if frames == 0:
            continue
        groups.append((slug_dir, PiGroup(
            target=target, device=group_device, group=slug_dir.name,
            filter=match.group("filter"),
            binning=int(match.group("bin")),
            gain=float(match.group("gain")),
            exposure_s=float(match.group("exp")),
            frames=frames,
        )))
    return groups


def discover_organized_groups(targets_root: str | Path,
                              device: str | None = None) -> list[PiGroup]:
    """从整理后的组目录发现批次：targets/<目标>/<机身>/<夜>/<组>/。

    组名解析 `<滤镜>_<曝光>s_g<gain>_b<bin>`；帧数按目录内 FITS 文件数统计。
    """
    return [group for _, group in discover_organized_group_dirs(targets_root, device)]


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
    def __init__(self, roots, params: PiParams, runner=None,
                 output: str | Path | None = None):
        self._roots = roots
        self._params = params
        self._runner = runner or subprocess_runner
        self._output = Path(output) if output else None

    @property
    def output_root(self) -> Path:
        """批次输出根：默认 vault；`--output` 可覆盖。"""
        return self._output or self._roots.vault_root

    # --- 发现与准备 ---
    def groups(self, grouped_root: str | Path | None = None,
               device: str | None = None) -> list[PiGroup]:
        if grouped_root:
            return discover_groups(grouped_root, device=device)
        return discover_organized_groups(self._roots.targets, device=device)

    def ledger_path(self, device: str) -> Path:
        return self._roots.pi / device / "ledger.json"

    def prepare(self, grouped_root: str | Path | None = None,
                device: str | None = None) -> dict[str, Ledger]:
        groups = self.groups(grouped_root=grouped_root, device=device)
        if not groups:
            return {}
        commands = build_commands(self._params, groups, self.output_root)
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
