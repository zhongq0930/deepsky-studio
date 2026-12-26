"""第三期：落位计划（目标/夜/机身）。"""
from __future__ import annotations

from pathlib import Path

from deepsky_studio.domain.model import ScannedFrame
from deepsky_studio.domain.model.scan import FRAME_TYPE_STACK
from deepsky_studio.domain.organize import (
    build_plan,
    destination_for,
    invert_actions,
    normalize_device,
    safe_component,
    stack_group_dir,
)


def frame(path: Path, target="M42", night="2026-12-19", device="seestar-s50",
          size=100, width=1080, height=1920, frame_type="LIGHT") -> ScannedFrame:
    return ScannedFrame(
        path=path, target=target, panel=None, night=night, device=device,
        filter="HA", exposure_s=600.0, gain=100.0, binning=2,
        width=width, height=height, size_bytes=size, frame_type=frame_type,
    )


def test_destination_uses_target_device_night_group(tmp_path):
    source = tmp_path / "raw" / "a.fit"
    dest = destination_for(tmp_path, frame(source))
    assert dest == (tmp_path / "targets" / "M42" / "seestar-s50" / "2026-12-19"
                    / "HA_600s_g100_b2" / "a.fit")


def test_destination_normalizes_missing_filter_gain_binning(tmp_path):
    source = tmp_path / "raw" / "a.fit"
    bare = ScannedFrame(
        path=source, target="M42", panel=None, night="2026-12-19",
        device="seestar-s50", filter="", exposure_s=600.0, gain=None,
        binning=None, width=10, height=10)
    dest = destination_for(tmp_path, bare)
    assert dest.parent.name == "UNKNOWN_600s_g0_b1"


def test_plan_moves_and_skips_already_placed(tmp_path):
    source = tmp_path / "raw" / "a.fit"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x" * 10)

    plan = build_plan([frame(source, size=10)], tmp_path)
    assert plan.total == 1
    assert plan.actions[0].destination.parent.name == "HA_600s_g100_b2"
    assert plan.actions[0].destination.parent.parent.name == "2026-12-19"
    assert plan.actions[0].destination.parent.parent.parent.name == "seestar-s50"
    assert plan.actions[0].group == "HA_600s_g100_b2"

    placed = plan.actions[0].destination
    placed.parent.mkdir(parents=True)
    placed.write_bytes(b"x" * 10)
    plan2 = build_plan([frame(placed, size=10)], tmp_path)
    assert plan2.total == 0
    assert plan2.skipped[0][1] == "已在目标位置"


def test_same_destination_same_size_is_duplicate(tmp_path):
    left = tmp_path / "raw" / "sub1" / "a.fit"
    right = tmp_path / "raw" / "sub2" / "a.fit"
    for path in (left, right):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 10)

    plan = build_plan([frame(left, size=10), frame(right, size=10)], tmp_path)
    assert plan.total == 1
    assert len(plan.duplicates) == 1


def test_existing_destination_with_other_size_is_conflict(tmp_path):
    source = tmp_path / "raw" / "a.fit"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x" * 10)

    occupying = destination_for(tmp_path, frame(source))
    occupying.parent.mkdir(parents=True)
    occupying.write_bytes(b"y" * 99)

    plan = build_plan([frame(source, size=10)], tmp_path)
    assert plan.total == 0
    assert len(plan.conflicts) == 1
    assert "不同尺寸" in plan.conflicts[0][1]


def test_undo_inverts_reverse_order():
    entries = [
        {"source": "/a/1.fit", "destination": "/t/1.fit", "target": "M42",
         "night": "2026-12-19", "device": "s50", "size_bytes": 1},
        {"source": "/a/2.fit", "destination": "/t/2.fit", "target": "M42",
         "night": "2026-12-19", "device": "s50", "size_bytes": 1},
    ]
    actions = invert_actions(entries)
    assert [str(a.source) for a in actions] == ["/t/2.fit", "/t/1.fit"]
    assert [str(a.destination) for a in actions] == ["/a/2.fit", "/a/1.fit"]


def test_safe_component_and_device_normalize():
    assert safe_component('M 42/../x') == "M 42_.._x"
    assert normalize_device(" Seestar S50 ") == "seestar-s50"
    assert normalize_device(None) == "unknown-device"


def test_stack_destination_goes_to_target_stacks_not_light_group(tmp_path):
    """0.7.1 回归：叠加成品不能落单帧组目录（用户反馈的“混在单帧里”）。"""
    source = tmp_path / "raw" / "Stacked_M42_10.0s.fit"
    stack = frame(source, frame_type=FRAME_TYPE_STACK)

    dest = destination_for(tmp_path, stack)
    assert dest == stack_group_dir(tmp_path, "M42", "seestar-s50",
                                   "HA_600s_g100_b2") / "Stacked_M42_10.0s.fit"
    assert dest.parent.parent.parent.name == "stacks"
    assert "2026-12-19" not in dest.parts
    # 单帧仍走 目标/机身/夜/组
    light_dest = destination_for(tmp_path, frame(source))
    assert light_dest.parent == (tmp_path / "targets" / "M42" / "seestar-s50"
                                 / "2026-12-19" / "HA_600s_g100_b2")


def test_plan_counts_stacks_separately(tmp_path):
    light = tmp_path / "raw" / "Light_M42.fit"
    stack = tmp_path / "raw" / "Stacked_M42.fit"
    for path in (light, stack):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 10)

    plan = build_plan([frame(light, size=10),
                       frame(stack, size=10, frame_type=FRAME_TYPE_STACK)], tmp_path)

    assert plan.total == 2
    assert plan.counts()["stack"] == 1
    assert plan.actions[1].frame_type == FRAME_TYPE_STACK
    assert plan.actions[1].as_dict()["frame_type"] == FRAME_TYPE_STACK
