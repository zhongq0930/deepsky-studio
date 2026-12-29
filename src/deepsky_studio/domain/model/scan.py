"""扫描得到的单帧（organize / group / mosaic 共用，纯数据、零 IO）。

adapter（adapters/imaging/header_scan.py）负责把 FITS 头读成这个结构，
domain 与 service 只依赖它，便于用假扫描器做单测。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# 帧类型（0.7.1）：只有「单帧 light」与「叠加成品」需要分开落位。
# 校准帧（DARK/FLAT/BIAS）暂无 vault 位置约定，仍按原行为处理。
FRAME_TYPE_LIGHT = "LIGHT"
FRAME_TYPE_STACK = "STACK"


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
    frame_type: str = FRAME_TYPE_LIGHT   # 'LIGHT'（单帧）或 'STACK'（叠加成品）
    # 0.7.2：机身识别证据（由 adapters/imaging 填入，domain 只读）。
    # device_source 为命中的判据字段（CREATOR/FOCALLEN/TELESCOP/INSTRUME）；
    # device_evidence 为头里机型字段摘要，None 表示头里完全没有机型字段。
    device_source: str | None = None
    device_evidence: str | None = None

    @property
    def is_stack(self) -> bool:
        return self.frame_type == FRAME_TYPE_STACK

    @property
    def dimensions(self) -> tuple[int, int]:
        return (self.width, self.height)

    @property
    def integration_h(self) -> float:
        return max(0.0, float(self.exposure_s or 0.0)) / 3600.0

    @property
    def name(self) -> str:
        return Path(self.path).name
