"""第三期：mosaic panels / inventory / solve / manifest / check。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.domain.mosaic import PanelError
from deepsky_studio.domain.model import ScannedFrame
from deepsky_studio.services.mosaic_service import MosaicService


class FakeScanner:
    def __init__(self, frames):
        self.frames = frames

    def scan_tree(self, root, recursive=True):
        return list(self.frames)


def scanned(panel: str, target="M42", width=1080, height=1920, exposure=600.0) -> ScannedFrame:
    return ScannedFrame(
        path=Path(f"/frames/{target}_{panel}.fit"), target=target, panel=panel,
        night="2026-12-19", device="seestar-s50", filter="HA",
        exposure_s=exposure, gain=100.0, binning=2, width=width, height=height,
    )


def make_service(tmp_path: Path, frames) -> MosaicService:
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    return MosaicService(FakeScanner(frames), roots)


def test_inventory_and_panels_rows(tmp_path):
    service = make_service(tmp_path, [scanned("1"), scanned("1"), scanned("2", exposure=300.0)])
    rows = service.panels(tmp_path)
    assert [row["panel"] for row in rows] == [1, 2]
    assert rows[0]["frames"] == 2

    payload = service.inventory(tmp_path)
    assert payload["target"] == "M42"
    assert payload["total_frames"] == 3


def test_solve_writes_plan_without_executing(tmp_path):
    service = make_service(tmp_path, [scanned("1"), scanned("2")])
    plan = service.solve(tmp_path)
    assert plan.plan_path.is_file()
    text = plan.plan_path.read_text(encoding="utf-8")
    assert "未执行任何求解" in text
    assert len(plan.commands) == 2
    assert all(argv[0] == "astap" for argv in plan.commands)
    assert plan.as_dict()["executed"] is False


def test_manifest_writes_and_check_passes(tmp_path):
    service = make_service(tmp_path, [scanned("1"), scanned("2", exposure=300.0)])
    payload = service.manifest(tmp_path)
    path = Path(payload["manifest_path"])
    assert path.is_file()
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["checks"]["panel_sequence"] is True

    result = service.check(tmp_path)
    assert result["ok"] is True
    assert result["manifest"] == str(path)
    assert all(result["checks"].values())


def test_missing_panel_blocks_manifest(tmp_path):
    service = make_service(tmp_path, [scanned("1"), scanned("3")])
    with pytest.raises(PanelError):
        service.manifest(tmp_path)

    result = service.check(tmp_path)
    assert result["ok"] is False
    assert any("不连续" in problem for problem in result["problems"])


def test_check_detects_stale_manifest(tmp_path):
    service = make_service(tmp_path, [scanned("1")])
    service.manifest(tmp_path)

    changed = make_service(tmp_path, [scanned("1"), scanned("2")])
    result = changed.check(tmp_path)
    assert result["ok"] is False
    assert any("不一致" in problem for problem in result["problems"])
