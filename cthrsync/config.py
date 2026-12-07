"""Settings. No secrets here: names of secrets only (see docs/aws-secrets.md)."""
import os

REGION = os.environ.get("AWS_REGION", "ap-southeast-2")

# AWS Secrets Manager secret names (convention: <platform>/<area>/<name>, as visualcare/db/credentials)
SECRET_OAUTH = os.environ.get("CTHR_SECRET_OAUTH", "cthr/enablehr/oauth")    # client_id, client_secret
SECRET_TOKENS = os.environ.get("CTHR_SECRET_TOKENS", "cthr/enablehr/tokens")  # rotating refresh token
SECRET_DB = os.environ.get("CTHR_SECRET_DB", "cthr/db/credentials")           # host, port, dbname, user, password

REDIRECT_URI = os.environ.get(
    "CTHR_REDIRECT_URI", "https://cthr.ghca.com.au/integration/oauth2/redirect_uri")
# enablehr.yaml lists two servers, rest.enablehr.com and rest.citationhr.com. Use "citationhr" only if the
# vendor confirms the client's scopes live on the Citation HR login server (tokens are per server).
APPLICATION = os.environ.get("CTHR_APPLICATION", "enablehr")
AUTH_URL = f"https://login.{APPLICATION}.com/oauth/authorize"
TOKEN_URL = f"https://login.{APPLICATION}.com/oauth/token"
API_BASE = f"https://rest.{APPLICATION}.com"

# Payroll scope covers leave balances, payroll, tax (TFN masked) and bank details.
# Off by default: turn on deliberately, and restrict who can read those tables in Metabase.
INCLUDE_PAYROLL = os.environ.get("CTHR_INCLUDE_PAYROLL", "0") == "1"
# HR note bodies (free text, includes notes flagged "sensitive"). Off: only topic, contact type, author and dates are stored.
INCLUDE_NOTE_CONTENT = os.environ.get("CTHR_INCLUDE_NOTE_CONTENT", "0") == "1"
# Only meaningful when INCLUDE_PAYROLL=1: also pull payroll-details, tax-details, bank-accounts.
INCLUDE_SENSITIVE = os.environ.get("CTHR_INCLUDE_SENSITIVE", "0") == "1"

# Scopes the enableHR client "ghca" is registered for (from the invalid_scope reply, 30 Nov 2026):
# read:accounts:referencedata, read:employees, read:employees:payroll, read:accounts:users, read:accounts, read:hubs.
# read:candidates, read:accounts:training and read:employees:training are NOT on the client yet: ask enableHR to add
# them, then set CTHR_EXTRA_SCOPES="read:candidates read:accounts:training read:employees:training" and re-run authorize.
SCOPES = ["read:accounts:referencedata", "read:employees"]
if INCLUDE_PAYROLL:
    SCOPES.append("read:employees:payroll")
SCOPES += os.environ.get("CTHR_EXTRA_SCOPES", "").split()

# Comma-separated enableHR account ids to sync. REQUIRED when the token carries more than one account.
ACCOUNT_IDS = [a.strip() for a in os.environ.get("CTHR_ACCOUNT_IDS", "").split(",") if a.strip()]

PAGE_SIZE = 100
CA_BUNDLE = os.environ.get("CTHR_RDS_CA", os.path.join(os.path.dirname(__file__), "..", "shared", "rds-global-bundle.pem"))
# Never soft-delete more than max(3, 3%) of a table in one run. enableHR terminates people rather than deleting
# them, so a larger drop almost always means the API returned an incomplete list (not that staff vanished).
# Override with CTHR_MAX_DELETE_FRACTION (e.g. 0.2 for a deliberate large clean-up).
MAX_DELETE_FRACTION = float(os.environ.get("CTHR_MAX_DELETE_FRACTION", "0.03"))
# Emergency switch: CTHR_SKIP_DELETES=1 makes a sync add and update rows but never soft-delete any.
SKIP_DELETES = os.environ.get("CTHR_SKIP_DELETES", "0") == "1"
# enableHR sometimes returns an incomplete list (seen 3-4 Dec and 7 Dec 2026: 25-57 records short, then complete minutes later).
# When a list is short of records we already hold by more than the delete guard allows, refetch it this many times,
# waiting this many seconds between tries, before the sync decides anything.
LIST_RETRIES = int(os.environ.get("CTHR_LIST_RETRIES", "3"))
LIST_RETRY_WAIT = int(os.environ.get("CTHR_LIST_RETRY_WAIT", "30"))
