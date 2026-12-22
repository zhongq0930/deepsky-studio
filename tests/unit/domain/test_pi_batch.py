"""第三期：WBPP 参数解析、命令生成、型号隔离与账本状态机。"""
from __future__ import annotations

from pathlib import Path

import pytest

from deepsky_studio.domain.pi import (
    Ledger,
    LedgerEntry,
    ParamError,
    PiGroup,
    assert_model_isolation,
    build_command,
    build_commands,
    parse_params,
)

RAW_PARAMS = {
    "schema_version": 1,
    "defaults": {"timeout_s": 120, "max_attempts": 3},
    "devices": {
        "seestar-s50": {
            "executable": "PixInsight",
            "arguments": ["-r={output_dir}/wbpp.js", "--filter={filter}", "--frames={frames}"],
            "output_dir": "{data_root}/deliver/pi/{device}/{target}/{group}",
            "expected_outputs": ["{output_dir}/master/master_{filter}.xisf"],
        },
        "s30": {
            "executable": "PixInsight",
            "arguments": ["-r={output_dir}/wbpp.js"],
            "output_dir": "{data_root}/deliver/pi/{device}/{target}/{group}",
            "expected_outputs": ["{output_dir}/master/{target}.xisf"],
        },
    },
}


def group(device="seestar-s50", target="M42", slug="HA_600s_g100_bin2") -> PiGroup:
    return PiGroup(target=target, device=device, group=slug, filter="HA",
                   binning=2, gain=100.0, exposure_s=600.0, frames=12)


def test_parse_params_reads_devices_and_defaults():
    params = parse_params(RAW_PARAMS)
    assert params.device_ids == ("s30", "seestar-s50")
    profile = params.profile("seestar-s50")
    assert profile.timeout_s == 120 and profile.max_attempts == 3
    assert profile.expected_outputs[0].endswith("{filter}.xisf")


def test_parse_params_rejects_missing_fields():
    broken = {"devices": {"seestar-s50": {"executable": "PixInsight"}}}
    with pytest.raises(ParamError) as exc:
        parse_params(broken)
    assert "缺少字段" in str(exc.value)


def test_build_command_formats_all_placeholders(tmp_path):
    params = parse_params(RAW_PARAMS)
    command = build_command(params, group(), tmp_path)
    assert command.argv[0] == "PixInsight"
    assert command.argv[1] == f"-r={command.output_dir}/wbpp.js"
    assert "--frames=12" in command.argv
    assert command.output_dir == (tmp_path / "deliver" / "pi" / "seestar-s50"
                                  / "M42" / "HA_600s_g100_bin2")
    assert command.expected_outputs[0] == command.output_dir / "master" / "master_HA.xisf"


def test_unknown_placeholder_raises(tmp_path):
    broken = {
        "devices": {"seestar-s50": {
            "executable": "PixInsight",
            "arguments": ["--x={unknown_field}"],
            "output_dir": "{data_root}/deliver/pi/{device}/{target}/{group}",
            "expected_outputs": ["{output_dir}/a.xisf"],
        }},
    }
    with pytest.raises(ParamError) as exc:
        build_command(parse_params(broken), group(), tmp_path)
    assert "未知占位符" in str(exc.value)


def test_model_isolation_rejects_cross_device_arguments(tmp_path):
    mixed = {
        "schema_version": 1,
        "devices": {
            "seestar-s50": {
                "executable": "PixInsight",
                "arguments": ["{data_root}/deliver/pi/s30/{target}"],
                "output_dir": "{data_root}/deliver/pi/{device}/{target}/{group}",
                "expected_outputs": ["{output_dir}/a.xisf"],
            },
            "s30": RAW_PARAMS["devices"]["s30"],
        },
    }
    params = parse_params(mixed)
    with pytest.raises(ParamError) as exc:
        build_commands(params, [group()], tmp_path)
    assert "型号隔离" in str(exc.value)


def test_build_commands_accepts_isolated_devices(tmp_path):
    params = parse_params(RAW_PARAMS)
    commands = build_commands(params, [group(), group(device="s30", target="M31")], tmp_path)
    assert len(commands) == 2
    assert {c.device for c in commands} == {"seestar-s50", "s30"}
    assert_model_isolation(commands, params)


def _entry(slug="g1", max_attempts=2) -> LedgerEntry:
    return LedgerEntry(device="seestar-s50", target="M42", group=slug,
                       argv=("PixInsight",), output_dir="/tmp/out",
                       expected_outputs=("/tmp/out/a.xisf",), max_attempts=max_attempts)


def test_ledger_resume_only_pending_and_retry_failed():
    ledger = Ledger()
    done = ledger.add(_entry("done"))
    ledger.mark_running(done)
    ledger.mark_done(done)

    pending = ledger.add(_entry("pending"))
    attempts = ledger.add(_entry("failed"))

    ledger.mark_running(attempts)
    ledger.mark_failed(attempts, 1, "进程退出码 1", ["/tmp/out/a.xisf"])
    ledger.mark_running(pending)
    ledger.mark_running(pending)

    assert [e.group for e in ledger.pending()] == ["pending"]
    assert {e.group for e in ledger.pending(retry_failed=True)} == {"pending", "failed"}
    assert ledger.counts()["FAILED"] == 1 and ledger.counts()["DONE"] == 1
    assert ledger.find("seestar-s50", "M42", "failed").missing_outputs == ("/tmp/out/a.xisf",)


def test_ledger_add_dedupes_and_keeps_state():
    ledger = Ledger()
    entry = ledger.add(_entry())
    ledger.mark_running(entry)
    ledger.mark_done(entry)

    again = ledger.add(_entry())
    assert again is entry
    assert again.status == "DONE"
    assert ledger.counts()["DONE"] == 1
