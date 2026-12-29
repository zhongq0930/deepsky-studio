"""导入服务：递归扫描素材 → 目标×夜×机身×滤镜×曝光 session → 单帧索引。

第二期规则：
- 递归读取 .fit/.fits/.fts；每帧独立带 target_id，马赛克面板写入 frame.panel。
- 目标名归一：M 16 / M16 → M16；M16_1 → 目标 M16 + 面板 1；IC 1318B 保持独立目标。
- 外部筛片清单可选：只把判废帧标 EXTERNAL_REJECTED；无清单时全部计为通过并标“未筛”。
- 有效积分只累计 qc_status='ACCEPTED' 的 LIGHT 帧。
- 0.7.1：叠加成品按 role='STACK' 入库（不冒充单帧），因此不计入 session 帧数、
  有效积分、筛片清单与通道进度。

0.5.2 内存修复：
- 逐帧入库（读一帧写一帧），不再把整批帧记录留在内存里等分组；
- `FrameReader.read()` 默认不保留像素；路径已在库中的帧连像素都不读。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..adapters.imaging.frame_reader import detect_frame_type
from ..adapters.verdict import VerdictManifest
from ..app.paths import DataRoots, storage_columns, storage_state_for
from ..data.repositories import CatalogRepo, ChannelRepo, FrameRepo, SessionRepo, TargetRepo
from ..domain.model import Frame, Session, Target
from ..domain.model.naming import (
    canonical_target_name,
    clean_text,
    night_of,
    split_panel,
    target_from_filename,
)
from ..domain.model.scan import FRAME_TYPE_STACK
from .progress import is_cancelled
from .progress import report as emit

_FITS_SUFFIXES = {".fit", ".fits", ".fts"}


@dataclass
class ImportResult:
    scanned_frames: int = 0
    new_frames: int = 0
    duplicate_frames: int = 0
    accepted_frames: int = 0
    rejected_frames: int = 0
    stack_frames: int = 0
    rehomed_frames: int = 0
    created_sessions: int = 0
    reused_sessions: int = 0
    matched_slots: int = 0
    session_ids: list[int] = field(default_factory=list)
    target_ids: list[int] = field(default_factory=list)
    unreviewed: bool = False
    verdict_source: str | None = None
    note: str = ""


class ImportService:
    def __init__(self, frame_reader, session_repo: SessionRepo,
                 frame_repo: FrameRepo, target_repo: TargetRepo,
                 channel_repo: ChannelRepo | None = None,
                 catalog_repo: CatalogRepo | None = None,
                 timezone: str | None = None,
                 plan_repo=None, roots: DataRoots | None = None):
        self._reader = frame_reader
        self._sessions = session_repo
        self._frames = frame_repo
        self._targets = target_repo
        self._channels = channel_repo
        self._catalogs = catalog_repo
        self._timezone = timezone
        self._plans = plan_repo
        self._roots = roots

    def import_tree(self, source_dir: str | Path, device_id: str,
                    site_id: int | None = None,
                    verdict_path: str | Path | None = None,
                    recursive: bool = True,
                    timezone: str | None = None,
                    progress=None, cancel=None,
                    rehome: bool = False) -> ImportResult:
        root = Path(source_dir)
        if not root.exists():
            raise FileNotFoundError(f"素材目录不存在：{root}")
        files = self._scan(root, recursive)
        if not files:
            raise FileNotFoundError(f"{root} 下无 .fit/.fits/.fts 帧")
        return self.import_files(
            files, device_id, site_id=site_id, source_dir=root,
            verdict_path=verdict_path, timezone=timezone,
            progress=progress, cancel=cancel, rehome=rehome,
        )

    def import_files(self, paths, device_id: str,
                     site_id: int | None = None,
                     source_dir: str | Path | None = None,
                     verdict_path: str | Path | None = None,
                     timezone: str | None = None,
                     progress=None, cancel=None,
                     rehome: bool = False) -> ImportResult:
        """逐帧入库：读一帧、写一帧，内存不随帧数线性上涨（0.5.2）。

        - `file_path` 已在库中：复用库里的哈希/尺寸，不读像素、不重算哈希；
        - 其余帧走 `FrameReader.read()`（默认只回元数据，不回像素数组）；
        - GUI「整理后只入库本批落位文件」也走这里，不再全库重扫。

        0.7.2：`rehome=True` 时，库内已有帧若所属 session 的机身与本次按
        FITS 头识别的 `device_id` 不一致，就迁到该机身的 session（用于纠正
        0.7.1 及以前按单一 `--device` 入库、把 S50/S50 Pro 混成一台的旧数据）。
        """
        files = [Path(p) for p in paths]
        files = [p for p in files if p.is_file() and p.suffix.lower() in _FITS_SUFFIXES]
        if not files:
            raise FileNotFoundError("没有可入库的 .fit/.fits/.fts 帧")
        root = Path(source_dir) if source_dir else files[0].parent

        manifest = VerdictManifest.load(verdict_path) if verdict_path else None
        tz = timezone or self._timezone
        result = ImportResult(scanned_frames=len(files), unreviewed=manifest is None,
                              verdict_source=manifest.source if manifest else None)
        target_cache: dict[str, int] = {}
        session_cache: dict[tuple, int] = {}
        session_window: dict[int, list] = {}
        created_ids: set[int] = set()
        reused_ids: set[int] = set()
        touched_sessions: set[int] = set()
        touched_targets: set[int] = set()
        rehomed_from: set[int] = set()
        unlisted = 0
        total = len(files)
        processed = 0
        emit(progress, "index", 0, total, "", f"开始入库 {total} 帧")

        for index, fp in enumerate(files, 1):
            if is_cancelled(cancel):
                break
            processed = index

            existing = self._frames.get_by_path(str(fp))
            if existing is not None:
                accepted, was_unlisted = self._reindex_existing(existing, manifest, result)
                unlisted += int(was_unlisted)
                if accepted:
                    result.accepted_frames += 1
                else:
                    result.rejected_frames += 1
                old_session = int(existing["session_id"])
                touched_sessions.add(old_session)
                reused_ids.add(old_session)
                if rehome:
                    new_session = self._rehome(
                        existing, device_id, root, site_id,
                        session_cache, created_ids, reused_ids)
                    if new_session is not None:
                        result.rehomed_frames += 1
                        touched_sessions.add(new_session)
                        rehomed_from.add(old_session)
                emit(progress, "index", index, total, fp, "已入库（复用已有记录）")
                continue

            fd = self._reader.read(fp)
            raw_name = (clean_text(fd.object_name)
                        or target_from_filename(fp.name)
                        or clean_text(fp.parent.name)
                        or "UNKNOWN")
            base, panel = split_panel(raw_name)
            canonical = canonical_target_name(base)
            target_id = self._resolve_target(canonical, base, target_cache)
            night = night_of(fd.date_obs, fp.name, tz=tz) or "UNKNOWN_NIGHT"
            rec_filter = fd.filter or "UNKNOWN"
            rec_exposure = float(fd.exposure_s or 0.0)

            key = (target_id, device_id, night, rec_filter, round(rec_exposure, 3))
            session_id = session_cache.get(key)
            if session_id is None:
                session_id, created = self._ensure_session(
                    root, target_id, device_id, site_id, night, rec_filter,
                    rec_exposure, manifest,
                )
                session_cache[key] = session_id
                if created:
                    created_ids.add(session_id)
                    session_window[session_id] = [None, None]
                else:
                    reused_ids.add(session_id)
            touched_sessions.add(session_id)
            touched_targets.add(target_id)
            window = session_window.get(session_id)
            seen = _parse_dt(fd.date_obs)
            if window is not None and seen is not None:
                if window[0] is None or seen < window[0]:
                    window[0] = seen
                if window[1] is None or seen > window[1]:
                    window[1] = seen

            verdict = manifest.status_for(fp) if manifest else None
            if manifest is None:
                accepted, reason = True, None
            elif verdict is None:
                accepted, reason = True, None
                unlisted += 1
            else:
                accepted = verdict.accepted
                reason = verdict.reason
            status = "ACCEPTED" if accepted else "EXTERNAL_REJECTED"
            vault_path, workspace_path = self._storage_paths(fp)
            frame = Frame(
                id=None, session_id=session_id, target_id=target_id,
                panel=panel, role=fd.frame_type, file_path=str(fp),
                content_hash=fd.content_hash, width=fd.width, height=fd.height,
                exposure_s=fd.exposure_s, date_obs=fd.date_obs,
                filter=fd.filter, gain=fd.gain, binning=fd.binning,
                header_json=fd.header_json, qc_status=status,
                reject_reason=reason,
                vault_path=vault_path, workspace_path=workspace_path,
                storage_state="VAULT" if vault_path else "WORKSPACE",
            )
            fid = self._frames.upsert(frame)
            if fid is None:
                result.duplicate_frames += 1
                duplicate = self._frames.get_by_hash(fd.content_hash)
                if duplicate:
                    self._frames.update_import_meta(
                        duplicate["id"], target_id, panel,
                        vault_path=vault_path, workspace_path=workspace_path,
                        role=fd.frame_type,
                    )
                    if str(duplicate.get("storage_state") or "") != "DELETED":
                        merged_vault = vault_path or duplicate.get("vault_path")
                        merged_workspace = workspace_path or duplicate.get("workspace_path")
                        self._frames.set_storage(
                            duplicate["id"], merged_vault, merged_workspace,
                            storage_state_for(merged_vault, merged_workspace),
                        )
                    if manifest is not None:
                        self._frames.set_verdict(duplicate["id"], status, reason)
                    touched_sessions.add(int(duplicate["session_id"]))
                    if rehome:
                        new_session = self._rehome(
                            duplicate, device_id, root, site_id,
                            session_cache, created_ids, reused_ids)
                        if new_session is not None:
                            result.rehomed_frames += 1
                            touched_sessions.add(new_session)
                            rehomed_from.add(int(duplicate["session_id"]))
            else:
                result.new_frames += 1
            if fd.frame_type == FRAME_TYPE_STACK:
                # 叠加成品单独计数：不算通过/判废的单帧（0.7.1）。
                result.stack_frames += 1
            elif accepted:
                result.accepted_frames += 1
            else:
                result.rejected_frames += 1
            emit(progress, "index", index, total, fp, "已入库")

        note = self._session_note(manifest, unlisted)
        for session_id in sorted(touched_sessions):
            window = session_window.get(session_id)
            if window is not None and (window[0] is not None or window[1] is not None):
                self._sessions.update_window(session_id, window[0], window[1])
            effective_h = self._refresh_session(session_id, note)
            row = self._sessions.get(session_id)
            if row and row["target_id"] is not None:
                touched_targets.add(int(row["target_id"]))
                if self._match_plan_slot(row, effective_h):
                    result.matched_slots += 1

        # 0.7.2：机身纠偏后，旧 session 若已无帧就清掉（仍有帧则保留）。
        for old_id in sorted(rehomed_from):
            if self._sessions.delete_if_empty(old_id):
                touched_sessions.discard(old_id)

        for target_id in sorted(touched_targets):
            self._refresh_target(target_id)
            if self._channels is not None:
                self._channels.ensure_from_frames(target_id)

        result.session_ids = sorted(touched_sessions)
        result.target_ids = sorted(touched_targets)
        result.created_sessions = len(created_ids)
        result.reused_sessions = len(reused_ids)
        result.note = note
        emit(progress, "index", processed, total, "",
             f"入库完成：新 {result.new_frames} / 重复 {result.duplicate_frames}")
        return result

    def import_session(self, source_dir: str | Path, device_id: str,
                       site_id: int | None = None) -> tuple[int | None, int, int]:
        """兼容第一期调用：返回 (首个 session_id, 新帧数, 重复帧数)。"""
        result = self.import_tree(source_dir, device_id, site_id=site_id, recursive=True)
        session_id = result.session_ids[0] if result.session_ids else None
        return session_id, result.new_frames, result.duplicate_frames

    def set_roots(self, roots) -> None:
        """GUI 在配置页改双根后同步，保证入库时 vault/workspace 判定正确。"""
        self._roots = roots

    def rollup_hours(self, session_id: int) -> float:
        """重算 session 有效积分（只计通过帧）。"""
        effective_h = self._refresh_session(session_id, None)
        row = self._sessions.get(session_id)
        if row and row["target_id"] is not None:
            self._refresh_target(int(row["target_id"]))
        return effective_h

    def _match_plan_slot(self, session_row, effective_h: float) -> bool:
        """导入自动匹配计划槽：同机身×夜×目标×滤镜的活跃 PLANNED 槽。"""
        if self._plans is None:
            return False
        night = session_row["night_date"]
        device = session_row["device_profile_id"]
        if not night or not device or session_row["target_id"] is None:
            return False
        slot = self._plans.find_planned_slot(
            device, night, int(session_row["target_id"]), session_row["filter"])
        if slot is None:
            return False
        self._sessions.set_plan_slot(int(session_row["id"]), int(slot["id"]))
        planned = float(slot["planned_exposure_min"] or 0.0)
        minutes = float(effective_h) * 60.0
        status = "DONE" if planned > 0 and minutes >= planned * 0.95 else "PARTIAL"
        self._plans.set_slot_status(int(slot["id"]), status)
        return True

    # --- 内部 ---
    def _scan(self, root: Path, recursive: bool) -> list[Path]:
        iterator = root.rglob("*") if recursive else root.glob("*")
        return sorted(p for p in iterator
                      if p.is_file() and p.suffix.lower() in _FITS_SUFFIXES)

    def _resolve_target(self, canonical: str, display_name: str,
                        cache: dict[str, int]) -> int:
        if canonical in cache:
            return cache[canonical]
        found = self._targets.find_by_normalized_designation(canonical)
        if found is not None:
            cache[canonical] = int(found.id)
            return int(found.id)
        if self._catalogs is not None:
            self._catalogs.upsert("custom", "我的收藏 / 自定义", "VIRTUAL")
        target_id = self._targets.upsert(Target(
            id=None, catalog_id="custom", source="CUSTOM",
            designation=display_name or canonical, ra_deg=0.0, dec_deg=0.0,
        ))
        cache[canonical] = target_id
        return target_id

    def _ensure_session(self, root: Path, target_id: int, device_id: str,
                        site_id: int | None, night: str, filter_name: str,
                        exposure_s: float,
                        manifest: VerdictManifest | None) -> tuple[int, bool]:
        """按 目标×机身×夜×滤镜×曝光 复用或新建 session；新建时 created=True。"""
        existing = self._sessions.find_by_key(
            target_id, device_id, night, filter_name, exposure_s)
        if existing:
            return int(existing["id"]), False
        session = Session(
            id=None, target_id=target_id, device_profile_id=device_id,
            site_id=site_id, source_dir=str(root), night_date=night,
            date_start=None, date_end=None,
            sub_exposure_s=exposure_s, filter=filter_name,
            total_frames=0, notes=self._session_note(manifest, 0),
        )
        return self._sessions.create(session), True

    def _reindex_existing(self, row: dict, manifest: VerdictManifest | None,
                          result: ImportResult) -> tuple[bool, bool]:
        """已入库路径：不读像素，只刷新存储维度与筛片结论。

        0.7.1：按文件名/目录名证据把 0.7.0 遗留成 role='LIGHT' 的叠加件纠正为
        `'STACK'`（不读 FITS 头，保持零读盘的重导入路径）。
        返回 (是否通过, 是否属于清单未覆盖帧)。
        """
        result.duplicate_frames += 1
        path = Path(row["file_path"])
        role = None
        if (str(row.get("role") or "LIGHT") != FRAME_TYPE_STACK
                and detect_frame_type({}, path.name, path.parent.name) == FRAME_TYPE_STACK):
            role = FRAME_TYPE_STACK
        verdict = manifest.status_for(path) if manifest else None
        accepted, reason, unlisted = True, None, False
        if manifest is not None:
            if verdict is None:
                unlisted = True
            else:
                accepted = verdict.accepted
                reason = verdict.reason
        vault_path, workspace_path = self._storage_paths(path)
        self._frames.update_import_meta(
            int(row["id"]), row.get("target_id"), row.get("panel"),
            vault_path=vault_path, workspace_path=workspace_path, role=role,
        )
        if str(row.get("storage_state") or "") != "DELETED":
            merged_vault = vault_path or row.get("vault_path")
            merged_workspace = workspace_path or row.get("workspace_path")
            self._frames.set_storage(
                int(row["id"]), merged_vault, merged_workspace,
                storage_state_for(merged_vault, merged_workspace),
            )
        if manifest is not None:
            self._frames.set_verdict(
                int(row["id"]), "ACCEPTED" if accepted else "EXTERNAL_REJECTED", reason)
        return accepted, unlisted

    def _rehome(self, row: dict, device_id: str | None, root: Path,
                site_id: int | None, session_cache: dict[tuple, int],
                created_ids: set[int], reused_ids: set[int]) -> int | None:
        """0.7.2：把已入库帧迁到按 FITS 头识别出的机身 session。

        只改 `frame.session_id` 与 session 汇总，不动文件、不改筛片结论。
        返回新 session_id；无需迁移（机身已一致/缺信息）时返回 None。
        """
        if not device_id or row.get("session_id") is None:
            return None
        current_id = int(row["session_id"])
        session = self._sessions.get(current_id)
        if session is None or int(session["target_id"] or 0) == 0:
            return None
        if str(session["device_profile_id"] or "") == device_id:
            return None
        filter_name = str(session["filter"] or "UNKNOWN")
        exposure = float(session["sub_exposure_s"] or 0.0)
        key = (int(session["target_id"]), device_id, session["night_date"],
               filter_name, round(exposure, 3))
        new_id = session_cache.get(key)
        if new_id is None:
            new_id, created = self._ensure_session(
                root, int(session["target_id"]), device_id, site_id,
                session["night_date"], filter_name, exposure, None)
            session_cache[key] = new_id
            (created_ids if created else reused_ids).add(new_id)
        self._frames.set_session(int(row["id"]), new_id)
        return new_id

    def _refresh_session(self, session_id: int, note: str | None) -> float:
        frames = [f for f in self._frames.list_by_session(session_id)
                  if str(f.get("storage_state") or "VAULT") != "DELETED"]
        total = len(frames)
        accepted = sum(1 for f in frames if f["qc_status"] == "ACCEPTED")
        rejected = sum(1 for f in frames if f["qc_status"] == "EXTERNAL_REJECTED")
        effective_h = sum(float(f["exposure_s"] or 0.0)
                          for f in frames if f["qc_status"] == "ACCEPTED") / 3600.0
        self._sessions.update_summary(session_id, total, accepted, rejected,
                                      effective_h, notes=note)
        return effective_h

    def _storage_paths(self, path: Path) -> tuple[str | None, str | None]:
        """按双根判定写 vault_path 还是 workspace_path（缺省算 vault）。"""
        if self._roots is None:
            return str(path), None
        return storage_columns(path, self._roots)

    def _refresh_target(self, target_id: int) -> None:
        total_eff = self._sessions.effective_h_by_target(target_id)
        self._targets.set_accumulated(target_id, total_eff)
        target = self._targets.get(target_id)
        if (target and target.ideal_integration_h
                and total_eff < target.ideal_integration_h
                and target.shoot_state == "已拍" and target.plan_state == "已列入"):
            self._targets.set_plan_state(target_id, "需补拍")

    @staticmethod
    def _session_note(manifest: VerdictManifest | None, unlisted: int) -> str:
        if manifest is None:
            return "未筛（无外部筛片清单）"
        note = f"外部筛片：{manifest.source}（清单 {manifest.count} 帧，判废 {manifest.rejected_count} 帧）"
        if unlisted:
            note += f"；清单未覆盖 {unlisted} 帧，按保留计"
        return note


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
