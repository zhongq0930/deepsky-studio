"""PlanRepo 落库 plan_slot.filter，并可按 filter 读回。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import CatalogRepo, PlanRepo, TargetRepo
from deepsky_studio.domain.model import PlanNight, PlanSlot, Target


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


def test_plan_slot_filter_roundtrip(db):
    CatalogRepo(db).upsert("messier", "Messier")
    tid = TargetRepo(db).upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4,
    ))
    with db.transaction() as conn:
        conn.execute("INSERT INTO device_profile(id, display_name) VALUES ('dev','D')")
    start = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)
    week = [PlanNight(
        device_profile_id="dev", night_date="2026-12-14", version=1,
        night_window_start=start, night_window_end=end,
        slots=[PlanSlot(target_id=tid, start_utc=start, end_utc=end,
                        planned_exposure_min=60.0, remaining_before_min=60.0,
                        max_alt_deg=70.0, filter="HA")],
    )]
    plans = PlanRepo(db)
    plans.save_night(week[0])

    active = plans.active_nights("dev")
    assert active[0]["slots"][0]["filter"] == "HA"
