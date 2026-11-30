"""Three-legged OAuth2 token handling for enableHR.

Facts from developer.enablehr.com/faq: access tokens last 30 min; an unused refresh token expires
after 14 days; every refresh returns a NEW refresh token that must replace the old one (the old one
stays usable for a 30 min grace period). So the rotated token is written back to Secrets Manager
before anything else happens.
"""
import time
import requests
from . import config, secrets


class ReauthRequired(RuntimeError):
    """Refresh token rejected or missing: a person must run `python -m cthrsync authorize`."""


class TokenManager:
    def __init__(self):
        o = secrets.get_json(config.SECRET_OAUTH)
        self._auth = (o["client_id"], o["client_secret"])
        try:
            self._t = secrets.get_json(config.SECRET_TOKENS)
        except Exception as e:  # secret absent or empty before first authorize
            raise ReauthRequired(f"no token secret yet ({type(e).__name__}); run authorize") from e

    def _store(self, r):
        self._t = {
            "access_token": r["access_token"],
            "refresh_token": r.get("refresh_token", self._t.get("refresh_token")),
            "expires_at": int(time.time()) + int(r.get("expires_in", 1799)),
            "scope": r.get("scope"),
            "account_ids": r.get("accountIds", self._t.get("account_ids", [])),
            "user_id": r.get("userId"),
        }
        secrets.put_json(config.SECRET_TOKENS, self._t)

    def _post(self, data):
        resp = requests.post(config.TOKEN_URL, data=data, auth=self._auth, timeout=30)
        if resp.status_code in (400, 401):
            raise ReauthRequired(f"token endpoint refused the request: {resp.status_code} {resp.text[:200]}")
        resp.raise_for_status()
        return resp.json()

    def refresh(self):
        rt = self._t.get("refresh_token")
        if not rt:
            raise ReauthRequired("no refresh token stored")
        self._store(self._post({"grant_type": "refresh_token", "refresh_token": rt}))

    def exchange_code(self, code):
        self._store(self._post({"grant_type": "authorization_code", "code": code,
                                "redirect_uri": config.REDIRECT_URI}))

    @property
    def scopes(self):
        sc = self._t.get("scope") or ""
        return set(sc.split() if isinstance(sc, str) else sc)

    @property
    def account_ids(self):
        # enablehr.yaml types accountIds as a single string; accept a list too.
        v = self._t.get("account_ids") or []
        return [v] if isinstance(v, str) else list(v)

    def access_token(self, force=False):
        if force or int(time.time()) > self._t.get("expires_at", 0) - 120:
            self.refresh()
        return self._t["access_token"]


def bootstrap_for_code():
    """Used by `authorize` before any tokens exist."""
    tm = TokenManager.__new__(TokenManager)
    o = secrets.get_json(config.SECRET_OAUTH)
    tm._auth = (o["client_id"], o["client_secret"])
    tm._t = {}
    return tm, o["client_id"]
