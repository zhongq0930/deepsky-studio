"""group 服务：按 目标×机身×滤镜×曝光×gain×binning 分组落盘。

产物结构（第三期）：

    <data_root>/deliver/grouped/<目标>/<机身>/<滤镜>_<曝光>s_g<gain>_bin<binning>/
        manifest.json    分组清单（尺寸、帧数、积分、逐帧状态）
        approved/        通过筛片的帧（硬链接优先，复制兜底）
        flagged/         判废帧（同样只做链接，不改原素材）
        screen.log       逐帧筛片记录

尺寸冲突：同组内尺寸不一致整组拒绝，不写任何文件，只在报告里列出。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.files import link_or_copy, unique_path, write_json, write_text
from ..domain.grouping import (
    GroupDimensionError,
    GroupFrame,
    GroupKey,
    build_groups,
    summarize,
)


@dataclass
class GroupReport:
    dry_run: bool
    groups: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    links: dict[str, int] = field(default_factory=lambda: {"hardlink": 0, "copy": 0})

    @property
    def ok(self) -> bool:
        return not self.conflicts

    def counts(self) -> dict:
        return {
            "groups": len(self.groups),
            "conflicts": len(self.conflicts),
            "approved": sum(g["counts"]["approved"] for g in self.groups),
            "flagged": sum(g["counts"]["flagged"] for g in self.groups),
        }

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "counts": self.counts(),
            "links": self.links,
            "groups": self.groups,
            "conflicts": self.conflicts,
        }


class GroupService:
    def __init__(self, scanner, roots):
        self._scanner = scanner
        self._roots = roots

    def run(self, source: str | Path, mode: str = "hardlink", dry_run: bool = False,
            verdict=None, recursive: bool = True) -> GroupReport:
        if mode not in ("hardlink", "copy"):
            raise ValueError(f"不支持的链接方式：{mode}")
        frames = self._scanner.scan_tree(source, recursive=recursive)
        entries: list[GroupFrame] = []
        for frame in frames:
            status = verdict.status_for(frame.path) if verdict is not None else None
            entries.append(GroupFrame(
                frame=frame,
                accepted=True if status is None else status.accepted,
                reason=None if status is None else status.reason,
            ))

        report = GroupReport(dry_run=dry_run)
        for key, items in build_groups(entries).items():
            try:
                summary = summarize(key, items)
            except GroupDimensionError as exc:
                report.conflicts.append({
                    "group": key.as_dict(),
                    "reason": str(exc),
                    "sizes": {f"{w}×{h}": names for (w, h), names in exc.sizes.items()},
                })
                continue

            group_dir = self._roots.grouped / key.rel_dir
            record = summary.as_dict()
            record["dir"] = str(group_dir)
            record["counts"] = {
                "total": summary.total, "approved": summary.approved,
                "flagged": summary.flagged,
            }
            report.groups.append(record)
            if dry_run:
                continue
            self._write_group(key, items, summary, group_dir, mode, report)
        return report

    # --- 内部 ---
    def _write_group(self, key: GroupKey, items: list[GroupFrame], summary,
                     group_dir: Path, mode: str, report: GroupReport) -> None:
        approved_dir = group_dir / "approved"
        flagged_dir = group_dir / "flagged"
        approved_dir.mkdir(parents=True, exist_ok=True)
        flagged_dir.mkdir(parents=True, exist_ok=True)

        lines: list[str] = []
        frames_payload: list[dict] = []
        for item in items:
            frame = item.frame
            status = "approved" if item.accepted else "flagged"
            target_dir = approved_dir if item.accepted else flagged_dir
            linked = unique_path(target_dir / frame.name)
            method = link_or_copy(frame.path, linked, prefer=mode)
            report.links[method] = report.links.get(method, 0) + 1
            lines.append(
                f"{status}\t{item.reason or '-'}\t{frame.name}\t{frame.path}"
            )
            frames_payload.append({
                "file": str(frame.path),
                "linked_as": str(linked.relative_to(group_dir).as_posix()),
                "status": status,
                "reason": item.reason,
                "exposure_s": frame.exposure_s,
                "filter": frame.filter,
                "gain": frame.gain,
                "binning": frame.binning,
                "width": frame.width,
                "height": frame.height,
                "size_bytes": frame.size_bytes,
                "link_method": method,
            })

        payload = {
            "schema_version": 1,
            "kind": "GROUP_MANIFEST",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            **summary.as_dict(),
            "frames": frames_payload,
        }
        write_json(group_dir / "manifest.json", payload)
        write_text(group_dir / "screen.log", "\n".join(lines) + "\n")
