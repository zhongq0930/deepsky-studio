"""视场匹配与构图预警（纯几何计算，见《开发方案》4.1 选样）。

用设备画像的 FOV 与目标角尺寸比对，打四类标签：
- 太小：目标长边远小于 FOV 短边，浪费像素（给"单幅保守参考"）
- 刚好：目标落在 FOV 内且占比合理
- 旋转构图：目标长边超过 FOV 短边但仍在长边内 → 旋转使长边对齐 FOV 长边
- 需拼接：目标长边超过 FOV 长边 → 需马赛克拼接

全部纯函数：输入几何量，输出结果，零 IO。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FramingStatus = Literal["太小", "刚好", "旋转构图", "需拼接"]


@dataclass(frozen=True)
class Framing:
    status: FramingStatus
    advice: str
    target_major_arcmin: float
    fov_long_arcmin: float
    fov_short_arcmin: float
    fill_ratio: float          # 目标长边 / FOV 短边，用于展示"占比"


def framing_warning(
    target_major_arcmin: float,
    fov_x_deg: float,
    fov_y_deg: float,
    target_minor_arcmin: float | None = None,
    too_small_ratio: float = 0.30,
) -> Framing:
    """判定构图预警。

    target_major_arcmin: 目标长边角分（0 或未知时按点源处理，判"刚好"）。
    fov_x_deg/fov_y_deg: 设备视场（度）。
    too_small_ratio: 目标长边 < FOV 短边 × 此比例 → 判"太小"。
    """
    fov_long = max(fov_x_deg, fov_y_deg) * 60.0     # 度 → 角分
    fov_short = min(fov_x_deg, fov_y_deg) * 60.0

    if target_major_arcmin <= 0:
        return Framing("刚好", "点源/尺寸未知，单幅即可", 0.0, fov_long, fov_short, 0.0)

    fill = target_major_arcmin / fov_short if fov_short > 0 else 0.0

    if target_major_arcmin > fov_long:
        return Framing(
            "需拼接",
            f"目标长边 {target_major_arcmin:.0f}′ 超出 FOV 长边 {fov_long:.0f}′，需马赛克拼接",
            target_major_arcmin, fov_long, fov_short, fill,
        )
    if target_major_arcmin > fov_short:
        return Framing(
            "旋转构图",
            f"目标长边 {target_major_arcmin:.0f}′ 超出 FOV 短边 {fov_short:.0f}′，"
            f"旋转构图使长边对齐 FOV 长边（{fov_long:.0f}′）",
            target_major_arcmin, fov_long, fov_short, fill,
        )
    if fill < too_small_ratio:
        return Framing(
            "太小",
            f"目标长边仅占 FOV 短边 {fill*100:.0f}%，像素浪费，单幅保守参考即可",
            target_major_arcmin, fov_long, fov_short, fill,
        )
    return Framing(
        "刚好",
        f"目标长边占 FOV 短边 {fill*100:.0f}%，单幅构图合适",
        target_major_arcmin, fov_long, fov_short, fill,
    )
