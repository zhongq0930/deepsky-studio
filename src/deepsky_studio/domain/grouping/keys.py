"""分组键与分组体检（纯函数，零 IO）。

分组维度：目标 × 机身 × 滤镜 × 曝光 × gain × binning。
同组内尺寸必须完全一致；不一致整组拒绝（不缩放、不猜测）。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..model.scan import ScannedFrame


def _fmt_exposure(value: float) -> str:
    number = float(value or 0.0)
    if number == int(number):
        return str(int(number))
    return f"{number:.3f}".rstrip("0").rstrip(".")


def _fmt_gain(value: float | None) -> str:
    if value is None:
        return "NA"
    number = float(value)
    return str(int(number)) if number == int(number) else f"{number:g}"


def _fmt_binning(value: int | None) -> str:
    return "NA" if value is None else str(int(value))


@dataclass(frozen=True, order=True)
class GroupKey:
    target: str
    device: str
    filter: str
    exposure_s: float
    gain: float | None
    binning: int | None

    @property
    def slug(self) -> str:
        return (f"{self.filter}_{_fmt_exposure(self.exposure_s)}s"
                f"_g{_fmt_gain(self.gain)}_bin{_fmt_binning(self.binning)}")

    @property
    def rel_dir(self) -> str:
        return f"{self.target}/{self.device}/{self.slug}"

    def as_dict(self) -> dict:
        return {
            "target": self.target,
            "device": self.device,
            "filter": self.filter,
            "exposure_s": self.exposure_s,
            "gain": self.gain,
            "binning": self.binning,
            "slug": self.slug,
        }


def group_key(frame: ScannedFrame) -> GroupKey:
    return GroupKey(
        target=frame.target or "UNKNOWN",
        device=frame.device or "unknown-device",
        filter=frame.filter or "UNKNOWN",
        exposure_s=round(float(frame.exposure_s or 0.0), 3),
        gain=None if frame.gain is None else round(float(frame.gain), 3),
        binning=None if frame.binning is None else int(frame.binning),
    )


@dataclass(frozen=True)
class GroupFrame:
    """带筛片结论的分组输入（accepted=False 表示判废）。"""

    frame: ScannedFrame
    accepted: bool = True
    reason: str | None = None


@dataclass(frozen=True)
class GroupSummary:
    key: GroupKey
    total: int
    approved: int
    flagged: int
    width: int
    height: int
    total_h: float
    approved_h: float

    def as_dict(self) -> dict:
        return {
            **self.key.as_dict(),
            "total_frames": self.total,
            "approved_frames": self.approved,
            "flagged_frames": self.flagged,
            "width": self.width,
            "height": self.height,
            "total_integration_h": round(self.total_h, 6),
            "approved_integration_h": round(self.approved_h, 6),
        }


class GroupDimensionError(ValueError):
    """同组内尺寸不一致：整组拒绝。"""

    def __init__(self, key: GroupKey, sizes: dict[tuple[int, int], list[str]]):
        self.key = key
        self.sizes = sizes
        detail = "；".join(
            f"{w}×{h}: {', '.join(names[:3])}{' 等' if len(names) > 3 else ''}"
            for (w, h), names in sorted(sizes.items())
        )
        super().__init__(
            f"分组 {key.slug}（目标 {key.target} / 机身 {key.device}）尺寸不一致，整组拒绝：{detail}"
        )


def assert_uniform_dimensions(key: GroupKey, frames: list[GroupFrame]) -> tuple[int, int]:
    sizes: dict[tuple[int, int], list[str]] = {}
    for item in frames:
        sizes.setdefault(item.frame.dimensions, []).append(item.frame.name)
    if len(sizes) > 1:
        raise GroupDimensionError(key, sizes)
    if not sizes:
        return (0, 0)
    return next(iter(sizes))


def build_groups(entries: list[GroupFrame]) -> dict[GroupKey, list[GroupFrame]]:
    groups: dict[GroupKey, list[GroupFrame]] = {}
    for entry in entries:
        groups.setdefault(group_key(entry.frame), []).append(entry)
    for frames in groups.values():
        frames.sort(key=lambda e: str(e.frame.path))
    return dict(sorted(groups.items(), key=lambda kv: kv[0].rel_dir))


def summarize(key: GroupKey, frames: list[GroupFrame]) -> GroupSummary:
    width, height = assert_uniform_dimensions(key, frames)
    approved = [f for f in frames if f.accepted]
    total_h = sum(f.frame.integration_h for f in frames)
    approved_h = sum(f.frame.integration_h for f in approved)
    return GroupSummary(
        key=key, total=len(frames), approved=len(approved),
        flagged=len(frames) - len(approved), width=width, height=height,
        total_h=total_h, approved_h=approved_h,
    )
