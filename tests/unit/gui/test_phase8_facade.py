"""第八期：GuiFacade 主链路（整理 → 筛片 → 回填 → 进度 → 计划）。"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from deepsky_studio.app.composition import build_container
from deepsky_studio.app.paths import DataRoots
from deepsky_studio.gui import GuiFacade, SetupSpec


def write_fits(path: Path, value: int, filt: str = "HA") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = "M42"
    hdu.header["FILTER"] = filt
    hdu.header["EXPTIME"] = 600.0
    hdu.header["DATE-OBS"] = "2026-12-19T15:00:00"
    hdu.header["GAIN"] = 100
    hdu.header["BINNING"] = 2
    hdu.writeto(path, overwrite=True)


@pytest.fixture()
def env(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    container = build_container(roots.library_db, roots=roots)
    facade = GuiFacade(container)
    facade.setup(SetupSpec(catalogs=("messier",)))
    source = tmp_path / "source"
    write_fits(source / "a.fit", 1)
    write_fits(source / "b.fit", 2)
    yield facade, roots, source
    facade.close()


def test_main_chain_organize_screen_backfill_progress(env):
    facade, roots, source = env

    preview = facade.organize_preview(str(source), "seestar-s50")
    assert preview["counts"]["move"] == 2
    assert preview["groups"][0]["target"] == "M42"
    assert preview["groups"][0]["device"] == "seestar-s50"

    applied = facade.organize_apply(str(source), "seestar-s50", index=True)
    assert applied["moved"] == 2 and not applied["errors"]
    assert applied["index"]["new"] == 2
    session_dirs = list((roots.targets / "M42" / "seestar-s50").iterdir())
    assert session_dirs and all(p.is_dir() for p in session_dirs)

    exported = facade.screen_export()
    assert exported["rows"] == 2 and Path(exported["path"]).is_file()
    with open(exported["path"], encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    assert set(rows[0]) >= {"file", "target", "night", "device", "filter", "exposure_s"}
    assert {row["target"] for row in rows} == {"M42"}

    report = roots.screen / "external.csv"
    report.write_text("File,Status\na.fit,0\nb.fit,1\n", encoding="utf-8")
    backfilled = facade.screen_backfill(str(report), delete_rejected=False)
    assert backfilled["matched"] == 2 and backfilled["accepted"] == 1
    assert backfilled["rejected"] == 1 and backfilled["deleted"] == 0

    statuses = {row["file_path"]: row["qc_status"]
                for row in facade._container.frame_repo.all_frames()}
    assert statuses[str(next((roots.targets / "M42" / "seestar-s50").rglob("a.fit")))] == \
        "EXTERNAL_REJECTED"
    assert statuses[str(next((roots.targets / "M42" / "seestar-s50").rglob("b.fit")))] == \
        "ACCEPTED"

    channels = {row["target"]: row for row in facade.channel_rows()}
    assert channels["M42"]["accumulated_h"] == pytest.approx(600.0 / 3600.0, abs=0.01)
    summary = facade.channel_summary()
    assert summary["channels"] >= 1 and summary["accumulated_h"] > 0


def test_screen_delete_rejected_requires_confirm(env):
    facade, roots, source = env
    facade.organize_apply(str(source), "seestar-s50", index=True)
    report = roots.screen / "external.csv"
    report.write_text("File,Status\na.fit,0\nb.fit,1\n", encoding="utf-8")

    preview = facade.screen_backfill(str(report), delete_rejected=True, confirm=False)
    rejected_file = next((roots.targets / "M42" / "seestar-s50").rglob("a.fit"))
    assert rejected_file.is_file()
    assert str(rejected_file) in preview["planned_deletes"]
    assert preview["deleted"] == 0

    done = facade.screen_backfill(str(report), delete_rejected=True, confirm=True)
    assert done["deleted"] == 1
    assert not rejected_file.exists()
    deleted = [row for row in facade._container.frame_repo.all_frames()
               if row["storage_state"] == "DELETED"]
    assert len(deleted) == 1


def test_organize_undo_restores_source(env):
    facade, roots, source = env
    result = facade.organize_apply(str(source), "seestar-s50", index=False)
    assert result["moved"] == 2
    assert not any(source.rglob("*.fit"))

    undone = facade.organize_undo()
    assert undone["restored"] == 2
    assert sorted(p.name for p in source.glob("*.fit")) == ["a.fit", "b.fit"]


def test_plan_generate_apply_export(env, tmp_path):
    facade, roots, source = env
    facade.organize_apply(str(source), "seestar-s50", index=True)

    preview = facade.generate_plan("seestar-s50", "2026-12-21", nights=1,
                                   catalog_ids=["messier"], persist=False)
    assert preview["mode"].startswith("DRY-RUN")
    assert preview["nights"] == 1

    applied = facade.generate_plan("seestar-s50", "2026-12-21", nights=1,
                                   catalog_ids=["messier"], persist=True)
    assert applied["mode"] == "已写入数据库"
    exported = facade.export_plan("seestar-s50", tmp_path / "out",
                                  ("csv", "json", "png"))
    assert Path(exported["csv"]).is_file()
    assert Path(exported["json"]).is_file()
    assert Path(exported["png"]).is_file()


def test_index_matches_planned_slot(env):
    from datetime import datetime, timezone

    from deepsky_studio.domain.model import PlanNight, PlanSlot

    facade, roots, source = env
    container = facade._container
    target = container.target_repo.find_by_normalized_designation("M42")
    assert target is not None
    night = PlanNight(
        device_profile_id="seestar-s50", night_date="2026-12-19", version=1,
        night_window_start=datetime(2026, 12, 19, 10, tzinfo=timezone.utc),
        night_window_end=datetime(2026, 12, 19, 20, tzinfo=timezone.utc),
        slots=[PlanSlot(
            target_id=target.id,
            start_utc=datetime(2026, 12, 19, 15, tzinfo=timezone.utc),
            end_utc=datetime(2026, 12, 19, 16, tzinfo=timezone.utc),
            planned_exposure_min=10.0, remaining_before_min=60.0,
            max_alt_deg=60.0, filter="HA")],
    )
    container.plan_repo.save_night(night)

    result = facade.index_material(str(source), "seestar-s50")

    assert result["matched_slots"] >= 1
    slots = container.plan_repo.load_active("seestar-s50")[0].slots
    assert slots[0].status == "DONE"      # 2×600s = 20min ≥ 10min×0.95
