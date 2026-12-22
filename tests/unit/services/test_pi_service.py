"""第三期：pi 批次 dry-run、执行、预期输出判定、断点续跑。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepsky_studio.app.paths import DataRoots
from deepsky_studio.domain.pi import ParamError, parse_params
from deepsky_studio.services.pi_service import PiService

PARAMS = {
    "schema_version": 1,
    "defaults": {"timeout_s": 30, "max_attempts": 2},
    "devices": {
        "seestar-s50": {
            "executable": "PixInsight",
            "arguments": ["-r={output_dir}/wbpp.js", "--filter={filter}"],
            "output_dir": "{data_root}/deliver/pi/{device}/{target}/{group}",
            "expected_outputs": ["{output_dir}/master/master_{filter}.xisf"],
        },
    },
}


def group_manifest(tmp_path: Path, device="seestar-s50", target="M42",
                   slug="HA_600s_g100_bin2") -> Path:
    grouped = tmp_path / "data" / "deliver" / "grouped" / target / device / slug
    grouped.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1, "kind": "GROUP_MANIFEST",
        "target": target, "device": device, "filter": "HA",
        "exposure_s": 600.0, "gain": 100.0, "binning": 2,
        "slug": slug, "total_frames": 3,
    }
    (grouped / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")
    return grouped


def make_service(tmp_path: Path, runner=None) -> PiService:
    roots = DataRoots.resolve(tmp_path / "data")
    roots.ensure()
    return PiService(roots, parse_params(PARAMS), runner=runner)


def output_path(roots, target="M42", slug="HA_600s_g100_bin2") -> Path:
    return roots.root / "deliver" / "pi" / "seestar-s50" / target / slug / "master" / "master_HA.xisf"


def test_dry_run_lists_commands_without_writing_ledger(tmp_path):
    group_manifest(tmp_path)
    service = make_service(tmp_path)
    report = service.run(dry_run=True)
    assert report.dry_run and len(report.planned) == 1
    entry = report.planned[0]
    assert entry["device"] == "seestar-s50"
    assert entry["argv"][0] == "PixInsight"
    assert not Path(report.ledger_paths[0]).exists()


def test_run_marks_done_when_expected_output_exists(tmp_path):
    group_manifest(tmp_path)
    expected = output_path(DataRoots.resolve(tmp_path / "data"))

    def runner(argv, timeout):
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_text("ok", encoding="utf-8")
        return 0

    service = make_service(tmp_path, runner=runner)
    report = service.run(dry_run=False)
    assert report.counts["DONE"] == 1
    assert report.results[0]["status"] == "DONE"

    ledger = json.loads(Path(report.ledger_paths[0]).read_text(encoding="utf-8"))
    assert ledger["entries"][0]["status"] == "DONE"
    assert ledger["entries"][0]["attempts"] == 1


def test_missing_expected_output_marks_failed_and_retry(tmp_path):
    group_manifest(tmp_path)
    expected = output_path(DataRoots.resolve(tmp_path / "data"))

    service = make_service(tmp_path, runner=lambda argv, timeout: 0)
    report = service.run(dry_run=False)
    assert report.counts["FAILED"] == 1
    assert "预期输出缺失" in report.results[0]["error"]

    def runner(argv, timeout):
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_text("ok", encoding="utf-8")
        return 0

    retry_service = make_service(tmp_path, runner=runner)
    retry = retry_service.run(dry_run=False, retry_failed=True)
    assert retry.counts["DONE"] == 1
    entry = retry.results[0]
    assert entry["status"] == "DONE"

    again = retry_service.run(dry_run=False, retry_failed=True)
    assert again.planned == []


def test_nonzero_exit_marks_failed(tmp_path):
    group_manifest(tmp_path)
    service = make_service(tmp_path, runner=lambda argv, timeout: 3)
    report = service.run(dry_run=False)
    assert report.counts["FAILED"] == 1
    assert "退出码 3" in report.results[0]["error"]


def test_unknown_device_params_are_rejected(tmp_path):
    group_manifest(tmp_path, device="s30")
    service = make_service(tmp_path)
    with pytest.raises(ParamError):
        service.run(dry_run=True)
