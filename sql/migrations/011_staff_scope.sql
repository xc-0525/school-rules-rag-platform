-- 011：业务处理人角色与业务域（阶段一角色分权）
--
-- 1) users.role 枚举扩值 student/staff/admin（ENUM 扩值必须 MODIFY，不能只 ADD COLUMN）；
-- 2) users 增加 staff_scope：仅 staff 生效，取值白名单
--    repair/ticket/reservation/lostfound/notice/knowledge，逗号分隔；
--    admin 视为拥有全部业务域，student 恒为空。
--
-- 存量数据不变：原 student/admin 账号 staff_scope 为空，行为与改造前一致。
-- 幂等：由 backend/scripts/apply_extension_migration.py 判断 COLUMN_TYPE 后再执行，
--       重复运行不会报错（脚本侧跳过，不在 SQL 里依赖 IF NOT EXISTS）。

ALTER TABLE users
  MODIFY COLUMN role ENUM('student','staff','admin') NOT NULL DEFAULT 'student'
    COMMENT '角色：student=学生 staff=业务处理人 admin=管理员';

ALTER TABLE users
  ADD COLUMN staff_scope VARCHAR(128) NOT NULL DEFAULT ''
    COMMENT '业务域（仅 staff）：repair,ticket,reservation,lostfound,notice,knowledge 逗号分隔';
