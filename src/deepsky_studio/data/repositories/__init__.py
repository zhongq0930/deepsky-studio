"""Repository：对 service 暴露领域对象，隐藏 SQL（《工程实现设计》6）。

service 不写 SQL。每个聚合一个 repo。事务边界在 service（用 Database.transaction）。
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ...domain.model import DeviceProfile, PlanNight, PlanSlot, Site, Target


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


class CatalogRepo:
    def __init__(self, db):
        self._db = db

    def upsert(self, catalog_id: str, display_name: str, source_kind: str = "BUILTIN",
               target_count: int | None = None, notes: str | None = None) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO catalog(id, display_name, source_kind, target_count, notes)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     display_name=excluded.display_name,
                     source_kind=excluded.source_kind,
                     target_count=COALESCE(excluded.target_count, catalog.target_count),
                     notes=excluded.notes""",
                (catalog_id, display_name, source_kind, target_count, notes),
            )

    def list(self) -> list[sqlite3.Row]:
        return self._db.conn.execute("SELECT * FROM catalog ORDER BY id").fetchall()

    def progress(self) -> list[dict]:
        rows = self._db.conn.execute("SELECT * FROM v_catalog_progress ORDER BY id").fetchall()
        return [dict(r) for r in rows]


class TargetRepo:
    def __init__(self, db):
        self._db = db

    def upsert(self, t: Target) -> int:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO target(
                     catalog_id, source, designation, common_name, ra_deg, dec_deg,
                     angular_size_arcmin, angular_size_minor_arcmin, object_type,
                     surface_brightness, magnitude, ideal_integration_h, ideal_source,
                     shoot_state, plan_state, review_state, accumulated_effective_h)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(ra_deg, dec_deg, designation) DO UPDATE SET
                     catalog_id=excluded.catalog_id,
                     common_name=excluded.common_name,
                     angular_size_arcmin=excluded.angular_size_arcmin,
                     angular_size_minor_arcmin=excluded.angular_size_minor_arcmin,
                     object_type=excluded.object_type,
                     surface_brightness=excluded.surface_brightness,
                     magnitude=excluded.magnitude""",
                (t.catalog_id, t.source, t.designation, t.common_name, t.ra_deg, t.dec_deg,
                 t.angular_size_arcmin, t.angular_size_minor_arcmin, t.object_type,
                 t.surface_brightness, t.magnitude, t.ideal_integration_h, t.ideal_source,
                 t.shoot_state, t.plan_state, t.review_state, t.accumulated_effective_h),
            )
            row = conn.execute(
                "SELECT id FROM target WHERE ra_deg=? AND dec_deg=? AND designation=?",
                (t.ra_deg, t.dec_deg, t.designation),
            ).fetchone()
            return int(row["id"])

    def get(self, target_id: int) -> Target | None:
        row = self._db.conn.execute("SELECT * FROM target WHERE id=?", (target_id,)).fetchone()
        return _row_to_target(row) if row else None

    def list_candidates(self, catalog_ids: list[str] | None = None,
                        plan_states: tuple[str, ...] = ("未列入", "需补拍")) -> list[Target]:
        sql = "SELECT * FROM target WHERE plan_state IN (%s)" % ",".join("?" * len(plan_states))
        params: list = list(plan_states)
        if catalog_ids:
            sql += " AND catalog_id IN (%s)" % ",".join("?" * len(catalog_ids))
            params.extend(catalog_ids)
        sql += " ORDER BY id"
        rows = self._db.conn.execute(sql, params).fetchall()
        return [_row_to_target(r) for r in rows]

    def all(self) -> list[Target]:
        rows = self._db.conn.execute("SELECT * FROM target ORDER BY id").fetchall()
        return [_row_to_target(r) for r in rows]

    def find_by_normalized_designation(self, canonical: str) -> Target | None:
        """按去空白/大写的目标名匹配 designation 或 common_name。"""
        row = self._db.conn.execute(
            """SELECT * FROM target
               WHERE UPPER(REPLACE(COALESCE(designation,''), ' ', '')) = ?
                  OR UPPER(REPLACE(COALESCE(common_name,''), ' ', '')) = ?
               ORDER BY id LIMIT 1""",
            (canonical, canonical),
        ).fetchone()
        return _row_to_target(row) if row else None

    def add_accumulated(self, target_id: int, hours: float) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE target SET accumulated_effective_h = accumulated_effective_h + ?,
                     shoot_state='已拍' WHERE id=?""",
                (hours, target_id),
            )

    def set_accumulated(self, target_id: int, hours: float) -> None:
        """重算式回写（= Σ 各 session 有效积分），重复 analyze 不双计。"""
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE target SET accumulated_effective_h=?,
                     shoot_state=CASE WHEN ? > 0 THEN '已拍' ELSE '未拍' END
                   WHERE id=?""",
                (hours, hours, target_id),
            )

    def set_plan_state(self, target_id: int, plan_state: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE target SET plan_state=? WHERE id=?", (plan_state, target_id))

    def set_review_state(self, target_id: int, review_state: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE target SET review_state=? WHERE id=?", (review_state, target_id))

    def set_ideal(self, target_id: int, ideal_h: float, source: str) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE target SET ideal_integration_h=?, ideal_source=? WHERE id=?",
                (ideal_h, source, target_id),
            )


def _row_to_target(row: sqlite3.Row) -> Target:
    return Target(
        id=row["id"], catalog_id=row["catalog_id"], source=row["source"],
        designation=row["designation"], ra_deg=row["ra_deg"], dec_deg=row["dec_deg"],
        angular_size_arcmin=row["angular_size_arcmin"] or 0.0,
        angular_size_minor_arcmin=row["angular_size_minor_arcmin"],
        common_name=row["common_name"], object_type=row["object_type"] or "",
        surface_brightness=row["surface_brightness"], magnitude=row["magnitude"],
        ideal_integration_h=row["ideal_integration_h"] or 0.0,
        ideal_source=row["ideal_source"] or "RULE_TABLE",
        accumulated_effective_h=row["accumulated_effective_h"] or 0.0,
        shoot_state=row["shoot_state"], plan_state=row["plan_state"], review_state=row["review_state"],
    )


class SiteRepo:
    def __init__(self, db):
        self._db = db

    def upsert(self, s: Site) -> int:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO site(id, name, lat, lon, elevation_m, bortle, sqm, timezone, horizon_mask_path)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     name=excluded.name, lat=excluded.lat, lon=excluded.lon,
                     elevation_m=excluded.elevation_m, bortle=excluded.bortle, sqm=excluded.sqm,
                     timezone=excluded.timezone, horizon_mask_path=excluded.horizon_mask_path""",
                (s.id, s.name, s.lat, s.lon, s.elevation_m, s.bortle, s.sqm,
                 s.timezone, s.horizon_mask_path),
            )
            if s.id:
                return s.id
            row = conn.execute("SELECT last_insert_rowid() AS i").fetchone()
            return int(row["i"])

    def get(self, site_id: int) -> Site | None:
        row = self._db.conn.execute("SELECT * FROM site WHERE id=?", (site_id,)).fetchone()
        if not row:
            return None
        return Site(
            id=row["id"], name=row["name"], lat=row["lat"], lon=row["lon"],
            elevation_m=row["elevation_m"] or 0.0, bortle=row["bortle"], sqm=row["sqm"],
            timezone=row["timezone"] or "UTC", horizon_mask_path=row["horizon_mask_path"],
        )


class DeviceRepo:
    def __init__(self, db):
        self._db = db

    def upsert(self, d: DeviceProfile, yaml_path: str | None = None) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO device_profile(
                     id, display_name, yaml_path, mount_type, sensor_type,
                     focal_length_mm, aperture_mm, pixel_size_um, res_x, res_y, bit_depth,
                     wide_focal_mm, wide_res_x, wide_res_y,
                     fov_x_deg, fov_y_deg, image_scale_aspx,
                     can_darks, can_flats, can_bias, internal_dark, needs_software_flat,
                     max_sub_exposure_s, siril_sensor_preset, site_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     display_name=excluded.display_name, yaml_path=excluded.yaml_path,
                     mount_type=excluded.mount_type, sensor_type=excluded.sensor_type,
                     focal_length_mm=excluded.focal_length_mm, aperture_mm=excluded.aperture_mm,
                     pixel_size_um=excluded.pixel_size_um, res_x=excluded.res_x, res_y=excluded.res_y,
                     fov_x_deg=excluded.fov_x_deg, fov_y_deg=excluded.fov_y_deg,
                     image_scale_aspx=excluded.image_scale_aspx, site_id=excluded.site_id,
                     siril_sensor_preset=excluded.siril_sensor_preset, updated_at=excluded.updated_at""",
                (d.id, d.display_name, yaml_path, d.mount_type, d.sensor_type,
                 d.focal_length_mm, d.aperture_mm, d.pixel_size_um, d.res_x, d.res_y, d.bit_depth,
                 d.wide_focal_mm, d.wide_res_x, d.wide_res_y,
                 d.fov_x_deg, d.fov_y_deg, d.image_scale_aspx,
                 int(d.can_darks), int(d.can_flats), int(d.can_bias),
                 int(d.internal_dark), int(d.needs_software_flat),
                 d.max_sub_exposure_s, d.siril_sensor_preset, d.site_id, _utcnow(), _utcnow()),
            )

    def get(self, device_id: str) -> DeviceProfile | None:
        row = self._db.conn.execute("SELECT * FROM device_profile WHERE id=?", (device_id,)).fetchone()
        return _row_to_device(row) if row else None

    def list(self) -> list[DeviceProfile]:
        rows = self._db.conn.execute("SELECT * FROM device_profile ORDER BY id").fetchall()
        return [_row_to_device(r) for r in rows]

    def delete(self, device_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM device_profile WHERE id=?", (device_id,))


def _row_to_device(row: sqlite3.Row) -> DeviceProfile:
    return DeviceProfile(
        id=row["id"], display_name=row["display_name"], mount_type=row["mount_type"],
        sensor_type=row["sensor_type"], focal_length_mm=row["focal_length_mm"],
        aperture_mm=row["aperture_mm"], pixel_size_um=row["pixel_size_um"],
        res_x=row["res_x"], res_y=row["res_y"], site_id=row["site_id"],
        wide_focal_mm=row["wide_focal_mm"], wide_res_x=row["wide_res_x"], wide_res_y=row["wide_res_y"],
        bit_depth=row["bit_depth"] or 16,
        can_darks=bool(row["can_darks"]), can_flats=bool(row["can_flats"]), can_bias=bool(row["can_bias"]),
        internal_dark=bool(row["internal_dark"]), needs_software_flat=bool(row["needs_software_flat"]),
        max_sub_exposure_s=row["max_sub_exposure_s"] or 60.0,
        siril_sensor_preset=row["siril_sensor_preset"],
    )


class PlanRepo:
    def __init__(self, db):
        self._db = db

    def save_night(self, pn: PlanNight, constraints_json: str = "") -> int:
        """保存一晚计划：旧版本置 is_active=0，新版本 version+1。"""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version),0) AS v FROM plan_night WHERE device_profile_id=? AND night_date=?",
                (pn.device_profile_id, pn.night_date),
            ).fetchone()
            version = int(row["v"]) + 1
            conn.execute(
                "UPDATE plan_night SET is_active=0 WHERE device_profile_id=? AND night_date=?",
                (pn.device_profile_id, pn.night_date),
            )
            cur = conn.execute(
                """INSERT INTO plan_night(
                     device_profile_id, night_date, version, night_window_start, night_window_end,
                     per_night_cap, switch_time_min, altitude_min, altitude_max, moon_sep_min,
                     moon_illum_pct, constraints_json, generated_at, is_active)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                (pn.device_profile_id, pn.night_date, version,
                 pn.night_window_start.isoformat(), pn.night_window_end.isoformat(),
                 pn.per_night_cap, pn.switch_time_min, pn.altitude_min, pn.altitude_max,
                 pn.moon_sep_min, pn.moon_illum_pct, constraints_json, _utcnow()),
            )
            night_id = int(cur.lastrowid)
            for s in pn.slots:
                conn.execute(
                    """INSERT INTO plan_slot(
                         plan_night_id, target_id, start_utc, end_utc, planned_exposure_min,
                         remaining_before_min, max_alt_deg, min_alt_deg, moon_sep_deg, astro_summary,
                         framing_warning, filter, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (night_id, s.target_id, s.start_utc.isoformat(), s.end_utc.isoformat(),
                     s.planned_exposure_min, s.remaining_before_min, s.max_alt_deg, s.min_alt_deg,
                     s.moon_sep_deg, s.astro_summary, s.framing_warning, s.filter, s.status),
                )
            return night_id

    def load_active(self, device_id: str) -> list:
        """把当前活跃计划还原成 PlanNight 对象（供视图/导出用）。"""
        from ...domain.model import PlanNight, PlanSlot
        nights = self._db.conn.execute(
            """SELECT * FROM plan_night WHERE device_profile_id=? AND is_active=1
               ORDER BY night_date""",
            (device_id,),
        ).fetchall()
        out = []
        for n in nights:
            slots_rows = self._db.conn.execute(
                "SELECT * FROM plan_slot WHERE plan_night_id=? ORDER BY start_utc",
                (n["id"],),
            ).fetchall()
            slots = [
                PlanSlot(
                    target_id=s["target_id"],
                    start_utc=_parse_dt(s["start_utc"]), end_utc=_parse_dt(s["end_utc"]),
                    planned_exposure_min=s["planned_exposure_min"] or 0.0,
                    remaining_before_min=s["remaining_before_min"] or 0.0,
                    max_alt_deg=s["max_alt_deg"] or 0.0, min_alt_deg=s["min_alt_deg"] or 0.0,
                    moon_sep_deg=s["moon_sep_deg"] or 0.0,
                    astro_summary=s["astro_summary"] or "", framing_warning=s["framing_warning"],
                    filter=s["filter"], status=s["status"] or "PLANNED", id=s["id"],
                    plan_night_id=n["id"],
                    designation=self._target_field(s["target_id"], "designation"),
                    common_name=self._target_field(s["target_id"], "common_name"),
                )
                for s in slots_rows
            ]
            out.append(PlanNight(
                device_profile_id=n["device_profile_id"], night_date=n["night_date"],
                version=n["version"], night_window_start=_parse_dt(n["night_window_start"]),
                night_window_end=_parse_dt(n["night_window_end"]), slots=slots,
                per_night_cap=n["per_night_cap"] or 3, switch_time_min=n["switch_time_min"] or 5.0,
                altitude_min=n["altitude_min"] or 30.0, altitude_max=n["altitude_max"] or 85.0,
                moon_sep_min=n["moon_sep_min"] or 30.0, moon_illum_pct=n["moon_illum_pct"] or 0.0,
                is_active=bool(n["is_active"]), id=n["id"],
            ))
        return out

    def _target_field(self, target_id: int, field: str) -> str:
        row = self._db.conn.execute(
            f"SELECT {field} FROM target WHERE id=?", (target_id,)
        ).fetchone()
        return (row[field] or "") if row else ""

    def _designation(self, target_id: int) -> str:
        return self._target_field(target_id, "designation")

    def active_nights(self, device_id: str) -> list[dict]:
        nights = self._db.conn.execute(
            """SELECT * FROM plan_night WHERE device_profile_id=? AND is_active=1
               ORDER BY night_date""",
            (device_id,),
        ).fetchall()
        out = []
        for n in nights:
            slots = self._db.conn.execute(
                """SELECT ps.*, t.designation, t.common_name FROM plan_slot ps
                   LEFT JOIN target t ON t.id=ps.target_id
                   WHERE ps.plan_night_id=? ORDER BY ps.start_utc""",
                (n["id"],),
            ).fetchall()
            out.append({"night": dict(n), "slots": [dict(s) for s in slots]})
        return out

    # --- 计划生命周期（S1-1：三条回流路径） ---
    def expire_active_before(self, cutoff_date: str) -> list[int]:
        """把 cutoff_date 之前的活跃计划视为过期：夜置 inactive、未完成槽置 MISSED。

        返回因此从计划中释放出来的 target_id 列表（去重）。
        """
        with self._db.transaction() as conn:
            rows = conn.execute(
                """SELECT DISTINCT ps.target_id FROM plan_slot ps
                   JOIN plan_night pn ON pn.id=ps.plan_night_id
                   WHERE pn.is_active=1 AND pn.night_date < ? AND ps.status='PLANNED'""",
                (cutoff_date,),
            ).fetchall()
            conn.execute(
                """UPDATE plan_slot SET status='MISSED'
                   WHERE status='PLANNED' AND plan_night_id IN (
                     SELECT id FROM plan_night WHERE night_date < ?
                   )""",
                (cutoff_date,),
            )
            conn.execute(
                "UPDATE plan_night SET is_active=0 WHERE is_active=1 AND night_date < ?",
                (cutoff_date,),
            )
        return sorted(int(r["target_id"]) for r in rows if r["target_id"] is not None)

    def mark_slot_missed(self, slot_id: int) -> int | None:
        """把指定槽标记为未拍（MISSED）；仅 PLANNED 槽可流转。返回 target_id。"""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT target_id, status FROM plan_slot WHERE id=?", (slot_id,)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE plan_slot SET status='MISSED' WHERE id=? AND status='PLANNED'",
                (slot_id,),
            )
            return int(row["target_id"]) if row["status"] == "PLANNED" else None

    def skip_target_slots(self, target_id: int) -> int:
        """手动跳过：把该目标所有活跃计划中的 PLANNED 槽置 SKIPPED，返回槽数。"""
        with self._db.transaction() as conn:
            cur = conn.execute(
                """UPDATE plan_slot SET status='SKIPPED'
                   WHERE target_id=? AND status='PLANNED' AND plan_night_id IN (
                     SELECT id FROM plan_night WHERE is_active=1
                   )""",
                (target_id,),
            )
            return int(cur.rowcount or 0)

    def has_active_planned_slot(self, target_id: int) -> bool:
        row = self._db.conn.execute(
            """SELECT 1 FROM plan_slot ps
               JOIN plan_night pn ON pn.id=ps.plan_night_id
               WHERE ps.target_id=? AND ps.status='PLANNED' AND pn.is_active=1
               LIMIT 1""",
            (target_id,),
        ).fetchone()
        return row is not None

    def planned_target_ids(self) -> set[int]:
        rows = self._db.conn.execute(
            """SELECT DISTINCT ps.target_id FROM plan_slot ps
               JOIN plan_night pn ON pn.id=ps.plan_night_id
               WHERE ps.status='PLANNED' AND pn.is_active=1"""
        ).fetchall()
        return {int(r["target_id"]) for r in rows if r["target_id"] is not None}

    def stale_planned_target_ids(self) -> list[int]:
        """已列入但已无活跃计划、且仍未拍够的目标（历史死锁兜底释放）。"""
        rows = self._db.conn.execute(
            """SELECT t.id FROM target t
               WHERE t.plan_state='已列入'
                 AND NOT EXISTS (
                   SELECT 1 FROM plan_slot ps
                   JOIN plan_night pn ON pn.id=ps.plan_night_id
                   WHERE ps.target_id=t.id AND ps.status='PLANNED' AND pn.is_active=1
                 )
                 AND (
                   t.ideal_integration_h IS NULL OR t.ideal_integration_h <= 0
                   OR COALESCE(t.accumulated_effective_h, 0) < t.ideal_integration_h
                 )
               ORDER BY t.id"""
        ).fetchall()
        return [int(r["id"]) for r in rows]

    def get_slot(self, slot_id: int) -> dict | None:
        row = self._db.conn.execute(
            """SELECT ps.*, pn.night_date, pn.is_active FROM plan_slot ps
               JOIN plan_night pn ON pn.id=ps.plan_night_id WHERE ps.id=?""",
            (slot_id,),
        ).fetchone()
        return dict(row) if row else None

    def active_nights_for(self, device_id: str, night_date: str | None = None) -> list[dict]:
        sql = "SELECT * FROM plan_night WHERE device_profile_id=? AND is_active=1"
        params: list = [device_id]
        if night_date:
            sql += " AND night_date=?"
            params.append(night_date)
        sql += " ORDER BY night_date"
        return [dict(r) for r in self._db.conn.execute(sql, params).fetchall()]

    def slots_for_night(self, night_id: int) -> list[dict]:
        rows = self._db.conn.execute(
            "SELECT * FROM plan_slot WHERE plan_night_id=? ORDER BY start_utc", (night_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def set_slot_status(self, slot_id: int, status: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE plan_slot SET status=? WHERE id=?", (status, slot_id))

    def find_planned_slot(self, device_id: str, night_date: str, target_id: int,
                          filter_name: str | None) -> dict | None:
        row = self._db.conn.execute(
            """SELECT ps.* FROM plan_slot ps
               JOIN plan_night pn ON pn.id=ps.plan_night_id
               WHERE pn.device_profile_id=? AND pn.night_date=? AND pn.is_active=1
                 AND ps.target_id=? AND ps.status='PLANNED'
                 AND COALESCE(ps.filter,'UNKNOWN')=COALESCE(?,'UNKNOWN')
               ORDER BY ps.start_utc LIMIT 1""",
            (device_id, night_date, target_id, filter_name),
        ).fetchone()
        return dict(row) if row else None


class SessionRepo:
    def __init__(self, db):
        self._db = db

    def create(self, s) -> int:
        with self._db.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO session(
                     target_id, device_profile_id, plan_slot_id, site_id, night_date,
                     date_start, date_end, sub_exposure_s, filter, mount_mode,
                     total_frames, accepted_frames, rejected_frames,
                     effective_exposure_h, median_fwhm_px, rejection_rate,
                     source_dir, notes, imported_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (s.target_id, s.device_profile_id, s.plan_slot_id, s.site_id, s.night_date,
                 s.date_start.isoformat() if s.date_start else None,
                 s.date_end.isoformat() if s.date_end else None,
                 s.sub_exposure_s, s.filter, s.mount_mode,
                 s.total_frames, s.accepted_frames, s.rejected_frames,
                 s.effective_exposure_h, s.median_fwhm_px, s.rejection_rate,
                 s.source_dir, s.notes, _utcnow()),
            )
            return int(cur.lastrowid)

    def find_by_key(self, target_id: int | None, device_id: str | None,
                    night_date: str | None, filter_name: str | None,
                    sub_exposure_s: float):
        """按 目标×夜×机身×滤镜×曝光 找可复用 session。"""
        row = self._db.conn.execute(
            """SELECT * FROM session
               WHERE target_id IS ?
                 AND device_profile_id IS ?
                 AND night_date IS ?
                 AND COALESCE(filter, 'UNKNOWN') = COALESCE(?, 'UNKNOWN')
                 AND ROUND(COALESCE(sub_exposure_s, 0), 3) = ROUND(?, 3)
               ORDER BY id LIMIT 1""",
            (target_id, device_id, night_date, filter_name, float(sub_exposure_s or 0.0)),
        ).fetchone()
        return row

    def update_summary(self, session_id: int, total: int, accepted: int, rejected: int,
                       effective_h: float, median_fwhm: float | None = None,
                       rejection_rate: float | None = None,
                       notes: str | None = None) -> None:
        rate = rejection_rate
        if rate is None:
            rate = (rejected / total) if total else 0.0
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE session SET total_frames=?, accepted_frames=?, rejected_frames=?,
                     effective_exposure_h=?, median_fwhm_px=?, rejection_rate=?,
                     notes=COALESCE(?, notes)
                   WHERE id=?""",
                (total, accepted, rejected, effective_h, median_fwhm, rate,
                 notes, session_id),
            )

    def get(self, session_id: int):
        return self._db.conn.execute("SELECT * FROM session WHERE id=?", (session_id,)).fetchone()

    def set_notes(self, session_id: int, notes: str | None) -> None:
        """0.6.0：筛片回填后记录筛片来源，站点据此判断“已筛/待筛”。"""
        with self._db.transaction() as conn:
            conn.execute("UPDATE session SET notes=? WHERE id=?", (notes, session_id))

    def update_window(self, session_id: int, date_start, date_end) -> None:
        """0.5.2：流式入库时按帧补齐 session 的起止时间（取更宽的时间窗）。"""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT date_start, date_end FROM session WHERE id=?", (session_id,)
            ).fetchone()
            if row is None:
                return
            old_start = _parse_dt(row["date_start"])
            old_end = _parse_dt(row["date_end"])
            new_start = date_start or old_start
            new_end = date_end or old_end
            if old_start and new_start and old_start < new_start:
                new_start = old_start
            if old_end and new_end and old_end > new_end:
                new_end = old_end
            conn.execute(
                "UPDATE session SET date_start=?, date_end=? WHERE id=?",
                (new_start.isoformat() if new_start else None,
                 new_end.isoformat() if new_end else None, session_id),
            )

    def replace_source_prefix(self, old_prefix: str, new_prefix: str) -> int:
        """布局迁移：同步 session.source_dir 前缀，GUI/报告仍能定位旧数据。"""
        old = str(Path(old_prefix))
        new = str(Path(new_prefix))
        pattern = old + os.sep + "%"
        with self._db.transaction() as conn:
            rows = conn.execute(
                "SELECT id FROM session WHERE source_dir = ? OR source_dir LIKE ?",
                (old, pattern),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE session SET source_dir=REPLACE(source_dir, ?, ?) WHERE id=?",
                    (old, new, row["id"]),
                )
        return len(rows)

    def set_plan_slot(self, session_id: int, slot_id: int) -> None:
        """导入自动匹配：把实际 session 关联到计划槽。"""
        with self._db.transaction() as conn:
            conn.execute("UPDATE session SET plan_slot_id=? WHERE id=?", (slot_id, session_id))

    def get_by_source_dir(self, source_dir: str):
        row = self._db.conn.execute(
            "SELECT * FROM session WHERE source_dir=? ORDER BY id DESC LIMIT 1",
            (str(source_dir),),
        ).fetchone()
        return row

    def list(self):
        rows = self._db.conn.execute("SELECT * FROM session ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def delete(self, session_id: int) -> None:
        """移除 session 记录及其帧索引（不删磁盘文件）。"""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM frame WHERE session_id=?", (session_id,))
            conn.execute("DELETE FROM session WHERE id=?", (session_id,))

    def delete_if_empty(self, session_id: int) -> bool:
        """0.7.2：机身纠偏后清掉已无帧的空 session；仍有帧则不动。"""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM frame WHERE session_id=?", (session_id,)
            ).fetchone()
            if int(row["n"] or 0) > 0:
                return False
            conn.execute("DELETE FROM session WHERE id=?", (session_id,))
            return True

    def update_qc_summary(self, session_id: int, accepted: int, rejected: int,
                          effective_h: float, median_fwhm: float | None,
                          rejection_rate: float) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE session SET accepted_frames=?, rejected_frames=?,
                     effective_exposure_h=?, median_fwhm_px=?, rejection_rate=?
                   WHERE id=?""",
                (accepted, rejected, effective_h, median_fwhm, rejection_rate, session_id),
            )

    def effective_h_by_target(self, target_id: int) -> float:
        row = self._db.conn.execute(
            "SELECT COALESCE(SUM(effective_exposure_h),0) AS s FROM session WHERE target_id=?",
            (target_id,),
        ).fetchone()
        return float(row["s"])

    def site_rows(self) -> list[dict]:
        """0.6.0 站点导出：一次分组查询拿到 session + 目标名 + 帧级计数。

        gain/binning 取该 session 帧里第一个非空值（session 自身字段多为空）。
        """
        rows = self._db.conn.execute(
            """SELECT s.id, s.target_id, s.device_profile_id, s.night_date,
                      s.filter, s.sub_exposure_s, s.gain,
                      s.date_start, s.date_end, s.effective_exposure_h, s.notes,
                      s.source_dir, s.plan_slot_id,
                      t.designation, t.common_name,
                      COUNT(f.id) AS frames,
                      SUM(CASE WHEN f.qc_status='ACCEPTED'
                                AND COALESCE(f.storage_state,'VAULT')<>'DELETED'
                               THEN 1 ELSE 0 END) AS accepted,
                      SUM(CASE WHEN f.qc_status IN ('EXTERNAL_REJECTED','REJECTED')
                               THEN 1 ELSE 0 END) AS rejected,
                      (SELECT f2.gain FROM frame f2
                        WHERE f2.session_id=s.id AND f2.role='LIGHT'
                          AND f2.gain IS NOT NULL
                        ORDER BY f2.id LIMIT 1) AS frame_gain,
                      (SELECT f2.binning FROM frame f2
                        WHERE f2.session_id=s.id AND f2.role='LIGHT'
                          AND f2.binning IS NOT NULL
                        ORDER BY f2.id LIMIT 1) AS frame_binning
               FROM session s
               LEFT JOIN target t ON t.id=s.target_id
               LEFT JOIN frame f ON f.session_id=s.id AND f.role='LIGHT'
               GROUP BY s.id
               ORDER BY COALESCE(s.night_date,''), s.id"""
        ).fetchall()
        return [dict(r) for r in rows]


class FrameRepo:
    def __init__(self, db):
        self._db = db

    def upsert(self, f) -> int | None:
        """按 content_hash 去重；已存在返回 None（跳过）。"""
        with self._db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM frame WHERE content_hash=?", (f.content_hash,)
            ).fetchone()
            if existing:
                return None
            cur = conn.execute(
                """INSERT INTO frame(
                     session_id, target_id, panel, role, file_path, content_hash,
                     width, height, exposure_s, date_obs, filter, gain, binning,
                     header_json, qc_status, reject_reason,
                     vault_path, workspace_path, storage_state)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f.session_id, f.target_id, f.panel, f.role, f.file_path, f.content_hash,
                 f.width, f.height, f.exposure_s, f.date_obs, f.filter or "UNKNOWN",
                 f.gain, f.binning, f.header_json, f.qc_status, f.reject_reason,
                 f.vault_path or f.file_path, f.workspace_path, f.storage_state),
            )
            return int(cur.lastrowid)

    def get_by_hash(self, content_hash: str):
        row = self._db.conn.execute(
            "SELECT * FROM frame WHERE content_hash=?", (content_hash,)
        ).fetchone()
        return dict(row) if row else None

    def get_by_path(self, file_path: str):
        """按落盘路径查已入库帧（0.5.2：重复整理/入库不再重读像素）。"""
        row = self._db.conn.execute(
            "SELECT * FROM frame WHERE file_path=? ORDER BY id DESC LIMIT 1",
            (str(file_path),),
        ).fetchone()
        return dict(row) if row else None

    def set_verdict(self, frame_id: int, status: str, reason: str | None) -> None:
        """外部筛片结论回写（不改文件、不重算像素指标）。"""
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE frame SET qc_status=?, reject_reason=? WHERE id=?",
                (status, reason, frame_id),
            )

    def set_session(self, frame_id: int, session_id: int) -> None:
        """0.7.2：把帧迁到另一个 session（按 FITS 头纠正旧数据里混在一起的机身）。"""
        with self._db.transaction() as conn:
            conn.execute("UPDATE frame SET session_id=? WHERE id=?", (session_id, frame_id))

    def update_import_meta(self, frame_id: int, target_id: int | None,
                           panel: str | None, vault_path: str | None = None,
                           workspace_path: str | None = None,
                           storage_state: str | None = None,
                           role: str | None = None) -> None:
        """重导入时补齐目标/面板/存储维度与帧类型（不覆盖已有关联）。"""
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE frame SET
                     target_id=COALESCE(?, target_id),
                     panel=COALESCE(?, panel),
                     vault_path=COALESCE(?, vault_path),
                     workspace_path=COALESCE(?, workspace_path),
                     storage_state=COALESCE(?, storage_state),
                     role=COALESCE(?, role)
                   WHERE id=?""",
                (target_id, panel, vault_path, workspace_path, storage_state,
                 role, frame_id),
            )

    def list_by_session(self, session_id: int, role: str = "LIGHT"):
        rows = self._db.conn.execute(
            "SELECT * FROM frame WHERE session_id=? AND role=? ORDER BY id",
            (session_id, role),
        ).fetchall()
        return [dict(r) for r in rows]

    def save_metrics(self, frame_id: int, m, status: str, reason: str | None) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE frame SET fwhm_px=?, eccentricity=?, bg_median=?, star_count=?,
                     saturated_px=?, max_elongation=?, max_trail_px=?, qc_status=?, reject_reason=?
                   WHERE id=?""",
                (m.fwhm_px, m.eccentricity, m.bg_median, m.star_count,
                 m.saturated_px, m.max_elongation, m.max_trail_px, status, reason, frame_id),
            )

    def override(self, frame_id: int, status: str, reason: str | None) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE frame SET qc_status=?, reject_reason=?, reject_override_by_user=1
                   WHERE id=?""",
                (status, reason, frame_id),
            )

    def get(self, frame_id: int):
        row = self._db.conn.execute("SELECT * FROM frame WHERE id=?", (frame_id,)).fetchone()
        return dict(row) if row else None

    def accepted_minutes(self, device_id: str, night_date: str) -> list[dict]:
        """某机身某夜按 目标×滤镜 汇总通过帧的有效分钟数（回写用）。

        只认 ACCEPTED 且 storage_state != DELETED 的 LIGHT 帧（第七期）。
        """
        rows = self._db.conn.execute(
            """SELECT s.target_id AS target_id, COALESCE(s.filter,'UNKNOWN') AS filter,
                      SUM(f.exposure_s)/60.0 AS minutes
               FROM frame f JOIN session s ON s.id=f.session_id
               WHERE f.role='LIGHT' AND f.qc_status='ACCEPTED'
                 AND COALESCE(f.storage_state, 'VAULT') <> 'DELETED'
                 AND s.device_profile_id=? AND s.night_date=?
               GROUP BY s.target_id, COALESCE(s.filter,'UNKNOWN')""",
            (device_id, night_date),
        ).fetchall()
        return [dict(r) for r in rows]

    def all_frames(self, role: str = "LIGHT") -> list[dict]:
        """全部帧（含存储状态），供 cull / archive 按路径匹配。"""
        rows = self._db.conn.execute(
            "SELECT * FROM frame WHERE role=? ORDER BY id", (role,)
        ).fetchall()
        return [dict(r) for r in rows]

    def screening_rows(self) -> list[dict]:
        """筛片清单数据源：库内全部未删除的 LIGHT 帧 + 目标/夜/机身/组维度。

        与 `all_frames` 的区别是补上 session/target 的展示字段，供
        `deepsky screen export` 生成 screen_input.csv 与 screen_groups.csv。
        """
        rows = self._db.conn.execute(
            """SELECT f.id, f.file_path, f.vault_path, f.workspace_path,
                      f.storage_state, f.qc_status, f.exposure_s, f.gain, f.binning,
                      f.filter AS frame_filter,
                      s.night_date, s.device_profile_id, s.filter AS session_filter,
                      COALESCE(f.target_id, s.target_id) AS target_id,
                      t.designation
               FROM frame f
               LEFT JOIN session s ON s.id=f.session_id
               LEFT JOIN target t ON t.id=COALESCE(f.target_id, s.target_id)
               WHERE f.role='LIGHT'
                 AND COALESCE(f.storage_state, 'VAULT') <> 'DELETED'
               ORDER BY f.id"""
        ).fetchall()
        return [dict(r) for r in rows]

    def status_index(self) -> dict[str, tuple[str, str | None]]:
        """路径/文件名 → (筛片状态, 原因)，供 group 只收通过或未筛帧。"""
        index: dict[str, tuple[str, str | None]] = {}
        for row in self.all_frames():
            state = str(row.get("storage_state") or "VAULT")
            value = ("DELETED", None) if state == "DELETED" else (
                row["qc_status"], row.get("reject_reason"))
            for key in ("vault_path", "workspace_path", "file_path"):
                raw = row.get(key)
                if not raw:
                    continue
                index.setdefault(str(raw).replace("\\", "/").lower(), value)
                index.setdefault(Path(raw).name.lower(), value)
        return index

    def set_storage(self, frame_id: int, vault_path: str | None,
                    workspace_path: str | None, storage_state: str) -> None:
        """更新双根路径与存储状态（不动 qc_status）。"""
        with self._db.transaction() as conn:
            conn.execute(
                """UPDATE frame SET vault_path=?, workspace_path=?, storage_state=?
                   WHERE id=?""",
                (vault_path, workspace_path, storage_state, frame_id),
            )

    def mark_deleted(self, frame_id: int) -> None:
        """cull --delete-rejected：文件已删除，保留判定记录但退出进度统计。"""
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE frame SET storage_state='DELETED' WHERE id=?", (frame_id,)
            )

    def replace_path_prefix(self, old_prefix: str, new_prefix: str) -> int:
        """布局迁移：把 file_path/vault_path/workspace_path 的前缀整体替换。"""
        old = str(Path(old_prefix))
        new = str(Path(new_prefix))
        pattern = old + os.sep + "%"
        with self._db.transaction() as conn:
            rows = conn.execute(
                """SELECT id FROM frame
                   WHERE file_path = ? OR file_path LIKE ?
                      OR vault_path = ? OR vault_path LIKE ?
                      OR workspace_path = ? OR workspace_path LIKE ?""",
                (old, pattern, old, pattern, old, pattern),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """UPDATE frame SET
                         file_path=REPLACE(file_path, ?, ?),
                         vault_path=REPLACE(vault_path, ?, ?),
                         workspace_path=REPLACE(workspace_path, ?, ?)
                       WHERE id=?""",
                    (old, new, old, new, old, new, row["id"]),
                )
        return len(rows)


class ChannelRepo:
    """目标×通道进度（0006）。通道进度只认通过外部筛片的 LIGHT 帧。"""

    def __init__(self, db):
        self._db = db

    def upsert(self, target_id: int, channel: str, ideal_h: float | None = None,
               ideal_source: str | None = None, note: str | None = None) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO target_channel(target_id, channel, ideal_h, ideal_source, note)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(target_id, channel) DO UPDATE SET
                     ideal_h=COALESCE(excluded.ideal_h, target_channel.ideal_h),
                     ideal_source=COALESCE(excluded.ideal_source, target_channel.ideal_source),
                     note=COALESCE(excluded.note, target_channel.note)""",
                (target_id, channel, ideal_h, ideal_source, note),
            )

    def ensure_from_frames(self, target_id: int) -> list[str]:
        """把该目标已入库 LIGHT 帧里出现的通道补进 target_channel。"""
        with self._db.transaction() as conn:
            rows = conn.execute(
                """SELECT DISTINCT COALESCE(f.filter, 'UNKNOWN') AS channel
                   FROM frame f JOIN session s ON s.id=f.session_id
                   WHERE s.target_id=? AND f.role='LIGHT'""",
                (target_id,),
            ).fetchall()
            for r in rows:
                conn.execute(
                    """INSERT INTO target_channel(target_id, channel)
                       VALUES (?,?) ON CONFLICT(target_id, channel) DO NOTHING""",
                    (target_id, r["channel"]),
                )
        return sorted(r["channel"] for r in rows)

    def list(self, target_id: int | None = None) -> list[dict]:
        sql = "SELECT * FROM target_channel"
        params: list = []
        if target_id is not None:
            sql += " WHERE target_id=?"
            params.append(target_id)
        sql += " ORDER BY target_id, channel"
        return [dict(r) for r in self._db.conn.execute(sql, params).fetchall()]

    def progress(self, target_id: int | None = None, channel: str | None = None) -> list[dict]:
        sql = "SELECT * FROM v_channel_progress"
        clauses: list[str] = []
        params: list = []
        if target_id is not None:
            clauses.append("target_id=?")
            params.append(target_id)
        if channel is not None:
            clauses.append("channel=?")
            params.append(channel)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY target_id, channel"
        return [dict(r) for r in self._db.conn.execute(sql, params).fetchall()]

    def progress_detailed(self, target_id: int | None = None) -> list[dict]:
        """通道进度 + 目标展示名，供 CLI/CSV 导出。"""
        sql = """SELECT v.*, t.designation, t.common_name
                 FROM v_channel_progress v
                 LEFT JOIN target t ON t.id = v.target_id"""
        params: list = []
        if target_id is not None:
            sql += " WHERE v.target_id=?"
            params.append(target_id)
        sql += " ORDER BY v.target_id, v.channel"
        return [dict(r) for r in self._db.conn.execute(sql, params).fetchall()]


class SettingsRepo:
    """通用键值配置（筛片标准等配置项持久化，0004）。"""

    def __init__(self, db):
        self._db = db

    def get_json(self, key: str, default=None):
        import json
        row = self._db.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def set_json(self, key: str, value) -> None:
        import json
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO settings(key, value, updated_at) VALUES (?,?,?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at""",
                (key, json.dumps(value, ensure_ascii=False), _utcnow()),
            )


class ArtifactRepo:
    """后期成品血缘与验收记录（第四期；表结构见 0001）。"""

    def __init__(self, db):
        self._db = db

    def register(self, target_id: int, kind: str, file_path: str | None = None,
                 parent_artifact_id: int | None = None, file_format: str | None = None,
                 notes: str | None = None) -> int:
        """登记成品；同目标同类型的新成品成为 current，旧版保留血缘。"""
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE artifact SET is_current=0 WHERE target_id=? AND kind=?",
                (target_id, kind),
            )
            cur = conn.execute(
                """INSERT INTO artifact(target_id, kind, file_path, file_format,
                     parent_artifact_id, created_at, is_current, notes)
                   VALUES (?,?,?,?,?,?,1,?)""",
                (target_id, kind, file_path, file_format, parent_artifact_id,
                 _utcnow(), notes),
            )
            return int(cur.lastrowid)

    def get(self, artifact_id: int) -> dict | None:
        row = self._db.conn.execute(
            "SELECT * FROM artifact WHERE id=?", (artifact_id,)
        ).fetchone()
        return dict(row) if row else None

    def list(self, target_id: int | None = None) -> list[dict]:
        sql = """SELECT a.*, t.designation FROM artifact a
                 LEFT JOIN target t ON t.id=a.target_id"""
        params: list = []
        if target_id is not None:
            sql += " WHERE a.target_id=?"
            params.append(target_id)
        sql += " ORDER BY a.id"
        return [dict(r) for r in self._db.conn.execute(sql, params).fetchall()]

    def record_acceptance(self, artifact_id: int, target_id: int, decision: str,
                          reject_reason: str | None = None, trigger_reshoot: bool = False,
                          deficit_min: float = 0.0, notes: str | None = None) -> int:
        with self._db.transaction() as conn:
            cur = conn.execute(
                """INSERT INTO acceptance(artifact_id, target_id, decision, reject_reason,
                     trigger_reshoot, reshoot_deficit_min, reviewed_at, notes)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (artifact_id, target_id, decision, reject_reason,
                 int(trigger_reshoot), float(deficit_min), _utcnow(), notes),
            )
            return int(cur.lastrowid)

    def list_acceptances(self, target_id: int | None = None) -> list[dict]:
        """验收记录（站点导出用：成品 → 最近一次验收结论）。"""
        sql = """SELECT a.*, t.designation FROM acceptance a
                 LEFT JOIN target t ON t.id=a.target_id"""
        params: list = []
        if target_id is not None:
            sql += " WHERE a.target_id=?"
            params.append(target_id)
        sql += " ORDER BY a.id"
        return [dict(r) for r in self._db.conn.execute(sql, params).fetchall()]

