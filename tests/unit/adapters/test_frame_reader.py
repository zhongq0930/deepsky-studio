"""FITS 帧读取：FILTER/GAIN/BINNING/XPIXSZ 与哈希（S2-8）。"""
from __future__ import annotations

import numpy as np
import pytest

from deepsky_studio.adapters.imaging import FilterAliasNormalizer, FrameReader
from deepsky_studio.adapters.imaging.frame_reader import extract_header_fields
from deepsky_studio.app.paths import default_resources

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
