"""动态曝光模型（需求 4 的核心，《开发方案》5.3）。

不再固定 60 分钟：
    remaining = max(0, ideal_total − accumulated)

- ideal_total：目标"拍出好效果"需要的总有效积分时间。优先用 target 上已存的值，
  否则由 AnalysisAdvisor（规则表兜底 / AI 增强）估算。
- accumulated：本地已积累、且通过 QC 的有效积分时间（由筛片回写）。
- remaining：待补。= 0 → 素材够了，不再排，标"可进后期"。

纯计算：不联网、不查库。ideal 由注入的 Advisor 提供，accumulated 由 target 携带。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..model import DeviceProfile, Site, Target
from ...ports import AnalysisAdvisor


@dataclass(frozen=True)
class ExposureDecision:
    ideal_h: float
    accumulated_h: float
    remaining_h: float
    source: str            # 'RULE_TABLE'|'AI'|'USER'
    reason: str            # 必须附理由


class ExposureModel:
    """理想积分 − 已积累 = 待补。"""

    def __init__(self, advisor: AnalysisAdvisor):
        self._advisor = advisor

    def estimate_ideal(self, target: Target, device: DeviceProfile, site: Site) -> float:
        """直接由 Advisor 估理想积分（不落库、不看 target 已存值）。"""
        return self._advisor.estimate_ideal(target, device, site)

    def decide(self, target: Target, device: DeviceProfile, site: Site) -> ExposureDecision:
        accumulated = target.accumulated_effective_h

        if target.ideal_integration_h and target.ideal_integration_h > 0:
            ideal = target.ideal_integration_h
            source = target.ideal_source
            reason = f"理想积分沿用已存值（来源 {source}）"
        else:
            ideal = self._advisor.estimate_ideal(target, device, site)
            source = "RULE_TABLE"
            reason = f"由规则表按 目标类型/表面亮度/设备集光力/Bortle 估算 ≈ {ideal:.1f}h"

        remaining = max(0.0, ideal - accumulated)

        if remaining == 0.0:
            reason += f"；已积累 {accumulated:.2f}h ≥ 理想，素材已够，可进后期"
        else:
            reason += f"；已积累 {accumulated:.2f}h，还欠 {remaining:.2f}h"

        return ExposureDecision(
            ideal_h=ideal,
            accumulated_h=accumulated,
            remaining_h=remaining,
            source=source,
            reason=reason,
        )
