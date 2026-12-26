"""筛片工作流（第八期）：导出筛片输入清单 + 回填外部结果。

主链路：GUI 整理到 vault → 导出 `screen_input.csv` → 外部 PI/AstroStack 筛片 →
回填结果 CSV（只标 EXTERNAL_REJECTED，通过帧保持原状）→ 进度/缺口自动更新。

业务判断都在本服务与 CullService 内，GUI 只展示。
"""
from __future__ import annotations

import csv
import shutil
from dataclasses import dataclass
from pathlib import Path

from ..adapters.files import write_text
from ..adapters.verdict import VerdictManifest
from ..domain.grouping.keys import group_slug
from ..domain.model.scan import FRAME_TYPE_STACK
from ..domain.organize.layout import normalize_device

_COLUMNS = ("file", "target", "night", "device", "filter", "exposure_s",
            "gain", "binning", "size_bytes")

# 0.7.0：库内清单在旧列上补 group / group_dir（见 docs/manual.md 筛片清单）。
_LIBRARY_COLUMNS = _COLUMNS + ("group", "group_dir")
_GROUP_COLUMNS = ("group", "group_dir", "frames", "target", "device", "night",
                  "filter", "exposure_s", "gain", "binning")


@dataclass
class ScreenLibraryExport:
    out_dir: str
    input_path: str
    groups_path: str
    frames: int
    groups: int

    def as_dict(self) -> dict:
        return {"out_dir": self.out_dir, "input": self.input_path,
                "groups": self.groups_path, "frames": self.frames,
                "group_count": self.groups}


@dataclass
class ScreenExport:
    source: str
    path: str
    rows: int
    skipped_deleted: int = 0
    skipped_stacks: int = 0

    def as_dict(self) -> dict:
        return {"source": self.source, "path": self.path, "rows": self.rows,
                "skipped_deleted": self.skipped_deleted,
                "skipped_stacks": self.skipped_stacks}


class ScreeningService:
    def __init__(self, roots, scanner, frame_repo=None, cull=None):
        self._roots = roots
        self._scanner = scanner
        self._frames = frame_repo
        self._cull = cull

    def export_input(self, source: str | Path | None = None,
                     destination: str | Path | None = None,
                     recursive: bool = True) -> ScreenExport:
        scan_root = Path(source) if source else self._roots.targets
        if not scan_root.exists():
            raise FileNotFoundError(f"素材目录不存在：{scan_root}")
        frames = self._scanner.scan_tree(scan_root, recursive=recursive)
        deleted = self._deleted_keys()
        rows: list[dict] = []
        skipped = 0
        skipped_stacks = 0
        for frame in frames:
            if frame.frame_type == FRAME_TYPE_STACK:
                # 0.7.1：叠加成品不能被当成单帧送进 SubframeSelector。
                skipped_stacks += 1
                continue
            if deleted and _is_deleted(frame.path, deleted):
                skipped += 1
                continue
            rows.append({
                "file": str(frame.path),
                "target": frame.target or "UNKNOWN",
                "night": frame.night or "UNKNOWN_NIGHT",
                "device": frame.device or "unknown-device",
                "filter": frame.filter or "UNKNOWN",
                "exposure_s": frame.exposure_s,
                "gain": "" if frame.gain is None else frame.gain,
                "binning": "" if frame.binning is None else frame.binning,
                "size_bytes": frame.size_bytes,
            })
        target = Path(destination) if destination else self._roots.screen / "screen_input.csv"
        target.parent.mkdir(parents=True, exist_ok=True)
        write_text(target, _csv_text(rows))
        return ScreenExport(source=str(scan_root), path=str(target), rows=len(rows),
                            skipped_deleted=skipped, skipped_stacks=skipped_stacks)

    def export_library(self, destination: str | Path | None = None) -> ScreenLibraryExport:
        """按库内记录导出 screen_input.csv + screen_groups.csv（0.7.0 CLI 入口）。

        与 `export_input` 的区别：不重新读 FITS 头，直接以 library.db 的未删除帧为准，
        因此清单与库内记录逐条一致，也包含 gain/binning/组目录。
        """
        if self._frames is None:
            raise RuntimeError("未装配帧仓库，无法按库导出筛片清单")
        out_dir = Path(destination) if destination else self._roots.screen
        out_dir.mkdir(parents=True, exist_ok=True)

        rows: list[dict] = []
        groups: dict[str, dict] = {}
        for row in self._frames.screening_rows():
            file_path = (row.get("vault_path") or row.get("workspace_path")
                         or row.get("file_path") or "")
            target = str(row.get("designation") or "UNKNOWN")
            night = str(row.get("night_date") or "UNKNOWN_NIGHT")
            device = normalize_device(row.get("device_profile_id"))
            filter_name = str(row.get("frame_filter") or row.get("session_filter")
                              or "UNKNOWN")
            exposure_s = float(row.get("exposure_s") or 0.0)
            gain = row.get("gain")
            binning = row.get("binning")
            slug = group_slug(filter_name, exposure_s, gain, binning)
            group_dir = self._roots.group_dir(target, night, device, slug)
            item = {
                "file": str(file_path),
                "target": target,
                "night": night,
                "device": device,
                "filter": filter_name,
                "exposure_s": exposure_s,
                "gain": "" if gain is None else gain,
                "binning": "" if binning is None else binning,
                "size_bytes": _file_size(file_path),
                "group": slug,
                "group_dir": str(group_dir),
            }
            rows.append(item)
            entry = groups.setdefault(str(group_dir), {
                "group": slug, "group_dir": str(group_dir), "frames": 0,
                "target": target, "device": device, "night": night,
                "filter": filter_name, "exposure_s": exposure_s,
                "gain": "" if gain is None else gain,
                "binning": "" if binning is None else binning,
            })
            entry["frames"] += 1

        input_path = out_dir / "screen_input.csv"
        groups_path = out_dir / "screen_groups.csv"
        write_text(input_path, _table_text(_LIBRARY_COLUMNS, rows))
        write_text(groups_path,
                   _table_text(_GROUP_COLUMNS, [groups[key] for key in sorted(groups)]))
        return ScreenLibraryExport(out_dir=str(out_dir), input_path=str(input_path),
                                   groups_path=str(groups_path), frames=len(rows),
                                   groups=len(groups))

    def archive_result(self, report_path: str | Path,
                       destination: str | Path | None = None) -> Path:
        """把用户选择的结果 CSV 落到整理目录，便于回溯。"""
        source = Path(report_path)
        if not source.is_file():
            raise FileNotFoundError(f"筛片结果不存在：{source}")
        target = Path(destination) if destination else self._roots.screen / "screen_result.csv"
        target.parent.mkdir(parents=True, exist_ok=True)
        VerdictManifest.load(source)
        if source.resolve() != target.resolve():
            shutil.copy2(source, target)
        return target

    def backfill(self, report_path: str | Path, delete_rejected: bool = False,
                 yes: bool = False, dry_run: bool = False,
                 progress=None, cancel=None) -> dict:
        if self._cull is None:
            raise RuntimeError("未装配 cull 服务，无法回填筛片结果")
        archived = self.archive_result(report_path)
        report = self._cull.run(report_path, delete_rejected=delete_rejected,
                                yes=yes, dry_run=dry_run, mark_accepted=False,
                                progress=progress, cancel=cancel)
        payload = report.as_dict()
        payload["archived_result"] = str(archived)
        return payload

    # --- 内部 ---
    def _deleted_keys(self) -> set[str]:
        if self._frames is None:
            return set()
        keys: set[str] = set()
        for row in self._frames.all_frames():
            if str(row.get("storage_state") or "") != "DELETED":
                continue
            for key in ("vault_path", "workspace_path", "file_path"):
                value = row.get(key)
                if value:
                    keys.add(str(value).replace("\\", "/").lower())
                    keys.add(Path(value).name.lower())
        return keys


def _is_deleted(path: Path, keys: set[str]) -> bool:
    return (str(path).replace("\\", "/").lower() in keys
            or path.name.lower() in keys)


def _csv_text(rows: list[dict]) -> str:
    import io

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return "\ufeff" + buffer.getvalue()


def _table_text(columns: tuple[str, ...], rows: list[dict]) -> str:
    import io

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(columns), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key) for key in columns})
    return "\ufeff" + buffer.getvalue()


def _file_size(path: str):
    try:
        return Path(path).stat().st_size
    except OSError:
        return ""
