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


def test_site_rows_count_only_light_frames(db):
    """0.7.1：站点会话帧数只算单帧，叠加成品（role='STACK'）不计入。"""
    from deepsky_studio.data.repositories import SessionRepo

    _, sid = _session(db)
    repo = FrameRepo(db)
    repo.upsert(_frame(sid, "a", qc_status="ACCEPTED"))
    repo.upsert(_frame(sid, "b", role="STACK", qc_status="ACCEPTED"))
    SessionRepo(db).update_summary(sid, 1, 1, 0, 600.0 / 3600.0)

    rows = SessionRepo(db).site_rows()
    assert len(rows) == 1
    assert rows[0]["frames"] == 1
    assert rows[0]["accepted"] == 1


def test_update_import_meta_can_correct_frame_role(db):
    """0.7.1：重复入库（同哈希）时按头把 role 纠正为 STACK。"""
    _, sid = _session(db)
    repo = FrameRepo(db)
    fid = repo.upsert(_frame(sid, "c"))
    assert repo.get(fid)["role"] == "LIGHT"

    repo.update_import_meta(fid, None, None, role="STACK")

    assert repo.get(fid)["role"] == "STACK"
