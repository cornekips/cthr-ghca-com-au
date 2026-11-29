-- Run ONCE as postgresmaster in DBeaver, on database ctrhr_db (pattern from Confluence page 6a, step 1).
REVOKE CONNECT ON DATABASE ctrhr_db FROM PUBLIC;
GRANT CONNECT ON DATABASE ctrhr_db TO ctrhr_user;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT ALL ON SCHEMA public TO ctrhr_user;
-- Read-only role for Metabase. Set its password in DBeaver, store it in Secrets Manager, never in git.
-- CREATE ROLE ctrhr_readonly LOGIN PASSWORD '<set-in-dbeaver>';
-- GRANT CONNECT ON DATABASE ctrhr_db TO ctrhr_readonly;
-- After `migrate` has run:
-- GRANT USAGE ON SCHEMA reporting, hr TO ctrhr_readonly;
-- GRANT SELECT ON ALL TABLES IN SCHEMA reporting TO ctrhr_readonly;
-- GRANT SELECT ON hr.employees, hr.branches, hr.employee_competencies TO ctrhr_readonly;  -- grant sensitive tables deliberately
-- ALTER DEFAULT PRIVILEGES FOR ROLE ctrhr_user IN SCHEMA reporting GRANT SELECT ON TABLES TO ctrhr_readonly;
