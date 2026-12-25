"""GUI 入口：python -m deepsky_studio.gui [--data-root DIR] [--vault-root DIR]
[--workspace-root DIR] [--resources DIR]。

未给 --data-root 时可用环境变量 `DEEPSKY_GUI_CONFIG` 指定 GUI 的配置/数据根，
便于隔离首启向导与多套配置（测试与临时试跑都用它）。
"""
from __future__ import annotations

import argparse
import os


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="deepsky-gui")
    parser.add_argument("--data-root", default=None)
    parser.add_argument("--vault-root", default=None)
    parser.add_argument("--workspace-root", default=None)
    parser.add_argument("--resources", default=None)
    args = parser.parse_args(argv)

    from ..app.composition import build_container
    from ..app.paths import DataRoots
    from .app import run_gui

    data_root = args.data_root or os.environ.get("DEEPSKY_GUI_CONFIG") or None
    roots = DataRoots.resolve(data_root, vault_root=args.vault_root,
                              workspace_root=args.workspace_root)
    roots.ensure()
    container = build_container(roots.library_db, resources_dir=args.resources,
                                roots=roots)
    return run_gui(container)


if __name__ == "__main__":
    raise SystemExit(main())
