"""group 服务：按 目标×机身×滤镜×曝光×gain×binning 分组落盘。

产物结构（第七期，默认写到 workspace，不写 vault）：

    <workspace_root>/deliver/grouped/<目标>/<机身>/[<夜>/]<滤镜>_<曝光>s_g<gain>_b<bin>/
        manifest.csv     分组清单（night 为列；逐帧筛选结论与尺寸）
        manifest.json    同上（机器可读，pi 读它）
        approved.txt     通过帧的原始路径（一行一个）
        flagged.txt      判废帧的原始路径（一行一个，可能为空）
        screen.log       逐帧筛片记录
        approved/        通过筛片的帧（硬链接优先，复制兜底）
        flagged/         判废帧（--include-rejected 时才有帧）

筛选纪律：
- 默认只收 ACCEPTED 或没有筛片结论的帧（未筛在 manifest 里标注 UNSCREENED）；
- 叠加成品（frame_type='STACK'）不是单帧，一律不分组，只计入 `excluded.stack`；
- DELETED 一律不收；判废帧默认不收，`--include-rejected` 才收进 flagged/；
- 尺寸冲突：同组内尺寸不一致整组拒绝，不写任何文件，只在报告里列出。
"""
from __future__ import annotations

import csv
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
from ..domain.model.scan import FRAME_TYPE_STACK

_MANIFEST_COLUMNS = (
    "night", "file", "status", "screening", "reason", "filter", "exposure_s",
    "gain", "binning", "width", "height", "size_bytes", "link_method", "linked_as",
)


@dataclass
class GroupReport:
    dry_run: bool
    groups: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    links: dict[str, int] = field(default_factory=lambda: {"hardlink": 0, "copy": 0})
    excluded: dict[str, int] = field(
        default_factory=lambda: {"rejected": 0, "deleted": 0, "stack": 0})

    @property
    def ok(self) -> bool:
        return not self.conflicts

    def counts(self) -> dict:
        return {
            "groups": len(self.groups),
            "conflicts": len(self.conflicts),
            "approved": sum(g["counts"]["approved"] for g in self.groups),
            "flagged": sum(g["counts"]["flagged"] for g in self.groups),
            "unscreened": sum(g["counts"]["unscreened"] for g in self.groups),
            "excluded_rejected": self.excluded.get("rejected", 0),
            "excluded_deleted": self.excluded.get("deleted", 0),
            "excluded_stack": self.excluded.get("stack", 0),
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
            verdict=None, recursive: bool = True, by_night: bool = False,
            include_rejected: bool = False, status_lookup=None) -> GroupReport:
        if mode not in ("hardlink", "copy"):
            raise ValueError(f"不支持的链接方式：{mode}")
        frames = self._scanner.scan_tree(source, recursive=recursive)
        report = GroupReport(dry_run=dry_run)
        entries: list[GroupFrame] = []
        for frame in frames:
            if frame.frame_type == FRAME_TYPE_STACK:
                # 0.7.1：叠加成品不是单帧，不进入分组落盘（只统计在报告里）。
                report.excluded["stack"] += 1
                continue
            decision = self._decide(frame, verdict, status_lookup, include_rejected)
            if decision is None:
                report.excluded["rejected"] += 1
                continue
            accepted, reason, screening = decision
            if screening == "DELETED":
                report.excluded["deleted"] += 1
                continue
            entries.append(GroupFrame(
                frame=frame, accepted=accepted, reason=reason, screening=screening,
            ))

        for key, items in build_groups(entries, by_night=by_night).items():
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
                "unscreened": sum(1 for i in items if i.screening == "UNSCREENED"),
            }
            report.groups.append(record)
            if dry_run:
                continue
            self._write_group(key, items, summary, group_dir, mode, report)
        return report

    # --- 内部 ---
    @staticmethod
    def _decide(frame, verdict, status_lookup, include_rejected):
        """返回 (accepted, reason, screening)；None 表示默认不收。"""
        if verdict is not None:
            item = verdict.status_for(frame.path)
            if item is None:
                return True, "未筛（清单未覆盖）", "UNSCREENED"
            return item.accepted, item.reason, "SCREENED"

        status, reason = (None, None)
        if status_lookup is not None:
            status, reason = status_lookup(frame.path)
        if status == "DELETED":
            return True, None, "DELETED"
        if status in ("EXTERNAL_REJECTED", "REJECTED"):
            if include_rejected:
                return False, reason or "已判废", "REJECTED"
            return None
        if status == "ACCEPTED":
            return True, None, "ACCEPTED"
        return True, "未筛（无筛片结论）", "UNSCREENED"

    def _write_group(self, key: GroupKey, items: list[GroupFrame], summary,
                     group_dir: Path, mode: str, report: GroupReport) -> None:
        approved_dir = group_dir / "approved"
        flagged_dir = group_dir / "flagged"
        approved_dir.mkdir(parents=True, exist_ok=True)
        if any(not item.accepted for item in items):
            flagged_dir.mkdir(parents=True, exist_ok=True)

        lines: list[str] = []
        rows: list[dict] = []
        frames_payload: list[dict] = []
        approved_paths: list[str] = []
        flagged_paths: list[str] = []
        for item in items:
            frame = item.frame
            status = "approved" if item.accepted else "flagged"
            target_dir = approved_dir if item.accepted else flagged_dir
            linked = unique_path(target_dir / frame.name)
            method = link_or_copy(frame.path, linked, prefer=mode)
            report.links[method] = report.links.get(method, 0) + 1
            relative = str(linked.relative_to(group_dir).as_posix())
            (approved_paths if item.accepted else flagged_paths).append(str(frame.path))
            lines.append(
                f"{status}\t{item.screening}\t{item.reason or '-'}\t{frame.name}\t{frame.path}"
            )
            row = {
                "night": frame.night,
                "file": str(frame.path),
                "status": status,
                "screening": item.screening,
                "reason": item.reason or "",
                "filter": frame.filter,
                "exposure_s": frame.exposure_s,
                "gain": "" if frame.gain is None else frame.gain,
                "binning": "" if frame.binning is None else frame.binning,
                "width": frame.width,
                "height": frame.height,
                "size_bytes": frame.size_bytes,
                "link_method": method,
                "linked_as": relative,
            }
            rows.append(row)
            frames_payload.append({
                "file": str(frame.path),
                "linked_as": relative,
                "status": status,
                "screening": item.screening,
                "reason": item.reason,
                "night": frame.night,
                "exposure_s": frame.exposure_s,
                "filter": frame.filter,
                "gain": frame.gain,
                "binning": frame.binning,
                "width": frame.width,
                "height": frame.height,
                "size_bytes": frame.size_bytes,
                "link_method": method,
            })

        self._write_csv(group_dir / "manifest.csv", rows)
        write_text(group_dir / "approved.txt", "\n".join(approved_paths) + ("\n" if approved_paths else ""))
        write_text(group_dir / "flagged.txt", "\n".join(flagged_paths) + ("\n" if flagged_paths else ""))
        write_text(group_dir / "screen.log", "\n".join(lines) + "\n")

        payload = {
            "schema_version": 2,
            "kind": "GROUP_MANIFEST",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            **summary.as_dict(),
            "frames": frames_payload,
        }
        write_json(group_dir / "manifest.json", payload)

    @staticmethod
    def _write_csv(path: Path, rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=_MANIFEST_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
