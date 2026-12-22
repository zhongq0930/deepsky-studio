"""第三期：马赛克三断言与清单对账。"""
from __future__ import annotations

from pathlib import Path

import pytest

from deepsky_studio.domain.mosaic import (
    PanelError,
    assert_panels,
    build_manifest,
    check_manifest,
    inventory,
)
from deepsky_studio.domain.model import ScannedFrame


def frame(panel: str | None, target="M42", width=1080, height=1920, exposure=600.0,
          path=None) -> ScannedFrame:
    return ScannedFrame(
        path=Path(path or f"/x/{target}_{panel or 'none'}.fit"), target=target,
        panel=panel, night="2026-12-19", device="seestar-s50", filter="HA",
        exposure_s=exposure, gain=100.0, binning=2, width=width, height=height,
    )


def test_three_assertions_pass_on_complete_mosaic():
    frames = [frame("1"), frame("1"), frame("2"), frame("3")]
    assert_panels(frames)
    payload = build_manifest(frames, generated_at="2026-12-22T00:00:00+00:00")
    assert payload["target"] == "M42"
    assert payload["total_frames"] == 4
    assert payload["missing_panels"] == []
    assert payload["checks"] == {"single_target": True, "panel_sequence": True,
                                 "uniform_size": True}


def test_panel_gap_is_rejected():
    with pytest.raises(PanelError) as exc:
        assert_panels([frame("1"), frame("3")])
    assert any("不连续" in p for p in exc.value.problems)


def test_mixed_targets_rejected():
    with pytest.raises(PanelError) as exc:
        assert_panels([frame("1", target="M42"), frame("2", target="M31")])
    assert any("多个目标" in p for p in exc.value.problems)


def test_size_mismatch_rejected():
    with pytest.raises(PanelError) as exc:
        assert_panels([frame("1"), frame("2", width=1920, height=1080)])
    assert any("尺寸不一致" in p for p in exc.value.problems)


def test_unlabeled_panel_rejected():
    with pytest.raises(PanelError) as exc:
        assert_panels([frame("1"), frame(None)])
    assert any("未标注面板" in p for p in exc.value.problems)


def test_inventory_marks_missing_panels():
    payload = inventory([frame("1"), frame("3", exposure=300.0)])
    assert payload["missing_panels"] == [2]
    assert payload["total_frames"] == 2
    assert payload["total_integration_h"] == pytest.approx((600 + 300) / 3600)


def test_check_manifest_detects_stale_manifest():
    frames = [frame("1"), frame("2")]
    manifest = build_manifest(frames)
    assert check_manifest(manifest, frames) == []

    more = [*frames, frame("3")]
    problems = check_manifest(manifest, more)
    assert any("面板" in p for p in problems)
