"""Mirror enableHR data into PostgreSQL schema `hr` (raw JSONB per record, as the Visualcare mirror does)."""
import hashlib
import json
import logging
import time
from . import config, db
from .client import EnableHR

log = logging.getLogger("cthrsync")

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


def _id(d, fallback_parent=""):
    for k in ("id", "employeeId", "candidateId", "branchId", "code"):
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return str(d[k])
    return hashlib.sha1((fallback_parent + json.dumps(d, sort_keys=True)).encode()).hexdigest()[:32]


def _soft_delete(cur, table, run_start, seen):
    cur.execute(f"SELECT count(*) FROM hr.{table} WHERE deleted_at IS NULL")
    total = cur.fetchone()[0]
    cur.execute(f"SELECT count(*) FROM hr.{table} WHERE deleted_at IS NULL AND last_seen_at < %s", (run_start,))
    stale = cur.fetchone()[0]
    if seen == 0 and total:
        log.warning("%s: API returned nothing; deleting nothing", table); return 0
    if stale > max(3, config.MAX_DELETE_FRACTION * total):
        log.warning("%s: %d of %d rows would be soft-deleted, over the guard; skipped", table, stale, total); return 0
    cur.execute(f"UPDATE hr.{table} SET deleted_at = now() WHERE deleted_at IS NULL AND last_seen_at < %s", (run_start,))
    return stale


def run(only=None):
    api = EnableHR()
    accounts = api.tokens.account_ids
    if not accounts:
        raise SystemExit("No account ids on the token; re-run authorize and check the user has account access.")
    conn = db.connect()
    conn.autocommit = False
    children = dict(EMPLOYEE_CHILDREN)
    if config.INCLUDE_PAYROLL:
        children.update(PAYROLL_CHILDREN)
        if config.INCLUDE_SENSITIVE:
            children.update(SENSITIVE_CHILDREN)
    for a in accounts:
        for table, (path, _scope) in ACCOUNT_LISTS.items():
            if only and table not in only:
                continue
            t0, start = time.time(), None
            with conn.cursor() as cur:
                cur.execute("SELECT now()"); start = cur.fetchone()[0]
                rows = [(_id(d), a, d) for d in api.paginate(path.format(a=a))]
                db.upsert(cur, table, rows)
                gone = _soft_delete(cur, table, start, len(rows))
                cur.execute("INSERT INTO hr.sync_runs(table_name, row_count, deleted, seconds) VALUES (%s,%s,%s,%s)",
                            (table, len(rows), gone, round(time.time() - t0, 1)))
            conn.commit()
            log.info("%s: %d rows (%d soft-deleted) in %.1fs", table, len(rows), gone, time.time() - t0)
        if only and "employees" not in only and not any(t in children for t in only):
            continue
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM hr.employees WHERE deleted_at IS NULL AND parent_id = %s", (a,))
            emp_ids = [r[0] for r in cur.fetchall()]
        for table, (path, is_list, _scope) in children.items():
            if only and table not in only:
                continue
            t0 = time.time()
            with conn.cursor() as cur:
                cur.execute("SELECT now()"); start = cur.fetchone()[0]
            n = 0
            for e in emp_ids:
                p = path.format(a=a, e=e)
                if is_list:
                    rows = [(_id(d, e), e, d) for d in api.paginate(p)]
                else:
                    body = api.get(p)
                    rows = [(e, e, body)] if body else []
                with conn.cursor() as cur:
                    db.upsert(cur, table, rows)
                n += len(rows)
            with conn.cursor() as cur:
                # an employee's children only count as gone when that employee was checked this run
                gone = _soft_delete(cur, table, start, n)
                cur.execute("INSERT INTO hr.sync_runs(table_name, row_count, deleted, seconds) VALUES (%s,%s,%s,%s)",
                            (table, n, gone, round(time.time() - t0, 1)))
            conn.commit()
            log.info("%s: %d rows over %d employees in %.1fs", table, n, len(emp_ids), time.time() - t0)
    conn.close()
