"""ExposureService：dry-run 只补内存 ideal，不写库。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import CatalogRepo, TargetRepo
from deepsky_studio.domain.exposure import ExposureDecision
from deepsky_studio.domain.model import Target
from deepsky_studio.services.exposure_service import ExposureService


class FakeModel:
    def estimate_ideal(self, target, device, site):
        return 5.0

    def decide(self, target, device, site):
        return ExposureDecision(target.ideal_integration_h, target.accumulated_effective_h,
                                max(0.0, target.ideal_integration_h),
                                target.ideal_source, "fake")


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


def test_persist_false_does_not_write_ideal(db):
    CatalogRepo(db).upsert("messier", "Messier")
    targets = TargetRepo(db)
    tid = targets.upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4,
    ))
    target = targets.get(tid)
    service = ExposureService(FakeModel(), targets)
    device, site = SimpleNamespace(), SimpleNamespace()

    service.ensure_ideal(target, device, site, persist=False)
    assert target.ideal_integration_h == 5.0
    assert targets.get(tid).ideal_integration_h == 0.0

    target = targets.get(tid)
    service.ensure_ideal(target, device, site, persist=True)
    assert targets.get(tid).ideal_integration_h == 5.0
