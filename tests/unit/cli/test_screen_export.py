"""0.7.0：`deepsky screen export` 输出 screen_input.csv / screen_groups.csv。"""
from __future__ import annotations

import csv
import sqlite3

import numpy as np
import pytest

from deepsky_studio.cli.main import main

fits = pytest.importorskip("astropy.io.fits")

_INPUT_COLUMNS = ["file", "target", "night", "device", "filter", "exposure_s",
                  "gain", "binning", "size_bytes", "group", "group_dir"]
_GROUP_COLUMNS = ["group", "group_dir", "frames", "target", "device", "night",
                  "filter", "exposure_s", "gain", "binning"]


def _write_fits(path, value=1, obj="M42", filt="HA", exp=600.0,
                date="2026-12-19T15:00:00"):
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


def _roots(tmp_path):
    return ["--data-root", str(tmp_path / "data"),
            "--vault-root", str(tmp_path / "vault")]


def _import_two_frames(tmp_path):
    source = tmp_path / "src"
    _write_fits(source / "a.fit", value=1)
    _write_fits(source / "b.fit", value=2)
    code = main([*_roots(tmp_path), "import", "--dir", str(source),
                 "--device", "seestar-s50", "--catalog", "messier",
                 "--tz", "Asia/Shanghai"])
    assert code == 0
    return source


def test_screen_export_matches_library(tmp_path):
    _import_two_frames(tmp_path)
    assert main([*_roots(tmp_path), "screen", "export"]) == 0

    screen_dir = tmp_path / "vault" / "targets" / "screen"
    input_path = screen_dir / "screen_input.csv"
    groups_path = screen_dir / "screen_groups.csv"
    assert input_path.is_file() and groups_path.is_file()

    with open(input_path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert list(rows[0]) == _INPUT_COLUMNS
    assert len(rows) == 2
    group_dir = (tmp_path / "vault" / "targets" / "M42" / "seestar-s50"
                 / "2026-12-19" / "HA_600s_g100_b2")
    for row in rows:
        assert row["target"] == "M42"
        assert row["night"] == "2026-12-19"
        assert row["device"] == "seestar-s50"
        assert row["filter"] == "HA"
        assert row["group"] == "HA_600s_g100_b2"
        assert row["group_dir"] == str(group_dir)
        assert int(row["size_bytes"]) > 0

    with open(groups_path, encoding="utf-8-sig", newline="") as handle:
        groups = list(csv.DictReader(handle))
    assert list(groups[0]) == _GROUP_COLUMNS
    assert len(groups) == 1
    assert groups[0]["group_dir"] == str(group_dir)
    assert groups[0]["frames"] == "2"
    assert groups[0]["exposure_s"] == "600.0"
    assert groups[0]["gain"] == "100.0"
    assert groups[0]["binning"] == "2"


def test_screen_export_skips_deleted_frames_and_supports_out(tmp_path):
    _import_two_frames(tmp_path)
    conn = sqlite3.connect(tmp_path / "data" / "library.db")
    conn.execute("UPDATE frame SET storage_state='DELETED' WHERE id=(SELECT MIN(id) FROM frame)")
    conn.commit()
    conn.close()

    out = tmp_path / "export"
    assert main([*_roots(tmp_path), "screen", "export", "--out", str(out)]) == 0
    with open(out / "screen_input.csv", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    with open(out / "screen_groups.csv", encoding="utf-8-sig", newline="") as handle:
        groups = list(csv.DictReader(handle))
    assert len(groups) == 1 and groups[0]["frames"] == "1"


def test_screen_export_empty_library_writes_headers(tmp_path):
    assert main([*_roots(tmp_path), "screen", "export"]) == 0
    screen_dir = tmp_path / "vault" / "targets" / "screen"
    text = (screen_dir / "screen_input.csv").read_text(encoding="utf-8-sig")
    assert text.strip() == ",".join(_INPUT_COLUMNS)
    groups_text = (screen_dir / "screen_groups.csv").read_text(encoding="utf-8-sig")
    assert groups_text.strip() == ",".join(_GROUP_COLUMNS)
