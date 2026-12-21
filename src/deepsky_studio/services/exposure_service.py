"""曝光服务：调 ExposureModel + AnalysisAdvisor，把 ideal 持久化（可解释、可复现）。"""
from __future__ import annotations

from ..data.repositories import TargetRepo
from ..domain.exposure import ExposureDecision, ExposureModel
from ..domain.model import DeviceProfile, Site, Target


class ExposureService:
    def __init__(self, model: ExposureModel, target_repo: TargetRepo):
        self._model = model
        self._targets = target_repo

    def decide(self, target: Target, device: DeviceProfile, site: Site) -> ExposureDecision:
        return self._model.decide(target, device, site)

    def ensure_ideal(self, target: Target, device: DeviceProfile, site: Site,
                     persist: bool = True) -> ExposureDecision:
        """若目标还没有 ideal，估算并落库（source=RULE_TABLE），后续排计划沿用同一值。

        dry-run 传 persist=False：只在内存中补 ideal，不写库。
        """
        if target.ideal_integration_h <= 0:
            ideal = self._model.estimate_ideal(target, device, site)
            if persist and target.id is not None:
                self._targets.set_ideal(target.id, ideal, "RULE_TABLE")
            target.ideal_integration_h = ideal
            target.ideal_source = "RULE_TABLE"
        return self._model.decide(target, device, site)
