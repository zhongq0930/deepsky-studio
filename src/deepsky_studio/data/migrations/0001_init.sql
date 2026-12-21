-- 0001_init.sql — 初始 schema（《开发方案》9.1）
-- 时刻一律存 UTC（TEXT ISO8601）。文件按引用 + 内容哈希，不复制原素材。

CREATE TABLE IF NOT EXISTS catalog (
  id TEXT PRIMARY KEY,
  display_name TEXT,
  source_kind TEXT,               -- 'BUILTIN'|'IMPORTED'|'VIRTUAL'
  target_count INT,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS site (
  id INTEGER PRIMARY KEY,
  name TEXT,
  lat REAL, lon REAL, elevation_m REAL,
  bortle INT, sqm REAL, timezone TEXT,
  horizon_mask_path TEXT
);

CREATE TABLE IF NOT EXISTS device_profile (
  id TEXT PRIMARY KEY,
  display_name TEXT, yaml_path TEXT,
  mount_type TEXT,                -- 'ALTAZ'|'EQUATORIAL'
  sensor_type TEXT,               -- 'OSC'|'MONO'
  focal_length_mm REAL, aperture_mm REAL, pixel_size_um REAL,
  res_x INT, res_y INT, bit_depth INT,
  wide_focal_mm REAL, wide_res_x INT, wide_res_y INT,
  fov_x_deg REAL, fov_y_deg REAL, image_scale_aspx REAL,   -- 派生缓存
  can_darks INT, can_flats INT, can_bias INT,
  internal_dark INT, needs_software_flat INT,
  max_sub_exposure_s REAL,
  siril_sensor_preset TEXT,
  site_id INT REFERENCES site(id),
  created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS target (
  id INTEGER PRIMARY KEY,
  catalog_id TEXT REFERENCES catalog(id),
  source TEXT NOT NULL,
  designation TEXT,
  common_name TEXT,
  ra_deg REAL, dec_deg REAL,
  angular_size_arcmin REAL, angular_size_minor_arcmin REAL,
  object_type TEXT,
  surface_brightness REAL, magnitude REAL,
  ideal_integration_h REAL,
  ideal_source TEXT,              -- 'RULE_TABLE'|'AI'|'USER'
  shoot_state TEXT DEFAULT '未拍',
  plan_state  TEXT DEFAULT '未列入',
  review_state TEXT DEFAULT '无',
  accumulated_effective_h REAL DEFAULT 0,
  UNIQUE(ra_deg, dec_deg, designation)
);

CREATE TABLE IF NOT EXISTS plan_night (
  id INTEGER PRIMARY KEY,
  device_profile_id TEXT REFERENCES device_profile(id),
  night_date TEXT, version INT,
  night_window_start TEXT, night_window_end TEXT,   -- UTC
  per_night_cap INT, switch_time_min REAL,
  altitude_min REAL, altitude_max REAL, moon_sep_min REAL,
  moon_illum_pct REAL, constraints_json TEXT,
  generated_at TEXT, is_active INT
);

CREATE TABLE IF NOT EXISTS plan_slot (
  id INTEGER PRIMARY KEY,
  plan_night_id INT REFERENCES plan_night(id),
  target_id INT REFERENCES target(id),
  start_utc TEXT, end_utc TEXT,
  planned_exposure_min REAL,
  remaining_before_min REAL,
  max_alt_deg REAL, moon_sep_deg REAL, astro_summary TEXT,
  framing_warning TEXT,
  status TEXT
);

CREATE TABLE IF NOT EXISTS session (
  id INTEGER PRIMARY KEY,
  target_id INT REFERENCES target(id),
  device_profile_id TEXT REFERENCES device_profile(id),
  plan_slot_id INT REFERENCES plan_slot(id),
  site_id INT REFERENCES site(id),
  date_start TEXT, date_end TEXT,                   -- UTC
  sub_exposure_s REAL, filter TEXT, mount_mode TEXT,
  dither_enabled INT, gain REAL, offset REAL, sensor_temp_c REAL,
  transparency INT, seeing INT, moon_phase REAL, humidity REAL, notes TEXT,
  total_frames INT, accepted_frames INT, rejected_frames INT,
  effective_exposure_h REAL,
  median_fwhm_px REAL, rejection_rate REAL,
  source_dir TEXT NOT NULL, imported_at TEXT
);

CREATE TABLE IF NOT EXISTS frame (
  id INTEGER PRIMARY KEY,
  session_id INT REFERENCES session(id),
  role TEXT NOT NULL,               -- 'LIGHT'|'DARK'|'FLAT'|'BIAS'
  file_path TEXT NOT NULL,
  content_hash TEXT NOT NULL,       -- 像素数据哈希
  width INT, height INT, channels INT, bit_depth INT,
  exposure_s REAL, date_obs TEXT, filter TEXT,
  header_json TEXT,
  is_debayered INT,
  fwhm_px REAL, fwhm_arcsec REAL, eccentricity REAL,
  bg_median REAL, bg_gradient REAL, star_count INT,
  saturated_px INT, rms_residual REAL,
  integrity_ok INT,
  qc_status TEXT,                   -- 'PENDING'|'ACCEPTED'|'REJECTED'|'UNSURE'
  reject_reason TEXT,
  reject_override_by_user INT,
  UNIQUE(content_hash)
);

CREATE TABLE IF NOT EXISTS artifact (
  id INTEGER PRIMARY KEY,
  target_id INT REFERENCES target(id),
  kind TEXT NOT NULL,
  file_path TEXT, file_format TEXT, bit_depth INT,
  stage TEXT, version_label TEXT,
  parent_artifact_id INT REFERENCES artifact(id),
  created_at TEXT, is_current INT, notes TEXT
);

CREATE TABLE IF NOT EXISTS artifact_frame (
  artifact_id INT REFERENCES artifact(id),
  frame_id INT REFERENCES frame(id),
  weight REAL, was_rejected INT,
  PRIMARY KEY (artifact_id, frame_id)
);

CREATE TABLE IF NOT EXISTS artifact_recipe (
  artifact_id INT REFERENCES artifact(id),
  backend TEXT, backend_version TEXT,
  script_text TEXT, params_json TEXT,
  started_at TEXT, finished_at TEXT, exit_status TEXT, log_path TEXT,
  PRIMARY KEY (artifact_id, backend, started_at)
);

CREATE TABLE IF NOT EXISTS acceptance (
  id INTEGER PRIMARY KEY,
  artifact_id INT REFERENCES artifact(id),
  target_id INT REFERENCES target(id),
  decision TEXT,                    -- 'ACCEPTED'|'REJECTED'
  reject_reason TEXT, trigger_reshoot INT,
  reshoot_deficit_min REAL,
  reviewed_at TEXT, notes TEXT
);

CREATE TABLE IF NOT EXISTS task (
  id INTEGER PRIMARY KEY,
  session_id INT, artifact_id INT,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  depends_on_json TEXT, input_hash TEXT, output_artifact_id INT,
  progress_pct REAL, message TEXT,
  attempts INT DEFAULT 0, max_attempts INT DEFAULT 2,
  queued_at TEXT, started_at TEXT, finished_at TEXT, error_text TEXT, log_path TEXT
);

CREATE TABLE IF NOT EXISTS recipe_template (
  id INTEGER PRIMARY KEY,
  name TEXT, scope TEXT, applies_to_stage TEXT,
  backend TEXT, params_json TEXT, is_builtin INT, created_by TEXT,
  usage_count INT DEFAULT 0, last_used_at TEXT, notes TEXT
);

CREATE VIEW IF NOT EXISTS v_catalog_progress AS
SELECT c.id, c.display_name,
       COUNT(t.id) AS total,
       SUM(CASE WHEN t.review_state='已验收' THEN 1 ELSE 0 END) AS accepted,
       SUM(CASE WHEN t.plan_state='需补拍' THEN 1 ELSE 0 END) AS need_reshoot
FROM catalog c LEFT JOIN target t ON t.catalog_id=c.id GROUP BY c.id;

CREATE INDEX IF NOT EXISTS idx_target_catalog ON target(catalog_id);
CREATE INDEX IF NOT EXISTS idx_target_plan_state ON target(plan_state);
CREATE INDEX IF NOT EXISTS idx_plan_slot_night ON plan_slot(plan_night_id);
CREATE INDEX IF NOT EXISTS idx_frame_session ON frame(session_id);
