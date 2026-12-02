-- Run ONCE as postgresmaster in DBeaver, on database ctrhr_db (pattern from Confluence page 6a, step 1).
REVOKE CONNECT ON DATABASE ctrhr_db FROM PUBLIC;
GRANT CONNECT ON DATABASE ctrhr_db TO ctrhr_user;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO ctrhr_user;
-- Read-only role for Metabase: see sql/readonly_role.sql (run it after `migrate` has created the reporting views).
