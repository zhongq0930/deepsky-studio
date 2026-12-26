"""0.6.1：发布物只有 `deepsky` 一个入口，核心命令不 import Qt。"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from deepsky_studio import __version__
from deepsky_studio.cli.main import build_parser, main

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _pyproject() -> dict:
    tomllib = pytest.importorskip("tomllib")
    path = PROJECT_ROOT / "pyproject.toml"
    if not path.is_file():
        pytest.skip("不在仓库根运行，跳过打包元数据检查")
    return tomllib.loads(path.read_text(encoding="utf-8"))


def test_only_deepsky_script_is_published():
    data = _pyproject()
    assert data["project"]["scripts"] == {"deepsky": "deepsky_studio.cli.main:main"}


def test_core_dependencies_do_not_require_pyside6():
    data = _pyproject()
    core = data["project"]["dependencies"]
    assert not any("PySide6" in dep for dep in core)
    assert any("PySide6" in dep for dep in data["project"]["optional-dependencies"]["gui"])


def test_no_gui_subcommand_exposed():
    parser = build_parser()
    subparsers = [
        action for action in parser._actions
        if getattr(action, "choices", None) and "verify" in action.choices
    ]
    assert subparsers, "顶层子命令解析器缺失"
    choices = set(subparsers[0].choices)
    assert "gui" not in choices
    assert {"verify", "import", "organize", "site", "cloud", "screen"} <= choices


def test_main_without_args_prints_help(capsys):
    code = main([])
    captured = capsys.readouterr()
    assert code == 0
    assert "usage" in captured.out.lower()
    assert not re.search(r"\bgui\b", captured.out, re.IGNORECASE)
    assert captured.err == ""


def test_packaging_targets_only_deepsky_entry():
    spec = (PROJECT_ROOT / "packaging" / "deepsky_studio.spec").read_text(encoding="utf-8")
    assert "deepsky_studio.gui" not in spec
    assert spec.count('name="deepsky"') == 1
    assert "PySide6" in spec          # 明确排除，不进依赖图

    script = (PROJECT_ROOT / "packaging" / "build_windows.bat").read_text(encoding="utf-8")
    assert 'pip install -e ".[imaging]"' in script
    assert "[imaging,gui]" not in script
    assert "deepsky-gui.exe" in script  # 只作为构建后的产物校验
    assert "exit /b 1" in script


_BLOCK_QT = textwrap.dedent(
    """
    import sys, importlib.abc

    class Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name in {"PySide6", "shiboken6"} or name.startswith("PySide6."):
                raise ImportError("PySide6 未安装（模拟核心安装）")
            return None

    sys.meta_path.insert(0, Blocker())
    sys.path.insert(0, sys.argv[1])

    from deepsky_studio.cli.main import main

    rc = main([])
    command_rc = main(["verify", "--data-root", sys.argv[2], "--json"])
    loaded = sorted(m for m in sys.modules
                    if m in {"PySide6", "shiboken6"} or m.startswith("PySide6."))
    print("RC", rc, command_rc)
    print("QT", loaded)
    """
)


def test_core_cli_runs_without_pyside6(tmp_path):
    script = tmp_path / "no_qt.py"
    script.write_text(_BLOCK_QT, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PROJECT_ROOT / "src")
    completed = subprocess.run(
        [sys.executable, str(script), str(PROJECT_ROOT / "src"), str(tmp_path / "data")],
        capture_output=True, text=True, env=env, timeout=180,
    )
    assert completed.returncode == 0, completed.stderr
    assert "RC 0 0" in completed.stdout
    assert "QT []" in completed.stdout
    assert '"ok": true' in completed.stdout.lower()


def test_core_dependencies_do_not_require_requests():
    data = _pyproject()
    core = data["project"]["dependencies"]
    assert not any(dep.lower().startswith("requests") for dep in core)
    assert any(dep.lower().startswith("requests")
               for dep in data["project"]["optional-dependencies"]["cloud"])


def test_version_is_0_7_1():
    assert __version__ == "0.7.1"
