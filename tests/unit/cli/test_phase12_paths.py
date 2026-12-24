"""第十二期：CLI path check / rebase / undo。"""
from __future__ import annotations

import shutil

import pytest

from deepsky_studio.cli.main import main


def roots_args(tmp_path):
    return ["--data-root", str(tmp_path / "data"),
            "--vault-root", str(tmp_path / "vault")]


def test_path_check_fails_when_db_exists_but_vault_missing(tmp_path, capsys):
    vault = tmp_path / "vault"
    assert main(["verify", *roots_args(tmp_path)]) == 0
    assert vault.is_dir()
    shutil.rmtree(vault)

    assert main(["path", "check", *roots_args(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "数据库" in out and "vault" in out
    assert "不会自动新建空 vault" in out
    assert not vault.exists()          # 检查本身不得创建空 vault


def test_path_check_fresh_install_passes(tmp_path, capsys):
    assert main(["path", "check", *roots_args(tmp_path)]) == 0
    assert "尚未创建" in capsys.readouterr().out
    assert not (tmp_path / "vault").exists()


def test_path_rebase_dry_run_apply_and_undo(tmp_path, capsys):
    vault = tmp_path / "vault"
    assert main(["verify", *roots_args(tmp_path)]) == 0
    moved = tmp_path / "vault-moved"
    vault.rename(moved)

    assert main(["path", "rebase", *roots_args(tmp_path),
                 "--old", str(vault), "--new", str(moved)]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "命中 session 0 条" in out

    assert main(["path", "rebase", *roots_args(tmp_path),
                 "--old", str(vault), "--new", str(moved), "--yes"]) == 0
    out = capsys.readouterr().out
    assert "已更新数据库" in out
    journals = list((tmp_path / "data" / "logs").glob("path-rebase-*.jsonl"))
    assert len(journals) == 1

    assert main(["path", "undo", *roots_args(tmp_path),
                 "--journal", str(journals[0])]) == 0
    assert "已回滚重新定位" in capsys.readouterr().out


def test_path_rebase_requires_old_and_new(tmp_path):
    assert main(["verify", *roots_args(tmp_path)]) == 0
    with pytest.raises(SystemExit):
        main(["path", "rebase", *roots_args(tmp_path)])
