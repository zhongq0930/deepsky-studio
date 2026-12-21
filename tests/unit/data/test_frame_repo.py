"""FrameRepo：通道维度字段落库与缺失 FILTER 兜底。"""
from __future__ import annotations

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import CatalogRepo, FrameRepo, TargetRepo
from deepsky_studio.domain.model import Frame, Target


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


def _session(db) -> tuple[int, int]:
    CatalogRepo(db).upsert("messier", "Messier")
    tid = TargetRepo(db).upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4,
    ))
    with db.transaction() as conn:
        cur = conn.execute("INSERT INTO session(target_id, source_dir) VALUES (?,?)",
                           (tid, "/tmp/frames"))
        return tid, int(cur.lastrowid)


def _frame(session_id, suffix, **kwargs):
    values = dict(
        id=None, session_id=session_id, role="LIGHT",
        file_path=f"/tmp/{suffix}.fit", content_hash=f"hash-{suffix}",
        width=100, height=100, exposure_s=600.0, date_obs="2026-10-13T12:00:00",
    )
    values.update(kwargs)
    return Frame(**values)


def test_upsert_persists_filter_gain_binning(db):
    _, sid = _session(db)
    repo = FrameRepo(db)
    fid = repo.upsert(_frame(sid, "a", filter="HA", gain=100.0, binning=2))

    row = repo.get(fid)
    assert row["filter"] == "HA"
    assert row["gain"] == 100.0
    assert row["binning"] == 2


def test_missing_filter_is_stored_as_unknown(db):
    _, sid = _session(db)
    repo = FrameRepo(db)
    fid = repo.upsert(_frame(sid, "b", filter=None))
    assert repo.get(fid)["filter"] == "UNKNOWN"


def test_content_hash_dedup_skips_second_insert(db):
    _, sid = _session(db)
    repo = FrameRepo(db)
    assert repo.upsert(_frame(sid, "c")) is not None
    assert repo.upsert(_frame(sid, "c")) is None
