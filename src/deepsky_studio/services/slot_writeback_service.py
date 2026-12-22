"""slot 回写服务（第四期）：把实际拍摄量写回计划槽。

判定（按目标×滤镜对齐当晚通过帧的有效分钟数）：
- 0 分钟        → MISSED
- ≥ planned×95% → DONE
- 其余          → PARTIAL

只处理仍是 PLANNED 的槽；已 DONE/PARTIAL/MISSED/SKIPPED 的槽不覆盖。
"""
from __future__ import annotations


class SlotWritebackService:
    def __init__(self, plan_repo, frame_repo):
        self._plans = plan_repo
        self._frames = frame_repo

    def writeback_night(self, device_id: str, night_date: str,
                        done_ratio: float = 0.95) -> dict:
        actual = {
            (row["target_id"], row["filter"] or "UNKNOWN"): float(row["minutes"] or 0.0)
            for row in self._frames.accepted_minutes(device_id, night_date)
        }
        counts = {"DONE": 0, "PARTIAL": 0, "MISSED": 0}
        for night in self._plans.active_nights_for(device_id, night_date):
            for slot in self._plans.slots_for_night(night["id"]):
                if slot["status"] != "PLANNED":
                    continue
                minutes = actual.get(
                    (slot["target_id"], slot["filter"] or "UNKNOWN"), 0.0)
                planned = float(slot["planned_exposure_min"] or 0.0)
                if minutes <= 0:
                    status = "MISSED"
                elif planned > 0 and minutes >= planned * done_ratio:
                    status = "DONE"
                else:
                    status = "PARTIAL"
                self._plans.set_slot_status(slot["id"], status)
                counts[status] += 1
        return counts

    def writeback_device(self, device_id: str, done_ratio: float = 0.95) -> dict:
        totals = {"DONE": 0, "PARTIAL": 0, "MISSED": 0}
        for night in self._plans.active_nights_for(device_id):
            counts = self.writeback_night(device_id, night["night_date"], done_ratio)
            for key, value in counts.items():
                totals[key] += value
        return totals
