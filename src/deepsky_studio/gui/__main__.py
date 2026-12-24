"""GUI 入口：python -m deepsky_studio.gui [--data-root DIR] [--vault-root DIR]
[--workspace-root DIR] [--resources DIR]。"""
from __future__ import annotations

import argparse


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

    roots = DataRoots.resolve(args.data_root, vault_root=args.vault_root,
                              workspace_root=args.workspace_root)
    roots.ensure()
    container = build_container(roots.library_db, resources_dir=args.resources,
                                roots=roots)
    return run_gui(container)


if __name__ == "__main__":
    raise SystemExit(main())
