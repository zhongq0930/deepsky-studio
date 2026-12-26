"""第十期：新布局 targets/<目标>/<机身>/<夜>/ 与旧布局迁移。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from deepsky_studio.adapters.imaging import HeaderScanner
from deepsky_studio.app.paths import DataRoots
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    FrameRepo,
    SessionRepo,
    TargetRepo,
)
from deepsky_studio.domain.model import Frame, Session, Target
from deepsky_studio.services.group_service import GroupService
from deepsky_studio.services.layout_service import LayoutService


def write_fits(path: Path, value: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = "HA"
    hdu.header["EXPTIME"] = 600.0
    hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
    hdu.header["INSTRUME"] = "seestar-s50"
    hdu.header["GAIN"] = 100
    hdu.header["BINNING"] = 2
    hdu.writeto(path, overwrite=True)


@pytest.fixture()
def env(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    roots.ensure()
    db = Database(roots.library_db)
    db.migrate()
    yield roots, db
    db.close()


def legacy_dir(roots) -> Path:
    return roots.legacy_session_dir("M42", "2026-12-19", "seestar-s50")


def group_dir(roots, slug="HA_600s_g100_b2") -> Path:
    return roots.group_dir("M42", "2026-12-19", "seestar-s50", slug)


def test_new_session_dir_is_device_then_night(env):
    roots, _ = env
    path = roots.session_dir("M42", "2026-12-19", "seestar-s50")
    assert path == roots.targets / "M42" / "seestar-s50" / "2026-12-19"
    assert path.name == "2026-12-19"
    assert "2026-12-19_seestar-s50" not in str(path)


def test_resolve_session_dir_prefers_new_then_legacy(env):
    roots, _ = env
    old = legacy_dir(roots)
    old.mkdir(parents=True)
    assert roots.resolve_session_dir("M42", "2026-12-19", "seestar-s50") == old

    new = roots.session_dir("M42", "2026-12-19", "seestar-s50")
    new.mkdir(parents=True)
    assert roots.resolve_session_dir("M42", "2026-12-19", "seestar-s50") == new


def test_legacy_layout_is_still_readable_by_group(env):
    roots, _ = env
    write_fits(legacy_dir(roots) / "a.fit")
    write_fits(legacy_dir(roots) / "b.fit", 2)

    report = GroupService(HeaderScanner(), roots).run(roots.targets)

    assert report.counts()["groups"] == 1
    assert report.counts()["approved"] == 2
    group_dir = Path(report.groups[0]["dir"])
    assert group_dir.parent == roots.grouped / "M42" / "seestar-s50"
    assert "sessions" not in group_dir.parts
    assert (group_dir / "manifest.csv").is_file()


def seed_db(roots, db, with_frame=True):
    CatalogRepo(db).upsert("messier", "Messier")
    target_id = TargetRepo(db).upsert(Target(
        id=None, catalog_id="messier", source="MESSIER", designation="M42",
        ra_deg=83.8, dec_deg=-5.4))
    old_session = legacy_dir(roots)
    session_id = SessionRepo(db).create(Session(
        id=None, target_id=target_id, device_profile_id=None, site_id=None,
        source_dir=str(old_session), night_date="2026-12-19", filter="HA",
        sub_exposure_s=600.0))
    frame_id = None
    if with_frame:
        frame_id = FrameRepo(db).upsert(Frame(
            id=None, session_id=session_id, role="LIGHT",
            file_path=str(old_session / "a.fit"), content_hash="hash-a",
            exposure_s=600.0, filter="HA", qc_status="ACCEPTED",
            vault_path=str(old_session / "a.fit")))
    return session_id, frame_id


def test_layout_migrate_dry_run_then_apply_then_undo(env):
    roots, db = env
    old = legacy_dir(roots)
    write_fits(old / "a.fit")
    session_id, frame_id = seed_db(roots, db)
    service = LayoutService(roots, FrameRepo(db), SessionRepo(db),
                            scanner=HeaderScanner())

    plan = service.plan()
    assert plan.counts()["move"] == 1
    assert plan.moves[0].old == old / "a.fit"
    assert plan.moves[0].new == group_dir(roots) / "a.fit"
    assert plan.moves[0].group == "HA_600s_g100_b2"

    dry = service.apply(plan, dry_run=True)
    assert dry.dry_run and dry.moved == 0
    assert old.is_dir()
    assert FrameRepo(db).get(frame_id)["file_path"] == str(old / "a.fit")

    done = service.apply(plan, dry_run=False)
    new = group_dir(roots)
    assert done.moved == 1 and done.files == 1 and done.journal.is_file()
    assert not (old / "a.fit").exists() and (new / "a.fit").is_file()
    frame = FrameRepo(db).get(frame_id)
    assert frame["file_path"] == str(new / "a.fit")
    assert frame["vault_path"] == str(new / "a.fit")
    assert SessionRepo(db).get(session_id)["source_dir"] == str(new.parent)
    # 旧 sessions/ 空目录被清理
    assert not (roots.targets / "M42" / "sessions").exists()

    undone = service.undo(done.journal)
    assert undone.moved == 1 and not undone.errors
    assert (old / "a.fit").is_file() and not new.exists()
    assert FrameRepo(db).get(frame_id)["file_path"] == str(old / "a.fit")


def test_layout_migrate_conflict_does_not_overwrite(env):
    roots, db = env
    old = legacy_dir(roots)
    write_fits(old / "a.fit")
    seed_db(roots, db, with_frame=False)
    new = group_dir(roots)
    new.mkdir(parents=True)
    (new / "a.fit").write_bytes(b"keep")

    plan = LayoutService(roots, FrameRepo(db), SessionRepo(db),
                         scanner=HeaderScanner()).plan()

    assert plan.counts()["move"] == 0
    assert plan.counts()["conflict"] == 1
    assert (new / "a.fit").read_bytes() == b"keep"
    assert (old / "a.fit").is_file()


def test_layout_migrate_phase10_night_dir_to_group(env):
    """第十期布局 目标/机身/夜/ 里的帧也要迁到 夜/组/。"""
    roots, db = env
    old = roots.session_dir("M42", "2026-12-19", "seestar-s50")
    write_fits(old / "a.fit")
    seed_db(roots, db, with_frame=False)

    service = LayoutService(roots, FrameRepo(db), SessionRepo(db),
                            scanner=HeaderScanner())
    done = service.apply(service.plan(), dry_run=False)

    assert done.moved == 1
    assert (group_dir(roots) / "a.fit").is_file()
    assert not (old / "a.fit").exists()


def test_layout_reports_non_fits_without_moving(env):
    roots, db = env
    old = legacy_dir(roots)
    old.mkdir(parents=True, exist_ok=True)
    (old / "notes.txt").write_text("keep", encoding="utf-8")
    plan = LayoutService(roots, FrameRepo(db), SessionRepo(db),
                         scanner=HeaderScanner()).plan()
    assert plan.counts()["move"] == 0
    assert any("非 FITS" in item["reason"] for item in plan.skipped)


def test_layout_names_contain_no_night_device_combo(env):
    roots, _ = env
    path = roots.session_dir("M42", "2026-12-19", "seestar-s50")
    names = [part for part in path.parts if part not in roots.targets.parts]
    assert "sessions" not in names
    assert all("_" not in name or not name.startswith("2026-") for name in names)
    assert "seestar-s50" in names and "2026-12-19" in names


def test_layout_migrate_sends_stack_to_target_stacks(env):
    """0.7.1 回归：旧目录里的叠加成品迁到 目标/stacks/机身/组/，不混进单帧组目录。"""
    roots, db = env
    old = legacy_dir(roots)
    write_fits(old / "a.fit")
    stack = old / "Stacked_M42.fit"
    write_fits(stack)
    hdul = fits.open(stack, mode="update")
    hdul[0].header["IMAGETYP"] = "Master Light"
    hdul[0].header["STACKCNT"] = 30
    hdul.flush()
    hdul.close()
    seed_db(roots, db, with_frame=False)

    service = LayoutService(roots, FrameRepo(db), SessionRepo(db),
                            scanner=HeaderScanner())
    plan = service.plan()
    moves = {move.old.name: move for move in plan.moves}
    assert moves["Stacked_M42.fit"].new == (
        roots.targets / "M42" / "stacks" / "seestar-s50" / "HA_600s_g100_b2"
        / "Stacked_M42.fit")
    assert moves["a.fit"].new == group_dir(roots) / "a.fit"

    done = service.apply(plan, dry_run=False)
    assert done.moved == 2
    assert (roots.targets / "M42" / "stacks" / "seestar-s50"
            / "HA_600s_g100_b2" / "Stacked_M42.fit").is_file()
    assert (group_dir(roots) / "a.fit").is_file()
    assert not (group_dir(roots) / "Stacked_M42.fit").exists()
