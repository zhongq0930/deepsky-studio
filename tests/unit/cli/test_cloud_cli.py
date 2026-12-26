"""0.7.0：`deepsky cloud` 单入口、数据根落点与可选依赖提示。"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

from deepsky_studio.cli.main import main

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def test_cloud_without_provider_lists_providers(capsys):
    assert main(["cloud"]) == 0
    out = capsys.readouterr().out
    assert "baidu" in out and "local" in out and "115" in out
    assert ".[cloud]" in out


def test_cloud_unknown_provider(tmp_path, capsys):
    code = main(["--data-root", str(tmp_path / "data"), "cloud", "nope", "scan"])
    assert code == 2
    assert "不支持的网盘" in capsys.readouterr().err


def test_cloud_local_scan_and_plan_use_data_root(tmp_path, capsys):
    source = tmp_path / "photos"
    (source / "sub").mkdir(parents=True)
    (source / "a.bin").write_bytes(b"A" * 64)
    (source / "sub" / "b.bin").write_bytes(b"A" * 64)
    data = tmp_path / "data"

    assert main(["--data-root", str(data), "cloud", "local",
                 "scan", str(source), "--min-size", "0"]) == 0
    db_path = data / "cloud" / "local" / "index.db"
    assert db_path.is_file()

    code = main(["--data-root", str(data), "cloud", "local", "plan", "--min-size", "0"])
    assert code == 0
    plan = data / "cloud" / "local" / "dedupe_plan.csv"
    assert plan.is_file()
    assert "DUPLICATE" in plan.read_text(encoding="utf-8-sig")


def test_cloud_reserved_provider_reports_not_implemented(tmp_path, capsys):
    assert main(["--data-root", str(tmp_path / "data"), "cloud", "115", "scan"]) == 1
    assert "尚未实现" in capsys.readouterr().err


def test_baidu_configure_points_all_paths_under_cloud(tmp_path):
    from deepsky_studio.cloud.providers import baidu

    baidu.configure(tmp_path / "cloud" / "baidu")
    assert baidu.DATA == tmp_path / "cloud" / "baidu"
    assert baidu.DB_FILE == tmp_path / "cloud" / "baidu" / "index.db"
    assert baidu.ENV_FILE == tmp_path / "cloud" / "baidu" / ".env"
    assert baidu.LOCAL_DB_FILE == tmp_path / "cloud" / "local" / "index.db"
    assert baidu.staging.STAGING_DB_FILE == tmp_path / "cloud" / "baidu" / "staging.db"
    assert baidu.REQUIRES == ("requests",)


_BLOCK_REQUESTS = textwrap.dedent(
    """
    import sys, importlib.abc

    class Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name == "requests" or name.startswith("requests."):
                raise ImportError("requests 未安装（模拟未装 cloud 组）")
            return None

    sys.meta_path.insert(0, Blocker())
    sys.path.insert(0, sys.argv[1])

    from deepsky_studio.cli.main import main

    verify_rc = main(["verify", "--data-root", sys.argv[2], "--json"])
    cloud_rc = main(["--data-root", sys.argv[2], "cloud", "baidu", "scan"])
    print("RC", verify_rc, cloud_rc)
    """
)


def test_cloud_baidu_without_requests_reports_hint(tmp_path):
    script = tmp_path / "no_requests.py"
    script.write_text(_BLOCK_REQUESTS, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    completed = subprocess.run(
        [sys.executable, str(script), str(PROJECT_ROOT / "src"), str(tmp_path / "data")],
        capture_output=True, text=True, env=env, timeout=180,
    )
    assert completed.returncode == 0, completed.stderr
    assert "RC 0 2" in completed.stdout
    assert ".[cloud]" in completed.stderr
    assert "requests" in completed.stderr
