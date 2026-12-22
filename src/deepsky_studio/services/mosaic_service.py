"""mosaic 服务：panels / inventory / solve / manifest / check。

纪律（第三期）：
- 三断言（同目标、面板连续、尺寸一致）不通过就拒绝写 manifest；
- solve 只产出「求解计划」（命令清单 + 输出位置），不调用求解器、不伪造结果；
- check 同时校验三断言与 manifest 对账。
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from ..adapters.files import read_json, write_json, write_text
from ..domain.mosaic import (
    PanelError,
    assert_panels,
    build_manifest,
    check_manifest,
    inventory,
    panel_rows,
)


@dataclass
class MosaicSolve:
    target: str
    plan_path: Path
    commands: list[list[str]]
    solver: str
    solver_available: bool

    def as_dict(self) -> dict:
        return {
            "target": self.target,
            "plan_path": str(self.plan_path),
            "solver": self.solver,
            "solver_available": self.solver_available,
            "commands": self.commands,
            "executed": False,
            "note": "仅生成求解计划，需在外部执行求解器",
        }


class MosaicService:
    def __init__(self, scanner, roots, solver: str = "astap"):
        self._scanner = scanner
        self._roots = roots
        self._solver = solver

    def scan(self, source: str | Path, recursive: bool = True):
        return self._scanner.scan_tree(source, recursive=recursive)

    def panels(self, source: str | Path, recursive: bool = True) -> list[dict]:
        return [row.as_dict() for row in panel_rows(self.scan(source, recursive))]

    def inventory(self, source: str | Path, recursive: bool = True) -> dict:
        return inventory(self.scan(source, recursive))

    def solve(self, source: str | Path, solver: str | None = None,
              recursive: bool = True) -> MosaicSolve:
        frames = self.scan(source, recursive)
        assert_panels(frames)
        target = frames[0].target
        solver_name = solver or self._solver
        out_root = self._roots.mosaic / target
        representatives: dict[int, object] = {}
        for frame in frames:
            number = int(str(frame.panel))
            representatives.setdefault(number, frame)

        commands: list[list[str]] = []
        lines = [
            f"# 马赛克求解计划 · 目标 {target} · 求解器 {solver_name}",
            "# 本文件只描述待执行命令，未执行任何求解。",
            "",
        ]
        for number in sorted(representatives):
            frame = representatives[number]
            output_dir = out_root / "panels" / f"{number:02d}"
            argv = [solver_name, "-f", str(frame.path), "-o", str(output_dir)]
            commands.append(argv)
            lines.append(" ".join(argv))
        plan_path = write_text(out_root / "solve_plan.txt", "\n".join(lines) + "\n")
        return MosaicSolve(
            target=target, plan_path=plan_path, commands=commands,
            solver=solver_name, solver_available=shutil.which(solver_name) is not None,
        )

    def manifest_path(self, target: str) -> Path:
        return self._roots.mosaic / target / "manifest.json"

    def manifest(self, source: str | Path, recursive: bool = True) -> dict:
        frames = self.scan(source, recursive)
        payload = build_manifest(frames)
        path = write_json(self.manifest_path(payload["target"]), payload)
        return {**payload, "manifest_path": str(path)}

    def check(self, source: str | Path, recursive: bool = True) -> dict:
        frames = self.scan(source, recursive)
        problems: list[str] = []
        checks: dict[str, bool] = {}
        try:
            assert_panels(frames)
            checks = {"single_target": True, "panel_sequence": True, "uniform_size": True}
        except PanelError as exc:
            problems.extend(exc.problems)
            checks = {"single_target": False, "panel_sequence": False, "uniform_size": False}

        manifest_file = None
        if frames:
            candidate = self.manifest_path(frames[0].target)
            if candidate.is_file():
                manifest_file = str(candidate)
                problems.extend(check_manifest(read_json(candidate), frames))

        return {
            "ok": not problems,
            "problems": problems,
            "checks": checks,
            "manifest": manifest_file,
            "inventory": inventory(frames),
        }
