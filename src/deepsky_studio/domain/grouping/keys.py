"""分组键与分组体检（纯函数，零 IO）。

分组维度：目标 × 机身 × 滤镜 × 曝光 × gain × binning。
第七期：`--by-night` 时把 night 追加为组键与路径层级；默认 night 只作为
manifest 的逐帧列，不拆组。同组内尺寸必须完全一致；不一致整组拒绝。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..model.scan import ScannedFrame

_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _safe_night(value: str) -> str:
    cleaned = _BAD_NAME_CHARS.sub("_", str(value or "")).strip(" .")
    return cleaned or "UNKNOWN_NIGHT"


def _fmt_exposure(value: float) -> str:
    number = float(value or 0.0)
    if number == int(number):
        return str(int(number))
    return f"{number:.3f}".rstrip("0").rstrip(".")


def _fmt_gain(value: float | None) -> str:
    """缺失 gain 归一为 0（第十二期）：目录名不再出现 NA。"""
    if value is None:
        return "0"
    number = float(value)
    return str(int(number)) if number == int(number) else f"{number:g}"


def _fmt_binning(value: int | None) -> str:
    """缺失 binning 归一为 1（第十二期）。"""
    return "1" if value is None else str(int(value))


def group_slug(filter_name: object, exposure_s: float,
               gain: float | None, binning: int | None) -> str:
    """组目录名：`<滤镜>_<曝光>s_g<gain>_b<bin>`，缺失值用 UNKNOWN/0/1。"""
    name = str(filter_name or "").strip() or "UNKNOWN"
    return (f"{name}_{_fmt_exposure(exposure_s)}s"
            f"_g{_fmt_gain(gain)}_b{_fmt_binning(binning)}")


@dataclass(frozen=True, order=True)
class GroupKey:
    target: str
    device: str
    filter: str
    exposure_s: float
    gain: float | None
    binning: int | None
    night: str = ""                    # 仅 --by-night 时非空

    @property
    def slug(self) -> str:
        return group_slug(self.filter, self.exposure_s, self.gain, self.binning)

    @property
    def rel_dir(self) -> str:
        base = f"{self.target}/{self.device}"
        if self.night:
            base = f"{base}/{_safe_night(self.night)}"
        return f"{base}/{self.slug}"

    def as_dict(self) -> dict:
        return {
            "target": self.target,
            "device": self.device,
            "filter": self.filter,
            "exposure_s": self.exposure_s,
            "gain": self.gain,
            "binning": self.binning,
            "night": self.night,
            "slug": self.slug,
            "by_night": bool(self.night),
        }


def group_key(frame: ScannedFrame, by_night: bool = False) -> GroupKey:
    return GroupKey(
        target=frame.target or "UNKNOWN",
        device=frame.device or "unknown-device",
        filter=frame.filter or "UNKNOWN",
        exposure_s=round(float(frame.exposure_s or 0.0), 3),
        gain=None if frame.gain is None else round(float(frame.gain), 3),
        binning=None if frame.binning is None else int(frame.binning),
        night=(frame.night or "UNKNOWN_NIGHT") if by_night else "",
    )


@dataclass(frozen=True)
class GroupFrame:
    """带筛片结论的分组输入（accepted=False 表示判废）。"""

    frame: ScannedFrame
    accepted: bool = True
    reason: str | None = None
    screening: str = "UNSCREENED"      # ACCEPTED / SCREENED / REJECTED / UNSCREENED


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


def build_groups(entries: list[GroupFrame],
                 by_night: bool = False) -> dict[GroupKey, list[GroupFrame]]:
    groups: dict[GroupKey, list[GroupFrame]] = {}
    for entry in entries:
        groups.setdefault(group_key(entry.frame, by_night=by_night), []).append(entry)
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
