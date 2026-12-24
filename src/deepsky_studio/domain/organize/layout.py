"""素材落位规则（纯函数，零 IO）。

目录约定（第十二期：主链路直接按组落盘）：

    <vault_root>/targets/<目标>/<机身>/<天文夜>/<滤镜>_<曝光>s_g<gain>_b<bin>/<原文件名>

机身与天文夜必须是独立层级，不得拼成 `<夜>_<机身>`。缺失滤镜/gain/bin 归一成
`UNKNOWN`/`0`/`1`。旧布局 `targets/<目标>/<机身>/<夜>/`（第十期）与
`targets/<目标>/sessions/<夜>_<机身>/`（第三~九期）仍可读，由
`services/layout_service` 的 `deepsky layout migrate` 迁到新布局。
这里只产出移动计划；执行、日志与回滚由 services/organize_service 负责。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..grouping.keys import group_slug
from ..model.scan import ScannedFrame

_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
UNKNOWN_DEVICE = "unknown-device"
UNKNOWN_TARGET = "UNKNOWN"
UNKNOWN_NIGHT = "UNKNOWN_NIGHT"


def safe_component(name: object) -> str:
    """把任意名字清洗成单层目录名（去掉路径分隔符与非法字符）。"""
    cleaned = _BAD_NAME_CHARS.sub("_", str(name or "")).strip(" .")
    return cleaned or "_"


def normalize_device(value: object) -> str:
    """机身标签归一：转小写、空白转连字符；空值归 unknown-device。"""
    text = " ".join(str(value or "").strip().split()).lower()
    text = re.sub(r"\s+", "-", text)
    text = _BAD_NAME_CHARS.sub("_", text).strip(" -._")
    return text or UNKNOWN_DEVICE


def group_dir(root: str | Path, target: str, night: str, device: str,
              group: str) -> Path:
    """组目录：目标/机身/夜/组（机身与夜各自独立层级）。"""
    return (session_dir(root, target, night, device)
            / safe_component(group))


def session_dir(root: str | Path, target: str, night: str, device: str) -> Path:
    """夜目录：目标/机身/夜（夜是机身下的独立子层）。"""
    return (Path(root) / "targets" / safe_component(target)
            / safe_component(normalize_device(device)) / safe_component(night))


def legacy_session_dir(root: str | Path, target: str, night: str,
                       device: str) -> Path:
    """旧布局：目标/sessions/夜_机身（只读兼容，迁移时用）。"""
    return (Path(root) / "targets" / safe_component(target) / "sessions"
            / f"{safe_component(night)}_{safe_component(device)}")


def slug_for(frame: ScannedFrame) -> str:
    return group_slug(frame.filter, frame.exposure_s, frame.gain, frame.binning)


def destination_for(root: str | Path, frame: ScannedFrame) -> Path:
    target = frame.target or UNKNOWN_TARGET
    night = frame.night or UNKNOWN_NIGHT
    device = normalize_device(frame.device)
    return group_dir(root, target, night, device, slug_for(frame)) / Path(frame.path).name


@dataclass(frozen=True)
class MoveAction:
    source: Path
    destination: Path
    target: str
    night: str
    device: str
    group: str = ""
    size_bytes: int = 0

    def as_dict(self) -> dict:
        return {
            "source": str(self.source),
            "destination": str(self.destination),
            "target": self.target,
            "night": self.night,
            "device": self.device,
            "group": self.group,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "MoveAction":
        return cls(
            source=Path(data["source"]), destination=Path(data["destination"]),
            target=str(data.get("target") or ""), night=str(data.get("night") or ""),
            device=str(data.get("device") or ""),
            group=str(data.get("group") or ""),
            size_bytes=int(data.get("size_bytes") or 0),
        )


@dataclass
class OrganizePlan:
    root: Path
    actions: list[MoveAction] = field(default_factory=list)
    duplicates: list[tuple[MoveAction, str]] = field(default_factory=list)
    conflicts: list[tuple[MoveAction, str]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.actions)

    @property
    def has_work(self) -> bool:
        return bool(self.actions)

    def counts(self) -> dict:
        return {
            "move": len(self.actions),
            "duplicate": len(self.duplicates),
            "conflict": len(self.conflicts),
            "skipped": len(self.skipped),
        }

    def as_dict(self) -> dict:
        return {
            "data_root": str(self.root),
            "counts": self.counts(),
            "actions": [a.as_dict() for a in self.actions],
            "duplicates": [{"action": a.as_dict(), "reason": r} for a, r in self.duplicates],
            "conflicts": [{"action": a.as_dict(), "reason": r} for a, r in self.conflicts],
            "skipped": [{"path": str(p), "reason": r} for p, r in self.skipped],
        }


def build_plan(frames: list[ScannedFrame], root: str | Path,
               source_root: str | Path | None = None) -> OrganizePlan:
    """按目标/机身/夜/组生成落位计划；重名同尺寸算重复，异尺寸算冲突。"""
    root_path = Path(root)
    plan = OrganizePlan(root=root_path)
    by_destination: dict[Path, list[MoveAction]] = {}

    for frame in frames:
        action = MoveAction(
            source=Path(frame.path),
            destination=destination_for(root_path, frame),
            target=frame.target or UNKNOWN_TARGET,
            night=frame.night or UNKNOWN_NIGHT,
            device=normalize_device(frame.device),
            group=slug_for(frame),
            size_bytes=int(frame.size_bytes or 0),
        )
        if source_root is not None:
            try:
                action.source.relative_to(Path(source_root))
            except ValueError:
                plan.skipped.append((action.source, "不在扫描根目录内"))
                continue

        if action.source.parent == action.destination.parent and action.source.name == action.destination.name:
            plan.skipped.append((action.source, "已在目标位置"))
            continue

        existing = by_destination.setdefault(action.destination, [])
        existing.append(action)

    for destination, actions in by_destination.items():
        actions.sort(key=lambda a: str(a.source))
        primary = actions[0]
        for extra in actions[1:]:
            if extra.size_bytes == primary.size_bytes:
                plan.duplicates.append((extra, f"与 {primary.source.name} 目标同名同尺寸"))
            else:
                plan.conflicts.append((extra, f"与 {primary.source.name} 目标同名但尺寸不同"))
        if destination.exists():
            size = destination.stat().st_size
            if size == primary.size_bytes:
                plan.duplicates.append((primary, f"目标已存在同尺寸文件：{destination.name}"))
            else:
                plan.conflicts.append((primary, f"目标已存在不同尺寸文件：{destination.name}"))
            continue
        plan.actions.append(primary)
    return plan


def invert_actions(entries: list[dict]) -> list[MoveAction]:
    """把落位日志倒序还原成回滚动作（后进先出）。"""
    actions: list[MoveAction] = []
    for entry in reversed(entries):
        action = MoveAction.from_dict(entry)
        actions.append(MoveAction(
            source=action.destination, destination=action.source,
            target=action.target, night=action.night, device=action.device,
            size_bytes=action.size_bytes,
        ))
    return actions
