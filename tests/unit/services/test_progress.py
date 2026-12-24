"""第十一期：service 层进度回调（总数/序列）、协作式取消与日志完整性。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    FrameRepo,
    SessionRepo,
    TargetRepo,
)
from deepsky_studio.domain.model import Frame, ScannedFrame, Session, Target
from deepsky_studio.services.archive_service import clean_workspace
from deepsky_studio.services.cull_service import CullService
from deepsky_studio.services.layout_service import LayoutService
from deepsky_studio.services.organize_service import OrganizeService


class CancelAfter:
    """前 `allowed` 次询问返回否，之后返回是：模拟处理完 N 个条目后点取消。"""

    def __init__(self, allowed: int = 1) -> None:
        self.allowed = allowed
        self.calls = 0

    def cancelled(self) -> bool:
        self.calls += 1
        return self.calls > self.allowed


def CancelAfterFirst() -> CancelAfter:  # noqa: N802 - 测试辅助，读起来像构造器
    return CancelAfter(1)


class CancelNow:
    def cancelled(self) -> bool:
        return True


def scanned(path: Path) -> ScannedFrame:
    return ScannedFrame(
        path=path, target="M42", panel=None, night="2026-12-19", device="seestar-s50",
        filter="HA", exposure_s=600.0, gain=100.0, binning=2,
        width=1080, height=1920, size_bytes=path.stat().st_size,
    )


class FakeScanner:
    def __init__(self, frames):
        self.frames = frames

    def scan_tree(self, root, recursive=True):
        return list(self.frames)

    def scan(self, path):
        return ScannedFrame(
            path=Path(path), target="M42", panel=None, night="2026-12-19",
            device="seestar-s50", filter="HA", exposure_s=600.0, gain=100.0,
            binning=2, width=1080, height=1920, size_bytes=1,
        )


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


def add_frame(db, roots, session_id, name):
    vault_path = roots.targets / "M42" / "seestar-s50" / "2026-12-19" / name
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    vault_path.write_bytes(b"x" * 8)
    FrameRepo(db).upsert(Frame(
        id=None, session_id=session_id, role="LIGHT", file_path=str(vault_path),
        content_hash=f"hash-{name}", exposure_s=600.0, filter="HA",
        qc_status="PENDING", vault_path=str(vault_path), storage_state="VAULT",
    ))
    return vault_path


# --- organize ---
def test_organize_progress_sequence_has_total_and_paths(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    raw = tmp_path / "raw"
    raw.mkdir()
    names = ("a.fit", "b.fit", "c.fit")
    for name in names:
        (raw / name).write_bytes(b"x")
    service = OrganizeService(FakeScanner([scanned(raw / n) for n in names]), roots)
    plan = service.plan(raw)

    events = []
    report = service.apply(plan, progress=events.append)

    assert report.moved == 3 and not report.cancelled
    assert {event.total for event in events} == {3}
    assert [event.processed for event in events] == [0, 1, 2, 3, 3]
    assert all(event.phase == "organize" for event in events)
    assert "a.fit" in events[1].current_path
    assert events[-1].message == "整理完成"


def test_organize_cancel_stops_after_current_file_and_journal_is_undoable(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    raw = tmp_path / "raw"
    raw.mkdir()
    names = ("a.fit", "b.fit", "c.fit")
    for name in names:
        (raw / name).write_bytes(b"x")
    service = OrganizeService(FakeScanner([scanned(raw / n) for n in names]), roots)
    plan = service.plan(raw)

    events = []
    report = service.apply(plan, progress=events.append, cancel=CancelAfterFirst())

    assert report.cancelled is True
    assert report.moved == 1
    assert [event.processed for event in events] == [0, 1, 1]
    assert "已取消" in events[-1].message
    assert len(report.journal.read_text(encoding="utf-8").strip().splitlines()) == 1
    assert (raw / "b.fit").is_file() and (raw / "c.fit").is_file()

    undo = service.undo(report.journal)
    assert undo.restored == 1
    assert (raw / "a.fit").is_file()


# --- layout migrate ---
def test_layout_progress_and_cancel_keep_journal(env):
    roots, db, _ = env
    for night, device in (("2026-12-19", "seestar-s50"), ("2026-12-20", "seestar-s50")):
        legacy = roots.legacy_session_dir("M42", night, device)
        legacy.mkdir(parents=True, exist_ok=True)
        (legacy / "a.fit").write_bytes(b"x")
    service = LayoutService(roots, FrameRepo(db), SessionRepo(db),
                            scanner=FakeScanner([]))
    plan = service.plan()
    assert len(plan.moves) == 2

    events = []
    report = service.apply(plan, dry_run=False, progress=events.append)

    assert report.moved == 2 and not report.cancelled
    assert {event.total for event in events} == {2}
    assert [event.processed for event in events] == [0, 1, 2, 2]
    assert all(event.phase == "layout" for event in events)

    windows = roots.legacy_session_dir("M42", "2026-12-21", "seestar-s50")
    windows.mkdir(parents=True, exist_ok=True)
    (windows / "b.fit").write_bytes(b"x")
    plan2 = service.plan()
    events2 = []
    report2 = service.apply(plan2, dry_run=False, progress=events2.append,
                            cancel=CancelNow())
    assert report2.cancelled is True and report2.moved == 0
    assert report2.journal is None
    assert windows.is_dir()
    assert [event.processed for event in events2] == [0, 0]


# --- cull 删除 ---
def test_cull_progress_total_and_cancel_reports_deleted(env, tmp_path):
    roots, db, session_id = env
    add_frame(db, roots, session_id, "a.fit")
    rejected = add_frame(db, roots, session_id, "b.fit")
    report_csv = tmp_path / "subframe.csv"
    report_csv.write_text("File,Status\na.fit,1\nb.fit,0\n", encoding="utf-8")

    cull = CullService(roots, FrameRepo(db))
    events = []
    report = cull.run(report_csv, delete_rejected=True, yes=True, progress=events.append)

    assert report.reported == 2 and report.matched == 2
    assert {event.total for event in events} == {2}
    assert [event.processed for event in events][0] == 0
    assert report.deleted == 1 and not rejected.is_file()

    # 取消：处理完前两个条目（含删除 1 个判废帧）后停手，并报告已删除数量
    add_frame(db, roots, session_id, "a2.fit")
    add_frame(db, roots, session_id, "b2.fit")
    kept = add_frame(db, roots, session_id, "c2.fit")
    report_csv.write_text("File,Status\na2.fit,1\nb2.fit,0\nc2.fit,0\n", encoding="utf-8")
    events2 = []
    report2 = cull.run(report_csv, delete_rejected=True, yes=True,
                       progress=events2.append, cancel=CancelAfter(2))
    assert report2.cancelled is True
    assert report2.deleted == 1
    assert report2.deleted == len([e for e in events2 if e.message == "已删除判废帧"])
    assert kept.is_file()
    assert "已取消" in events2[-1].message and "已删除 1 帧" in events2[-1].message


# --- clean --workspace ---
def test_clean_workspace_progress_and_cancel(env):
    roots, _, _ = env
    files = [roots.deliver / "grouped" / f"{i}.bin" for i in range(3)]
    for path in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 4)

    events = []
    payload = clean_workspace(roots, dry_run=False, progress=events.append)
    assert payload["files"] == 3 and payload["deleted"] == 3
    assert {event.total for event in events} == {3}
    assert [event.processed for event in events] == [0, 1, 2, 3, 3]
    assert roots.deliver.is_dir()

    files = [roots.deliver / f"{i}.bin" for i in range(3)]
    for path in files:
        path.write_bytes(b"x" * 4)
    events2 = []
    payload2 = clean_workspace(roots, dry_run=False, progress=events2.append,
                               cancel=CancelAfterFirst())
    assert payload2["cancelled"] is True
    assert payload2["deleted"] == 1
    assert sum(1 for path in files if path.is_file()) == 2


def write_fits(path: Path, value: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = "HA"
    hdu.header["EXPTIME"] = 600.0
    hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
    hdu.header["INSTRUME"] = "seestar-s50"
    hdu.writeto(path, overwrite=True)


def test_import_progress_reports_frames(env, tmp_path):
    from deepsky_studio.app.composition import build_container

    roots, _, _ = env
    source = tmp_path / "inbox"
    write_fits(source / "a.fit", value=1)
    write_fits(source / "b.fit", value=2)
    container = build_container(roots.library_db, roots=roots)
    try:
        from deepsky_studio.app.bootstrap import ensure_device

        ensure_device(container, "seestar-s50", Path(container.resources_dir)
                      / "profiles" / "seestar-s50.yaml")
        events = []
        result = container.import_service.import_tree(
            source, device_id="seestar-s50", site_id=1, progress=events.append)
    finally:
        container.db.close()
    assert result.new_frames == 2
    phases = {event.phase for event in events}
    assert phases == {"index"}
    assert {event.total for event in events} == {2}
    assert [event.processed for event in events] == [0, 1, 2, 2]
