-- 并发写路径辅助索引（幂等由 backend/scripts/apply_extension_migration.py 的 index_exists 保证）
-- 目的：缩短用户行锁/位置行锁持有时间内查询窗口判重、限额统计与容量计数的耗时
ALTER TABLE tickets ADD INDEX idx_tickets_user_created (user_id, created_at);
ALTER TABLE repair_requests ADD INDEX idx_repairs_user_created (user_id, created_at);
ALTER TABLE repair_requests ADD INDEX idx_repairs_dup (user_id, building, room, category, created_at);
ALTER TABLE location_reservations ADD INDEX idx_resv_slot_status (location_id, res_date, slot, status);
ALTER TABLE location_reservations ADD INDEX idx_resv_user_status_date (user_id, status, res_date);
