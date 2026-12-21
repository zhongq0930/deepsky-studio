-- 0005：frame 增加线状源全长指标（判卫星/飞机线：长且细才判，避免噪点误判）
ALTER TABLE frame ADD COLUMN max_trail_px REAL DEFAULT 0;
