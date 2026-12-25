"""0.6.0 `deepsky site export/ingest` CLI 契约与幂等性。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from deepsky_studio.cli.main import main


def _write_frames(root: Path, count: int = 4) -> None:
    fits = pytest.importorskip("astropy.io.fits")
    root.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        hdu = fits.PrimaryHDU(data=np.full((8, 8), index, dtype=np.int16))
        header = hdu.header
        header["OBJECT"] = "M42"
        header["FILTER"] = "HA"
        header["EXPTIME"] = 600.0
        header["DATE-OBS"] = f"2026-12-19T15:{index:02d}:00"
        header["GAIN"] = 100
        hdu.writeto(root / f"f{index}.fit", overwrite=True)


def _screening_csv(tmp_path: Path) -> Path:
    path = tmp_path / "screen.csv"
    path.write_text("文件,判定,原因\n"
                    "f0.fit,通过,\n"
                    "f1.fit,判废,拖尾\n"
                    "f2.fit,保留,\n"
                    "f3.fit,1,\n", encoding="utf-8-sig")
    return path


def _import(tmp_path: Path) -> Path:
    data_root = tmp_path / "data"
    frames = tmp_path / "frames"
    _write_frames(frames)
    assert main(["import", "--data-root", str(data_root), "--dir", str(frames)]) == 0
    return data_root


def test_site_ingest_is_idempotent_and_reexports(tmp_path, capsys):
    data_root = _import(tmp_path)
    csv_path = _screening_csv(tmp_path)
    out = tmp_path / "site"

    def run():
        capsys.readouterr()
        code = main(["site", "ingest", "--data-root", str(data_root),
                     "--screening", str(csv_path), "--out", str(out), "--json"])
        assert code == 0
        return json.loads(capsys.readouterr().out)

    first = run()
    assert first["ingest"]["matched"] == 4
    assert first["ingest"]["accepted"] == 3
    assert first["ingest"]["rejected"] == 1
    assert (out / "data.json").is_file()

    payload = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert payload["overview"]["accepted"] == 3
    assert payload["overview"]["rejected"] == 1
    assert payload["overview"]["unscreened"] == 0
    assert payload["screening"]["pending_frames"] == 0
    assert payload["sessions"][0]["screened"] is True

    second = run()
    assert second["ingest"]["accepted"] == first["ingest"]["accepted"]
    assert second["ingest"]["rejected"] == first["ingest"]["rejected"]
    again = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert again["overview"] == payload["overview"]
    assert again["sessions"] == payload["sessions"]


def test_site_export_defaults_to_relative_paths(tmp_path, capsys):
    data_root = _import(tmp_path)
    capsys.readouterr()
    out = tmp_path / "site"
    code = main(["site", "export", "--data-root", str(data_root),
                 "--out", str(out), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["action"] == "export"
    assert "data.json" in payload["export"]["files"]
    assert payload["export"]["overview"]["frames"] == 4

    text = (out / "data.json").read_text(encoding="utf-8")
    assert str(data_root) not in text
    data = json.loads(text)
    assert data["privacy"]["include_paths"] is False
    source = data["sessions"][0]["source"]
    assert source is None or source.startswith("targets/")


def test_site_export_include_paths_is_opt_in(tmp_path, capsys):
    data_root = _import(tmp_path)
    out = tmp_path / "site"
    assert main(["site", "export", "--data-root", str(data_root),
                 "--out", str(out), "--include-paths", "--json"]) == 0
    capsys.readouterr()
    data = json.loads((out / "data.json").read_text(encoding="utf-8"))
    assert data["privacy"]["include_paths"] is True
    assert data["sessions"][0]["source_abs"]


def test_site_ingest_missing_csv_returns_error(tmp_path, capsys):
    data_root = _import(tmp_path)
    code = main(["site", "ingest", "--data-root", str(data_root),
                 "--screening", str(tmp_path / "missing.csv"),
                 "--out", str(tmp_path / "site")])
    assert code == 1
    assert "站点任务失败" in capsys.readouterr().err
