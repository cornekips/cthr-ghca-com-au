"""Commands:  authorize | accounts | sync [table ...] | probe | migrate
Run from the app root:  venv/bin/python -m cthrsync <command>
"""
import json
import logging
import os
import secrets as pysecrets
import sys
import urllib.parse
from . import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def authorize():
    from .auth import bootstrap_for_code
    tm, client_id = bootstrap_for_code()
    state = pysecrets.token_urlsafe(16)
    url = config.AUTH_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": config.REDIRECT_URI,
        "scope": " ".join(config.SCOPES), "state": state})
    print("1. Open this URL and sign in to enableHR as the account's HR admin, then approve the scopes:\n\n  " + url)
    print("\n2. Your browser lands on the redirect URI (the page itself may show an error; that is fine).")
    print("   Copy the whole address-bar URL (or just the code). The code is valid for 5 minutes.\n")
    pasted = input("Paste redirect URL or code: ").strip()
    # Accept: the full redirect URL, "code=XXXX&state=YYYY", "XXXX&state=YYYY", or just the code.
    q = urllib.parse.parse_qs(pasted.split("?", 1)[-1])
    code = q["code"][0] if "code" in q else pasted.split("&")[0].strip()
    if "state" in q and q["state"][0] != state:
        sys.exit("State mismatch: this code came from a different authorize run. Run authorize again and use the new URL.")
    tm.exchange_code(code)
    print("Tokens stored in Secrets Manager secret", config.SECRET_TOKENS, "| accounts:", len(tm.account_ids))


def probe():
    """Print the SHAPE (keys only, no values) of one response per endpoint, to confirm the envelope and field names."""
    from .client import EnableHR
    api = EnableHR()
    def shape(x, d=0):
        if isinstance(x, dict):
            return {k: shape(v, d + 1) if d < 2 else type(v).__name__ for k, v in x.items()}
        if isinstance(x, list):
            return [shape(x[0], d + 1)] if x else []
        return type(x).__name__
    from . import config
    for a in (config.ACCOUNT_IDS or api.tokens.account_ids)[:1]:
        r = api.get(f"/accounts/{a}/employees", {"first": 1}, raw=True)
        print("headers:", {k: v for k, v in r.headers.items() if k.lower() in ("hasnextpage", "endcursor", "haspreviouspage")})
        print("employees envelope:", json.dumps(shape(r.json()), indent=2))
        r = api.get(f"/accounts/{a}/branches", {"first": 1})
        print("branches envelope:", json.dumps(shape(r), indent=2))


def accounts():
    """Identify each account the token can reach by its first branch name (reference data only; no employee data)."""
    import requests
    from .client import EnableHR, _items
    api = EnableHR()
    ids = api.tokens.account_ids
    print(f"token carries {len(ids)} account id(s); granted scopes: {' '.join(sorted(api.tokens.scopes))}")
    for a in ids:
        try:
            r = api.get(f"/accounts/{a}/branches", {"first": 1})
            nodes = _items(r) if r else []
            b = nodes[0] if nodes else {}
            print(f"  {a}  branch: {b.get('name')!r} (type {b.get('type')})")
        except requests.HTTPError as e:
            print(f"  {a}  HTTP {e.response.status_code}")


def migrate():
    """Apply sql/schema.sql (tables) then sql/reporting_views.sql (views for Metabase)."""
    from . import db
    base = os.path.join(os.path.dirname(__file__), "..", "sql")
    conn = db.connect()
    with conn, conn.cursor() as cur:
        for f in ("schema.sql", "reporting_views.sql"):
            cur.execute(open(os.path.join(base, f)).read())
    print("schema and reporting views applied")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "sync"
    if cmd == "authorize": authorize()
    elif cmd == "probe": probe()
    elif cmd == "accounts": accounts()
    elif cmd == "migrate": migrate()
    elif cmd == "sync":
        from . import sync
        sync.run(set(sys.argv[2:]) or None)
    else:
        sys.exit(__doc__)
