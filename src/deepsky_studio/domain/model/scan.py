"""扫描得到的单帧（organize / group / mosaic 共用，纯数据、零 IO）。

adapter（adapters/imaging/header_scan.py）负责把 FITS 头读成这个结构，
domain 与 service 只依赖它，便于用假扫描器做单测。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ScannedFrame:
    path: Path
    target: str                     # 规范目标名（如 M42、IC1318B）
    panel: str | None               # 马赛克面板号；非马赛克为 None
    night: str                      # 天文夜 YYYY-MM-DD；无法解析为空串
    device: str                     # 机身/设备 id（如 seestar-s50）
    filter: str                     # 已归一通道名，无 FILTER 一律 UNKNOWN
    exposure_s: float
    gain: float | None
    binning: int | None
    width: int
    height: int
    size_bytes: int = 0
    date_obs: str | None = None
    object_name: str | None = None

    @property
    def dimensions(self) -> tuple[int, int]:
        return (self.width, self.height)

    @property
    def integration_h(self) -> float:
        return max(0.0, float(self.exposure_s or 0.0)) / 3600.0

    @property
    def name(self) -> str:
        return Path(self.path).name
