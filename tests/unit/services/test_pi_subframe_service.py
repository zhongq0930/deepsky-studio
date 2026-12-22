"""第七期：pi-subframe 批量脚本生成与 --run / --script 覆盖。"""
from __future__ import annotations

import json
from pathlib import Path

from deepsky_studio.adapters.pi import load_subframe_params
from deepsky_studio.app.paths import DataRoots, default_resources
from deepsky_studio.services.pi_subframe_service import PiSubframeService


def make_group(roots, target="M42", slug="HA_600s_g100_bin2",
               device="seestar-s50") -> Path:
    group_dir = roots.grouped / target / device / slug
    group_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 2, "kind": "GROUP_MANIFEST",
        "target": target, "device": device, "slug": slug, "filter": "HA",
        "exposure_s": 600.0, "gain": 100.0, "binning": 2, "total_frames": 3,
    }
    (group_dir / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")
    (group_dir / "approved.txt").write_text("a.fit\nb.fit\n", encoding="utf-8")
    return group_dir


def make_service(tmp_path, runner=None):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    roots.ensure()
    params_path = default_resources() / "pi" / "subframe_defaults.yaml"
    service = PiSubframeService(roots, load_subframe_params(params_path),
                                params_path=params_path, runner=runner)
    return service, roots


def test_batch_generates_one_script_for_all_groups(tmp_path):
    service, roots = make_service(tmp_path)
    first = make_group(roots, "M42")
    second = make_group(roots, "M31", slug="OIII_300s_g100_bin1")

    report = service.run(all_groups=True)

    assert report.ok
    assert report.counts["GENERATED_GROUPS"] == 2
    batch = roots.pi / "subframe"
    script = batch / "subframe_all.js"
    content = script.read_text(encoding="utf-8")
    assert "待实机验证" in content
    assert "M42" in content and "M31" in content
    assert str(first / "subframe.csv") in content
    assert str(second / "subframe.csv") in content
    assert (batch / "run_subframe_all.bat").is_file()
    # 批量模式不要求逐组脚本
    assert not (first / "subframe.js").exists()


def test_batch_run_requires_each_group_csv(tmp_path):
    group_dirs = []

    def runner(argv, timeout):
        for group_dir in group_dirs:
            (group_dir / "subframe.csv").write_text("File,Status\na.fit,1\n",
                                                    encoding="utf-8")
        return 0

    service, roots = make_service(tmp_path, runner=runner)
    group_dirs.append(make_group(roots, "M42"))
    group_dirs.append(make_group(roots, "M31", slug="OIII_300s_g100_bin1"))

    report = service.run(all_groups=True, execute=True)

    assert report.ok
    assert report.counts["DONE"] == 2
    assert report.batch["status"] == "DONE"
    assert all((Path(record["csv"]).is_file()) for record in report.groups)


def test_batch_missing_csv_marks_failed(tmp_path):
    service, roots = make_service(tmp_path, runner=lambda argv, timeout: 0)
    make_group(roots, "M42")

    report = service.run(all_groups=True, execute=True)

    assert not report.ok
    assert report.counts["FAILED"] == 1
    assert report.results[0]["status"] == "FAILED"
    assert "subframe.csv" in report.errors[0]


def test_per_group_fallback_and_script_override(tmp_path):
    service, roots = make_service(tmp_path)
    group_dir = make_group(roots, "M42")

    service.run()
    assert (group_dir / "subframe.js").is_file()
    assert (group_dir / "run_subframe.bat").is_file()

    custom = tmp_path / "my_screen.js"
    custom.write_text("// 用户自己的筛片脚本\n", encoding="utf-8")
    service.run(script=custom)
    assert "用户自己的筛片脚本" in (group_dir / "subframe.js").read_text(encoding="utf-8")
