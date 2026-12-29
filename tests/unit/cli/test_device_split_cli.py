"""0.7.2 CLI 回归：逐帧识别机身，S50 / S50 Pro / S30 Pro 不再被并成同一台。

使用 2026-12-29 三台真机的 FITS 主头字段（CREATOR/TELESCOP/INSTRUME/FOCALLEN/GAIN），
像素数据用 4×4 小图并给不同值，避免同哈希去重。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest

from deepsky_studio.cli.main import main

fits = pytest.importorskip("astropy.io.fits")


def write_seestar(path: Path, *, creator: str, telescope: str, focal: float,
                  gain: int, instrume: str | None, value: int,
                  obj: str = "M 31", exp: float = 30.0,
                  date: str = "2026-10-05T19:03:34.29") -> None:
    hdu = fits.PrimaryHDU(data=np.full((4, 4), value, dtype=np.int16))
    header = hdu.header
    header["OBJECT"] = obj
    header["FILTER"] = "IRCUT"
    header["EXPTIME"] = exp
    header["DATE-OBS"] = date
    header["CREATOR"] = creator
    header["TELESCOP"] = telescope
    header["FOCALLEN"] = focal
    header["GAIN"] = gain
    header["XPIXSZ"] = 2.9
    header["BAYERPAT"] = "GRBG"
    if instrume:
        header["INSTRUME"] = instrume
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path, overwrite=True)


def write_three_machines(root: Path) -> None:
    write_seestar(root / "s50.fit", creator="ZWO Seestar S50",
                  telescope="S50_6f05cb36", instrume="Seestar S50",
                  focal=250.0, gain=80, value=1)
    write_seestar(root / "s50p.fit", creator="ZWO Seestar S50 Pro",
                  telescope="S50 Pro_698546af", instrume=None,
                  focal=260.0, gain=200, value=2, exp=20.0,
                  date="2026-11-01T11:37:43.52")
    write_seestar(root / "s30p.fit", creator="ZWO Seestar S30 Pro",
                  telescope="S30 Pro_2b592aed", instrume=None,
                  focal=160.0, gain=200, value=3, exp=10.0, obj="NGC 1499",
                  date="2026-11-13T17:00:25.84")


def sessions(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(row) for row in conn.execute(
        "SELECT id, device_profile_id, total_frames FROM session ORDER BY id")]
    conn.close()
    return rows


def frame_sessions(db_path: Path) -> dict[str, str]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT f.file_path, s.device_profile_id FROM frame f "
        "JOIN session s ON s.id=f.session_id").fetchall()
    conn.close()
    return {Path(row["file_path"]).name: row["device_profile_id"] for row in rows}


def test_import_auto_splits_three_machines_into_three_sessions(tmp_path, capsys):
    source = tmp_path / "src"
    write_three_machines(source)
    data = tmp_path / "data"

    assert main(["import", "--data-root", str(data), "--dir", str(source),
                 "--tz", "Asia/Shanghai"]) == 0
    out = capsys.readouterr().out
    assert "seestar-s50p" in out and "seestar-s30p" in out

    devices = {row["device_profile_id"] for row in sessions(data / "library.db")}
    assert devices == {"seestar-s50", "seestar-s50p", "seestar-s30p"}
    assert frame_sessions(data / "library.db") == {
        "s50.fit": "seestar-s50",
        "s50p.fit": "seestar-s50p",
        "s30p.fit": "seestar-s30p",
    }


def test_reimport_auto_rehomes_old_merged_sessions(tmp_path, capsys):
    """0.7.1 旧库：按 --device seestar-s50 入库把三机并成一台；重导入应逐帧纠偏。"""
    source = tmp_path / "src"
    write_three_machines(source)
    data = tmp_path / "data"

    assert main(["import", "--data-root", str(data), "--dir", str(source),
                 "--device", "seestar-s50", "--tz", "Asia/Shanghai"]) == 0
    capsys.readouterr()
    assert {row["device_profile_id"] for row in sessions(data / "library.db")} == {
        "seestar-s50"}

    assert main(["import", "--data-root", str(data), "--dir", str(source),
                 "--tz", "Asia/Shanghai"]) == 0
    out = capsys.readouterr().out
    assert "纠正旧索引: 2 帧" in out

    assert frame_sessions(data / "library.db") == {
        "s50.fit": "seestar-s50",
        "s50p.fit": "seestar-s50p",
        "s30p.fit": "seestar-s30p",
    }
    # 纠偏后旧空 session 被清掉，只剩各机身自己的 session
    rows = sessions(data / "library.db")
    assert sorted(row["device_profile_id"] for row in rows) == [
        "seestar-s30p", "seestar-s50", "seestar-s50p"]
    assert sum(row["total_frames"] for row in rows) == 3


def test_import_auto_skips_unknown_seestar_model(tmp_path, capsys):
    source = tmp_path / "src"
    write_seestar(source / "s70.fit", creator="ZWO Seestar S70",
                  telescope="S70_abc12345", instrume=None, focal=400.0,
                  gain=200, value=9)
    data = tmp_path / "data"

    assert main(["import", "--data-root", str(data), "--dir", str(source),
                 "--tz", "Asia/Shanghai"]) == 1
    captured = capsys.readouterr()
    assert "无法识别机身" in captured.err
    assert sessions(data / "library.db") == []


def test_organize_index_only_also_splits_by_device(tmp_path, capsys):
    """--in-place/--index-only 过去写死 seestar-s50，必须同样逐帧识别。"""
    source = tmp_path / "src"
    write_three_machines(source)
    data = tmp_path / "data"

    assert main(["organize", "--data-root", str(data), "--dir", str(source),
                 "--index-only", "--yes"]) == 0
    capsys.readouterr()
    assert {row["device_profile_id"] for row in sessions(data / "library.db")} == {
        "seestar-s50", "seestar-s50p", "seestar-s30p"}


def test_organize_plan_puts_three_machines_in_separate_device_dirs(tmp_path, capsys):
    source = tmp_path / "src"
    write_three_machines(source)
    data = tmp_path / "data"

    assert main(["organize", "--data-root", str(data), "--dir", str(source)]) == 0
    out = capsys.readouterr().out
    assert "/targets/M31/seestar-s50/" in out
    assert "/targets/M31/seestar-s50p/" in out
    assert "/targets/NGC1499/seestar-s30p/" in out

    assert main(["organize", "--data-root", str(data), "--dir", str(source),
                 "--yes"]) == 0
    capsys.readouterr()
    assert (data / "targets" / "M31" / "seestar-s50p").is_dir()
    assert (data / "targets" / "NGC1499" / "seestar-s30p").is_dir()
