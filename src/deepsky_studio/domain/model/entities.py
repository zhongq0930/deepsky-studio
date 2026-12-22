"""领域实体（dataclass）。

工程约定（见《工程实现设计》1）：
- domain 层零 IO：这些只是数据结构，不碰数据库/文件/网络。
- 时刻内部一律 UTC，仅展示层转本地时区。
- 三个正交状态字段（shoot/plan/review）见《开发方案》2.1。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

# --- 状态枚举（用字符串常量，直接落库，避免 Enum 序列化坑） ---
ShootState = Literal["未拍", "已拍"]
PlanState = Literal["未列入", "已列入", "需补拍"]
ReviewState = Literal["无", "待验收", "已验收"]

MountType = Literal["ALTAZ", "EQUATORIAL"]
SensorType = Literal["OSC", "MONO"]
IdealSource = Literal["RULE_TABLE", "AI", "USER"]
SlotStatus = Literal["PLANNED", "DONE", "PARTIAL", "MISSED", "SKIPPED"]


@dataclass(frozen=True)
class Site:
    """观测站点。挂在设备上（需求 11：每设备独立站点）。"""

    id: int
    name: str
    lat: float
    lon: float
    elevation_m: float = 0.0
    bortle: int | None = None
    sqm: float | None = None
    timezone: str = "UTC"          # 展示用；内部计算走 UTC
    horizon_mask_path: str | None = None


@dataclass(frozen=True)
class DeviceProfile:
    """设备画像。所有设备差异都在这里，代码中禁止 `if model==...`。

    fov_x_deg / fov_y_deg / image_scale_aspx 是派生量，构造后由光学参数实时算出，
    保持画像不可变、纯计算（见《工程实现设计》4.1）。
    """

    id: str
    display_name: str
    mount_type: MountType
    sensor_type: SensorType
    focal_length_mm: float
    aperture_mm: float
    pixel_size_um: float
    res_x: int
    res_y: int
    site_id: int
    wide_focal_mm: float | None = None
    wide_res_x: int | None = None
    wide_res_y: int | None = None
    bit_depth: int = 16
    can_darks: bool = False
    can_flats: bool = False
    can_bias: bool = False
    internal_dark: bool = True
    needs_software_flat: bool = True
    max_sub_exposure_s: float = 60.0
    siril_sensor_preset: str | None = None

    @property
    def fov_x_deg(self) -> float:
        return _fov_deg(self.res_x, self.pixel_size_um, self.focal_length_mm)

    @property
    def fov_y_deg(self) -> float:
        return _fov_deg(self.res_y, self.pixel_size_um, self.focal_length_mm)

    @property
    def image_scale_aspx(self) -> float:
        """角秒/像素 = 206.265 × 像素尺寸(µm) / 焦距(mm)。"""
        return 206.265 * self.pixel_size_um / self.focal_length_mm

    @property
    def f_ratio(self) -> float:
        return self.focal_length_mm / self.aperture_mm


def _fov_deg(res_px: int, pixel_um: float, focal_mm: float) -> float:
    sensor_mm = res_px * pixel_um / 1000.0
    return math.degrees(2.0 * math.atan(sensor_mm / (2.0 * focal_mm)))


@dataclass
class Target:
    """目标（跨会话累积的核心）。支持自定义 source='CUSTOM'（需求 3）。"""

    id: int | None
    catalog_id: str
    source: str                       # 'MESSIER'|'NGC'|'SH2'|...|'CUSTOM'
    designation: str                  # 'M42' | 'Sh2-103' | '乌贼星云'
    ra_deg: float
    dec_deg: float
    angular_size_arcmin: float = 0.0          # 长边
    angular_size_minor_arcmin: float | None = None  # 短边
    common_name: str | None = None
    object_type: str = ""
    surface_brightness: float | None = None
    magnitude: float | None = None
    ideal_integration_h: float = 0.0          # 需求 4：理想积分
    ideal_source: IdealSource = "RULE_TABLE"
    accumulated_effective_h: float = 0.0      # 需求 4：已积累有效积分（QC 回写）
    # 三正交状态（2.1）
    shoot_state: ShootState = "未拍"
    plan_state: PlanState = "未列入"
    review_state: ReviewState = "无"

    @property
    def remaining_h(self) -> float:
        """还欠多少小时（动态曝光模型的核心量）。"""
        return max(0.0, self.ideal_integration_h - self.accumulated_effective_h)


@dataclass
class PlanSlot:
    """计划里的一个时间槽（《开发方案》9.1 plan_slot）。"""

    target_id: int
    start_utc: datetime
    end_utc: datetime
    planned_exposure_min: float
    remaining_before_min: float
    max_alt_deg: float
    min_alt_deg: float = 0.0
    moon_sep_deg: float = 0.0
    astro_summary: str = ""
    framing_warning: str | None = None
    filter: str | None = None
    status: SlotStatus = "PLANNED"
    id: int | None = None
    plan_night_id: int | None = None
    # 便于导出时携带（非落库字段的展示辅助）
    designation: str = ""
    common_name: str = ""


@dataclass
class PlanNight:
    """某一晚的计划（可多版本滚动，需求 10）。"""

    device_profile_id: str
    night_date: str                    # 'YYYY-MM-DD'（当地日期）
    version: int
    night_window_start: datetime       # UTC
    night_window_end: datetime         # UTC
    slots: list[PlanSlot] = field(default_factory=list)
    per_night_cap: int = 3
    switch_time_min: float = 5.0
    altitude_min: float = 30.0
    altitude_max: float = 85.0
    moon_sep_min: float = 30.0
    moon_illum_pct: float = 0.0
    constraints_json: str = ""
    generated_at: datetime | None = None
    is_active: bool = True
    id: int | None = None


@dataclass
class Session:
    """实际拍摄会话（关联计划槽，计划 vs 实际对照）。字段见《开发方案》9.1。"""

    id: int | None
    target_id: int | None
    device_profile_id: str
    site_id: int | None
    source_dir: str
    night_date: str | None = None
    notes: str | None = None
    plan_slot_id: int | None = None
    date_start: datetime | None = None
    date_end: datetime | None = None
    sub_exposure_s: float = 0.0
    filter: str | None = None
    mount_mode: str | None = None
    total_frames: int = 0
    accepted_frames: int = 0
    rejected_frames: int = 0
    effective_exposure_h: float = 0.0
    median_fwhm_px: float | None = None
    rejection_rate: float | None = None


@dataclass
class Frame:
    """单帧（QC 指标 + 保留/淘汰/原因，需求 2）。字段见《开发方案》9.1。"""

    id: int | None
    session_id: int
    role: str                          # 'LIGHT'|'DARK'|'FLAT'|'BIAS'
    file_path: str
    content_hash: str
    target_id: int | None = None
    panel: str | None = None           # 马赛克面板号；非马赛克为 None
    width: int = 0
    height: int = 0
    exposure_s: float = 0.0
    date_obs: str | None = None
    filter: str = "UNKNOWN"            # 已归一的通道名；无 FILTER 头一律 UNKNOWN
    gain: float | None = None
    binning: int | None = None
    header_json: str = "{}"
    fwhm_px: float | None = None
    eccentricity: float | None = None
    bg_median: float | None = None
    star_count: int | None = None
    qc_status: str = "PENDING"         # 'PENDING'|'ACCEPTED'|'EXTERNAL_REJECTED'|'UNSURE'
    reject_reason: str | None = None
    vault_path: str | None = None      # 云同步目录路径（第七期）
    workspace_path: str | None = None  # 本地工作副本路径（archive 后清空）
    storage_state: str = "VAULT"       # 'VAULT'|'WORKSPACE'|'BOTH'|'MISSING'|'DELETED'


@dataclass
class Artifact:
    """后期成品（血缘）。字段见《开发方案》9.1。"""

    id: int | None
    target_id: int
    kind: str                          # 'STACK_LINEAR'|'STRETCHED'|'FINAL'|'PREVIEW'
    file_path: str | None = None
    file_format: str | None = None
    parent_artifact_id: int | None = None
    is_current: bool = True
    notes: str | None = None


@dataclass
class Acceptance:
    """验收记录。字段见《开发方案》9.1。"""

    id: int | None
    artifact_id: int
    target_id: int
    decision: str                      # 'ACCEPTED'|'REJECTED'
    reject_reason: str | None = None
    trigger_reshoot: bool = False
    reshoot_deficit_min: float = 0.0
    notes: str | None = None
