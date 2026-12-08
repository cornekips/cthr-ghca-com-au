"""Commands:  authorize | accounts | sync [table ...] | probe | diagnose | migrate | comms-probe | comms [--send]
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


def diagnose():
    """Read-only. Compare what enableHR returns now with what the database holds, to find out why people vanished.
    Prints counts only (no names, ids or personal data). Does not write to the database or to enableHR."""
    import collections
    import requests
    from . import db
    from .client import EnableHR
    api = EnableHR()
    accts = config.ACCOUNT_IDS or api.tokens.account_ids
    if len(accts) != 1:
        sys.exit(f"token carries {len(accts)} accounts; set CTHR_ACCOUNT_IDS first")
    a = accts[0]
    print("granted scopes:", " ".join(sorted(api.tokens.scopes)))
    items = list(api.paginate(f"/accounts/{a}/employees"))
    by = collections.Counter((i.get("employmentStatus") or "(no status in list)",
                              (i.get("ownerBranch") or {}).get("name") or "(no branch in list)") for i in items)
    print(f"\nAPI list now: {len(items)} employee records")
    for (st, br), n in sorted(by.items(), key=lambda x: (x[0][0], -x[1])):
        print(f"  {st:<16} {br:<34} {n}")
    api_ids = {str(i.get("id")) for i in items}

    conn = db.connect()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT coalesce(raw_payload->>'employmentStatus','?'), deleted_at IS NOT NULL, count(*)
                       FROM hr.employees GROUP BY 1, 2 ORDER BY 1, 2""")
        print("\nDatabase (status, soft-deleted?, rows):")
        for st, dele, n in cur.fetchall():
            print(f"  {st:<16} {'SOFT-DELETED' if dele else 'live':<13} {n}")
        cur.execute("""SELECT date_trunc('hour', deleted_at AT TIME ZONE 'Australia/Sydney'), count(*)
                       FROM hr.employees WHERE deleted_at IS NOT NULL GROUP BY 1 ORDER BY 1""")
        print("\nWhen rows were soft-deleted (Sydney time, by hour):")
        for h, n in cur.fetchall():
            print(f"  {h:%Y-%m-%d %H:00}  {n}")
        cur.execute("SELECT id FROM hr.employees WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC LIMIT 12")
        ids = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT count(*) FROM hr.employees WHERE deleted_at IS NULL")
        live = cur.fetchone()[0]
        cur.execute("SELECT id FROM hr.employees WHERE deleted_at IS NULL")
        live_ids = {r[0] for r in cur.fetchall()}
    print(f"\nLive rows in database: {live}. Live rows the API list no longer returns: {len(live_ids - api_ids)}.")
    print("\nCan the most recently soft-deleted employees still be opened one by one? (HTTP status only)")
    res = collections.Counter()
    for i in ids:
        try:
            r = api.get(f"/accounts/{a}/employees/{i}")
            res["200 (still exists; missing from the list only)" if r else "404 (gone in enableHR)"] += 1
        except requests.HTTPError as e:
            res[f"{e.response.status_code} (not allowed for this user)"] += 1
    for k, n in res.items():
        print(f"  {k}: {n}")
    print("\nHow to read this: 200s mean the people still exist and the list is incomplete (permissions or API),"
          " so the sync wrongly hid them. 404s mean enableHR really removed them.")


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
    elif cmd == "diagnose": diagnose()
    elif cmd == "accounts": accounts()
    elif cmd == "migrate": migrate()
    elif cmd == "comms-probe":
        from . import comms
        comms.probe()
    elif cmd == "comms":
        from . import comms
        sys.exit(comms.run(sys.argv[2:]))
    elif cmd == "sync":
        from . import sync
        sync.run(set(sys.argv[2:]) or None)
    else:
        sys.exit(__doc__)
