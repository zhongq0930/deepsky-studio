"""第四期：计划导出服务（CSV/JSON/PNG 落盘）。"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from deepsky_studio.domain.model import PlanNight, PlanSlot
from deepsky_studio.services.plan_export_service import PlanExportService


class FakePlanRepo:
    def __init__(self, nights):
        self._nights = nights

    def load_active(self, device_id):
        return [n for n in self._nights if n.device_profile_id == device_id]


class FakeTargetRepo:
    def __init__(self, names):
        self._names = names

    def get(self, target_id):
        return SimpleNamespace(designation=self._names.get(target_id, str(target_id)))


def make_night() -> PlanNight:
    start = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
    return PlanNight(
        device_profile_id="seestar-s50", night_date="2026-12-19", version=1,
        night_window_start=start, night_window_end=start.replace(hour=16),
        slots=[PlanSlot(target_id=7, start_utc=start, end_utc=start.replace(hour=15),
                        planned_exposure_min=45.0, remaining_before_min=45.0,
                        max_alt_deg=60.0, filter="OIII", designation="M27")],
    )


def test_export_writes_three_formats(tmp_path):
    service = PlanExportService(FakePlanRepo([make_night()]), FakeTargetRepo({7: "M27"}))
    written = service.export("seestar-s50", tmp_path / "out")

    assert written["slots"] == "1" and written["nights"] == "1"
    csv_text = (tmp_path / "out" / "plan_seestar-s50.csv").read_text(encoding="utf-8-sig")
    assert "night_date,version,device" in csv_text and "M27" in csv_text

    payload = json.loads((tmp_path / "out" / "plan_seestar-s50.json").read_text(encoding="utf-8"))
    assert payload["nights"][0]["slots"][0]["filter"] == "OIII"

    png = (tmp_path / "out" / "plan_seestar-s50.png").read_bytes()
    assert png.startswith(b"\x89PNG\r\n\x1a\n")


def test_export_formats_can_be_limited(tmp_path):
    service = PlanExportService(FakePlanRepo([make_night()]), FakeTargetRepo({7: "M27"}))
    written = service.export("seestar-s50", tmp_path, formats=("json",))
    assert "json" in written and "csv" not in written and "png" not in written
    assert not (tmp_path / "plan_seestar-s50.png").exists()


def test_export_rejects_unknown_format(tmp_path):
    service = PlanExportService(FakePlanRepo([]), FakeTargetRepo({}))
    try:
        service.export("seestar-s50", tmp_path, formats=("xlsx",))
    except ValueError as exc:
        assert "不支持的导出格式" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("应当拒绝未知格式")
