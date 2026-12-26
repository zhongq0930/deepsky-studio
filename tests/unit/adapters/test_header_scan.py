"""第三期：FITS 头扫描（只读头，不读像素）。"""
from __future__ import annotations

import pytest

from deepsky_studio.adapters.imaging import HeaderScanner

fits = pytest.importorskip("astropy.io.fits")


def write_fits(path, obj="M42_2", filt="Ha", exp=300.0, date="2026-12-19T15:30:00",
               shape=(6, 8)):
    import numpy as np

    hdu = fits.PrimaryHDU(data=np.zeros(shape, dtype=np.int16))
    hdu.header["OBJECT"] = obj
    hdu.header["FILTER"] = filt
    hdu.header["EXPTIME"] = exp
    hdu.header["DATE-OBS"] = date
    hdu.header["GAIN"] = 120
    hdu.header["BINNING"] = 2
    hdu.header["INSTRUME"] = "Seestar S50"
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path, overwrite=True)


def test_scan_reads_headers_and_splits_panel(tmp_path):
    path = tmp_path / "Light_M42_300.0s_20261219-153000.fit"
    write_fits(path)

    frame = HeaderScanner(timezone="Asia/Shanghai").scan(path)
    assert frame.target == "M42"
    assert frame.panel == "2"
    assert frame.filter == "HA"
    assert frame.exposure_s == 300.0
    assert frame.gain == 120 and frame.binning == 2
    assert frame.width == 8 and frame.height == 6
    assert frame.night == "2026-12-19"
    assert frame.device == "seestar-s50"
    assert frame.size_bytes == path.stat().st_size


def test_explicit_device_wins_over_header(tmp_path):
    path = tmp_path / "a.fit"
    write_fits(path)
    frame = HeaderScanner(device="s30").scan(path)
    assert frame.device == "s30"


def test_scan_tree_lists_only_fits(tmp_path):
    write_fits(tmp_path / "a.fit")
    write_fits(tmp_path / "sub" / "b.fits")
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")

    frames = HeaderScanner().scan_tree(tmp_path)
    assert len(frames) == 2
    with pytest.raises(FileNotFoundError):
        HeaderScanner().scan_tree(tmp_path / "missing")


def write_stack_fits(path, obj="M42", filt="LP", stackcnt=30):
    import numpy as np

    hdu = fits.PrimaryHDU(data=np.zeros((6, 8), dtype=np.int16))
    hdu.header["OBJECT"] = obj
    hdu.header["FILTER"] = filt
    hdu.header["DATE-OBS"] = "2026-12-19T15:30:00"
    hdu.header["GAIN"] = 80
    hdu.header["BINNING"] = 1
    hdu.header["INSTRUME"] = "Seestar S50"
    hdu.header["IMAGETYP"] = "Master Light"
    hdu.header["STACKCNT"] = stackcnt
    path.parent.mkdir(parents=True, exist_ok=True)
    hdu.writeto(path, overwrite=True)


def test_stack_frame_is_marked_as_stack(tmp_path):
    """0.7.1：叠加件必须被识别成 STACK，落位才能与单帧分开。"""
    stack = tmp_path / "Stacked_M42_10.0s_LP_20261219-160000.fit"
    write_stack_fits(stack)
    light = tmp_path / "Light_M42_10.0s_LP_20261219-153000.fit"
    write_fits(light, obj="M42", exp=10.0, date="2026-12-19T15:30:00")

    scanner = HeaderScanner(timezone="Asia/Shanghai")
    assert scanner.scan(stack).is_stack is True
    assert scanner.scan(light).is_stack is False
