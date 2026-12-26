"""第三期：group 分组落盘、硬链接/复制、尺寸冲突拒绝。"""
from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

from deepsky_studio.adapters.verdict import VerdictManifest
from deepsky_studio.app.paths import DataRoots
from deepsky_studio.domain.model import ScannedFrame
from deepsky_studio.services.group_service import GroupService


class FakeScanner:
    def __init__(self, frames):
        self.frames = frames

    def scan_tree(self, root, recursive=True):
        return list(self.frames)


def scanned(path: Path, filter="HA", exposure=600.0, gain=100.0, binning=2,
            width=1080, height=1920) -> ScannedFrame:
    return ScannedFrame(
        path=path, target="M42", panel=None, night="2026-12-19", device="seestar-s50",
        filter=filter, exposure_s=exposure, gain=gain, binning=binning,
        width=width, height=height, size_bytes=path.stat().st_size,
    )


def make_source(tmp_path: Path, count: int = 3) -> list[Path]:
    source = tmp_path / "src"
    source.mkdir()
    paths = []
    for index in range(count):
        path = source / f"f{index}.fit"
        path.write_bytes(b"x" * (index + 10))
        paths.append(path)
    return paths


def test_group_writes_manifest_approved_and_screen_log(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    paths = make_source(tmp_path)

    report = GroupService(FakeScanner([scanned(p) for p in paths]), roots).run(tmp_path / "src")
    assert report.ok and not report.dry_run
    assert report.counts()["groups"] == 1
    assert report.counts()["approved"] == 3
    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    manifest = json.loads((group_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "GROUP_MANIFEST"
    assert manifest["approved_frames"] == 3 and manifest["flagged_frames"] == 0
    assert manifest["width"] == 1080 and manifest["height"] == 1920
    assert len(manifest["frames"]) == 3
    assert manifest["frames"][0]["link_method"] == "hardlink"

    link = group_dir / "approved" / paths[0].name
    assert link.is_file()
    assert os.stat(link).st_ino == os.stat(paths[0]).st_ino

    log = (group_dir / "screen.log").read_text(encoding="utf-8")
    assert log.count("\n") == 3 and "approved" in log


def test_group_copy_mode_does_not_link(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    paths = make_source(tmp_path, count=1)

    report = GroupService(FakeScanner([scanned(paths[0])]), roots).run(
        tmp_path / "src", mode="copy")
    assert report.links["copy"] == 1
    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    link = group_dir / "approved" / paths[0].name
    assert link.is_file()
    assert os.stat(link).st_ino != os.stat(paths[0]).st_ino


def test_verdict_marks_flagged_frames(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    paths = make_source(tmp_path, count=2)
    verdict_file = tmp_path / "verdict.csv"
    verdict_file.write_text("FileName,Approved\nf0.fit,1\nf1.fit,0\n", encoding="utf-8")
    verdict = VerdictManifest.load(verdict_file)

    report = GroupService(FakeScanner([scanned(p) for p in paths]), roots).run(
        tmp_path / "src", verdict=verdict)
    assert report.counts()["approved"] == 1 and report.counts()["flagged"] == 1

    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    assert (group_dir / "approved" / "f0.fit").is_file()
    assert (group_dir / "flagged" / "f1.fit").is_file()
    assert "外部筛片判废" in (group_dir / "screen.log").read_text(encoding="utf-8")


def test_dimension_conflict_rejects_group_without_writing(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    paths = make_source(tmp_path, count=2)
    frames = [scanned(paths[0]), scanned(paths[1], width=1920, height=1080)]

    report = GroupService(FakeScanner(frames), roots).run(tmp_path / "src")
    assert not report.ok
    assert report.counts()["conflicts"] == 1
    assert report.groups == []
    assert not (roots.grouped / "M42").exists()

    reason = report.conflicts[0]["reason"]
    assert "尺寸不一致" in reason


def test_dry_run_writes_nothing(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    paths = make_source(tmp_path, count=1)

    report = GroupService(FakeScanner([scanned(paths[0])]), roots).run(
        tmp_path / "src", dry_run=True)
    assert report.dry_run and report.groups
    assert not (roots.grouped / "M42").exists()


def test_stack_frames_are_excluded_from_grouping(tmp_path):
    """0.7.1：叠加成品不进单帧分组落盘，只在报告里计数。"""
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    paths = make_source(tmp_path, count=2)
    stack = replace(scanned(paths[1]), frame_type="STACK")

    report = GroupService(FakeScanner([scanned(paths[0]), stack]), roots).run(
        tmp_path / "src")

    assert report.counts()["approved"] == 1
    assert report.counts()["excluded_stack"] == 1
    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    assert (group_dir / "approved" / paths[0].name).is_file()
    assert not (group_dir / "approved" / paths[1].name).exists()
