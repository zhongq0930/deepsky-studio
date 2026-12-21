-- 0007_import_dimension.sql
-- 第二期导入维度：
--   1) frame.target_id：单帧各自带目标（不再只靠 session 间接归属）
--   2) frame.panel：马赛克面板作为帧属性，不再把 M16_1 这类面板落 _inbox
--   3) session.night_date：session 按 目标×夜×机身×滤镜×曝光 复用
-- 旧数据回填：frame.target_id 从所属 session 继承。

ALTER TABLE frame ADD COLUMN target_id INT REFERENCES target(id);
ALTER TABLE frame ADD COLUMN panel TEXT;

ALTER TABLE session ADD COLUMN night_date TEXT;

UPDATE frame
SET target_id = (SELECT s.target_id FROM session s WHERE s.id = frame.session_id)
WHERE target_id IS NULL;

UPDATE session
SET night_date = substr(date_start, 1, 10)
WHERE night_date IS NULL AND date_start IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_frame_target ON frame(target_id);
CREATE INDEX IF NOT EXISTS idx_frame_panel ON frame(panel);
CREATE INDEX IF NOT EXISTS idx_session_key
  ON session(target_id, device_profile_id, night_date, filter, sub_exposure_s);
