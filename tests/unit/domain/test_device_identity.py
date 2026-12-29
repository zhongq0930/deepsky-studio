"""0.7.2 机身识别：用 2026-12-29 三台真机的 FITS 主头实测值做回归。

样本（同滤镜 IRCUT、同 EQMODE=1、同 WIDECAM=0、同 BAYERPAT=GRBG）：
- 老 S50：CREATOR='ZWO Seestar S50'、INSTRUME='Seestar S50'、FOCALLEN=250、1080×1920、GAIN=80
- S50 Pro：CREATOR='ZWO Seestar S50 Pro'、无 INSTRUME、FOCALLEN=260、2160×3840、GAIN=200
- S30 Pro：CREATOR='ZWO Seestar S30 Pro'、无 INSTRUME、FOCALLEN=160、2160×3840、GAIN=200
"""
from __future__ import annotations

from deepsky_studio.domain.device import detect_device, detect_device_id


def header_s50() -> dict:
    return {
        "CREATOR": "ZWO Seestar S50",
        "TELESCOP": "S50_6f05cb36",
        "INSTRUME": "Seestar S50",
        "FOCALLEN": 250.0,
        "NAXIS1": 1080, "NAXIS2": 1920,
        "GAIN": 80,
    }


def header_s50p() -> dict:
    return {
        "CREATOR": "ZWO Seestar S50 Pro",
        "TELESCOP": "S50 Pro_698546af",
        "INSTRUME": None,
        "FOCALLEN": 260.0,
        "NAXIS1": 2160, "NAXIS2": 3840,
        "GAIN": 200,
    }


def header_s30p() -> dict:
    return {
        "CREATOR": "ZWO Seestar S30 Pro",
        "TELESCOP": "S30 Pro_2b592aed",
        "INSTRUME": None,
        "FOCALLEN": 160.0,
        "NAXIS1": 2160, "NAXIS2": 3840,
        "GAIN": 200,
    }


def test_real_three_machines_map_to_distinct_devices():
    """核心回归：三台真机头必须映射到三个不同机身，S50 与 S50 Pro 不得合并。"""
    devices = [detect_device_id(header_s50()),
               detect_device_id(header_s50p()),
               detect_device_id(header_s30p())]
    assert devices == ["seestar-s50", "seestar-s50p", "seestar-s30p"]
    assert len(set(devices)) == 3


def test_creator_is_the_primary_criterion():
    for header, expected in ((header_s50(), "seestar-s50"),
                             (header_s50p(), "seestar-s50p"),
                             (header_s30p(), "seestar-s30p")):
        identity = detect_device(header)
        assert identity.source == "CREATOR"
        assert identity.device_id == expected


def test_focal_length_falls_back_when_creator_missing():
    cases = ((250.0, "seestar-s50"), (260.0, "seestar-s50p"),
             (160.0, "seestar-s30p"), (150.0, "seestar-s30"))
    for focal, expected in cases:
        identity = detect_device({"FOCALLEN": focal})
        assert identity.device_id == expected
        assert identity.source == "FOCALLEN"


def test_telescope_prefix_strips_serial_and_handles_pro_suffix():
    assert detect_device_id({"TELESCOP": "S50_6f05cb36"}) == "seestar-s50"
    assert detect_device_id({"TELESCOP": "S50 Pro_698546af"}) == "seestar-s50p"
    assert detect_device_id({"TELESCOP": "S30 Pro_2b592aed"}) == "seestar-s30p"
    # 'S50 Pro' 必须优先于 'S50' 前缀，不能被误判成老 S50
    assert detect_device({"TELESCOP": "S50 Pro_698546af"}).source == "TELESCOP"


def test_instrume_only_matches_old_machine():
    assert detect_device_id({"INSTRUME": "Seestar S50"}) == "seestar-s50"
    # S50 Pro / S30 Pro 头里没有 INSTRUME，不能靠它兜底
    assert detect_device_id({"INSTRUME": "Seestar S50 Pro"}) == "seestar-s50p"


def test_resolution_and_gain_never_decide_the_model():
    """S50 Pro 与 S30 Pro 分辨率/Gain 完全相同：只给尺寸与 gain 时必须判为未知。"""
    shared = {"NAXIS1": 2160, "NAXIS2": 3840, "GAIN": 200}
    identity = detect_device(shared)
    assert identity.device_id is None
    assert identity.evidence is None
    # 同一份尺寸/Gain 下，CREATOR 不同仍能分开
    assert detect_device_id({**shared, "CREATOR": "ZWO Seestar S50 Pro"}) == "seestar-s50p"
    assert detect_device_id({**shared, "CREATOR": "ZWO Seestar S30 Pro"}) == "seestar-s30p"


def test_unknown_seestar_model_is_not_guessed():
    identity = detect_device({"CREATOR": "ZWO Seestar S70", "FOCALLEN": 400.0})
    assert identity.device_id is None
    assert "Seestar S70" in (identity.evidence or "")


def test_non_seestar_header_keeps_legacy_generic_id():
    identity = detect_device({"INSTRUME": "ZWO ASI2600MC Pro"})
    assert identity.device_id == "zwo-asi2600mc-pro"
    assert identity.source == "INSTRUME"


def test_empty_header_has_no_evidence():
    identity = detect_device({})
    assert identity.device_id is None
    assert identity.evidence is None
