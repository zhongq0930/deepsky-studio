"""可配置数据根（第十二期：主链路只有 源目录 + vault）。

    <vault_root>/                   唯一长期保存素材的根（云同步）
      targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<gain>_b<bin>/  整理后的组目录
      targets/<目标>/<机身>/<天文夜>/               第十期布局（组目录的父层，仍可读）
      targets/<目标>/sessions/<夜>_<机身>/           旧布局，只读兼容（layout migrate）
      targets/<目标>/stacks/                        该目标的 PI master（archive 归档）
      targets/screen/                              筛片输入/结果 CSV
      finals/                                     成品
      deliver/pi/                                 WBPP 账本与批次输出（可选高级入口）
      logs/  library.db 等

    <workspace_root>/               兼容字段：主链路不再使用；未配置时回落到 vault。
      deliver/  stacks/  ...

主链路（整理 / 筛片 / 回填 / 进度）只依赖 vault：源目录由用户每次选择。
`workspace_root` 保留给可选的 group / pi 高级入口，旧配置可继续存在但不影响主链路。
路径解析统一走本模块：FrameLocation 负责把 DB 里的 vault_path / workspace_path
解析成实际文件与 storage_state（VAULT/WORKSPACE/BOTH/MISSING/DELETED）。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_ENV_VAR = "DEEPSKY_DATA_ROOT"
_ENV_VAULT = "DEEPSKY_VAULT_ROOT"
_ENV_WORKSPACE = "DEEPSKY_WORKSPACE_ROOT"
_DEFAULT_DIRNAME = ".deepsky-studio"
_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')

STORAGE_STATES = ("VAULT", "WORKSPACE", "BOTH", "MISSING", "DELETED")

# src/deepsky_studio/app/paths.py → parents[3] = 项目根
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def default_resources() -> Path:
    return PROJECT_ROOT / "resources"


def _safe_component(name: str) -> str:
    cleaned = _BAD_NAME_CHARS.sub("_", str(name)).strip(" .")
    return cleaned or "_"


def default_data_root() -> Path:
    return Path(os.environ.get(_ENV_VAR) or (Path.cwd() / _DEFAULT_DIRNAME))


@dataclass(frozen=True)
class DataRoots:
    """元数据根 + 素材双根。

    root 保存 library.db / plans / profiles / rules / logs 等本地元数据；
    vault_root 是云同步目录（长期素材），workspace_root 是本地临时工作区。
    两者缺省都等于 root，保证旧命令与旧数据无需改动。
    """

    root: Path
    _vault_root: Path | None = None
    _workspace_root: Path | None = None

    @classmethod
    def resolve(cls, data_root: str | Path | None = None,
                vault_root: str | Path | None = None,
                workspace_root: str | Path | None = None) -> "DataRoots":
        root = Path(data_root) if data_root else default_data_root()
        vault = Path(vault_root) if vault_root else (
            Path(os.environ[_ENV_VAULT]) if os.environ.get(_ENV_VAULT) else None)
        workspace = Path(workspace_root) if workspace_root else (
            Path(os.environ[_ENV_WORKSPACE]) if os.environ.get(_ENV_WORKSPACE) else None)
        return cls(root, vault, workspace)

    @property
    def vault_root(self) -> Path:
        return self._vault_root or self.root

    @property
    def workspace_root(self) -> Path:
        return self._workspace_root or self.root

    # --- 元数据目录（root） ---
    @property
    def library_db(self) -> Path:
        return self.root / "library.db"

    @property
    def plans(self) -> Path:
        return self.root / "plans"

    @property
    def profiles(self) -> Path:
        return self.root / "profiles"

    @property
    def rules(self) -> Path:
        return self.root / "rules"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def inbox(self) -> Path:
        return self.root / "_inbox"

    @property
    def quarantine(self) -> Path:
        return self.root / "quarantine"

    # --- vault 目录（云同步） ---
    @property
    def targets(self) -> Path:
        """整理后的素材根；organize 只允许在 vault 内建立。"""
        return self.vault_root / "targets"

    @property
    def vault_stacks(self) -> Path:
        """vault 内 master 根的旧位置（兼容读取）。"""
        return self.vault_root / "stacks"

    def target_stacks(self, target: str) -> Path:
        """第十二期：master 默认落在 vault/targets/<目标>/stacks/。"""
        return self.target_dir(target) / "stacks"

    @property
    def screen(self) -> Path:
        """筛片输入/结果 CSV（放在整理目录旁，方便用户直接看到）。"""
        return self.targets / "screen"

    @property
    def finals(self) -> Path:
        return self.vault_root / "finals"

    # --- workspace 目录（本地临时） ---
    @property
    def deliver(self) -> Path:
        return self.workspace_root / "deliver"

    @property
    def grouped(self) -> Path:
        """分组产物根（第七期：workspace/deliver/grouped，不写 vault）。"""
        return self.deliver / "grouped"

    @property
    def pi(self) -> Path:
        """WBPP 账本与批次输出的默认根（第十二期：在 vault 内，不依赖 workspace）。"""
        return self.vault_root / "deliver" / "pi"

    @property
    def mosaic(self) -> Path:
        """马赛克产物根（workspace/deliver/mosaic/<目标>/）。"""
        return self.deliver / "mosaic"

    @property
    def stacks(self) -> Path:
        """PI master 的本地输出根（workspace/stacks），由 archive 归档到 vault。"""
        return self.workspace_root / "stacks"

    def target_dir(self, target: str) -> Path:
        return self.targets / _safe_component(target)

    def session_dir(self, target: str, night: str, device: str) -> Path:
        """第十期布局：targets/<目标>/<机身>/<天文夜>/（组目录的父层）。"""
        return (self.target_dir(target) / _safe_component(device)
                / _safe_component(night))

    def group_dir(self, target: str, night: str, device: str, group: str) -> Path:
        """第十二期布局：targets/<目标>/<机身>/<天文夜>/<组目录>/。"""
        return self.session_dir(target, night, device) / _safe_component(group)

    def ensure_group_dir(self, target: str, night: str, device: str,
                         group: str) -> Path:
        d = self.group_dir(target, night, device, group)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def resolve_group_dir(self, target: str, night: str, device: str,
                          group: str) -> Path:
        """路径解析兼容三种布局：目标/机身/夜/组 → 目标/机身/夜 → sessions/夜_机身。"""
        new = self.group_dir(target, night, device, group)
        if new.exists():
            return new
        parent = self.resolve_session_dir(target, night, device)
        candidate = parent / _safe_component(group)
        return candidate if candidate.exists() else new

    def legacy_session_dir(self, target: str, night: str, device: str) -> Path:
        """旧布局（第三~九期）：targets/<目标>/sessions/<夜>_<机身>/，只读兼容。"""
        return (self.target_dir(target) / "sessions"
                / f"{_safe_component(night)}_{_safe_component(device)}")

    def resolve_session_dir(self, target: str, night: str, device: str) -> Path:
        """路径解析兼容新旧布局：新布局存在用新的，否则回落到旧布局。"""
        new = self.session_dir(target, night, device)
        if new.exists():
            return new
        legacy = self.legacy_session_dir(target, night, device)
        return legacy if legacy.exists() else new

    def ensure(self) -> list[Path]:
        """创建固定目录树；目标 session 目录按需创建。返回本次确保的目录列表。"""
        dirs = [
            self.root, self.plans, self.profiles, self.rules, self.logs,
            self.inbox, self.quarantine, self.library_db.parent,
            self.vault_root, self.targets, self.vault_stacks, self.finals,
            self.screen,
            self.workspace_root, self.deliver, self.deliver / "plans",
            self.deliver / "reports",
            self.grouped, self.pi, self.mosaic, self.stacks,
        ]
        unique: list[Path] = []
        for d in dirs:
            if d in unique:
                continue
            unique.append(d)
            d.mkdir(parents=True, exist_ok=True)
        return unique

    def ensure_session_dir(self, target: str, night: str, device: str) -> Path:
        d = self.session_dir(target, night, device)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # --- 双根判定 ---
    def under_vault(self, path: str | Path | None) -> bool:
        return _is_within(path, self.vault_root)

    def under_workspace(self, path: str | Path | None) -> bool:
        return _is_within(path, self.workspace_root)

    def classify(self, path: str | Path | None) -> str:
        """把任意路径归到 VAULT / WORKSPACE / BOTH / OTHER。"""
        if not path:
            return "OTHER"
        in_vault = self.under_vault(path)
        in_workspace = self.under_workspace(path)
        if in_vault and in_workspace:
            return "BOTH"
        if in_vault:
            return "VAULT"
        if in_workspace:
            return "WORKSPACE"
        return "OTHER"

    def as_dict(self) -> dict[str, str]:
        return {
            "root": str(self.root),
            "vault_root": str(self.vault_root),
            "workspace_root": str(self.workspace_root),
            "library_db": str(self.library_db),
            "plans": str(self.plans),
            "profiles": str(self.profiles),
            "rules": str(self.rules),
            "targets": str(self.targets),
            "stacks": str(self.stacks),
            "vault_stacks": str(self.vault_stacks),
            "finals": str(self.finals),
            "deliver": str(self.deliver),
            "grouped": str(self.grouped),
            "pi": str(self.pi),
            "mosaic": str(self.mosaic),
            "logs": str(self.logs),
            "inbox": str(self.inbox),
            "quarantine": str(self.quarantine),
        }


def _is_within(path: str | Path | None, root: Path) -> bool:
    if not path:
        return False
    try:
        Path(path).resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def storage_state_for(vault_path: str | Path | None,
                      workspace_path: str | Path | None,
                      deleted: bool = False) -> str:
    """按文件实际存在情况得出 storage_state（不看 DB 旧值）。"""
    if deleted:
        return "DELETED"
    vault_ok = bool(vault_path) and Path(vault_path).is_file()
    workspace_ok = bool(workspace_path) and Path(workspace_path).is_file()
    if vault_ok and workspace_ok:
        return "BOTH"
    if vault_ok:
        return "VAULT"
    if workspace_ok:
        return "WORKSPACE"
    return "MISSING"


@dataclass(frozen=True)
class FrameLocation:
    """一帧的实际位置（DB 路径 → 磁盘事实）。

    DELETED 表示 DB 已标记删除，文件不再参与分组、进度与缺口计算。
    """

    vault: Path | None
    workspace: Path | None
    state: str

    @classmethod
    def from_row(cls, row) -> "FrameLocation":
        """row 可为 sqlite3.Row 或 dict；缺字段时回落到 file_path。"""
        data = dict(row)
        raw_state = str(data.get("storage_state") or "").upper()
        legacy = data.get("file_path")
        vault_raw = data.get("vault_path") or (
            legacy if raw_state in ("", "VAULT") else None)
        workspace_raw = data.get("workspace_path")

        if raw_state == "DELETED":
            return cls(_as_path(vault_raw), _as_path(workspace_raw), "DELETED")
        state = storage_state_for(vault_raw, workspace_raw)
        return cls(_as_path(vault_raw), _as_path(workspace_raw), state)

    @property
    def deleted(self) -> bool:
        return self.state == "DELETED"

    def existing_files(self) -> list[Path]:
        """去重后的现存文件（vault 在前）。"""
        files = [p for p in (self.vault, self.workspace) if p is not None and p.is_file()]
        unique: list[Path] = []
        for path in files:
            if path not in unique:
                unique.append(path)
        return unique

    def effective(self) -> Path | None:
        files = self.existing_files()
        return files[0] if files else (self.vault or self.workspace)


def _as_path(value) -> Path | None:
    text = str(value) if value else ""
    return Path(text) if text else None


def storage_columns(path: str | Path, roots: DataRoots) -> tuple[str | None, str | None]:
    """导入单帧时决定写 vault_path 还是 workspace_path。"""
    kind = roots.classify(path)
    text = str(path)
    if kind == "WORKSPACE":
        return None, text
    return text, None
