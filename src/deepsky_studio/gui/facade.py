"""GUI 门面（第五期）：把容器里的服务收敛成页面直接可用的只读视图。

刻意不 import PySide6：门面可以脱离 Qt 单独测试，GUI 只是它的消费者。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class SetupSpec:
    site_name: str = "默认站点"
    lat: float = 39.9
    lon: float = 116.4
    elevation_m: float = 50.0
    bortle: int = 7
    timezone: str = "Asia/Shanghai"
    device: str = "seestar-s50"
    catalogs: tuple[str, ...] = ()


class GuiFacade:
    def __init__(self, container):
        self._container = container

    # --- 首启向导 ---
    def needs_setup(self) -> bool:
        return not self._container.device_repo.list()

    def setup(self, spec: SetupSpec) -> dict:
        from .bootstrap_helpers import seed_defaults

        return seed_defaults(self._container, spec)

    # --- 五个页面 ---
    def plan_rows(self, device_id: str = "seestar-s50") -> list[dict]:
        rows: list[dict] = []
        for night in self._container.plan_repo.load_active(device_id):
            for slot in night.slots:
                target = self._container.target_repo.get(slot.target_id)
                rows.append({
                    "night_date": night.night_date,
                    "version": night.version,
                    "start": slot.start_utc.strftime("%H:%M"),
                    "end": slot.end_utc.strftime("%H:%M"),
                    "target": target.designation if target else str(slot.target_id),
                    "filter": slot.filter or "UNKNOWN",
                    "planned_min": round(slot.planned_exposure_min, 1),
                    "max_alt": round(slot.max_alt_deg, 1),
                    "status": slot.status,
                })
        return rows

    def channel_rows(self) -> list[dict]:
        return [{
            "target": row.get("designation") or str(row["target_id"]),
            "channel": row.get("channel"),
            "ideal_h": row.get("ideal_h"),
            "accumulated_h": round(float(row.get("accumulated_h") or 0.0), 2),
            "gap_min": row.get("gap_minutes"),
            "last_shot": row.get("last_shot_date") or "-",
        } for row in self._container.channel_service.progress_detailed()]

    def library_rows(self) -> list[dict]:
        rows: list[dict] = []
        for session in self._container.session_repo.list():
            target = (self._container.target_repo.get(session["target_id"])
                      if session.get("target_id") else None)
            rows.append({
                "session_id": session["id"],
                "target": target.designation if target else "-",
                "night": session.get("night_date") or "-",
                "filter": session.get("filter") or "UNKNOWN",
                "frames": session.get("total_frames") or 0,
                "accepted": session.get("accepted_frames") or 0,
                "effective_h": round(float(session.get("effective_exposure_h") or 0.0), 2),
            })
        return rows

    def reshoot_rows(self) -> list[dict]:
        return [{
            "target": row["designation"],
            "channel": row["channel"],
            "deficit_h": row["deficit_h"],
            "gap_min": row["gap_minutes"],
            "last_shot": row["last_shot_date"] or "-",
        } for row in self._container.reshoot_service.suggest()]

    def config_rows(self) -> list[dict]:
        rows: list[dict] = []
        for device in self._container.device_repo.list():
            site = self._container.site_repo.get(device.site_id) if device.site_id else None
            rows.append({
                "kind": "设备",
                "name": device.id,
                "detail": f"{device.display_name} · {device.focal_length_mm:.0f}mm · "
                          f"{device.res_x}×{device.res_y}",
                "site": site.name if site else "-",
            })
        for site_id in range(1, 10):
            site = self._container.site_repo.get(site_id)
            if site is None:
                continue
            rows.append({
                "kind": "站点", "name": site.name,
                "detail": f"{site.lat:.3f}, {site.lon:.3f} · Bortle {site.bortle} · {site.timezone}",
                "site": "-",
            })
        rows.append({
            "kind": "数据根", "name": "library.db",
            "detail": str(self._container.db.path), "site": "-",
        })
        return rows

    def data_root(self) -> Path:
        return Path(self._container.db.path).parent

    def catalog_ids(self) -> list[str]:
        directory = Path(self._container.resources_dir) / "catalogs"
        return sorted(p.stem for p in directory.glob("*.csv"))

    def close(self) -> None:
        self._container.db.close()


def now_label() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
