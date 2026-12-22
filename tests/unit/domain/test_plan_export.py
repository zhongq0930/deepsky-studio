"""第四期：计划导出的 CSV 行、JSON 负载与 PNG 字节。"""
from __future__ import annotations

import struct
from datetime import datetime, timezone

from deepsky_studio.domain.model import PlanNight, PlanSlot
from deepsky_studio.domain.planning.export import (
    CSV_COLUMNS,
    plan_payload,
    render_png,
    slot_rows,
)


def make_night(status="PLANNED") -> PlanNight:
    start = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 19, 16, 0, tzinfo=timezone.utc)
    return PlanNight(
        device_profile_id="seestar-s50", night_date="2026-12-19", version=2,
        night_window_start=start, night_window_end=end, moon_illum_pct=12.0,
        slots=[PlanSlot(target_id=1, start_utc=start, end_utc=end,
                        planned_exposure_min=60.0, remaining_before_min=90.0,
                        max_alt_deg=72.5, moon_sep_deg=40.0, filter="HA",
                        status=status, designation="M42", common_name="猎户座大星云")],
    )


def test_slot_rows_include_all_columns():
    rows = slot_rows([make_night()], {1: "M42"})
    assert set(CSV_COLUMNS) <= set(rows[0])
    assert rows[0]["target"] == "M42"
    assert rows[0]["filter"] == "HA"
    assert rows[0]["status"] == "PLANNED"


def test_plan_payload_keeps_version_and_slots():
    payload = plan_payload([make_night("DONE")], {1: "M42"})
    assert payload["device"] == "seestar-s50"
    assert payload["nights"][0]["version"] == 2
    assert payload["nights"][0]["slots"][0]["status"] == "DONE"


def test_render_png_is_valid_png_with_expected_size():
    data = render_png(slot_rows([make_night()], {1: "M42"}))
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", data[16:24])
    assert width == 1000 and height >= 100
    assert b"IEND" in data
