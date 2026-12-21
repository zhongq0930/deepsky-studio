-- 0006_channel_dimension.sql
-- 通道维度落库（清单 S2-8）：
--   1) frame 增加 gain / binning（可空，兼容旧数据与无该 FITS 头的设备）
--   2) plan_slot 增加 filter（计划按通道排期，后续导出/对照用）
--   3) target_channel：每个目标在每个通道上的理想积分与备注
--   4) v_channel_progress：只读进度视图；已积累只统计通过筛片的 LIGHT 帧
-- 说明：筛片由外部工具（PI SubframeSelector / AstroStack）完成，通过帧 = qc_status='ACCEPTED'。

ALTER TABLE frame ADD COLUMN gain REAL;
ALTER TABLE frame ADD COLUMN binning INT;

ALTER TABLE plan_slot ADD COLUMN filter TEXT;

CREATE TABLE IF NOT EXISTS target_channel (
  target_id INTEGER NOT NULL REFERENCES target(id),
  channel   TEXT NOT NULL,
  ideal_h   REAL,
  ideal_source TEXT,             -- 'RULE_TABLE'|'AI'|'USER'
  note      TEXT,
  PRIMARY KEY (target_id, channel)
);

CREATE VIEW IF NOT EXISTS v_channel_progress AS
SELECT
  tc.target_id,
  tc.channel,
  tc.ideal_h,
  tc.ideal_source,
  tc.note,
  COALESCE(SUM(
    CASE WHEN f.role = 'LIGHT' AND f.qc_status = 'ACCEPTED'
         THEN COALESCE(f.exposure_s, 0.0) ELSE 0.0 END
  ), 0.0) / 3600.0 AS accumulated_h,
  substr(MAX(
    CASE WHEN f.role = 'LIGHT' AND f.qc_status = 'ACCEPTED'
         THEN f.date_obs END
  ), 1, 10) AS last_shot_date,
  CASE
    WHEN tc.ideal_h IS NULL THEN NULL
    ELSE MAX(
      0.0,
      tc.ideal_h * 60.0 - COALESCE(SUM(
        CASE WHEN f.role = 'LIGHT' AND f.qc_status = 'ACCEPTED'
             THEN COALESCE(f.exposure_s, 0.0) ELSE 0.0 END
      ), 0.0) / 60.0
    )
  END AS gap_minutes
FROM target_channel tc
LEFT JOIN session s ON s.target_id = tc.target_id
LEFT JOIN frame f
  ON f.session_id = s.id
 AND COALESCE(f.filter, 'UNKNOWN') = tc.channel
GROUP BY tc.target_id, tc.channel;

CREATE INDEX IF NOT EXISTS idx_frame_filter ON frame(filter);
CREATE INDEX IF NOT EXISTS idx_session_target ON session(target_id);
CREATE INDEX IF NOT EXISTS idx_target_channel_channel ON target_channel(channel);
