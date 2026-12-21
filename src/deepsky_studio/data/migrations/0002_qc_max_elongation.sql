-- 0002_qc_max_elongation.sql — frame 增加最大源长宽比（卫星/飞机线判据，工作台实时重算需要）
ALTER TABLE frame ADD COLUMN max_elongation REAL DEFAULT 0;
