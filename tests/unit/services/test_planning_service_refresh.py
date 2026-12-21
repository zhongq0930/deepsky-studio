"""PlanningService 排期前自动释放过期计划（S1-1 集成）。"""
from __future__ import annotations

from datetime import date

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import CatalogRepo, DeviceRepo, PlanRepo, SiteRepo, TargetRepo
from deepsky_studio.domain.model import DeviceProfile, Site, Target
from deepsky_studio.services.plan_lifecycle_service import PlanLifecycleService
from deepsky_studio.services.planning_service import PlanningService


class FakeExposureService:
    def ensure_ideal(self, target, device, site, persist=True):
        return None


class RecordingScheduler:
    def __init__(self):
        self.seen_target_ids: set[int] = set()

    def plan_week(self, candidates, device, site, week_start, constraints=None, nights=7):
        self.seen_target_ids = {
            cand.target.id if hasattr(cand, "target") else cand.id
            for cand in candidates
        }
        return []


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


def test_generate_week_expires_old_plan_before_listing_candidates(db):
    CatalogRepo(db).upsert("messier", "Messier")
    targets = TargetRepo(db)
    tid = targets.upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4, ideal_integration_h=4.0,
    ))
    targets.set_plan_state(tid, "已列入")

    sites = SiteRepo(db)
    sites.upsert(Site(id=1, name="站", lat=39.9, lon=116.4))
    devices = DeviceRepo(db)
    devices.upsert(DeviceProfile(
        id="dev", display_name="D", mount_type="ALTAZ", sensor_type="OSC",
        focal_length_mm=250, aperture_mm=50, pixel_size_um=2.9,
        res_x=1920, res_y=1080, site_id=1,
    ))

    plans = PlanRepo(db)
    with db.transaction() as conn:
        cur = conn.execute(
            """INSERT INTO plan_night(device_profile_id, night_date, version, is_active)
               VALUES ('dev','2026-12-01',1,1)"""
        )
        conn.execute(
            """INSERT INTO plan_slot(plan_night_id, target_id, start_utc, end_utc,
                                     planned_exposure_min, status)
               VALUES (?,?,?,?,?, 'PLANNED')""",
            (int(cur.lastrowid), tid, "2026-12-01T12:00:00", "2026-12-01T13:00:00", 60.0),
        )

    scheduler = RecordingScheduler()
    service = PlanningService(
        scheduler, FakeExposureService(), targets, devices, sites, plans,
        lifecycle_service=PlanLifecycleService(plans, targets),
    )
    service.generate_week("dev", None, date(2026, 12, 19), nights=1)

    assert tid in scheduler.seen_target_ids, "过期计划的目标应重新进入候选池"
