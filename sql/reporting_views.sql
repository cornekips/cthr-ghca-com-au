-- Reporting views for Metabase. Applied by `python -m cthrsync migrate` (runs as ctrhr_user, the owner of hr.*).
--
-- WHY: the raw tables hold the full enableHR JSON, including date of birth, home address, contacts,
-- emergency contacts and emails. These views expose only what reporting needs, as typed columns.
-- Names ARE included (staff may need to ask "which employees have an expired passport?").
--
-- NOT exposed anywhere below: date of birth, street address, suburb, postcode, phone numbers, email
-- addresses, emergency contacts, gender, licence/document numbers (issuerIdentifier), note text.
-- The only address-derived column is employees.home_state (state only); delete that line to drop it.
--
-- Views run with their owner's rights, so the read-only role can query them without any access to hr.*.
CREATE SCHEMA IF NOT EXISTS reporting;

CREATE OR REPLACE VIEW reporting.employees AS
SELECT
  e.id                                                           AS employee_id,
  nullif(e.raw_payload->>'employeeNumber', '')                   AS employee_number,
  nullif(trim(e.raw_payload->>'firstName'), '')                  AS first_name,
  nullif(trim(e.raw_payload->>'surname'), '')                    AS surname,
  nullif(trim(e.raw_payload->>'preferredName'), '')              AS preferred_name,
  nullif(trim(concat_ws(' ', nullif(trim(e.raw_payload->>'firstName'), ''),
                             nullif(trim(e.raw_payload->>'surname'), ''))), '') AS full_name,
  e.raw_payload->>'employmentStatus'                             AS status,
  e.raw_payload->>'employmentType'                               AS employment_type,
  replace(coalesce(e.raw_payload->>'employmentType', '(not recorded)'), '_', ' ') AS employment_type_label,
  coalesce(e.raw_payload->'ownerBranch'->>'name', '(not recorded)') AS department,
  nullif(trim(e.raw_payload->>'positionTitle'), '')              AS position_title,
  nullif(e.raw_payload->>'commencementDate', '')::timestamptz    AS start_date,
  nullif(e.raw_payload->>'endDate', '')::timestamptz             AS end_date,
  e.raw_payload->>'reportsToId'                                  AS reports_to_id,
  nullif(trim(e.raw_payload->'personalAddress'->>'state'), '')   AS home_state,
  (e.raw_payload->>'employmentStatus' = 'Current')               AS is_current,
  (e.raw_payload->>'oldEmployeeId' IS NOT NULL)                  AS is_transfer_in,
  (e.raw_payload->>'commencementDate' IS NOT NULL
     AND e.raw_payload->>'oldEmployeeId' IS NULL
     AND e.raw_payload->>'employmentStatus' <> 'Merged')         AS counts_as_starter,
  (e.raw_payload->>'employmentStatus' = 'Terminated'
     AND e.raw_payload->>'endDate' IS NOT NULL)                  AS counts_as_leaver,
  (e.raw_payload ? '_detail_forbidden')                          AS detail_restricted,
  e.synced_at
FROM hr.employees e
WHERE e.deleted_at IS NULL
  -- Records are excluded so headcount, turnover, attrition and training are not inflated (see
  -- reporting.excluded_employee_records, which lists them for HR to clean up in enableHR):
  --  1. Blank shells: no name, number, date of birth or contacts, but a branch, type and start date (for example converted
  --     candidates who never completed onboarding). enableHR reports them as Current; its own current-records screen omits them.
  --  2. Current records with a name but no employee number AND no position title (not onboarded yet, or test records). Only
  --     Current records: leavers with the same gaps really worked here and stay counted.
  --  3. Branches that are not part of GHCA workforce reporting: 'Open Sky Psychology' and the '|Testing Branch' (test data).
  --     enableHR's own current-records list leaves these out too. Edit the list in both views below to change this.
  -- Records enableHR will not open for this login (403) keep only a summary, so rules 1 and 2 do not apply to them.
  AND NOT (
        (NOT (e.raw_payload ? '_detail_forbidden') AND (
            (nullif(trim(e.raw_payload->>'firstName'), '') IS NULL AND nullif(trim(e.raw_payload->>'surname'), '') IS NULL)
            OR (coalesce(e.raw_payload->>'employmentStatus', '') = 'Current'
                AND nullif(trim(e.raw_payload->>'employeeNumber'), '') IS NULL
                AND nullif(trim(e.raw_payload->>'positionTitle'), '') IS NULL)))
        OR coalesce(e.raw_payload->'ownerBranch'->>'name', '') IN ('Open Sky Psychology', '|Testing Branch'));

-- The excluded records, so HR can find and tidy them in enableHR. Names are included for the named ones (as in reporting.employees).
DROP VIEW IF EXISTS reporting.blank_employee_records;
CREATE OR REPLACE VIEW reporting.excluded_employee_records AS
SELECT
  e.id                                                           AS employee_id,
  CASE WHEN coalesce(e.raw_payload->'ownerBranch'->>'name', '') IN ('Open Sky Psychology', '|Testing Branch')
       THEN 'Branch left out of GHCA workforce reporting'
       WHEN nullif(trim(e.raw_payload->>'firstName'), '') IS NULL AND nullif(trim(e.raw_payload->>'surname'), '') IS NULL
       THEN 'Blank record: no name recorded'
       ELSE 'Current with no employee number or position title' END AS reason,
  nullif(trim(concat_ws(' ', nullif(trim(e.raw_payload->>'firstName'), ''),
                             nullif(trim(e.raw_payload->>'surname'), ''))), '') AS full_name,
  e.raw_payload->>'employmentStatus'                             AS status,
  replace(coalesce(e.raw_payload->>'employmentType', '(not recorded)'), '_', ' ') AS employment_type_label,
  coalesce(e.raw_payload->'ownerBranch'->>'name', '(not recorded)') AS department,
  nullif(e.raw_payload->>'commencementDate', '')::timestamptz    AS start_date,
  nullif(e.raw_payload->>'dateCreatedUTC', '')::timestamptz      AS created_date,
  nullif(e.raw_payload->>'conversionDateUTC', '')                AS conversion_date,
  e.synced_at
FROM hr.employees e
WHERE e.deleted_at IS NULL
  AND (
        (NOT (e.raw_payload ? '_detail_forbidden') AND (
            (nullif(trim(e.raw_payload->>'firstName'), '') IS NULL AND nullif(trim(e.raw_payload->>'surname'), '') IS NULL)
            OR (coalesce(e.raw_payload->>'employmentStatus', '') = 'Current'
                AND nullif(trim(e.raw_payload->>'employeeNumber'), '') IS NULL
                AND nullif(trim(e.raw_payload->>'positionTitle'), '') IS NULL)))
        OR coalesce(e.raw_payload->'ownerBranch'->>'name', '') IN ('Open Sky Psychology', '|Testing Branch'));

CREATE OR REPLACE VIEW reporting.employee_competencies AS
SELECT
  ec.id                                                          AS record_id,
  e.employee_id,
  e.full_name                                                    AS employee_name,
  e.employee_number,
  e.status                                                       AS employee_status,
  e.department,
  e.employment_type_label,
  ec.raw_payload->'refCompetency'->>'id'                         AS competency_id,
  trim(ec.raw_payload->'refCompetency'->>'name')                 AS competency,
  c.raw_payload->>'type'                                         AS competency_type,
  c.raw_payload->'group'->>'name'                                AS competency_group,
  ec.raw_payload->>'status'                                      AS status,
  nullif(ec.raw_payload->>'dateCompleted', '')::timestamptz      AS completed_date,
  nullif(ec.raw_payload->>'expiryDate', '')::timestamptz         AS expiry_date,
  (nullif(ec.raw_payload->>'expiryDate', '')::timestamptz::date - current_date) AS days_to_expiry,
  nullif(trim(ec.raw_payload->>'issuingAuthority'), '')          AS issuing_authority,
  (ec.raw_payload ? '_detail_forbidden')                         AS detail_restricted,
  ec.synced_at
FROM hr.employee_competencies ec
JOIN reporting.employees e ON e.employee_id = ec.parent_id
LEFT JOIN hr.competencies c ON c.id = ec.raw_payload->'refCompetency'->>'id' AND c.deleted_at IS NULL
WHERE ec.deleted_at IS NULL;

CREATE OR REPLACE VIEW reporting.candidates AS
SELECT
  c.id                                                           AS candidate_id,
  nullif(c.raw_payload->>'candidateNumber', '')                  AS candidate_number,
  nullif(trim(c.raw_payload->>'firstName'), '')                  AS first_name,
  nullif(trim(c.raw_payload->>'surname'), '')                    AS surname,
  nullif(trim(c.raw_payload->>'preferredName'), '')              AS preferred_name,
  nullif(trim(concat_ws(' ', nullif(trim(c.raw_payload->>'firstName'), ''),
                             nullif(trim(c.raw_payload->>'surname'), ''))), '') AS full_name,
  c.raw_payload->>'candidateStatus'                              AS status,
  coalesce(c.raw_payload->'ownerBranch'->>'name', '(not recorded)') AS department,
  nullif(trim(c.raw_payload->>'positionTitle'), '')              AS position_title,
  nullif(c.raw_payload->>'dateCreatedUTC', '')::timestamptz      AS created_date,
  nullif(c.raw_payload->>'proposedCommencementDate', '')::timestamptz AS proposed_start_date,
  nullif(c.raw_payload->>'weekDaysInSystem', '')::numeric        AS weekdays_in_system,
  (c.raw_payload->>'candidateStatus' = 'Current')                AS is_active,
  (c.raw_payload ? '_detail_forbidden')                          AS detail_restricted,
  c.synced_at
FROM hr.candidates c
WHERE c.deleted_at IS NULL;

CREATE OR REPLACE VIEW reporting.branches AS
SELECT b.id                                   AS branch_id,
       b.raw_payload->>'name'                 AS name,
       b.raw_payload->>'type'                 AS type,
       b.raw_payload->>'path'                 AS path,
       b.raw_payload->'parent'->>'name'       AS parent_name
FROM hr.branches b
WHERE b.deleted_at IS NULL;

CREATE OR REPLACE VIEW reporting.competency_catalogue AS
SELECT c.id                                   AS competency_id,
       trim(c.raw_payload->>'name')           AS competency,
       c.raw_payload->>'type'                 AS competency_type,
       c.raw_payload->'group'->>'name'        AS competency_group
FROM hr.competencies c
WHERE c.deleted_at IS NULL;

-- Latest run per table (replaces card queries on hr.sync_runs).
CREATE OR REPLACE VIEW reporting.sync_status AS
SELECT DISTINCT ON (table_name) table_name, ran_at AS last_run, row_count AS rows_in_last_run, deleted AS soft_deleted
FROM hr.sync_runs
ORDER BY table_name, ran_at DESC;
