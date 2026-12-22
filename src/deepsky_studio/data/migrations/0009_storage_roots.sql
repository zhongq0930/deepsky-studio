-- 0009_storage_roots.sql — vault / workspace 双根（第七期）
--   vault_root     云同步目录：素材长期保存，唯一允许 organize 落位的地方
--   workspace_root 本地临时目录：分组/PI/日志等工作产物，与 vault 同盘时可硬链接
--
-- frame 增三列：
--   vault_path     素材在云盘的路径
--   workspace_path 本地工作副本路径（archive 删除后清空）
--   storage_state  'VAULT'|'WORKSPACE'|'BOTH'|'MISSING'|'DELETED'
-- 保留 qc_status：筛片结论与存储位置是两件事，DELETED 不影响历史判定记录。
-- 旧数据回填：历史 file_path 视为 vault 路径，storage_state 默认 VAULT。

ALTER TABLE frame ADD COLUMN vault_path TEXT;
ALTER TABLE frame ADD COLUMN workspace_path TEXT;
ALTER TABLE frame ADD COLUMN storage_state TEXT DEFAULT 'VAULT';

UPDATE frame
SET vault_path = file_path
WHERE vault_path IS NULL AND file_path IS NOT NULL;

UPDATE frame
SET storage_state = 'VAULT'
WHERE storage_state IS NULL;

-- 进度/缺口视图重建：只认 ACCEPTED 且 storage_state != DELETED 的 LIGHT 帧。
DROP VIEW IF EXISTS v_channel_progress;

CREATE VIEW v_channel_progress AS
SELECT
  tc.target_id,
  tc.channel,
  tc.ideal_h,
  tc.ideal_source,
  tc.note,
  COALESCE(SUM(
    CASE WHEN f.role = 'LIGHT' AND f.qc_status = 'ACCEPTED'
              AND COALESCE(f.storage_state, 'VAULT') <> 'DELETED'
         THEN COALESCE(f.exposure_s, 0.0) ELSE 0.0 END
  ), 0.0) / 3600.0 AS accumulated_h,
  substr(MAX(
    CASE WHEN f.role = 'LIGHT' AND f.qc_status = 'ACCEPTED'
              AND COALESCE(f.storage_state, 'VAULT') <> 'DELETED'
         THEN f.date_obs END
  ), 1, 10) AS last_shot_date,
  CASE
    WHEN tc.ideal_h IS NULL THEN NULL
    ELSE MAX(
      0.0,
      tc.ideal_h * 60.0 - COALESCE(SUM(
        CASE WHEN f.role = 'LIGHT' AND f.qc_status = 'ACCEPTED'
                  AND COALESCE(f.storage_state, 'VAULT') <> 'DELETED'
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

CREATE INDEX IF NOT EXISTS idx_frame_storage_state ON frame(storage_state);
CREATE INDEX IF NOT EXISTS idx_frame_vault_path ON frame(vault_path);
CREATE INDEX IF NOT EXISTS idx_frame_workspace_path ON frame(workspace_path);
