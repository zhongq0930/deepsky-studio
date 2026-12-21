"""PlanningService：target×channel 展开、plan_slot.filter 落库、dry-run 不写计划。"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    ChannelRepo,
    DeviceRepo,
    PlanRepo,
    SiteRepo,
    TargetRepo,
)
from deepsky_studio.domain.exposure import ExposureDecision
from deepsky_studio.domain.model import DeviceProfile, PlanNight, PlanSlot, Site, Target
from deepsky_studio.services.planning_service import PlanningService


class FakeExposureService:
    def ensure_ideal(self, target, device, site, persist=True):
        return ExposureDecision(4.0, target.accumulated_effective_h,
                                max(0.0, 4.0 - target.accumulated_effective_h),
                                "RULE_TABLE", "fake")


class RecordingScheduler:
    def __init__(self, result=None):
        self.result = result or []
        self.seen = []

    def plan_week(self, candidates, device, site, week_start, constraints=None, nights=7):
        self.seen = [(c.target.id, c.channel, c.ideal_h, c.accumulated_h)
                     for c in candidates]
        return self.result


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


def _seed(db):
    CatalogRepo(db).upsert("messier", "Messier")
    targets = TargetRepo(db)
    tid = targets.upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4, ideal_integration_h=4.0,
    ))
    sites = SiteRepo(db)
    sites.upsert(Site(id=1, name="站", lat=39.9, lon=116.4))
    devices = DeviceRepo(db)
    devices.upsert(DeviceProfile(
        id="dev", display_name="D", mount_type="ALTAZ", sensor_type="OSC",
        focal_length_mm=250, aperture_mm=50, pixel_size_um=2.9,
        res_x=1920, res_y=1080, site_id=1,
    ))
    return tid, targets, devices, sites, PlanRepo(db), ChannelRepo(db)


def test_channels_are_expanded_and_ideal_split_evenly(db):
    tid, targets, devices, sites, plans, channels = _seed(db)
    channels.upsert(tid, "HA", ideal_h=2.0, ideal_source="USER")
    channels.upsert(tid, "OIII")   # 无理想值 → 均分 4h/2

    scheduler = RecordingScheduler()
    service = PlanningService(scheduler, FakeExposureService(), targets, devices,
                              sites, plans, channel_repo=channels)
    service.generate_week("dev", None, date(2026, 12, 14), nights=1, persist=False)

    assert scheduler.seen == [
        (tid, "HA", 2.0, 0.0),
        (tid, "OIII", 2.0, 0.0),
    ]


def test_no_channel_rows_falls_back_to_unknown(db):
    tid, targets, devices, sites, plans, channels = _seed(db)
    scheduler = RecordingScheduler()
    service = PlanningService(scheduler, FakeExposureService(), targets, devices,
                              sites, plans, channel_repo=channels)
    service.generate_week("dev", None, date(2026, 12, 14), nights=1, persist=False)

    assert scheduler.seen == [(tid, "UNKNOWN", 4.0, 0.0)]


def _fake_week(tid, filter_name="HA"):
    start = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)
    return [PlanNight(
        device_profile_id="dev", night_date="2026-12-14", version=1,
        night_window_start=start, night_window_end=end,
        slots=[PlanSlot(target_id=tid, start_utc=start, end_utc=end,
                        planned_exposure_min=60.0, remaining_before_min=60.0,
                        max_alt_deg=70.0, min_alt_deg=50.0, moon_sep_deg=60.0,
                        astro_summary="fake", filter=filter_name,
                        designation="M42")],
    )]


def test_dry_run_does_not_write_plan(db):
    tid, targets, devices, sites, plans, channels = _seed(db)
    scheduler = RecordingScheduler(_fake_week(tid))
    service = PlanningService(scheduler, FakeExposureService(), targets, devices,
                              sites, plans, channel_repo=channels)

    week = service.generate_week("dev", None, date(2026, 12, 14), nights=1, persist=False)

    assert len(week) == 1
    assert db.conn.execute("SELECT COUNT(*) AS n FROM plan_night").fetchone()["n"] == 0
    assert targets.get(tid).plan_state == "未列入"


def test_apply_writes_filter_and_plan_state(db):
    tid, targets, devices, sites, plans, channels = _seed(db)
    scheduler = RecordingScheduler(_fake_week(tid, filter_name="HA"))
    service = PlanningService(scheduler, FakeExposureService(), targets, devices,
                              sites, plans, channel_repo=channels)

    service.generate_week("dev", None, date(2026, 12, 14), nights=1, persist=True)

    slot = db.conn.execute("SELECT * FROM plan_slot").fetchone()
    assert slot["filter"] == "HA"
    assert targets.get(tid).plan_state == "已列入"
