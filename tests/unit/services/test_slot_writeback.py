"""第四期：slot 回写（DONE / PARTIAL / MISSED）。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from deepsky_studio.app.composition import build_container
from deepsky_studio.domain.model import DeviceProfile, Frame, PlanNight, PlanSlot, Session, Target


def seed_device(container) -> None:
    container.device_repo.upsert(DeviceProfile(
        id="seestar-s50", display_name="Seestar S50", mount_type="ALTAZ",
        sensor_type="OSC", focal_length_mm=250.0, aperture_mm=50.0,
        pixel_size_um=2.9, res_x=1080, res_y=1920, site_id=None,
    ))


def seed_target(container, designation="M42") -> int:
    container.catalog_repo.upsert("messier", "Messier")
    return container.target_repo.upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation=designation,
        ra_deg=83.8, dec_deg=-5.4,
    ))


def seed_plan(container, target_id: int, planned_min=60.0, filter_name="HA",
              night_date="2026-12-19") -> tuple[int, int]:
    start = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
    night = PlanNight(
        device_profile_id="seestar-s50", night_date=night_date, version=1,
        night_window_start=start, night_window_end=start.replace(hour=18),
        slots=[PlanSlot(
            target_id=target_id, start_utc=start, end_utc=start.replace(hour=15),
            planned_exposure_min=planned_min, remaining_before_min=planned_min,
            max_alt_deg=60.0, filter=filter_name,
        )],
    )
    night_id = container.plan_repo.save_night(night)
    slot_id = container.plan_repo.slots_for_night(night_id)[0]["id"]
    return night_id, slot_id


def seed_frames(container, target_id: int, count: int, exposure_s=600.0,
                filter_name="HA", night_date="2026-12-19") -> int:
    session_id = container.session_repo.create(Session(
        id=None, target_id=target_id, device_profile_id="seestar-s50", site_id=None,
        source_dir="/tmp/src", night_date=night_date, filter=filter_name,
        sub_exposure_s=exposure_s, total_frames=count,
    ))
    for index in range(count):
        container.frame_repo.upsert(Frame(
            id=None, session_id=session_id, role="LIGHT",
            file_path=f"/tmp/f{index}.fit",
            content_hash=f"hash-{target_id}-{filter_name}-{index}",
            target_id=target_id, exposure_s=exposure_s, filter=filter_name,
            qc_status="ACCEPTED",
        ))
    return session_id


@pytest.fixture()
def container(tmp_path):
    built = build_container(tmp_path / "data" / "library.db")
    seed_device(built)
    yield built
    built.db.close()


def test_writeback_missed_when_no_accepted_frames(container):
    target_id = seed_target(container)
    _, slot_id = seed_plan(container, target_id)

    counts = container.slot_writeback_service.writeback_night("seestar-s50", "2026-12-19")
    assert counts == {"DONE": 0, "PARTIAL": 0, "MISSED": 1}
    assert container.plan_repo.get_slot(slot_id)["status"] == "MISSED"


def test_writeback_done_when_planned_minutes_reached(container):
    target_id = seed_target(container)
    _, slot_id = seed_plan(container, target_id, planned_min=60.0)
    seed_frames(container, target_id, count=6)

    counts = container.slot_writeback_service.writeback_night("seestar-s50", "2026-12-19")
    assert counts["DONE"] == 1
    assert container.plan_repo.get_slot(slot_id)["status"] == "DONE"


def test_writeback_partial_when_short(container):
    target_id = seed_target(container)
    _, slot_id = seed_plan(container, target_id, planned_min=60.0)
    seed_frames(container, target_id, count=3)

    counts = container.slot_writeback_service.writeback_night("seestar-s50", "2026-12-19")
    assert counts["PARTIAL"] == 1
    assert container.plan_repo.get_slot(slot_id)["status"] == "PARTIAL"


def test_writeback_keeps_non_planned_status(container):
    target_id = seed_target(container)
    _, slot_id = seed_plan(container, target_id)
    container.plan_repo.set_slot_status(slot_id, "SKIPPED")

    counts = container.slot_writeback_service.writeback_night("seestar-s50", "2026-12-19")
    assert counts == {"DONE": 0, "PARTIAL": 0, "MISSED": 0}
    assert container.plan_repo.get_slot(slot_id)["status"] == "SKIPPED"
