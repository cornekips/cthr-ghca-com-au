import logging
import time
import requests
from . import config
from .auth import TokenManager

log = logging.getLogger("cthrsync")
LIST_KEYS = ("data", "items", "results", "content", "nodes", "employees")


def _items(body):
    """Response envelope shape is not confirmed (the OpenAPI yaml is behind a WAF): accept the usual ones."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for k in LIST_KEYS:
            if isinstance(body.get(k), list):
                return body[k]
        if isinstance(body.get("edges"), list):
            return [e.get("node", e) for e in body["edges"]]
    return []


def _page_info(body, headers):
    pi = {}
    if isinstance(body, dict):
        pi = body.get("pageInfo") or body.get("pagination") or {}
    get = lambda k: pi.get(k, headers.get(k))
    nxt = get("hasNextPage")
    return str(nxt).lower() == "true", get("endCursor")


class EnableHR:
    def __init__(self, tokens=None):
        self.tokens = tokens or TokenManager()
        self.s = requests.Session()

    def get(self, path, params=None, raw=False):
        url = config.API_BASE + path
        refreshed = False
        for attempt in range(5):
            r = self.s.get(url, params=params, timeout=60,
                           headers={"Authorization": f"Bearer {self.tokens.access_token()}"})
            if r.status_code == 401 and not refreshed:
                self.tokens.access_token(force=True)
                refreshed = True
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r if raw else r.json()
        r.raise_for_status()

    def paginate(self, path, params=None):
        """Yield every item of a cursor-paginated list endpoint (first/after)."""
        params = dict(params or {}, first=config.PAGE_SIZE)
        while True:
            r = self.get(path, params, raw=True)
            if r is None:
                return
            body = r.json()
            items = _items(body)
            yield from items
            has_next, cursor = _page_info(body, r.headers)
            if not has_next:
                if len(items) >= config.PAGE_SIZE and cursor is None:
                    log.warning("%s returned a full page with no pagination info; run `probe` to check the envelope", path)
                return
            params["after"] = cursor
