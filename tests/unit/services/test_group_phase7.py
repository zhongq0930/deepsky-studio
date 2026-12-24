"""第七期：group 默认写 workspace、只收通过/未筛帧、--by-night 分组。"""
from __future__ import annotations

import csv
from pathlib import Path

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.domain.model import ScannedFrame
from deepsky_studio.services.group_service import GroupService


class FakeScanner:
    def __init__(self, frames):
        self.frames = frames

    def scan_tree(self, root, recursive=True):
        return list(self.frames)


def scanned(path: Path, night="2026-12-19", filter="HA") -> ScannedFrame:
    return ScannedFrame(
        path=path, target="M42", panel=None, night=night, device="seestar-s50",
        filter=filter, exposure_s=600.0, gain=100.0, binning=2,
        width=1080, height=1920, size_bytes=path.stat().st_size,
    )


def make_source(tmp_path: Path) -> dict[str, Path]:
    source = tmp_path / "src"
    source.mkdir()
    paths = {}
    for name in ("accepted", "rejected", "pending", "deleted"):
        path = source / f"{name}.fit"
        path.write_bytes(b"x" * 8)
        paths[name] = path
    return paths


def make_roots(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    roots.ensure()
    return roots


def lookup(paths):
    table = {
        str(paths["accepted"]): ("ACCEPTED", None),
        str(paths["rejected"]): ("EXTERNAL_REJECTED", "拖尾"),
        str(paths["pending"]): ("PENDING", None),
        str(paths["deleted"]): ("DELETED", None),
    }

    def _lookup(path):
        return table.get(str(path), (None, None))

    return _lookup


def test_group_defaults_to_workspace_and_only_accepted_or_unscreened(tmp_path):
    roots = make_roots(tmp_path)
    paths = make_source(tmp_path)
    frames = [scanned(p) for p in paths.values()]

    report = GroupService(FakeScanner(frames), roots).run(
        tmp_path / "src", status_lookup=lookup(paths))

    counts = report.counts()
    assert counts["groups"] == 1
    assert counts["approved"] == 2                     # accepted + 未筛
    assert counts["flagged"] == 0
    assert counts["unscreened"] == 1
    assert counts["excluded_rejected"] == 1
    assert counts["excluded_deleted"] == 1

    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    assert group_dir.is_dir()
    assert not (roots.vault_root / "deliver" / "grouped").exists()  # 不写 vault

    with open(group_dir / "manifest.csv", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 2
    assert "night" in rows[0] and rows[0]["night"] == "2026-12-19"
    assert {row["screening"] for row in rows} == {"ACCEPTED", "UNSCREENED"}

    approved = (group_dir / "approved.txt").read_text(encoding="utf-8").splitlines()
    assert approved == [str(paths["accepted"]), str(paths["pending"])]
    assert (group_dir / "flagged.txt").read_text(encoding="utf-8") == ""
    assert "UNSCREENED" in (group_dir / "screen.log").read_text(encoding="utf-8")
    assert (group_dir / "manifest.json").is_file()


def test_include_rejected_collects_flagged_frames(tmp_path):
    roots = make_roots(tmp_path)
    paths = make_source(tmp_path)
    frames = [scanned(p) for p in paths.values()]

    report = GroupService(FakeScanner(frames), roots).run(
        tmp_path / "src", status_lookup=lookup(paths), include_rejected=True)

    counts = report.counts()
    assert counts["approved"] == 2 and counts["flagged"] == 1
    group_dir = roots.grouped / "M42" / "seestar-s50" / "HA_600s_g100_b2"
    flagged = (group_dir / "flagged.txt").read_text(encoding="utf-8").splitlines()
    assert flagged == [str(paths["rejected"])]
    assert (group_dir / "flagged" / "rejected.fit").is_file()


def test_by_night_adds_night_to_group_key_and_path(tmp_path):
    roots = make_roots(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    first = source / "n1.fit"
    second = source / "n2.fit"
    first.write_bytes(b"1")
    second.write_bytes(b"2")

    frames = [scanned(first, night="2026-12-19"), scanned(second, night="2026-12-20")]
    report = GroupService(FakeScanner(frames), roots).run(tmp_path / "src", by_night=True)

    assert report.counts()["groups"] == 2
    expected = {
        roots.grouped / "M42" / "seestar-s50" / night / "HA_600s_g100_b2"
        for night in ("2026-12-19", "2026-12-20")
    }
    assert {Path(group["dir"]) for group in report.groups} == expected
    for group in report.groups:
        assert group["night"] in ("2026-12-19", "2026-12-20")
        group_dir = Path(group["dir"])
        assert all("2026-12-19_seestar-s50" not in part
                   and "2026-12-20_seestar-s50" not in part
                   for part in group_dir.parts)
        assert (group_dir / "approved.txt").is_file()
        assert (group_dir / "manifest.csv").is_file()
