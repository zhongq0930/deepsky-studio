"""第十二期：库路径体检与根目录重新定位（path check / path rebase）。"""
from __future__ import annotations

import shutil

import pytest

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    FrameRepo,
    SessionRepo,
    SettingsRepo,
    TargetRepo,
)
from deepsky_studio.domain.model import Frame, Session, Target
from deepsky_studio.services.path_service import PathService


@pytest.fixture()
def env(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "vault")
    roots.ensure()
    db = Database(roots.library_db)
    db.migrate()
    yield roots, db
    db.close()


def seed(db, roots, target="M42", night="2026-12-19"):
    CatalogRepo(db).upsert("messier", "Messier")
    target_id = TargetRepo(db).upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation=target,
        ra_deg=83.8, dec_deg=-5.4))
    group = f"M42/seestar-s50/{night}/HA_600s_g100_b2"
    source = roots.targets / group
    source.mkdir(parents=True, exist_ok=True)
    frame_path = source / "a.fit"
    frame_path.write_bytes(b"x" * 8)
    session_id = SessionRepo(db).create(Session(
        id=None, target_id=target_id, device_profile_id=None, site_id=None,
        source_dir=str(source), night_date=night, filter="HA", sub_exposure_s=600.0))
    FrameRepo(db).upsert(Frame(
        id=None, session_id=session_id, role="LIGHT", file_path=str(frame_path),
        content_hash="hash-a", exposure_s=600.0, filter="HA", qc_status="ACCEPTED",
        vault_path=str(frame_path), storage_state="VAULT"))
    return frame_path, source


def test_path_check_blocks_when_db_exists_but_vault_missing(env):
    roots, db = env
    seed(db, roots)
    shutil.rmtree(roots.vault_root)
    service = PathService(roots, SessionRepo(db), FrameRepo(db),
                          db_path=roots.library_db)

    report = service.check()

    assert report.blocking is True
    assert any(issue.code == "vault_missing" for issue in report.issues)
    assert not roots.vault_root.exists()   # 不得自动新建空 vault
    assert report.frames_missing == 1
    assert str(roots.targets / "M42") in "\n".join(report.examples)


def test_path_check_reports_missing_paths_and_examples(env):
    roots, db = env
    frame_path, _ = seed(db, roots)
    frame_path.unlink()
    service = PathService(roots, SessionRepo(db), FrameRepo(db),
                          db_path=roots.library_db)

    report = service.check()

    assert report.vault_exists is True
    assert report.frames == 1 and report.frames_missing == 1
    assert any(str(frame_path) in example for example in report.examples)
    assert any(issue.code == "paths_missing" for issue in report.issues)


def test_path_check_fresh_install_does_not_fail(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault")
    service = PathService(roots, None, None, db_path=roots.library_db)
    report = service.check()
    assert report.db_exists is False
    assert not report.blocking
    assert not roots.vault_root.exists()


def test_rebase_dry_run_then_apply_then_undo(env, tmp_path):
    roots, db = env
    frame_path, source = seed(db, roots)
    old_root = roots.vault_root
    new_root = tmp_path / "moved-vault"
    new_root.mkdir()
    settings = SettingsRepo(db)
    settings.set_json("storage_roots", {"vault_root": str(old_root),
                                        "workspace_root": str(old_root)})
    service = PathService(roots, SessionRepo(db), FrameRepo(db),
                          settings_repo=settings, db_path=roots.library_db)

    preview = service.rebase(str(old_root), str(new_root))
    assert preview["dry_run"] is True
    assert preview["sessions"] == 1 and preview["frames"] == 1
    assert preview["renamed_candidates"]      # 新根下还没有文件：只报告，不改名
    assert FrameRepo(db).all_frames()[0]["vault_path"] == str(frame_path)

    done = service.rebase(str(old_root), str(new_root), dry_run=False, yes=True)
    assert done["journal"] and not done["dry_run"]
    moved_path = new_root / frame_path.relative_to(old_root)
    assert FrameRepo(db).all_frames()[0]["vault_path"] == str(moved_path)
    assert SessionRepo(db).list()[0]["source_dir"].startswith(str(new_root))
    assert settings.get_json("storage_roots")["vault_root"] == str(new_root)

    undone = service.undo(done["journal"])
    assert undone["frames"] == 1 and undone["sessions"] == 1
    assert FrameRepo(db).all_frames()[0]["vault_path"] == str(frame_path)
    assert SessionRepo(db).list()[0]["source_dir"] == str(source)


def test_rebase_rejects_same_root(env):
    roots, db = env
    service = PathService(roots, SessionRepo(db), FrameRepo(db),
                          db_path=roots.library_db)
    with pytest.raises(ValueError):
        service.rebase(str(roots.vault_root), str(roots.vault_root))


def test_new_and_old_layouts_are_both_readable(env):
    """新布局 目标/机身/夜/组 与旧布局（phase10 / sessions）都能解析到实际文件。"""
    from deepsky_studio.app.paths import FrameLocation

    roots, db = env
    new_path = (roots.targets / "M42" / "seestar-s50" / "2026-12-19"
                / "HA_600s_g100_b2" / "new.fit")
    new_path.parent.mkdir(parents=True, exist_ok=True)
    new_path.write_bytes(b"x")
    phase10 = roots.session_dir("M42", "2026-12-19", "seestar-s50") / "phase10.fit"
    phase10.write_bytes(b"x")
    legacy = roots.legacy_session_dir("M42", "2026-12-20", "seestar-s50") / "legacy.fit"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_bytes(b"x")

    for path in (new_path, phase10, legacy):
        location = FrameLocation.from_row({"vault_path": str(path),
                                           "storage_state": "VAULT"})
        assert location.vault == path
        assert location.existing_files() == [path]

    assert roots.resolve_group_dir("M42", "2026-12-19", "seestar-s50",
                                   "HA_600s_g100_b2") == new_path.parent
    assert roots.resolve_group_dir("M42", "2026-12-19", "seestar-s50",
                                   "OIII_300s_g0_b1") == (
        roots.session_dir("M42", "2026-12-19", "seestar-s50") / "OIII_300s_g0_b1")
