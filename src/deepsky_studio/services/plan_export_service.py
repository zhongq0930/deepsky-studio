"""计划导出服务：把当前活跃计划导出 CSV / JSON / PNG（第四期）。

只读计划库，不改变计划状态；同一时间只导出一个设备的活跃计划。
"""
from __future__ import annotations

import csv
from pathlib import Path

from ..adapters.files import write_bytes, write_json, write_text
from ..domain.planning.export import CSV_COLUMNS, plan_payload, render_png, slot_rows

_FORMATS = ("csv", "json", "png")


class PlanExportService:
    def __init__(self, plan_repo, target_repo):
        self._plans = plan_repo
        self._targets = target_repo

    def _names(self, nights) -> dict[int, str]:
        names: dict[int, str] = {}
        for night in nights:
            for slot in night.slots:
                if slot.target_id in names:
                    continue
                target = self._targets.get(slot.target_id)
                if target is not None:
                    names[slot.target_id] = target.designation
        return names

    def export(self, device_id: str, out_dir: str | Path,
               formats: tuple[str, ...] = _FORMATS) -> dict[str, str]:
        unknown = [f for f in formats if f not in _FORMATS]
        if unknown:
            raise ValueError(f"不支持的导出格式：{', '.join(unknown)}（可选 {', '.join(_FORMATS)}）")

        nights = self._plans.load_active(device_id)
        names = self._names(nights)
        rows = slot_rows(nights, names)
        directory = Path(out_dir)
        directory.mkdir(parents=True, exist_ok=True)
        written: dict[str, str] = {}

        if "csv" in formats:
            path = directory / f"plan_{device_id}.csv"
            content = _csv_text(rows)
            written["csv"] = str(write_text(path, content))
        if "json" in formats:
            path = directory / f"plan_{device_id}.json"
            written["json"] = str(write_json(path, plan_payload(nights, names)))
        if "png" in formats:
            path = directory / f"plan_{device_id}.png"
            written["png"] = str(write_bytes(path, render_png(rows)))
        written["slots"] = str(len(rows))
        written["nights"] = str(len(nights))
        return written


def _csv_text(rows: list[dict]) -> str:
    import io

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key) for key in CSV_COLUMNS})
    return "\ufeff" + buffer.getvalue()
