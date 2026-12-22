"""补拍服务（第四期）：从通道缺口算出补拍清单，并可选回写「需补拍」。"""
from __future__ import annotations


class ReshootService:
    def __init__(self, channel_repo, target_repo):
        self._channels = channel_repo
        self._targets = target_repo

    def suggest(self, min_gap_min: float = 30.0,
                target_id: int | None = None) -> list[dict]:
        rows: list[dict] = []
        for item in self._channels.progress_detailed(target_id):
            gap = float(item.get("gap_minutes") or 0.0)
            if gap < min_gap_min:
                continue
            ideal = float(item.get("ideal_h") or 0.0)
            rows.append({
                "target_id": item["target_id"],
                "designation": item.get("designation") or str(item["target_id"]),
                "common_name": item.get("common_name") or "",
                "channel": item.get("channel"),
                "ideal_h": round(ideal, 3),
                "accumulated_h": round(float(item.get("accumulated_h") or 0.0), 3),
                "deficit_h": round(gap / 60.0, 3),
                "gap_minutes": round(gap, 1),
                "last_shot_date": item.get("last_shot_date"),
                "ideal_source": item.get("ideal_source"),
            })
        rows.sort(key=lambda r: (-r["gap_minutes"], r["designation"], r["channel"]))
        return rows

    def apply(self, rows: list[dict]) -> list[int]:
        """把清单里的目标置为「需补拍」，返回受影响的 target_id。"""
        changed: list[int] = []
        for target_id in sorted({int(r["target_id"]) for r in rows}):
            target = self._targets.get(target_id)
            if target is None or target.plan_state == "需补拍":
                continue
            self._targets.set_plan_state(target_id, "需补拍")
            changed.append(target_id)
        return changed
