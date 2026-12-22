"""第三期：分组键、尺寸断言与分组体检。"""
from __future__ import annotations

from pathlib import Path

import pytest

from deepsky_studio.domain.grouping import (
    GroupDimensionError,
    GroupFrame,
    GroupKey,
    assert_uniform_dimensions,
    build_groups,
    group_key,
    summarize,
)
from deepsky_studio.domain.model import ScannedFrame


def frame(path: Path, target="M42", device="seestar-s50", filter="HA",
          exposure=600.0, gain=100.0, binning=2, width=1080, height=1920) -> ScannedFrame:
    return ScannedFrame(
        path=path, target=target, panel=None, night="2026-12-19", device=device,
        filter=filter, exposure_s=exposure, gain=gain, binning=binning,
        width=width, height=height, size_bytes=10,
    )


def test_group_key_slug_covers_all_dimensions():
    key = group_key(frame(Path("/x/a.fit")))
    assert key.slug == "HA_600s_g100_bin2"
    assert key.rel_dir == "M42/seestar-s50/HA_600s_g100_bin2"

    key2 = group_key(frame(Path("/x/b.fit"), filter="OIII", exposure=10.5,
                           gain=None, binning=None))
    assert key2.slug == "OIII_10.5s_gNA_binNA"
    assert key2 != key


def test_build_groups_splits_by_filter_and_exposure():
    frames = [
        GroupFrame(frame(Path("/x/a.fit"))),
        GroupFrame(frame(Path("/x/b.fit"))),
        GroupFrame(frame(Path("/x/c.fit"), filter="OIII")),
        GroupFrame(frame(Path("/x/d.fit"), exposure=300.0)),
    ]
    groups = build_groups(frames)
    assert len(groups) == 3
    assert sum(len(v) for v in groups.values()) == 4


def test_dimension_conflict_rejects_whole_group():
    key = GroupKey("M42", "seestar-s50", "HA", 600.0, 100.0, 2)
    frames = [
        GroupFrame(frame(Path("/x/a.fit"), width=1080, height=1920)),
        GroupFrame(frame(Path("/x/b.fit"), width=1080, height=1920)),
    ]
    assert assert_uniform_dimensions(key, frames) == (1080, 1920)

    frames.append(GroupFrame(frame(Path("/x/c.fit"), width=1920, height=1080)))
    with pytest.raises(GroupDimensionError) as exc:
        assert_uniform_dimensions(key, frames)
    assert "尺寸不一致" in str(exc.value)
    assert len(exc.value.sizes) == 2


def test_summarize_counts_and_integration():
    key = GroupKey("M42", "seestar-s50", "HA", 600.0, 100.0, 2)
    frames = [
        GroupFrame(frame(Path("/x/a.fit"))),
        GroupFrame(frame(Path("/x/b.fit"))),
        GroupFrame(frame(Path("/x/c.fit")), accepted=False, reason="拖尾"),
    ]
    summary = summarize(key, frames)
    assert summary.total == 3 and summary.approved == 2 and summary.flagged == 1
    assert summary.approved_h == pytest.approx(1200 / 3600)
    assert summary.as_dict()["slug"] == "HA_600s_g100_bin2"
