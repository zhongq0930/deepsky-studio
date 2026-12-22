"""SubframeSelector 批量：一条命令扫描全部组并调用 PI（第七期）。

两种产物：
- 批量（`--all`）：`<workspace>/deliver/pi/subframe/subframe_all.js` +
  `run_subframe_all.bat`，PJSR 里循环处理所有组，每组输出 `subframe.csv`；
- 单组兜底：组目录下 `subframe.js` + `run_subframe.bat`。

纪律：
- 参数与模板全部来自 resources/pi/subframe_defaults.yaml，本层不拼 PJSR 参数名；
- 默认只生成脚本；`--run` 调用 PixInsight（`--background` 用后台进程）；
- `--script` 覆盖：用户自己的筛片脚本原样使用，不用模板。
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import write_json, write_text
from ..domain.pi import (
    PiGroup,
    SubframeParams,
    build_batch,
    render_template,
    script_context,
)
from .pi_service import group_manifests, subprocess_runner


@dataclass
class SubframeReport:
    mode: str
    params_path: str
    groups: list[dict] = field(default_factory=list)
    results: list[dict] = field(default_factory=list)
    batch: dict = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and self.counts.get("FAILED", 0) == 0

    def as_dict(self) -> dict:
        return {
            "mode": self.mode,
            "params_path": self.params_path,
            "counts": self.counts,
            "groups": self.groups,
            "results": self.results,
            "batch": self.batch,
            "errors": self.errors,
        }


class PiSubframeService:
    def __init__(self, roots, params: SubframeParams, params_path: str | Path = "",
                 runner=None):
        self._roots = roots
        self._params = params
        self._params_path = str(params_path)
        self._runner = runner or subprocess_runner

    def run(self, grouped_root: str | Path | None = None, device: str | None = None,
            script: str | Path | None = None, dry_run: bool = False,
            execute: bool = False, all_groups: bool = False,
            background: bool = False) -> SubframeReport:
        mode = "dry-run" if dry_run else ("run" if execute else "generate")
        report = SubframeReport(mode=mode, params_path=self._params_path)
        root = Path(grouped_root) if grouped_root else self._roots.grouped

        override = None
        if script is not None:
            override_path = Path(script)
            if not override_path.is_file():
                report.errors.append(f"覆盖脚本不存在：{override_path}")
                return report
            override = override_path.read_text(encoding="utf-8")

        for group_dir, data in group_manifests(root):
            group = self._to_group(group_dir, data)
            if device and group.device != device:
                continue
            report.groups.append(self._record(group, group_dir, override))

        if all_groups:
            self._batch(report, dry_run=dry_run, execute=execute,
                        background=background, override=override)
            return report

        if dry_run:
            report.counts["PLANNED"] = len(report.groups)
            return report
        for record in report.groups:
            self._write_one(record, override)
            report.counts["GENERATED"] = report.counts.get("GENERATED", 0) + 1
            if record["missing_approved"]:
                report.errors.append(
                    f"{record['target']}/{record['group']}: 缺少 approved.txt，脚本可能无法筛片")
        if execute:
            report.results = [self._execute_one(record) for record in report.groups]
            for result in report.results:
                status = result["status"]
                report.counts[status] = report.counts.get(status, 0) + 1
        return report

    # --- 批量 ---
    def _batch(self, report: SubframeReport, dry_run: bool, execute: bool,
               background: bool, override: str | None) -> None:
        batch_dir = self._roots.pi / "subframe"
        script_path = batch_dir / self._params.batch_script_name
        batch_path = batch_dir / self._params.batch_batch_name
        report.batch = {
            "dir": str(batch_dir),
            "script": str(script_path),
            "batch": str(batch_path),
            "groups": len(report.groups),
            "background": background,
        }
        if dry_run:
            report.counts["PLANNED"] = len(report.groups)
            return
        if override is not None:
            body = override
        else:
            payload = [{
                "target": record["target"], "device": record["device"],
                "group": record["group"], "group_dir": record["group_dir"],
                "csv": record["csv"], "filter": record["filter"],
                "frames": record["frames"],
            } for record in report.groups]
            context = {
                "groups_json": json.dumps(payload, ensure_ascii=False),
                "group_count": str(len(payload)),
                "workspace_root": str(self._roots.workspace_root),
                "vault_root": str(self._roots.vault_root),
                "batch_dir": str(batch_dir),
            }
            body = render_template(self._params.batch_template, context)
        write_text(script_path, body if body.endswith("\n") else body + "\n")
        write_text(batch_path, build_batch(self._params, str(script_path)))
        report.counts["GENERATED_GROUPS"] = len(report.groups)

        for record in report.groups:
            if record["missing_approved"]:
                report.errors.append(
                    f"{record['target']}/{record['group']}: 缺少 approved.txt，脚本可能无法筛片")
        if not execute:
            return
        if background:
            self._spawn_batch(report, script_path)
        else:
            self._execute_batch(report, script_path)

    def _spawn_batch(self, report: SubframeReport, script_path: Path) -> None:
        context = {"script": str(script_path),
                   "workspace_root": str(self._roots.workspace_root),
                   "vault_root": str(self._roots.vault_root)}
        argv = (self._params.executable, *(
            render_template(arg, context) for arg in self._params.arguments))
        log_path = Path(report.batch["dir"]) / "subframe_all.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "wb") as handle:
            try:
                process = subprocess.Popen(list(argv), stdout=handle,
                                           stderr=subprocess.STDOUT,
                                           start_new_session=True)
            except OSError as exc:
                report.errors.append(f"无法启动 PixInsight：{exc}")
                return
        report.batch.update({
            "pid": process.pid,
            "log": str(log_path),
            "status": "RUNNING",
            "started_at": datetime.now(timezone.utc).isoformat(),
        })
        report.counts["PENDING"] = len(report.groups)
        write_json(Path(report.batch["dir"]) / "subframe_batch.json", report.batch)

    def _execute_batch(self, report: SubframeReport, script_path: Path) -> None:
        context = {"script": str(script_path),
                   "workspace_root": str(self._roots.workspace_root),
                   "vault_root": str(self._roots.vault_root)}
        argv = (self._params.executable, *(
            render_template(arg, context) for arg in self._params.arguments))
        error: str | None = None
        exit_code: int | None = None
        try:
            exit_code = int(self._runner(argv, self._params.batch_timeout_s))
        except subprocess.TimeoutExpired:
            error = f"超时（>{self._params.batch_timeout_s:.0f}s）"
        except OSError as exc:
            error = f"无法启动 PixInsight：{exc}"
        missing = [record["csv"] for record in report.groups
                   if not Path(record["csv"]).is_file()]
        if error is None and exit_code != 0:
            error = f"进程退出码 {exit_code}"
        if error is None and missing:
            error = f"预期输出缺失 subframe.csv：{len(missing)} 组"
        status = "FAILED" if error else "DONE"
        report.batch.update({"argv": list(argv), "exit_code": exit_code,
                             "status": status, "error": error})
        report.results = [{
            "target": record["target"], "device": record["device"],
            "group": record["group"], "csv": record["csv"],
            "status": "FAILED" if error or not Path(record["csv"]).is_file() else "DONE",
        } for record in report.groups]
        report.counts[status] = len(report.groups)
        if error:
            report.errors.append(error)

    # --- 单组 ---
    @staticmethod
    def _to_group(group_dir: Path, data: dict) -> PiGroup:
        return PiGroup(
            target=str(data.get("target") or group_dir.parents[1].name),
            device=str(data.get("device") or group_dir.parents[0].name),
            group=str(data.get("slug") or group_dir.name),
            filter=str(data.get("filter") or "UNKNOWN"),
            binning=data.get("binning"),
            gain=data.get("gain"),
            exposure_s=float(data.get("exposure_s") or 0.0),
            frames=int(data.get("total_frames") or 0),
        )

    def _record(self, group: PiGroup, group_dir: Path,
                override: str | None) -> dict:
        return {
            "device": group.device,
            "target": group.target,
            "group": group.group,
            "filter": group.filter,
            "frames": group.frames,
            "group_dir": str(group_dir),
            "script": str(group_dir / self._params.script_name),
            "batch": str(group_dir / self._params.batch_name),
            "csv": str(group_dir / self._params.output_csv),
            "script_source": "override" if override is not None else "template",
            "missing_approved": not (group_dir / "approved.txt").is_file(),
            "written": False,
        }

    def _write_one(self, record: dict, override: str | None) -> None:
        group = PiGroup(
            target=record["target"], device=record["device"], group=record["group"],
            filter=record["filter"], frames=record["frames"],
        )
        context = script_context(group, record["group_dir"], record["csv"])
        body = override if override is not None else render_template(
            self._params.pjscr_template, context)
        write_text(record["script"], body if body.endswith("\n") else body + "\n")
        write_text(record["batch"], build_batch(self._params, record["script"]))
        record["written"] = True

    def _execute_one(self, record: dict) -> dict:
        context = {"script": record["script"],
                   "group_dir": record["group_dir"],
                   "csv_path": record["csv"],
                   "workspace_root": str(self._roots.workspace_root),
                   "vault_root": str(self._roots.vault_root)}
        argv = (self._params.executable, *(
            render_template(arg, context) for arg in self._params.arguments))
        error: str | None = None
        exit_code: int | None = None
        try:
            exit_code = int(self._runner(argv, self._params.timeout_s))
        except subprocess.TimeoutExpired:
            error = f"超时（>{self._params.timeout_s:.0f}s）"
        except OSError as exc:
            error = f"无法启动 PixInsight：{exc}"
        if error is None and exit_code != 0:
            error = f"进程退出码 {exit_code}"
        if error is None and not Path(record["csv"]).is_file():
            error = "预期输出缺失 subframe.csv"
        return {
            "device": record["device"],
            "target": record["target"],
            "group": record["group"],
            "argv": list(argv),
            "exit_code": exit_code,
            "status": "FAILED" if error else "DONE",
            "error": error,
            "csv": record["csv"],
        }
