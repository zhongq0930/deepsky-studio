"""第七期：cull 读报告回写判定；--delete-rejected 默认 dry-run，--yes 才删。"""
from __future__ import annotations

import json

import pytest

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    ChannelRepo,
    FrameRepo,
    SessionRepo,
    TargetRepo,
)
from deepsky_studio.domain.model import Frame, Session, Target
from deepsky_studio.services.cull_service import CullService


@pytest.fixture()
def env(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    roots.ensure()
    db = Database(roots.library_db)
    db.migrate()
    CatalogRepo(db).upsert("messier", "Messier")
    target_id = TargetRepo(db).upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4,
    ))
    session_id = SessionRepo(db).create(Session(
        id=None, target_id=target_id, device_profile_id=None, site_id=None,
        source_dir=str(roots.targets), night_date="2026-12-19", filter="HA",
        sub_exposure_s=600.0,
    ))
    yield roots, db, session_id
    db.close()


def add_frame(db, roots, session_id, name, storage="VAULT"):
    vault_path = roots.targets / "M42" / "sessions" / "2026-12-19_seestar-s50" / name
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    vault_path.write_bytes(b"x" * 8)
    workspace_path = None
    if storage == "BOTH":
        workspace_path = roots.workspace_root / "scratch" / name
        workspace_path.parent.mkdir(parents=True, exist_ok=True)
        workspace_path.write_bytes(b"x" * 8)
    fid = FrameRepo(db).upsert(Frame(
        id=None, session_id=session_id, role="LIGHT", file_path=str(vault_path),
        content_hash=f"hash-{name}", exposure_s=600.0, filter="HA",
        qc_status="PENDING", vault_path=str(vault_path),
        workspace_path=str(workspace_path) if workspace_path else None,
        storage_state=storage,
    ))
    return fid, vault_path, workspace_path


def write_report(tmp_path):
    report = tmp_path / "subframe.csv"
    report.write_text("File,Status\n"
                      "a.fit,1\n"
                      "b.fit,0\n"
                      "outside.fit,0\n", encoding="utf-8")
    return report


def test_delete_rejected_is_dry_run_by_default(env, tmp_path):
    roots, db, session_id = env
    add_frame(db, roots, session_id, "a.fit")
    _, rejected, _ = add_frame(db, roots, session_id, "b.fit")
    outside = tmp_path / "outside" / "outside.fit"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    FrameRepo(db).upsert(Frame(
        id=None, session_id=session_id, role="LIGHT", file_path=str(outside),
        content_hash="hash-outside", exposure_s=600.0, filter="HA",
        qc_status="PENDING", vault_path=str(outside),
    ))

    service = CullService(roots, FrameRepo(db))
    report = service.run(write_report(tmp_path), delete_rejected=True, yes=False)

    assert report.reported == 3 and report.matched == 3
    assert report.accepted == 1 and report.rejected == 2
    assert report.dry_run is True and report.deleted == 0
    assert rejected.is_file()
    assert str(rejected) in report.planned_deletes
    assert any(item["reason"].startswith("不在 vault/workspace") for item in report.skipped)
    assert any(item.get("path") == str(outside) for item in report.skipped)

    rows = {r["file_path"]: r for r in FrameRepo(db).all_frames()}
    assert rows[str(rejected)]["qc_status"] == "EXTERNAL_REJECTED"
    assert rows[str(rejected)]["storage_state"] == "VAULT"


def test_yes_deletes_rejected_and_marks_deleted(env, tmp_path):
    roots, db, session_id = env
    add_frame(db, roots, session_id, "a.fit")
    fid, rejected, workspace = add_frame(db, roots, session_id, "b.fit", storage="BOTH")
    ChannelRepo(db).upsert(1, "HA", ideal_h=1.0, ideal_source="USER")

    service = CullService(roots, FrameRepo(db))
    report = service.run(write_report(tmp_path), delete_rejected=True, yes=True)

    assert report.deleted == 1
    assert not rejected.exists() and not workspace.exists()
    row = FrameRepo(db).get(fid)
    assert row["storage_state"] == "DELETED"
    assert row["qc_status"] == "EXTERNAL_REJECTED"
    assert report.log is not None and report.log.is_file()
    logged = [json.loads(line) for line in report.log.read_text(encoding="utf-8").splitlines()]
    assert {entry["path"] for entry in logged} == {str(rejected), str(workspace)}

    progress = ChannelRepo(db).progress(1)[0]
    assert progress["accumulated_h"] == pytest.approx(600.0 / 3600.0)
