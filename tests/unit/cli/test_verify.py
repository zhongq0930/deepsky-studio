"""CLI verify 与数据根目录树测试。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsky_studio.app.environment import bitness_warning, python_bits
from deepsky_studio.app.paths import DataRoots
from deepsky_studio.cli.main import main


def test_verify_creates_tree_and_database(tmp_path, capsys):
    code = main(["verify", "--data-root", str(tmp_path), "--json"])
    assert code == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["python_bits"] in (32, 64)
    assert payload["schema_version"] == 9
    assert payload["applied_migrations"] == [1, 2, 3, 4, 5, 6, 7, 9]
    assert all(payload["resources"].values())
    assert all(payload["schema"].values())

    root = Path(payload["data_root"])
    assert (root / "library.db").is_file()
    for name in ("plans", "profiles", "rules", "targets", "stacks", "finals",
                 "deliver/plans", "deliver/reports", "logs", "_inbox", "quarantine"):
        assert (root / name).is_dir(), name


def test_verify_reports_missing_resources(tmp_path, capsys):
    empty = tmp_path / "empty-resources"
    empty.mkdir()
    code = main(["verify", "--data-root", str(tmp_path / "data"),
                 "--resources", str(empty), "--json"])
    assert code == 1

    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert not any(payload["resources"].values())


def test_global_data_root_option_before_subcommand(tmp_path, capsys):
    code = main(["--data-root", str(tmp_path), "verify", "--json"])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_data_roots_session_dir_layout(tmp_path):
    roots = DataRoots.resolve(tmp_path)
    roots.ensure()
    session = roots.ensure_session_dir("M 42", "2026-10-13", "seestar-s50")
    assert session == tmp_path / "targets" / "M 42" / "seestar-s50" / "2026-10-13"
    assert session.is_dir()


def test_plan_parser_defaults_to_dry_run():
    from deepsky_studio.cli.main import build_parser
    args = build_parser().parse_args(["plan", "--week", "2026-12-14"])
    assert args.apply is False
    assert args.device == "seestar-s50"


def test_python_bits_reports_current_interpreter():
    assert python_bits() in (32, 64)
    if python_bits() == 64:
        assert bitness_warning() == ""


def test_bitness_warning_for_32bit(monkeypatch):
    import deepsky_studio.app.environment as environment

    monkeypatch.setattr(environment.sys, "maxsize", 2**31 - 1)
    assert environment.python_bits() == 32
    assert "32 位" in environment.bitness_warning()
    assert "64 位" in environment.bitness_warning()


def test_verify_json_warns_on_32bit(tmp_path, capsys, monkeypatch):
    import deepsky_studio.app.environment as environment

    monkeypatch.setattr(environment.sys, "maxsize", 2**31 - 1)
    code = main(["verify", "--data-root", str(tmp_path), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["python_bits"] == 32
    assert "32 位" in payload["bitness_warning"]


def test_channels_csv_export(tmp_path):
    from deepsky_studio.cli.main import write_channels_csv
    out = write_channels_csv([{
        "target_id": 1, "designation": "M42", "common_name": "猎户座大星云",
        "channel": "HA", "ideal_h": 2.0, "accumulated_h": 0.5,
        "gap_minutes": 90.0, "last_shot_date": "2026-12-18",
        "ideal_source": "USER", "note": None,
    }], tmp_path / "channels.csv")
    text = out.read_text(encoding="utf-8-sig")
    assert "target_id,designation" in text
    assert "M42" in text and "HA" in text
