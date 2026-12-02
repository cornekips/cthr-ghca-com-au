-- Read-only login for Metabase. Run as postgresmaster, connected to ctrhr_db, AFTER `python -m cthrsync migrate`
-- has created the reporting views (they must exist and be owned by ctrhr_user). Safe to re-run.
--
-- ctrhr_readonly can read the reporting views and nothing else. It has no access to hr.* (the raw JSON with
-- dates of birth, addresses and contacts), cannot create objects, and its sessions are read-only.
--
-- HOW TO RUN (RDS + DBeaver gotchas, learned 2 Dec 2026):
--  * Run as a SCRIPT: select all, then SQL Editor > Execute SQL Script (Alt+X). Ctrl+Enter runs ONE statement only.
--  * postgresmaster is not a true superuser on RDS and does not own ctrhr_db, hr or reporting, so GRANTs on them can
--    silently do nothing. Step 2 makes it a member of ctrhr_user and runs the grants as the owner.
--  * Set the password separately afterwards (long, generated, kept in a password manager, never in git):
--      ALTER ROLE ctrhr_readonly PASSWORD '<generated-password>';

-- 1. Create the login (a plain statement: DBeaver can split DO $$ blocks). Ignore "already exists" on a re-run.
CREATE ROLE ctrhr_readonly LOGIN;

-- 2. Act as the owner for the object grants.
GRANT ctrhr_user TO postgresmaster;
SET ROLE ctrhr_user;

GRANT CONNECT ON DATABASE ctrhr_db TO ctrhr_readonly;

-- Raw data stays private to the app user.
REVOKE ALL ON SCHEMA hr FROM PUBLIC;
REVOKE ALL ON SCHEMA hr FROM ctrhr_readonly;
REVOKE ALL ON ALL TABLES IN SCHEMA hr FROM ctrhr_readonly;

-- Reporting views only (existing now, and any view ctrhr_user creates later).
GRANT USAGE ON SCHEMA reporting TO ctrhr_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA reporting TO ctrhr_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA reporting GRANT SELECT ON TABLES TO ctrhr_readonly;

-- 3. Back to postgresmaster for the role-level settings.
RESET ROLE;
ALTER ROLE ctrhr_readonly SET default_transaction_read_only = on;
ALTER ROLE ctrhr_readonly SET statement_timeout = '60s';

-- 4. Verify (expect true, true, true, false, false):
-- SELECT has_database_privilege('ctrhr_readonly', 'ctrhr_db', 'CONNECT'),
--        has_schema_privilege('ctrhr_readonly', 'reporting', 'USAGE'),
--        has_table_privilege('ctrhr_readonly', 'reporting.employees', 'SELECT'),
--        has_schema_privilege('ctrhr_readonly', 'hr', 'USAGE'),
--        has_table_privilege('ctrhr_readonly', 'hr.employees', 'SELECT');
