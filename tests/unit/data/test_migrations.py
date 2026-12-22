"""数据层迁移与通道视图测试（0006）。"""
from __future__ import annotations

import pytest

from deepsky_studio.data import Database
from deepsky_studio.data.repositories import CatalogRepo, ChannelRepo, FrameRepo, TargetRepo
from deepsky_studio.domain.model import Frame, Target


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    yield database
    database.close()


def _seed_target(db, designation="M42", ra=83.8, dec=-5.4):
    CatalogRepo(db).upsert("messier", "Messier")
    return TargetRepo(db).upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation=designation,
        ra_deg=ra, dec_deg=dec, angular_size_arcmin=30.0,
    ))


def _new_session(db, target_id, source_dir="frames"):
    with db.transaction() as conn:
        cur = conn.execute(
            """INSERT INTO session(target_id, source_dir) VALUES (?,?)""",
            (target_id, source_dir),
        )
        return int(cur.lastrowid)


def _new_frame(db, session_id, suffix, exposure_s, filter_name, qc_status,
               date_obs="2026-10-01T12:00:00"):
    return FrameRepo(db).upsert(Frame(
        id=None, session_id=session_id, role="LIGHT",
        file_path=f"/tmp/{suffix}.fit", content_hash=f"hash-{suffix}",
        exposure_s=exposure_s, date_obs=date_obs, filter=filter_name,
        qc_status=qc_status,
    ))


def test_schema_reaches_0009_and_has_channel_columns(db):
    assert db.current_version() == 9
    frame_cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(frame)")}
    slot_cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(plan_slot)")}
    session_cols = {r["name"] for r in db.conn.execute("PRAGMA table_info(session)")}
    assert {"gain", "binning", "target_id", "panel"} <= frame_cols
    assert {"vault_path", "workspace_path", "storage_state"} <= frame_cols
    assert "filter" in slot_cols
    assert "night_date" in session_cols
    tables = {r["name"] for r in db.conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
    )}
    assert "target_channel" in tables
    assert "v_channel_progress" in tables


def test_channel_progress_counts_only_accepted_frames_and_gap(db):
    tid = _seed_target(db)
    sid = _new_session(db, tid)
    _new_frame(db, sid, "a", 600.0, "HA", "ACCEPTED", "2026-10-01T12:00:00")
    _new_frame(db, sid, "b", 300.0, "HA", "ACCEPTED", "2026-10-02T12:00:00")
    _new_frame(db, sid, "c", 1000.0, "HA", "REJECTED", "2026-10-03T12:00:00")
    _new_frame(db, sid, "d", 600.0, "OIII", "ACCEPTED", "2026-10-04T12:00:00")

    ChannelRepo(db).upsert(tid, "HA", ideal_h=2.0, ideal_source="USER")

    rows = ChannelRepo(db).progress(tid)
    assert len(rows) == 1
    row = rows[0]
    assert row["channel"] == "HA"
    assert row["ideal_h"] == 2.0
    assert row["accumulated_h"] == pytest.approx(0.25)   # 900s，拒绝帧不计
    assert row["gap_minutes"] == pytest.approx(105.0)    # 120 - 15
    assert row["last_shot_date"] == "2026-10-02"         # 拒绝帧的日期不算


def test_channel_gap_is_null_without_ideal(db):
    tid = _seed_target(db)
    sid = _new_session(db, tid)
    _new_frame(db, sid, "e", 600.0, "UNKNOWN", "ACCEPTED")
    ChannelRepo(db).upsert(tid, "UNKNOWN")
    row = ChannelRepo(db).progress(tid)[0]
    assert row["accumulated_h"] == pytest.approx(600.0 / 3600.0)
    assert row["gap_minutes"] is None


def test_channel_ensure_from_frames_creates_rows_idempotently(db):
    tid = _seed_target(db)
    sid = _new_session(db, tid)
    _new_frame(db, sid, "f", 600.0, "LP", "ACCEPTED")
    _new_frame(db, sid, "g", 600.0, None, "ACCEPTED")

    repo = ChannelRepo(db)
    assert repo.ensure_from_frames(tid) == ["LP", "UNKNOWN"]
    assert repo.ensure_from_frames(tid) == ["LP", "UNKNOWN"]
    assert [r["channel"] for r in repo.list(tid)] == ["LP", "UNKNOWN"]


def test_deleted_frames_do_not_count_towards_progress(db):
    """第七期：ACCEPTED 但 storage_state=DELETED 的帧不计进度与缺口。"""
    tid = _seed_target(db)
    sid = _new_session(db, tid)
    kept = _new_frame(db, sid, "kept", 600.0, "HA", "ACCEPTED")
    gone = _new_frame(db, sid, "gone", 1200.0, "HA", "ACCEPTED")
    repo = FrameRepo(db)
    repo.mark_deleted(gone)
    assert repo.get(gone)["storage_state"] == "DELETED"
    assert repo.get(kept)["storage_state"] == "VAULT"

    ChannelRepo(db).upsert(tid, "HA", ideal_h=1.0, ideal_source="USER")
    row = ChannelRepo(db).progress(tid)[0]
    assert row["accumulated_h"] == pytest.approx(600.0 / 3600.0)
    assert row["gap_minutes"] == pytest.approx(60.0 - 10.0)


def test_storage_columns_backfill_legacy_file_path(db):
    """迁移 0009：旧 file_path 回填为 vault_path，storage_state 默认 VAULT。"""
    tid = _seed_target(db)
    sid = _new_session(db, tid)
    fid = _new_frame(db, sid, "legacy", 300.0, "HA", "ACCEPTED")
    row = FrameRepo(db).get(fid)
    assert row["vault_path"] == "/tmp/legacy.fit"
    assert row["workspace_path"] is None
    assert row["storage_state"] == "VAULT"

    FrameRepo(db).set_storage(fid, "/vault/legacy.fit", "/ws/legacy.fit", "BOTH")
    row = FrameRepo(db).get(fid)
    assert (row["vault_path"], row["workspace_path"], row["storage_state"]) == (
        "/vault/legacy.fit", "/ws/legacy.fit", "BOTH")
