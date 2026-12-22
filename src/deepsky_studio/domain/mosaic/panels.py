"""马赛克面板清单与三断言（纯函数，零 IO）。

三断言（缺一不可，失败即拒绝写 manifest）：
1. single_target  —— 所有面板属于同一目标；
2. panel_sequence —— 面板号从 1 连续、不重复、无缺口；
3. uniform_size   —— 所有帧像素尺寸一致。

本模块只做判断与清单生成，不调用任何求解器、也不伪造求解结果。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from ..model.scan import ScannedFrame

CHECK_NAMES = ("single_target", "panel_sequence", "uniform_size")


class PanelError(ValueError):
    """马赛克三断言失败。"""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        super().__init__("马赛克断言失败：\n- " + "\n- ".join(self.problems))


@dataclass(frozen=True)
class PanelRow:
    target: str
    panel: int
    frames: int
    width: int
    height: int
    hours: float
    filters: tuple[str, ...]

    def as_dict(self) -> dict:
        return {
            "target": self.target,
            "panel": self.panel,
            "frames": self.frames,
            "width": self.width,
            "height": self.height,
            "integration_h": round(self.hours, 6),
            "filters": list(self.filters),
        }


def _panel_number(value: str | None) -> int | None:
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None


def panel_rows(frames: list[ScannedFrame]) -> list[PanelRow]:
    buckets: dict[tuple[str, int], list[ScannedFrame]] = {}
    for frame in frames:
        number = _panel_number(frame.panel)
        if number is None:
            continue
        buckets.setdefault((frame.target, number), []).append(frame)

    rows: list[PanelRow] = []
    for (target, number), items in sorted(buckets.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        width = max((f.width for f in items), default=0)
        height = max((f.height for f in items), default=0)
        rows.append(PanelRow(
            target=target, panel=number, frames=len(items), width=width, height=height,
            hours=sum(f.integration_h for f in items),
            filters=tuple(sorted({f.filter for f in items})),
        ))
    return rows


def _problems(frames: list[ScannedFrame]) -> list[str]:
    problems: list[str] = []
    if not frames:
        return ["目录中没有可用帧"]

    unlabeled = [f.name for f in frames if _panel_number(f.panel) is None]
    if unlabeled:
        problems.append(f"存在未标注面板的帧：{', '.join(sorted(unlabeled)[:5])}")

    targets = sorted({f.target for f in frames})
    if len(targets) > 1:
        problems.append(f"面板分属多个目标：{', '.join(targets)}")

    numbers = sorted({n for n in (_panel_number(f.panel) for f in frames) if n is not None})
    if numbers:
        expected = list(range(1, max(numbers) + 1))
        if numbers != expected:
            missing = [str(n) for n in expected if n not in numbers]
            problems.append(f"面板号不连续，缺 {', '.join(missing)}（现有 {numbers}）")

    sizes = sorted({f.dimensions for f in frames})
    if len(sizes) > 1:
        detail = "；".join(f"{w}×{h}" for w, h in sizes)
        problems.append(f"帧尺寸不一致：{detail}")
    return problems


def assert_panels(frames: list[ScannedFrame]) -> None:
    problems = _problems(frames)
    if problems:
        raise PanelError(problems)


def inventory(frames: list[ScannedFrame]) -> dict:
    rows = panel_rows(frames)
    numbers = [row.panel for row in rows]
    missing = [n for n in range(1, (max(numbers) if numbers else 0) + 1) if n not in numbers]
    return {
        "target": rows[0].target if rows else "",
        "panels": [row.as_dict() for row in rows],
        "missing_panels": missing,
        "total_frames": len(frames),
        "total_integration_h": round(sum(f.integration_h for f in frames), 6),
        "dimensions": sorted({f.dimensions for f in frames}),
    }


def _checks(frames: list[ScannedFrame]) -> dict:
    targets = {f.target for f in frames}
    numbers = sorted({n for n in (_panel_number(f.panel) for f in frames) if n is not None})
    sizes = {f.dimensions for f in frames}
    return {
        "single_target": len(targets) == 1 and not any(f.panel is None for f in frames),
        "panel_sequence": bool(numbers) and numbers == list(range(1, max(numbers) + 1)),
        "uniform_size": len(sizes) == 1,
    }


def build_manifest(frames: list[ScannedFrame], generated_at: str | None = None) -> dict:
    assert_panels(frames)
    return {
        "schema_version": 1,
        "kind": "MOSAIC_MANIFEST",
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        **inventory(frames),
        "checks": _checks(frames),
    }


def check_manifest(manifest: dict, frames: list[ScannedFrame]) -> list[str]:
    """manifest 与当前目录的一致性检查（三断言 + 清单对账）。"""
    problems = _problems(frames)
    expected = inventory(frames)

    if manifest.get("target") != expected["target"]:
        problems.append(
            f"manifest 目标 {manifest.get('target')!r} 与目录 {expected['target']!r} 不一致"
        )
    manifest_panels = [row.get("panel") for row in manifest.get("panels") or []]
    expected_panels = [row["panel"] for row in expected["panels"]]
    if manifest_panels != expected_panels:
        problems.append(f"manifest 面板 {manifest_panels} 与目录 {expected_panels} 不一致")
    if int(manifest.get("total_frames") or 0) != expected["total_frames"]:
        problems.append(
            f"manifest 帧数 {manifest.get('total_frames')} 与目录 {expected['total_frames']} 不一致"
        )
    return problems
