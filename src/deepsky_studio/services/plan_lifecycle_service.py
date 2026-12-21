"""计划生命周期服务（清单 S1-1：修复“排入计划后永不回流”的死锁）。

三条回流路径都只做一件事：确认目标当前没有活跃的计划槽后，把 plan_state
从“已列入”放回候选池可取的状态（未列入 / 需补拍）。

- 计划过期：night_date 早于今天且仍 active 的夜，未完成槽置 MISSED
- 标记未拍：用户把某个 PLANNED 槽标成 MISSED
- 手动跳过：用户跳过目标，将其活跃 PLANNED 槽全部置 SKIPPED

回流后候选池（list_candidates 读取 未列入 + 需补拍）即可重新取到该目标。
"""
from __future__ import annotations

from datetime import date

from ..data.repositories import PlanRepo, TargetRepo


class PlanLifecycleService:
    def __init__(self, plan_repo: PlanRepo, target_repo: TargetRepo):
        self._plans = plan_repo
        self._targets = target_repo

    def expire_outdated(self, today: date | None = None) -> list[int]:
        """过期计划回流，并兜底释放历史上已列入但无活跃计划的目标。"""
        cutoff = (today or date.today()).isoformat()
        released = set(self._plans.expire_active_before(cutoff))
        released.update(self._plans.stale_planned_target_ids())
        for target_id in sorted(released):
            self._return_to_pool(target_id)
        return sorted(released)

    def mark_not_shot(self, slot_id: int) -> int | None:
        """标记某个槽未拍；目标没有其他活跃槽时回流候选池。"""
        target_id = self._plans.mark_slot_missed(slot_id)
        if target_id is not None:
            self._return_to_pool(target_id)
        return target_id

    def skip_target(self, target_id: int) -> int:
        """手动跳过目标：活跃计划槽全部 SKIPPED，并回流候选池。返回跳过槽数。"""
        skipped = self._plans.skip_target_slots(target_id)
        self._return_to_pool(target_id)
        return skipped

    def _return_to_pool(self, target_id: int) -> None:
        """目标仍有其他活跃计划槽时保持“已列入”，否则放回候选池。"""
        if self._plans.has_active_planned_slot(target_id):
            return
        target = self._targets.get(target_id)
        if target is None:
            return
        plan_state = "需补拍" if (target.accumulated_effective_h > 0
                                   or target.shoot_state == "已拍") else "未列入"
        self._targets.set_plan_state(target_id, plan_state)
