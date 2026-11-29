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

## Authorization caveats (three-legged OAuth)
- A person must approve once. The sync then runs as that user, so use a dedicated enableHR HR-admin account, not a personal one.
- Access tokens last 30 min. An unused refresh token expires after **14 days** and each refresh issues a new one (stored back automatically).
  If the sync is down for 14 days, run `authorize` again. A failed refresh exits non-zero with `ReauthRequired` in `logs/sync.log`.
- The redirect page `https://cthr.ghca.com.au/integration/oauth2/redirect_uri` does not need to exist: `authorize` takes the code pasted from the address bar (valid 5 min).

## Not yet confirmed
The OpenAPI file (`rest.enablehr.com/enablehr.yaml`) is behind an AWS WAF challenge and could not be fetched here; this was built from the
endpoint pages at developer.enablehr.com, which do not list response fields. Pagination follows the documented `first`/`after`/`endCursor`/`hasNextPage`
(body or headers) and the client tolerates common envelopes. Run `probe` first, then add typed `reporting.*` views for employees, leave and compliance.
