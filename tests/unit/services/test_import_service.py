"""导入服务：递归扫描、target×夜×机身×滤镜×曝光分组、目标归一与外部筛片结论。"""
from __future__ import annotations

from pathlib import Path

import pytest

from deepsky_studio.adapters.imaging.frame_reader import FrameData
from deepsky_studio.data import Database
from deepsky_studio.data.repositories import (
    CatalogRepo,
    ChannelRepo,
    FrameRepo,
    SessionRepo,
    TargetRepo,
)
from deepsky_studio.domain.model import Target
from deepsky_studio.services.import_service import ImportService


class ScriptedReader:
    def __init__(self, specs: dict[str, dict]):
        self._specs = specs

    def read(self, path):
        name = Path(path).name
        spec = self._specs[name]
        return FrameData(
            path=str(path), data=None, width=100, height=100, bit_depth=16,
            content_hash=spec.get("hash", f"hash-{name}"),
            exposure_s=spec.get("exposure", 600.0),
            date_obs=spec.get("date_obs", "2026-12-19T15:00:00Z"),
            object_name=spec.get("object", "M42"),
            filter=spec.get("filter", "HA"),
            gain=spec.get("gain", 100.0), binning=spec.get("binning", 2),
            pixel_size_um=2.9, frame_type=spec.get("frame_type", "LIGHT"),
        )


class FakeReader(ScriptedReader):
    def __init__(self):
        super().__init__({})

    def read(self, path):
        name = Path(path).stem
        return FrameData(
            path=str(path), data=None, width=100, height=100, bit_depth=16,
            content_hash=f"hash-{name}", exposure_s=600.0,
            date_obs="2026-10-13T12:00:00", object_name="M42",
            filter="HA", gain=100.0, binning=2, pixel_size_um=2.9,
        )


@pytest.fixture()
def db():
    database = Database(":memory:")
    database.migrate()
    _seed_device(database)
    yield database
    database.close()


def _seed_device(db):
    with db.transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO device_profile(id, display_name) VALUES (?,?)",
                     ("seestar-s50", "S50"))


def _seed_catalog(db, rows):
    CatalogRepo(db).upsert("messier", "Messier")
    repo = TargetRepo(db)
    for designation, ra, dec in rows:
        repo.upsert(Target(
            id=None, catalog_id="messier", source="MESSIER",
            designation=designation, ra_deg=ra, dec_deg=dec,
            ideal_integration_h=4.0,
        ))


def _service(db, reader):
    return ImportService(
        reader, SessionRepo(db), FrameRepo(db), TargetRepo(db),
        channel_repo=ChannelRepo(db), catalog_repo=CatalogRepo(db),
        timezone="Asia/Shanghai",
    )


def _write(root: Path, *names: str) -> None:
    for name in names:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")


def _frames(db):
    return [dict(r) for r in db.conn.execute("SELECT * FROM frame ORDER BY id")]


def test_import_persists_channel_fields_and_registers_channel(db, tmp_path):
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    tid = TargetRepo(db).find_by_normalized_designation("M42").id
    _write(tmp_path, "a.fit", "b.fit")

    service = _service(db, FakeReader())
    session_id, n_new, n_dup = service.import_session(tmp_path, device_id="seestar-s50")

    assert (n_new, n_dup) == (2, 0)
    frames = FrameRepo(db).list_by_session(session_id)
    assert all(f["filter"] == "HA" and f["gain"] == 100.0 and f["binning"] == 2
               for f in frames)
    assert all(f["qc_status"] == "ACCEPTED" for f in frames)
    assert all(f["target_id"] == tid for f in frames)
    assert [c["channel"] for c in ChannelRepo(db).list(tid)] == ["HA"]
    assert TargetRepo(db).get(tid).accumulated_effective_h == pytest.approx(1200.0 / 3600.0)


def test_recursive_scan_groups_by_target_night_device_filter_exposure(db, tmp_path):
    _seed_catalog(db, [("M 16", 270.9, -13.8), ("IC 1318B", 306.0, 40.0)])
    _write(
        tmp_path,
        "sub1/a.fit", "sub1/b.fit", "sub1/c.fit", "sub2/d.fit", "sub2/e.fit",
    )
    reader = ScriptedReader({
        "a.fit": {"object": "M 16", "filter": "HA", "exposure": 600},
        "b.fit": {"object": "M16", "filter": "HA", "exposure": 600},
        "c.fit": {"object": "M16_1", "filter": "OIII", "exposure": 600},
        "d.fit": {"object": "IC 1318B", "filter": "LP", "exposure": 600},
        "e.fit": {"object": "M16", "filter": "HA", "exposure": 300},
    })

    result = _service(db, reader).import_tree(
        tmp_path, device_id="seestar-s50", recursive=True)

    assert result.scanned_frames == 5
    assert result.created_sessions == 4

    frames = {Path(f["file_path"]).name: f for f in _frames(db)}
    m16 = TargetRepo(db).find_by_normalized_designation("M16")
    ic = TargetRepo(db).find_by_normalized_designation("IC1318B")
    assert frames["a.fit"]["target_id"] == m16.id
    assert frames["b.fit"]["target_id"] == m16.id
    assert frames["c.fit"]["target_id"] == m16.id
    assert frames["c.fit"]["panel"] == "1"
    assert frames["a.fit"]["panel"] is None
    assert frames["d.fit"]["target_id"] == ic.id
    assert frames["d.fit"]["panel"] is None
    assert all(f["target_id"] is not None for f in frames.values())

    sessions = SessionRepo(db).list()
    assert len(sessions) == 4
    assert {s["night_date"] for s in sessions} == {"2026-12-19"}
    assert {s["filter"] for s in sessions} == {"HA", "OIII", "LP"}
    assert sorted(round(s["sub_exposure_s"], 1) for s in sessions) == [300.0, 600.0, 600.0, 600.0]


def test_external_verdict_only_rejects_marked_frames(db, tmp_path):
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    _write(tmp_path, "a.fit", "b.fit", "c.fit")
    verdict = tmp_path / "pi.csv"
    verdict.write_text(
        "FileName,Approved\n"
        "a.fit,1\n"
        "b.fit,0\n"
        "c.fit,1\n",
        encoding="utf-8",
    )
    reader = ScriptedReader({
        "a.fit": {"object": "M42"}, "b.fit": {"object": "M42"},
        "c.fit": {"object": "M42"},
    })

    result = _service(db, reader).import_tree(
        tmp_path, device_id="seestar-s50", verdict_path=verdict)

    statuses = {Path(f["file_path"]).name: f["qc_status"] for f in _frames(db)}
    assert result.rejected_frames == 1
    assert statuses == {
        "a.fit": "ACCEPTED", "b.fit": "EXTERNAL_REJECTED", "c.fit": "ACCEPTED",
    }
    session = SessionRepo(db).list()[0]
    assert (session["total_frames"], session["accepted_frames"],
            session["rejected_frames"]) == (3, 2, 1)
    assert session["effective_exposure_h"] == pytest.approx(1200.0 / 3600.0)
    assert "PI SubframeSelector" in session["notes"]
    assert TargetRepo(db).get(session["target_id"]).accumulated_effective_h == pytest.approx(1200.0 / 3600.0)


def test_no_verdict_counts_all_and_marks_unreviewed(db, tmp_path):
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    _write(tmp_path, "a.fit", "b.fit")
    reader = ScriptedReader({"a.fit": {"object": "M42"}, "b.fit": {"object": "M42"}})

    result = _service(db, reader).import_tree(tmp_path, device_id="seestar-s50")

    assert result.unreviewed is True
    assert result.rejected_frames == 0
    assert all(f["qc_status"] == "ACCEPTED" for f in _frames(db))
    session = SessionRepo(db).list()[0]
    assert "未筛" in session["notes"]
    assert session["effective_exposure_h"] == pytest.approx(1200.0 / 3600.0)


def test_reimport_with_verdict_updates_existing_frames(db, tmp_path):
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    _write(tmp_path, "a.fit", "b.fit")
    reader = ScriptedReader({"a.fit": {"object": "M42"}, "b.fit": {"object": "M42"}})
    service = _service(db, reader)

    first = service.import_tree(tmp_path, device_id="seestar-s50")
    assert first.new_frames == 2

    verdict = tmp_path / "pi.csv"
    verdict.write_text("FileName,Approved\na.fit,1\nb.fit,0\n", encoding="utf-8")
    second = service.import_tree(tmp_path, device_id="seestar-s50", verdict_path=verdict)

    assert second.new_frames == 0
    assert second.duplicate_frames == 2
    statuses = {Path(f["file_path"]).name: f["qc_status"] for f in _frames(db)}
    assert statuses["b.fit"] == "EXTERNAL_REJECTED"
    session = SessionRepo(db).list()[0]
    assert (session["accepted_frames"], session["rejected_frames"]) == (1, 1)
    assert session["effective_exposure_h"] == pytest.approx(600.0 / 3600.0)


def test_unknown_target_created_as_custom_not_inbox(db, tmp_path):
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    _write(tmp_path, "nova.fit")
    reader = ScriptedReader({"nova.fit": {"object": "IC 1396"}})

    _service(db, reader).import_tree(tmp_path, device_id="seestar-s50")

    frame = _frames(db)[0]
    assert frame["target_id"] is not None
    target = TargetRepo(db).get(frame["target_id"])
    assert target.designation == "IC 1396"
    assert target.source == "CUSTOM"
    assert target.catalog_id == "custom"


def test_stack_frames_do_not_count_as_single_lights(db, tmp_path):
    """0.7.1 回归：叠加成品按 role='STACK' 入库，不冒充单帧。"""
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    _write(tmp_path, "light.fit", "stack.fit")
    reader = ScriptedReader({
        "light.fit": {"object": "M42", "frame_type": "LIGHT"},
        "stack.fit": {"object": "M42", "frame_type": "STACK"},
    })

    result = _service(db, reader).import_tree(tmp_path, device_id="seestar-s50")

    roles = {Path(f["file_path"]).name: f["role"] for f in _frames(db)}
    assert roles == {"light.fit": "LIGHT", "stack.fit": "STACK"}
    assert (result.new_frames, result.stack_frames,
            result.accepted_frames) == (2, 1, 1)
    session = SessionRepo(db).list()[0]
    assert (session["total_frames"], session["accepted_frames"]) == (1, 1)
    assert session["effective_exposure_h"] == pytest.approx(600.0 / 3600.0)
    assert [Path(r["file_path"]).name for r in FrameRepo(db).screening_rows()] == ["light.fit"]


def test_reindex_corrects_legacy_light_role_for_stacked_name(db, tmp_path):
    """0.7.0 遗留：叠加件曾按 LIGHT 入库；重导入按文件名证据纠正为 STACK（不读像素）。"""
    _seed_catalog(db, [("M42", 83.8, -5.4)])
    _write(tmp_path, "Stacked_M42_600.0s.fit")
    reader = ScriptedReader({"Stacked_M42_600.0s.fit": {"object": "M42"}})
    service = _service(db, reader)

    service.import_tree(tmp_path, device_id="seestar-s50")
    assert _frames(db)[0]["role"] == "LIGHT"

    service.import_tree(tmp_path, device_id="seestar-s50")
    assert _frames(db)[0]["role"] == "STACK"
    session = SessionRepo(db).list()[0]
    assert session["total_frames"] == 0 and session["effective_exposure_h"] == 0
