-- 0003：plan_slot 增加最低高度（反馈 8：拍摄计划显示最高/最低高度）
ALTER TABLE plan_slot ADD COLUMN min_alt_deg REAL DEFAULT 0;
