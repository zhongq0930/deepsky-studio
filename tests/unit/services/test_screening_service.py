"""筛片清单：叠加成品不进单帧清单（0.7.1）。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.domain.model import ScannedFrame
from deepsky_studio.services.screening_service import ScreeningService


class FakeScanner:
    def __init__(self, frames):
        self.frames = frames

    def scan_tree(self, root, recursive=True):
        return list(self.frames)


def scanned(path: Path) -> ScannedFrame:
    return ScannedFrame(
        path=path, target="M42", panel=None, night="2026-12-19", device="seestar-s50",
        filter="HA", exposure_s=600.0, gain=100.0, binning=2,
        width=1080, height=1920, size_bytes=path.stat().st_size,
    )


def test_export_input_skips_stack_frames(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    source = tmp_path / "src"
    source.mkdir()
    light = source / "Light_M42_600.0s.fit"
    stack = source / "Stacked_M42_600.0s.fit"
    light.write_bytes(b"light")
    stack.write_bytes(b"stack")

    service = ScreeningService(
        roots, FakeScanner([scanned(light), replace(scanned(stack), frame_type="STACK")]))
    exported = service.export_input(source, roots.screen / "screen_input.csv")

    assert exported.rows == 1
    assert exported.skipped_stacks == 1
    text = Path(exported.path).read_text(encoding="utf-8-sig")
    assert "Light_M42_600.0s.fit" in text
    assert "Stacked_M42_600.0s.fit" not in text
