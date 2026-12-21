"""计划服务：生成周/月计划、滚动重排（用例编排，事务边界）。

数据流：
  candidates(state∈{未列入,需补拍}) → 过期回流 → ensure_ideal
  → 按 target×channel 展开候选 → Scheduler.plan_week →（可选）PlanRepo.save
"""
from __future__ import annotations

from datetime import date as _date

from ..data.repositories import ChannelRepo, DeviceRepo, PlanRepo, SiteRepo, TargetRepo
from ..domain.model import PlanNight
from ..domain.planning import PlanCandidate, PlanConstraints
from .exposure_service import ExposureService
from .plan_lifecycle_service import PlanLifecycleService


class PlanningService:
    def __init__(self, scheduler, exposure_service: ExposureService,
                 target_repo: TargetRepo, device_repo: DeviceRepo,
                 site_repo: SiteRepo, plan_repo: PlanRepo,
                 lifecycle_service: PlanLifecycleService | None = None,
                 channel_repo: ChannelRepo | None = None):
        self._scheduler = scheduler
        self._exposure = exposure_service
        self._targets = target_repo
        self._devices = device_repo
        self._sites = site_repo
        self._plans = plan_repo
        self._lifecycle = lifecycle_service
        self._channels = channel_repo

    def _candidate_pool(self, catalog_ids: list[str] | None):
        """排期前先让过期计划回流，避免“已列入”目标被永久锁死（S1-1）。"""
        if self._lifecycle is not None:
            self._lifecycle.expire_outdated()
        return self._targets.list_candidates(catalog_ids=catalog_ids)

    def _channel_candidates(self, targets, device, site,
                            persist_ideal: bool = True) -> list[PlanCandidate]:
        """把目标展开成 target×channel 候选；没有通道行时退化为 UNKNOWN 单通道。"""
        candidates: list[PlanCandidate] = []
        for target in targets:
            decision = self._exposure.ensure_ideal(
                target, device, site, persist=persist_ideal)
            total_ideal = (decision.ideal_h if decision is not None
                           else target.ideal_integration_h)
            rows = self._channels.list(target.id) if self._channels is not None else []
            if not rows:
                candidates.append(PlanCandidate(
                    target=target, channel="UNKNOWN",
                    ideal_h=total_ideal,
                    accumulated_h=target.accumulated_effective_h,
                    ideal_source=target.ideal_source,
                ))
                continue
            progress = {r["channel"]: r for r in self._channels.progress(target.id)}
            share = (total_ideal / len(rows)) if total_ideal > 0 else 0.0
            for row in rows:
                ideal = row["ideal_h"] if row["ideal_h"] and row["ideal_h"] > 0 else share
                accumulated = (progress.get(row["channel"]) or {}).get("accumulated_h") or 0.0
                candidates.append(PlanCandidate(
                    target=target,
                    channel=row["channel"],
                    ideal_h=float(ideal),
                    accumulated_h=float(accumulated),
                    ideal_source=row["ideal_source"] or target.ideal_source,
                ))
        return candidates

    def generate_week(self, device_id: str, catalog_ids: list[str] | None,
                      week_start: _date, constraints: PlanConstraints | None = None,
                      nights: int = 7, persist: bool = True) -> list[PlanNight]:
        device = self._devices.get(device_id)
        if device is None:
            raise ValueError(f"设备画像不存在：{device_id}")
        site = self._sites.get(device.site_id)
        if site is None:
            raise ValueError(f"设备 {device.id} 未绑定有效站点（site_id={device.site_id}）")
        targets = self._candidate_pool(catalog_ids)
        candidates = self._channel_candidates(targets, device, site, persist_ideal=persist)
        return self._generate_week_for(device, candidates, week_start, constraints,
                                       nights, persist=persist)

    def generate_week_combined(self, device_ids: list[str], catalog_ids: list[str] | None,
                               week_start: _date, constraints: PlanConstraints | None = None,
                               nights: int = 7, persist: bool = True) -> dict[str, list[PlanNight]]:
        """组合拍摄：每台设备跑完整候选池，靠打分里的视场适配项自然分流。"""
        devices = [d for d in (self._devices.get(x) for x in device_ids) if d]
        if not devices:
            raise ValueError("无可用设备")
        targets = self._candidate_pool(catalog_ids)
        result: dict[str, list[PlanNight]] = {}
        for device in devices:
            site = self._sites.get(device.site_id)
            if site is None:
                raise ValueError(f"设备 {device.id} 未绑定有效站点（site_id={device.site_id}）")
            candidates = self._channel_candidates(targets, device, site,
                                                  persist_ideal=persist)
            result[device.id] = self._generate_week_for(
                device, candidates, week_start, constraints, nights, persist=persist)
        return result

    def _generate_week_for(self, device, candidates: list[PlanCandidate],
                           week_start: _date, constraints: PlanConstraints | None,
                           nights: int, persist: bool) -> list[PlanNight]:
        site = self._sites.get(device.site_id)
        if site is None:
            raise ValueError(f"设备 {device.id} 未绑定有效站点（site_id={device.site_id}）")
        week = self._scheduler.plan_week(candidates, device, site, week_start,
                                         constraints, nights=nights)
        if not persist:
            return week

        scheduled_ids: set[int] = set()
        for pn in week:
            self._plans.save_night(pn)
            for slot in pn.slots:
                scheduled_ids.add(slot.target_id)
        for target_id in scheduled_ids:
            if self._targets.get(target_id) is not None:
                self._targets.set_plan_state(target_id, "已列入")
        return week

    def active_plan(self, device_id: str) -> list[dict]:
        return self._plans.active_nights(device_id)
