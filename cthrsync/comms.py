"""Staff communications sync: current Citation HR (enableHR) staff -> HubSpot static lists and ClickSend SMS lists.

Commands (run from the app root, as the site user, with AWS_REGION=ap-southeast-2):
  venv/bin/python -m cthrsync comms-probe            keys-only look at where emails and mobiles sit in a record (no values printed)
  venv/bin/python -m cthrsync comms                  PLAN ONLY: counts of what would change. Nothing is written.
  venv/bin/python -m cthrsync comms --send           apply to HubSpot and ClickSend
  options: --limit N (at most N creates/updates/list changes per target, for a first test)
           --only hubspot|clicksend   --allow-large-removals   --skip-clicksend

Who is included: exactly the people in reporting.employees with is_current = true (so the count matches the dashboard, 110 on 7 Dec 2026).
Employment type Contract or LabourHire goes to the contractor lists; everyone else to the employee lists.
Someone whose status stops being Current is removed from the lists on the next run. Nobody is ever deleted from HubSpot or ClickSend CRM-wide:
only list membership changes (ClickSend: only contacts this sync created, marked custom_1 = "cthr:<id>").
Emergency contacts are never read. Names, emails and numbers are never logged; only counts and employee numbers.

Secrets Manager (names only): cthr/db/credentials (existing), visualcare/hubspot/token {"token": ...} (existing, shared with the Visualcare sync), visualcare/clicksend/credentials (existing).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time

import requests


log = logging.getLogger("cthrsync.comms")

HUBSPOT_SECRET = os.environ.get("CTHR_HUBSPOT_SECRET", "visualcare/hubspot/token")
CLICKSEND_SECRET = os.environ.get("CTHR_CLICKSEND_SECRET", "visualcare/clicksend/credentials")
# HubSpot static list names (created once; the sync finds them by name) and ClickSend list names.
HS_LISTS = {"employee": "Current GHCA Employees", "contractor": "Current GHCA Contractors"}
CS_LISTS = {"employee": "GHCA Staff - Current Employees", "contractor": "GHCA Staff - Current Contractors"}
CONTRACTOR_TYPES = {"contract", "labourhire", "labour hire", "contractor"}
MARKER = "cthr:"
# Safety: never remove more than max(3, 10%) of a list in one run unless --allow-large-removals (an incomplete enableHR list
# once hid 72 people; the same protection applies here).
REMOVAL_FRACTION = float(os.environ.get("CTHR_COMMS_MAX_REMOVE_FRACTION", "0.10"))
MIN_STAFF = int(os.environ.get("CTHR_COMMS_MIN_STAFF", "50"))   # refuse to run if fewer Current staff than this are read

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SKIP_KEYS = ("emergency", "nextofkin", "referee", "dependant", "beneficiary")


# ---------------------------------------------------------------- reading Citation HR (own DB login = cthr/db/credentials)
def load_staff() -> list[dict]:
    """Current staff, using the reporting.employees view for who counts, and hr.employees for contact details."""
    from . import db
    conn = db.connect()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT r.employee_id, r.employee_number, r.department, r.employment_type, r.status, e.raw_payload
                       FROM reporting.employees r JOIN hr.employees e ON e.id = r.employee_id
                       WHERE r.is_current AND e.deleted_at IS NULL ORDER BY r.employee_id""")
        rows = cur.fetchall()
    staff = []
    for emp_id, number, dept, etype, status, p in rows:
        contacts = extract_contacts(p)
        staff.append({
            "id": str(emp_id), "employee_number": number, "department": dept or "(not recorded)",
            "kind": "contractor" if (etype or "").strip().lower() in CONTRACTOR_TYPES else "employee",
            "status": status, "firstname": (p.get("preferredName") or p.get("firstName") or "").strip(),
            "lastname": (p.get("surname") or "").strip(), "position": (p.get("positionTitle") or "").strip(), **contacts})
    return staff


def _walk(node, path=()):
    """Yield (path tuple of lower-case keys, scalar value), skipping emergency/next-of-kin subtrees."""
    if isinstance(node, dict):
        for k, v in node.items():
            kl = str(k).lower()
            if any(s in kl for s in SKIP_KEYS):
                continue
            yield from _walk(v, path + (kl,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _walk(v, path + (str(i),))
    elif isinstance(node, str) and node.strip():
        yield path, node.strip()


def extract_contacts(payload: dict) -> dict:
    """Work email, home email and mobile. enableHR spec: contacts.work.email, contacts.home.email, contacts.home.mobile.
    Emergency contacts are a separate block and are never read. Falls back to key-name matching if those paths are empty."""
    c = payload.get("contacts") or {}
    work = _email((c.get("work") or {}).get("email"))
    home = _email((c.get("home") or {}).get("email"))
    mobile = normalise_mobile((c.get("home") or {}).get("mobile") or "")
    if work and home and mobile:
        return {"work_email": work, "home_email": home, "mobile": mobile}
    other = None
    for path, value in _walk(payload):
        joined = ".".join(path)
        if EMAIL_RE.match(value):
            if any(w in joined for w in ("work", "business", "company", "office")):
                work = work or value.lower()
            elif any(w in joined for w in ("personal", "home", "private")):
                home = home or value.lower()
            else:
                other = other or value.lower()
        elif not mobile and ("mobile" in joined or "cell" in joined):
            mobile = normalise_mobile(value)
    work = work or (other if other and other != home else None)
    return {"work_email": work, "home_email": home, "mobile": mobile}


def _email(v) -> str | None:
    v = (v or "").strip().lower()
    return v if EMAIL_RE.match(v) else None


def normalise_mobile(value: str) -> str | None:
    """Australian mobile to E.164 (+614XXXXXXXX), or None (landlines cannot receive SMS)."""
    d = re.sub(r"\D", "", value or "")
    if d.startswith("0061"):
        d = "0" + d[4:]
    elif d.startswith("61") and len(d) == 11:
        d = "0" + d[2:]
    elif len(d) == 9 and d.startswith("4"):
        d = "0" + d
    return "+61" + d[1:] if len(d) == 10 and d.startswith("04") else None


def probe() -> None:
    """Keys only: where do emails and mobiles sit in a Current employee record? Prints no values."""
    from . import db
    conn = db.connect()
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT e.raw_payload FROM reporting.employees r JOIN hr.employees e ON e.id = r.employee_id
                       WHERE r.is_current AND e.deleted_at IS NULL ORDER BY r.employee_id LIMIT 25""")
        recs = [r[0] for r in cur.fetchall()]
    seen = {}
    for p in recs:
        for path, value in _walk(p):
            kind = "email" if EMAIL_RE.match(value) else "mobile" if normalise_mobile(value) else None
            if kind:
                key = (re.sub(r"\.\d+", "[]", ".".join(path)), kind)
                seen[key] = seen.get(key, 0) + 1
    print(f"Looked at {len(recs)} Current records. Fields holding an email or an AU mobile (path, kind, records):")
    for (path, kind), n in sorted(seen.items()):
        print(f"  {path:<50} {kind:<7} {n}")
    print("Emergency/next-of-kin fields are skipped. Check work vs home are classified by the words in the path.")


# ---------------------------------------------------------------- HubSpot
class HubSpot:
    API = "https://api.hubapi.com"

    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json"})

    def call(self, method, path, **kw):
        for attempt in range(1, 5):
            r = self.s.request(method, self.API + path, timeout=60, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 * attempt)
                continue
            if r.ok or r.status_code == 207:
                return r.json() if r.content else {}
            raise RuntimeError(f"HubSpot {method} {path} -> {r.status_code}: {r.text[:200]}")
        raise RuntimeError(f"HubSpot {method} {path} failed after retries")

    def list_id(self, name: str) -> str:
        r = self.call("POST", "/crm/v3/lists/search", json={"query": name, "processingTypes": ["MANUAL"]})
        for lst in r.get("lists", []):
            if lst.get("name") == name and lst.get("objectTypeId") == "0-1":
                return str(lst["listId"])
        raise RuntimeError(f"HubSpot static contact list '{name}' not found: create it first (see README, Staff communications)")

    def members(self, list_id: str) -> set[str]:
        out, after = set(), None
        while True:
            r = self.call("GET", f"/crm/v3/lists/{list_id}/memberships", params={"limit": 250, **({"after": after} if after else {})})
            out |= {str(x["recordId"]) for x in r.get("results", [])}
            after = ((r.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                return out

    def find(self, prop: str, values: list[str]) -> dict[str, str]:
        found = {}
        for i in range(0, len(values), 100):
            r = self.call("POST", "/crm/v3/objects/contacts/batch/read", json={
                "idProperty": prop, "properties": [prop], "inputs": [{"id": v} for v in values[i:i + 100]]})
            for x in r.get("results", []):
                v = (x.get("properties") or {}).get(prop)
                if v:
                    found[v.lower() if prop == "email" else v] = x["id"]
        return found


def hubspot_props(s: dict) -> dict:
    return {k: v for k, v in {
        "firstname": s["firstname"], "lastname": s["lastname"], "staff_id": s["employee_number"],
        "citation_hr_id": s["id"], "citation_hr_status": s["status"], "staff_department": s["department"],
        "jobtitle": s["position"], "mobilephone": s["mobile"]}.items() if v}


def sync_hubspot(staff, send, limit, allow_large):
    from . import secrets
    hs = HubSpot(secrets.get_json(HUBSPOT_SECRET)["token"])
    lists = {k: hs.list_id(n) for k, n in HS_LISTS.items()}
    by_num = hs.find("staff_id", sorted({s["employee_number"] for s in staff if s["employee_number"]}))
    by_cid = hs.find("citation_hr_id", [s["id"] for s in staff])
    emails = sorted({e for s in staff for e in (s["work_email"], s["home_email"]) if e})
    by_email = hs.find("email", emails)
    creates, updates, skipped, target = [], [], [], {"employee": set(), "contractor": set()}
    for s in staff:
        hid = by_cid.get(s["id"]) or by_num.get(s["employee_number"] or "") or next(
            (by_email[e] for e in (s["work_email"], s["home_email"]) if e and e in by_email), None)
        email = s["work_email"] or s["home_email"]
        if hid and hid in {u[0] for u in updates}:
            skipped.append(f"{s['employee_number'] or s['id']} (same HubSpot contact as another record)")
        elif hid:
            updates.append((hid, hubspot_props(s), s))          # existing email is never changed
            target[s["kind"]].add(hid)
        elif email:
            creates.append(({**hubspot_props(s), "email": email}, s))
        else:
            skipped.append(s["employee_number"] or s["id"])      # no email at all: cannot create a HubSpot contact
    summary = {"current_staff": len(staff), "hubspot_matched": len(updates), "hubspot_to_create": len(creates),
               "no_email_not_created": len(skipped)}
    removals = {}
    for kind, lid in lists.items():
        have = hs.members(lid)
        removals[kind] = have - target[kind]
        summary[f"{kind}_list_now"] = len(have)
    print(json.dumps(summary, indent=2))
    if skipped:
        print("No email, not created (employee numbers or ids):", ", ".join(map(str, skipped)))
    if not send:
        return
    for kind, rem in removals.items():
        base = max(len(hs.members(lists[kind])), 1)
        if len(rem) > max(3, REMOVAL_FRACTION * base) and not allow_large:
            sys.exit(f"STOPPED: {kind} list would lose {len(rem)} of {base}. Check the data, then use --allow-large-removals.")
    c, u = (creates[:limit], updates[:limit]) if limit else (creates, updates)
    for i in range(0, len(u), 100):
        hs.call("POST", "/crm/v3/objects/contacts/batch/update", json={"inputs": [{"id": h, "properties": p} for h, p, _ in u[i:i + 100]]})
    for i in range(0, len(c), 100):
        r = hs.call("POST", "/crm/v3/objects/contacts/batch/create", json={"inputs": [{"properties": p} for p, _ in c[i:i + 100]]})
        for (p, s), res in zip(c[i:i + 100], r.get("results", [])):
            target[s["kind"]].add(res["id"])
    for kind, lid in lists.items():
        add = sorted(target[kind] - hs.members(lid))
        if limit:
            add = add[:limit]
        for i in range(0, len(add), 100):
            hs.call("PUT", f"/crm/v3/lists/{lid}/memberships/add", json=add[i:i + 100])
        rem = sorted(removals[kind])
        for i in range(0, len(rem), 100):
            hs.call("PUT", f"/crm/v3/lists/{lid}/memberships/remove", json=rem[i:i + 100])
        print(f"HubSpot {HS_LISTS[kind]}: added {len(add)}, removed {len(rem)}")


# ---------------------------------------------------------------- ClickSend (SMS to mobiles; endpoints as used by the Visualcare sync, verify with --limit 5)
class ClickSend:
    API = "https://rest.clicksend.com/v3"

    def __init__(self, user, key):
        self.s = requests.Session()
        self.s.auth = (user, key)

    def call(self, method, path, **kw):
        for attempt in range(1, 5):
            r = self.s.request(method, self.API + path, timeout=60, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 * attempt)
                continue
            if r.ok:
                return r.json() if r.content else {}
            raise RuntimeError(f"ClickSend {method} {path} -> {r.status_code}: {r.text[:200]}")
        raise RuntimeError(f"ClickSend {method} {path} failed after retries")

    def paged(self, path):
        page, out = 1, []
        while True:
            body = (self.call("GET", path, params={"page": page, "limit": 100}).get("data") or {})
            out += body.get("data") or []
            if page >= int(body.get("last_page") or 1):
                return out
            page += 1

    def list_id(self, name, create):
        for lst in self.paged("/lists"):
            if lst.get("list_name") == name:
                return lst["list_id"]
        if not create:
            return None
        return self.call("POST", "/lists", json={"list_name": name})["data"]["list_id"]


def sync_clicksend(staff, send, limit, allow_large):
    from . import secrets
    sec = secrets.get_json(CLICKSEND_SECRET)
    cs = ClickSend(sec["username"], sec["api_key"])
    summary = {}
    for kind, name in CS_LISTS.items():
        want = {}
        for s in staff:
            if s["kind"] == kind and s["mobile"]:
                want.setdefault(s["mobile"], {"phone_number": s["mobile"], "first_name": s["firstname"], "last_name": s["lastname"],
                                              "email": s["work_email"] or s["home_email"] or "", "custom_1": MARKER + s["id"]})
        lid = cs.list_id(name, create=send)
        have = cs.paged(f"/lists/{lid}/contacts") if lid else []
        have_phones = {normalise_mobile(c.get("phone_number") or ""): c for c in have}
        adds = [c for ph, c in want.items() if ph not in have_phones]
        dels = [c for c in have if str(c.get("custom_1") or "").startswith(MARKER) and normalise_mobile(c.get("phone_number") or "") not in want]
        summary[kind] = {"with_mobile": len(want), "in_list_now": len(have), "to_add": len(adds), "to_remove": len(dels)}
        if send:
            if len(dels) > max(3, REMOVAL_FRACTION * max(len(have), 1)) and not allow_large:
                sys.exit(f"STOPPED: ClickSend {kind} list would lose {len(dels)} of {len(have)}. Use --allow-large-removals if right.")
            for c in (dels[:limit] if limit else dels):
                cs.call("DELETE", f"/lists/{lid}/contacts/{c['contact_id']}")
            for c in (adds[:limit] if limit else adds):
                cs.call("POST", f"/lists/{lid}/contacts", json=c)
    print("ClickSend:", json.dumps(summary, indent=2))


def run(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="cthrsync comms")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--only", choices=["hubspot", "clicksend"])
    ap.add_argument("--allow-large-removals", action="store_true")
    a = ap.parse_args(argv)
    staff = load_staff()
    kinds = {k: sum(1 for s in staff if s["kind"] == k) for k in ("employee", "contractor")}
    print(f"Current staff read from Citation HR: {len(staff)} {kinds}")
    if len(staff) < MIN_STAFF:
        sys.exit(f"STOPPED: only {len(staff)} Current staff read (minimum {MIN_STAFF}). Likely an incomplete sync: nothing changed.")
    if a.only != "clicksend":
        sync_hubspot(staff, a.send, a.limit, a.allow_large_removals)
    if a.only != "hubspot":
        sync_clicksend(staff, a.send, a.limit, a.allow_large_removals)
    if not a.send:
        print("Plan only. Nothing was changed. Add --send to apply.")
    return 0
