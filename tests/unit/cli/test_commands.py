"""CLI 接线：plan dry-run、import、channels CSV。"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from deepsky_studio.cli.main import _plan_window, main
from deepsky_studio.domain.model import PlanNight, PlanSlot

fits = pytest.importorskip("astropy.io.fits")


def _write_fits(path, obj="M42", filt="HA", exp=600.0, date="2026-12-19T15:00:00", value=1):
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    hdu.header["OBJECT"] = obj
    hdu.header["FILTER"] = filt
    hdu.header["EXPTIME"] = exp
    hdu.header["DATE-OBS"] = date
    hdu.header["GAIN"] = 100
    hdu.header["BINNING"] = 2
    hdu.header["XPIXSZ"] = 2.9
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path, overwrite=True)


def test_plan_window_month_and_week():
    start, nights, _ = _plan_window(SimpleNamespace(
        month="2026-02", week=None, nights=7))
    assert start.isoformat() == "2026-02-01"
    assert nights == 28

    start, nights, _ = _plan_window(SimpleNamespace(
        month=None, week="2026-12-14", nights=3))
    assert start.isoformat() == "2026-12-14"
    assert nights == 3


class _FakeDB:
    def close(self):
        pass


class _FakePlanning:
    def __init__(self):
        self.calls = []
        start = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        end = datetime(2026, 12, 14, 13, 0, tzinfo=timezone.utc)
        self.week = [PlanNight(
            device_profile_id="dev", night_date="2026-12-14", version=1,
            night_window_start=start, night_window_end=end,
            slots=[PlanSlot(target_id=1, start_utc=start, end_utc=end,
                            planned_exposure_min=60.0, remaining_before_min=60.0,
                            max_alt_deg=70.0, filter="HA", designation="M42")],
        )]

    def generate_week(self, **kwargs):
        self.calls.append(kwargs)
        return self.week


class _FakeContainer:
    def __init__(self):
        self.planning_service = _FakePlanning()
        self.db = _FakeDB()


def test_plan_cli_defaults_to_dry_run(tmp_path, monkeypatch, capsys):
    fake = _FakeContainer()
    monkeypatch.setattr("deepsky_studio.cli.main._build_container",
                        lambda args: (SimpleNamespace(root=tmp_path), fake))
    monkeypatch.setattr("deepsky_studio.cli.main._seed", lambda container, args: 1)

    code = main(["plan", "--week", "2026-12-14", "--device", "dev"])

    assert code == 0
    assert fake.planning_service.calls[0]["persist"] is False
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "M42" in out and "HA" in out


def test_import_and_channels_cli_end_to_end(tmp_path):
    src = tmp_path / "src"
    _write_fits(src / "a.fit", value=1)
    _write_fits(src / "sub" / "b.fit", value=2)
    verdict = tmp_path / "verdict.csv"
    verdict.write_text("FileName,Approved\na.fit,1\nb.fit,0\n", encoding="utf-8")
    data = tmp_path / "data"

    code = main([
        "import", "--data-root", str(data), "--dir", str(src),
        "--device", "seestar-s50", "--catalog", "messier",
        "--verdict", str(verdict), "--tz", "Asia/Shanghai",
    ])
    assert code == 0

    csv_path = tmp_path / "channels.csv"
    code = main(["channels", "--data-root", str(data), "--csv", str(csv_path)])
    assert code == 0
    text = csv_path.read_text(encoding="utf-8-sig")
    assert "M42" in text and "HA" in text

    import sqlite3
    conn = sqlite3.connect(data / "library.db")
    conn.row_factory = sqlite3.Row
    frame = conn.execute("SELECT * FROM frame ORDER BY id LIMIT 1").fetchone()
    session = conn.execute("SELECT * FROM session").fetchone()
    assert frame["target_id"] is not None
    assert session["night_date"] == "2026-12-19"
    assert session["accepted_frames"] == 1 and session["rejected_frames"] == 1
