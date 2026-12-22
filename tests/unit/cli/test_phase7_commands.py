"""第七期 CLI：pi-subframe --all 与 clean --workspace 接线。"""
from __future__ import annotations

import json

from deepsky_studio.cli.main import main


def roots_args(tmp_path):
    return ["--data-root", str(tmp_path / "data"),
            "--vault-root", str(tmp_path / "vault"),
            "--workspace-root", str(tmp_path / "ws")]


def test_pi_subframe_all_dry_run_lists_one_batch(tmp_path, capsys):
    group_dir = (tmp_path / "ws" / "deliver" / "grouped" / "M42"
                 / "seestar-s50" / "HA_600s_g100_bin2")
    group_dir.mkdir(parents=True)
    (group_dir / "manifest.json").write_text(json.dumps({
        "target": "M42", "device": "seestar-s50", "slug": "HA_600s_g100_bin2",
        "filter": "HA", "exposure_s": 600.0, "gain": 100.0, "binning": 2,
        "total_frames": 2,
    }), encoding="utf-8")
    (group_dir / "approved.txt").write_text("a.fit\n", encoding="utf-8")

    code = main([*roots_args(tmp_path), "pi-subframe", "--all", "--dry-run"])

    assert code == 0
    out = capsys.readouterr().out
    assert "批量脚本" in out and "组数 1" in out
    assert not (tmp_path / "ws" / "deliver" / "pi" / "subframe" / "subframe_all.js").exists()


def test_clean_workspace_dry_run_then_delete(tmp_path, capsys):
    deliver = tmp_path / "ws" / "deliver"
    (deliver / "grouped").mkdir(parents=True)
    junk = deliver / "grouped" / "junk.bin"
    junk.write_bytes(b"x" * 16)

    assert main([*roots_args(tmp_path), "clean", "--workspace"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and junk.is_file()

    assert main([*roots_args(tmp_path), "clean", "--workspace", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "已清理" in out
    assert deliver.is_dir() and not junk.exists()
