"""第七期：vault / workspace 双根与帧位置解析。"""
from __future__ import annotations

from deepsky_studio.app.paths import (
    DataRoots,
    FrameLocation,
    storage_columns,
    storage_state_for,
)


def test_dual_roots_map_targets_to_vault_and_deliver_to_workspace(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    roots.ensure()

    assert roots.targets == tmp_path / "vault" / "targets"
    assert roots.vault_stacks == tmp_path / "vault" / "stacks"
    assert roots.grouped == tmp_path / "ws" / "deliver" / "grouped"
    assert roots.pi == tmp_path / "vault" / "deliver" / "pi"
    assert roots.stacks == tmp_path / "ws" / "stacks"
    assert roots.library_db == tmp_path / "data" / "library.db"
    assert roots.targets.is_dir() and roots.grouped.is_dir() and roots.stacks.is_dir()


def test_defaults_fall_back_to_data_root(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data")
    assert roots.vault_root == roots.root == tmp_path / "data"
    assert roots.workspace_root == roots.root
    assert roots.grouped == tmp_path / "data" / "deliver" / "grouped"


def test_classify_and_storage_columns(tmp_path):
    roots = DataRoots.resolve(tmp_path / "data", vault_root=tmp_path / "vault",
                              workspace_root=tmp_path / "ws")
    vault_file = tmp_path / "vault" / "targets" / "M42" / "a.fit"
    ws_file = tmp_path / "ws" / "deliver" / "a.fit"
    for path in (vault_file, ws_file):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    assert roots.classify(vault_file) == "VAULT"
    assert roots.classify(ws_file) == "WORKSPACE"
    assert storage_columns(vault_file, roots) == (str(vault_file), None)
    assert storage_columns(ws_file, roots) == (None, str(ws_file))


def test_storage_state_and_frame_location(tmp_path):
    vault_file = tmp_path / "vault" / "a.fit"
    ws_file = tmp_path / "ws" / "a.fit"
    for path in (vault_file, ws_file):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    assert storage_state_for(vault_file, None) == "VAULT"
    assert storage_state_for(None, ws_file) == "WORKSPACE"
    assert storage_state_for(vault_file, ws_file) == "BOTH"
    assert storage_state_for(None, None) == "MISSING"
    assert storage_state_for(vault_file, ws_file, deleted=True) == "DELETED"

    location = FrameLocation.from_row({
        "vault_path": str(vault_file), "workspace_path": str(ws_file),
        "file_path": str(vault_file), "storage_state": "BOTH",
    })
    assert location.state == "BOTH"
    assert location.existing_files() == [vault_file, ws_file]

    deleted = FrameLocation.from_row({
        "vault_path": str(vault_file), "workspace_path": None,
        "file_path": str(vault_file), "storage_state": "DELETED",
    })
    assert deleted.deleted and deleted.state == "DELETED"
