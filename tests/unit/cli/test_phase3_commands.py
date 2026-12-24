"""第三期 CLI：organize / group / pi / mosaic 接线。"""
from __future__ import annotations

import pytest

from deepsky_studio.cli.main import main

fits = pytest.importorskip("astropy.io.fits")


def write_fits(path, obj="M42", filt="HA", exp=600.0, date="2026-12-19T15:00:00",
               value=1, shape=(4, 4)):
    import numpy as np

    hdu = fits.PrimaryHDU(data=np.full(shape, value, dtype=np.int16))
    hdu.header["OBJECT"] = obj
    hdu.header["FILTER"] = filt
    hdu.header["EXPTIME"] = exp
    hdu.header["DATE-OBS"] = date
    hdu.header["GAIN"] = 100
    hdu.header["BINNING"] = 2
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path, overwrite=True)


def test_organize_dry_run_apply_and_undo(tmp_path, capsys):
    source = tmp_path / "src"
    write_fits(source / "a.fit")
    data = tmp_path / "data"

    assert main(["organize", "--data-root", str(data), "--dir", str(source),
                 "--device", "seestar-s50"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out
    assert (source / "a.fit").is_file()

    assert main(["organize", "--data-root", str(data), "--dir", str(source),
                 "--device", "seestar-s50", "--yes"]) == 0
    destination = (data / "targets" / "M42" / "seestar-s50" / "2026-12-19"
                   / "HA_600s_g100_b2" / "a.fit")
    assert destination.is_file()
    assert not (source / "a.fit").exists()

    journals = list((data / "logs").glob("organize-*.jsonl"))
    assert len(journals) == 1
    assert main(["organize", "--data-root", str(data), "--dir", str(source),
                 "--undo", str(journals[0])]) == 0
    assert (source / "a.fit").is_file()


def test_group_and_pi_dry_run(tmp_path, capsys):
    source = tmp_path / "src"
    write_fits(source / "a.fit", value=1)
    write_fits(source / "b.fit", value=2)
    data = tmp_path / "data"

    assert main(["organize", "--data-root", str(data), "--dir", str(source),
                 "--device", "seestar-s50", "--yes"]) == 0
    capsys.readouterr()

    assert main(["group", "--data-root", str(data), "--dir", str(data / "targets"),
                 "--device", "seestar-s50"]) == 0
    out = capsys.readouterr().out
    assert "已落盘" in out

    group_dir = data / "deliver" / "grouped" / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    assert (group_dir / "manifest.json").is_file()
    assert (group_dir / "approved" / "a.fit").is_file()
    assert (group_dir / "screen.log").is_file()

    assert main(["pi", "--data-root", str(data), "--device", "seestar-s50"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "PixInsight" in out


def test_mosaic_manifest_and_check(tmp_path, capsys):
    source = tmp_path / "mosaic"
    write_fits(source / "p1.fit", obj="M42_1", value=1)
    write_fits(source / "p2.fit", obj="M42_2", value=2)
    data = tmp_path / "data"

    assert main(["mosaic", "panels", "--data-root", str(data), "--dir", str(source)]) == 0
    assert "面板 2 个" in capsys.readouterr().out

    assert main(["mosaic", "manifest", "--data-root", str(data), "--dir", str(source)]) == 0
    assert (data / "deliver" / "mosaic" / "M42" / "manifest.json").is_file()

    assert main(["mosaic", "check", "--data-root", str(data), "--dir", str(source)]) == 0
    assert "check: OK" in capsys.readouterr().out

    assert main(["mosaic", "solve", "--data-root", str(data), "--dir", str(source)]) == 0
    assert "未执行任何求解" in capsys.readouterr().out

    broken = tmp_path / "broken"
    write_fits(broken / "p1.fit", obj="M42_1", value=1)
    write_fits(broken / "p3.fit", obj="M42_3", value=2)
    assert main(["mosaic", "check", "--data-root", str(data), "--dir", str(broken)]) == 1
