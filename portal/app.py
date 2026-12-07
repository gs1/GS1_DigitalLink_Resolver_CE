"""
Link management portal for GS1 Resolver CE.

Backend-for-frontend: the browser never sees SESSION_TOKEN or the Resolver CE v3 payload.
It sends a simple JSON document (primary key, key qualifiers, description, link targets) and this service:
  1. validates it against GS1 rules;
  2. reads the current state from the resolver (GET);
  3. chooses the safe sequence of calls (POST /new, PUT, partial DELETE);
  4. writes an audit trail of who changed what.

Responses carry message *codes* (e.g. "save.updated", "gtin.checkDigit") instead of sentences;
the front end renders them in the user's language from static/i18n.js.
"""
import base64
import copy
import csv
import io
import itertools
import json
import logging
import math
import os
import re
import secrets
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlsplit

import requests
import segno
from flask import Flask, Response, g, jsonify, redirect, request, send_from_directory, session
from pymongo.errors import OperationFailure, PyMongoError

import gs1
import approvals
import jobs
import journal
import label
import legacy
import linear
import apikeys
import bodies
import branding
import domains
import epc
import example_secrets
import exportlimits
import failcount
import gcp
import linkcheck
import mail
import meta
import migrate
import monitor
import notify
import appearance
import forwarding
import overview
import privacy
import about
import breached
import reasons
import signatures
import recallwalk
import requestlog
import revision
import resolution
import safety
import safetylinks
import sheet
import sessions
import sealed
import secondfactor
import sso
import store
import syntax
import targets
import tenants
import tokens
import totp
import users
import worker
from gs1 import ValidationError

# --------------------------------------------------------------------------- configuration
DATA_ENTRY_URL = os.environ.get("DATA_ENTRY_URL", "http://data-entry-service:3000/api").rstrip("/")
SESSION_TOKEN = os.environ.get("SESSION_TOKEN", "")
# The example token and database password of .env.example refused outside development (ADR 0021); the password only
# when the portal builds its connection from it (no PORTAL_DB_URI)
example_secrets.refuse(["SESSION_TOKEN"] + ([] if os.environ.get("PORTAL_DB_URI", "").strip() else ["PORTAL_DB_PASSWORD"]))
# Public address of the resolver (used in the Digital Links the portal prints and for the Origin
# check). RESOLVER_PUBLIC_URL if set, otherwise https://FQDN, the resolver root used by the web server.
_FQDN = os.environ.get("FQDN", "").strip()
RESOLVER_PUBLIC_URL = (os.environ.get("RESOLVER_PUBLIC_URL", "").strip()
                       or (f"https://{_FQDN}" if _FQDN else "")).rstrip("/")
PORTAL_ORIGIN = (os.environ.get("PORTAL_ORIGIN", "").strip() or RESOLVER_PUBLIC_URL).rstrip("/")
CONFIG_DIR = os.environ.get("PORTAL_CONFIG_DIR", "/app/config")
# Secure cookies unless explicitly switched off; the default follows the scheme of the portal origin
# so that plain-HTTP development (RESOLVER_PUBLIC_URL=http://localhost:8080) works without extra settings.
COOKIE_SECURE = os.environ.get("PORTAL_COOKIE_SECURE", "").strip().lower() not in ("false", "0", "no") \
    if os.environ.get("PORTAL_COOKIE_SECURE", "").strip() else PORTAL_ORIGIN.startswith("https://")
# A session ends after PORTAL_SESSION_IDLE_MINUTES without use (sliding expiry) and, in any case,
# PORTAL_SESSION_MAX_HOURS after the sign-in. The page warns SESSION_WARNING_SECONDS before either end.
SESSION_IDLE_MINUTES = max(0.1, float(os.environ.get("PORTAL_SESSION_IDLE_MINUTES", "30")))
SESSION_MAX_HOURS = max(SESSION_IDLE_MINUTES / 60, float(os.environ.get("PORTAL_SESSION_MAX_HOURS", "12")))
SESSION_WARNING_SECONDS = min(120.0, SESSION_IDLE_MINUTES * 60 / 4)
# Sign-in throttle (finding F-005: no lock by user name alone, which anyone could turn against the account's owner).
# Per user name and address: FREE_FAILURES wrong passwords, then a wait of FIRST_DELAY_SECONDS that doubles with each
# further failure, up to LOCKOUT_SECONDS. Per address, whatever the user names: MAX_ADDRESS_FAILURES in the window,
# then LOCKOUT_SECONDS. The owner is told once the account counts MAX_LOGIN_FAILURES from every address together.
MAX_LOGIN_FAILURES = 5
LOCKOUT_SECONDS = store.LOGIN_FAILURE_SECONDS   # 15 minutes: how long a failure counts
FREE_FAILURES = 3
FIRST_DELAY_SECONDS = 15
MAX_ADDRESS_FAILURES = 20
FAILURE_PAUSE = 0.5         # every wrong password is answered after at least this long
# Password recovery requests in the same window (Documentation/adr/0004-e-mail.md, section 3.5): per user name or
# address typed, per browser address; invalid single-use links per browser address.
RECOVERY_PER_LOGIN = 3
# User names already taken an organisation's administrator may try in LOCKOUT_SECONDS, and names held by other
# organisations he may try in NAME_REFUSALS_DAY_SECONDS (ADR 0036 §2.2, §2.5)
NAME_REFUSALS = domains.whole_setting("PORTAL_NAME_REFUSALS", 5, 1, 50)
NAME_REFUSALS_DAY = domains.whole_setting("PORTAL_NAME_REFUSALS_DAY", 20, 1, 500)
NAME_REFUSALS_DAY_SECONDS = 24 * 3600
RECOVERY_PER_ADDRESS = 10
BAD_LINKS_PER_ADDRESS = 10
RECOVERY_SECONDS = 0.5      # every recovery answer takes at least this long, whether or not an account matched
UPSTREAM_TIMEOUT = float(os.environ.get("UPSTREAM_TIMEOUT", "15"))
MAX_LINKS = 20

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("portal")
audit = logging.getLogger("portal.audit")

if not SESSION_TOKEN:
    raise RuntimeError("SESSION_TOKEN is not set: the portal would be unable to authenticate with the resolver.")
if not RESOLVER_PUBLIC_URL:
    raise RuntimeError("Set FQDN (or RESOLVER_PUBLIC_URL): the portal needs the resolver's public address.")
if os.environ.get("PORTAL_SESSION_HOURS", "").strip():
    log.warning("PORTAL_SESSION_HOURS is no longer read: use PORTAL_SESSION_IDLE_MINUTES (default 30) and "
                "PORTAL_SESSION_MAX_HOURS (default 12).")

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
# Needed by the sign-in page, the privacy notice (ADR 0017) and the About page (ADR 0024), which anyone opens
PUBLIC_ASSETS = {"app.css", "i18n.js", "login.js", "password.js", "gs1-logo.png", "logo.svg", "favicon.png",
                 "privacy.js", "appearance.js", "about.js"}
# The map of requests (ADR 0006, section 10): its script, d3, topojson-client and the countries, after sign-in
PRIVATE_ASSETS = {"app.js", "requests-map.js", "d3.min.js", "topojson-client.min.js", "world-countries.json",
                  "iso3166.json"}


def _secret_key() -> bytes:
    """PORTAL_SECRET_KEY if set (the installer writes one to .env; every replica must share it); otherwise a
    random key created once in the config volume, which serves the portal's processes and replicas on one
    Docker host (they share the volume). Created so that processes starting at once all read the same, complete
    key (sealed.key_file)."""
    if os.environ.get("PORTAL_SECRET_KEY"):
        return os.environ["PORTAL_SECRET_KEY"].encode()
    return sealed.key_file(os.path.join(CONFIG_DIR, "secret.key"), "PORTAL_SECRET_KEY").encode()


app = Flask(__name__, static_folder=None)
app.config.update(
    MAX_CONTENT_LENGTH=1024 * 1024,   # spreadsheet imports arrive as base64 in JSON (sheet.FORMATS: ≤ 700 KB)
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_NAME="gs1resolver_portal",
    SESSION_COOKIE_PATH="/portal",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=COOKIE_SECURE,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(minutes=SESSION_IDLE_MINUTES),
    SESSION_REFRESH_EACH_REQUEST=True,   # sliding expiry: the cookie's signed time is renewed on every request
)
if not os.environ.get("PORTAL_SECRET_KEY"):
    log.warning("PORTAL_SECRET_KEY is not set: sessions are signed with %s, which works only while every "
                "portal process shares that volume (one Docker host).", os.path.join(CONFIG_DIR, "secret.key"))


def _bootstrap_admin() -> None:
    """Creates the first portal user from PORTAL_ADMIN_USERNAME / PORTAL_ADMIN_PASSWORD, only while
    the user store is empty. Existing users are never changed, so the variables can stay in place."""
    username = os.environ.get("PORTAL_ADMIN_USERNAME", "").strip()
    password = os.environ.get("PORTAL_ADMIN_PASSWORD", "")
    if not username or not password or users.load():
        return
    if len(password) < users.MIN_PASSWORD_LENGTH:
        log.warning("PORTAL_ADMIN_PASSWORD is shorter than %d characters: first user not created.",
                    users.MIN_PASSWORD_LENGTH)
        return
    if breached.found(password):                        # ADR 0076 §2: one of the passwords attackers try first
        log.warning("PORTAL_ADMIN_PASSWORD is in the list of breached passwords: first user not created; set a "
                    "password of your own in .env (Documentation/adr/0076-breached-passwords-and-api-key-addresses.md).")
        return
    if not example_secrets.development() and example_secrets.in_use(["PORTAL_ADMIN_PASSWORD"]):
        # the example of .env.example is known to everyone (ADR 0062): the installer writes a password of its own
        log.warning("PORTAL_ADMIN_PASSWORD holds the example password of .env.example while FQDN is %s: first user not "
                    "created; set a password of your own in .env (Documentation/adr/0062-example-secrets-watched.md).",
                    os.environ.get("FQDN", "").strip())
        return
    try:
        users.set_password(username, password)
        audit.info("user=%s action=bootstrap", username)
    except users.StoreNotWritable as exc:
        log.warning("Cannot create the first portal user (%s).", exc)


# Start-up: the files of earlier versions move into the database once, the journal's retention follows the
# environment, and the first user is created while there is none.
migrate.run(CONFIG_DIR)


def _journal_upkeep() -> None:
    """Retention changes and the sealing of events of earlier versions. portal-db-init does both with the root user
    (ADR 0026 section 2.5.2): where the portal's user may only insert into the journal they are refused here, which is
    expected; events it did not move stay unsealed and the verification reports them."""
    for step in (journal.apply_retention, journal.seal_unsealed):
        try:
            step()
        except OperationFailure as exc:
            if exc.code != store.UNAUTHORIZED:
                raise
            log.info("Journal: %s left to portal-db-init (the portal's user may only insert into the journal).",
                     step.__name__)


_journal_upkeep()
if not journal.key():
    log.warning("PORTAL_JOURNAL_KEY is not set: the journal's chains are sealed without a key, so anyone able to write "
                "to the database could rewrite one consistently (Documentation/adr/0026-journal-integrity.md).")
exportlimits.seed_from_env(os.environ.get("PORTAL_EXPORT_LIMITS", ""))
if domains.upgrade():                 # domains saved before ADR 0035: names stored, unverified ones made claims
    log.info("Domains: unverified domains of earlier versions are now claims, deleted unless verified within %d days "
             "(Documentation/adr/0035).", domains.PENDING.days)
if sso.upgrade():                     # configurations saved before ADR 0025: their domains count as proved
    log.warning("Single sign-on: e-mail domains of earlier configurations were accepted without proof; "
                "replace them with a DNS proof on the Single sign-on screen (Documentation/adr/0025).")
if sso.seal_stored():                 # client secrets stored in clear, or sealed with an earlier key (ADR 0044)
    log.info("Single sign-on: client secrets sealed with the current data key (Documentation/adr/0044).")
if not os.environ.get(sealed.VARIABLE) and sso.has_secrets():
    log.warning("%s is not set: the secrets the portal stores are sealed with %s, which works only while every "
                "portal process shares that volume (one Docker host).", sealed.VARIABLE,
                os.path.join(CONFIG_DIR, sealed.FILE_NAME))
_bootstrap_admin()


class UpstreamError(Exception):
    """The data entry API failed or refused a call: a message code for the browser, the HTTP status to
    answer with and the upstream detail, which is logged but never shown.
    """
    def __init__(self, code: str, status: int = 502, detail=None, **params):
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail
        self.params = params


def refused_upstream(code: str, status: int, body, **params) -> UpstreamError:
    """The UpstreamError for a write the data entry API did not make: code (502) in general, upstream.conflict (409)
    when the API answered 409 because the key's document kept changing under other writers while it tried to write
    it (ADR 0027, F-009): nothing of the call was written, and the user can open the record again and repeat."""
    if status == 409:
        return UpstreamError("upstream.conflict", 409, body)
    if status == 412:            # an If-Match / If-None-Match of the save no longer held (ADR 0058)
        return UpstreamError("record.changed", 412, body)
    return UpstreamError(code, 502, body, **params)


def message(code: str, status: int = 200, **extra):
    """JSON answer carrying a message code (rendered in the user's language by i18n.js) and extra fields."""
    return jsonify(code=code, **extra), status


# --------------------------------------------------------------------------- authentication
class LoginThrottle:
    """Failed attempts, as documents of the "login_failures" collection, so every replica of the portal sees the same
    count; MongoDB deletes them once they are older than LOCKOUT_SECONDS (TTL index, store.py). A key names what is
    counted: "user-addr:<name>|<address>" (progressive delay), "addr:<address>" (hard limit), "user:<name>" (the
    owner's notice only), "password-user:<name>" (the signed-in user's password change), and the recovery's keys."""

    @staticmethod
    def _failures():
        return store.col("login_failures")

    def _recent(self, key: str, newest: bool, limit: int) -> list:
        window = store.now() - timedelta(seconds=LOCKOUT_SECONDS)
        return list(self._failures().find({"key": key, "at": {"$gt": window}}, {"at": 1})
                    .sort("at", -1 if newest else 1).limit(limit))

    def retry_after(self, *keys: str, limit: int = MAX_LOGIN_FAILURES) -> int:
        """Seconds to wait before another attempt for any of the keys: a key that counts `limit` failures in the
        window waits until the oldest of them leaves it (0 when none does)."""
        now = store.now()
        waits = []
        for key in keys:
            recent = self._recent(key, newest=False, limit=limit)
            if len(recent) >= limit:
                waits.append(int(LOCKOUT_SECONDS - (now - recent[0]["at"]).total_seconds()) + 1)
        return max(waits, default=0)

    def delay(self, key: str) -> int:
        """Seconds to wait before the next attempt of a user name from one address: none for the first FREE_FAILURES
        failures in the window, then FIRST_DELAY_SECONDS after the last failure, doubling with each further one up
        to LOCKOUT_SECONDS."""
        count = self.count(key)
        if count < FREE_FAILURES:
            return 0
        last = self._recent(key, newest=True, limit=1)[0]["at"]
        wait = min(LOCKOUT_SECONDS, FIRST_DELAY_SECONDS * 2 ** (count - FREE_FAILURES))
        return max(0, math.ceil(wait - (store.now() - last).total_seconds()))

    def count(self, key: str) -> int:
        """Failures of a key in the window."""
        window = store.now() - timedelta(seconds=LOCKOUT_SECONDS)
        return self._failures().count_documents({"key": key, "at": {"$gt": window}})

    def fail(self, *keys: str) -> None:
        """Records a failed attempt for every key."""
        now = store.now()
        self._failures().insert_many([{"key": key, "at": now} for key in keys])

    def clear(self, *keys: str) -> None:
        """Forgets the failures of the keys after a successful sign-in."""
        self._failures().delete_many({"key": {"$in": list(keys)}})

    def clear_user(self, name: str) -> None:
        """Forgets every failure of a user name, from every address (a password set through a link)."""
        self._failures().delete_many({"$or": [{"key": f"user:{name}"},
                                              {"key": {"$regex": f"^{re.escape(f'user-addr:{name}|')}"}}]})

    def over(self, key: str, limit: int) -> bool:
        """Whether a key already counts `limit` events in the window (password recovery and links use their own
        keys, "forgot-…" and "link-…", in the same collection)."""
        window = store.now() - timedelta(seconds=LOCKOUT_SECONDS)
        return self._failures().count_documents({"key": key, "at": {"$gt": window}}, limit=limit) >= limit


def login_keys(username: str) -> tuple[str, str, str]:
    """The throttle's keys of a sign-in: the user name from this address, the address, the user name."""
    name, addr = username.lower()[:users.EMAIL_MAX], client_address()
    return f"user-addr:{name}|{addr}", f"addr:{addr}", f"user:{name}"


def wait_answer(wait: int):
    """429 with the wait in seconds (in minutes when longer) and Retry-After."""
    if wait <= 90:
        body, status = message("auth.wait", 429, params={"seconds": wait})
    else:
        body, status = message("auth.locked", 429, params={"minutes": -(-wait // 60)})
    body.headers["Retry-After"] = str(wait)
    return body, status


throttle = LoginThrottle()


def client_address() -> str:
    """Address of the browser, for the sign-in throttle and the audit trail: the last X-Forwarded-For address, which
    the installation's proxy sets (not appends) to the client it resolved through its trusted proxies
    (frontend_proxy_server/nginx.conf, real_ip). The first address is whatever the client wrote: trusting it let
    anyone rotate it past the throttle per address, or charge their failures to another address."""
    return request.access_route[-1] if request.access_route else (request.remote_addr or "?")


def session_ends_in() -> float:
    """Seconds left before the session reaches PORTAL_SESSION_MAX_HOURS after its sign-in."""
    return session.get("since", time.time()) + SESSION_MAX_HOURS * 3600 - time.time()


def tenant_blocked(account: dict | None) -> bool:
    """Whether the account belongs to a tenant that was disabled or removed (its users cannot sign in, and their
    sessions end at the next request)."""
    if not account or not account.get("tenant"):
        return False
    tenant = tenants.get(account["tenant"])
    return tenant is None or tenant["disabled"]


def session_valid(username: str) -> bool:
    """Whether the cookie's session id names an open session record of the user (sessions.py, ADR 0034): signing
    out, a password change and an administrator's action end the record, and with it every copy of the cookie."""
    return sessions.valid(session.get(sessions.COOKIE_KEY), username, SESSION_IDLE_MINUTES * 60, SESSION_MAX_HOURS * 3600)


def current_user() -> str | None:
    """Signed-in user of this session, or None. The cookie names a session record in the portal's database
    (session_valid) and carries a fingerprint of the account's password hash: a password change or reset ends
    every other session of that user. A session older than PORTAL_SESSION_MAX_HOURS ends whatever its use; the idle
    limit is checked with the cookie's signature and with the record's end.
    """
    username = session.get("user")
    if (username and users.fingerprint_matches(username, session.get("fp")) and session_valid(username)
            and not tenant_blocked(users.get(username))):
        if "since" not in session:          # sessions opened before the limit existed start counting now
            session["since"] = int(time.time())
        if session_ends_in() > 0:
            return username
        session.clear()
        session["was_logged_in"] = True     # the sign-in page explains that the session has ended
        audit.info("user=%s action=session-limit", username)
        return None
    ended, pending = session.get("was_logged_in"), session.get("second")
    session.clear()
    if ended:
        session["was_logged_in"] = True     # keeps the reason for the sign-in page
    if pending:
        session["second"] = pending         # a password given, waiting for its second factor (ADR 0072)
    return None


# Calls allowed while the account must set a new password (temporary password)
MUST_CHANGE_ALLOWED = ("/portal/api/config", "/portal/api/password", "/portal/api/logout", "/portal/api/session")
# Calls allowed while the account must set up a second factor (Documentation/adr/0072-second-factor.md, section 2.4)
SETUP_ALLOWED = MUST_CHANGE_ALLOWED + ("/portal/api/second-factor", "/portal/api/second-factor/setup",
                                       "/portal/api/second-factor/confirm")
SECOND_STEP_SECONDS = 300       # how long a correct password waits for its second factor (ADR 0072, section 2.3)
MAX_CODE_FAILURES = 5           # wrong codes of one user name in the window before the password is asked again


def set_scope(username: str, account: dict, support: str | None = None) -> None:
    """The scope of a request (Documentation/adr/0002-tenants.md, section 3.3), from the account:
      g.user, g.account_role, g.account_tenant  the account itself;
      g.server_admin                            an administrator of the operator;
      g.tenants                                 every tenant (read once per request);
      g.tenant                                  whose records the request reaches: the user's tenant, the tenant
                                                of an open support access, or None (the operator);
      g.role, g.prefixes                        the role and the prefixes that apply (reader and the whole tenant
                                                during support access);
      g.support                                 the tenant of an open support access, or None."""
    g.user = username
    g.account_role, g.account_tenant = account.get("role", "reader"), account.get("tenant")
    g.server_admin = users.is_server_admin(account)
    g.tenants = tenants.load()
    g.support = support if g.server_admin and any(t["id"] == support for t in g.tenants) else None
    if g.support:
        g.tenant, g.role, g.prefixes = g.support, "reader", []
    else:
        g.tenant, g.role, g.prefixes = g.account_tenant, g.account_role, account.get("prefixes", [])


def require_login(view):
    """Session login. API calls get 401 with a message code; pages are redirected to the login page.
    Sets the scope of the request (set_scope) from the account, re-read on every request, so role, prefix and
    tenant changes apply at once."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        username = current_user()
        if not username:
            if request.path.startswith("/portal/api/"):
                return message("auth.required", 401)
            return redirect("/portal/login?reason=expired" if session.get("was_logged_in") else "/portal/login")
        account = users.get(username) or {}
        set_scope(username, account, session.get("support"))
        if session.get("support") and not g.support:
            session.pop("support", None)                # the tenant was removed meanwhile
        # a temporary password matters only to who signs in with it, not after single sign-on (ADR 0012)
        g.must_change = bool(account.get("mustChange")) and session.get("via") != "sso"
        if g.must_change and request.path.startswith("/portal/api/") and request.path not in MUST_CHANGE_ALLOWED:
            return message("password.mustChange", 403)
        # a second factor required and not set up: only its set-up (ADR 0072, section 2.4); single sign-on keeps the
        # provider's factors
        g.must_setup = (session.get("via") != "sso" and secondfactor.required(account)
                        and not secondfactor.enabled(account))
        if g.must_setup and request.path.startswith("/portal/api/") and request.path not in SETUP_ALLOWED:
            return message("secondFactor.setupRequired", 403)
        return view(*args, **kwargs)
    return wrapper


def role_required(role: str):
    """Allows the view for this role and the ones above it (reader < editor < admin)."""
    minimum = users.ROLES.index(role)

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if users.ROLES.index(g.role) < minimum:
                return message("access.role", 403, params={"role": role})
            return view(*args, **kwargs)
        return wrapper
    return decorator


def admin_required(view):
    """Allows the view to administrators — of a tenant or of the operator (server administrators) — whatever the
    scope of the request: a server administrator in support access still manages users. The view limits what
    each one sees."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.account_role != "admin":
            return message("access.role", 403, params={"role": "admin"})
        return view(*args, **kwargs)
    return wrapper


# Limits on exports (backlog items 7.1 and 9.8, exportlimits.py): set in the portal, per organisation and role, within
# the installation's maximum.
def export_limit() -> int | None:
    """The most rows an export of this request may hold (None: no limit): the limit of the request's role (an API key's
    "api") in its scope. Server administrators have none, also during support access."""
    if g.server_admin:
        return None
    tenant = next((t for t in g.tenants if t["id"] == g.tenant), None) if g.tenant else None
    return exportlimits.effective(tenant, "api" if g.get("api_key") else g.role)


def export_refused(rows: int | None = None):
    """A refusal when the role may not export, or not this many rows (None: allowed). Recorded in the journal."""
    limit = export_limit()
    if limit is None or (limit and (rows is None or rows <= limit)):
        return None
    role = "api" if g.get("api_key") else g.role
    log_event("export-refused", detail=f"role={role} rows={'-' if rows is None else rows} limit={limit}")
    if limit == 0:
        return message("export.notAllowed", 403, params={"role": role})
    return message("export.tooMany", 422, params={"max": limit, "rows": rows})


def server_admin_required(view):
    """Allows the view to server administrators (administrators of the operator) only."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not g.server_admin:
            return message("access.serverAdmin", 403)
        return view(*args, **kwargs)
    return wrapper


class AccessDenied(Exception):
    """The record belongs to another tenant, or to a GS1 Company Prefix outside the user's."""


def allowed(anchor: str) -> bool:
    """Whether the signed-in user may see (and, with the role, change) this anchor: its owner is the scope of the
    request (the user's tenant, the tenant of a support access, or the operator) and it lies in the user's own
    GS1 Company Prefixes, if any."""
    return (tenants.owner(anchor, getattr(g, "tenants", None) or []) == getattr(g, "tenant", None)
            and gs1.within_prefixes(anchor, getattr(g, "prefixes", None)))


def check_access(anchor: str) -> None:
    """Raises AccessDenied (403) when the anchor is outside the user's GS1 Company Prefixes."""
    if not allowed(anchor):
        raise AccessDenied(anchor)


_SCOPE = object()


def write_event(action: str, tenant=_SCOPE, actor_tenant=_SCOPE, **fields) -> dict:
    """Journal entry (history and audit), sealed in its chain (ADR 0026); returns its {"chain", "seq"}. Raises when
    it cannot be written: log_event() for events written after their change, journal_first() for record changes.

    tenant: whose audit trail the event belongs to (None: the operator's). By default the owner of the record
    for record events, otherwise the scope of the request. actor_tenant: the tenant of the user who acted (by
    default the account's); when an operator user acts on a tenant the event is marked byOperator."""
    user = fields.pop("user", None) or getattr(g, "user", None) or "-"
    if tenant is _SCOPE:
        tenant = (tenants.owner(fields["anchor"], getattr(g, "tenants", None) or tenants.load())
                  if fields.get("anchor") else getattr(g, "tenant", None))
    if actor_tenant is _SCOPE:
        actor_tenant = getattr(g, "account_tenant", None)
    if tenant:
        fields["tenant"] = tenant
        if not actor_tenant:
            fields["byOperator"] = True
    return journal.append(action, user, **fields)


def log_event(action: str, tenant=_SCOPE, actor_tenant=_SCOPE, **fields) -> None:
    """write_event() for an event written after its change (sign-ins, administration, settings: a write to the same
    database, which fails with it): a failure is logged as an error, never shown to the user."""
    try:
        write_event(action, tenant, actor_tenant, **fields)
    except (OSError, PyMongoError, store.LockTimeout) as exc:
        log.error("Journal not written (%s): %s", action, exc)


class JournalUnavailable(Exception):
    """A record change refused because its journal entry could not be written first (ADR 0026, section 2.1)."""


@contextmanager
def journal_first(anchor: str, pairs: list, doc: dict | None, action: str):
    """Wraps the data entry API calls of one record change (ADR 0026, section 2.1): the event (create, update or
    delete, with the record's content) is written first, and JournalUnavailable (503) raised, with nothing changed,
    when it cannot be; a failure inside adds change-failed naming the attempt; a success updates the record's "last
    change" metadata, which never makes a save fail."""
    qpath = gs1.qualifier_path(pairs, encode=False)
    # a change written by its approval (ADR 0073 §4.5): the pending change's id and author in the event's detail
    extra = {"detail": g.approval_detail} if g.get("approval_detail") else {}
    if g.get("change_reason"):                         # the reason for change given with the write (ADR 0075 §2.4)
        extra["reason"] = g.change_reason
    if g.get("signatures"):                            # its electronic signatures (ADR 0075 §3.2)
        extra["signatures"] = g.signatures
    try:
        ref = write_event(action, anchor=anchor, qpath=qpath, doc=doc, **extra)
    except (OSError, PyMongoError, store.LockTimeout) as exc:
        log.error("Journal not written, %s of %s refused: %s", action, meta.key(anchor, qpath), exc)
        raise JournalUnavailable() from exc
    try:
        yield
    except Exception as exc:
        log_event(journal.FAILED_ACTION, anchor=anchor, qpath=qpath, ref=ref,
                  detail=f"{action} {getattr(exc, 'code', None) or type(exc).__name__}")
        raise
    try:
        if action == "delete":
            meta.remove(anchor, qpath)
        else:
            meta.touch(anchor, qpath, g.user, getattr(g, "tenant", None))
    except (OSError, PyMongoError) as exc:
        log.warning("Record metadata not updated for %s: %s", meta.key(anchor, qpath), exc)


# Routes that take a file as the request's body (ADR 0015: GS1's GCP length table), with types a page of another site
# cannot send without the browser asking first (not form or plain text): still safe from cross-site requests.
RAW_UPLOADS = {"/portal/api/gcp": ("application/gzip", "application/xml", "text/xml")}


@app.before_request
def same_origin_only():
    """Rejects writes coming from another site (CSRF defence while using Basic auth)."""
    if request.method in ("POST", "PUT", "DELETE"):
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/") != PORTAL_ORIGIN:
            return message("request.forbiddenOrigin", 403)
        if request.method != "DELETE" and not request.is_json and not (
                request.path in RAW_UPLOADS and request.mimetype in RAW_UPLOADS[request.path]):
            return message("request.jsonRequired", 415)
        # The body's shape before any route reads it (Documentation/adr/0040-request-bodies.md, findings F-023 and
        # F-029): one JSON object whose fields hold the kinds bodies.FIELDS lists, else 400 or 422 instead of an
        # error 500 halfway through the route. An empty body is left to the route, which reads it as {}.
        if request.is_json and request.get_data(cache=True).strip():
            try:
                body = json.loads(request.get_data(cache=True))
            except (ValueError, RecursionError):     # not JSON, or nested past what the parser follows
                return message("request.jsonInvalid", 400)
            refused = bodies.problem(body)
            if refused:
                code, status, params = refused
                return message(code, status, **({"params": params} if params else {}))


# The browser's rules for every answer of the portal (Documentation/adr/0038-browser-hardening.md, finding F-021): the
# pages run only the portal's own script files and style sheets (no inline script, style element or attribute: the
# scripts change styles through the DOM, which the policy allows), fonts from Google Fonts, images of this origin,
# data: (an uploaded logo's preview) and blob: (the label's QR code), calls to this origin only, nothing frames them
# and a form may only be sent here.
CONTENT_SECURITY_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
                           "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self'; "
                           "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.after_request
def security_headers(resp):
    """Headers added to every answer: the content security policy, no MIME sniffing, no framing, a window of its own,
    same-origin referrer, no caching."""
    resp.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@app.errorhandler(ValidationError)
def on_validation_error(err):
    """A rule of the standard or of the portal was broken: 422 with the message code and parameters."""
    return message(err.code, 422, params=err.params)


@app.errorhandler(JournalUnavailable)
def on_journal_unavailable(err):
    """A record change whose journal entry could not be written first: 503, nothing changed (ADR 0026)."""
    return message("journal.unavailable", 503)


@app.errorhandler(AccessDenied)
def on_access_denied(err):
    """Identifier outside the user's GS1 Company Prefixes: 403."""
    return message("access.prefix", 403)


@app.errorhandler(users.UserError)
def on_user_error(err):
    """User administration refused (invalid name, last administrator, …): 422."""
    return message(err.code, 422, params=err.params)


@app.errorhandler(UpstreamError)
def on_upstream_error(err):
    """The resolver failed or refused: logged with its detail, answered with a message code only."""
    log.warning("Upstream: %s | %s", err.code, err.detail)
    return message(err.code, err.status, params=err.params)


# --------------------------------------------------------------------------- resolver API client
def resolver(method: str, path: str, payload=None, headers: dict | None = None) -> tuple[int, object]:
    """One call to the data entry API with the bearer token: (HTTP status, decoded JSON body). headers: more headers
    (the preconditions of a write, ADR 0058). Raises UpstreamError when the API cannot be reached or refuses the token.
    """
    headers = {**(headers or {}), "Authorization": f"Bearer {SESSION_TOKEN}", "Accept": "application/json"}
    try:
        r = requests.request(method, DATA_ENTRY_URL + path, headers=headers,
                             json=payload, timeout=UPSTREAM_TIMEOUT)
    except requests.RequestException as exc:
        raise UpstreamError("upstream.unavailable", 503, str(exc)) from exc
    if r.status_code in (401, 403):
        raise UpstreamError("upstream.unauthorised", 502, r.text[:300])
    try:
        body = r.json()
    except ValueError:
        body = r.text
    return r.status_code, body


def read_entries(anchor: str) -> tuple[list[dict], str | None]:
    """Every v3 entry for the primary key (one per qualifier set) and the shared default link type."""
    status, body = resolver("GET", anchor)
    if status == 404:
        return [], None
    if status != 200 or not isinstance(body, dict):
        raise UpstreamError("upstream.readFailed", 502, body)
    entries = body.get("data") or []
    default = entries[0].get("defaultLinktype") if entries else None
    return entries, default


def find_entry(entries: list[dict], qualifiers: list) -> dict | None:
    """The entry of a document whose qualifier set equals the given one (order does not matter), or None."""
    for entry in entries:
        if gs1.qualifiers_match(entry.get("qualifiers"), qualifiers):
            return entry
    return None


# The other records a message names (default.sharedMismatch): the first ones, then how many more (F-014, ADR 0064 §3)
SHOWN_ENTRIES = 10


def describe_entries(entries, total: int | None = None) -> list[dict]:
    """The first SHOWN_ENTRIES of entries described (describe_entry()), then {"kind": "more", "value": the number
    of the others} when there are more; total is the number of entries when entries holds only the first ones."""
    entries = list(entries)
    total = len(entries) if total is None else total
    shown = [describe_entry(e) for e in entries[:SHOWN_ENTRIES]]
    return shown + ([{"kind": "more", "value": total - len(shown)}] if total > len(shown) else [])


def describe_entry(entry: dict) -> dict:
    """Language-neutral description of an entry: {"kind": "product"} without qualifiers,
    {"kind": "qualified", "qualifiers": [[AI, value], …], "path": "/10/L1"} for a qualifier set the
    portal manages, {"kind": "other", "value": …} for anything else (templates such as {lotnumber},
    AIs or characters the portal does not manage)."""
    pairs = gs1.pairs_from(entry.get("qualifiers"))
    if not pairs:
        return {"kind": "product"}
    key = gs1.split_anchor(entry.get("anchor") or "")
    if key and gs1.is_valid_qualifier_set(key[0], pairs):
        pairs = gs1.normalise_qualifiers(key[0], pairs)
        return {"kind": "qualified", "qualifiers": [list(p) for p in pairs],
                "path": gs1.qualifier_path(pairs, encode=False),
                "informative": [list(p) for p in gs1.pairs_from(entry.get("informativeQualifiers"))]}
    return {"kind": "other", "value": "".join(f"({q}){v}" for q, v in pairs)}


# --------------------------------------------------------------------------- a record's revision (ADR 0058)
def request_precondition() -> tuple[list[str] | None, list[str] | None] | None:
    """The If-Match and If-None-Match headers of a save or delete of the editor or the tenant API, None when the
    request has neither (the save then behaves as before: the last save wins)."""
    tags = revision.tags(request.headers.get("If-Match")), revision.tags(request.headers.get("If-None-Match"))
    return tags if tags != (None, None) else None


def precondition_headers(precondition) -> dict:
    """The headers that pass a request's preconditions on to the data entry API, which checks them again inside its
    conditional write (one atomic step)."""
    if not precondition:
        return {}
    quoted = lambda tags: ", ".join(t if t == "*" else f'"{t}"' for t in tags)
    out = {}
    if precondition[0] is not None:
        out["If-Match"] = quoted(precondition[0])
    if precondition[1] is not None:
        out["If-None-Match"] = quoted(precondition[1])
    return out


def check_precondition(precondition, entry: dict | None) -> None:
    """UpstreamError record.changed (412) when the preconditions do not hold for the record as the portal has just
    read it (entry None: it does not exist): no journal entry and no call for a save already out of date."""
    if precondition and revision.problem(entry, *precondition):
        raise UpstreamError("record.changed", 412, f"revision {revision.of(entry)}")


def with_etag(response, status: int, value: str | None):
    """A JSON answer with the record's revision as its ETag header (none when the record does not exist)."""
    return (response, status, {"ETag": f'"{value}"'}) if value else (response, status)


def is_success(status: int, body) -> bool:
    """Whether a data entry answer is a success (the API sometimes answers 200 with an error field)."""
    return status in (200, 201) and not (isinstance(body, dict) and body.get("error"))


# --------------------------------------------------------------------------- form → Resolver CE v3
def request_key(source) -> str:
    """The anchor (/AI/value) named by a request: key + value, or gtin (older clients)."""
    ai = str(source.get("key") or "01")
    value = source.get("value") if source.get("value") is not None else source.get("gtin", "")
    return gs1.anchor_for(ai, gs1.normalise_key(ai, value))


def request_qualifiers(source, anchor: str) -> list[tuple[str, str]]:
    """The qualifiers named by a request: "qualifiers" as {"10": "L1"} (JSON) or "/10/L1/21/S1"
    (query string), plus "lot" from older clients."""
    raw = source.get("qualifiers") or {}
    pairs = list(raw.items()) if isinstance(raw, dict) else gs1.parse_qualifier_text(str(raw))
    if source.get("lot"):
        pairs.append(("10", str(source.get("lot"))))
    return gs1.normalise_qualifiers(gs1.split_anchor(anchor)[0], pairs)


def request_record(source, anchor: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The record named by a request: (its qualifiers, the informative ones). The qualifiers of a GS1 Digital
    Link may include a serial number's variant and batch, which are not part of the record (section 2.5.9)."""
    return gs1.split_informative(gs1.split_anchor(anchor)[0], request_qualifiers(source, anchor))


def request_attributes(source) -> list[tuple[str, str]]:
    """GS1 Digital Link data attributes named by a request: [{"ai": "17", "value": "261231"}] (JSON) or
    repeated attr=17:261231 (query string). Only put in the QR code, never stored."""
    if hasattr(source, "getlist"):
        items = [item.partition(":")[::2] for item in source.getlist("attr")]
    else:
        items = [(str(a.get("ai", "")), str(a.get("value", ""))) for a in source.get("attributes") or []
                 if isinstance(a, dict)]
    return [(gs1.without_invisible(ai).strip("() "), gs1.without_invisible(value).strip()) for ai, value in items]


def link_base(anchor: str, choice: str | None = None) -> str:
    """The address in front of a record's GS1 path: the default domain of its prefix, the installation's, or the
    verified domain chosen (Documentation/adr/0009-tenant-domains.md)."""
    return domains.label_base(anchor, getattr(g, "tenant", None), choice, RESOLVER_PUBLIC_URL)


def digital_link_for(anchor: str, pairs, attributes, domain: str | None = None) -> tuple[str, list[str]]:
    """The record's GS1 Digital Link URI on its domain, with data attributes (validated by the syntax engine) if any."""
    base = link_base(anchor, domain)
    if not attributes:
        return gs1.digital_link(base, anchor, pairs), []
    return syntax.ENGINE.digital_link(base, anchor, pairs, attributes)


def landing_link(anchor: str, pairs) -> dict:
    """The link of a record to its own page (Documentation/adr/0011-item-page.md), on the record's domain."""
    return {"linktype": gs1.LANDING_TYPE, "href": gs1.landing_url(link_base(anchor), anchor, pairs),
            "title": "Item page", "type": "text/html", "hreflang": ["und"]}


def target_hosts(anchor: str) -> tuple[list[str], str]:
    """The hosts a record's targets may point to (Documentation/adr/0037-target-addresses.md, section 2.2) and the
    links the list applies to ("all" or "safety", ADR 0074 §2.1): the list of the organisation holding the key, the
    operator's for keys no organisation holds; empty for any public host."""
    tenant_list = getattr(g, "tenants", None)
    if tenant_list is None:
        tenant_list = tenants.load()
    owner = tenants.owner(anchor, tenant_list)
    if owner is None:
        if g.get("operator_target_hosts") is None:     # read once per request (an import saves many records)
            view = targets.hosts(None)
            g.operator_target_hosts = (view["hosts"], view["scope"])
        return g.operator_target_hosts
    tenant = next((t for t in tenant_list if t["id"] == owner), {})
    return list(tenant.get("targetHosts") or []), tenant.get("targetHostsScope") or "all"


def safety_list_required() -> bool:
    """Whether the installation requires a list of hosts before safety-critical links are saved (ADR 0074 §2.2), read
    once per request."""
    if g.get("target_list_required") is None:
        g.target_list_required = targets.required()
    return g.target_list_required


def own_page(link_type: str, href: str) -> bool:
    """Whether a target is a record's page on this installation (its own host or a verified domain), which no list of
    hosts restricts."""
    return (gs1.is_landing({"linktype": link_type, "href": href})
            and (urlsplit(href).hostname or "").lower() in forwarding_own_hosts())


def build_document(data: dict) -> tuple[str, str | None, dict]:
    """Validates a record sent by the browser (key, qualifiers, description, targets, default) and builds
    the Resolver CE v3 document: (anchor, qualifier pairs, document). Raises ValidationError on the first problem.
    """
    anchor = request_key(data)
    pairs, informative = request_record(data, anchor)
    # the owner's list and the installation's requirement only for a key the request may write: a refusal for another
    # organisation's key comes from the access check, and never tells whether that organisation has a list (ADR 0074)
    reachable = allowed(anchor)
    listed, scope = target_hosts(anchor) if reachable else ([], "all")

    description = gs1.clean_text(data.get("description"))
    if not description:
        raise ValidationError("description.required")
    if len(description) > gs1.MAX_DESCRIPTION:
        raise ValidationError("description.tooLong", max=gs1.MAX_DESCRIPTION)

    rows = data.get("links") or []
    if not rows:
        raise ValidationError("links.required")
    if len(rows) > MAX_LINKS:
        raise ValidationError("links.tooMany", max=MAX_LINKS)

    links, seen = [], {}
    for position, row in enumerate(rows, start=1):
        link_type = row.get("linkType")
        # gs1:defaultLink as a target of its own: an explicit default link written by another tool (gs1.record_view)
        if link_type not in gs1.LINK_TYPE_CODES and link_type != gs1.LANDING_TYPE:
            raise ValidationError("link.typeRequired", position=position)
        href = gs1.normalise_url(row.get("url"), position)
        if listed and targets.applies(link_type, scope) and not own_page(link_type, href):
            targets.check(href, listed, position, scope)
        elif reachable and not listed and safetylinks.is_critical(link_type) and safety_list_required():
            raise ValidationError("link.safetyListRequired", position=position)     # ADR 0074 §2.2
        hreflang = [gs1.normalise_language(h) for h in (row.get("hreflang") or []) if isinstance(h, str) and h]
        if not hreflang or not all(hreflang):
            raise ValidationError("link.languageRequired", position=position)
        link = {
            "linktype": link_type,
            "href": href,
            "title": gs1.clean_text(row.get("title"))[:120] or gs1.default_title(link_type, hreflang),
            "type": gs1.guess_media_type(href),
            "hreflang": hreflang,
            # No "fwqs": the resolver always passes the query string on (GS1-Conformant Resolver 1.2.1, section
            # 2.12; the option to switch it off was removed in release 1.2.0, and from the portal on the owner's
            # decision). Saving a record drops "fwqs": false from records made before.
        }
        context = [c for c in (row.get("context") or []) if isinstance(c, str) and c]
        if context:  # preserved when the link was created by another tool
            link["context"] = context
        key = gs1.link_key(link)
        if key in seen:
            raise ValidationError("link.duplicate", first=seen[key], second=position)
        seen[key] = position
        links.append(link)

    # The first link is the default (gs1:defaultLink); its type becomes the key's defaultLinktype, unless the key
    # uses explicit default links (store_record() turns the record to them: ADR 0011, amendment).
    default = data.get("defaultLinkType") or links[0]["linktype"]
    if data.get("landingPage"):
        # The item's page as the default target (Documentation/adr/0011-item-page.md): a gs1:defaultLink to the
        # resolver's page of these links, on the record's domain
        links = [l for l in links if l["linktype"] != gs1.LANDING_TYPE] + [landing_link(anchor, pairs)]
        default = gs1.LANDING_TYPE
    elif any(l["linktype"] == gs1.LANDING_TYPE for l in links):
        default = gs1.LANDING_TYPE
    if default not in {l["linktype"] for l in links}:
        raise ValidationError("default.required")

    doc = {"anchor": anchor, "itemDescription": description,
           "defaultLinktype": default, "links": links}
    if pairs:
        doc["qualifiers"] = gs1.qualifier_list(pairs)
    rule = gs1.INFORMATIVE_QUALIFIERS.get(gs1.split_anchor(anchor)[0])
    if rule and rule[0] in {q for q, _ in pairs}:
        # A serial-number record always sends the field, so that clearing the batch or variant reaches the
        # resolver (an absent field keeps the stored value on PUT).
        doc["informativeQualifiers"] = gs1.qualifier_list(informative)
    return anchor, pairs, doc


# --------------------------------------------------------------------------- pages and assets
@app.get("/portal")
def portal_root():
    """/portal → /portal/ (relative addresses of the page depend on the trailing slash)."""
    return redirect("/portal/", 301)


@app.get("/portal/")
@require_login
def index():
    """The portal page (sign-in required)."""
    return static_page("index.html")


@app.get("/portal/login")
def login_page():
    """The sign-in page; a user already signed in goes straight to the portal."""
    if current_user():
        return redirect("/portal/")
    return static_page("login.html")


@app.get("/portal/<name>")
def assets(name):
    """Static files: those used by the sign-in page for anyone (PUBLIC_ASSETS), the others only after sign-in."""
    if name in PUBLIC_ASSETS:
        return send_from_directory(STATIC_DIR, name, max_age=3600 if name.endswith(".png") else 0)
    if name in PRIVATE_ASSETS and current_user():
        return send_from_directory(STATIC_DIR, name)
    return Response(status=404)


# --------------------------------------------------------------------------- the appearance (ADR 0019)
@app.get("/portal/api/appearance")
def get_appearance():
    """The installation's title, colours and logo address, for every page (the home page too), signed in or not."""
    try:
        return jsonify(appearance.public())
    except PyMongoError as exc:
        log.warning("Appearance not read: %s", exc)
        return jsonify(appearance.public({}))


@app.get("/portal/appearance.css")
def appearance_css():
    """The colours as the pages' design tokens, linked after their own style sheet."""
    try:
        text = appearance.css()
    except PyMongoError:
        text = appearance.css({})
    response = Response(text, mimetype="text/css")
    response.headers["Cache-Control"] = "public, max-age=60"
    return response


def static_page(name: str) -> Response:
    """A page of static/ with the installation's title, logo and icon in it (ADR 0019)."""
    with open(os.path.join(STATIC_DIR, name), encoding="utf-8") as fh:
        text = fh.read()
    try:
        text = appearance.page(text)
    except PyMongoError as exc:
        log.warning("Appearance not read: %s", exc)
    return Response(text, mimetype="text/html")


def appearance_image(field: str, original: str) -> Response:
    """The operator's logo or icon (an address with its version, cached a day), or the project's."""
    try:
        image = (appearance.current().get(field)) or None
    except PyMongoError:
        image = None
    if not image:
        return send_from_directory(STATIC_DIR, original)
    response = Response(bytes(image["data"]), mimetype=image.get("type", "image/png"))
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


@app.get("/portal/appearance/logo")
def appearance_logo():
    """The header's logo."""
    return appearance_image("logo", "logo.svg")


@app.get("/portal/appearance/icon")
def appearance_icon():
    """The icon of the browsers' tabs (favicon)."""
    return appearance_image("icon", "favicon.png")


@app.put("/portal/api/appearance")
@require_login
@server_admin_required
def put_appearance():
    """{title, colour, action, accent, logo}: the installation's appearance (server administrators)."""
    if g.support:
        return message("appearance.readOnly", 403)
    found = appearance.save(request.get_json(silent=True) or {}, g.user)
    audit.info("user=%s action=appearance-save title=%s", g.user, found["title"])
    log_event("appearance-save", tenant=None, detail=f'title={found["title"]} colour={found["colour"]} '
                                                      f'action={found["action"]} accent={found["accent"]} '
                                                      f'logo={"yes" if found.get("logo") else "no"} '
                                                      f'icon={"yes" if found.get("icon") else "no"}')
    return message("appearance.saved", 200, appearance=appearance.public())


@app.delete("/portal/api/appearance")
@require_login
@server_admin_required
def delete_appearance():
    """Back to the original title, logo and colours."""
    if g.support:
        return message("appearance.readOnly", 403)
    appearance.reset()
    audit.info("user=%s action=appearance-reset", g.user)
    log_event("appearance-reset", tenant=None)
    return message("appearance.restored", 200, appearance=appearance.public({}))


@app.get("/portal/privacy")
def privacy_page():
    """The installation's privacy notice, for anyone (Documentation/adr/0017-privacy-notice.md)."""
    return static_page("privacy.html")


@app.get("/portal/about")
def about_page():
    """What the software is, its version, source, licence and components, for anyone (ADR 0024)."""
    return static_page("about.html")


@app.get("/portal/api/about")
def about_facts():
    """The running version (written at the image's build), the repository, the operator's name and the third-party
    components — for anyone, signed in or not; no secret, setting or host (ADR 0024, section 2.4)."""
    return jsonify(about.facts(notify.operator_name()))


@app.get("/portal/api/privacy")
def privacy_notice():
    """The notice in force (or ?version=n), the list of versions, the operator's name and the days requests are kept —
    for anyone, signed in or not. notice is null while no version is published: the page shows the default text."""
    asked = request.args.get("version")
    try:
        shown = privacy.version(asked) if asked else privacy.current()
        if asked and shown is None:
            return message("privacy.unknown", 404)
        versions = privacy.history()
    except PyMongoError as exc:
        log.warning("Privacy notice not read: %s", exc)
        return message("upstream.unavailable", 503)
    return jsonify(notice=shown, current=versions[0]["version"] if versions else None, versions=versions,
                   operator=notify.operator_name(), days=requestlog.global_days())


@app.put("/portal/api/privacy")
@require_login
@admin_required
@server_admin_required
def publish_privacy_notice():
    """{text, note}: a new version of the notice (server administrators outside support access). A journal event."""
    if g.support:
        return message("privacy.readOnly", 403)
    data = request.get_json(silent=True) or {}
    found = privacy.publish(data.get("text"), data.get("note"), g.user)
    audit.info("user=%s action=privacy-publish version=%s", g.user, found["version"])
    log_event("privacy-publish", tenant=None, detail=f'version={found["version"]}')
    return message("privacy.published", 200, params={"version": found["version"]}, notice=found)


# --------------------------------------------------------------------------- forwarding (ADR 0018)
def forwarding_own_hosts() -> set[str]:
    """This installation's own host and its organisations' verified domains: a destination there would loop."""
    return {_installation_host()} | {d["_id"] for d in domains.load(None, every=True) if d.get("verified")}


def forwarding_view() -> dict:
    """The resolver of last resort and every rule, each with the organisations whose prefixes it overlaps."""
    tenant_list = tenants.load()
    return {"fallback": forwarding.fallback(),
            "rules": [{**r, "organisations": forwarding.overlaps(r["prefix"], tenant_list)}
                      for r in forwarding.rules()],
            "readOnly": bool(g.support)}


def tell_forwarded(action: str, detail: str, before: dict | None, after: dict | None) -> list[str]:
    """A rule change that changes where codes go (forwarding.changes_destination()), for each organisation whose
    prefixes the rule overlaps (finding F-028, ADR 0046): the event in that organisation's own audit trail, by the
    operator, and a message to its administrators (forwarding-on: its codes now go to the rule's destination;
    forwarding-off: the rule no longer sends them). Returns the names of the organisations concerned."""
    if not forwarding.changes_destination(before, after):
        return []
    prefix = (after or before)["prefix"]
    going = forwarding.destination(after)
    told = []
    for tenant in tenants.load():
        prefixes = forwarding.covered(prefix, tenant)
        if not prefixes:
            continue
        log_event(action, tenant=tenant["id"], detail=detail)
        for user in monitor.recipients(tenant["id"]):
            notify.send(user, "forwarding-on" if going else "forwarding-off", prefix=prefix,
                        target=(going or forwarding.destination(before))[0], organisation=tenant["name"],
                        prefixes=", ".join(prefixes), at=notify.now_text() + " UTC")
        told.append(tenant["name"])
    return sorted(told)


def tell_covered(tenant: dict, previous: list[str]) -> list[str]:
    """An organisation given prefixes that an enabled forwarding rule already covers (finding F-028, ADR 0054): for
    each such rule, the event forwarding-covered in that organisation's own audit trail, by the operator, and the
    message forwarding-covered to its administrators. Returns the prefixes of the rules concerned."""
    found = forwarding.newly_covered(previous, tenant)
    for rule, prefixes in found:
        log_event("forwarding-covered", tenant=tenant["id"],
                  detail=f'prefix={rule["prefix"]} target={rule["target"]} prefixes={",".join(prefixes)}')
        for user in monitor.recipients(tenant["id"]):
            notify.send(user, "forwarding-covered", prefix=rule["prefix"], target=rule["target"],
                        organisation=tenant["name"], prefixes=", ".join(prefixes), at=notify.now_text() + " UTC")
    return [rule["prefix"] for rule, _ in found]


def forwarding_writable():
    """None, or the refusal during support access."""
    return message("forwarding.readOnly", 403) if g.support else None


@app.get("/portal/api/forwarding")
@require_login
@server_admin_required
def get_forwarding():
    """Forwarding by prefix and the resolver of last resort (Documentation/adr/0018-forwarding.md)."""
    return jsonify(forwarding_view())


@app.put("/portal/api/forwarding/fallback")
@require_login
@server_admin_required
def put_forwarding_fallback():
    """{enabled, url}: the resolver of last resort switched on or off, its address (empty: https://id.gs1.org)."""
    refused = forwarding_writable()
    if refused:
        return refused
    data = request.get_json(silent=True) or {}
    found = forwarding.set_fallback(data.get("enabled"), data.get("url"), g.user, forwarding_own_hosts())
    audit.info("user=%s action=forwarding-fallback enabled=%s url=%s", g.user, found["enabled"], found["url"])
    log_event("forwarding-fallback", tenant=None, detail=f'enabled={str(found["enabled"]).lower()} url={found["url"]}')
    return message("forwarding.fallbackSaved" if found["enabled"] else "forwarding.fallbackOff", 200,
                   params={"url": found["url"]}, **forwarding_view())


@app.post("/portal/api/forwarding/rules")
@require_login
@server_admin_required
def post_forwarding_rule():
    """{prefix, target, mode, enabled, note}: a new rule."""
    refused = forwarding_writable()
    if refused:
        return refused
    data = request.get_json(silent=True) or {}
    found, _ = forwarding.save_rule(data.get("prefix"), data, g.user, forwarding_own_hosts(), new=True)
    audit.info("user=%s action=forwarding-rule-create prefix=%s", g.user, found["prefix"])
    detail = f'prefix={found["prefix"]} target={found["target"]} enabled={str(found["enabled"]).lower()}'
    log_event("forwarding-rule-create", tenant=None, detail=detail)
    tell_forwarded("forwarding-rule-create", detail, None, found)
    return message("forwarding.ruleSaved", 200, params={"prefix": found["prefix"]}, **forwarding_view())


@app.put("/portal/api/forwarding/rules/<prefix>")
@require_login
@server_admin_required
def put_forwarding_rule(prefix):
    """{target, mode, enabled, note}: a rule changed (its prefix stays)."""
    refused = forwarding_writable()
    if refused:
        return refused
    data = request.get_json(silent=True) or {}
    found, before = forwarding.save_rule(prefix, data, g.user, forwarding_own_hosts(), new=False)
    audit.info("user=%s action=forwarding-rule-update prefix=%s", g.user, found["prefix"])
    detail = f'prefix={found["prefix"]} target={found["target"]} enabled={str(found["enabled"]).lower()}'
    log_event("forwarding-rule-update", tenant=None, detail=detail)
    tell_forwarded("forwarding-rule-update", detail, before, found)
    return message("forwarding.ruleSaved", 200, params={"prefix": found["prefix"]}, **forwarding_view())


@app.delete("/portal/api/forwarding/rules/<prefix>")
@require_login
@server_admin_required
def delete_forwarding_rule(prefix):
    """A rule removed."""
    refused = forwarding_writable()
    if refused:
        return refused
    found = forwarding.remove_rule(prefix)
    audit.info("user=%s action=forwarding-rule-remove prefix=%s", g.user, found["prefix"])
    detail = f'prefix={found["prefix"]} target={found["target"]}'
    log_event("forwarding-rule-remove", tenant=None, detail=detail)
    tell_forwarded("forwarding-rule-remove", detail, found, None)
    return message("forwarding.ruleRemoved", 200, params={"prefix": found["prefix"]}, **forwarding_view())


@app.errorhandler(forwarding.ForwardingError)
def on_forwarding_error(err):
    """A forwarding setting or rule refused: 422 (404 for an unknown rule) with the message code."""
    return message(err.code, 404 if err.code == "forwarding.unknownRule" else 422, params=err.params)


@app.errorhandler(privacy.PrivacyError)
def on_privacy_error(err):
    """A version of the privacy notice refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.get("/portal/locales/<tag>.json")
def locale_catalogue(tag):
    """The catalogue of a language other than Portuguese and English (Documentation/adr/0014-interface-languages.md),
    for anyone: the sign-in page needs it too."""
    if tag not in users.LANGUAGES or tag in ("pt-BR", "en-GB"):
        return Response(status=404)
    return send_from_directory(os.path.join(STATIC_DIR, "locales"), f"{tag}.json", mimetype="application/json")


def shown_username(typed: str) -> str:
    """A user name typed at a failed sign-in, as written to the log and the audit trail: anyone can type
    it, so line breaks and other unprintable characters (which could forge log lines) become "?" and it
    is cut at the longest valid user name."""
    if not typed:
        return "-"
    text = "".join(c if c.isprintable() else "?" for c in typed)
    return text if len(text) <= 64 else text[:64] + "…"


@app.post("/portal/api/login")
def login():
    """Signs a user in: delayed per user name from each address and limited per address (never locked by user name
    alone), audited, and the session is bound to the account's password fingerprint.
    """
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    pair, by_addr, by_user = login_keys(username)
    wait = max(throttle.delay(pair), throttle.retry_after(by_addr, limit=MAX_ADDRESS_FAILURES))
    if wait:
        return wait_answer(wait)
    account = users.get(username) if username else None
    tenant = (account or {}).get("tenant")
    if not username or not users.verify(username, password):
        throttle.fail(pair, by_addr, by_user)
        typed = shown_username(username)
        audit.info("user=%s action=login-failed addr=%s", typed, client_address())
        if account:
            log_event("login-failed", user=typed, detail=client_address(), tenant=tenant, actor_tenant=tenant)
        else:       # a name of no account: counted, one journal event an hour (ADR 0031, section 2.3)
            failcount.note("sign-in", client_address())
        if account and throttle.count(by_user) == MAX_LOGIN_FAILURES:   # tell the owner, once in the window
            notify.send(username, "sign-in-failures", when=notify.now_text(), minutes=LOCKOUT_SECONDS // 60)
        time.sleep(FAILURE_PAUSE)
        return message("auth.invalid", 401)
    if tenant_blocked(account):
        audit.info("user=%s action=login-refused addr=%s", username, client_address())
        log_event("login-refused", user=username, detail=client_address(), tenant=tenant, actor_tenant=tenant)
        return message("auth.tenantDisabled", 403)
    # a sign-in clears the user name's failures, never the address's: an account of one's own must not reset the
    # address's count between guesses at other accounts
    if sso.password_off_for(account):
        # the organisation signs its people in with its own provider (ADR 0012); the password was right, so saying
        # so tells nothing to someone who did not know it
        throttle.clear(pair, by_user)
        audit.info("user=%s action=login-refused addr=%s reason=sso-only", username, client_address())
        log_event("login-refused", user=username, detail=f"{client_address()} password sign-in off (single sign-on)",
                  tenant=tenant, actor_tenant=tenant)
        return message("auth.ssoRequired", 403)
    throttle.clear(pair, by_user)
    if breached.found(password) and account.get("mustChangeReason") != "breached":
        # a password in the list of breached passwords (ADR 0076 §2.3): signed in, but it must be changed first
        users.mark_breached(username)
        audit.info("user=%s action=password-breached addr=%s", username, client_address())
        log_event("password-breached", user=username, tenant=tenant, actor_tenant=tenant)
    if secondfactor.enabled(account):
        # the password was right; the session opens only with the second factor (ADR 0072, section 2.3)
        session.clear()
        session["second"] = {"user": username, "fp": users.fingerprint(username), "at": int(time.time()),
                             "language": str(data.get("language") or "")[:16]}
        audit.info("user=%s action=login-password-ok addr=%s", username, client_address())
        return message("secondFactor.codeNeeded", 200, user=username, secondStep=True)
    open_session(username, data.get("language"), client_address(), "password")
    return message("auth.welcome", 200, user=username, mustChange=bool((users.get(username) or {}).get("mustChange")))


@app.post("/portal/api/login/code")
def login_code():
    """{code}: the second step of a sign-in (Documentation/adr/0072-second-factor.md, section 2.3): a code of the
    authenticator app, or a recovery code, for the user whose password this browser has just given. The pending
    sign-in lasts SECOND_STEP_SECONDS and ends with the password's fingerprint (a password changed meanwhile); after
    MAX_CODE_FAILURES wrong codes of the user name in the window the password must be typed again, and the account's
    owner is told."""
    pending = session.get("second") or {}
    username = pending.get("user")
    if (not username or time.time() - int(pending.get("at") or 0) > SECOND_STEP_SECONDS
            or not users.fingerprint_matches(username, pending.get("fp"))):
        session.pop("second", None)
        return message("secondFactor.expired", 401)
    by_addr, by_code = f"addr:{client_address()}", f"code-user:{username.lower()}"
    wait = throttle.retry_after(by_addr, limit=MAX_ADDRESS_FAILURES)
    if wait:
        return wait_answer(wait)
    account = users.get(username)
    tenant = (account or {}).get("tenant")
    if tenant_blocked(account):
        session.pop("second", None)
        return message("auth.tenantDisabled", 403)
    data = request.get_json(silent=True) or {}
    kind, left = secondfactor.verify(username, data.get("code"))
    if not kind:
        throttle.fail(by_addr, by_code)
        audit.info("user=%s action=login-failed addr=%s reason=second-factor", username, client_address())
        log_event("login-failed", user=username, detail=f"{client_address()} second factor", tenant=tenant,
                  actor_tenant=tenant)
        time.sleep(FAILURE_PAUSE)
        if throttle.count(by_code) >= MAX_CODE_FAILURES:
            session.pop("second", None)
            if throttle.count(by_code) == MAX_CODE_FAILURES:    # tell the owner, once in the window
                notify.send(username, "sign-in-failures", when=notify.now_text(), minutes=LOCKOUT_SECONDS // 60)
            return message("secondFactor.tooMany", 401)
        return message("secondFactor.codeWrong", 401)
    throttle.clear(by_code)
    language = pending.get("language") or None
    detail = f"{client_address()} {'recovery code' if kind == 'recovery' else 'second factor'}"
    open_session(username, language, detail, "password")
    if kind == "recovery":
        notify.send(username, "recovery-code-used", when=notify.now_text(), left=left)
    return message("auth.welcome", 200, user=username, mustChange=bool((account or {}).get("mustChange")),
                   recoveryLeft=left if kind == "recovery" else None)


def new_session_id(username: str, via: str) -> str:
    """A new session record of the user (sessions.py); its id goes into the cookie."""
    return sessions.open_record(username, via, SESSION_IDLE_MINUTES * 60, SESSION_MAX_HOURS * 3600,
                                request.headers.get("User-Agent"))


def open_session(username: str, language, detail: str, via: str) -> None:
    """Signs the user in on this browser (via "password" or "sso"): a new session record (ADR 0034) bound to the
    account's password fingerprint, the audit trail and the journal."""
    tenant = (users.get(username) or {}).get("tenant")
    session.clear()
    session.permanent = True
    session.update(user=username, fp=users.fingerprint(username), was_logged_in=True, since=int(time.time()),
                   **{sessions.COOKIE_KEY: new_session_id(username, via)})
    if via == "sso":
        session["via"] = "sso"
    audit.info("user=%s action=login addr=%s", username, client_address())
    users.touch_login(username)
    users.note_language(username, language)     # the language of his messages, until he chooses one
    log_event("login", user=username, detail=detail, tenant=tenant, actor_tenant=tenant)


@app.post("/portal/api/logout")
def logout():
    """Ends the session, its record included (every copy of the cookie stops working), and records it in the audit
    trail."""
    username, support = session.get("user"), session.get("support")
    sessions.end(session.get(sessions.COOKIE_KEY))
    session.clear()
    if username:
        tenant = (users.get(username) or {}).get("tenant")
        if support:
            log_event("support-close", user=username, tenant=support, actor_tenant=None, detail="logout")
        audit.info("user=%s action=logout", username)
        log_event("logout", user=username, tenant=tenant, actor_tenant=tenant)
    return message("auth.loggedOut")


@app.post("/portal/api/password")
@require_login
def change_password():
    """Changes the signed-in user's password (current password required, minimum length); ends the other
    sessions of the account and clears the must-change flag.
    """
    data = request.get_json(silent=True) or {}
    current = str(data.get("currentPassword", ""))
    new = str(data.get("newPassword", ""))
    keys = (f"password-user:{g.user.lower()}",)     # not the sign-in's keys: others' wrong passwords do not count
    if throttle.retry_after(*keys):
        return message("auth.locked", 429, params={"minutes": LOCKOUT_SECONDS // 60})
    if not users.verify(g.user, current):
        throttle.fail(*keys)
        raise ValidationError("password.currentWrong")
    if len(new) < users.MIN_PASSWORD_LENGTH:
        raise ValidationError("password.tooShort", min=users.MIN_PASSWORD_LENGTH)
    if breached.found(new):                             # in a list of breached passwords (ADR 0076 §2)
        raise ValidationError("password.breached")
    if new == current:
        raise ValidationError("password.sameAsCurrent")
    try:
        users.set_password(g.user, new, must_change=False)
    except users.StoreNotWritable as exc:
        log.error("Password change failed: %s", exc)
        return message("password.storeReadOnly", 500)
    # every session of the account ended (users.set_password); this browser stays signed in under a new id
    session.update(fp=users.fingerprint(g.user),
                   **{sessions.COOKIE_KEY: new_session_id(g.user, "sso" if session.get("via") == "sso" else "password")})
    audit.info("user=%s action=password-change", g.user)
    log_event("password-change", tenant=g.account_tenant)
    notify.send(g.user, "password-changed", when=notify.now_text())
    return message("password.changed")


# --------------------------------------------------------------------------- one's own sessions (ADR 0066)
def session_row(row: dict) -> dict:
    """A session of the list as the page receives it (dates in ISO 8601, UTC)."""
    return {**row, "created": store.iso(row["created"]), "seen": store.iso(row["seen"])}


@app.get("/portal/api/sessions")
@require_login
def list_sessions():
    """The signed-in user's open sessions (sessions.list_user), this browser's marked current."""
    return jsonify(sessions=[session_row(row) for row in sessions.list_user(g.user, session.get(sessions.COOKIE_KEY))])


@app.delete("/portal/api/sessions/<ref>")
@require_login
def end_session(ref):
    """Ends one of the signed-in user's other sessions, named as on the list: every copy of its cookie stops
    working. This browser's own session is ended by signing out."""
    if sessions.REF_PATTERN.fullmatch(ref) and sessions.ref(session.get(sessions.COOKIE_KEY)) == ref:
        return message("sessions.isCurrent", 400)
    if not sessions.end_ref(g.user, ref, keep=session.get(sessions.COOKIE_KEY)):
        return message("sessions.unknown", 404)
    audit.info("user=%s action=sessions-end count=1", g.user)
    log_event("sessions-end", tenant=g.account_tenant, detail="1")
    return message("sessions.ended")


@app.post("/portal/api/sessions/end-others")
@require_login
def end_other_sessions():
    """Signs the user out everywhere but in this browser: every other session of the account ends."""
    count = sessions.end_user(g.user, keep=session.get(sessions.COOKIE_KEY))
    audit.info("user=%s action=sessions-end count=%d", g.user, count)
    log_event("sessions-end", tenant=g.account_tenant, detail=str(count))
    return message("sessions.endedOthers", 200, params={"count": count}, count=count)


# --------------------------------------------------------------------------- the second factor (ADR 0072)
@app.errorhandler(secondfactor.SecondFactorError)
def on_second_factor_error(err):
    """A second factor request refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


def second_factor_view() -> dict:
    """The signed-in user's second factor as the Options show it."""
    account = users.get(g.user) or {}
    return {**secondfactor.state(account), "required": secondfactor.required(account),
            "sso": session.get("via") == "sso"}


@app.get("/portal/api/second-factor")
@require_login
def second_factor():
    """The signed-in user's second factor: on, since, recovery codes left, whether it is required."""
    return jsonify(second_factor_view())


@app.post("/portal/api/second-factor/setup")
@require_login
def second_factor_setup():
    """A new secret, pending until confirmed (secondfactor.begin): its otpauth address, its QR code (SVG) and the
    secret in groups of four for typing."""
    secret = secondfactor.begin(g.user)
    address = totp.uri(secret, g.user, appearance.title_of(appearance.current()))
    svg = io.BytesIO()
    segno.make(address, error="m").save(svg, kind="svg", scale=5, border=2, xmldecl=False, svgns=True)
    return jsonify(secret=totp.grouped(secret), uri=address,
                   qr="data:image/svg+xml;base64," + base64.b64encode(svg.getvalue()).decode("ascii"),
                   minutes=secondfactor.PENDING_MINUTES)


@app.post("/portal/api/second-factor/confirm")
@require_login
def second_factor_confirm():
    """{code}: confirms the pending secret; answers the recovery codes, once. The user's other sessions end (as after a
    password change), the journal records it and the user is told by e-mail."""
    data = request.get_json(silent=True) or {}
    had = secondfactor.enabled(users.get(g.user))
    codes = secondfactor.confirm(g.user, data.get("code"))
    count = sessions.end_user(g.user, keep=session.get(sessions.COOKIE_KEY))
    audit.info("user=%s action=second-factor-on again=%s", g.user, str(had).lower())
    log_event("second-factor-on", tenant=g.account_tenant, detail="again" if had else None)
    notify.send(g.user, "second-factor-on", when=notify.now_text())
    return message("secondFactor.on", 200, recovery=codes, ended=count, secondFactor=second_factor_view())


def password_confirmed(password) -> None:
    """The signed-in user's current password, checked with the password change's own throttle
    (password.currentWrong, auth.locked)."""
    keys = (f"password-user:{g.user.lower()}",)
    if throttle.retry_after(*keys):
        raise ValidationError("auth.locked", minutes=LOCKOUT_SECONDS // 60)
    if not users.verify(g.user, str(password or "")):
        throttle.fail(*keys)
        raise ValidationError("password.currentWrong")


@app.post("/portal/api/second-factor/recovery")
@require_login
def second_factor_recovery():
    """{password}: new recovery codes, answered once; the old ones stop working."""
    data = request.get_json(silent=True) or {}
    password_confirmed(data.get("password"))
    codes = secondfactor.new_recovery_codes(g.user)
    audit.info("user=%s action=second-factor-codes", g.user)
    log_event("second-factor-codes", tenant=g.account_tenant)
    return message("secondFactor.newCodes", 200, recovery=codes, secondFactor=second_factor_view())


@app.delete("/portal/api/second-factor")
@require_login
def second_factor_off():
    """{password, code}: turns the signed-in user's second factor off, with the current password and a code (or a
    recovery code); refused while it is required of the account."""
    account = users.get(g.user) or {}
    if not secondfactor.enabled(account):
        raise secondfactor.SecondFactorError("secondFactor.notOn")
    if secondfactor.required(account):
        raise secondfactor.SecondFactorError("secondFactor.isRequired")
    data = request.get_json(silent=True) or {}
    password_confirmed(data.get("password"))
    kind, _ = secondfactor.verify(g.user, data.get("code"))
    if not kind:
        throttle.fail(f"code-user:{g.user.lower()}")
        raise secondfactor.SecondFactorError("secondFactor.codeWrong")
    secondfactor.remove(g.user)
    audit.info("user=%s action=second-factor-off", g.user)
    log_event("second-factor-off", tenant=g.account_tenant)
    notify.send(g.user, "second-factor-off", when=notify.now_text(), by=g.user)
    return message("secondFactor.off", 200, secondFactor=second_factor_view())


@app.delete("/portal/api/users/<username>/second-factor")
@require_login
@admin_required
def reset_second_factor(username):
    """An administrator removes a user's second factor (lost phone and recovery codes): an organisation's administrator
    for its users, a server administrator for anyone, never in support access. The user's sessions end; at the next
    sign-in by password the user sets it up again when it is required."""
    if g.support:
        return message("secondFactor.readOnly", 403)
    if username == g.user:
        raise users.UserError("users.notSelf")
    target = managed_account(username)
    if not secondfactor.remove(username):
        raise secondfactor.SecondFactorError("secondFactor.notOnUser", user=username)
    sessions.end_user(username)
    audit.info("user=%s action=second-factor-reset target=%s", g.user, username)
    log_event("second-factor-reset", tenant=target.get("tenant"), detail=username)
    notify.send(username, "second-factor-off", when=notify.now_text(), by=g.user)
    return message("secondFactor.reset", 200, params={"user": username})


@app.put("/portal/api/second-factor/required")
@require_login
@admin_required
def set_second_factor_required():
    """{"tenant": id or "operator", "enabled": bool}: whether the organisation requires a second factor of its editors
    and administrators (ADR 0072, section 2.4). An organisation's administrators set their own; a server administrator
    any, and the operator's scope, outside support access. Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("secondFactor.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    kept, changed = secondfactor.set_required(tenant_id, data.get("enabled"), g.user)
    if changed:
        detail = f"required={'on' if kept['required'] else 'off'}"
        audit.info("user=%s action=second-factor-required tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("second-factor-required", tenant=tenant_id, detail=detail)
    return message("secondFactor.requiredOn" if kept["required"] else "secondFactor.requiredOff", 200,
                   secondFactor={**kept, "editable": True, "missing": secondfactor.missing(tenant_id)})


# --------------------------------------------------------------------------- e-mail: recovery and links
@app.get("/portal/api/login/options")
def login_options():
    """What the sign-in page offers besides the password: recovery by e-mail when mail is on."""
    return jsonify(passwordRecovery=mail.enabled(), sso=sso.any_enabled())


def _link_params(purpose: str, token: str) -> dict:
    """The link and its validity, as the messages show them."""
    hours = tokens.validity_hours(purpose)
    return {"link": tokens.link(token, purpose, notify.link_base()),
            "hours": f"{hours:g}", "minutes": f"{round(hours * 60)}"}


def send_link(username: str, purpose: str, template: str, language: str | None = None) -> bool:
    """Issues a single-use link and queues the message that carries it; the link is withdrawn when no message
    could be queued."""
    token = tokens.issue(username, purpose)
    if notify.send(username, template, language=language, **_link_params(purpose, token)):
        return True
    tokens.purge(username, purpose)
    return False


@app.post("/portal/api/password/forgot")
def forgot_password():
    """Password recovery (Documentation/adr/0004-e-mail.md, decision 6): sends a recovery link when the user name
    or address typed belongs to an account that may sign in and has an address (one link per account when the
    address is used in several organisations, ADR 0036). The answer, and the time it
    takes, are the same whether or not an account matched."""
    if not mail.enabled():
        return message("password.recoveryOff", 404)
    data = request.get_json(silent=True) or {}
    typed = str(data.get("login", "")).strip()[:users.EMAIL_MAX]
    if not typed:
        raise ValidationError("password.recoveryMissing")
    started = time.monotonic()
    keys = (f"forgot-user:{typed.lower()}", f"forgot-addr:{client_address()}")
    if throttle.over(keys[0], RECOVERY_PER_LOGIN) or throttle.over(keys[1], RECOVERY_PER_ADDRESS):
        return message("password.recoveryLimit", 429, params={"minutes": LOCKOUT_SECONDS // 60})
    throttle.fail(*keys)
    for username in users.find_logins(typed):          # an address may belong to one account per organisation
        account = users.get(username)
        if not (account and account.get("email") and notify.reachable(account) and not sso.password_off_for(account)):
            continue
        language = account.get("language") or data.get("language")
        if send_link(username, "reset", "password-recovery", language=language):
            tenant = account.get("tenant")
            audit.info("user=%s action=password-recovery addr=%s", username, client_address())
            log_event("password-recovery", user=username, detail=client_address(), tenant=tenant, actor_tenant=tenant)
    time.sleep(max(0.0, RECOVERY_SECONDS - (time.monotonic() - started)))
    return message("password.recoverySent")


def _bad_link(key: str):
    throttle.fail(key)
    return message("password.linkInvalid", 410)


@app.post("/portal/api/password/link/check")
def check_password_link():
    """Whether a single-use link is still valid, and for whom: the page shows the user name before the user types
    a password. Nothing is used up."""
    key = f"link-addr:{client_address()}"
    if throttle.over(key, BAD_LINKS_PER_ADDRESS):
        return message("password.linkLimit", 429, params={"minutes": LOCKOUT_SECONDS // 60})
    found = tokens.peek((request.get_json(silent=True) or {}).get("token"))
    if not found or not notify.reachable(users.get(found["user"])):
        return _bad_link(key)
    return jsonify(user=found["user"], purpose=found["purpose"], min=users.MIN_PASSWORD_LENGTH)


@app.post("/portal/api/password/link")
def set_password_by_link():
    """Sets the password through an invitation or recovery link: the link is used up, every session and every other
    link of the account end, and a recovery is followed by a security message."""
    key = f"link-addr:{client_address()}"
    if throttle.over(key, BAD_LINKS_PER_ADDRESS):
        return message("password.linkLimit", 429, params={"minutes": LOCKOUT_SECONDS // 60})
    data = request.get_json(silent=True) or {}
    token, new = data.get("token"), str(data.get("newPassword", ""))
    if not tokens.peek(token):
        return _bad_link(key)
    if len(new) < users.MIN_PASSWORD_LENGTH:
        raise ValidationError("password.tooShort", min=users.MIN_PASSWORD_LENGTH)
    if breached.found(new):                             # in a list of breached passwords (ADR 0076 §2): the link kept
        raise ValidationError("password.breached")
    used = tokens.consume(token)                        # atomically: a link works once
    account = users.get(used["user"]) if used else None
    if not used or not notify.reachable(account):
        return _bad_link(key)
    username, purpose, tenant = used["user"], used["purpose"], account.get("tenant")
    try:
        users.set_password(username, new, must_change=False)
    except users.StoreNotWritable as exc:
        log.error("Password through a link not set: %s", exc)
        return message("password.storeReadOnly", 500)
    tokens.purge(username)
    throttle.clear_user(username.lower())               # its sign-in delays end, from every address
    users.note_language(username, data.get("language"))
    action = "invite-accepted" if purpose == "invite" else "password-reset"
    audit.info("user=%s action=%s addr=%s", username, action, client_address())
    log_event(action, user=username, detail=client_address(), tenant=tenant, actor_tenant=tenant)
    if purpose == "reset":
        notify.send(username, "password-changed", when=notify.now_text())
    session.clear()
    return message("password.set", 200, purpose=purpose, user=username)


@app.get("/portal/healthz")
def healthz():
    """Health check for Compose and monitoring: the portal is up, whether the resolver answers, whether a job
    worker is running (jobs.WORKER_ALIVE_SECONDS) and whether e-mail is configured."""
    try:
        status, _ = resolver("GET", "/heartbeat")
    except UpstreamError:
        status = 0
    try:
        workers = jobs.workers_alive()
    except PyMongoError:
        workers = 0
    return jsonify(portal="ok", resolver="ok" if status == 200 else "unavailable",
                   worker="ok" if workers else "unavailable", mail="on" if mail.enabled() else "off"), 200


# --------------------------------------------------------------------------- portal API
@app.get("/portal/api/config")
@require_login
def config():
    """Everything the page needs at start-up: user, role, prefixes, resolver address, link types, primary keys
    with their qualifiers and allowed qualifier shapes, languages, import limits and the data attributes on offer.
    """
    return jsonify(
        user=g.user, role=g.role, prefixes=g.prefixes, mustChange=g.must_change, secondFactorSetup=g.must_setup,
        mustChangeReason=(users.get(g.user) or {}).get("mustChangeReason"),      # ADR 0076 §2.3
        accountRole=g.account_role, serverAdmin=g.server_admin,
        tenant=tenant_summary(g.account_tenant), support=tenant_summary(g.support),
        resolver=RESOLVER_PUBLIC_URL,
        linkTypes=[{"code": code, "group": group} for code, group, _ in gs1.LINK_TYPES],
        # the menu's groups in the order that suits each key type (item 9.4)
        linkTypeOrder={ai: gs1.link_group_order(ai) for ai in ["*", *gs1.PRIMARY_KEYS]},
        keys=[{"code": ai, "name": name, "qualifiers": gs1.key_qualifiers(ai),
               "shapes": [[{"ai": q, "required": req} for q, req in shape] for shape in gs1.KEY_SHAPES.get(ai, [[]])],
               # section 2.5.9: a serial number's variant and batch are informative; a key-level record is possible
               "informative": ({"serial": gs1.INFORMATIVE_QUALIFIERS[ai][0], "ais": list(gs1.INFORMATIVE_QUALIFIERS[ai][1])}
                               if ai in gs1.INFORMATIVE_QUALIFIERS else None),
               "keyLevel": gs1.has_key_level(ai)}
              for ai, (name, _) in gs1.PRIMARY_KEYS.items()],
        rules=gs1.browser_rules(),
        languages=gs1.LANGUAGES,
        importLimits=sheet.limits(),
        dataAttributes=syntax.ENGINE.describe(),
        session=session_info(),
        mail={"enabled": mail.enabled()},
        requestLog={"days": requestlog.days_for(g.tenant, g.tenants), "whole": log_sees_everything()},
        domains={"installation": RESOLVER_PUBLIC_URL,
                 "verified": [{"domain": d["_id"], "url": domains.base_url(d), "defaultFor": d.get("defaultFor") or []}
                              for d in domains.verified(g.tenant)]},
        preferences=preferences_of(users.get(g.user) or {}),
        exportLimit=export_limit(),
        approvals=approvals_shown(),
        gcpTable=gcp_summary(),
        # the keys with an EPC and what a record needs before it has one (portal/epc.py; ADR 0010, section 8)
        epc={ai: epc.MINIMUM.get(ai, {}) for ai in epc.KEY_SCHEMES},
        # the label's scanning environments (Documentation/adr/0010-label-studio.md, section 7): their 2D symbols, the
        # X-dimension ranges and the sizes that keep within them, without and with an EAN/UPC beside (one size for
        # both), and the EAN/UPC's own when it has a size of its own (section 7.7); rank: the order
        # of the decision tree (JSON objects reach the page with their keys sorted)
        labelEnvironments={name: {"rank": rank, "table": env["table"],
                                  "keys": env["keys"] if env["keys"] != "any" else None,
                                  "anyKey": env["keys"] == "any", "symbols": list(env["symbols"]), "x": list(env["2d"]),
                                  "linearX": list(env["linear"]) if env["linear"] else None,
                                  "sizes": label.sizes_for(name), "sizesWithLinear": label.sizes_for(name, True)
                                  if env["linear"] else [],
                                  "linearSizes": label.linear_sizes_for(name) if env["linear"] else []}
                           for rank, (name, env) in enumerate(label.ENVIRONMENTS.items())},
    )


def gcp_summary() -> dict | None:
    """The GCP length table in use, for the page: {date, count}, or None (ADR 0015)."""
    found = gcp.info()
    return {"date": found["date"], "count": found["count"]} if found else None


def prefix_checks(prefixes) -> list[dict]:
    """An organisation's prefixes against GS1's GCP length table (ADR 0015): one {prefix, status, length} each, or
    none without a table."""
    found = [gcp.check_prefix(p) for p in prefixes or []]
    return [c for c in found if c]


def preferences_of(account: dict) -> dict:
    """The user's own e-mail choices (Options → E-mail): his address (set by the administrators), the language of
    his messages and each optional category, on or off."""
    chosen = account.get("notify") or {}
    return {"email": account.get("email"), "language": account.get("language"),
            "languageChosen": bool(account.get("languageChosen")),
            "notify": {name: bool(chosen.get(name, notify.CATEGORIES[name][1])) for name in notify.OPTIONAL}}


@app.get("/portal/api/preferences")
@require_login
def get_preferences():
    """The signed-in user's e-mail preferences."""
    return jsonify(preferences_of(users.get(g.user) or {}))


@app.put("/portal/api/preferences")
@require_login
def save_preferences():
    """Saves the language of the user's messages and the optional categories he wants."""
    data = request.get_json(silent=True) or {}
    choices = data.get("notify")
    if choices is not None:
        if not isinstance(choices, dict) or any(name not in notify.OPTIONAL for name in choices):
            raise users.UserError("preferences.categoryUnknown")
    account = users.set_preferences(g.user, language=data.get("language"), notify=choices)
    shown = preferences_of(account)
    log_event("preferences", tenant=g.account_tenant,
              detail=f'language={shown["language"]} ' + " ".join(f"{k}={'on' if v else 'off'}"
                                                                for k, v in shown["notify"].items()))
    return message("preferences.saved", 200, preferences=shown)


def tenant_summary(tenant_id: str | None) -> dict | None:
    """{"id", "name", "disabled"} of a tenant of this request, or None."""
    tenant = next((t for t in getattr(g, "tenants", None) or [] if t["id"] == tenant_id), None) if tenant_id else None
    return {"id": tenant["id"], "name": tenant["name"], "disabled": tenant["disabled"],
            "prefixes": tenant["prefixes"]} if tenant else None


def session_info() -> dict:
    """The session limits the page counts down from: idle limit, warning time, time left before the
    absolute limit and that limit in hours (seconds are relative, so the browser's clock does not matter)."""
    return {"idleSeconds": round(SESSION_IDLE_MINUTES * 60), "warningSeconds": round(SESSION_WARNING_SECONDS),
            "endsIn": max(0, round(session_ends_in())), "maxHours": SESSION_MAX_HOURS}


@app.get("/portal/api/session")
@require_login
def keep_alive():
    """Renews the session after the user has worked in the page without calling the server (typing, reading)
    or chose to stay signed in when warned; answers the same limits as the configuration."""
    return jsonify(session_info())


@app.get("/portal/api/record")
@require_login
def get_record():
    """One record (key + qualifier set) for the editor: description, targets with the default first, the
    Digital Link and the other records of the same key (for the list under Open record).
    """
    anchor = request_key(request.args)
    check_access(anchor)
    pairs, informative = request_record(request.args, anchor)
    entries, default = read_entries(anchor)
    target = find_entry(entries, gs1.qualifier_list(pairs))
    stored = gs1.pairs_from(target.get("informativeQualifiers")) if target else []
    known = meta.load()
    others = []
    for entry in entries:
        if entry is target:
            continue
        # What the editor's "other records of this key" list shows: qualifiers, description, number of
        # targets and the last change made through the portal
        other = describe_entry(entry)
        info = meta.visible(known.get(meta.key(anchor, other.get("path", ""))), g.tenant) if other["kind"] != "other" else {}
        shown, landing, _ = gs1.record_view(entry.get("links") or [], default)
        other.update(description=entry.get("itemDescription") or "", links=len(shown), landingPage=landing,
                     updatedAt=info.get("updatedAt"), updatedBy=info.get("updatedBy"))
        others.append(other)
    ai, value = gs1.split_anchor(anchor)

    result = {
        "key": ai, "value": value, "anchor": anchor, "qualifiers": [list(p) for p in pairs],
        # the serial number's variant and batch typed now, and those kept with the record
        "informative": [list(p) for p in informative], "storedInformative": [list(p) for p in stored],
        "digitalLink": gs1.digital_link(link_base(anchor), anchor, gs1.join_informative(pairs, informative or stored)),
        "exists": target is not None,
        # section 2.5.9: whether the key has a record of its own (the editor offers one when saving)
        "hasKeyRecord": any(not e.get("qualifiers") for e in entries),
        "otherEntries": others,
        # With other entries on the same key the default link type is shared and cannot change here, unless the key
        # uses explicit default links (each record then has its own default target: ADR 0011, amendment).
        "sharedDefaultLinkType": default if others and default != gs1.LANDING_TYPE else None,
        "explicitDefaults": default == gs1.LANDING_TYPE,
        # whether the key's own record uses its page: a new record of the key starts with the same choice
        "keyRecordLanding": any(not e.get("qualifiers") and gs1.record_view(e.get("links") or [], default)[1]
                                for e in entries),
        "defaultLinkType": default,
        "description": "", "links": [], "landingPage": False,
        # the record's revision (ADR 0058): sent back with the save and the delete as If-Match
        "revision": revision.of(target),
        # a change of its safety-critical links waiting for a second person (ADR 0073 §4.8)
        "pendingApproval": pending_view(anchor, pairs),
    }
    if target:
        shown, landing, own_default = gs1.record_view(target.get("links") or [], default)
        result["description"] = target.get("itemDescription", "")
        result["landingPage"] = landing
        result["defaultLinkType"] = own_default
        result["links"] = [{        # default link first
            # a title the portal gave is shown empty, so that it follows the language if that changes (F21)
            "linkType": l.get("linktype"), "url": l.get("href"),
            "title": "" if gs1.is_default_title(l.get("linktype"), l.get("title") or "") else l.get("title") or "",
            "hreflang": l.get("hreflang") or ["pt"], "context": l.get("context") or [],
        } for l in shown]
    return with_etag(jsonify(result), 200, result["revision"])


def pending_view(anchor: str, pairs: list) -> dict | None:
    """The record's pending change still open, as the editor shows it; None without one (or when the portal's database
    cannot say)."""
    try:
        pending = approvals.find_open(anchor, gs1.qualifier_path(pairs, encode=False))
    except PyMongoError as exc:
        log.warning("Pending change of %s not read: %s", anchor, exc)
        return None
    return approvals.public(pending, g.user) if pending else None


@app.post("/portal/api/record")
@require_login
@role_required("editor")
def save_record():
    """Creates or replaces a record from the editor (editor role, within the user's prefixes). If-Match /
    If-None-Match: * make the save conditional on the record as the editor read it (ADR 0058); the answer gives the
    record's new revision."""
    data = request.get_json(silent=True) or {}
    take_reason(data.get("reason"))
    anchor, pairs, doc = build_document(data)
    take_signature(data.get("signature"))              # an electronic signature, when asked for (ADR 0075 §3.2)
    check_access(anchor)
    precondition = request_precondition()
    uri = gs1.digital_link(link_base(anchor), anchor,
                           gs1.join_informative(pairs, gs1.pairs_from(doc.get("informativeQualifiers"))))
    key_doc = key_record_document(anchor, pairs, doc, data.get("keyRecord"))
    if key_doc:
        entries, _ = read_entries(anchor)
        target = find_entry(entries, doc.get("qualifiers", []))
        check_precondition(precondition, target)         # out of date: refused before the key's own record is written
        # a reason when the organisation asks for one (ADR 0075 §2.3); both records wait together for a second person
        # when either changes safety-critical links (ADR 0073 §4)
        require_reason(anchor, pairs, "save", doc, target, key_doc)
        hold_for_approval(anchor, pairs, "save", doc, target, key_doc)
    if key_doc:
        store_record(anchor, [], key_doc)        # first, so the qualified record is never without a default above it
    saved = {}
    created = store_record(anchor, pairs, doc, precondition, saved)
    code = ("save.createdWithKey" if key_doc else "save.created") if created else ("save.updatedWithKey" if key_doc else "save.updated")
    response, status = message(code, 201 if created else 200, digitalLink=uri, created=created,
                               keyRecordCreated=bool(key_doc), warnings=saved_warnings(anchor, pairs, doc),
                               revision=saved.get("revision"))
    return with_etag(response, status, saved.get("revision"))


def strict_for(anchor: str) -> bool:
    """Whether the strict mode for safety-critical link types is on for the organisation that owns the key (ADR 0022,
    section 2.4); off when the portal's database cannot say."""
    try:
        return resolution.strict(tenants.owner(anchor, getattr(g, "tenants", None) or []))["strict"]
    except PyMongoError as exc:
        log.warning("Strict mode not read for %s: %s", anchor, exc)
        return False


def saved_warnings(anchor: str, pairs: list, doc: dict) -> list[dict]:
    """The warnings of ADR 0022, section 2.5, for a record just saved (the editor and the tenant API); an empty list
    when the key's records cannot be read again, never a failed save."""
    try:
        entries, _ = read_entries(anchor)
    except UpstreamError as exc:
        log.warning("Warnings not computed for %s: %s", anchor, exc)
        return []
    return safety.check(pairs, gs1.pairs_from(doc.get("informativeQualifiers")), doc.get("links"), entries,
                        strict_for(anchor))


@app.post("/portal/api/record/warnings")
@require_login
@role_required("editor")
def record_warnings():
    """The warnings of ADR 0022, section 2.5, for the record the editor holds, before it is saved: the same body as
    POST /portal/api/record (key, value, qualifiers, links); nothing is written. A record the editor cannot yet
    describe (an invalid key or qualifier) has no warnings."""
    data = request.get_json(silent=True) or {}
    try:
        anchor = request_key(data)
        pairs, informative = request_record(data, anchor)
    except (ValidationError, ValueError, TypeError, AttributeError):
        return jsonify({"warnings": []})
    if not gs1.split_anchor(anchor) or not allowed(anchor):
        return jsonify({"warnings": []})
    entries, _ = read_entries(anchor)
    rows = [row for row in data.get("links") or [] if isinstance(row, dict)]
    return jsonify({"warnings": safety.check(pairs, informative, rows, entries, strict_for(anchor))})


def key_record_document(anchor: str, pairs: list, doc: dict, request_data) -> dict | None:
    """The key-level record asked for when saving a qualified record of a key that has none (GS1-Conformant
    Resolver 1.2.1, section 2.5.9: a default link at the entry level or higher). request_data:
    {"mode": "copy", "description"} copies the targets being saved; {"mode": "target", "description", "url"}
    gives one target of the key's default link type, in the language of the record's default target.
    None when nothing was asked for, or the key already has its record."""
    if not isinstance(request_data, dict) or not pairs or not gs1.has_key_level(gs1.split_anchor(anchor)[0]):
        return None
    entries, _ = read_entries(anchor)
    if any(not e.get("qualifiers") for e in entries):
        return None
    ai, value = gs1.split_anchor(anchor)
    default = doc["links"][0]
    # With the item's page as default target, the key's record gets its own page (the same option), not a copy of
    # the qualified record's page link
    landing = doc["defaultLinktype"] == gs1.LANDING_TYPE
    if request_data.get("mode") == "target":
        rows = [{"linkType": default["linktype"] if landing else doc["defaultLinktype"], "url": request_data.get("url"),
                 "hreflang": default["hreflang"], "title": ""}]
    else:
        rows = [{"linkType": l["linktype"], "url": l["href"], "hreflang": l["hreflang"], "title": l["title"],
                 "context": l.get("context", [])} for l in doc["links"] if not gs1.is_landing(l)]
    _, _, key_doc = build_document({"key": ai, "value": value, "description": request_data.get("description") or doc["itemDescription"],
                                    "defaultLinkType": rows[0]["linkType"] if landing else doc["defaultLinktype"],
                                    "landingPage": landing, "links": rows})
    return key_doc


def store_record(anchor: str, pairs: list, doc: dict, precondition=None, saved: dict | None = None) -> bool:
    """Creates or replaces one record (primary key + qualifier set) with the safe call sequence.
    Returns True when the record was created. Used by the editor, the tenant API and spreadsheet imports.
    precondition: the If-Match / If-None-Match of the request (ADR 0058), checked on the record read here, then passed
    to the data entry API with the record's write; UpstreamError record.changed (412) when they do not hold. saved,
    when given, receives the record's new revision ("revision")."""
    qualifiers = doc.get("qualifiers", [])

    entries, current_default = read_entries(anchor)
    target = find_entry(entries, qualifiers)
    check_precondition(precondition, target)
    others = [e for e in entries if e is not target]

    # Explicit default links (ADR 0011, amendment): a key whose records use them takes this record's default target
    # as its own links of type gs1:defaultLink; a record that uses its page turns the key's other records to them
    # first, each keeping its own default target. Otherwise the default link type is shared (section 2.5.9 model).
    take_explicit = bool(others and current_default == gs1.LANDING_TYPE and doc["defaultLinktype"] != gs1.LANDING_TYPE)
    turn_others = bool(others and doc["defaultLinktype"] == gs1.LANDING_TYPE and current_default != gs1.LANDING_TYPE)
    if others and not take_explicit and not turn_others and doc["defaultLinktype"] != current_default:
        raise ValidationError("default.sharedMismatch", linkType=current_default, entries=describe_entries(others))
    # a change of safety-critical links needs a reason (ADR 0075 §2.3) and waits for a second person (ADR 0073 §4)
    # when the organisation asks for them: change.reasonRequired, approvals.Held, nothing written
    require_reason(anchor, pairs, "save", doc, target)
    hold_for_approval(anchor, pairs, "save", doc, target)
    if take_explicit:
        doc["links"] = doc["links"] + gs1.explicit_default_links(doc["links"], doc["defaultLinktype"])
        doc["defaultLinktype"] = gs1.LANDING_TYPE
    if turn_others:
        turn_to_explicit_defaults(anchor, others, current_default)

    # Case 1: new key, or new batch/lot on an existing GTIN → POST /new (upsert appends the entry)
    if target is None:
        with journal_first(anchor, pairs, doc, "create"):
            status, body = resolver("POST", "/new", doc, precondition_headers(precondition))
            if not is_success(status, body):
                raise refused_upstream("upstream.createRejected", status, body)
            note_revision(saved, body)
        audit.info("user=%s action=create anchor=%s%s links=%d",
                   g.user, anchor, gs1.qualifier_path(pairs), len(doc["links"]))
        tell_safety_changes(anchor, pairs, [], doc["links"])
        return True

    # Case 2: existing entry → one PUT: the links sent merged on linktype+hreflang+context, the links the user removed
    # named in removeLinks and taken out in the same write (ADR 0059), so a save is never half applied and the product
    # is never left without a target. A data entry API that does not count them (removedLinks) did not remove them.
    new_keys = {gs1.link_key(l) for l in doc["links"]}
    removed = [{"linktype": l["linktype"], "hreflang": l.get("hreflang") or [],
                "context": l.get("context") or []}
               for l in target.get("links", []) if gs1.link_key(l) not in new_keys]
    with journal_first(anchor, pairs, doc, "update"):
        status, body = resolver("PUT", anchor, {**doc, "removeLinks": removed} if removed else doc,
                                precondition_headers(precondition))
        if not is_success(status, body):
            raise refused_upstream("upstream.updateRejected", status, body)
        note_revision(saved, body)
        if removed and not (isinstance(body, dict) and "removedLinks" in body):
            raise UpstreamError("upstream.partialUpdate", 502, body, count=len(removed))

    audit.info("user=%s action=update anchor=%s%s links=%d removed=%d",
               g.user, anchor, gs1.qualifier_path(pairs), len(doc["links"]), len(removed))
    tell_safety_changes(anchor, pairs, target.get("links") or [], doc["links"])
    return False


def tell_safety_changes(anchor: str, pairs: list, before: list, after: list) -> None:
    """A record just written changed safety-critical links (ADR 0073, section 2): its organisation's administrators
    are told at once, or, during an import (g.safety_batch), once when it ends. Never fails the write."""
    found = safetylinks.changes(before, after)
    if not found:
        return
    try:
        owner = tenants.owner(anchor, getattr(g, "tenants", None) or tenants.load())
    except PyMongoError as exc:
        log.warning("Safety-critical change of %s not told: %s", anchor, exc)
        return
    record = safetylinks.record_text(anchor, pairs)
    batch = g.get("safety_batch")
    if batch is not None:
        batch.append({"tenant": owner, "record": record, "changes": found})
        return
    safetylinks.tell(owner, record, found, g.get("user") or "-")


def write_via() -> str:
    """How a write reached the portal: "import" (an import's worker), "api:<key id>" (the tenant API) or "editor"."""
    if g.get("safety_batch") is not None:
        return "import"
    if g.get("api_key"):
        return f"api:{g.api_key['_id']}"
    return "editor"


def take_signature(value, meaning: str = "authorship", **asked) -> dict | None:
    """The electronic signature a person gives with a write or an approval (ADR 0075 §3.2): {"password", "code"?}
    checked by signatures.sign() for the signed-in user, with the throttles of a password confirmation and of a code
    (a wrong one counts, as at sign-in: auth.locked when too many); the signature, or None when none is given. Kept in
    g.signatures for the journal events of the request. 422 signature.invalid for a wrong password or code (asked:
    the parameters of the refusal, so that the dialog can ask again), signature.unavailable without a password."""
    g.signatures = None
    if value is None or g.get("api_key"):              # an API key cannot sign: it is never asked to
        return None
    user = g.get("user")
    keys = (f"password-user:{(user or '').lower()}", f"code-user:{(user or '').lower()}")
    if any(throttle.retry_after(k) for k in keys):
        raise ValidationError("auth.locked", minutes=LOCKOUT_SECONDS // 60)
    try:
        signature = signatures.sign(user, value, meaning)
    except signatures.SignatureError as exc:
        if exc.wrong:
            throttle.fail(keys[0] if exc.wrong == "password" else keys[1])
            audit.info("user=%s action=signature-failed meaning=%s", user, meaning)
        exc.params = {**asked, **signatures.ask(user), **exc.params}
        raise
    g.signatures = [signature]
    return signature


def take_reason(value) -> None:
    """The reason for change a request gives with a record write (ADR 0075 §2.2), cleaned, for the journal event and a
    held change; reasons.ReasonError (422) for one that is not text or too long."""
    g.change_reason = reasons.clean(value)


def require_reason(anchor: str, pairs: list, kind: str, doc: dict | None, target: dict | None,
                   key_doc: dict | None = None) -> None:
    """A reason for change (ADR 0075 §2.3) and an electronic signature (§3): a save (kind "save", with the key's own
    record key_doc from the editor) or a delete (kind "delete") that changes safety-critical links of a record whose
    organisation requires a reason is refused without one (422 change.reasonRequired, the record and the changes
    named), before anything is written or held. Where it requires a signature (which implies the reason), a person
    who has not signed is asked to (422 change.signatureRequired, with whether a code is asked; 422
    signature.unavailable for an account without a password); an API key, which cannot sign, is refused (403
    signature.required) unless the organisation also requires approval, when the change is held and its approver
    signs; an import signed at its last step carries its signature. Nothing while an approval writes a held change,
    which kept its author's reason and signature."""
    if g.get("approving"):
        return
    found = safetylinks.changes((target or {}).get("links") or [], doc["links"] if kind == "save" else [])
    if key_doc:
        found += safetylinks.changes([], key_doc["links"])
    if not found:
        return
    owner = tenants.owner(anchor, getattr(g, "tenants", None) or tenants.load())
    params = {"record": safetylinks.record_text(anchor, pairs), "changes": [safetylinks.line(c) for c in found]}
    if signatures.required(owner) and not g.get("signatures"):
        if g.get("api_key"):
            if not approvals.required(owner):
                raise signatures.SignatureError("signature.required", 403, **params)
        elif g.get("safety_batch") is not None:        # an import applied before the requirement, not signed
            raise signatures.SignatureError("signature.required", 403, **params)
        elif not signatures.can_sign(g.get("user")):
            raise signatures.SignatureError("signature.unavailable", **params)
        else:
            raise signatures.SignatureError("change.signatureRequired", **params, **signatures.ask(g.get("user")))
    if not g.get("change_reason") and (reasons.required(owner) or signatures.required(owner)):
        raise ValidationError("change.reasonRequired", **params)


def hold_for_approval(anchor: str, pairs: list, kind: str, doc: dict | None, target: dict | None,
                      key_doc: dict | None = None) -> None:
    """Approval by a second person (ADR 0073 §4): a save (kind "save", the record doc and, from the editor, the key's
    own record key_doc created with it) or a delete (kind "delete") that changes safety-critical links of a record
    whose organisation requires approval is kept as a pending change, its approvers told, and approvals.Held raised:
    nothing is written. 409 approval.pendingExists when the record already has one. Nothing happens for a write
    that changes no safety-critical link, without the setting, or while an approval writes its change."""
    if g.get("approving"):
        return
    found = safetylinks.changes((target or {}).get("links") or [], doc["links"] if kind == "save" else [])
    key_record = safetylinks.record_text(anchor, [])
    if key_doc:
        found += [{**c, "on": key_record} for c in safetylinks.changes([], key_doc["links"])]
    if not found:
        return
    owner = tenants.owner(anchor, getattr(g, "tenants", None) or tenants.load())
    if not approvals.required(owner):
        return
    qpath = gs1.qualifier_path(pairs, encode=False)
    existing = approvals.find_open(anchor, qpath)
    if existing:
        raise approvals.ApprovalError("approval.pendingExists", 409, author=existing["author"],
                                      at=store.iso(existing["created"]), id=existing["_id"])
    record = safetylinks.record_text(anchor, pairs)
    via = write_via()
    pending = approvals.create(owner, anchor, pairs, qpath, record, kind, copy.deepcopy(doc), revision.of(target),
                               g.get("user") or "-", via, found, copy.deepcopy(key_doc), g.get("change_reason"),
                               (g.get("signatures") or [None])[0])
    detail = f"id={pending['_id']} record={record} kind={kind} via={via} changes={len(found)}"
    audit.info("user=%s action=approval-requested %s", g.get("user"), detail)
    log_event("approval-requested", tenant=owner, detail=detail)
    tell_approvers(pending)
    raise approvals.Held(pending)


def approval_lines(pending: dict) -> str:
    """The changes of a pending change as the messages show them, one per line."""
    return "\n".join((c["on"] + ": " if c.get("on") else "") + safetylinks.line(c) for c in pending.get("changes") or [])


def tell_approvers(pending: dict) -> int:
    """approval-requested to the organisation's editors and administrators whose prefixes cover the record, but its
    author (alerts). Never raises."""
    try:
        return sum(bool(notify.send(name, "approval-requested", record=pending["record"], by=pending["author"],
                                    changes=approval_lines(pending), expires=store.iso(pending["expiresAt"])[:10],
                                    link=notify.link_base() + "/portal/#approvals"))
                   for name in approvals.approvers(pending["tenant"], pending["anchor"]) if name != pending["author"])
    except PyMongoError as exc:
        log.warning("Approvers of %s not told: %s", pending["_id"], exc)
        return 0


def tell_author(pending: dict, template: str, **params) -> None:
    """One of approval-approved, -rejected, -expired, -conflict to the pending change's author (security); nothing
    for a change made through the tenant API (no account). Never raises."""
    if pending["author"].startswith("api:"):
        return
    try:
        notify.send(pending["author"], template, record=pending["record"], changes=approval_lines(pending),
                    at=notify.now_text(), created=store.iso(pending["created"]).replace("T", " ")[:16], **params)
    except PyMongoError as exc:
        log.warning("Author of %s not told: %s", pending["_id"], exc)


def note_revision(saved: dict | None, body) -> None:
    """Keeps the record's revision a write of the data entry API answered (ADR 0058) in saved, when asked."""
    if saved is not None and isinstance(body, dict) and "revision" in body:
        saved["revision"] = body["revision"]


def turn_to_explicit_defaults(anchor: str, entries: list[dict], key_default: str) -> None:
    """Gives each record of a key links of type gs1:defaultLink copying its default targets (its links of the key's
    default link type), and the key that default link type: nothing else changes, every record keeps its target.
    All are checked with the data entry API before any is written."""
    changed = []
    for entry in entries:
        links = entry.get("links") or []
        doc = {"anchor": anchor, "itemDescription": entry.get("itemDescription") or "",
               "defaultLinktype": gs1.LANDING_TYPE,
               "links": links + gs1.explicit_default_links(links, key_default)}
        for field in ("qualifiers", "informativeQualifiers"):
            if entry.get(field):
                doc[field] = entry[field]
        changed.append(doc)
    problems = rewrite_refusals(changed)
    if problems:
        first = problems[0]
        entry = entries[first.get("item", 1) - 1] if 0 < first.get("item", 1) <= len(entries) else {}
        raise ValidationError("record.rewriteRefused", record=describe_entry(entry).get("path") or anchor,
                              detail=str(first.get("error", ""))[:200])
    for doc in changed:           # each journalled as an update of its record (ADR 0026, section 2.1)
        with journal_first(anchor, gs1.pairs_from(doc.get("qualifiers")), doc, "update"):
            status, body = resolver("PUT", anchor, doc)
            if not is_success(status, body):
                raise refused_upstream("upstream.updateRejected", status, body)
    audit.info("user=%s action=explicit-defaults anchor=%s records=%d", g.user, anchor, len(changed))


@app.delete("/portal/api/record")
@require_login
@role_required("editor")
def delete_record():
    """Deletes one record; the key's other records are not touched (ADR 0023). If-Match makes the delete conditional
    on the record as the editor read it (ADR 0058)."""
    take_reason(request.args.get("reason"))
    anchor = request_key(request.args)
    check_access(anchor)
    body = request.get_json(silent=True)               # the signature in the body, never in the address (ADR 0075 §3)
    take_signature(body.get("signature") if isinstance(body, dict) else None)
    pairs, _ = request_record(request.args, anchor)
    remove_record(anchor, pairs, request_precondition())
    return message("delete.done")


def remove_record(anchor: str, pairs: list, precondition=None) -> None:
    """Deletes one record of a key, keeping the others (the editor and the tenant API), with the data entry API's
    record-level delete: one atomic write of the key's document, so the key's other records answer throughout (ADR
    0023; before it the portal deleted the whole key and wrote the others back). ValidationError record.notFound
    when the key has no record with those qualifiers. precondition: the request's If-Match (ADR 0058), checked here
    and by the data entry API's write; UpstreamError record.changed (412) when the record is no longer the one read."""
    entries, _ = read_entries(anchor)
    target = find_entry(entries, gs1.qualifier_list(pairs))
    check_precondition(precondition, target)
    if target is None:
        raise ValidationError("record.notFound")
    require_reason(anchor, pairs, "delete", None, target)            # ADR 0075 §2.3: change.reasonRequired
    hold_for_approval(anchor, pairs, "delete", None, target)         # ADR 0073 §4: approvals.Held, nothing removed
    with journal_first(anchor, pairs, target, "delete"):
        delete_one_record(anchor, target.get("qualifiers") or [], precondition)

    audit.info("user=%s action=delete anchor=%s%s", g.user, anchor, gs1.qualifier_path(pairs))
    tell_safety_changes(anchor, pairs, target.get("links") or [], [])


def delete_one_record(anchor: str, qualifiers: list, precondition=None) -> None:
    """One record removed by the data entry API (DELETE with removeRecord, ADR 0023), the others kept.
    ValidationError record.notFound when it is already gone; UpstreamError upstream.conflict when the key kept changing
    under other writers (409), record.changed when the preconditions (ADR 0058) no longer held (412),
    upstream.deleteFailed otherwise."""
    status, body = resolver("DELETE", anchor, {"removeRecord": True, "qualifiers": qualifiers},
                            precondition_headers(precondition))
    if status == 404:
        raise ValidationError("record.notFound")
    if not is_success(status, body):
        raise refused_upstream("upstream.deleteFailed", status, body)


def rewrite_refusals(entries: list[dict]) -> list[dict]:
    """What the data entry API would refuse in entries about to be written ([{"item", "error"}]), asked before
    anything is changed; [] from an API older than POST /validate (as before)."""
    if not entries:
        return []
    status, body = resolver("POST", "/validate", entries)
    if status != 200 or not isinstance(body, dict):
        return []
    return body.get("problems") or []


def fixed_serial_entry(entry: dict) -> dict | None:
    """A serial-number record registered with its variant or batch (before rule 2 of GS1-Conformant Resolver
    1.2.1, section 2.5.9, was applied) as the rule wants it: the serial number alone, the variant and batch kept
    as informative qualifiers. None when the entry does not break the rule."""
    ai, _ = gs1.split_anchor(entry.get("anchor", ""))
    pairs = gs1.pairs_from(entry.get("qualifiers"))
    own, informative = gs1.split_informative(ai, pairs)
    if not informative:
        return None
    fixed = {k: v for k, v in entry.items() if k not in ("qualifiers", "informativeQualifiers")}
    fixed["qualifiers"] = gs1.qualifier_list(own)
    fixed["informativeQualifiers"] = gs1.qualifier_list(informative)
    return fixed


def fix_serial_records(anchor: str) -> tuple[int, list[str]]:
    """Fixes every rule-2 record of a key: (records fixed, paths of the records left because their serial number
    already has a record of its own with other targets — the key is then left unchanged). A rule-2 record that only
    repeats the serial number's own record (same description and targets) is removed. Each record fixed is written
    as the serial number alone first, then the old record is removed with the record-level delete (ADR 0023), so the
    serial number answers at every step; the new records are checked first, and nothing is written when the data
    entry API would refuse one. Should a step fail, what was done is journalled and a second run finishes the key (an
    old record then repeats the new one and is removed)."""
    entries, _ = read_entries(anchor)
    singles = {tuple(sorted(gs1.pairs_from(e.get("qualifiers")))): e for e in entries}
    fixed, dropped, conflicts = [], [], []

    def same(a, b):
        links = lambda e: sorted((l.get("linktype"), l.get("href"), tuple(l.get("hreflang") or [])) for l in e.get("links") or [])
        return (a.get("itemDescription") or "") == (b.get("itemDescription") or "") and links(a) == links(b)

    for entry in entries:
        change = fixed_serial_entry(entry)
        if not change:
            continue
        own = tuple(sorted(gs1.pairs_from(change["qualifiers"])))
        if own in singles:
            if same(entry, singles[own]):
                dropped.append(entry)
            else:
                conflicts.append(describe_entry(entry).get("path") or "")
            continue
        singles[own] = change
        fixed.append((entry, change))
    if conflicts:
        return 0, conflicts
    problems = rewrite_refusals([change for _, change in fixed])
    if problems:
        first = problems[0]
        item = first.get("item", 1)
        entry = fixed[item - 1][1] if 0 < item <= len(fixed) else {}
        raise ValidationError("record.rewriteRefused", record=describe_entry(entry).get("path") or anchor,
                              detail=str(first.get("error", ""))[:200])
    done = 0
    try:
        for old, new in fixed:
            with journal_first(anchor, gs1.pairs_from(new["qualifiers"]), new, "create"):
                status, body = resolver("POST", "/new", new)
                if not is_success(status, body):
                    raise refused_upstream("upstream.updateRejected", status, body)
            with journal_first(anchor, gs1.pairs_from(old.get("qualifiers")), old, "delete"):
                delete_one_record(anchor, old.get("qualifiers") or [])
            done += 1
        for old in dropped:
            with journal_first(anchor, gs1.pairs_from(old.get("qualifiers")), old, "delete"):
                delete_one_record(anchor, old.get("qualifiers") or [])
            done += 1
    finally:
        if done:
            audit.info("user=%s action=fix-serials anchor=%s fixed=%d duplicates=%d%s", g.user, anchor,
                       min(done, len(fixed)), max(done - len(fixed), 0),
                       "" if done == len(fixed) + len(dropped) else " incomplete")
    return done, []


@app.post("/portal/api/records/fix-serials")
@require_login
@role_required("editor")
def fix_serials():
    """Serial-number records registered with their variant or batch, registered again as the serial number alone
    with the variant and batch as information (the record list's status "Serial registered with batch or
    variant"): those of one key ({key, value}) or every one in reach ({"all": true})."""
    data = request.get_json(silent=True) or {}
    if data.get("all"):
        anchors = sorted({line["anchor"] for line in summary_with_links()
                          if allowed(line["anchor"]) and describe_entry(line)["kind"] == "qualified"
                          and gs1.split_informative(gs1.split_anchor(line["anchor"])[0],
                                                    gs1.pairs_from(line.get("qualifiers")))[1]})
        targets = [(a, None) for a in anchors]
    else:
        anchor = request_key(data)
        check_access(anchor)
        targets = [(anchor, None)]
    fixed, conflicts, refused = 0, [], []
    for anchor, _ in targets:
        try:
            done, left = fix_serial_records(anchor)
        except ValidationError as exc:
            refused.append({"anchor": anchor, "code": exc.code, "params": exc.params})
            continue
        fixed += done
        conflicts += [anchor + path for path in left]
    if fixed:
        log_event("fix-serials", detail=f"fixed={fixed} conflicts={len(conflicts)} refused={len(refused)}")
    code = "rules.fixed" if fixed and not (conflicts or refused) else "rules.fixedSome" if fixed else "rules.fixedNone"
    return message(code, 200, params={"fixed": fixed, "conflicts": len(conflicts), "refused": len(refused)},
                   conflicts=conflicts, refused=refused)


@app.get("/portal/api/records")
@require_login
def list_records():
    """Every record on the resolver (one per primary key + qualifier set), with the portal's metadata.
    Searching and filtering happen in the browser; the list is small enough to send whole."""
    return jsonify({"records": visible_records()})


def visible_records() -> list[dict]:
    """The records of the record list: every record on the resolver the user may see, with the portal's metadata
    (also the overview's record quality, Documentation/adr/0007-overview-indicators.md)."""
    status, body = resolver("GET", "/summary")
    if status == 404:
        lines = []
    elif status != 200 or not isinstance(body, dict):
        raise UpstreamError("upstream.readFailed", 502, body)
    else:
        lines = body.get("data") or []
    known = meta.load()
    records = []
    # GS1-Conformant Resolver 1.2.1, section 2.5.9: keys that have a record of their own (no qualifiers)
    with_key_record = {line.get("anchor") for line in lines if not line.get("qualifiers")}
    for line in lines:
        anchor = line.get("anchor") or ""
        key = gs1.split_anchor(anchor)
        if not key or not allowed(anchor):
            continue                      # keys the portal does not manage, or outside the user's prefixes
        entry = describe_entry(line)
        qpath = entry.get("path", "")
        info = meta.visible(known.get(meta.key(anchor, qpath)), g.tenant) if entry["kind"] != "other" else {}
        records.append({
            "key": key[0], "value": key[1], "anchor": anchor, "kind": entry["kind"],
            "qualifiers": entry.get("qualifiers", []), "qpath": qpath,
            "informative": entry.get("informative", []),
            "other": entry.get("value") if entry["kind"] == "other" else None,
            "description": line.get("itemDescription") or "",
            "defaultLinkType": line.get("defaultLinktype"),
            "links": line.get("linkCount", 0),
            "updatedAt": info.get("updatedAt"), "updatedBy": info.get("updatedBy"),
            "createdAt": info.get("createdAt"), "createdBy": info.get("createdBy"),
            # qualified record of a key without a record of its own: other codes of that key answer 404
            "noKeyRecord": bool(entry["kind"] != "product" and gs1.has_key_level(key[0]) and anchor not in with_key_record),
            # a serial number registered together with its batch or variant (made before rule 2 was applied)
            "breaksRules": entry["kind"] == "qualified" and bool(gs1.split_informative(
                key[0], [tuple(p) for p in entry.get("qualifiers", [])])[1]),
        })
    return records


# --------------------------------------------------------------------------- spreadsheets
def summary_with_links() -> list[dict]:
    """Every record on the resolver with its targets (GET /summary?links=true), keys the portal manages only."""
    status, body = resolver("GET", "/summary?links=true")
    if status == 404:
        return []
    if status != 200 or not isinstance(body, dict):
        raise UpstreamError("upstream.readFailed", 502, body)
    return [line for line in body.get("data") or [] if gs1.split_anchor(line.get("anchor") or "")]


@app.post("/portal/api/export")
@require_login
def export_records():
    """Every record the portal can edit, one row per link, as XLSX or CSV. The browser sends the
    header labels and reference texts in the user's language."""
    data = request.get_json(silent=True) or {}
    labels = data.get("labels") or {}
    # "only": the records a filtered list shows (anchor|qualifier path), else every record in reach
    only = {str(i) for i in data["only"][:200_000]} if isinstance(data.get("only"), list) else None
    records = []
    for line in summary_with_links():
        entry = describe_entry(line)
        if entry["kind"] == "other" or not allowed(line["anchor"]):
            continue
        if only is not None and f'{line["anchor"]}|{entry.get("path", "")}' not in only:
            continue
        ai, value = gs1.split_anchor(line["anchor"])
        # the spreadsheet writes the qualifiers of the record's GS1 Digital Link, informative ones included
        # the item's page as a row of type gs1:defaultLink (read back as the option); copies of the default targets
        # left out: they follow the default column (ADR 0011, amendment)
        shown, landing, own_default = gs1.record_view(line.get("links") or [], line.get("defaultLinktype"))
        page = [l for l in line.get("links") or [] if gs1.is_landing(l)][:1]
        records.append({"key": ai, "value": value,
                        "qualifiers": gs1.join_informative(entry.get("qualifiers", []), entry.get("informative", [])),
                        "description": line.get("itemDescription") or "",
                        "defaultLinkType": own_default, "links": page + shown})
    refused = export_refused(len(records))
    if refused:
        return refused
    rows = sheet.export_rows(records)
    stamp = time.strftime("%Y%m%d-%H%M")
    audit.info("user=%s action=export format=%s records=%d rows=%d", g.user, data.get("format"), len(records), len(rows))
    log_event("export", detail=f'{data.get("format")} records={len(records)}')
    if data.get("format") == "csv":
        body, mime, ext = sheet.write_csv(rows, labels), "text/csv; charset=utf-8", "csv"
    else:
        names = labels.get("linkTypes") or {}
        link_types = [(code, *(names.get(code) or [title, ""])[:2]) for code, _, title in gs1.LINK_TYPES]
        languages = [(code, (labels.get("languages") or {}).get(code, code)) for code in gs1.LANGUAGES]
        key_names = labels.get("keys") or {}
        keys = [(ai, key_names.get(ai, name)) for ai, (name, _) in gs1.PRIMARY_KEYS.items()]
        body = sheet.write_xlsx(rows, labels, link_types, languages, keys)
        mime, ext = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    return Response(body, mimetype=mime, headers={
        "Content-Disposition": f'attachment; filename="resolver-links-{stamp}.{ext}"'})


def _row_of(record: dict, position) -> int:
    """Spreadsheet row of a record's target at a 1-based position (for error messages); first row otherwise."""
    try:
        return record["links"][int(position) - 1]["row"]
    except (KeyError, IndexError, TypeError, ValueError):
        return record["rows"][0]


def _qualifier_set(qualifiers) -> tuple:
    """A record's qualifier set in a form that can be looked up: the (AI, value) pairs in any order, as
    gs1.qualifiers_match() compares them."""
    return tuple(sorted((k, v) for item in qualifiers or [] for k, v in item.items()))


def _same_record(target: dict, doc: dict) -> bool:
    """Whether an imported record equals the one on the resolver (description, default and targets), so the
    preview can show it as unchanged.
    """
    def links(items):
        return sorted((l.get("linktype"), l.get("href"), l.get("title") or "", tuple(sorted(l.get("hreflang") or [])),
                       tuple(sorted(l.get("context") or []))) for l in items)
    return ((target.get("itemDescription") or "") == doc["itemDescription"]
            and target.get("defaultLinktype") == doc["defaultLinktype"]
            and gs1.pairs_from(target.get("informativeQualifiers")) == gs1.pairs_from(doc.get("informativeQualifiers"))
            and links(target.get("links") or []) == links(doc["links"]))


# How many import previews the installation runs at once, every replica together, and how long a preview waits for its
# turn (F-014, ADR 0064): a preview reads up to 5 000 rows in the web process, so a burst of them would take the
# portal's processes from everyone else. Each organisation has one preview at a time; a slot older than
# PREVIEW_HOLD seconds belongs to a process that died.
PREVIEW_SLOTS = 2
PREVIEW_WAIT = 10
PREVIEW_HOLD = 120


def preview_slots() -> int:
    """PORTAL_IMPORT_PREVIEWS, the import previews the installation runs at once; 0 for no limit; PREVIEW_SLOTS when
    empty, absent or not a whole number."""
    try:
        value = int(os.environ.get("PORTAL_IMPORT_PREVIEWS", "").strip() or PREVIEW_SLOTS)
    except ValueError:
        value = -1
    if value < 0:
        log.warning("PORTAL_IMPORT_PREVIEWS is not a whole number; %d previews at once apply", PREVIEW_SLOTS)
        return PREVIEW_SLOTS
    return value


@contextmanager
def preview_turn():
    """Waits for the organisation's turn and one of the installation's slots for an import preview (locks shared by
    every replica, store.lock()); import.busy after PREVIEW_WAIT seconds without one."""
    slots = preview_slots()
    deadline = time.monotonic() + PREVIEW_WAIT
    with ExitStack() as held:
        try:
            held.enter_context(store.lock(f"import-preview:{g.tenant or '-'}", hold_seconds=PREVIEW_HOLD,
                                          wait_seconds=PREVIEW_WAIT))
        except store.LockTimeout:
            raise ValidationError("import.busy") from None
        while slots:
            for slot in range(slots):
                try:
                    held.enter_context(store.lock(f"import-preview-slot:{slot}", hold_seconds=PREVIEW_HOLD,
                                                  wait_seconds=0))
                    break
                except store.LockTimeout:
                    continue
            else:
                if time.monotonic() > deadline:
                    raise ValidationError("import.busy")
                time.sleep(0.1)
                continue
            break
        yield


@app.post("/portal/api/import/preview")
@require_login
@role_required("editor")
def import_preview():
    """Reads a spreadsheet, validates every record with the editor's rules and compares it with the
    resolver. Nothing is written; the valid records are kept for /import/apply as a prepared job (jobs.py). One
    preview at a time per organisation, a few at once in the installation (preview_turn())."""
    data = request.get_json(silent=True) or {}
    try:
        content = base64.b64decode(data.get("content") or "", validate=True)
    except ValueError as exc:
        raise ValidationError("import.unreadable") from exc
    with preview_turn():
        return _import_preview(data, content)


def _import_preview(data: dict, content: bytes):
    """The preview of import_preview(), in its turn."""
    labels = data.get("labels") or {}
    rows = sheet.read_table(data.get("filename") or "", content)
    parsed, errors = sheet.parse_rows(rows, labels.get("aliases") or {}, labels.get("yes") or [], labels.get("no") or [])

    existing: dict[str, list[dict]] = {}
    for line in summary_with_links():
        existing.setdefault(line["anchor"], []).append(line)

    report, plan, file_defaults, to_check, candidates = [], [], {}, [], []
    rows_with_errors = {e["row"] for e in errors}
    for record in parsed:
        item = {"rows": record["rows"], "key": record["key"] or "01", "value": record["value"],
                "qualifiers": [list(p) for p in record["qualifiers"]],
                "description": record["description"], "links": len(record["links"])}
        if rows_with_errors.intersection(record["rows"]):
            item["action"] = "error"
            report.append(item)
            continue
        # A row of type gs1:defaultLink to the record's page is the item's page of an exported record (ADR 0011):
        # read back as the option; one to another address is an explicit default link of its own
        page_rows = [l for l in record["links"] if gs1.is_landing({"linktype": l["linkType"], "href": l["url"]})]
        landing = bool(page_rows)
        record["links"] = [l for l in record["links"] if l not in page_rows]
        defaults = [l for l in record["links"] if l["default"]]
        if len(defaults) > 1:
            errors.append({"row": defaults[1]["row"], "code": "import.defaultMany",
                           "params": {"rows": ", ".join(str(l["row"]) for l in defaults)}})
            item["action"] = "error"
            report.append(item)
            continue
        # Row by row first, so that every wrong row is reported at once (the editor's rules below
        # stop at the first problem of a record).
        row_errors = []
        for q, v in record["qualifiers"]:
            if v.startswith("{") and v.endswith("}"):
                # a template such as {lotnumber}, created by other tools
                row_errors.append({"row": record["rows"][0], "code": "import.lotNotEditable", "params": {"value": v}})
        for link in record["links"]:
            if link["linkType"] not in gs1.LINK_TYPE_CODES and link["linkType"] != gs1.LANDING_TYPE:
                row_errors.append({"row": link["row"], "code": "link.typeRequired", "params": {"value": link["linkType"]}})
            try:
                gs1.normalise_url(link["url"], 0)
            except ValidationError as exc:
                row_errors.append({"row": link["row"], "code": exc.code, "params": {"url": link["url"]}})
            wrong = [tag for tag in link["hreflang"] if not gs1.normalise_language(tag)]
            if wrong:
                row_errors.append({"row": link["row"], "code": "link.languageRequired",
                                   "params": {"value": ", ".join(wrong)}})
        if row_errors:
            errors.extend(row_errors)
            item["action"] = "error"
            report.append(item)
            continue
        ordered = defaults + [l for l in record["links"] if not l["default"]]
        try:
            anchor, pairs, doc = build_document({
                "key": record["key"] or "01", "value": record["value"], "qualifiers": dict(record["qualifiers"]),
                "description": record["description"],
                "defaultLinkType": ordered[0]["linkType"] if ordered else None, "landingPage": landing,
                "links": [{"linkType": l["linkType"], "url": l["url"], "hreflang": l["hreflang"],
                           "title": l["title"]} for l in ordered]})
        except ValidationError as exc:
            params = dict(exc.params)
            row = _row_of({"links": ordered, "rows": record["rows"]}, params.get("position"))
            for name in ("first", "second"):
                if name in params:
                    params[name] = _row_of({"links": ordered, "rows": record["rows"]}, params[name])
            errors.append({"row": row, "code": exc.code, "params": params})
            item["action"] = "error"
            report.append(item)
            continue

        informative = gs1.pairs_from(doc.get("informativeQualifiers"))
        item.update(key=gs1.split_anchor(anchor)[0], value=gs1.split_anchor(anchor)[1],
                    qualifiers=[list(p) for p in pairs], informative=[list(p) for p in informative])
        if not allowed(anchor):
            errors.append({"row": record["rows"][0], "code": "access.prefixRow", "params": {"value": item["value"]}})
            item["action"] = "error"
            report.append(item)
            continue
        candidates.append((item, record, anchor, pairs, doc, informative))

    # Keys with explicit default links (ADR 0011, amendment): stored so, or a record of the file uses its page. Their
    # records each keep their own default target: no shared default to agree on; compared in the form they are stored.
    explicit = {anchor for anchor, lines in existing.items() if lines and lines[0].get("defaultLinktype") == gs1.LANDING_TYPE}
    explicit |= {c[2] for c in candidates if c[4]["defaultLinktype"] == gs1.LANDING_TYPE}
    # The key's records as they will be after the import (the file's records over the stored ones), for the warnings
    # of ADR 0022, section 2.5
    # Each record of a key is looked up by its qualifier set, and each key's records are read once for the warnings
    # (F-014, ADR 0064): a file of 5 000 records of one key took a minute and a half when every record went through
    # every other record of its key.
    after: dict[str, dict[tuple, dict]] = {}
    stored: dict[str, dict[tuple, dict]] = {}
    for anchor, lines in existing.items():
        for line in lines:
            after.setdefault(anchor, {})[_qualifier_set(line.get("qualifiers"))] = line
            stored.setdefault(anchor, {}).setdefault(_qualifier_set(line.get("qualifiers")), line)
    for _, _, anchor, _, doc, _ in candidates:
        lines, key = after.setdefault(anchor, {}), _qualifier_set(doc.get("qualifiers", []))
        lines.pop(key, None)                    # the file's record replaces the stored one, after the others
        lines[key] = doc
    strict_keys, key_records = {}, {}
    for item, record, anchor, pairs, doc, informative in candidates:
        if anchor not in strict_keys:
            strict_keys[anchor] = strict_for(anchor)
            key_records[anchor] = safety.KeyRecords(after.get(anchor, {}).values())
        found = safety.check(pairs, informative, doc["links"], key_records[anchor], strict_keys[anchor])
        if found:
            item["warnings"] = found
        entries = existing.get(anchor, [])
        target = stored.get(anchor, {}).get(_qualifier_set(doc.get("qualifiers", [])))
        # the key's other records: the first ones (the first holds the key's default link) and how many
        others = list(itertools.islice((e for e in entries if e is not target), SHOWN_ENTRIES))
        others_total = len(entries) - (target is not None)
        if anchor in explicit and doc["defaultLinktype"] != gs1.LANDING_TYPE:
            doc["links"] = doc["links"] + gs1.explicit_default_links(doc["links"], doc["defaultLinktype"])
            doc["defaultLinktype"] = gs1.LANDING_TYPE
        first = file_defaults.setdefault(anchor, (doc["defaultLinktype"], record["rows"][0]))
        if anchor in explicit:
            item["action"] = "create" if target is None else "unchanged" if _same_record(target, doc) else "update"
        elif first[0] != doc["defaultLinktype"]:
            errors.append({"row": record["rows"][0], "code": "import.defaultConflict",
                           "params": {"linkType": first[0], "row": first[1]}})
            item["action"] = "error"
        elif others and others[0].get("defaultLinktype") != doc["defaultLinktype"]:
            errors.append({"row": record["rows"][0], "code": "default.sharedMismatch",
                           "params": {"linkType": others[0].get("defaultLinktype"),
                                      "entries": describe_entries(others, others_total)}})
            item["action"] = "error"
        elif target is None:
            item["action"] = "create"
        elif _same_record(target, doc):
            item["action"] = "unchanged"
        else:
            item["action"] = "update"
        if item["action"] == "update" and gs1.pairs_from(target.get("informativeQualifiers")) != informative:
            # a serial number whose batch or variant changes: shown in the preview
            item["informativeBefore"] = [list(p) for p in gs1.pairs_from(target.get("informativeQualifiers"))]
        if item["action"] in ("create", "update"):
            # less qualified records first, so a new key is created with its unqualified record
            plan.append({"anchor": anchor, "pairs": pairs, "doc": doc, "rows": record["rows"]})
            to_check.extend({"row": link["row"], "url": link["url"]} for link in record["links"])
        report.append(item)

    report.sort(key=lambda i: i["rows"][0])
    plan.sort(key=lambda p: (p["anchor"], len(p["pairs"])))
    # Section 2.5.9: keys that would be left with qualified records only. The preview lists them; on applying,
    # the user may create each key's own record with the targets of its first qualified record in the file.
    in_file = {p["anchor"] for p in plan if not p["pairs"]}
    key_records = {}
    for item in plan:
        anchor = item["anchor"]
        if (item["pairs"] and anchor not in in_file and anchor not in key_records and gs1.has_key_level(gs1.split_anchor(anchor)[0])
                and not any(not e.get("qualifiers") for e in existing.get(anchor, []))):
            doc = {k: v for k, v in item["doc"].items() if k not in ("qualifiers", "informativeQualifiers")}
            if any(gs1.is_landing(l) for l in doc["links"]):     # the key's own page, not the qualified record's
                doc["links"] = [l for l in doc["links"] if l["linktype"] != gs1.LANDING_TYPE] + [landing_link(anchor, [])]
            key_records[anchor] = {"anchor": anchor, "pairs": [], "doc": doc, "rows": item["rows"]}
    for item in report:
        anchor = gs1.anchor_for(item["key"], item["value"]) if item.get("action") in ("create", "update") else None
        if anchor in key_records:
            item["noKeyRecord"] = True
    # the account that prepared it: the worker writes only while it is still this account, able to (F-024, ADR 0041)
    token = jobs.create("import", g.user, "prepared", len(plan), plan=_storable_plan(plan),
                        keyRecords=_storable_plan(key_records.values()), results=[],
                        tenant=g.account_tenant, accountCreated=(users.get(g.user) or {}).get("created"),
                        accountUid=(users.get(g.user) or {}).get("uid"))
    counts = {action: sum(1 for i in report if i["action"] == action)
              for action in ("create", "update", "unchanged", "error")}
    errors.sort(key=lambda e: e["row"])
    warned = sum(1 for i in report if i.get("warnings") and i["action"] != "error")
    return jsonify({"token": token, "records": report, "errors": errors, "counts": counts, "warningCount": warned,
                    "links": to_check,
                    "keysWithoutRecord": [{"key": gs1.split_anchor(k["anchor"])[0], "value": gs1.split_anchor(k["anchor"])[1],
                                           "rows": k["rows"], "description": k["doc"]["itemDescription"]}
                                          for k in key_records.values()]})


def _storable_plan(plan) -> list[dict]:
    """An import plan as stored in its job: qualifier pairs as lists (BSON has no tuples)."""
    return [{**item, "pairs": [list(p) for p in item["pairs"]]} for item in plan]


def import_refusal(job: dict, account: dict | None) -> str | None:
    """Why the account of a queued import may no longer write its records (ADR 0041), or None: "removed" (no
    account), "replaced" (an account of the same name made after the preview, or of another organisation: another
    uid, or for accounts made before uids another creation date), "sessions" (the session that applied it was ended
    other than by signing out: a new password, a reset, signing out elsewhere; ADR 0041 §2.4),
    "disabled", "organisation" (its organisation disabled or removed) or "role" (below editor). Jobs prepared
    before the job kept the account's organisation and date are compared on what they have."""
    if account is None:
        return "removed"
    if ("accountUid" in job and account.get("uid") != job["accountUid"]
            or "accountCreated" in job and account.get("created") != job["accountCreated"]
            or "tenant" in job and account.get("tenant") != job["tenant"]):
        return "replaced"
    if account.get("disabled"):
        return "disabled"
    if tenant_blocked(account):
        return "organisation"
    if users.ROLES.index(account.get("role", "reader")) < users.ROLES.index("editor"):
        return "role"
    if sessions.ended(account.get("sessionsEnded"), job.get("session"), job.get("appliedAt")):
        return "sessions"
    return None


def run_import_job(job: dict, reporter: "jobs.Reporter") -> None:
    """Worker: writes the records of a confirmed import one by one with the editor's call sequence, from the
    first one not yet done (a job interrupted by a worker that stopped continues where it was; writing a
    record again is safe: the data entry API ends in the same state). Logs the import when done.

    Before each record the account is read again, as a request would read it (ADR 0041): its role, organisation
    and prefixes as they are now. An account removed, replaced, disabled, of a disabled organisation or no longer an
    editor stops the import (failed, import.accountChanged); the records written before stay.
    """
    user = job["user"]
    plan = job["plan"]
    results = list(job.get("results") or [])[:job.get("done", 0)]

    def logged(**more) -> dict:
        # records held for a second person (ADR 0073 §4.8) counted only when there are some, so the entry stays as it was
        actions = ("created", "updated", "pending", "failed") if any(r["action"] == "pending" for r in results) \
            else ("created", "updated", "failed")
        counts = {a: sum(1 for r in results if r["action"] == a) for a in actions}
        detail = " ".join(f"{k}={v}" for k, v in {**counts, **more}.items())
        audit.info("user=%s action=import %s", user, detail)
        log_event("import", detail=detail, reason=job.get("reason"), signatures=job.get("signatures"))
        return counts

    def refused(reason: str, account: dict | None) -> None:
        counts = {a: sum(1 for r in results if r["action"] == a) for a in ("created", "updated", "failed")}
        detail = " ".join(f"{k}={v}" for k, v in {"reason": reason, **counts, "left": len(plan) - len(results)}.items())
        audit.warning("user=%s action=import-refused %s", user, detail)
        # in the trail of the organisation the import was for, whatever the account is now
        trail = job["tenant"] if "tenant" in job else (account or {}).get("tenant")
        log_event("import-refused", tenant=trail, actor_tenant=trail, user=user, detail=detail)
        reporter.give_up("import.accountChanged")
        if account is not None:                         # the user told by e-mail (ADR 0041 §2.4)
            notify.send(user, "import-stopped", **counts, left=len(plan) - len(results))

    with app.test_request_context():
        g.safety_batch = []                             # safety-critical changes told once, at the end (ADR 0073)
        g.change_reason = job.get("reason")             # the import's reason for change, with each record (ADR 0075)
        g.signatures = job.get("signatures")            # its signature, given once at its last step (ADR 0075 §3.3)
        try:
            for index in range(len(results), len(plan)):
                reporter.check_stop()                       # between records: a stopping worker hands the job back
                # read again before each record: the role, organisation and prefixes a request would see now
                account = users.get(user)
                reason = import_refusal(job, account)
                if reason:
                    refused(reason, account)
                    return
                set_scope(user, account)                    # store_record logs and records who changed it
                item = plan[index]
                pairs = [tuple(p) for p in item["pairs"]]
                ai, value = gs1.split_anchor(item["anchor"])
                result = {"key": ai, "value": value, "qualifiers": [list(p) for p in pairs], "rows": item["rows"],
                          "description": item["doc"]["itemDescription"]}
                try:
                    # checked again here: a prefix may have changed hands, or the user lost it, since the preview
                    if not allowed(item["anchor"]):
                        raise ValidationError("access.prefix")
                    result["action"] = "created" if store_record(item["anchor"], pairs, item["doc"]) else "updated"
                except approvals.Held as held:           # waits for a second person (ADR 0073 §4.8)
                    result.update(action="pending", pending=held.pending["_id"], changes=held.pending["changes"])
                except (ValidationError, UpstreamError, approvals.ApprovalError, signatures.SignatureError) as exc:
                    result.update(action="failed", code=exc.code, params=exc.params)
                results.append(result)
                try:
                    reporter.record(index + 1, result)
                except jobs.Cancelled:
                    if len(results) == len(plan):           # asked to stop as the last record was written: finished
                        continue
                    # stopped by the user after this record: the records written stay; cancelled = those not written
                    logged(cancelled=len(plan) - len(results))
                    raise
            counts = logged()
        finally:
            if g.safety_batch:
                safetylinks.tell_import(g.safety_batch, user)
    reporter.finish()
    notify.send(user, "import-finished", **counts)     # when the user switched "My background jobs" on


@app.post("/portal/api/import/apply")
@require_login
@role_required("editor")
def import_apply():
    """Queues a previewed import (by its token) for the worker; the browser then polls /import/status."""
    data = request.get_json(silent=True) or {}
    reason = reasons.clean(data.get("reason"))          # one for every record of the import (ADR 0075 §2.2)
    token = data.get("token", "")
    job = jobs.get(token, g.user, "import")
    if not job:
        raise ValidationError("import.expired")
    if job["state"] != "prepared":
        raise ValidationError("import.alreadyApplied")
    plan = job["plan"]
    if data.get("createKeyRecords") and job.get("keyRecords"):
        # the keys' own records go first (section 2.5.9: a default link above every qualified record)
        plan = job["keyRecords"] + plan
    # signed once, here, for every record it writes, when an organisation of its records requires a signature (ADR
    # 0075 §3.3): the signature kept on the job (never the password) and written with each record's event
    signed = take_signature(data.get("signature"), importing=True)
    if not signed and import_needs_signature(plan):
        if not signatures.can_sign(g.user):
            raise signatures.SignatureError("signature.unavailable", importing=True)
        raise signatures.SignatureError("change.signatureRequired", importing=True, **signatures.ask(g.user))
    extra = {**({"reason": reason} if reason else {}), **({"signatures": [signed]} if signed else {})}
    # the session that applied it: ended other than by signing out, the import stops (ADR 0041 §2.4)
    sid = session.get(sessions.COOKIE_KEY)
    queued = jobs.queue_prepared(token, g.user, plan=plan, total=len(plan), session=sessions.digest(sid) if sid else None,
                                 appliedAt=store.now(), **extra)
    if not queued:                                      # applied (or expired) by another request meanwhile
        raise ValidationError("import.alreadyApplied" if jobs.get(token, g.user, "import") else "import.expired")
    worker.wake()
    return jsonify({"token": token, "total": queued["total"]}), 202


def import_needs_signature(plan: list[dict]) -> bool:
    """Whether an import is signed at its last step (ADR 0075 §3.3): the organisation of one of its records (the
    operator, for codes no organisation holds) requires an electronic signature. Whether a record changes its
    safety-critical links is known only when it is written: an import into such an organisation is always signed."""
    known = getattr(g, "tenants", None) or tenants.load()
    return any(signatures.required(owner) for owner in {tenants.owner(item["anchor"], known) for item in plan})


@app.get("/portal/api/import/status")
@require_login
@role_required("editor")
def import_status():
    """Progress of an import and, when finished, the result of every record. "stalled" tells a job waiting in
    the queue with no worker running."""
    job = jobs.get(request.args.get("token", ""), g.user, "import")
    if not job or job["state"] == "prepared":
        raise ValidationError("import.expired")
    return jsonify(_import_status(job))


def _import_status(job: dict) -> dict:
    """An import's status with, once it ended (finished or cancelled), the result of every record written."""
    ended = job["state"] in ("finished", "cancelled")
    return {**jobs.status(job), "results": job.get("results", []) if ended else []}


@app.post("/portal/api/import/cancel")
@require_login
@role_required("editor")
def import_cancel():
    """Stops an applied import of the user: at once while it waits in the queue, after the record in hand while it
    runs (the records written stay). Answers its status, as /import/status does."""
    token = (request.get_json(silent=True) or {}).get("token", "")
    job = jobs.cancel(token, g.user, "import") if isinstance(token, str) and token else None
    if not job or job["state"] == "prepared":
        raise ValidationError("import.expired")
    return jsonify(_import_status(job))


# --------------------------------------------------------------------------- link checker
def _full_check_setting(tenant: str | None) -> str:
    """The setting that keeps the last "check every record" of a scope: one per tenant, one for the operator."""
    return f"lastFullCheck:{tenant}" if tenant else "lastFullCheck"


def _last_full_check(tenant: str | None) -> dict:
    """Result of the latest "check every record" of a scope, shown in the record list."""
    value = store.get_setting(_full_check_setting(tenant)) or {}
    # stored as pairs: record keys contain "/" and "." and are not used as field names
    return {**value, "records": dict(value.get("records") or [])} if value else {}


def _save_last_full_check(tenant: str | None, value: dict) -> None:
    """Keeps the result of a "check every record" of a scope for every replica."""
    store.set_setting(_full_check_setting(tenant), {**value, "records": [[k, v] for k, v in value["records"].items()]})


MAX_CHECK_URLS = 5000
LINK_START_WAIT = 5            # seconds a start waits for another start of the organisation (ADR 0060 §5)
LINK_START_HOLD = 30           # a start's lock older than this belongs to a process that died


@app.post("/portal/api/links/check")
@require_login
@role_required("editor")
def check_links():
    """Checks the few targets of one record (editor); answers when all are done."""
    urls = [u for u in (request.get_json(silent=True) or {}).get("urls") or [] if isinstance(u, str)][:MAX_LINKS]
    _reserve_link_checks(len(set(urls)))
    results = linkcheck.check_many(urls)
    return jsonify({"results": [results[u] for u in dict.fromkeys(urls) if u in results]})


def _reserve_link_checks(count: int) -> None:
    """Counts the addresses of a check against the organisation's day (ADR 0060); ValidationError linkcheck.budget
    {max, left} when they do not fit."""
    try:
        linkcheck.reserve(g.tenant, count)
    except linkcheck.OverBudget as exc:
        audit.info("user=%s action=linkcheck-refused reason=budget urls=%d left=%d", g.user, count, exc.left)
        raise ValidationError("linkcheck.budget", max=exc.limit, left=exc.left) from None


def run_link_job(job: dict, reporter: "jobs.Reporter") -> None:
    """Worker: checks every address of a link check once and maps problems back to records (scope "all")
    or to the addresses sent (editor and import preview). An interrupted check starts again from the first
    address; the checker's cache (CACHE_SECONDS) answers the ones already checked. A check its user stops (at the
    next progress write, within a second) ends with no result: the addresses not started yet are not requested.
    """
    urls = {item["url"]: item["records"] for item in job["urls"]}
    last = [0.0]

    def progress(done, total):
        reporter.check_stop()
        now = time.monotonic()
        if done == total or now - last[0] >= 1:          # at most one write a second
            try:
                reporter.progress(done, total)
            except jobs.Cancelled:
                if done < total:                            # asked to stop as the last address was checked: finished
                    raise
            last[0] = now

    results = linkcheck.check_many(list(urls), progress)
    problems = {u: r for u, r in results.items() if not r["ok"]}
    fields = {"problems": list(problems.values())}
    if job["scope"] == "all":
        by_record = {}
        for url, result in problems.items():
            for key in urls[url]:
                by_record.setdefault(key, []).append(result)
        # record keys contain "/" and ".", so they are values, not field names
        fields["records"] = [{"record": key, "problems": found} for key, found in by_record.items()]
        _save_last_full_check(job.get("tenant"), {"checkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                               "records": by_record, "urls": len(results), "user": job["user"]})
        audit.info("user=%s action=linkcheck urls=%d problems=%d", job["user"], len(results), len(problems))
    reporter.finish(**fields)
    if job["scope"] == "all":                         # only the check of every record, which can take long
        notify.send(job["user"], "linkcheck-finished", urls=len(results), problems=len(problems))


@app.post("/portal/api/links/jobs")
@require_login
@role_required("editor")
def start_link_job():
    """Queues a check of many targets for the worker: every record's ("scope": "all") or a list of URLs
    (spreadsheet import preview). Poll /links/jobs/<token>."""
    data = request.get_json(silent=True) or {}
    if data.get("scope") == "all":
        urls: dict[str, list[str]] = {}
        for line in summary_with_links():
            entry = describe_entry(line)
            if entry["kind"] == "other" or not allowed(line["anchor"]):
                continue
            key = f'{line["anchor"]}|{entry.get("path", "")}'
            for link in line.get("links") or []:
                if link.get("linktype") != gs1.LANDING_TYPE:  # the item's page and copies of targets (ADR 0011)
                    urls.setdefault(link.get("href"), []).append(key)
        scope = "all"
    else:
        urls = {u: [] for u in data.get("urls") or [] if isinstance(u, str) and u}
        scope = "list"
    if len(urls) > MAX_CHECK_URLS:
        raise ValidationError("linkcheck.tooMany", max=MAX_CHECK_URLS)
    # One check at a time per organisation (ADR 0029): the test and the job's creation under one lock shared by every
    # replica, so that two starts at once cannot both pass it (ADR 0060 §5); a lock still taken after
    # LINK_START_WAIT seconds is another start of the organisation under way
    try:
        with store.lock(f"linkcheck-start:{g.tenant or '-'}", hold_seconds=LINK_START_HOLD, wait_seconds=LINK_START_WAIT):
            if jobs.active("linkcheck", tenant=g.tenant):
                raise ValidationError("linkcheck.busy")
            _reserve_link_checks(len(urls))
            # addresses contain "." and are values, not field names
            token = jobs.create("linkcheck", g.user, "queued", len(urls), scope=scope, tenant=g.tenant,
                                urls=[{"url": url, "records": keys} for url, keys in urls.items()])
    except store.LockTimeout:
        raise ValidationError("linkcheck.busy") from None
    worker.wake()
    return jsonify({"token": token, "total": len(urls)}), 202


@app.get("/portal/api/links/jobs/<token>")
@require_login
@role_required("editor")
def link_job_status(token):
    """Progress of a link check and, when finished, its problems."""
    job = jobs.get(token, g.user, "linkcheck")
    if not job:
        raise ValidationError("linkcheck.expired")
    return jsonify(_link_job_status(job))


@app.post("/portal/api/links/jobs/<token>/cancel")
@require_login
@role_required("editor")
def link_job_cancel(token):
    """Stops a link check of the user (its result is dropped; the last check of every record stays the one shown).
    Answers its status, as GET /links/jobs/<token> does."""
    job = jobs.cancel(token, g.user, "linkcheck")
    if not job:
        raise ValidationError("linkcheck.expired")
    return jsonify(_link_job_status(job))


def _link_job_status(job: dict) -> dict:
    """Progress of a link check and, when finished, its problems."""
    out = jobs.status(job)
    if job["state"] == "finished":
        out["problems"] = job.get("problems", [])
        if job["scope"] == "all":
            out.update(_last_full_check(job.get("tenant")))
            out["records"] = {item["record"]: item["problems"] for item in job.get("records") or []}
    return out


@app.get("/portal/api/links/last")
@require_login
def last_link_check():
    """Result of the last check of every record, limited to the records the user may see."""
    last = _last_full_check(g.tenant)
    if not last:
        return jsonify({})
    records = {k: v for k, v in last.get("records", {}).items() if allowed(k.split("|")[0])}
    return jsonify({**last, "records": records})


# --------------------------------------------------------------------------- governance
def temporary_password() -> str:
    """16 characters, easy to type from a message: no look-alike characters."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(16))


def tenant_name(tenant_id: str | None) -> str:
    """The name of a tenant of this request ("" for the operator, the id for a tenant removed since)."""
    if not tenant_id:
        return ""
    return next((t["name"] for t in getattr(g, "tenants", None) or [] if t["id"] == tenant_id), tenant_id)


def managed_account(username: str) -> dict:
    """The account an administrator acts upon: any account for a server administrator, the accounts of his own
    tenant for a tenant administrator (any other answers "unknown user", so that names do not leak)."""
    account = users.get(username)
    if not account or (not g.server_admin and account.get("tenant") != g.account_tenant):
        raise users.UserError("users.unknown", user=username)
    return account


@app.get("/portal/api/users")
@require_login
@admin_required
def list_users():
    """The users an administrator manages, without password hashes: every user for a server administrator (with
    the tenants, for the organisation column and selector), the tenant's users for a tenant administrator."""
    accounts = sorted(users.load().items())
    if not g.server_admin:
        accounts = [(n, a) for n, a in accounts if a.get("tenant") == g.account_tenant]
    settings = {t["id"]: secondfactor.required_setting(t["id"])["required"] for t in g.tenants}
    settings[None] = secondfactor.required_setting(None)["required"]
    return jsonify({"users": [{**users.public(name, account), "tenantName": tenant_name(account.get("tenant")),
                               "secondFactorRequired": secondfactor.required(account, settings)}
                              for name, account in accounts],
                    "roles": list(users.ROLES),
                    "tenants": [{"id": t["id"], "name": t["name"], "prefixes": t["prefixes"]} for t in g.tenants]
                               if g.server_admin else []})


class NameLimit(Exception):
    """Too many user names already taken were tried (name_refusals_counted()): 429 users.nameLimit, or
    users.nameLimitDay with the hours until the oldest refusal of the day leaves the window."""

    def __init__(self, hours: int = 0):
        super().__init__(hours)
        self.hours = hours


@app.errorhandler(NameLimit)
def name_limit(exc):
    if exc.hours:
        return message("users.nameLimitDay", 429, params={"hours": exc.hours})
    return message("users.nameLimit", 429, params={"minutes": LOCKOUT_SECONDS // 60})


def name_refusals_today(admin: str) -> int:
    """Hours until an organisation's administrator may try a name again when he has met NAME_REFUSALS_DAY refusals
    for names held by other organisations in NAME_REFUSALS_DAY_SECONDS (counted from the operator's audit trail,
    user-create-refused, which is kept longer than a day); 0 below the limit (ADR 0036 §2.5)."""
    since = store.now() - timedelta(seconds=NAME_REFUSALS_DAY_SECONDS)
    found = journal.refusals_since(admin, "user-create-refused", since, NAME_REFUSALS_DAY)
    if len(found) < NAME_REFUSALS_DAY:
        return 0
    left = NAME_REFUSALS_DAY_SECONDS - (store.now() - found[-1]).total_seconds()
    return max(1, math.ceil(left / 3600))


@contextmanager
def name_refusals_counted(username: str):
    """Around the creation of a user by an organisation's administrator (finding F-019, ADR 0036): user names are the
    installation's sign-in names, so "already exists" may name an account of another organisation. Such refusals are
    counted per administrator: after NAME_REFUSALS in LOCKOUT_SECONDS no user is created (users.nameLimit, 429) until
    the oldest leaves the window, so that names cannot be tried in bulk; a refusal for a name held outside the
    administrator's organisation goes into the operator's audit trail, and after NAME_REFUSALS_DAY of those in a day
    no user is created either (users.nameLimitDay), so that names cannot be tried slowly. Server administrators see
    every user."""
    if g.server_admin:
        yield
        return
    key = f"name-taken:{g.user}"
    if throttle.over(key, NAME_REFUSALS):
        audit.info("user=%s action=user-create-refused target=%s reason=limit", g.user, username)
        raise NameLimit()
    hours = name_refusals_today(g.user)
    if hours:
        audit.info("user=%s action=user-create-refused target=%s reason=day-limit", g.user, username)
        raise NameLimit(hours)
    try:
        yield
    except users.UserError as exc:
        if exc.code == "users.exists":
            throttle.fail(key)
            held = users.get(username)
            if held and held.get("tenant") != g.account_tenant:
                audit.info("user=%s action=user-create-refused target=%s reason=elsewhere", g.user, username)
                log_event("user-create-refused", tenant=None,
                          detail=f"{username} held by another organisation; tried from {tenant_name(g.account_tenant)}")
        raise


@app.post("/portal/api/users")
@require_login
@admin_required
def create_user():
    """Creates a user (administrators): with mail on, an address and "invite", the user gets an invitation by
    e-mail and chooses his own password; otherwise a temporary password, shown once in the answer. A server
    administrator chooses the tenant (none: the operator); a tenant administrator creates users of his tenant."""
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", "")).strip()
    tenant = (str(data.get("tenant") or "").strip() or None) if g.server_admin else g.account_tenant
    role, prefixes = str(data.get("role", "")), data.get("prefixes") or []
    detail = f'{username} role={data.get("role")} prefixes={",".join(prefixes)}'
    language = data.get("language") or (users.get(g.user) or {}).get("language")   # the inviter's, until the user signs in
    invite = bool(data.get("invite") and mail.enabled() and str(data.get("email") or "").strip())
    password = None if invite else temporary_password()
    with name_refusals_counted(username):
        users.create(username, password, role, prefixes, tenant=tenant, email=data.get("email"), language=language)
    if invite:
        if send_link(username, "invite", "invite", language=language):
            audit.info("user=%s action=user-create target=%s role=%s tenant=%s invited", g.user, username, role,
                       tenant or "-")
            log_event("user-create", tenant=tenant, detail=detail + " invited")
            return message("users.invited", 201, params={"user": username})
        password = temporary_password()                 # the invitation could not be queued: as before
        users.set_password(username, password, must_change=True)
    audit.info("user=%s action=user-create target=%s role=%s tenant=%s", g.user, username, data.get("role"), tenant or "-")
    log_event("user-create", tenant=tenant, detail=detail)
    return message("users.created", 201, params={"user": username}, password=password)


@app.put("/portal/api/users/<username>")
@require_login
@admin_required
def update_user(username):
    """Changes the role, prefixes, e-mail or status of a user; administrators cannot disable or demote themselves."""
    data = request.get_json(silent=True) or {}
    target = managed_account(username)
    if username == g.user and (data.get("disabled") or data.get("role") not in (None, "admin")):
        raise users.UserError("users.notSelf")          # an administrator cannot lock himself out
    account = users.update(username, role=data.get("role"), prefixes=data.get("prefixes"),
                           disabled=data.get("disabled"), email=data.get("email"),
                           sso_forget=bool(data.get("ssoForget")))
    audit.info("user=%s action=user-update target=%s", g.user, username)
    log_event("user-update", tenant=target.get("tenant"),
              detail=f'{username} role={account["role"]} disabled={account["disabled"]} '
                     f'prefixes={",".join(account["prefixes"])}'
                     + (" email-changed" if account["email"] != target.get("email") else "")
                     + (" sso-forgotten" if target.get("sso") and not account.get("sso") else ""))
    if account["email"] != target.get("email"):        # security: to the old address and to the new one
        when = notify.now_text()
        if target.get("email"):
            notify.send(username, "email-changed-old", to=target["email"], when=when)
        if account["email"]:
            notify.send(username, "email-changed-new", when=when)
    return message("users.updated", 200, params={"user": username})


@app.post("/portal/api/users/<username>/reset")
@require_login
@admin_required
def reset_user(username):
    """Resets a user's password (administrators). With mail on and an address: the password stops working at once
    (every session ends) and a link to choose a new one goes by e-mail (an invited user gets a new invitation).
    Otherwise a new temporary password, shown once, and the user's sessions end."""
    target = managed_account(username)
    if mail.enabled() and target.get("email") and notify.reachable(target) and username != g.user:
        invited = bool(target.get("invited"))
        if not invited:
            users.clear_password(username)
        if send_link(username, "invite" if invited else "reset", "invite" if invited else "password-reset-admin",
                     language=target.get("language")):
            audit.info("user=%s action=user-reset target=%s by=link", g.user, username)
            log_event("user-reset", tenant=target.get("tenant"), detail=f"{username} link")
            return message("users.resetSent", 200, params={"user": username})
    password = temporary_password()
    users.set_password(username, password, must_change=True)
    audit.info("user=%s action=user-reset target=%s", g.user, username)
    log_event("user-reset", tenant=target.get("tenant"), detail=username)
    return message("users.reset", 200, params={"user": username}, password=password)


@app.delete("/portal/api/users/<username>")
@require_login
@admin_required
def remove_user(username):
    """Removes a user; the user's changes stay in the journal (administrators)."""
    if username == g.user:
        raise users.UserError("users.notSelf")
    target = managed_account(username)
    users.remove(username)
    tokens.purge(username)                              # his links stop working; queued messages are skipped
    audit.info("user=%s action=user-remove target=%s", g.user, username)
    log_event("user-remove", tenant=target.get("tenant"), detail=username)
    return message("users.removed", 200, params={"user": username})


# --------------------------------------------------------------------------- API keys (administrators)
def scope_label(tenant_id: str | None, language: str | None = None) -> str:
    """How a message names the scope of a key: the organisation's name, or the operator's records."""
    if tenant_id:
        return tenant_name(tenant_id) or tenant_id
    return "os cadastros do operador" if (language or "").startswith("pt") else "the operator's records"


@app.get("/portal/api/keys")
@require_login
@admin_required
def list_api_keys():
    """The API keys of the administrator's own scope (his organisation, or the operator's for a server
    administrator, also during support access), newest first, without their hashes."""
    return jsonify({"keys": [apikeys.public(d) for d in apikeys.load(g.account_tenant)],
                    "scopes": list(apikeys.SCOPES), "maxDays": apikeys.max_days(),
                    "defaultDays": apikeys.DEFAULT_DAYS, "ratePerMinute": apikeys.rate_per_minute()})


@app.post("/portal/api/keys")
@require_login
@admin_required
def create_api_key():
    """Creates an API key for the administrator's own scope; the full key is in the answer, once
    (Documentation/adr/0005-tenant-api.md)."""
    data = request.get_json(silent=True) or {}
    key, doc = apikeys.create(data.get("name"), data.get("scopes"), data.get("days"), data.get("prefixes"),
                              g.account_tenant, g.user, data.get("addresses"))
    audit.info("user=%s action=api-key-create key=%s tenant=%s", g.user, doc["_id"], g.account_tenant or "-")
    log_event("api-key-create", tenant=g.account_tenant,
              detail=f'{doc["_id"]} {doc["name"]} scopes={",".join(doc["scopes"])} prefixes={",".join(doc["prefixes"])} '
                     f'expires={store.iso(doc["expiresAt"])[:10]} addresses={len(doc.get("addresses") or [])}')
    language = (users.get(g.user) or {}).get("language")
    notify.send(g.user, "api-key-created", name=doc["name"], id=doc["_id"], scope=scope_label(g.account_tenant, language),
                scopes=", ".join(doc["scopes"]), when=notify.now_text(),
                expires=store.iso(doc["expiresAt"]).replace("T", " ")[:16])
    return message("apikeys.created", 201, params={"name": doc["name"]}, key=key, item=apikeys.public(doc))


@app.put("/portal/api/keys/<key_id>/addresses")
@require_login
@admin_required
def set_api_key_addresses(key_id):
    """{"addresses": [...]}: the addresses an active key of the administrator's own scope may be used from (ADR 0076
    §3; empty: any); journalled with the counts before and after."""
    data = request.get_json(silent=True) or {}
    doc, before = apikeys.set_addresses(key_id, g.account_tenant, data.get("addresses"), g.user)
    detail = f'{doc["_id"]} {doc["name"]} addresses={len(before)}->{len(doc["addresses"])}'
    audit.info("user=%s action=apikey-addresses %s", g.user, detail)
    log_event("apikey-addresses", tenant=g.account_tenant, detail=detail)
    return message("apikeys.addressesSaved", 200, params={"name": doc["name"]}, item=apikeys.public(doc))


@app.delete("/portal/api/keys/<key_id>")
@require_login
@admin_required
def revoke_api_key(key_id):
    """Revokes an API key of the administrator's own scope; it stops working at once."""
    doc = apikeys.revoke(key_id, g.account_tenant, g.user)
    audit.info("user=%s action=api-key-revoke key=%s", g.user, doc["_id"])
    log_event("api-key-revoke", tenant=g.account_tenant, detail=f'{doc["_id"]} {doc["name"]}')
    return message("apikeys.revoked", 200, params={"name": doc["name"]})


def notify_expiring_keys() -> int:
    """Housekeeping of the worker (hourly): tells each creator of a key that expires within a week, once."""
    told = 0
    for doc in apikeys.expiring():
        creator = users.get(doc.get("createdBy") or "")
        if not creator:
            continue
        with app.test_request_context():
            g.tenants = tenants.load()
            sent = notify.send(doc["createdBy"], "api-key-expiring", name=doc["name"], id=doc["_id"],
                               scope=scope_label(doc.get("tenant"), creator.get("language")),
                               expires=store.iso(doc["expiresAt"]).replace("T", " ")[:16])
        told += int(sent)
    return told


def recheck_domains() -> int:
    """Housekeeping of the worker (hourly; each record looked at once a day): the TXT records of the QR codes' verified
    domains and of single sign-on's DNS proofs (ADR 0035). One missing for domains.LAPSE has lapsed: journalled in its
    scope's trail and told to that scope's administrators (server administrators for the operator's). Returns how
    many lapsed."""
    now = store.now()
    lapsed = [(d.get("tenant"), d["_id"], d.get("seenAt") or d.get("verifiedAt"), "")
              for d in domains.recheck_all(now)]
    lapsed += [(p["tenant"], p["domain"], p["seen"], "sso " if p["how"] == "dns" else "sso-approval ")
               for p in sso.recheck_proofs(now)]
    for tenant, name, seen, kind in lapsed:
        seen_text = (store.iso(seen) or "-").replace("T", " ")[:16]
        with app.test_request_context():
            g.tenants = tenants.load()
            if kind == "sso-approval ":         # an approval or a proof of the upgrade, given too long ago (§2.7)
                log_event("domain-lapsed", tenant=tenant, actor_tenant=tenant, user="-",
                          detail=f"sso {name} approval of {seen_text} lapsed after {domains.APPROVAL.days} days")
                for user in monitor.recipients(tenant):
                    notify.send(user, "alert-approval-lapsed", domain=name, record=f"{domains.TXT_NAME}.{name}",
                                days=domains.APPROVAL.days, at=seen_text + " UTC")
                continue
            log_event("domain-lapsed", tenant=tenant, actor_tenant=tenant, user="-",
                      detail=f"{kind}{name} record missing since {seen_text}")
            for user in monitor.recipients(tenant):
                notify.send(user, "alert-domain-lapsed", domain=name, record=f"{domains.TXT_NAME}.{name}",
                            days=domains.LAPSE.days, seen=seen_text + " UTC")
    return len(lapsed)


def retire_refused_stems() -> int:
    """Housekeeping of the worker (hourly): a domain's stem saved before the rule refused it (ADR 0045 §2.7, F-027's
    residual (3)) is removed, journalled in its scope's trail (domain-update, by "-") and logged; labels made from
    then on carry the domain alone. Returns how many were removed."""
    retired = domains.retire_refused_stems()
    for item in retired:
        log.warning("Domains: the stem %s of %s was removed: the installation's proxy gives that path to something "
                    "other than the resolver, so codes printed under it never resolved; new labels carry the domain "
                    "alone (Documentation/adr/0045-organisation-domains-resolver-only.md).", item["stem"], item["name"])
        with app.test_request_context():
            g.tenants = tenants.load()
            log_event("domain-update", tenant=item["tenant"], actor_tenant=item["tenant"], user="-",
                      detail=f'{item["name"]} stem={item["stem"]} removed: refused since ADR 0045, its codes never '
                             f'reached the resolver')
    return len(retired)


# --------------------------------------------------------------------------- tenants (server administrators)
def lacking_safety(tenant_id: str | None) -> dict | None:
    """The batch and serial records of an organisation (None: the operator's keys) that lack a safety-critical link
    type a less specific record of their key holds (ADR 0022, section 2.5): {"count", "records": the first ten}; None
    when the resolver cannot be read."""
    try:
        lines = summary_with_links()
    except UpstreamError:
        return None
    found = safety.lacking([line for line in lines if tenants.owner(line["anchor"], g.tenants) == tenant_id])
    return {"count": len(found), "records": found[:10]}


def record_owners() -> dict | None:
    """How many records each tenant holds ({tenant id or None: count}), from the resolver's summary; None when
    the resolver cannot be read (the tenants screen still works)."""
    try:
        status, body = resolver("GET", "/summary")
    except UpstreamError:
        return None
    if status == 404:
        return {}
    if status != 200 or not isinstance(body, dict):
        return None
    counts: dict = {}
    for line in body.get("data") or []:
        anchor = line.get("anchor") or ""
        if gs1.split_anchor(anchor):
            owner = tenants.owner(anchor, g.tenants)
            counts[owner] = counts.get(owner, 0) + 1
    return counts


@app.get("/portal/api/tenants")
@require_login
@server_admin_required
def list_tenants():
    """Every tenant with its number of users and records, and the records no tenant holds (the operator's)."""
    members: dict = {}
    for account in users.load().values():
        if account.get("tenant"):
            members[account["tenant"]] = members.get(account["tenant"], 0) + 1
    owners = record_owners()
    return jsonify({"tenants": [{**t, "users": members.get(t["id"], 0), "prefixChecks": prefix_checks(t["prefixes"]),
                                 "records": None if owners is None else owners.get(t["id"], 0)} for t in g.tenants],
                    "operatorRecords": None if owners is None else owners.get(None, 0),
                    "exportMaximum": exportlimits.maximum(), "gcpTable": gcp_summary(), "support": g.support,
                    # the installation's requirement of a list for safety-critical links (ADR 0074 §2.2)
                    "targetsRequired": {**targets.required_setting(), **targets.without_list(g.tenants)}})


@app.post("/portal/api/tenants")
@require_login
@server_admin_required
def create_tenant():
    """Creates a tenant with its GS1 Company Prefixes (server administrators)."""
    data = request.get_json(silent=True) or {}
    tenant = tenants.create(data.get("name"), data.get("prefixes") or [], g.user)
    audit.info("user=%s action=tenant-create tenant=%s prefixes=%s", g.user, tenant["id"], ",".join(tenant["prefixes"]))
    log_event("tenant-create", tenant=tenant["id"], detail=f'{tenant["name"]} prefixes={",".join(tenant["prefixes"])}')
    tell_covered(tenant, [])
    return message("tenants.created", 201, params={"name": tenant["name"]}, tenant=tenant)


@app.put("/portal/api/tenants/<tenant_id>")
@require_login
@server_admin_required
def update_tenant(tenant_id):
    """Renames a tenant, changes its prefixes, disables or enables it (server administrators)."""
    data = request.get_json(silent=True) or {}
    before, after = tenants.update(tenant_id, name=data.get("name"), prefixes=data.get("prefixes"),
                                   disabled=data.get("disabled"))
    changes = [f"{field}={','.join(after[field]) if field == 'prefixes' else after[field]}"
               for field in ("name", "prefixes", "disabled") if before[field] != after[field]]
    audit.info("user=%s action=tenant-update tenant=%s %s", g.user, tenant_id, " ".join(changes))
    log_event("tenant-update", tenant=tenant_id, detail=" ".join(changes) or None)
    if before["prefixes"] != after["prefixes"]:
        tell_covered(after, before["prefixes"])
    return message("tenants.updated", 200, params={"name": after["name"]})


@app.delete("/portal/api/tenants/<tenant_id>")
@require_login
@server_admin_required
def remove_tenant(tenant_id):
    """Removes a tenant without users; its prefixes and records go back to the operator (server administrators)."""
    tenant = tenants.remove(tenant_id)
    if session.get("support") == tenant_id:
        session.pop("support", None)
    audit.info("user=%s action=tenant-remove tenant=%s", g.user, tenant_id)
    log_event("tenant-remove", tenant=tenant_id, detail=f'{tenant["name"]} prefixes={",".join(tenant["prefixes"])}')
    return message("tenants.removed", 200, params={"name": tenant["name"]})


@app.get("/portal/api/organisation")
@require_login
@admin_required
def organisation_page():
    """An organisation's settings in one place (Documentation/adr/0013-administration-and-navigation.md): its prefixes,
    users, domains, item page brands, single sign-on, API keys and alerts. An organisation's administrators get their
    own; a server administrator any (?id=<tenant id>, or "operator" for the installation's own), in support access the
    one in support."""
    if not g.server_admin:
        chosen = g.account_tenant
    elif g.support:
        chosen = g.support
    else:
        chosen = str(request.args.get("id") or "operator").strip()
        if chosen == "operator":
            chosen = None
        elif not any(t["id"] == chosen for t in g.tenants):
            return message("tenants.unknown", 404)
    tenant = next((t for t in g.tenants if t["id"] == chosen), None)
    accounts = [users.public(name, a) for name, a in sorted(users.load().items()) if a.get("tenant") == chosen]
    try:
        records = record_owners()
    except UpstreamError:
        records = None
    return jsonify({
        "id": chosen or "operator", "name": tenant["name"] if tenant else "", "operator": tenant is None,
        "prefixes": tenant["prefixes"] if tenant else [], "disabled": bool(tenant and tenant["disabled"]),
        "records": None if records is None else records.get(chosen, 0),
        "users": accounts,
        "domains": [domains.public(d, host=host) for d, host in domains.with_hosts(domains.load(chosen))],
        "brands": [branding.public(d) for d in branding.load(chosen)],
        "sso": [sso.public(d) for d in sso.load(sso.scope_id(chosen))],
        "apikeys": [apikeys.public(d) for d in apikeys.load(chosen)],
        "alerts": monitor.history(chosen, False, limit=20) if chosen else monitor.history(None, True, "-", limit=20),
        "exports": {**exportlimits.describe(tenant), "editable": not g.support},
        "resolution": {**resolution.strict(chosen), "editable": not g.support, "lacking": lacking_safety(chosen)},
        "safetyChecks": {**safetylinks.view(chosen), "editable": not g.support},
        "recallWalkups": recallwalk.view(chosen, g.tenants),
        "targets": {**targets.hosts(chosen), "editable": not g.support, "required": targets.required()},
        "secondFactor": {**secondfactor.required_setting(chosen), "editable": not g.support,
                         "missing": secondfactor.missing(chosen)},
        "approval": {**approvals.view(chosen), "editable": not g.support},
        "reason": {**reasons.setting(chosen), "editable": not g.support},
        "signature": {**signatures.setting(chosen), "editable": not g.support},
        "prefixChecks": prefix_checks(tenant["prefixes"] if tenant else []),
        "gcpTable": gcp_summary(),
        "canEditPrefixes": bool(g.server_admin and not g.support and tenant),
        "readOnly": bool(g.support),
    })


@app.errorhandler(exportlimits.LimitError)
def on_limit_error(err):
    """An export limit refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.put("/portal/api/exports/limits")
@require_login
@admin_required
def set_export_limits():
    """{"tenant": id or "operator", "limits": {"reader"|"editor"|"api": n or null}}: the most rows one export of each
    role may hold (backlog item 9.8), never above the installation's maximum. An organisation's administrators set their
    own; a server administrator any, and the operator's, outside support access."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("exports.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant = next((t for t in g.tenants if t["id"] == chosen), None)
    kept = exportlimits.set_limits(tenant["id"] if tenant else None, data.get("limits"))
    detail = " ".join(f"{role}={kept.get(role, '-')}" for role in exportlimits.ROLES)
    audit.info("user=%s action=export-limits tenant=%s %s", g.user, tenant["id"] if tenant else "-", detail)
    log_event("export-limits", tenant=tenant["id"] if tenant else None, detail=detail)
    return message("exports.saved", 200, exports=exportlimits.describe(tenants.get(tenant["id"]) if tenant else None))


@app.put("/portal/api/exports/maximum")
@require_login
@server_admin_required
def set_export_maximum():
    """{"maximum": n or null}: the most rows one export may hold in any organisation (server administrators, outside
    support access); null lifts it."""
    if g.support:
        return message("exports.readOnly", 403)
    data = request.get_json(silent=True) or {}
    n = exportlimits.set_maximum(data.get("maximum"))
    audit.info("user=%s action=export-maximum maximum=%s", g.user, "-" if n is None else n)
    log_event("export-maximum", tenant=None, detail=f"maximum={'-' if n is None else n}")
    return message("exports.maximumSaved" if n is not None else "exports.maximumCleared", 200,
                   params={"max": n} if n is not None else {}, maximum=n)


@app.errorhandler(resolution.ResolutionError)
def on_resolution_error(err):
    """A strict mode setting refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.put("/portal/api/resolution/strict")
@require_login
@admin_required
def set_resolution_strict():
    """{"tenant": id or "operator", "enabled": bool}: the strict mode for safety-critical link types
    (Documentation/adr/0022-answering-level.md, section 2.4). An organisation's administrators set their own; a server
    administrator any, and the operator's scope, outside support access. Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("resolution.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    kept, changed = resolution.set_strict(tenant_id, data.get("enabled"), g.user)
    if changed:
        detail = f"strict={'on' if kept['strict'] else 'off'}"
        audit.info("user=%s action=resolution-strict tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("resolution-strict", tenant=tenant_id, detail=detail)
    return message("resolution.strictOn" if kept["strict"] else "resolution.strictOff", 200, resolution=kept)


@app.errorhandler(safetylinks.SafetyError)
def on_safety_error(err):
    """A setting of the safety-critical links refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.put("/portal/api/safety/checks")
@require_login
@admin_required
def set_safety_checks():
    """{"tenant": id or "operator", "frequency": "daily" | "weekly" | "off"}: how often the organisation's safety-critical
    links are checked by the portal itself (Documentation/adr/0073-safety-critical-links.md, section 3). An
    organisation's administrators set their own; a server administrator any, and the operator's scope, outside support
    access. Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("safety.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    kept, changed = safetylinks.set_frequency(tenant_id, data.get("frequency"), g.user)
    if changed:
        detail = f"frequency={kept['frequency']}"
        audit.info("user=%s action=safety-checks tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("safety-checks", tenant=tenant_id, detail=detail)
    return message("safety.checksSaved", 200, safetyChecks={**safetylinks.view(tenant_id), "editable": True})


# --------------------------------------------------------------------------- approval by a second person (ADR 0073 §4)
@app.errorhandler(approvals.ApprovalError)
def on_approval_error(err):
    """A request about approvals refused (or a write refused while its record waits for one): its status and code."""
    return message(err.code, err.status, params=err.params)


@app.errorhandler(approvals.Held)
def on_held(err):
    """A write kept as a pending change: 202 approval.pending with its id, its expiry and where the tenant API reads
    its state."""
    pending = err.pending
    return message("approval.pending", 202, pending=pending["_id"], expiresAt=store.iso(pending["expiresAt"]),
                   url=f"/portal/api/v1/pending/{pending['_id']}", changes=pending["changes"],
                   params={"expires": store.iso(pending["expiresAt"]), "count": len(pending["changes"])})


@app.put("/portal/api/approval/required")
@require_login
@admin_required
def set_approval_required():
    """{"tenant": id or "operator", "enabled": bool}: whether changes of the organisation's safety-critical links wait
    for a second person (ADR 0073 §4.1). An organisation's administrators set their own; a server administrator any,
    and the operator's scope, outside support access. 422 approval.tooFew while fewer than two editors or
    administrators could approve. Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("approval.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    kept, changed = approvals.set_required(tenant_id, data.get("enabled"), g.user)
    if changed:
        detail = f"required={'on' if kept['required'] else 'off'}"
        audit.info("user=%s action=approval-setting tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("approval-setting", tenant=tenant_id, detail=detail)
    return message("approval.requiredOn" if kept["required"] else "approval.requiredOff", 200,
                   approval={**approvals.view(tenant_id), "editable": True})


@app.errorhandler(reasons.ReasonError)
def on_reason_error(err):
    """A reason for change, or its setting, refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.put("/portal/api/reason/required")
@require_login
@admin_required
def set_reason_required():
    """{"tenant": id or "operator", "enabled": bool}: whether changes of the organisation's safety-critical links need a
    reason for change (ADR 0075 §2.1). An organisation's administrators set their own; a server administrator any, and
    the operator's scope, outside support access. Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("reason.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    kept, changed = reasons.set_required(tenant_id, data.get("enabled"), g.user)
    if changed:
        detail = f"required={'on' if kept['required'] else 'off'}"
        audit.info("user=%s action=reason-required tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("reason-required", tenant=tenant_id, detail=detail)
    return message("reason.requiredOn" if kept["required"] else "reason.requiredOff", 200,
                   reason={**kept, "editable": True})


@app.errorhandler(signatures.SignatureError)
def on_signature_error(err):
    """A signature, or its setting, refused: 422 (403 signature.required: an API key cannot sign) with the code."""
    return message(err.code, err.status, params=err.params)


@app.put("/portal/api/signature/required")
@require_login
@admin_required
def set_signature_required():
    """{"tenant": id or "operator", "enabled": bool}: whether changes of the organisation's safety-critical links, and
    their approval, need an electronic signature (ADR 0075 §3.1; it implies the reason for change). An organisation's
    administrators set their own; a server administrator any, and the operator's scope, outside support access.
    Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("signature.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    kept, changed = signatures.set_required(tenant_id, data.get("enabled"), g.user)
    if changed:
        detail = f"required={'on' if kept['required'] else 'off'}"
        audit.info("user=%s action=signature-required tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("signature-required", tenant=tenant_id, detail=detail)
    return message("signature.requiredOn" if kept["required"] else "signature.requiredOff", 200,
                   signature={**kept, "editable": True})


def approvals_shown() -> bool:
    """Whether the Approvals screen is offered: to the editors and administrators of a scope that requires approval or
    has pending changes (server administrators: the operator's), outside support access."""
    if g.support or g.role not in approvals.APPROVER_ROLES:
        return False
    try:
        return approvals.required(g.tenant) or approvals.count_open(g.tenant) > 0
    except PyMongoError as exc:
        log.warning("Approvals not read: %s", exc)
        return False


@app.get("/portal/api/approvals")
@require_login
@role_required("editor")
def list_approvals():
    """The pending changes of the request's scope, newest first (its editors and administrators; not in support
    access, a reader's), with the setting and how many people can approve."""
    return jsonify(required=approvals.required(g.tenant), approvers=len(approvals.approvers(g.tenant)),
                   days=approvals.DAYS, pending=[approvals.public(p, g.user) for p in approvals.list_open(g.tenant)])


def pending_for_action(pending_id: str) -> dict:
    """A pending change of the request's scope still open: 404 approval.unknown for another scope's (as if it did not
    exist), 409 approval.closed when it was already approved, rejected, withdrawn, or has expired."""
    pending = approvals.get(pending_id)
    if not pending or pending.get("tenant") != g.tenant:
        raise approvals.ApprovalError("approval.unknown", 404)
    if not approvals.is_open(pending):
        raise approvals.ApprovalError("approval.closed", 409, state=pending.get("state"))
    return pending


@app.post("/portal/api/approvals/<pending_id>/approve")
@require_login
@role_required("editor")
def approve_change(pending_id):
    """Writes a pending change by the normal path, with the record's revision when it was read as precondition (ADR
    0073 §4.5): another editor or administrator of the organisation, never its author, never in support access
    (role_required: a reader then). 409 approval.recordChanged (the pending change discarded, its author told) when the
    record changed since; any other refusal leaves it pending."""
    pending = pending_for_action(pending_id)
    if pending["author"] == g.user:
        raise approvals.ApprovalError("approval.ownChange", 403)
    check_access(pending["anchor"])                     # within the approver's own prefixes
    # an electronic signature of the approval when the organisation requires one (ADR 0075 §3.2), checked before the
    # change is claimed; the author's own signature, kept with the change, comes first in the events
    authored = [pending["signature"]] if pending.get("signature") else []
    if signatures.required(pending["tenant"]):
        asked = {"record": pending["record"], "changes": [safetylinks.line(c) for c in pending.get("changes") or []],
                 "approval": True}
        if not signatures.can_sign(g.user):
            raise signatures.SignatureError("signature.unavailable", **asked)
        data = request.get_json(silent=True)
        signature = take_signature(data.get("signature") if isinstance(data, dict) else None, "approval", **asked)
        if not signature:
            raise signatures.SignatureError("change.signatureRequired", **asked, **signatures.ask(g.user))
        authored.append(signature)
    if not approvals.claim(pending):                    # another approver, or its author, was quicker
        raise approvals.ApprovalError("approval.closed", 409, state="approving")
    anchor, pairs = pending["anchor"], [tuple(p) for p in pending.get("pairs") or []]
    precondition = ([pending["revision"]], None) if pending.get("revision") else (None, ["*"])
    g.approving, g.approval_detail = True, f"approval={pending['_id']} author={pending['author']}"
    g.change_reason = pending.get("changeReason")      # the author's reason for change, kept with it (ADR 0075 §2.4)
    g.signatures = authored or None
    try:
        if pending["kind"] == "delete":
            remove_record(anchor, pairs, precondition)
        else:
            doc = copy.deepcopy(pending["doc"])
            if pending.get("keyDoc"):
                entries, _ = read_entries(anchor)
                check_precondition(precondition, find_entry(entries, doc.get("qualifiers", [])))
                if not any(not e.get("qualifiers") for e in entries):
                    store_record(anchor, [], copy.deepcopy(pending["keyDoc"]))
            store_record(anchor, pairs, doc, precondition)
    except (ValidationError, UpstreamError) as exc:
        if exc.code not in ("record.changed", "record.notFound"):
            approvals.release(pending)
            raise
        if approvals.close(pending, "conflict", g.user):
            detail = f"id={pending['_id']} record={pending['record']} author={pending['author']}"
            audit.info("user=%s action=approval-conflict %s", g.user, detail)
            log_event("approval-conflict", tenant=pending["tenant"], detail=detail)
            tell_author(pending, "approval-conflict", by=g.user)
        raise approvals.ApprovalError("approval.recordChanged", 409) from None
    except Exception:
        approvals.release(pending)
        raise
    finally:
        g.approving, g.approval_detail, g.change_reason, g.signatures = False, None, None, None
    closed = approvals.close(pending, "approved", g.user) or pending
    detail = f"id={pending['_id']} record={pending['record']} author={pending['author']}"
    audit.info("user=%s action=approval-approved %s", g.user, detail)
    log_event("approval-approved", tenant=pending["tenant"], detail=detail)
    tell_author(pending, "approval-approved", by=g.user)
    return message("approval.approved", 200, approval=approvals.public(closed, g.user),
                   params={"record": pending["record"]})


@app.post("/portal/api/approvals/<pending_id>/reject")
@require_login
@role_required("editor")
def reject_change(pending_id):
    """{"reason": text, optional}: discards a pending change (another editor or administrator of the organisation,
    never its author, never in support access); its author told."""
    data = request.get_json(silent=True) or {}
    pending = pending_for_action(pending_id)
    if pending["author"] == g.user:
        raise approvals.ApprovalError("approval.ownChange", 403)
    reason = str(data.get("reason") or "").strip()[:approvals.MAX_REASON]
    closed = approvals.close(pending, "rejected", g.user, reason or None)
    if not closed:
        raise approvals.ApprovalError("approval.closed", 409, state="approving")
    detail = f"id={pending['_id']} record={pending['record']} author={pending['author']}"
    audit.info("user=%s action=approval-rejected %s", g.user, detail)
    log_event("approval-rejected", tenant=pending["tenant"], detail=detail)
    tell_author(pending, "approval-rejected", by=g.user, reason=reason or "-")
    return message("approval.rejected", 200, approval=approvals.public(closed, g.user),
                   params={"record": pending["record"]})


@app.delete("/portal/api/approvals/<pending_id>")
@require_login
@role_required("editor")
def withdraw_change(pending_id):
    """Withdraws one's own pending change (its author only)."""
    pending = pending_for_action(pending_id)
    if pending["author"] != g.user:
        raise approvals.ApprovalError("approval.notOwn", 403)
    closed = approvals.close(pending, "withdrawn", g.user)
    if not closed:
        raise approvals.ApprovalError("approval.closed", 409, state="approving")
    detail = f"id={pending['_id']} record={pending['record']}"
    audit.info("user=%s action=approval-withdrawn %s", g.user, detail)
    log_event("approval-withdrawn", tenant=pending["tenant"], detail=detail)
    return message("approval.withdrawn", 200, approval=approvals.public(closed, g.user),
                   params={"record": pending["record"]})


def expire_approvals() -> int:
    """The housekeeping task: the pending changes past their expiry (7 days) discarded, their authors told and the
    expiry journalled (ADR 0073 §4.7); how many."""
    count = 0
    for pending in approvals.due_to_expire():
        if not approvals.close(pending, "expired", "-"):
            continue
        count += 1
        detail = f"id={pending['_id']} record={pending['record']} author={pending['author']}"
        audit.info("user=- action=approval-expired %s", detail)
        with app.test_request_context():
            g.tenants = tenants.load()
            log_event("approval-expired", tenant=pending["tenant"], actor_tenant=pending["tenant"], user="-",
                      detail=detail)
            tell_author(pending, "approval-expired")
    return count


@app.errorhandler(targets.TargetsError)
def on_targets_error(err):
    """A list of target hosts refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.put("/portal/api/targets/hosts")
@require_login
@admin_required
def set_target_hosts():
    """{"tenant": id or "operator", "hosts": [name, ...] or text, "scope": "all" | "safety" (optional, kept when absent)}:
    the hosts the organisation's targets may point to (Documentation/adr/0037-target-addresses.md, section 2.2; the
    scope: ADR 0074 §2.1); empty for any public host. An organisation's
    administrators set their own; a server administrator any, and the operator's scope, outside support access.
    Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("targets.readOnly", 403)
    chosen = str(data.get("tenant") or "").strip()
    if not g.server_admin:
        if chosen != g.account_tenant:                 # another organisation's: as if it did not exist
            return message("tenants.unknown", 404)
    elif chosen != "operator" and not any(t["id"] == chosen for t in g.tenants):
        return message("tenants.unknown", 404)
    tenant_id = None if chosen == "operator" else chosen
    scope_before = targets.hosts(tenant_id)["scope"]
    kept, changed = targets.set_hosts(tenant_id, data.get("hosts"), g.user, data.get("scope"))
    if changed:
        detail = "hosts=" + (",".join(kept["hosts"]) or "-")
        if kept["scope"] != "all" or scope_before != "all":     # the scope named once it is not the default
            detail += f" scope={kept['scope']}"
        audit.info("user=%s action=target-hosts tenant=%s %s", g.user, tenant_id or "-", detail)
        log_event("target-hosts", tenant=tenant_id, detail=detail[:500])
    return message("targets.saved" if kept["hosts"] else "targets.savedAny", 200,
                   targets={**kept, "required": targets.required()})


@app.put("/portal/api/targets/required")
@require_login
@server_admin_required
def set_targets_required():
    """{"enabled": bool}: whether the installation requires a list of hosts before an organisation (or the operator)
    saves safety-critical links (ADR 0074 §2.2); server administrators, outside support access. Journalled."""
    data = request.get_json(silent=True) or {}
    if g.support:
        return message("targets.readOnly", 403)
    kept, changed = targets.set_required(data.get("enabled"), g.user)
    if changed:
        detail = f"required={'on' if kept['enabled'] else 'off'}"
        audit.info("user=%s action=target-hosts-required %s", g.user, detail)
        log_event("target-hosts-required", tenant=None, detail=detail)
    return message("targets.requiredOn" if kept["enabled"] else "targets.requiredOff", 200,
                   targetsRequired={**kept, **targets.without_list(g.tenants)})


@app.errorhandler(gcp.GcpError)
def on_gcp_error(err):
    """A GCP length table refused: 409 for an older list (the page asks to confirm it), else 422."""
    return message(err.code, 409 if err.code == "gcp.older" else 422, params=err.params)


@app.get("/portal/api/gcp")
@require_login
@server_admin_required
def gcp_table():
    """GS1's GCP length table in use (Documentation/adr/0015-gcp-length-table.md): its date, number of prefixes, who
    uploaded it and when; null without one. age: how old GS1's date is against PORTAL_MONITOR_GCP_DAYS (ADR 0008)."""
    return jsonify({"table": gcp.info(), "age": monitor.gcp_age()})


@app.post("/portal/api/gcp")
@require_login
@server_admin_required
def upload_gcp_table():
    """A new GCP length table: the request's body is GS1's XML, gzip-compressed by the page (or plain). Checked, then
    stored in place of the one in use in one step. An older list than the one in use needs ?confirm=1."""
    if g.support:
        return message("gcp.readOnly", 403)
    table = gcp.parse(request.get_data(cache=False))
    stored = gcp.save(table, g.user, force=request.args.get("confirm") == "1")
    audit.info("user=%s action=gcp-upload date=%s count=%d", g.user, stored["date"], stored["count"])
    log_event("gcp-upload", tenant=None, detail=f'date={stored["date"]} count={stored["count"]}')
    return message("gcp.loaded", 200, params={"date": stored["date"], "count": stored["count"]}, table=stored)


@app.get("/portal/api/gcp/lookup")
@require_login
def gcp_lookup():
    """The GS1 Company Prefix of a key by GS1's table (the editor's line under the key): {prefix, length, date};
    {table: null} without a table."""
    anchor = request_key(request.args)
    found = gcp.lookup(anchor)
    return jsonify(found if found else {"table": None})


@app.post("/portal/api/legacy-records")
@require_login
@server_admin_required
def legacy_records():
    """Records outside the rules (Documentation/adr/0056-records-outside-the-rules.md): what the resolver holds under
    an anchor or with a target the data entry API now refuses (findings U-004 and U-003), read from GET
    /summary?links=true across the installation. format "json" (default): the counts and the rows; "csv" or "xlsx":
    the file, with the labels the browser sends in the user's language, a journal event legacy-export. Changes
    nothing. Not during support access: the report is the whole installation's."""
    if g.support:
        return message("access.serverAdmin", 403)
    data = request.get_json(silent=True) or {}
    fmt = data.get("format") or "json"
    if fmt not in ("json", "csv", "xlsx"):
        raise ValidationError("legacy.format")
    status, body = resolver("GET", "/summary?links=true")
    if status == 404:
        lines = []
    elif status != 200 or not isinstance(body, dict):
        raise UpstreamError("upstream.readFailed", 502, body)
    else:
        lines = body.get("data") or []
    operator = targets.hosts(None)
    found = legacy.rows(lines, tenants.load(), operator["hosts"], operator["scope"], targets.required())
    numbers = legacy.counts(found)
    if fmt == "json":
        return jsonify({**numbers, "rows": found[:legacy.SCREEN_ROWS]})
    refused = export_refused(len(found))
    if refused:
        return refused
    labels = data.get("labels") if isinstance(data.get("labels"), dict) else {}
    labels = {str(k): str(v) for k, v in labels.items()}
    audit.info("user=%s action=legacy-export format=%s anchors=%d targets=%d", g.user, fmt, numbers["anchors"],
               numbers["targets"])
    log_event("legacy-export", tenant=None, detail=f'{fmt} anchors={numbers["anchors"]} targets={numbers["targets"]}')
    stamp = time.strftime("%Y%m%d-%H%M")
    if fmt == "csv":
        out, mime = legacy.write_csv(found, labels), "text/csv; charset=utf-8"
    else:
        out, mime = legacy.write_xlsx(found, labels), \
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(out, mimetype=mime, headers={
        "Content-Disposition": f'attachment; filename="records-outside-the-rules-{stamp}.{fmt}"'})


@app.get("/portal/api/alerts")
@require_login
@admin_required
def alert_history():
    """The alerts raised, newest first, with filters: tenant (server administrators: an organisation's id, or "-" for
    the installation's own checks), kind (resolver, backup, certificate, 404), from and to (YYYY-MM-DD, the installation's
    time zone is not applied: UTC days)."""
    args = request.args
    kind = str(args.get("kind") or "").strip() or None
    if kind and kind not in monitor.KINDS:
        raise ValidationError("alerts.kindUnknown")
    days = []
    for name in ("from", "to"):
        text = str(args.get(name) or "").strip()
        try:
            days.append(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc) if text else None)
        except ValueError:
            raise ValidationError("alerts.dateInvalid")
    since, until = days[0], days[1] + timedelta(days=1) if days[1] else None
    server = bool(g.server_admin and not g.support)
    found = monitor.history(g.support if g.server_admin and g.support else g.account_tenant, server,
                            str(args.get("tenant") or "").strip() or None, kind, since, until)
    names = {t["id"]: t["name"] for t in g.tenants}
    for entry in found:
        entry["organisation"] = names.get(entry["tenant"], entry["tenant"]) if entry["tenant"] else None
    return jsonify({"alerts": found, "kinds": list(monitor.KINDS), "historyDays": monitor.HISTORY_DAYS,
                    "tenants": [{"id": t["id"], "name": t["name"]} for t in g.tenants] if server else []})


SUPPORT_REASON = (5, 200)


def tell_support(tenant: dict, reason: str) -> None:
    """Support access opened to an organisation (gap G-21, ADR 0068): the message support-open to its administrators,
    with the server administrator who opened it, the reason as recorded and the time. The support-open event in the
    organisation's trail is written by the caller."""
    for user in monitor.recipients(tenant["id"]):
        notify.send(user, "support-open", admin=g.user, organisation=tenant["name"], reason=reason,
                    at=notify.now_text() + " UTC")


@app.post("/portal/api/support")
@require_login
@server_admin_required
def open_support():
    """Opens read-only support access to one tenant, with a reason recorded in the tenant's audit trail
    (Documentation/adr/0002-tenants.md, section 3.4). Opening another closes the first."""
    data = request.get_json(silent=True) or {}
    tenant = next((t for t in g.tenants if t["id"] == data.get("tenant")), None)
    if not tenant:
        raise users.UserError("tenants.unknown")
    reason = " ".join(gs1.without_invisible(str(data.get("reason") or "")).split())
    if not (SUPPORT_REASON[0] <= len(reason) <= SUPPORT_REASON[1]) or not reason.isprintable():
        raise ValidationError("support.reason", min=SUPPORT_REASON[0], max=SUPPORT_REASON[1])
    if g.support and g.support != tenant["id"]:
        log_event("support-close", tenant=g.support, detail=f'switched to {tenant["name"]}')
    session["support"] = tenant["id"]
    audit.info("user=%s action=support-open tenant=%s", g.user, tenant["id"])
    log_event("support-open", tenant=tenant["id"], detail=reason)
    tell_support(tenant, reason)
    return message("support.opened", 200, params={"name": tenant["name"]})


@app.delete("/portal/api/support")
@require_login
@server_admin_required
def close_support():
    """Closes support access (nothing to do when none is open)."""
    if g.support:
        audit.info("user=%s action=support-close tenant=%s", g.user, g.support)
        log_event("support-close", tenant=g.support)
    session.pop("support", None)
    return message("support.closed")


@app.get("/portal/api/history")
@require_login
def record_history():
    """The latest versions of one record made while it belonged to the scope of the request, with their content,
    for the editor's History panel."""
    anchor = request_key(request.args)
    check_access(anchor)
    pairs, _ = request_record(request.args, anchor)
    versions = journal.for_record(anchor, gs1.qualifier_path(pairs, encode=False), tenant=g.tenant)
    return jsonify({"versions": versions})


def _audit_events():
    """Journal events matching the audit filters of the request, in the audit trail of the request's scope
    (a tenant's; during support access the tenant's; for a server administrator the operator's and what operator
    users did to tenants), limited to the user's own prefixes."""
    args = request.args
    scope = journal.scope_query(g.tenant, operator_view=g.server_admin and not g.support)
    events = journal.search(user=args.get("user") or None, since=args.get("from") or None,
                            until=args.get("to") or None, text=args.get("q") or None,
                            allowed=lambda anchor: gs1.within_prefixes(anchor, g.prefixes), scope=scope,
                            limit=min(int(args.get("limit", 500) or 500), 5000))
    for event in events:
        if event.get("tenant"):
            event["tenantName"] = tenant_name(event["tenant"])
    return events


@app.get("/portal/api/audit")
@require_login
@admin_required
def audit_trail():
    """The audit trail as JSON, newest first (administrators)."""
    return jsonify({"events": _audit_events()})


@app.get("/portal/api/audit/verify")
@require_login
@admin_required
def audit_verify():
    """The hash chains of the request's audit trail verified (ADR 0026, section 2.4): an organisation's (also during
    support access), or every chain for a server administrator outside support access. ?receipt=<chain>:<seq>:<hash>
    checks a head kept earlier; a receipt of a chain outside the trail is refused (422 journal.badReceipt)."""
    everything = g.server_admin and not g.support
    names = journal.chains(g.tenant, everything=everything)
    receipt = None
    if request.args.get("receipt"):
        receipt = journal.parse_receipt(request.args["receipt"])
        if not receipt or not (everything or receipt[0].startswith((g.tenant or "operator") + "/")):
            return message("journal.badReceipt", 422)
        if receipt[0] not in names:
            names.append(receipt[0])
    results = [journal.verify(name, receipt) for name in names]
    journal.record_verification(results)             # a broken chain alerts the server administrators (ADR 0026)
    for result in results:
        trail = result["chain"].split("/", 1)[0]
        result["tenantName"] = None if trail == "operator" else tenant_name(trail)
    return jsonify({"chains": results, "keyed": bool(journal.key())})


def signature_cells(signed) -> list[str]:
    """The audit CSV's four signature columns (ADR 0075 §3.4): who, meaning, method and time, the author's first and
    the approver's after, joined by ", " when there are two."""
    signed = [s for s in signed or [] if isinstance(s, dict)]
    return [sheet.protect(", ".join(str(s.get(k) or "") for s in signed)) for k in ("by", "meaning", "method", "at")]


@app.get("/portal/api/audit.csv")
@require_login
@admin_required
def audit_csv():
    """The audit trail as CSV for Excel (UTF-8 with BOM, ';', cells protected against formulas)."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(["at", "user", "action", "anchor", "qualifiers", "detail", "organisation", "by_operator", "reason",
                     "signed_by", "signature_meaning", "signature_method", "signed_at"])
    for event in _audit_events():                  # user names of failed sign-ins are typed by anyone
        writer.writerow([sheet.protect(event.get(k, "")) for k in ("at", "user", "action", "anchor", "qpath", "detail",
                                                                   "tenantName")]
                        + ["yes" if event.get("byOperator") else "", sheet.protect(event.get("reason", ""))]
                        + signature_cells(event.get("signatures")))
    stamp = time.strftime("%Y%m%d-%H%M")
    return Response(("\ufeff" + out.getvalue()).encode("utf-8"), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="portal-audit-{stamp}.csv"'})


# --------------------------------------------------------------------------- request log (ADR 0006)
REQUEST_CSV_COLUMNS = ["at", "method", "form", "epc", "key", "value", "qualifiers", "attributes", "linkType", "status",
                       "outcome", "level", "notServed", "target", "ms", "language", "device", "referrer", "country", "browser",
                       "region", "city", "latitude", "longitude", "path"]


@app.errorhandler(requestlog.FilterError)
def on_filter_error(err):
    """A filter of the request log cannot be read: 422 with the message code."""
    return message(err.code, 422, params=err.params)


@app.errorhandler(requestlog.RetentionError)
def on_retention_error(err):
    """A retention of the request log refused: 422 with the message code."""
    return message(err.code, 422, params=err.params)


def request_log_scope() -> tuple[dict, bool]:
    """The events the request reaches (Documentation/adr/0006-resolver-request-log.md, decision 7) and whether it is
    the whole installation (a server administrator outside support access)."""
    whole = log_sees_everything()
    return requestlog.scope_filter(g.tenants, g.tenant, g.prefixes, whole), whole


def log_sees_everything() -> bool:
    """A server administrator outside support access and not limited to prefixes sees the whole installation's
    requests and API calls (unless the overview is filtered to one organisation: scoped_view())."""
    return bool(g.server_admin and not g.support and not g.prefixes and not getattr(g, "scoped", False))


def scoped_view(choice) -> None:
    """A server administrator's look at one organisation's figures ("<tenant id>") or the operator's ("operator"),
    as their administrators see them (Documentation/adr/0013-administration-and-navigation.md): the request's scope
    narrowed, read only. Nothing for anyone else, or for no choice."""
    choice = str(choice or "").strip()
    if not choice or not g.server_admin or g.support or g.prefixes:
        return
    if choice != "operator" and not any(t["id"] == choice for t in g.tenants):
        raise ValidationError("tenants.unknown")
    g.tenant = None if choice == "operator" else choice
    g.scoped = True


def _log_unavailable(exc: Exception):
    log.warning("Request log not read: %s", exc)
    return message("requests.unavailable", 503)


@app.get("/portal/api/requests")
@require_login
def list_requests():
    """The newest resolver requests in the scope of the request, with the filters of the Requests screen."""
    scope, whole = request_log_scope()
    try:
        found = requestlog.list_events(request.args, scope, organisations=g.tenants if whole else None)
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers
    return jsonify(**found, days=requestlog.days_for(g.tenant, g.tenants), whole=whole)


@app.get("/portal/api/requests/places")
@require_login
def request_places():
    """The map of requests (ADR 0006, section 10): the requests of the Requests screen's filters per country and per
    place, with each city's position. The overview draws it for its period, and passes a server administrator's
    choice of organisation (tenant, as GET /portal/api/overview: scoped_view())."""
    scoped_view(request.args.get("tenant"))
    scope, whole = request_log_scope()
    try:
        found = requestlog.places(request.args, scope)
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers
    return jsonify(**found, whole=whole)


@app.get("/portal/api/requests.csv")
@require_login
def requests_csv():
    """The resolver requests matching the filters as CSV for Excel (UTF-8 with BOM, ';', cells protected against
    formulas), at most requestlog.MAX_EXPORT rows. A journal event: the export of the log."""
    scope, whole = request_log_scope()
    refused = export_refused()            # a role that may not export at all: before reading anything
    if refused:
        return refused
    limit = export_limit()
    try:
        found = requestlog.list_events(request.args, scope,
                                       limit=requestlog.MAX_EXPORT if limit is None else min(requestlog.MAX_EXPORT, limit + 1),
                                       organisations=g.tenants if whole else None)
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers
    refused = export_refused(len(found["events"]))
    if refused:
        return refused
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    columns = REQUEST_CSV_COLUMNS + (["organisation"] if whole else [])
    writer.writerow(columns)
    for event in found["events"]:                   # paths of invalid requests and referrers are typed by anyone
        writer.writerow([event[c] if isinstance(event.get(c), float) else       # a position: a number, not a formula
                         sheet.protect(" ".join(event[c]) if isinstance(event.get(c), list) else
                                       ("" if event.get(c) is None else event[c])) for c in columns])
    log_event("requests-export", detail=f'rows={len(found["events"])}')
    stamp = time.strftime("%Y%m%d-%H%M")
    return Response(("\ufeff" + out.getvalue()).encode("utf-8"), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="resolver-requests-{stamp}.csv"'})


@app.get("/portal/api/requests/daily")
@require_login
def requests_per_day():
    """Requests per day in the scope of the request (30 days by default, at most 400), oldest first."""
    scope, whole = request_log_scope()
    try:
        days = int(request.args.get("days") or 30)
    except ValueError:
        return message("requests.badFilter", 422, params={"name": "days"})
    try:
        return jsonify(days=requestlog.per_day(scope, whole, days), timeZone=str(requestlog.zone()))
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers


def _retention_editable(tenant_id: str | None) -> bool:
    """Who sets an organisation's retention: a server administrator outside support access, or the organisation's own
    administrators."""
    if g.account_role != "admin" or g.support:
        return False
    return bool(g.server_admin and not g.prefixes) or (tenant_id is not None and g.account_tenant == tenant_id)


@app.get("/portal/api/requests/retention")
@require_login
def request_retention():
    """How long the requests are kept (Documentation/adr/0006-resolver-request-log.md, section 8): the installation's
    days and default, the days of the user's scope; to administrators the organisations they manage with the space
    their events use; to a server administrator every organisation and the whole log's space."""
    whole = requestlog.global_days()
    server = bool(g.server_admin and not g.support and not g.prefixes)
    if server:
        managed = g.tenants
    elif g.account_role == "admin" and (g.support or g.account_tenant):
        managed = [t for t in g.tenants if t["id"] == (g.support or g.account_tenant)]
    else:
        managed = []
    try:
        organisations = [{"id": t["id"], "name": t["name"], "logDays": t.get("logDays"),
                          "days": requestlog.tenant_days(t, whole), "editable": _retention_editable(t["id"]),
                          **({"space": requestlog.space(requestlog.scope_filter(g.tenants, t["id"], [], False))}
                             if t.get("prefixes") else {"space": {"events": 0, "bytes": 0}})}
                         for t in managed]
        total = requestlog.space() if server else None
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers
    limit = requestlog.max_bytes() if server else None
    return jsonify(enabled=bool(requestlog.log_days()), default=requestlog.log_days(), days=whole,
                   max=requestlog.MAX_DAYS, scopeDays=requestlog.days_for(g.tenant, g.tenants),
                   canSetGlobal=server and g.account_role == "admin", organisations=organisations, space=total,
                   maxBytes=limit, maxMegabytes=requestlog.MAX_MEGABYTES if server else None)


@app.put("/portal/api/requests/retention")
@require_login
@admin_required
def set_request_retention():
    """{"days": n}: the installation's retention (server administrators); {"tenant": id, "days": n or null}: an
    organisation's, at most the installation's (its administrators or a server administrator); {"maxMegabytes": n or
    null}: the most space the log may use (server administrators; section 9). A journal event."""
    data = request.get_json(silent=True) or {}
    if "tenant" in data:
        tenant = next((t for t in g.tenants if t["id"] == str(data.get("tenant") or "")), None)
        if not tenant:
            return message("tenants.unknown", 404)
        if not _retention_editable(tenant["id"]):
            return message("access.role", 403, params={"role": "admin"})
        days = requestlog.set_tenant_days(tenant["id"], data.get("days"))
        audit.info("user=%s action=requestlog-retention tenant=%s days=%s", g.user, tenant["id"], days or "-")
        log_event("requestlog-retention", tenant=tenant["id"], detail=f"days={days or '-'}")
        return message("requests.retentionSaved", 200, params={"name": tenant["name"]},
                       days=requestlog.tenant_days({**tenant, "logDays": days}))
    if not (g.server_admin and not g.support and not g.prefixes):
        return message("access.serverAdmin", 403)
    if "maxMegabytes" in data:
        if not requestlog.log_days():
            raise requestlog.RetentionError("requests.retentionOff")
        limit = requestlog.set_max_megabytes(data.get("maxMegabytes"))
        detail = f"max={limit // requestlog.MEGABYTE} MB" if limit else "max=-"
        audit.info("user=%s action=requestlog-space %s", g.user, detail)
        log_event("requestlog-space", tenant=None, detail=detail)
        return message("requests.spaceSaved", 200, maxBytes=limit)
    days = requestlog.set_global_days(data.get("days"))
    audit.info("user=%s action=requestlog-retention global days=%s", g.user, days)
    log_event("requestlog-retention", tenant=None, detail=f"global days={days}")
    return message("requests.retentionSaved", 200, params={"name": ""}, days=days)


@app.get("/portal/api/requests/api")
@require_login
@admin_required
def tenant_api_calls():
    """The tenant API's calls (Documentation/adr/0006-resolver-request-log.md, decision 8): an organisation's for its
    administrators (during support access, that organisation's), every organisation's for a server administrator."""
    whole = log_sees_everything()
    names = apikeys.names(g.tenant, every=whole)
    try:
        return jsonify(**requestlog.list_api_calls(request.args, g.tenant, whole, names, g.tenants), whole=whole)
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers


# --------------------------------------------------------------------------- domains (ADR 0009)
def _installation_host() -> str:
    return (RESOLVER_PUBLIC_URL.split("://", 1)[-1].split("/", 1)[0].split(":")[0]).lower()


def domain_scope() -> tuple[str | None, bool]:
    """Whose domains the request manages (the account's own scope, as API keys; during support access the
    organisation's, read only) and whether it sees every domain (a server administrator outside support access)."""
    if g.support:
        return g.support, False
    return g.account_tenant, bool(g.server_admin)


def _sample_anchor(tenant: str | None) -> str | None:
    """A record of the scope, for checking a redirecting domain."""
    try:
        for record in visible_records():
            if record.get("kind") != "other":
                return record["anchor"]
    except UpstreamError:
        pass
    return None


@app.get("/portal/api/domains")
@require_login
@admin_required
def list_domains():
    """The domains of the administrator's scope (a server administrator: every domain, with its organisation)."""
    tenant, every = domain_scope()
    names = {t["id"]: t["name"] for t in g.tenants}
    docs = domains.load(tenant, every=every)
    hosts = domains.host_states(d["_id"] for d in docs)
    return jsonify(domains=[domains.public(d, names if every else None, hosts.get(d["_id"])) for d in docs], every=every,
                   readOnly=bool(g.support), installation=_installation_host(), max=domains.MAX_PER_SCOPE,
                   txtName=domains.TXT_NAME, prefixes=(tenants.get(tenant) or {}).get("prefixes", [])
                   if tenant else [], modes=list(domains.MODES),
                   # the server's task (ADR 0009, section 7), for server administrators
                   hostRun=domains.host_run() if g.server_admin and not g.support else None)


class ReadOnlySupport(Exception):
    """A change asked during support access, which is read only."""


@app.errorhandler(ReadOnlySupport)
def on_read_only_support(err):
    return message("domains.readOnly", 403)


def _domain_write_scope() -> str | None:
    """The scope a change of domains applies to: the account's own (never during support access)."""
    if g.support:
        raise ReadOnlySupport()
    return g.account_tenant


@app.post("/portal/api/domains")
@require_login
@admin_required
def create_domain():
    data = request.get_json(silent=True) or {}
    tenant = _domain_write_scope()
    doc = domains.create(data.get("domain"), data.get("mode"), data.get("stem"), tenant, g.user, _installation_host())
    log_event("domain-create", tenant=tenant, detail=f'{doc["name"]} mode={doc["mode"]} stem={doc["stem"] or "-"}')
    return message("domains.created", 201, params={"domain": doc["name"]}, item=domains.public(doc))


@app.put("/portal/api/domains/<name>")
@require_login
@admin_required
def update_domain(name):
    data = request.get_json(silent=True) or {}
    tenant = _domain_write_scope()
    before, after = domains.update(name, tenant, mode=data.get("mode"), stem=data.get("stem"),
                                   default_prefixes=data.get("defaultFor"))
    log_event("domain-update", tenant=tenant,
              detail=f'{domains.name_of(after)} mode={after.get("mode")} stem={after.get("stem") or "-"} '
                     f'default={",".join(after.get("defaultFor") or []) or "-"}')
    return message("domains.saved", 200, params={"domain": domains.name_of(after)}, item=domains.public(after))


@app.post("/portal/api/domains/<name>/verify")
@require_login
@admin_required
def verify_domain(name):
    tenant = _domain_write_scope()
    was = domains.get(name, tenant)
    doc, replaced = domains.verify(name, tenant)
    if replaced:            # a lapsed domain of another scope, taken over (ADR 0035): in that scope's trail
        log_event("domain-released", tenant=replaced.get("tenant"), detail=f'{replaced["_id"]} proved elsewhere')
    if not was.get("verified") or (was.get("lapsedAt") and not doc.get("lapsedAt")):
        log_event("domain-verify", tenant=tenant, detail=doc["_id"])
    return message("domains.verified", 200, params={"domain": doc["_id"]}, item=domains.public(doc))


@app.post("/portal/api/domains/<name>/check")
@require_login
@admin_required
def check_domain(name):
    tenant = _domain_write_scope()
    doc = domains.check(name, tenant, RESOLVER_PUBLIC_URL, _sample_anchor(tenant))
    result = doc["check"]
    return message("domains.checkOk" if result["ok"] else result["problem"], 200,
                   params={"domain": domains.name_of(doc), "detail": result.get("detail") or "", "url": result["url"]},
                   item=domains.public(doc))


@app.delete("/portal/api/domains/<name>")
@require_login
@admin_required
def remove_domain(name):
    tenant = _domain_write_scope()
    doc = domains.remove(name, tenant)
    log_event("domain-remove", tenant=tenant, detail=domains.name_of(doc))
    return message("domains.removed", 200, params={"domain": domains.name_of(doc)})


# --------------------------------------------------------------------------- the item's page (ADR 0011)
def branding_scope() -> tuple[str | None, bool]:
    """Whose brands the request manages (the account's own scope; during support access read only) and whether it is
    a server administrator outside support access (the operator's prefixes and the installation's default)."""
    if g.support:
        return g.support, False
    return g.account_tenant, bool(g.server_admin)


@app.get("/portal/api/branding")
@require_login
@admin_required
def list_branding():
    tenant, server = branding_scope()
    held = (tenants.get(tenant) or {}).get("prefixes", []) if tenant else []
    return jsonify(brands=[branding.public(d) for d in branding.load(tenant)], readOnly=bool(g.support),
                   prefixes=held, installationDefault=server, maxLogoKB=branding.MAX_LOGO_BYTES // 1024,
                   verifiedOn=bool((os.environ.get("RESOLVER_VERIFIED_BY_GS1_URL", "") or "").strip()))


@app.put("/portal/api/branding/<prefix>")
@require_login
@admin_required
def save_branding(prefix):
    if g.support:
        raise ReadOnlySupport()
    tenant, server = branding_scope()
    doc = branding.save(prefix, request.get_json(silent=True) or {}, tenant, server, g.user)
    log_event("branding-save", tenant=tenant, detail=f'{doc["_id"]} name={doc.get("name") or "-"} '
              f'logo={"yes" if doc.get("logo") else "no"} verified={doc.get("verified")}')
    return message("branding.saved", 200, params={"prefix": doc["_id"]}, item=branding.public(doc))


@app.get("/portal/api/branding/<prefix>/logo")
@require_login
@admin_required
def branding_logo(prefix):
    """The logo of one of the scope's brands, for the screen's preview."""
    found = branding.logo(prefix, branding_scope()[0])
    if not found:
        return message("branding.unknown", 404)
    response = Response(bytes(found["data"]), mimetype=found["type"])
    response.headers["Cache-Control"] = "private, max-age=86400"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.delete("/portal/api/branding/<prefix>")
@require_login
@admin_required
def remove_branding(prefix):
    if g.support:
        raise ReadOnlySupport()
    tenant, server = branding_scope()
    doc = branding.remove(prefix, tenant, server)
    log_event("branding-remove", tenant=tenant, detail=doc["_id"])
    return message("branding.removed", 200, params={"prefix": doc["_id"]})


# --------------------------------------------------------------------------- EPC for RFID and NFC tags
@app.errorhandler(epc.EpcError)
def on_epc_error(err):
    return message(err.code, 422, params=err.params)


@app.get("/portal/api/epc")
@require_login
def epc_of_record():
    """The EPC of a record for an RFID or NFC tag (portal/epc.py; ADR 0010, section 8): for every key the EPC Tag Data
    Standard encodes, once the record holds what its scheme needs (a GTIN's serial number, a GRAI's serial component…),
    the EPC in hexadecimal and as URIs, and the compressed GS1 Digital Link an NFC tag emits (eh…, ex…) on the label's
    domain. The company prefix's length: prefixLength, else GS1's GCP length table (ADR 0015), else the organisation's
    (or the user's) prefixes."""
    anchor = request_key(request.args)
    check_access(anchor)
    ai, value = gs1.split_anchor(anchor)
    pairs, _ = request_record(request.args, anchor)
    qualifiers = dict(pairs)
    if ai not in epc.KEY_SCHEMES:
        raise epc.EpcError("epc.unsupported", key=ai)
    need = epc.missing(ai, value, qualifiers)
    if need:
        raise epc.EpcError("epc.needsQualifier" if "qualifier" in need else "epc.needsSerial", **need)
    try:
        filter_value = int(request.args.get("filter", "1" if ai in ("01", "8006") else "0"))   # trade items: 1, POS
        chosen = int(request.args["prefixLength"]) if request.args.get("prefixLength") else None
    except ValueError:
        raise epc.EpcError("epc.filterInvalid")
    # the person's choice first, then GS1's GCP length table (ADR 0015), then the organisation's (or the user's) prefixes
    listed = None if chosen else gcp.lookup(anchor)
    if listed and listed["length"] == 0:
        raise epc.EpcError("epc.notGcp", date=listed["date"])
    held = (tenants.get(g.tenant) or {}).get("prefixes", []) if g.tenant else []
    part = re.match(r"[0-9]*", gs1.company_part(anchor)).group()
    length = chosen or (listed or {}).get("length") or epc.prefix_length_of(part, list(held) + list(g.prefixes or []))
    if not length:
        raise epc.EpcError("epc.prefixLength")
    source = "chosen" if chosen else "table" if (listed or {}).get("length") else "prefixes"
    found = epc.encode(ai, value, qualifiers, length, filter_value)
    base = link_base(anchor, request.args.get("domain") or None)
    return jsonify(scheme=found.scheme, hex=found.hex, base64=found.base64, tagUri=found.tag_uri,
                   pureIdentity=found.pure_identity, prefixLength=length, prefixFrom=source,
                   tableDate=listed["date"] if source == "table" else None,
                   compressedHex=f"{base}/eh{found.link_hex}", compressedBase64=f"{base}/ex{found.base64}")


# --------------------------------------------------------------------------- reading a scanned code (record search)
EPC_TEXT = re.compile(r"^(?:(e[hx])([0-9A-Za-z_-]{8,200})|([0-9A-Fa-f]{24,64}))$", re.IGNORECASE)


def resolver_base() -> str:
    """The resolver as the portal reaches it inside the installation (through the proxy, as the monitoring does)."""
    return monitor.monitor_url().split("/.well-known/", 1)[0].rstrip("/")


def read_epc(text: str) -> str:
    """The bracketed element string of an EPC binary string (an RFID reader's hexadecimal, or eh…/ex… of a
    compressed GS1 Digital Link URI), read by the resolver, which decodes them (item 1.6): the anchor of the
    linkset it answers. Only codes with a record are found that way, which is what a search needs."""
    found = EPC_TEXT.match(text.strip())
    segment = (found.group(1).lower() + found.group(2)) if found.group(1) else "eh" + found.group(3).lower()
    try:
        answer = requests.get(f"{resolver_base()}/{segment}", params={"linkType": "linkset"}, timeout=10,
                              allow_redirects=False, headers={"Accept": "application/linkset+json"})
    except requests.RequestException as exc:
        raise UpstreamError("code.epcUnavailable", 502, type(exc).__name__)
    if answer.status_code == 400:
        raise ValidationError("code.epcInvalid")
    if answer.status_code == 404:
        raise ValidationError("code.epcNoRecord")
    try:
        anchor = answer.json()["linkset"][0]["anchor"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise UpstreamError("code.epcUnavailable", 502, f"HTTP {answer.status_code}")
    parts = [requests.utils.unquote(p) for p in requests.utils.urlparse(anchor).path.split("/") if p]
    start = next((i for i, p in enumerate(parts) if p in gs1.PRIMARY_KEYS and i + 1 < len(parts)), None)
    if start is None:
        raise UpstreamError("code.epcUnavailable", 502, anchor)
    return "".join(f"({parts[i]}){parts[i + 1]}" for i in range(start, len(parts) - 1, 2))


@app.post("/portal/api/code/read")
@require_login
def read_code():
    """What the record list's search box received from a scanner — raw scan data with a symbology identifier, an
    element string without brackets, or an RFID EPC — as a bracketed element string the list then searches."""
    text = str((request.get_json(silent=True) or {}).get("text", "")).strip()
    if not text:
        raise ValidationError("code.unreadable", detail="")
    if EPC_TEXT.match(text) and not text.isdigit():
        return jsonify(bracketed=read_epc(text), source="epc")
    return jsonify(bracketed=syntax.ENGINE.read_scan(text), source="scan")


# --------------------------------------------------------------------------- single sign-on (ADR 0012)
SSO_CALLBACK = PORTAL_ORIGIN + "/portal/sso/callback"


@app.errorhandler(sso.SsoError)
def on_sso_error(err):
    return message(err.code, 422)


@app.post("/portal/api/sso/start")
def sso_start():
    """The provider's address for the e-mail typed on the sign-in page (Documentation/adr/0012-single-sign-on.md)."""
    data = request.get_json(silent=True) or {}
    # not throttled: nothing secret is checked here, and a whole office signing in at nine shares one address
    url = sso.start(str(data.get("email", "")), SSO_CALLBACK, session)
    session["sso"]["language"] = str(data.get("language") or "")[:10]
    return jsonify(url=url)


@app.get("/portal/sso/callback")
def sso_callback():
    """The provider's answer: signed in and on to the portal, or back to the sign-in page with the reason."""
    language = (session.get("sso") or {}).get("language")
    scope = (session.get("sso") or {}).get("scope")
    try:
        username, doc, subject = sso.finish(request.args, SSO_CALLBACK, session)
    except sso.SsoError as err:
        tenant = sso.tenant_of(scope) if scope else None
        audit.info("user=- action=login-failed addr=%s reason=%s", client_address(), err.code)
        typed = err.detail.split(" ", 1)[0] if "@" in err.detail.split(" ", 1)[0] else ""
        if scope:
            log_event("login-failed", user=shown_username(typed),
                      detail=f"{client_address()} single sign-on: {err.code} {err.detail}"[:300],
                      tenant=tenant, actor_tenant=tenant)
        else:       # no sign-in in progress on this browser: counted (ADR 0031, section 2.3)
            failcount.note("sso", client_address())
        if scope and err.code != "sso.expired":
            sso.note(scope, False, err.code, err.detail)
        session.pop("sso", None)
        return redirect("/portal/login?sso=" + err.code.split(".", 1)[1])
    account = users.get(username)
    if tenant_blocked(account):
        log_event("login-refused", user=username, detail=f"{client_address()} single sign-on",
                  tenant=account.get("tenant"), actor_tenant=account.get("tenant"))
        return redirect("/portal/login?sso=tenantDisabled")
    sso.note(doc["_id"], True)
    open_session(username, language, f"{client_address()} single sign-on {urlparse_host(doc['issuer'])} "
                                     f"subject {subject['sub']}"[:250] + (" bound" if subject["bound"] else ""),
                 "sso")
    return redirect("/portal/#overview")


def urlparse_host(url: str) -> str:
    return requests.utils.urlparse(url).hostname or url


def sso_scope_allowed(scope: str) -> bool:
    """Whose configuration the request may change: the account's own scope; a server administrator (outside support
    access) any organisation's and the operator's."""
    if g.support:
        return False
    if g.server_admin:
        return scope == sso.OPERATOR or tenants.get(scope) is not None
    return scope == sso.scope_id(g.account_tenant)


@app.get("/portal/api/sso")
@require_login
@admin_required
def list_sso():
    every = bool(g.server_admin and not g.support)
    own = sso.scope_id(g.support or g.account_tenant)
    names = {t["id"]: t["name"] for t in g.tenants}
    configs = [{**sso.public(d), "organisation": names.get(d["_id"])} for d in sso.load(own, every)]
    return jsonify(configs=configs, scope=own, every=every, readOnly=bool(g.support), callback=SSO_CALLBACK,
                   organisations=[{"id": t["id"], "name": t["name"]} for t in g.tenants] if every else [],
                   insecure=sso.insecure_allowed())


@app.put("/portal/api/sso/<scope>")
@require_login
@admin_required
def save_sso(scope):
    if g.support:
        raise ReadOnlySupport()
    if not sso_scope_allowed(scope):
        return message("sso.scopeOutside", 403)
    doc = sso.save(scope, request.get_json(silent=True) or {}, g.user)
    tenant = sso.tenant_of(scope)
    log_event("sso-save", tenant=tenant, detail=f'issuer={doc.get("issuer") or "-"} domains={",".join(doc.get("domains") or [])} '
              f'enabled={doc.get("enabled")} passwordOff={doc.get("passwordOff")}')
    return message("sso.saved", 200, item=sso.public(doc))


@app.delete("/portal/api/sso/<scope>")
@require_login
@admin_required
def remove_sso(scope):
    if g.support:
        raise ReadOnlySupport()
    if not sso_scope_allowed(scope):
        return message("sso.scopeOutside", 403)
    if not sso.remove(scope):
        return message("sso.unknown", 404)
    log_event("sso-remove", tenant=sso.tenant_of(scope), detail=scope)
    return message("sso.removed")


@app.post("/portal/api/sso/<scope>/test")
@require_login
@admin_required
def test_sso(scope):
    # support access may test the organisation in support (read only); outside it sso.scope_id(None) is the
    # operator's scope, which only server administrators may reach (finding F-017)
    if not (sso_scope_allowed(scope) or (g.support and scope == g.support)):
        return message("sso.scopeOutside", 403)
    result = sso.test(scope)
    return message(result.pop("code"), 200, result=result)


@app.post("/portal/api/sso/<scope>/verify")
@require_login
@admin_required
def verify_sso_domain(scope):
    """Looks up the TXT record that proves one of the configuration's e-mail domains (ADR 0025)."""
    if g.support:
        raise ReadOnlySupport()
    if not sso_scope_allowed(scope):
        return message("sso.scopeOutside", 403)
    domain = str((request.get_json(silent=True) or {}).get("domain", ""))
    doc, released = sso.verify_domain(scope, domain, g.user)
    log_event("sso-domain", tenant=sso.tenant_of(scope), detail=f"{domain.strip().lower()} proved by DNS")
    for other in released:      # a lapsed proof of another configuration, taken over (ADR 0035): in its trail
        log_event("domain-released", tenant=sso.tenant_of(other), detail=f"sso {domain.strip().lower()} proved elsewhere")
    return message("sso.domainProved", 200, params={"domain": domain.strip().lower()}, item=sso.public(doc))


@app.post("/portal/api/sso/<scope>/approve")
@require_login
@server_admin_required
def approve_sso_domain(scope):
    """A server administrator's approval of an e-mail domain without a DNS record (ADR 0025)."""
    if g.support:
        raise ReadOnlySupport()
    if not sso_scope_allowed(scope):
        return message("sso.scopeOutside", 403)
    domain = str((request.get_json(silent=True) or {}).get("domain", ""))
    doc, released = sso.approve_domain(scope, domain, g.user)
    log_event("sso-domain", tenant=sso.tenant_of(scope), detail=f"{domain.strip().lower()} approved")
    for other in released:      # a lapsed proof of another configuration, taken over (ADR 0035): in its trail
        log_event("domain-released", tenant=sso.tenant_of(other), detail=f"sso {domain.strip().lower()} proved elsewhere")
    return message("sso.domainApproved", 200, params={"domain": domain.strip().lower()}, item=sso.public(doc))


# --------------------------------------------------------------------------- overview (ADR 0007)
@app.errorhandler(overview.PeriodError)
def on_period_error(err):
    """A period that is not 7, 30 or 90 days: 422."""
    return message("overview.badPeriod", 422, params={"periods": list(overview.PERIODS)})


def overview_records() -> list[dict] | None:
    """The records of the scope for the overview, or None when the resolver cannot be read."""
    try:
        return visible_records()
    except UpstreamError as exc:
        log.warning("Overview without records: %s", exc)
        return None


def overview_last_check() -> dict:
    """The last check of every link of the scope, limited to the records the user may see."""
    last = _last_full_check(g.tenant)
    if not last:
        return {}
    return {**last, "records": {k: v for k, v in last.get("records", {}).items() if allowed(k.split("|")[0])}}


def overview_operation(last_check: dict) -> dict:
    """The operation group: the last check of every link; for server administrators also the worker, e-mail and the
    request log's counts."""
    out = {"lastCheck": last_check.get("checkedAt"), "logDays": requestlog.days_for(g.tenant, g.tenants)}
    alerts = monitor.states(g.tenant, g.server_admin and not g.support)
    out["alerts"] = alerts["active"]
    if g.server_admin and not g.support:
        out["checks"] = alerts["checks"]
    if g.server_admin:
        try:
            out["worker"] = jobs.workers_alive()
        except PyMongoError:
            out["worker"] = 0
        out["mail"] = "on" if mail.enabled() else "off"
        out["countedUntil"] = store.get_setting(requestlog.SETTING_FINAL)
    return out


def overview_data(days, top: int = overview.TOP_SCREEN, organisation=None) -> dict:
    """Every indicator of the overview in the scope of the request (a server administrator's choice of organisation:
    scoped_view()). Operation is the installation's, for server administrators only."""
    per = overview.period(days)
    operation = overview_operation(overview_last_check()) if g.server_admin and not g.support else None
    scoped_view(organisation)
    scope, whole = request_log_scope()
    last_check = overview_last_check()
    governance_of = None
    if g.account_role == "admin":
        audit_scope = journal.scope_query(g.tenant, operator_view=g.server_admin and not g.support)

        def governance_of(p, n):
            return overview.governance(audit_scope, lambda anchor: gs1.within_prefixes(anchor, g.prefixes), p,
                                       g.tenant, whole, n)
    # the installation's forwarding (ADR 0018): server administrators, on the whole installation
    forwarding_of = forwarding.group if operation is not None and whole else None
    data = overview.build(per, scope, whole, overview_records(), last_check, operation, governance_of, top,
                          requestlog.days_for(g.tenant, g.tenants), forwarding_of)
    # what matters to an organisation from operation: the last check of every link, how long requests are kept and
    # the scope's active alerts (its spikes of 404), with record quality
    data["records"]["lastCheckAt"] = last_check.get("checkedAt")
    data["records"]["alerts"] = monitor.states(g.tenant, False)["active"] if not whole else \
        monitor.states(None, True)["active"]
    data["organisation"] = g.tenant if getattr(g, "scoped", False) else None
    data["scoped"] = bool(getattr(g, "scoped", False))
    return data


@app.get("/portal/api/overview")
@require_login
def get_overview():
    """The overview's indicators for the last 7, 30 or 90 days (Documentation/adr/0007-overview-indicators.md)."""
    try:
        return jsonify(overview_data(request.args.get("days"), organisation=request.args.get("tenant")))
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers


@app.post("/portal/api/overview/export")
@require_login
def export_overview():
    """The overview's figures as XLSX (one sheet per list) or CSV (one row per figure); the browser sends the labels
    in the user's language. A journal event: overview-export."""
    refused = export_refused()            # figures, not rows: only a role that may not export at all is refused
    if refused:
        return refused
    data = request.get_json(silent=True) or {}
    labels = data.get("labels") if isinstance(data.get("labels"), dict) else {}
    labels = {str(k): str(v) for k, v in labels.items()}
    try:
        found = overview_data(data.get("days"), overview.TOP_EXPORT, organisation=data.get("tenant"))
    except PyMongoError as exc:
        return _log_unavailable(exc)                # log only: a fixed message answers
    stamp = time.strftime("%Y%m%d-%H%M")
    log_event("overview-export", detail=f'{data.get("format")} days={found["period"]["days"]}')
    if data.get("format") == "csv":
        body, mime, ext = overview.write_csv(found, labels), "text/csv; charset=utf-8", "csv"
    else:
        body = overview.write_xlsx(found, labels)
        mime, ext = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    return Response(body, mimetype=mime, headers={
        "Content-Disposition": f'attachment; filename="portal-overview-{stamp}.{ext}"'})


# Human readable interpretation below the QR code: every element string, only the key's, or none.
# "1" and "0" are the values of earlier versions of the portal.
HRI_MODES = {"full": "full", "1": "full", "key": "key", "none": "none", "0": "none"}


def qr_version(raw) -> int | None:
    """QR version 1-40, or None ("auto" or absent): the smallest that fits."""
    if raw in (None, "", "auto"):
        return None
    if not (str(raw).isascii() and str(raw).isdigit() and 1 <= int(raw) <= 40):
        raise ValidationError("qr.version")
    return int(raw)


def qr_error_level(raw) -> str:
    """The QR error correction level of a request (L, M, Q or H; default M), or ValidationError."""
    level = str(raw or "m").lower()
    if level not in label.ERROR_LEVELS:
        raise ValidationError("qr.level")
    return level


@app.post("/portal/api/digital-link")
@require_login
def digital_link_preview():
    """The GS1 Digital Link URI the QR code will carry, with data attributes validated by the GS1 Barcode
    Syntax Engine; the editor calls it while the user types. Nothing is stored."""
    data = request.get_json(silent=True) or {}
    anchor = request_key(data)
    check_access(anchor)
    pairs = request_qualifiers(data, anchor)
    uri, attribute_lines = digital_link_for(anchor, pairs, request_attributes(data), data.get("domain"))
    return jsonify(uri=uri, hri=gs1.hri_lines(anchor, pairs) + attribute_lines)


@app.get("/portal/api/qrcode")
@require_login
def qrcode():
    """QR code label. format=png|svg downloads it; without format it is the inline SVG preview.
    hri=0 omits the human readable interpretation."""
    anchor = request_key(request.args)
    check_access(anchor)
    return label_response(anchor, request.args)


def label_size(raw) -> int:
    """The label's size, a percentage of the target X-dimensions (Documentation/adr/0010-label-studio.md)."""
    try:
        size = int(str(raw or "100").rstrip("%"))
    except ValueError:
        size = 0
    if size not in label.SIZES:
        raise ValidationError("label.sizeInvalid", sizes=", ".join(map(str, label.SIZES)))
    return size


def label_choice(raw, allowed, default: str, code: str) -> str:
    """One of the label's named options (symbol, scanning environment, HRI as text), or ValidationError."""
    value = str(raw or default).strip().lower()
    if value not in allowed:
        raise ValidationError(code)
    return value


def label_linear(anchor: str, pairs, raw) -> tuple[str, str] | None:
    """The EAN/UPC symbol beside the QR code: none (default), auto (the one the GTIN takes) or upce."""
    choice = str(raw or "none").strip().lower()
    if choice in ("none", "0", ""):
        return None
    if choice not in ("auto", "upce"):
        raise ValidationError("label.linearInvalid")
    ai, value = gs1.split_anchor(anchor)
    try:
        if ai != "01":
            raise linear.NotPossible(ai)
        return linear.symbol_for(value, choice)
    except linear.NotPossible:
        raise ValidationError("label.linearNotPossible", choice=choice) from None


def zip_name(filename: str) -> str:
    """The name of the files inside a label's zip: no folders, nothing a file system refuses."""
    return re.sub(r"[^A-Za-z0-9_.-]", "-", filename)


def label_response(anchor: str, args) -> Response:
    """The label of a key (whose access was checked) from the request's options: the portal's and the tenant
    API's (qualifiers, attr, hri, version, ecl, size, linear, linearsize (the EAN/UPC's own size; by default the
    2D symbol's), domain, symbol=qr|dm|gs1dm, env (label.ENVIRONMENTS; by
    default the key's first), hritext=outline|text, format=svg|png|pdf|zip; Documentation/adr/0010-label-studio.md)."""
    key_ai = gs1.split_anchor(anchor)[0]
    if args.get("env") and str(args.get("env")).strip().lower() not in label.ENVIRONMENTS:
        raise ValidationError("label.environmentInvalid", names=", ".join(label.ENVIRONMENTS))
    pairs = request_qualifiers(args, anchor)
    uri, attribute_lines = digital_link_for(anchor, pairs, request_attributes(args), args.get("domain"))
    lines = gs1.hri_lines(anchor, pairs) + attribute_lines
    hri = HRI_MODES.get(args.get("hri", "full"))
    if hri is None:
        raise ValidationError("qr.hri")
    linear_symbol = label_linear(anchor, pairs, args.get("linear"))
    # the EAN/UPC's own size (ADR 0010, section 7.7): absent, the 2D symbol's; without a linear symbol, unused
    linear_size = label_size(args.get("linearsize")) if linear_symbol and args.get("linearsize") else None
    options = label.LabelOptions(
        uri=uri,
        hri_lines=tuple(lines[:1] if hri == "key" else lines),
        show_hri=hri != "none",
        version=qr_version(args.get("version")),
        error=qr_error_level(args.get("ecl")),
        size=label_size(args.get("size")),
        linear=linear_symbol,
        linear_size=linear_size,
        symbol=label_choice(args.get("symbol"), label.SYMBOLS, "qr", "label.symbolInvalid"),
        # the GS1 DataMatrix's element string: every element of the record and the data attributes, whatever the HRI;
        # the symbol is built from the pairs themselves (a "(" inside a value stays data: finding F-040)
        element_string="".join(lines),
        elements=tuple((line[1:line.index(")")], line[line.index(")") + 1:]) for line in lines),
        environment=label_choice(args.get("env"), label.ENVIRONMENTS, label.environments_for(key_ai)[0],
                                 "label.environmentInvalid"),
        hri_text=label_choice(args.get("hritext"), ("outline", "text"), "outline", "label.hriTextInvalid") == "text",
    )
    try:
        label.check_environment(options, key_ai)
        code = label.symbol(options)
    except label.DoesNotFit as exc:
        raise ValidationError("qr.tooLong" if exc.params["needed"] is None else "qr.tooSmall", **exc.params) from None
    except label.OutOfRange as exc:
        raise ValidationError(exc.code, **exc.params) from None
    except label.DataMatrixError as exc:
        raise ValidationError("label.dataMatrixRefused", detail=str(exc)) from None
    # The version and level actually used, shown under the preview
    if options.symbol == "qr":
        qr_headers = {"X-QR-Version": str(code.version), "X-QR-Level": code.error.upper(),
                      "X-QR-Modules": str(len(code.matrix)), "X-Symbol": "qr"}
    else:
        qr_headers = {"X-Symbol": options.symbol, "X-DM-Modules": f"{code.rows}x{code.columns}"}
    qr_headers["X-Dimension"] = f"{options.x_mm:.3f}"
    if options.linear:
        qr_headers["X-Linear-Symbol"] = f"{linear.NAMES[options.linear[0]]} {options.linear[1]}"
    ai, value = gs1.split_anchor(anchor)
    suffix = "".join(f"_{q}_{v}" for q, v in pairs)
    stem = {"qr": "qrcode", "dm": "datamatrix", "gs1dm": "gs1datamatrix"}[options.symbol]
    filename = f"{stem}_{ai}_{value}{suffix}"
    download_format = args.get("format")
    if download_format == "png":
        return Response(label.render_png(options), mimetype="image/png",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.png"', **qr_headers})
    if download_format == "pdf":
        return Response(label.render_pdf(options), mimetype="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"', **qr_headers})
    if download_format == "zip":
        return Response(label.render_zip(options, zip_name(filename)), mimetype="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.zip"', **qr_headers})
    headers = {"Content-Disposition": f'attachment; filename="{filename}.svg"'} if download_format == "svg" else {}
    return Response(label.render_svg(options), mimetype="image/svg+xml", headers={**headers, **qr_headers})


# --------------------------------------------------------------------------- background jobs
# What the worker runs for each type of job (worker.py). With PORTAL_WORKER=embedded a worker thread runs
# them inside this process; otherwise the portal-worker service does.
JOB_RUNNERS = {"import": run_import_job, "linkcheck": run_link_job, "mail": notify.run_mail_job}
# What the worker runs about once an hour, outside any job (worker.HOUSEKEEPING_SECONDS)
def safety_checks() -> dict:
    """The scheduled checks of the safety-critical links (ADR 0073, section 3), a housekeeping task; the resolver not
    answering its summary skips this hour."""
    try:
        return safetylinks.scheduled_checks(summary_with_links)
    except UpstreamError as exc:
        log.warning("Scheduled checks of safety-critical links skipped: %s", exc.code)
        return {}


HOUSEKEEPING = [notify_expiring_keys, requestlog.aggregate, requestlog.fold_noise, requestlog.apply_retention,
                requestlog.apply_size_limit, recheck_domains, retire_refused_stems, journal.checkpoint, failcount.journal_closed_hours,
                safety_checks, expire_approvals]
# What the worker runs every PORTAL_MONITOR_MINUTES (Documentation/adr/0008-monitoring-and-alerts.md)
# and the daily check of recall walk-ups (ADR 0074, section 3)
MONITORING = [monitor.run, recallwalk.run]
MONITOR_SECONDS = monitor.minutes() * 60
EMBEDDED_WORKER = (worker.start_embedded(JOB_RUNNERS, HOUSEKEEPING, MONITORING, MONITOR_SECONDS)
                   if worker.mode() == "embedded" and not worker.IN_WORKER_PROCESS else None)

# The tenant API (/portal/api/v1, Documentation/adr/0005-tenant-api.md) adds its routes to this application; it is
# imported last because it uses the functions above.
import api_v1  # noqa: E402,F401
