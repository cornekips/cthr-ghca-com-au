-- Run ONCE as postgresmaster, connected to ctrhr_db, AFTER `python -m cthrsync migrate` has created the views
-- (the views must exist and be owned by ctrhr_user). Safe to re-run.
--
-- Creates ctrhr_readonly for Metabase: it can read the reporting views and nothing else.
-- It has no access to hr.* (the raw JSON with dates of birth, addresses and contacts) and cannot write.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ctrhr_readonly') THEN
    CREATE ROLE ctrhr_readonly LOGIN;
  END IF;
END $$;

-- Set the password separately, in DBeaver, with a long generated value. Never commit it:
--   ALTER ROLE ctrhr_readonly PASSWORD '<generated-password>';

GRANT CONNECT ON DATABASE ctrhr_db TO ctrhr_readonly;

-- Raw data stays private to the app user.
REVOKE ALL ON SCHEMA hr FROM PUBLIC;
REVOKE ALL ON SCHEMA hr FROM ctrhr_readonly;
REVOKE ALL ON ALL TABLES IN SCHEMA hr FROM ctrhr_readonly;

-- Reporting views only.
GRANT USAGE ON SCHEMA reporting TO ctrhr_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA reporting TO ctrhr_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE ctrhr_user IN SCHEMA reporting GRANT SELECT ON TABLES TO ctrhr_readonly;

-- Belt and braces: read-only session, and runaway queries are stopped.
ALTER ROLE ctrhr_readonly SET default_transaction_read_only = on;
ALTER ROLE ctrhr_readonly SET statement_timeout = '60s';
