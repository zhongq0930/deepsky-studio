"""第七期：archive 把 workspace 副本收回 vault，并更新 storage_state。"""
from __future__ import annotations

import pytest

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    FrameRepo,
    SessionRepo,
    TargetRepo,
)
from deepsky_studio.domain.model import Frame, Session, Target
from deepsky_studio.services.archive_service import ArchiveService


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


def add_workspace_frame(roots, db, session_id, name="a.fit"):
    vault_path = roots.targets / "M42" / "seestar-s50" / "2026-12-19" / name
    workspace_path = roots.workspace_root / "scratch" / name
    workspace_path.parent.mkdir(parents=True, exist_ok=True)
    workspace_path.write_bytes(b"x" * 8)
    fid = FrameRepo(db).upsert(Frame(
        id=None, session_id=session_id, role="LIGHT", file_path=str(workspace_path),
        content_hash=f"hash-{name}", exposure_s=600.0, filter="HA",
        qc_status="ACCEPTED", vault_path=str(vault_path),
        workspace_path=str(workspace_path), storage_state="WORKSPACE",
    ))
    return fid, vault_path, workspace_path


def add_master(roots, name="seestar-s50/M42/master.xisf"):
    path = roots.stacks / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"master")
    return path


def test_archive_dry_run_changes_nothing(env):
    roots, db, session_id = env
    _, vault_path, workspace_path = add_workspace_frame(roots, db, session_id)
    master = add_master(roots)

    report = ArchiveService(roots, FrameRepo(db)).run(dry_run=True)

    assert report.dry_run and report.frames == 1 and report.frames_copied == 1
    assert workspace_path.is_file() and not vault_path.exists()
    archived = roots.target_stacks("M42") / "seestar-s50" / "master.xisf"
    assert master.is_file() and not archived.exists()


def test_archive_moves_frames_and_masters_to_vault(env):
    roots, db, session_id = env
    fid, vault_path, workspace_path = add_workspace_frame(roots, db, session_id)
    master = add_master(roots)

    report = ArchiveService(roots, FrameRepo(db)).run(dry_run=False)

    assert report.ok
    assert report.frames_archived == 1 and report.masters_removed == 1
    assert vault_path.is_file() and not workspace_path.exists()
    archived = roots.target_stacks("M42") / "seestar-s50" / "master.xisf"
    assert archived.is_file() and not master.exists()
    assert report.log is not None and report.log.is_file()

    row = FrameRepo(db).get(fid)
    assert row["storage_state"] == "VAULT"
    assert row["workspace_path"] is None
    assert row["vault_path"] == str(vault_path)


def test_archive_rejects_vault_workspace_size_mismatch(env):
    roots, db, session_id = env
    fid, vault_path, workspace_path = add_workspace_frame(roots, db, session_id)
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    vault_path.write_bytes(b"different-size")

    report = ArchiveService(roots, FrameRepo(db)).run(dry_run=False)

    assert not report.ok and report.frames_archived == 0
    assert workspace_path.is_file()
    assert FrameRepo(db).get(fid)["storage_state"] == "WORKSPACE"
