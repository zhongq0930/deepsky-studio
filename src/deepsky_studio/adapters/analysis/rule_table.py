"""RuleTableAdvisor：动态曝光的离线兜底分析器（见《开发方案》5.3 / 7.3）。

纪律：AI 是增强不是依赖——没有 AI（离线/未配置）时，本规则表必须能独立跑通全流程。
查 exposure_rules.yaml，按 目标类型 × 设备集光力 × 站点光害(Bortle) × 表面亮度 估理想积分。
"""
from __future__ import annotations

from pathlib import Path

import yaml

from ...domain.model import DeviceProfile, Site, Target
from ...ports import AnalysisAdvisor, Assessment, ReshootSuggestion


class RuleTableAdvisor:
    """规则表兜底。所有经验数值来自 YAML，代码零硬编码。"""

    def __init__(self, rules_path: str | Path):
        self._rules_path = Path(rules_path)
        with open(self._rules_path, "r", encoding="utf-8") as f:
            self._rules = yaml.safe_load(f)

    def estimate_ideal(self, target: Target, device: DeviceProfile, site: Site) -> float:
        r = self._rules
        ref = r["reference"]

        base_table = r["base_hours_by_type"]
        base = base_table.get(target.object_type, base_table.get("default", 3.0))

        # 集光力：口径越大越快，t ∝ (参考口径 / 设备口径)^2
        aperture = device.aperture_mm or ref["aperture_mm"]
        device_factor = (ref["aperture_mm"] / aperture) ** 2

        # 光害：Bortle 越重越久
        bortle = site.bortle if site.bortle is not None else ref["bortle"]
        bf_table = r["bortle_factor"]
        bortle_factor = bf_table.get(str(bortle), bf_table.get(str(ref["bortle"]), 1.0))

        # 表面亮度修正（越暗越久）
        sb_cfg = r.get("surface_brightness", {})
        sb_factor = 1.0
        if sb_cfg.get("enabled") and target.surface_brightness is not None:
            dsb = target.surface_brightness - ref["surface_brightness"]
            sb_factor = 1.0 + sb_cfg.get("sb_k", 0.25) * dsb
            sb_factor = max(sb_cfg.get("min_factor", 0.6),
                          min(sb_cfg.get("max_factor", 3.0), sb_factor))

        ideal = base * device_factor * bortle_factor * sb_factor

        clamp = r.get("clamp", {})
        ideal = max(clamp.get("min_h", 0.5), min(clamp.get("max_h", 20.0), ideal))
        return round(ideal, 2)

    def explain(self, target: Target, device: DeviceProfile, site: Site) -> str:
        """给出一句可读的估算理由（用于 UI/日志）。"""
        ideal = self.estimate_ideal(target, device, site)
        return (
            f"规则表：{target.object_type or '未知类型'} 基准，"
            f"{device.display_name}（口径 {device.aperture_mm:.0f}mm），"
            f"Bortle {site.bortle if site.bortle is not None else '未知'} → ≈{ideal:.1f}h"
        )

    def assess_sufficiency(self, target: Target, qc_summary: dict) -> Assessment:
        deficit = target.remaining_h
        if deficit <= 0:
            return Assessment(True, f"已积累 {target.accumulated_effective_h:.2f}h，素材已够", 0.0)
        return Assessment(
            False,
            f"还欠 {deficit:.2f}h 有效积分",
            suggested_additional_h=deficit,
        )

    def suggest_reshoot(self, target: Target, deficit_h: float, candidates: list) -> ReshootSuggestion:
        best = candidates[0] if candidates else None
        return ReshootSuggestion(
            deficit_h=deficit_h,
            reason=f"{target.designation} 还欠 {deficit_h:.2f}h，退回候选池等下一可见窗口",
            best_night=getattr(best, "night_date", None),
        )
