-- Run as the app user (ctrhr_user) on ctrhr_db:  venv/bin/python -m cthrsync migrate
-- Raw mirror: one JSONB document per enableHR record, like the Visualcare raw mirror.
CREATE SCHEMA IF NOT EXISTS hr;
CREATE SCHEMA IF NOT EXISTS reporting;

CREATE TABLE IF NOT EXISTS hr.sync_runs (
  id bigserial PRIMARY KEY, ran_at timestamptz NOT NULL DEFAULT now(),
  table_name text NOT NULL, row_count int, deleted int, seconds numeric);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'branches','employment_statuses','employment_types','genders','honorifics',
    'competencies','training_groups','training_roles','candidates','employees',
    'employee_competencies','employee_notes',
    'employee_leave_balances','employee_payroll_details','employee_tax_details','employee_bank_accounts']
  LOOP
    EXECUTE format($f$CREATE TABLE IF NOT EXISTS hr.%I (
      id text PRIMARY KEY, parent_id text, raw_payload jsonb NOT NULL,
      synced_at timestamptz NOT NULL DEFAULT now(),
      last_seen_at timestamptz NOT NULL DEFAULT now(), deleted_at timestamptz)$f$, t);
    EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON hr.%I (parent_id)', t || '_parent_idx', t);
  END LOOP;
END $$;

CREATE OR REPLACE VIEW reporting.sync_freshness AS
SELECT table_name, max(ran_at) AS last_run, (array_agg(row_count ORDER BY ran_at DESC))[1] AS row_count
FROM hr.sync_runs GROUP BY table_name;
-- Typed reporting views (employees, leave, compliance) come AFTER `probe` confirms the real field names.
