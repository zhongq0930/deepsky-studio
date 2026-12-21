"""S1-1：计划过期 / 标记未拍 / 手动跳过三条回流路径。"""
from __future__ import annotations

from datetime import date

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import CatalogRepo, PlanRepo, TargetRepo
from deepsky_studio.domain.model import Target
from deepsky_studio.services.plan_lifecycle_service import PlanLifecycleService


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


@pytest.fixture()
def repos(db):
    CatalogRepo(db).upsert("messier", "Messier")
    return PlanRepo(db), TargetRepo(db)


def _target(target_repo: TargetRepo, designation="M42", *, plan_state="已列入",
            ideal_h=4.0, accumulated_h=0.0, ra=83.8):
    return target_repo.upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation=designation,
        ra_deg=ra, dec_deg=-5.4, ideal_integration_h=ideal_h,
        accumulated_effective_h=accumulated_h, plan_state=plan_state,
    ))


def _plan(db, target_id, night_date="2026-12-20", status="PLANNED",
          is_active=1, start="2026-12-20T12:00:00", end="2026-12-20T13:00:00"):
    with db.transaction() as conn:
        cur = conn.execute(
            """INSERT INTO plan_night(device_profile_id, night_date, version, is_active)
               VALUES (NULL,?,1,?)""",
            (night_date, is_active),
        )
        night_id = int(cur.lastrowid)
        cur = conn.execute(
            """INSERT INTO plan_slot(plan_night_id, target_id, start_utc, end_utc,
                                     planned_exposure_min, status)
               VALUES (?,?,?,?,?,?)""",
            (night_id, target_id, start, end, 60.0, status),
        )
        return int(cur.lastrowid)


def _candidate_ids(target_repo):
    return {t.id for t in target_repo.list_candidates()}


def test_expired_plan_returns_target_to_candidate_pool(db, repos):
    plans, targets = repos
    tid = _target(targets)
    slot_id = _plan(db, tid, night_date="2026-12-01", status="PLANNED", is_active=1)

    assert tid not in _candidate_ids(targets)
    released = PlanLifecycleService(plans, targets).expire_outdated(date(2026, 12, 19))

    assert released == [tid]
    assert tid in _candidate_ids(targets)
    assert targets.get(tid).plan_state == "未列入"
    assert plans.get_slot(slot_id)["status"] == "MISSED"
    with db.conn:
        assert db.conn.execute(
            "SELECT is_active FROM plan_night WHERE id=(SELECT plan_night_id FROM plan_slot WHERE id=?)",
            (slot_id,),
        ).fetchone()["is_active"] == 0


def test_future_plan_is_not_expired(db, repos):
    plans, targets = repos
    tid = _target(targets)
    slot_id = _plan(db, tid, night_date="2026-12-25", status="PLANNED", is_active=1)

    assert PlanLifecycleService(plans, targets).expire_outdated(date(2026, 12, 19)) == []
    assert tid not in _candidate_ids(targets)
    assert targets.get(tid).plan_state == "已列入"
    assert plans.get_slot(slot_id)["status"] == "PLANNED"


def test_mark_not_shot_returns_target_when_no_other_active_slot(db, repos):
    plans, targets = repos
    tid = _target(targets)
    slot_id = _plan(db, tid, night_date="2026-12-20")

    returned = PlanLifecycleService(plans, targets).mark_not_shot(slot_id)

    assert returned == tid
    assert tid in _candidate_ids(targets)
    assert plans.get_slot(slot_id)["status"] == "MISSED"


def test_mark_not_shot_keeps_target_planned_while_other_slot_exists(db, repos):
    plans, targets = repos
    tid = _target(targets)
    first = _plan(db, tid, night_date="2026-12-20", start="2026-12-20T12:00:00",
                  end="2026-12-20T13:00:00")
    second = _plan(db, tid, night_date="2026-12-21", start="2026-12-21T12:00:00",
                   end="2026-12-21T13:00:00")
    lifecycle = PlanLifecycleService(plans, targets)

    assert lifecycle.mark_not_shot(first) == tid
    assert targets.get(tid).plan_state == "已列入"
    assert tid not in _candidate_ids(targets)

    assert lifecycle.mark_not_shot(second) == tid
    assert tid in _candidate_ids(targets)


def test_skip_target_marks_all_active_slots_and_returns_to_pool(db, repos):
    plans, targets = repos
    tid = _target(targets)
    first = _plan(db, tid, night_date="2026-12-20")
    second = _plan(db, tid, night_date="2026-12-21", start="2026-12-21T12:00:00",
                   end="2026-12-21T13:00:00")

    skipped = PlanLifecycleService(plans, targets).skip_target(tid)

    assert skipped == 2
    assert plans.get_slot(first)["status"] == "SKIPPED"
    assert plans.get_slot(second)["status"] == "SKIPPED"
    assert tid in _candidate_ids(targets)
    assert targets.get(tid).plan_state == "未列入"


def test_stale_planned_target_without_active_plan_is_released(db, repos):
    plans, targets = repos
    tid = _target(targets, plan_state="已列入", accumulated_h=1.0)
    _plan(db, tid, night_date="2026-11-01", status="MISSED", is_active=0)

    released = PlanLifecycleService(plans, targets).expire_outdated(date(2026, 12, 19))

    assert released == [tid]
    assert tid in _candidate_ids(targets)
    assert targets.get(tid).plan_state == "需补拍"


def test_finished_target_is_not_released_by_stale_sweep(db, repos):
    plans, targets = repos
    tid = _target(targets, plan_state="已列入", ideal_h=4.0, accumulated_h=4.0)

    assert PlanLifecycleService(plans, targets).expire_outdated(date(2026, 12, 19)) == []
    assert targets.get(tid).plan_state == "已列入"
    assert tid not in _candidate_ids(targets)
