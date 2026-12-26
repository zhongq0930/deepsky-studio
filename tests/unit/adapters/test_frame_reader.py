"""FITS 帧读取：FILTER/GAIN/BINNING/XPIXSZ 与哈希（S2-8）。"""
from __future__ import annotations

import numpy as np
import pytest

from deepsky_studio.adapters.imaging import FilterAliasNormalizer, FrameReader
from deepsky_studio.adapters.imaging.frame_reader import (
    detect_frame_type,
    extract_header_fields,
)
from deepsky_studio.app.paths import default_resources
from deepsky_studio.domain.model.scan import FRAME_TYPE_LIGHT, FRAME_TYPE_STACK

fits = pytest.importorskip("astropy.io.fits")


def _normalizer() -> FilterAliasNormalizer:
    return FilterAliasNormalizer(default_resources() / "rules" / "filter_alias.yaml")


def _write_fits(path, filter_value="LP-", gain=100, binning=2, xpixsz=2.9):
    hdu = fits.PrimaryHDU(data=np.arange(16, dtype=np.int16).reshape(4, 4))
    hdu.header["EXPTIME"] = 10.0
    hdu.header["DATE-OBS"] = "2026-10-13T12:00:00"
    hdu.header["OBJECT"] = "M 42"
    if filter_value is not None:
        hdu.header["FILTER"] = filter_value
    hdu.header["GAIN"] = gain
    hdu.header["BINNING"] = binning
    hdu.header["XPIXSZ"] = xpixsz
    hdu.writeto(path, overwrite=True)
    return path


def test_extract_header_fields_normalizes_filter():
    fields = extract_header_fields(
        {"FILTER": "LP-", "GAIN": "100", "BINNING": "2", "XPIXSZ": "2.9"},
        _normalizer().normalize,
    )
    assert fields == {
        "filter": "LP",
        "gain": 100.0,
        "binning": 2,
        "pixel_size_um": 2.9,
    }


def test_missing_filter_is_unknown():
    fields = extract_header_fields({}, _normalizer().normalize)
    assert fields["filter"] == "UNKNOWN"
    assert fields["gain"] is None
    assert fields["binning"] is None
    assert fields["pixel_size_um"] is None


def test_frame_reader_reads_channel_dimension_fields(tmp_path):
    path = _write_fits(tmp_path / "light_0001.fit")
    fd = FrameReader(filter_normalizer=_normalizer()).read(path)

    assert fd.filter == "LP"
    assert fd.gain == 100.0
    assert fd.binning == 2
    assert fd.pixel_size_um == 2.9
    assert fd.exposure_s == 10.0
    assert fd.width == 4 and fd.height == 4
    assert len(fd.content_hash) == 32


def test_pixel_hash_is_stable_across_reads(tmp_path):
    path = _write_fits(tmp_path / "light_0002.fit", filter_value=None)
    reader = FrameReader(filter_normalizer=_normalizer())
    first = reader.read(path)
    second = reader.read(path)
    assert first.filter == "UNKNOWN"
    assert first.content_hash == second.content_hash


def test_read_does_not_keep_pixels_by_default(tmp_path):
    """0.5.2 内存修复：默认不回传整幅像素数组（4K 帧曾导致 MemoryError）。"""
    path = _write_fits(tmp_path / "light_0003.fit")
    fd = FrameReader(filter_normalizer=_normalizer()).read(path)

    assert fd.data is None
    assert fd.width == 4 and fd.height == 4
    assert len(fd.content_hash) == 32


def test_read_keep_pixels_returns_array(tmp_path):
    path = _write_fits(tmp_path / "light_0004.fit")
    fd = FrameReader(filter_normalizer=_normalizer()).read(path, keep_pixels=True)

    assert isinstance(fd.data, np.ndarray)
    assert fd.data.shape == (4, 4)


def test_pixel_hash_matches_legacy_bytes_layout():
    """哈希结果必须与 0.5.1 的 ascontiguousarray().tobytes() 完全一致（库内哈希不变）。"""
    import hashlib

    from deepsky_studio.adapters.imaging.frame_reader import pixel_hash

    def legacy(data) -> str:
        h = hashlib.blake2b(digest_size=16)
        h.update(np.ascontiguousarray(data).tobytes())
        h.update(str(data.shape).encode())
        h.update(str(data.dtype).encode())
        return h.hexdigest()

    data = np.arange(48, dtype=">i2").reshape(6, 8)
    assert pixel_hash(data) == legacy(data)
    assert pixel_hash(np.asfortranarray(data)) == legacy(np.asfortranarray(data))
    assert pixel_hash(data[:, ::2]) == legacy(data[:, ::2])


# --- 0.7.1 帧类型识别：叠加成品不得混进单帧 ---
def test_detect_frame_type_by_imagetyp():
    assert detect_frame_type({"IMAGETYP": "Master Light"}) == FRAME_TYPE_STACK
    assert detect_frame_type({"IMAGETYP": "Light"}) == FRAME_TYPE_LIGHT
    assert detect_frame_type({}) == FRAME_TYPE_LIGHT
    # 校准帧不在本约定内，仍按原行为当普通帧
    assert detect_frame_type({"IMAGETYP": "Master Dark"}) == FRAME_TYPE_LIGHT


def test_detect_frame_type_by_stack_count_and_filename():
    assert detect_frame_type({"STACKCNT": 30}) == FRAME_TYPE_STACK
    assert detect_frame_type({"STACKCNT": 1}) == FRAME_TYPE_LIGHT
    assert detect_frame_type({"NCOMBINE": "12"}) == FRAME_TYPE_STACK
    assert detect_frame_type({}, "Stacked_M42_10.0s_LP_20261219-160000.fit") == FRAME_TYPE_STACK
    assert detect_frame_type({}, "Light_M42_10.0s_LP_20261219-160000_stacked.fit") == FRAME_TYPE_STACK
    assert detect_frame_type({}, "Light_M42_10.0s_LP_20261219-160000.fit") == FRAME_TYPE_LIGHT


def test_detect_frame_type_by_parent_dir():
    assert detect_frame_type({}, "a.fit", "Stacked") == FRAME_TYPE_STACK
    assert detect_frame_type({}, "a.fit", "M42") == FRAME_TYPE_LIGHT


def test_stack_without_exptime_is_not_counted_as_exposure(tmp_path):
    """STACKCNT 是叠加帧数，不能当 EXPTIME：登记曝光应为 0 而不是 30。"""
    path = tmp_path / "Stacked_M42_10.0s_LP_20261219-160000.fit"
    hdu = fits.PrimaryHDU(data=np.arange(16, dtype=np.int16).reshape(4, 4))
    hdu.header["OBJECT"] = "M42"
    hdu.header["IMAGETYP"] = "Master Light"
    hdu.header["STACKCNT"] = 30
    hdu.writeto(path, overwrite=True)

    fd = FrameReader(filter_normalizer=_normalizer()).read(path)
    assert fd.frame_type == FRAME_TYPE_STACK
    assert fd.exposure_s == 0.0
