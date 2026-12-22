"""可配置数据根：统一一棵树（第一期约定）。

    <data_root>/
      library.db
      plans/
      profiles/
      rules/
      targets/<目标>/sessions/<夜>_<机身>/
      stacks/
      finals/
      deliver/plans/
      deliver/reports/
      logs/
      _inbox/
      quarantine/

数据根可在 CLI 用 --data-root 指定，或设置 DEEPSKY_DATA_ROOT；默认当前目录下
.deepsky-studio。素材仍按引用入库，不复制原始文件。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_ENV_VAR = "DEEPSKY_DATA_ROOT"
_DEFAULT_DIRNAME = ".deepsky-studio"
_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')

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
    root: Path

    @classmethod
    def resolve(cls, data_root: str | Path | None = None) -> "DataRoots":
        return cls(Path(data_root) if data_root else default_data_root())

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
    def targets(self) -> Path:
        return self.root / "targets"

    @property
    def stacks(self) -> Path:
        return self.root / "stacks"

    @property
    def finals(self) -> Path:
        return self.root / "finals"

    @property
    def deliver(self) -> Path:
        return self.root / "deliver"

    @property
    def grouped(self) -> Path:
        """分组产物根（第三期：deliver/grouped/<目标>/<机身>/<分组>/）。"""
        return self.deliver / "grouped"

    @property
    def pi(self) -> Path:
        """PI 批次根（第三期：deliver/pi/<机身>/）。"""
        return self.deliver / "pi"

    @property
    def mosaic(self) -> Path:
        """马赛克产物根（第三期：deliver/mosaic/<目标>/）。"""
        return self.deliver / "mosaic"

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def inbox(self) -> Path:
        return self.root / "_inbox"

    @property
    def quarantine(self) -> Path:
        return self.root / "quarantine"

    def target_dir(self, target: str) -> Path:
        return self.targets / _safe_component(target)

    def session_dir(self, target: str, night: str, device: str) -> Path:
        return self.target_dir(target) / "sessions" / f"{_safe_component(night)}_{_safe_component(device)}"

    def ensure(self) -> list[Path]:
        """创建固定目录树；目标 session 目录按需创建。返回本次确保的目录列表。"""
        dirs = [
            self.root, self.plans, self.profiles, self.rules, self.targets,
            self.stacks, self.finals, self.deliver / "plans", self.deliver / "reports",
            self.grouped, self.pi, self.mosaic,
            self.logs, self.inbox, self.quarantine,
        ]
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
        return dirs

    def ensure_session_dir(self, target: str, night: str, device: str) -> Path:
        d = self.session_dir(target, night, device)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def as_dict(self) -> dict[str, str]:
        return {
            "root": str(self.root),
            "library_db": str(self.library_db),
            "plans": str(self.plans),
            "profiles": str(self.profiles),
            "rules": str(self.rules),
            "targets": str(self.targets),
            "stacks": str(self.stacks),
            "finals": str(self.finals),
            "deliver": str(self.deliver),
            "grouped": str(self.grouped),
            "pi": str(self.pi),
            "mosaic": str(self.mosaic),
            "logs": str(self.logs),
            "inbox": str(self.inbox),
            "quarantine": str(self.quarantine),
        }
