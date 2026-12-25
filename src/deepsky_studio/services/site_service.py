"""静态站点数据导出（0.6.0）。

Python 只负责本地整理/导出与数据计算；管理界面是 Trae 静态部署的纯前端：
本服务把 SQLite + vault 聚合成一份 `data.json`，同时生成 `data.js`
（`window.DEEPSKY_DATA = ...`），让 `file://` 双击 index.html 也能直接打开。

隐私边界：
- 默认不输出绝对路径：只输出相对 vault 的路径或纯聚合（计数/小时数）；
- `include_paths=True`（CLI `--include-paths`）才附加 `*_abs` 字段，仅限私有场景。
"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__

SITE_SCHEMA = "deepsky-site/1"
SITE_ASSETS = ("index.html", "styles.css", "app.js", "demo.js")
DATA_FILES = ("data.json", "data.js")


def _round(value, digits: int = 2):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:      # NaN
        return None
    return round(number, digits)


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def default_site_dir(resources_dir: str | Path | None = None) -> Path:
    """静态站点源目录：优先随包 resources/site，其次仓库根 site/。

    PyInstaller onedir 把 `site/` 放在 `_MEIPASS/site`，因此也检查该位置。
    """
    import sys

    from ..app.paths import PROJECT_ROOT

    candidates = []
    if resources_dir:
        candidates.append(Path(resources_dir) / "site")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "site")
    candidates.extend([PROJECT_ROOT / "site",
                       Path(__file__).resolve().parents[3] / "site"])
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        "找不到静态站点目录 site/（应在仓库根或随包 resources/site）")


@dataclass
class SiteExport:
    out_dir: Path
    files: list[str] = field(default_factory=list)
    overview: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"out_dir": str(self.out_dir), "files": list(self.files),
                "overview": dict(self.overview)}


class SiteService:
    def __init__(self, roots, target_repo, channel_repo, session_repo,
                 plan_repo, device_repo, artifact_repo,
                 settings_repo=None, version: str = __version__):
        self._roots = roots
        self._targets = target_repo
        self._channels = channel_repo
        self._sessions = session_repo
        self._plans = plan_repo
        self._devices = device_repo
        self._artifacts = artifact_repo
        self._settings = settings_repo
        self._version = version

    # --- 数据 ---
    def payload(self, include_paths: bool = False) -> dict:
        sessions = self._session_rows(include_paths)
        targets = self._target_rows()
        artifacts = self._artifact_rows(include_paths)
        plans = self._plan_rows()
        screening = self._screening(sessions)
        overview = self._overview(sessions, targets, screening)
        return {
            "schema": SITE_SCHEMA,
            "version": self._version,
            "generated_at": _now_iso(),
            "privacy": {
                "include_paths": bool(include_paths),
                "note": "默认只输出相对路径与聚合，不含绝对路径；--include-paths 仅供私有场景",
            },
            "overview": overview,
            "targets": targets,
            "sessions": sessions,
            "plans": plans,
            "artifacts": artifacts,
            "screening": screening,
        }

    def export(self, out_dir: str | Path = "dist/site",
               include_paths: bool = False,
               site_dir: str | Path | None = None) -> SiteExport:
        assets = Path(site_dir) if site_dir else default_site_dir()
        if not assets.is_dir():
            raise FileNotFoundError(f"静态站点目录不存在：{assets}")
        payload = self.payload(include_paths=include_paths)
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)

        for name in SITE_ASSETS:
            source = assets / name
            if source.is_file():
                shutil.copy2(source, out / name)
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        (out / "data.json").write_text(text + "\n", encoding="utf-8")
        (out / "data.js").write_text(f"window.DEEPSKY_DATA = {text};\n", encoding="utf-8")

        files = sorted(p.name for p in out.iterdir() if p.is_file())
        missing = [name for name in DATA_FILES if name not in files]
        if missing:
            raise RuntimeError(f"站点导出缺少文件：{', '.join(missing)}")
        return SiteExport(out_dir=out, files=files, overview=payload["overview"])

    # --- 内部：目标 × 通道 ---
    def _target_rows(self) -> list[dict]:
        progress = self._channels.progress_detailed()
        by_target: dict[int, list[dict]] = {}
        names: dict[int, dict] = {}
        for row in progress:
            target_id = int(row["target_id"])
            names[target_id] = {"designation": row.get("designation"),
                                "common_name": row.get("common_name")}
            by_target.setdefault(target_id, []).append({
                "channel": row.get("channel") or "UNKNOWN",
                "ideal_hours": _round(row.get("ideal_h")),
                "accumulated_hours": _round(row.get("accumulated_h")),
                "gap_hours": _round((row.get("gap_minutes") or 0) / 60.0),
                "gap_minutes": _round(row.get("gap_minutes"), 1),
                "last_shot_date": row.get("last_shot_date"),
                "ideal_source": row.get("ideal_source"),
                "note": row.get("note"),
            })

        used = set(by_target)
        for session in self._sessions.site_rows():
            if session.get("target_id") is not None:
                used.add(int(session["target_id"]))
        for slot in self._all_slots():
            if slot.get("target_id") is not None:
                used.add(int(slot["target_id"]))
        for artifact in self._artifacts.list():
            if artifact.get("target_id") is not None:
                used.add(int(artifact["target_id"]))

        rows: list[dict] = []
        for target in self._targets.all():
            if target.id is None or int(target.id) not in used:
                continue
            channels = sorted(by_target.get(int(target.id), []),
                              key=lambda item: item["channel"])
            ideal = _round(target.ideal_integration_h)
            accumulated = _round(target.accumulated_effective_h)
            if channels:
                channel_ideal = sum(c["ideal_hours"] or 0.0 for c in channels)
                channel_done = sum(c["accumulated_hours"] or 0.0 for c in channels)
                if channel_ideal:
                    ideal = _round(channel_ideal)
                accumulated = _round(channel_done)
            rows.append({
                "id": target.id,
                "designation": target.designation,
                "common_name": target.common_name,
                "catalog_id": target.catalog_id,
                "object_type": target.object_type,
                "shoot_state": target.shoot_state,
                "plan_state": target.plan_state,
                "review_state": target.review_state,
                "ideal_hours": ideal,
                "accumulated_hours": accumulated,
                "gap_hours": _round(max(0.0, (ideal or 0.0) - (accumulated or 0.0))),
                "channels": channels,
            })
        rows.sort(key=lambda item: (-(item["gap_hours"] or 0.0), item["designation"] or ""))
        return rows

    # --- 内部：session ---
    def _session_rows(self, include_paths: bool) -> list[dict]:
        rows: list[dict] = []
        for row in self._sessions.site_rows():
            notes = str(row.get("notes") or "")
            screened = "未筛" not in notes
            frames = int(row.get("frames") or 0)
            accepted = int(row.get("accepted") or 0)
            rejected = int(row.get("rejected") or 0)
            unscreened = 0 if screened else accepted
            passed = max(0, accepted - unscreened)
            source = self._relative(row.get("source_dir"))
            item = {
                "id": row.get("id"),
                "target": row.get("designation") or "未知目标",
                "common_name": row.get("common_name"),
                "device": row.get("device_profile_id") or "未知机身",
                "night": row.get("night_date") or "未知夜",
                "filter": row.get("filter") or "UNKNOWN",
                "exposure_s": _round(row.get("sub_exposure_s"), 1),
                "gain": _round(row.get("frame_gain") if row.get("frame_gain") is not None
                               else row.get("gain"), 1),
                "binning": row.get("frame_binning") if row.get("frame_binning") is not None
                           else row.get("binning"),
                "frames": frames,
                "accepted": passed,
                "rejected": rejected,
                "unscreened": unscreened,
                "effective_hours": _round(row.get("effective_exposure_h")),
                "screened": screened,
                "plan_slot_id": row.get("plan_slot_id"),
                "source": source,
            }
            if include_paths:
                item["source_abs"] = str(row.get("source_dir") or "") or None
            rows.append(item)
        rows.sort(key=lambda item: (str(item["night"]), item["target"], item["filter"]))
        return rows

    # --- 内部：计划 / 成品 / 筛片待办 ---
    def _all_slots(self) -> list[dict]:
        slots: list[dict] = []
        for device in self._devices.list():
            for night in self._plans.active_nights(device.id):
                for slot in night.get("slots", []):
                    item = dict(slot)
                    item["night_date"] = night["night"].get("night_date")
                    item["device_profile_id"] = device.id
                    slots.append(item)
        return slots

    def _plan_rows(self) -> list[dict]:
        rows: list[dict] = []
        for slot in self._all_slots():
            rows.append({
                "device": slot.get("device_profile_id"),
                "night": slot.get("night_date"),
                "target": slot.get("designation") or "未知目标",
                "common_name": slot.get("common_name"),
                "filter": slot.get("filter") or "UNKNOWN",
                "status": slot.get("status"),
                "planned_minutes": _round(slot.get("planned_exposure_min"), 1),
                "start_utc": slot.get("start_utc"),
                "end_utc": slot.get("end_utc"),
                "max_alt_deg": _round(slot.get("max_alt_deg"), 1),
                "moon_sep_deg": _round(slot.get("moon_sep_deg"), 1),
                "target_id": slot.get("target_id"),
            })
        rows.sort(key=lambda item: (str(item["night"]), str(item["start_utc"])))
        return rows

    def _artifact_rows(self, include_paths: bool) -> list[dict]:
        decisions: dict[int, dict] = {}
        for row in self._artifacts.list_acceptances():
            decisions[int(row["artifact_id"])] = row
        rows: list[dict] = []
        for artifact in self._artifacts.list():
            decision = decisions.get(int(artifact["id"]))
            item = {
                "target": artifact.get("designation") or "未知目标",
                "kind": artifact.get("kind"),
                "file": self._relative(artifact.get("file_path")),
                "file_format": artifact.get("file_format") or artifact.get("kind"),
                "current": bool(artifact.get("is_current")),
                "created_at": artifact.get("created_at"),
                "notes": artifact.get("notes"),
                "decision": decision.get("decision") if decision else None,
                "reject_reason": decision.get("reject_reason") if decision else None,
                "reviewed_at": decision.get("reviewed_at") if decision else None,
                "target_id": artifact.get("target_id"),
            }
            if include_paths:
                item["file_abs"] = artifact.get("file_path")
            rows.append(item)
        return rows

    def _screening(self, sessions: list[dict]) -> dict:
        pending = [item for item in sessions if not item["screened"]]
        reviewed = [item for item in sessions if item["screened"]]
        return {
            "pending_frames": sum(item["unscreened"] for item in pending),
            "pending_sessions": [
                {"id": item["id"], "target": item["target"], "night": item["night"],
                 "device": item["device"], "filter": item["filter"],
                 "frames": item["frames"], "unscreened": item["unscreened"]}
                for item in pending
            ],
            "reviewed_sessions": len(reviewed),
            "pending_session_count": len(pending),
            "csv_contract": {
                "file_column": ["file", "filename", "path", "文件", "文件名"],
                "status_column": ["Approved", "approved", "status", "判定", "是否保留"],
                "reason_column": ["reject_reason", "reason", "原因", "备注"],
                "accepted_tokens": ["1", "TRUE", "YES", "OK", "PASS", "通过", "保留", "合格"],
                "rejected_tokens": ["0", "FALSE", "NO", "FAIL", "BAD", "判废", "不合格"],
            },
        }

    def _overview(self, sessions: list[dict], targets: list[dict],
                  screening: dict) -> dict:
        frames = sum(item["frames"] for item in sessions)
        accepted = sum(item["accepted"] for item in sessions)
        rejected = sum(item["rejected"] for item in sessions)
        unscreened = sum(item["unscreened"] for item in sessions)
        effective = sum(item["effective_hours"] or 0.0 for item in sessions)
        ideal = sum(item["ideal_hours"] or 0.0 for item in targets)
        nights = sorted({item["night"] for item in sessions if item["night"]})
        devices = sorted({item["device"] for item in sessions if item["device"]})
        return {
            "targets": len(targets),
            "sessions": len(sessions),
            "frames": frames,
            "accepted": accepted,
            "rejected": rejected,
            "unscreened": unscreened,
            "effective_hours": _round(effective),
            "ideal_hours": _round(ideal) if ideal else None,
            "gap_hours": _round(max(0.0, ideal - effective)) if ideal else None,
            "devices": len(devices),
            "nights": len(nights),
            "last_capture": nights[-1] if nights else None,
            "screening_pending": screening["pending_frames"],
        }

    # --- 内部：隐私 ---
    def _relative(self, value) -> str | None:
        """转成相对 vault_root / 数据根的 posix 路径；越界一律 None。"""
        if not value:
            return None
        path = Path(str(value))
        for base in (self._roots.vault_root, self._roots.root):
            try:
                return path.resolve().relative_to(base.resolve()).as_posix()
            except (ValueError, OSError):
                continue
        return None
