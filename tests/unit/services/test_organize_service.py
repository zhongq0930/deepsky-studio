"""第三期：organize 执行与回滚。"""
from __future__ import annotations

from pathlib import Path

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.domain.model import ScannedFrame
from deepsky_studio.services.organize_service import OrganizeService


class FakeScanner:
    def __init__(self, frames):
        self.frames = frames

    def scan_tree(self, root, recursive=True):
        return list(self.frames)


def scanned(path: Path, size: int, frame_type: str = "LIGHT") -> ScannedFrame:
    return ScannedFrame(
        path=path, target="M42", panel=None, night="2026-12-19", device="seestar-s50",
        filter="HA", exposure_s=600.0, gain=100.0, binning=2,
        width=1080, height=1920, size_bytes=size, frame_type=frame_type,
    )


def test_apply_keeps_stacks_out_of_single_frame_group(tmp_path):
    """0.7.1 回归：叠加成品落 targets/<目标>/stacks/<机身>/<组>/，单帧路径不变。"""
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    raw = tmp_path / "raw"
    raw.mkdir()
    light = raw / "Light_M42_600.0s.fit"
    stack = raw / "Stacked_M42_600.0s.fit"
    light.write_bytes(b"light")
    stack.write_bytes(b"stack")

    service = OrganizeService(
        FakeScanner([scanned(light, 5), scanned(stack, 5, frame_type="STACK")]), roots)
    report = service.apply(service.plan(raw))

    assert report.moved == 2 and report.stacks_moved == 1
    light_dest = (roots.targets / "M42" / "seestar-s50" / "2026-12-19"
                  / "HA_600s_g100_b2" / light.name)
    stack_dest = (roots.targets / "M42" / "stacks" / "seestar-s50"
                  / "HA_600s_g100_b2" / stack.name)
    assert light_dest.is_file()
    assert stack_dest.is_file()
    assert not (light_dest.parent / stack.name).exists()
    assert stack_dest.parent.parent.parent.name == "stacks"

    # 日志记录帧类型，回滚把两者都搬回原目录
    undo = service.undo(report.journal)
    assert undo.restored == 2 and not undo.errors
    assert light.is_file() and stack.is_file()


def test_apply_moves_files_and_undo_restores(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    raw = tmp_path / "raw"
    raw.mkdir()
    first = raw / "a.fit"
    second = raw / "b.fit"
    first.write_bytes(b"aaa")
    second.write_bytes(b"bbbb")

    service = OrganizeService(FakeScanner([scanned(first, 3), scanned(second, 4)]), roots)
    plan = service.plan(raw)
    assert plan.total == 2

    report = service.apply(plan)
    assert report.moved == 2
    assert not first.exists() and not second.exists()
    group = "HA_600s_g100_b2"
    assert (roots.targets / "M42" / "seestar-s50" / "2026-12-19" / group
            / "a.fit").is_file()
    assert report.journal is not None and report.journal.is_file()

    undo = service.undo(report.journal)
    assert undo.restored == 2 and undo.missing == 0
    assert first.is_file() and second.is_file()


def test_apply_does_not_overwrite_existing_destination(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    raw = tmp_path / "raw"
    raw.mkdir()
    source = raw / "a.fit"
    source.write_bytes(b"aaa")

    destination = (roots.targets / "M42" / "seestar-s50" / "2026-12-19"
                   / "HA_600s_g100_b2" / "a.fit")
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"occupier")

    service = OrganizeService(FakeScanner([scanned(source, 3)]), roots)
    plan = service.plan(raw)
    assert plan.total == 0 and len(plan.conflicts) == 1

    report = service.apply(plan)
    assert report.moved == 0
    assert source.read_bytes() == b"aaa"
    assert destination.read_bytes() == b"occupier"
