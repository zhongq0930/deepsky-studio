"""第四期 CLI：导入自动匹配 slot、writeback、reshoot、artifact。"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

from deepsky_studio.app.composition import build_container
from deepsky_studio.cli.main import main
from deepsky_studio.domain.model import DeviceProfile, PlanNight, PlanSlot, Target

fits = pytest.importorskip("astropy.io.fits")


def write_fits(path, obj="M42", filt="HA", exp=600.0, date="2026-12-19T15:00:00", value=1):
    import numpy as np

    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = obj
    hdu.header["FILTER"] = filt
    hdu.header["EXPTIME"] = exp
    hdu.header["DATE-OBS"] = date
    hdu.header["GAIN"] = 100
    hdu.header["BINNING"] = 2
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path, overwrite=True)


def seed_plan(db_path, planned_min=60.0, ideal_h=2.0):
    container = build_container(db_path)
    try:
        container.catalog_repo.upsert("messier", "Messier")
        container.device_repo.upsert(DeviceProfile(
            id="seestar-s50", display_name="Seestar S50", mount_type="ALTAZ",
            sensor_type="OSC", focal_length_mm=250.0, aperture_mm=50.0,
            pixel_size_um=2.9, res_x=1080, res_y=1920, site_id=None,
        ))
        target_id = container.target_repo.upsert(Target(
            id=None, catalog_id="messier", source="MESSIER", designation="M42",
            ra_deg=83.8, dec_deg=-5.4,
        ))
        container.target_repo.set_ideal(target_id, ideal_h, "USER")
        container.channel_repo.upsert(target_id, "HA", ideal_h=ideal_h, ideal_source="USER")
        start = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)
        night_id = container.plan_repo.save_night(PlanNight(
            device_profile_id="seestar-s50", night_date="2026-12-19", version=1,
            night_window_start=start, night_window_end=start.replace(hour=18),
            slots=[PlanSlot(
                target_id=target_id, start_utc=start, end_utc=start.replace(hour=15),
                planned_exposure_min=planned_min, remaining_before_min=planned_min,
                max_alt_deg=60.0, filter="HA",
            )],
        ))
        slot_id = container.plan_repo.slots_for_night(night_id)[0]["id"]
        return target_id, slot_id
    finally:
        container.db.close()


def test_import_auto_matches_plan_slot(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    _, slot_id = seed_plan(data / "library.db")

    source = tmp_path / "src"
    for index in range(6):
        write_fits(source / f"f{index}.fit", value=index + 1)

    code = main(["import", "--data-root", str(data), "--dir", str(source),
                 "--device", "seestar-s50", "--tz", "Asia/Shanghai"])
    assert code == 0
    capsys.readouterr()

    conn = sqlite3.connect(data / "library.db")
    conn.row_factory = sqlite3.Row
    session = conn.execute("SELECT * FROM session ORDER BY id LIMIT 1").fetchone()
    slot = conn.execute("SELECT * FROM plan_slot WHERE id=?", (slot_id,)).fetchone()
    conn.close()
    assert session["plan_slot_id"] == slot_id
    assert slot["status"] == "DONE"


def test_writeback_and_reshoot_cli(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    target_id, _ = seed_plan(data / "library.db", ideal_h=2.0)

    assert main(["writeback", "--data-root", str(data), "--device", "seestar-s50"]) == 0
    out = capsys.readouterr().out
    assert "MISSED 1" in out

    assert main(["reshoot", "--data-root", str(data), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rows"][0]["target_id"] == target_id
    assert payload["rows"][0]["gap_minutes"] == pytest.approx(120.0)

    assert main(["reshoot", "--data-root", str(data), "--apply"]) == 0
    assert "已标记需补拍" in capsys.readouterr().out


def test_artifact_cli_register_accept_reject(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    target_id, _ = seed_plan(data / "library.db")

    assert main(["artifact", "register", "--data-root", str(data),
                 "--target", str(target_id), "--kind", "FINAL",
                 "--file", "/tmp/final.tif", "--json"]) == 0
    registered = json.loads(capsys.readouterr().out)
    artifact_id = registered["artifact_id"]

    assert main(["artifact", "accept", "--data-root", str(data),
                 "--id", str(artifact_id), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["decision"] == "ACCEPTED"

    assert main(["artifact", "list", "--data-root", str(data), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["artifacts"]
    assert len(rows) == 1 and rows[0]["is_current"] == 1

    assert main(["artifact", "reject", "--data-root", str(data),
                 "--id", str(artifact_id), "--reason", "拖尾",
                 "--deficit-min", "30", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["decision"] == "REJECTED" and payload["trigger_reshoot"] is True
