# cthr-ghca-com-au: enableHR to PostgreSQL sync

Mirrors enableHR (Citation HR) data into the `hr` schema of `ctrhr_db` on GHCA's shared RDS PostgreSQL, for Metabase.
Same pattern as the Visualcare mirror (Confluence GSA page 7): raw JSONB per record, change-only writes, guarded soft deletes,
credentials only in AWS Secrets Manager (GSA page 6a), instance role, TLS verify-full.

```
enableHR REST (https://rest.enablehr.com)  <- three-legged OAuth2, refresh token rotated in Secrets Manager
   |  Python, Plesk scheduled task (scripts/run_sync.sh)
   v
RDS PostgreSQL ctrhr_db:  hr.* raw mirror (16 tables)   reporting.* views   -> Metabase (read-only role)
```

## What is synced
Account lists: employees, candidates, branches, employment statuses/types, genders, honorifics, competencies, training groups, training roles.
Per employee: competencies, notes. **Off by default** (opt-in with `CTHR_INCLUDE_PAYROLL=1`): leave balances. **Further opt-in**
(`CTHR_INCLUDE_SENSITIVE=1`): payroll details, tax details, bank accounts. Retirement savings and unmasked TFN (`read:clear-tax-details`)
are never requested. Decide who may read the sensitive tables in Metabase before turning these on.

## Secrets (names only; values never in git or chat)
| Secret | Contents | Written by |
| --- | --- | --- |
| `cthr/enablehr/oauth` | `client_id` (`ghca`), `client_secret` | `scripts/bootstrap_secrets.py` |
| `cthr/enablehr/tokens` | rotating `refresh_token`, `access_token`, `expires_at`, `account_ids` | `python -m cthrsync authorize`, then each sync |
| `cthr/db/credentials` | `host`, `port`, `dbname=ctrhr_db`, `user=ctrhr_user`, `password` | `scripts/bootstrap_secrets.py` |

Instance role policy (`xero-app-ec2-role`, add alongside `visualcare-policy`):
```json
{ "Effect": "Allow", "Action": ["secretsmanager:GetSecretValue"],
  "Resource": ["arn:aws:secretsmanager:ap-southeast-2:<account-id>:secret:cthr/enablehr/oauth-*",
               "arn:aws:secretsmanager:ap-southeast-2:<account-id>:secret:cthr/db/credentials-*"] },
{ "Effect": "Allow", "Action": ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"],
  "Resource": "arn:aws:secretsmanager:ap-southeast-2:<account-id>:secret:cthr/enablehr/tokens-*" }
```

## Setup order
1. **Plesk Git error** ("destination path ... already exists and is not an empty directory"): on the server, move or delete
   `/var/www/vhosts/cthr.ghca.com.au/git/cthr-ghca-com-au.git` (it is left over from an earlier attempt), then add the repository again.
   Add the Plesk deploy key (Repository > Deploy key public part) to GitHub as a read-only deploy key. Deployment directory `/cthrsync`, mode Automatic.
2. DBeaver as `postgresmaster` on `ctrhr_db`: run `sql/admin_once.sql`.
3. From CloudShell/laptop: `python scripts/bootstrap_secrets.py` (hidden prompts), then attach the IAM policy above.
4. On the server: `python3 -m venv venv && venv/bin/pip install -r requirements.txt`;
   `curl -fsSL https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem -o shared/rds-global-bundle.pem`.
5. `venv/bin/python -m cthrsync migrate`
6. `venv/bin/python -m cthrsync authorize` (one-off, by an enableHR user with account access; see below).
7. `venv/bin/python -m cthrsync probe`, then `sync`. Schedule `bash .../cthrsync/scripts/run_sync.sh` in Plesk (suggest `15 */4 * * *`).

## Reporting views and the Metabase login
Metabase should read the `reporting.*` views, not `hr.*`. The views (`sql/reporting_views.sql`, applied by `migrate`) expose names, status, type,
department, position, dates, competency status and expiry, and candidates. They do **not** expose date of birth, street address, contacts,
emergency contacts, email addresses, gender, licence or document numbers, or note text. `employees.home_state` (state only) is the one
address-derived column. `sql/readonly_role.sql` creates `ctrhr_readonly`, which can read only those views and cannot write.
Order: deploy, run `migrate` (creates the views as `ctrhr_user`), run `readonly_role.sql` as `postgresmaster`, set the role's password in DBeaver
(never in git), repoint the dashboard cards at the views, then change the Metabase connection to `ctrhr_readonly`.

## HR notes
By default only note metadata is stored (topic, contact type, author, dates). The note body (`content`) can include sensitive HR matters, so
it is not copied. Set `CTHR_INCLUDE_NOTE_CONTENT=1` only with HR's approval, and restrict that table in Metabase.

## Scopes
Client `ghca` is registered for: `read:accounts:referencedata`, `read:employees`, `read:employees:payroll`, `read:accounts:users`, `read:accounts`, `read:hubs`
(and `manage:` versions). The sync requests only `read:accounts:referencedata` and `read:employees` (plus payroll if enabled).
Until enableHR adds `read:candidates`, `read:accounts:training` and `read:employees:training`, the candidates, competencies, training and
employee competency tables are skipped with a warning in the log. After they add them, set `CTHR_EXTRA_SCOPES` (see `config.py`), re-run `authorize`, and sync.

## Authorization caveats (three-legged OAuth)
- A person must approve once. The sync then runs as that user, so use a dedicated enableHR HR-admin account, not a personal one.
- Access tokens last 30 min. An unused refresh token expires after **14 days** and each refresh issues a new one (stored back automatically).
  If the sync is down for 14 days, run `authorize` again. A failed refresh exits non-zero with `ReauthRequired` in `logs/sync.log`.
- The redirect page `https://cthr.ghca.com.au/integration/oauth2/redirect_uri` does not need to exist: `authorize` takes the code pasted from the address bar (valid 5 min).

## Verified against enablehr.yaml (v1.0.0)
Paths, scopes and the list envelope `{pageInfo:{hasNextPage,endCursor}, data:[{cursor, retrieveLink, node:{...}}]}` match the spec
(`first`/`after` cursor paging). Lists return summaries only, so the sync also fetches each record's detail (employee addresses, contacts,
emergency contacts, position, start/end dates; note and competency detail) but only when its `dateUpdatedUTC` has changed.
Child rows are keyed `employeeId:itemId`. Leave balances, payroll, tax and bank details are one JSON document per employee
(AU and NZ sections). Employee detail holds personal data (DOB, home address, emergency contacts): grant Metabase access deliberately.

## Still to do after the first real run
Run `probe` once to confirm live responses match the spec, then add typed `reporting.*` views (headcount by branch/status/type,
tenure, leave liability, competency expiry/compliance) on top of `hr.*`.

## If staff numbers suddenly drop

The sync only soft-deletes (sets `deleted_at`); nothing is lost, and rows come back automatically when enableHR returns them again.
1. Stop the scheduled task (or set `CTHR_SKIP_DELETES=1` in `scripts/run_sync.sh`) so it stops hiding people.
2. Run `venv/bin/python -m cthrsync diagnose` (read-only, prints counts only). 200s on the sample of soft-deleted employees mean the
   people still exist and the list was incomplete (usually the signed-in enableHR user's access, or an API fault). 404s mean enableHR removed them.
3. Fix the cause, run `venv/bin/python -m cthrsync sync` once, then re-enable the schedule.
A run now refuses to soft-delete more than max(3, 3%) of a table (`CTHR_MAX_DELETE_FRACTION`), and a 404 part-way through a list fails the run.
Because enableHR has intermittently returned incomplete lists (3, 4 and 7 Dec 2026), a list that is short of known records by more than the guard allows is refetched up to `CTHR_LIST_RETRIES` times (default 3), `CTHR_LIST_RETRY_WAIT` seconds apart (default 30).

## Staff communications (HubSpot and ClickSend)
`python -m cthrsync comms` reads **Current** staff (same definition as `reporting.employees`, so the count matches the dashboard) with the
existing `cthr/db/credentials` login. It sets contact properties in HubSpot (`staff_department`, `citation_hr_status`, `citation_hr_employment_type`, `citation_hr_id`);
the **dynamic** HubSpot lists `Current GHCA Employees` (ID 455) and `Current GHCA Contractors` (456) filter on them, so leavers drop out by themselves.
Two ClickSend SMS lists are kept in step: `GHCA Staff - Current Employees` / `GHCA Staff - Current Contractors`.
Contract and LabourHire employment types are contractors. A leaver who already exists in HubSpot has their status updated to Terminated (never deleted, never created).
Emergency contacts are never read; names, emails and numbers are never logged.

One-off setup: HubSpot contact properties and the two dynamic lists (created 8 Dec 2026);
existing secret `visualcare/hubspot/token` (key `token`; scopes crm.objects.contacts read and write are enough, no lists scopes). The `visualcare-policy` already allows it.
Run order: `comms-probe` (keys only: confirm where emails and mobiles sit), `comms` (plan, counts only), `comms --limit 5 --send`, then `comms --send`.
Safety: stops if fewer than 50 Current staff are read, or if a run would remove more than max(3, 10%) of a list (`--allow-large-removals` to override).
ClickSend endpoints follow the Visualcare sync and are unverified: test with `--only clicksend --limit 5 --send` first.
Tests: `python3 tests/test_comms.py`.
