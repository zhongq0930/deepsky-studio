"""第四期：补拍清单与成品验收。"""
from __future__ import annotations

import pytest

from deepsky_studio.app.composition import build_container
from deepsky_studio.domain.model import Target


@pytest.fixture()
def container(tmp_path):
    built = build_container(tmp_path / "data" / "library.db")
    built.catalog_repo.upsert("messier", "Messier")
    yield built
    built.db.close()


def seed_target(container, designation="M42") -> int:
    return container.target_repo.upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation=designation,
        ra_deg=83.8, dec_deg=-5.4,
    ))


def test_reshoot_suggest_and_apply(container):
    target_id = seed_target(container)
    container.target_repo.set_ideal(target_id, 2.0, "USER")
    container.channel_repo.upsert(target_id, "HA", ideal_h=2.0, ideal_source="USER")

    rows = container.reshoot_service.suggest(min_gap_min=30.0)
    assert len(rows) == 1
    assert rows[0]["channel"] == "HA"
    assert rows[0]["gap_minutes"] == pytest.approx(120.0)
    assert rows[0]["deficit_h"] == pytest.approx(2.0)

    assert container.reshoot_service.apply(rows) == [target_id]
    assert container.target_repo.get(target_id).plan_state == "需补拍"

    assert container.reshoot_service.apply(rows) == []


def test_reshoot_filters_small_gap(container):
    target_id = seed_target(container)
    container.channel_repo.upsert(target_id, "HA", ideal_h=0.1, ideal_source="USER")
    assert container.reshoot_service.suggest(min_gap_min=30.0) == []


def test_artifact_register_accept_and_reject(container):
    target_id = seed_target(container)
    service = container.artifact_service

    artifact_id = service.register(target_id, "FINAL", "/tmp/final.tif", notes="首版")
    assert service.list(target_id)[0]["kind"] == "FINAL"
    assert service.list(target_id)[0]["is_current"] == 1

    accepted = service.accept(artifact_id)
    assert accepted["decision"] == "ACCEPTED"
    assert container.target_repo.get(target_id).review_state == "已验收"

    second = service.register(target_id, "FINAL", "/tmp/final_v2.tif")
    rows = service.list(target_id)
    assert len(rows) == 2
    assert [row["id"] for row in rows if row["is_current"] == 1] == [second]

    rejected = service.reject(second, "星点拖尾", trigger_reshoot=True, deficit_min=45.0)
    assert rejected["trigger_reshoot"] is True
    assert container.target_repo.get(target_id).plan_state == "需补拍"

    acceptance = container.db.conn.execute(
        "SELECT * FROM acceptance ORDER BY id").fetchall()
    assert len(acceptance) == 2
    assert acceptance[-1]["reject_reason"] == "星点拖尾"
    assert acceptance[-1]["reshoot_deficit_min"] == 45.0


def test_artifact_rejects_unknown_target(container):
    with pytest.raises(ValueError):
        container.artifact_service.register(999, "FINAL")
    with pytest.raises(ValueError):
        container.artifact_service.accept(999)
