"""0.7.0：pi-subframe --all 以 screen_groups.csv 或 vault 组目录为输入。"""
from __future__ import annotations

import csv
import json

from deepsky_studio.adapters.pi import load_subframe_params
from deepsky_studio.app.paths import DataRoots, default_resources
from deepsky_studio.services.pi_subframe_service import PiSubframeService


def _service(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    roots.ensure()
    params_path = default_resources() / "pi" / "subframe_defaults.yaml"
    return PiSubframeService(roots, load_subframe_params(params_path),
                             params_path=params_path), roots


def _vault_group(roots, target="M42", device="seestar-s50", night="2026-12-19",
                 slug="HA_600s_g100_b2", frames=2):
    group_dir = roots.group_dir(target, night, device, slug)
    group_dir.mkdir(parents=True, exist_ok=True)
    for index in range(frames):
        (group_dir / f"f{index}.fit").write_bytes(b"fits")
    return group_dir


def _write_groups_csv(roots, rows):
    roots.screen.mkdir(parents=True, exist_ok=True)
    path = roots.screen / "screen_groups.csv"
    columns = ["group", "group_dir", "frames", "target", "device", "night",
               "filter", "exposure_s", "gain", "binning"]
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_all_uses_vault_group_dirs(tmp_path):
    service, roots = _service(tmp_path)
    group_dir = _vault_group(roots)

    report = service.run(all_groups=True, dry_run=True)

    assert report.ok
    assert len(report.groups) == 1
    assert "vault 组目录" in report.input
    record = report.groups[0]
    assert record["group_dir"] == str(group_dir)
    assert record["frames"] == 2
    assert len(record["frame_paths"]) == 2
    assert record["missing_approved"] is False
    assert report.counts["PLANNED"] == 1


def test_all_generates_batch_with_frame_paths(tmp_path):
    service, roots = _service(tmp_path)
    group_dir = _vault_group(roots)

    report = service.run(all_groups=True)

    assert report.ok
    script = roots.pi / "subframe" / "subframe_all.js"
    content = script.read_text(encoding="utf-8")
    assert "frame_paths" in content
    assert str(group_dir / "f0.fit") in content


def test_all_prefers_screen_groups_csv(tmp_path):
    service, roots = _service(tmp_path)
    _vault_group(roots, target="M31")          # 同时存在 vault 组，CSV 应优先
    other = roots.group_dir("M45", "seestar-s50", "2026-12-20", "OIII_300s_g0_b1")
    other.mkdir(parents=True)
    (other / "one.fit").write_bytes(b"x")
    path = _write_groups_csv(roots, [{
        "group": "OIII_300s_g0_b1", "group_dir": str(other), "frames": 1,
        "target": "M45", "device": "seestar-s50", "night": "2026-12-20",
        "filter": "OIII", "exposure_s": "300", "gain": "0", "binning": "1",
    }])

    report = service.run(all_groups=True, dry_run=True)

    assert report.ok
    assert len(report.groups) == 1
    assert report.input == f"筛片组清单: {path}"
    assert report.groups[0]["target"] == "M45"
    assert report.groups[0]["filter"] == "OIII"
    assert report.groups[0]["frames"] == 1


def test_all_missing_explicit_csv_is_error(tmp_path):
    service, _roots = _service(tmp_path)
    report = service.run(all_groups=True, dry_run=True,
                         groups_csv=tmp_path / "nope.csv")
    assert not report.ok
    assert "筛片组清单不存在" in report.errors[0]


def test_all_falls_back_to_grouped_manifests(tmp_path):
    service, roots = _service(tmp_path)
    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    group_dir.mkdir(parents=True)
    (group_dir / "manifest.json").write_text(json.dumps({
        "target": "M42", "device": "seestar-s50", "slug": "HA_600s_g100_b2",
        "filter": "HA", "exposure_s": 600.0, "gain": 100.0, "binning": 2,
        "total_frames": 2,
    }), encoding="utf-8")
    (group_dir / "approved.txt").write_text("a.fit\nb.fit\n", encoding="utf-8")

    report = service.run(all_groups=True, dry_run=True)

    assert report.ok
    assert len(report.groups) == 1
    assert "分组产物" in report.input
