-- 工作计划开始时间（2026-11-19），服务于项目甘特图。执行于单事务。
-- 计划结束沿用既有 due_at；实际开始/完成由活动记录与 completed_at 推导，不加列。
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE t_works ADD COLUMN IF NOT EXISTS planned_start_at timestamptz;
COMMIT;
