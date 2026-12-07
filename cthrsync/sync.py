"""Mirror enableHR data into PostgreSQL schema `hr` (raw JSONB per record, as the Visualcare mirror does)."""
import hashlib
import json
import logging
import time
from collections import Counter
import requests
from . import config, db
from .client import EnableHR

log = logging.getLogger("cthrsync")
FORBIDDEN = Counter()   # table -> records enableHR refused (403) for this user

# Small lookup tables: a stale row is harmless and ids can change between logins, so the 20% delete
# guard does not apply (an empty API reply still deletes nothing).
REFERENCE = {"branches", "employment_statuses", "employment_types", "genders", "honorifics"}


def _forbidden(e):
    return isinstance(e, requests.HTTPError) and e.response is not None and e.response.status_code == 403

# table -> path (account-level lists; all read-only GETs from developer.enablehr.com)
ACCOUNT_LISTS = {
    "branches": ("/accounts/{a}/branches", "read:accounts:referencedata"),
    "employment_statuses": ("/accounts/{a}/employment-statuses", "read:accounts:referencedata"),
    "employment_types": ("/accounts/{a}/employment-types", "read:accounts:referencedata"),
    "genders": ("/accounts/{a}/genders", "read:accounts:referencedata"),
    "honorifics": ("/accounts/{a}/honorifics", "read:accounts:referencedata"),
    "competencies": ("/accounts/{a}/competencies", "read:accounts:training"),
    "training_groups": ("/accounts/{a}/training-groups", "read:accounts:training"),
    "training_roles": ("/accounts/{a}/training-roles", "read:accounts:training"),
    "candidates": ("/accounts/{a}/candidates", "read:candidates"),
    "employees": ("/accounts/{a}/employees", "read:employees"),
}
# per-employee children: table -> (path, is_list, scope)
EMPLOYEE_CHILDREN = {
    "employee_competencies": ("/accounts/{a}/employees/{e}/competencies", True, "read:employees:training"),
    "employee_notes": ("/accounts/{a}/employees/{e}/notes", True, "read:employees"),
}
PAYROLL_CHILDREN = {
    "employee_leave_balances": ("/accounts/{a}/employees/{e}/leave-balances", False, "read:employees:payroll"),
}
SENSITIVE_CHILDREN = {
    "employee_payroll_details": ("/accounts/{a}/employees/{e}/payroll-details", False, "read:employees:payroll"),
    "employee_tax_details": ("/accounts/{a}/employees/{e}/tax-details", False, "read:employees:payroll"),
    "employee_bank_accounts": ("/accounts/{a}/employees/{e}/bank-accounts", False, "read:employees:payroll"),
}


# Tables whose list gives only a summary; the full record is GET {list_path}/{id} (per enablehr.yaml).
# Detail is fetched only when the summary's dateUpdatedUTC differs from what we hold.
DETAIL = {"employees", "candidates", "competencies", "training_groups", "training_roles",
          "employee_competencies"}
if config.INCLUDE_NOTE_CONTENT:      # note detail is where the free-text body lives
    DETAIL.add("employee_notes")

# Ids of these lookup tables differ between logins/calls, so key them by name (genders and branches are stable).
NATURAL_KEY = {"employment_statuses", "employment_types", "honorifics"}


def _row_key(table, d):
    if table in NATURAL_KEY and (d.get("name") or d.get("key")):
        return str(d.get("name") or d.get("key"))
    return _id(d)


def _id(d):
    if isinstance(d, dict) and d.get("id") not in (None, ""):
        return str(d["id"])
    return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()[:32]


def _enrich(api, cur, table, items, list_path, key=lambda i: i, parent=None):
    """items = summaries. Returns upsert rows, fetching detail only for new/changed records."""
    known = db.known_versions(cur, table) if table in DETAIL else {}
    rows, unchanged = [], []
    for d in items:
        k = key(_row_key(table, d))
        if table in DETAIL:
            ver = d.get("dateUpdatedUTC")
            if ver and known.get(k) == ver:
                unchanged.append(k); continue
            try:
                det = api.get(f"{list_path}/{_id(d)}")
            except requests.HTTPError as e:
                if not _forbidden(e):
                    raise
                # The list shows the record but this user may not open it: keep the summary and carry on.
                FORBIDDEN[table] += 1
                det = {"_detail_forbidden": True}
            if isinstance(det, dict):
                d = {**d, **det}
        rows.append((k, parent, d))
    db.touch(cur, table, unchanged)
    return rows


def _fetch_list(api, cur, table, path, parent):
    """Fetch an account-level list. If it is missing more of the records we already hold than the delete guard would allow,
    enableHR has probably returned an incomplete list, so refetch (it has come back complete minutes later). Returns the
    most complete list seen. The soft-delete guard still applies afterwards."""
    items = list(api.paginate(path))
    if table in REFERENCE or config.LIST_RETRIES <= 0:
        return items
    cur.execute(f"SELECT id FROM hr.{table} WHERE deleted_at IS NULL AND parent_id = %s", (parent,))
    live = {r[0] for r in cur.fetchall()}
    if not live:
        return items
    allowed = max(3, config.MAX_DELETE_FRACTION * len(live))
    missing = lambda lst: len(live - {_id(d) for d in lst})
    best, best_missing = items, missing(items)
    tries = 0
    while best_missing > allowed and tries < config.LIST_RETRIES:
        tries += 1
        log.warning("%s: list looks incomplete (%d of %d known records missing); refetching in %ds (try %d of %d)",
                    table, best_missing, len(live), config.LIST_RETRY_WAIT, tries, config.LIST_RETRIES)
        time.sleep(config.LIST_RETRY_WAIT)
        again = list(api.paginate(path))
        m = missing(again)
        if m < best_missing:
            best, best_missing = again, m
    if tries and best_missing <= allowed:
        log.info("%s: complete list obtained after %d refetch(es)", table, tries)
    return best


def _soft_delete(cur, table, run_start, seen, guard=True):
    if config.SKIP_DELETES:
        log.warning("%s: CTHR_SKIP_DELETES is set; not soft-deleting anything", table); return 0
    cur.execute(f"SELECT count(*) FROM hr.{table} WHERE deleted_at IS NULL")
    total = cur.fetchone()[0]
    cur.execute(f"SELECT count(*) FROM hr.{table} WHERE deleted_at IS NULL AND last_seen_at < %s", (run_start,))
    stale = cur.fetchone()[0]
    if seen == 0 and total:
        log.warning("%s: API returned nothing; deleting nothing", table); return 0
    if guard and stale > max(3, config.MAX_DELETE_FRACTION * total):
        log.warning("%s: %d of %d rows would be soft-deleted, over the guard; skipped", table, stale, total); return 0
    cur.execute(f"UPDATE hr.{table} SET deleted_at = now() WHERE deleted_at IS NULL AND last_seen_at < %s", (run_start,))
    return stale


def run(only=None):
    api = EnableHR()
    accounts = api.tokens.account_ids
    if config.ACCOUNT_IDS:
        unknown = [a for a in config.ACCOUNT_IDS if a not in accounts]
        if unknown:
            raise SystemExit(f"CTHR_ACCOUNT_IDS has ids the token cannot access: {unknown}")
        accounts = config.ACCOUNT_IDS
    elif len(accounts) > 1:
        raise SystemExit(f"Token carries {len(accounts)} accounts. Refusing to sync them all: run "
                         "`python -m cthrsync accounts`, then set CTHR_ACCOUNT_IDS to GHCA's account id.")
    if not accounts:
        raise SystemExit("No account ids on the token; re-run authorize and check the user has account access.")
    granted = api.tokens.scopes
    log.info("granted scopes: %s", " ".join(sorted(granted)))
    conn = db.connect()
    conn.autocommit = False
    children = dict(EMPLOYEE_CHILDREN)
    if config.INCLUDE_PAYROLL:
        children.update(PAYROLL_CHILDREN)
        if config.INCLUDE_SENSITIVE:
            children.update(SENSITIVE_CHILDREN)
    for a in accounts:
        for table, (path, scope) in ACCOUNT_LISTS.items():
            if only and table not in only:
                continue
            if scope not in granted:
                log.warning("%s: skipped, scope %s not granted to this token", table, scope)
                continue
            t0, start = time.time(), None
            with conn.cursor() as cur:
                cur.execute("SELECT now()"); start = cur.fetchone()[0]
                try:
                    items = _fetch_list(api, cur, table, path.format(a=a), a)
                except requests.HTTPError as e:
                    if not _forbidden(e):
                        raise
                    log.warning("%s: 403 for this user, skipped", table)
                    conn.rollback()
                    continue
                rows = _enrich(api, cur, table, items, path.format(a=a), parent=a)
                db.upsert(cur, table, rows)
                gone = _soft_delete(cur, table, start, len(items), guard=table not in REFERENCE)
                cur.execute("INSERT INTO hr.sync_runs(table_name, row_count, deleted, seconds) VALUES (%s,%s,%s,%s)",
                            (table, len(rows), gone, round(time.time() - t0, 1)))
            conn.commit()
            log.info("%s: %d rows (%d soft-deleted) in %.1fs%s", table, len(rows), gone, time.time() - t0,
                     f"; {FORBIDDEN[table]} records without detail (403)" if FORBIDDEN[table] else "")
        if only and "employees" not in only and not any(t in children for t in only):
            continue
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM hr.employees WHERE deleted_at IS NULL AND parent_id = %s", (a,))
            emp_ids = [r[0] for r in cur.fetchall()]
        for table, (path, is_list, scope) in children.items():
            if only and table not in only:
                continue
            if scope not in granted:
                log.warning("%s: skipped, scope %s not granted to this token", table, scope)
                continue
            t0 = time.time()
            with conn.cursor() as cur:
                cur.execute("SELECT now()"); start = cur.fetchone()[0]
            n = 0
            for e in emp_ids:
                p = path.format(a=a, e=e)
                with conn.cursor() as cur:
                    try:
                        if is_list:   # child ids are namespaced by employee so they cannot collide
                            items = list(api.paginate(p))
                            rows = _enrich(api, cur, table, items, p, key=lambda i, e=e: f"{e}:{i}", parent=e)
                            n += len(items)
                        else:
                            body = api.get(p)
                            rows = [(e, e, body)] if body else []
                            n += len(rows)
                    except requests.HTTPError as ex:
                        if not _forbidden(ex):
                            raise
                        FORBIDDEN[table] += 1   # this employee's records are closed to this user
                        continue
                    db.upsert(cur, table, rows)
            with conn.cursor() as cur:
                # an employee's children only count as gone when that employee was checked this run
                gone = _soft_delete(cur, table, start, n)
                cur.execute("INSERT INTO hr.sync_runs(table_name, row_count, deleted, seconds) VALUES (%s,%s,%s,%s)",
                            (table, n, gone, round(time.time() - t0, 1)))
            conn.commit()
            log.info("%s: %d rows over %d employees in %.1fs%s", table, n, len(emp_ids), time.time() - t0,
                     f"; {FORBIDDEN[table]} employees refused (403)" if FORBIDDEN[table] else "")
    conn.close()
