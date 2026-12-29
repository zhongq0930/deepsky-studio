"""第三期：FITS 头扫描（只读头，不读像素）。"""
from __future__ import annotations

import pytest

from deepsky_studio.adapters.imaging import HeaderScanner
from deepsky_studio.domain.organize import destination_for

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


def write_seestar_fits(path, *, creator, telescope, focal, shape, gain,
                       instrume=None, obj="M 31", exp=30.0,
                       date="2026-11-01T11:37:43.52"):
    """按 2026-12-29 真机 FITS 主头写样本（同 IRCUT、同 BAYERPAT）。"""
    import numpy as np

    hdu = fits.PrimaryHDU(data=np.zeros(shape, dtype=np.int16))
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


def test_real_seestar_headers_land_in_three_device_layers(tmp_path):
    """0.7.2 核心回归：S50 / S50 Pro / S30 Pro 必须落三个不同 <机身> 层级。"""
    root = tmp_path / "src"
    write_seestar_fits(root / "a.fit", creator="ZWO Seestar S50",
                       telescope="S50_6f05cb36", instrume="Seestar S50",
                       focal=250.0, shape=(6, 8), gain=80, exp=30.0,
                       date="2026-10-05T19:03:34.29")
    write_seestar_fits(root / "b.fit", creator="ZWO Seestar S50 Pro",
                       telescope="S50 Pro_698546af", focal=260.0,
                       shape=(8, 6), gain=200, exp=20.0,
                       date="2026-11-01T11:37:43.52")
    write_seestar_fits(root / "c.fit", creator="ZWO Seestar S30 Pro",
                       telescope="S30 Pro_2b592aed", focal=160.0,
                       shape=(8, 6), gain=200, exp=10.0, obj="NGC 1499",
                       date="2026-11-13T17:00:25.84")

    frames = HeaderScanner(timezone="Asia/Shanghai").scan_tree(root)
    by_name = {frame.path.name: frame for frame in frames}
    assert by_name["a.fit"].device == "seestar-s50"
    assert by_name["b.fit"].device == "seestar-s50p"
    assert by_name["c.fit"].device == "seestar-s30p"
    assert by_name["b.fit"].device_source == "CREATOR"
    assert by_name["c.fit"].device_source == "CREATOR"

    vault = tmp_path / "vault"
    device_layers = {
        destination_for(vault, by_name[name]).relative_to(vault).parts[2]
        for name in ("a.fit", "b.fit", "c.fit")
    }
    assert device_layers == {"seestar-s50", "seestar-s50p", "seestar-s30p"}


def test_unknown_device_header_lands_in_quarantine(tmp_path):
    """Seestar 头但型号未收录：不猜，落 unknown-device 且保留证据。"""
    path = tmp_path / "x.fit"
    write_seestar_fits(path, creator="ZWO Seestar S70", telescope="S70_abc12345",
                       focal=400.0, shape=(6, 8), gain=200)

    frame = HeaderScanner().scan(path)
    assert frame.device == "unknown-device"
    assert "Seestar S70" in (frame.device_evidence or "")
    assert frame.device_source is None
