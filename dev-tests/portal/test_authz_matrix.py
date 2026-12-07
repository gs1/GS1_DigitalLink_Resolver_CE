"""
The authorisation matrix (Documentation/adr/0071-adversarial-verification.md; threat model, section 10.2): every route
of the portal and of the tenant API, called by every kind of actor, against its own scope and against another
organisation's objects.

1. Completeness: every rule of the application (app.url_map) has a row in ROUTES, and every row a rule. A new route
   fails this program until its row says who may call it.
2. The gate: a row names the gates the route applies, in order (session, editor, admin, server; key:<scope>; public;
   page). Each actor's refusal is derived from them (401 auth.required, 403 password.mustChange, 403 access.role,
   403 access.serverAdmin, 401 api.keyMissing, 403 api.scope); an actor the gates admit is never refused with one of
   those codes. The program reads behaviour, never the decorators.
3. The other organisation: every route that takes an organisation's object (a record, a user, an API key, a domain, a
   brand, a single sign-on scope, a job token, an import token, a session, an organisation's id, a receipt, a pending
   change) is called by every actor that must not reach that object: refused (or the object ignored), nothing of another scope in the
   answer, and nothing in the portal's database or the data entry API changed by the whole sweep.
4. Confinement: no answer to an actor confined to its own scope (an organisation's users and keys, the operator's users
   that are not server administrators, the anonymous caller) carries an identifier of another scope — the
   organisation's id, name, prefix, records, user names, e-mail addresses, key ids, domains, tokens.

Runs against mongomock and the in-memory stand-in for the data entry API (as test_tenants.py) and a stand-in OpenID
Connect provider (fake_oidc.py).

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_authz_matrix.py
"""
import base64
import copy
import io
import json
import os
import re
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3417
IDP_PORT = 3418
ORIGIN = "https://id.example.org"
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_ORIGIN=ORIGIN, PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL=ORIGIN, PORTAL_SSO_ALLOW_INSECURE="1", PORTAL_API_RATE_PER_MINUTE="1000000")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ.setdefault("PORTAL_DB_NAME", f"devtest_authz_{os.getpid()}")
os.environ["PORTAL_WORKER"] = "external"           # queued jobs stay queued: their tokens are objects of the sweep
os.environ["PORTAL_MONITOR_MINUTES"] = "0"
os.environ.pop("RESOLVER_VERIFIED_BY_GS1_URL", None)
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)       # server administrator
users.create("root-two", "root-two-password-long", "admin", must_change=False)   # the one in support access
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import api_v1  # noqa: E402,F401
import domains  # noqa: E402
import fake_oidc  # noqa: E402
import requestlog  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
provider = fake_oidc.FakeProvider(IDP_PORT)
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def gtin(body13: str) -> str:
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body13)))
    return body13 + str((10 - total % 10) % 10)


def code(r):
    try:
        return (r.get_json(silent=True) or {}).get("code")
    except Exception:  # noqa: BLE001 — not JSON
        return None


# ===================================================================================================== the scopes
A_PREFIX, B_PREFIX = "7891234", "7898357"
ACME_IN, ACME_OUT, ACME_NEW = gtin("0789123450001"), gtin("0789123410001"), gtin("0789123459999")
BETA, BETA_NEW = gtin("0789835741001"), gtin("0789835799999")
OPER, OPER_NEW = gtin("0950600013435"), gtin("0950600099999")
NEW = {"A": ACME_NEW, "B": BETA_NEW, "operator": OPER_NEW}       # a record of the scope that does not exist
PASSWORD = "matrix-password-long"


def record(value, scope_word):
    return {"key": "01", "value": value, "description": f"{scope_word} item",
            "links": [{"linkType": "gs1:pip", "url": f"https://{scope_word.lower()}.example/{value}",
                       "hreflang": ["en"], "title": f"{scope_word} leaflet"}]}


acme = tenants.create("Acmeline Foods", [A_PREFIX], "root")
beta = tenants.create("Betanova Pharma", [B_PREFIX], "root")
A_ID, B_ID = acme["id"], beta["id"]
ACCOUNTS = {   # name: (role, tenant, prefixes)
    "acme-reader": ("reader", A_ID, []), "acme-editor": ("editor", A_ID, []), "acme-admin": ("admin", A_ID, []),
    "acme-limited": ("editor", A_ID, ["78912345"]), "acme-temp": ("reader", A_ID, []),
    "acme-disabled": ("reader", A_ID, []),
    "beta-reader": ("reader", B_ID, []), "beta-editor": ("editor", B_ID, []), "beta-admin": ("admin", B_ID, []),
    "op-reader": ("reader", None, []), "op-editor": ("editor", None, []),
}
for name, (role, tenant, prefixes) in ACCOUNTS.items():
    domain = {A_ID: "acmeline.example", B_ID: "betanova.example"}.get(tenant, "operator-staff.example")
    users.create(name, PASSWORD, role, prefixes=prefixes, tenant=tenant, must_change=(name == "acme-temp"),
                 email=f"{name}@{domain}")
users.update("root", email="root@operator-staff.example")


def signed_in(username, password=PASSWORD):
    c = portal.app.test_client()
    r = c.post("/portal/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, (username, r.status_code, r.get_json())
    return c


# ---------------------------------------------------------------- each scope's objects, made through the portal
setup = {name: signed_in(name) for name in ("acme-editor", "acme-admin", "beta-reader", "beta-editor", "beta-admin")}
setup["root"] = signed_in("root", "root-password-long")
for c, value, word in ((setup["acme-editor"], ACME_IN, "Acmeline"), (setup["acme-editor"], ACME_OUT, "Acmeline"),
                       (setup["beta-editor"], BETA, "Betanova"), (setup["root"], OPER, "Operator-records")):
    r = c.post("/portal/api/record", json=record(value, word))
    assert r.status_code in (200, 201), (value, r.status_code, r.get_json())


def make_key(c, name, scopes, prefixes=None):
    r = c.post("/portal/api/keys", json={"name": name, "scopes": scopes, **({"prefixes": prefixes} if prefixes else {})})
    body = r.get_json()
    assert r.status_code == 201, body
    return body["key"], body["item"]["id"]


ALL_SCOPES = ["records:read", "records:write", "labels:read", "stats:read"]
KEYS = {   # actor name: (secret, id, scopes, home)
    "acme-key-read": (*make_key(setup["acme-admin"], "Acmeline read", ["records:read"]), ("records:read",), "A"),
    "acme-key-write": (*make_key(setup["acme-admin"], "Acmeline write", ["records:read", "records:write"]),
                       ("records:read", "records:write"), "A"),
    "acme-key-labels": (*make_key(setup["acme-admin"], "Acmeline labels", ["labels:read"]), ("labels:read",), "A"),
    "acme-key-stats": (*make_key(setup["acme-admin"], "Acmeline stats", ["stats:read"]), ("stats:read",), "A"),
    "acme-key-limited": (*make_key(setup["acme-admin"], "Acmeline limited", ALL_SCOPES, ["78912345"]),
                         tuple(ALL_SCOPES), "A"),
    "op-key-read": (*make_key(setup["root"], "Operator-records read", ["records:read"]), ("records:read",), "operator"),
}
_, B_KEY_ID = make_key(setup["beta-admin"], "Betanova sync", ALL_SCOPES)

# each organisation's domain, proved by its DNS TXT record (looked up through a replaced domains.txt_records)
domains.txt_records = lambda host: [domains.TXT_PREFIX + d["token"] for d in store.col("domains").find() if d.get("token")]
for c, name in ((setup["acme-admin"], "scan.acmeline.example"), (setup["beta-admin"], "scan.betanova.example")):
    r = c.post("/portal/api/domains", json={"domain": name, "mode": "direct"})
    assert r.status_code == 201, r.get_json()
    r = c.post(f"/portal/api/domains/{name}/verify", json={})
    assert r.status_code == 200, r.get_json()
B_DOMAIN = "scan.betanova.example"


def png() -> str:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 120, 200)).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


for c, prefix, word in ((setup["acme-admin"], A_PREFIX, "Acmeline"), (setup["beta-admin"], B_PREFIX, "Betanova")):
    r = c.put(f"/portal/api/branding/{prefix}", json={"name": f"{word} brand", "logo": png()})
    assert r.status_code == 200, r.get_json()
SSO_CONFIG = {"issuer": provider.issuer, "clientId": provider.client_id, "clientSecret": provider.client_secret,
              "domains": "betanova.example", "enabled": True}
r = setup["beta-admin"].put(f"/portal/api/sso/{B_ID}", json=SSO_CONFIG)
assert r.status_code == 200, r.get_json()

r = setup["beta-editor"].post("/portal/api/links/jobs", json={"scope": "all"})
B_JOB = (r.get_json() or {}).get("token")
assert r.status_code in (200, 201, 202) and B_JOB, r.get_json()
SHEET = ("key;value;qualifiers;description;linkType;url;language\n"
         f"01;{gtin('0789835741002')};;Betanova import;gs1:pip;https://betanova.example/import;en\n")
r = setup["beta-editor"].post("/portal/api/import/preview", json={
    "filename": "b.csv", "content": base64.b64encode(SHEET.encode()).decode(), "labels": {}})
B_IMPORT = (r.get_json() or {}).get("token")
assert r.status_code == 200 and B_IMPORT, r.get_json()
B_SESSION = setup["beta-reader"].get("/portal/api/sessions").get_json()["sessions"][0]["id"]
# a change of a safety-critical link waiting for a second person (ADR 0073 §4); the setting switched off again, the
# pending change kept, so that the sweep's own saves are written as before
r = setup["beta-admin"].put("/portal/api/approval/required", json={"tenant": B_ID, "enabled": True})
assert r.status_code == 200, r.get_json()
r = setup["beta-editor"].post("/portal/api/record", json={**record(BETA, "Betanova"), "links": [
    *record(BETA, "Betanova")["links"], {"linkType": "gs1:epil", "url": "https://betanova.example/leaflet",
                                         "hreflang": ["en"], "title": "Leaflet"}]})
B_PENDING = (r.get_json() or {}).get("pending")
assert r.status_code == 202 and B_PENDING, r.get_json()
r = setup["beta-admin"].put("/portal/api/approval/required", json={"tenant": B_ID, "enabled": False})
assert r.status_code == 200, r.get_json()
B_RECEIPT = f"{B_ID}/audit:1:{'0' * 64}"

# what each scope's people asked of the resolver and of the tenant API (the request log's views)
NOW = datetime.now(timezone.utc).replace(tzinfo=None)
for value, prefix in ((ACME_IN, A_PREFIX), (BETA, B_PREFIX), (OPER, "9506000")):
    requestlog.events().insert_one({"t": NOW - timedelta(minutes=5), "m": "GET", "f": "uri", "s": 307, "o": "redirect",
                                    "dev": "mobile", "ms": 10, "ai": "01", "v": value, "cp": prefix,
                                    "expiresAt": NOW + timedelta(days=90)})
store.col("api_requests").insert_many([{"t": NOW - timedelta(minutes=3), "tenant": tid, "op": "/records", "s": 200,
                                        "key": kid} for tid, kid in ((A_ID, KEYS["acme-key-read"][1]), (B_ID, B_KEY_ID))])

# what must never reach an actor confined to another scope (compared without case)
FOREIGN = {
    "A": ["acmeline", A_ID, A_PREFIX, "acme-", *(KEYS[k][1] for k in KEYS if KEYS[k][3] == "A")],
    "B": ["betanova", B_ID, B_PREFIX, "beta-", B_KEY_ID, B_JOB, B_IMPORT, B_SESSION, B_PENDING],
    "operator": ["operator-records", OPER[1:], KEYS["op-key-read"][1]],
}


# ===================================================================================================== the actors
@dataclass
class Actor:
    name: str
    home: str | None                  # "A", "B", "operator": the scope whose objects are its own
    kind: str                         # "user", "key", "anonymous"
    role: str = "reader"              # the account's role
    scope_role: str = "reader"        # the role that applies to the request (reader during support access)
    server: bool = False
    support: bool = False
    must_change: bool = False
    disabled: bool = False
    scopes: tuple = ()
    confined: bool = True             # sees nothing of any other scope
    client: object = None
    headers: dict = field(default_factory=dict)


def user_actor(name, home, **kw):
    role = ACCOUNTS[name][0] if name in ACCOUNTS else "admin"
    return Actor(name, home, "user", role=role, scope_role=kw.pop("scope_role", role), **kw)


ACTORS = [
    Actor("anonymous", None, "anonymous"),
    user_actor("acme-reader", "A"), user_actor("acme-editor", "A"), user_actor("acme-admin", "A"),
    user_actor("acme-limited", "A"), user_actor("acme-temp", "A", must_change=True),
    user_actor("acme-disabled", "A", disabled=True),
    user_actor("beta-reader", "B"), user_actor("beta-editor", "B"), user_actor("beta-admin", "B"),
    user_actor("op-reader", "operator"), user_actor("op-editor", "operator"),
    user_actor("root", "operator", server=True, confined=False),
    user_actor("root-two", "A", server=True, support=True, scope_role="reader", confined=False),
    *(Actor(name, home, "key", scopes=scopes) for name, (_, _, scopes, home) in KEYS.items()),
]
BY_NAME = {a.name: a for a in ACTORS}


def establish(actor: Actor) -> None:
    """A fresh client in the actor's state: signed in (support access opened, the account disabled afterwards)."""
    actor.client, actor.headers = portal.app.test_client(), {}
    if actor.kind == "key":
        actor.headers = {"Authorization": f"Bearer {KEYS[actor.name][0]}"}
    elif actor.kind == "user":
        password = f"{actor.name}-password-long" if actor.name.startswith("root") else PASSWORD
        if actor.disabled:
            users.update(actor.name, disabled=False)
        r = actor.client.post("/portal/api/login", json={"username": actor.name, "password": password})
        assert r.status_code == 200, (actor.name, r.get_json())
        if actor.support:
            r = actor.client.post("/portal/api/support", json={"tenant": A_ID, "reason": "authorisation matrix"})
            assert r.status_code == 200, r.get_json()
        if actor.disabled:
            users.update(actor.name, disabled=True)      # ends every session of the account (ADR 0034)


for a in ACTORS:
    establish(a)


def restore(actor: Actor) -> None:
    """After a call that may end or change the caller's session: signed in again only if it was signed out (or its
    support access closed), so that a refused call leaves no new sign-in behind."""
    if actor.kind != "user" or actor.disabled:
        return
    r = actor.client.get("/portal/api/session")
    if r.status_code != 200 or (actor.support and not actor.client.get("/portal/api/config").get_json().get("support")):
        establish(actor)


def send(actor: Actor, method: str, url: str, body=None):
    kwargs = {"headers": dict(actor.headers)}
    if method in ("POST", "PUT"):
        kwargs["json"] = body if body is not None else {}
    return actor.client.open(url, method=method, **kwargs)


# ===================================================================================================== the routes
@dataclass
class Route:
    method: str
    rule: str
    gates: tuple                      # applied in order; ("public",), ("page",) or ("key", scope) stand alone
    url: str = ""                     # the request, with {placeholders} filled from the target
    body: object = None
    other: str | None = None          # the kind of object the route takes from an organisation
    expect: str = "refused"           # for another scope's object: "refused", or "ignored" (answered from one's own)
    server: str = "refused"           # server administrators and that object: "refused", "reach" (by design) or
                                      # "outside" (reached outside support access only)
    disruptive: bool = False          # may end or change the caller's session: the actor signs in again after it
    confined_check: bool = True       # the answer is checked for other scopes' identifiers (not for fixed files)


S, ED, AD, SV = ("session",), ("session", "editor"), ("session", "admin"), ("session", "server")
REC = "record"
V1REC = {"links": [{"linktype": "gs1:pip", "href": "https://example.org/k", "hreflang": ["en"], "title": "t"}],
         "itemDescription": "matrix"}
ROUTES = [
    # ---------------------------------------------------------------- pages and fixed files
    Route("GET", "/portal", ("public",), "/portal", confined_check=False),
    Route("GET", "/portal/", ("page",), "/portal/", confined_check=False),
    Route("GET", "/portal/<name>", ("public",), "/portal/app.js", confined_check=False),
    Route("GET", "/portal/login", ("public",), "/portal/login", confined_check=False),
    Route("GET", "/portal/about", ("public",), "/portal/about", confined_check=False),
    Route("GET", "/portal/privacy", ("public",), "/portal/privacy", confined_check=False),
    Route("GET", "/portal/locales/<tag>.json", ("public",), "/portal/locales/en-GB.json", confined_check=False),
    Route("GET", "/portal/appearance.css", ("public",), "/portal/appearance.css", confined_check=False),
    Route("GET", "/portal/appearance/logo", ("public",), "/portal/appearance/logo", confined_check=False),
    Route("GET", "/portal/appearance/icon", ("public",), "/portal/appearance/icon", confined_check=False),
    Route("GET", "/portal/healthz", ("public",), "/portal/healthz"),
    # ---------------------------------------------------------------- public calls
    Route("GET", "/portal/api/appearance", ("public",), "/portal/api/appearance"),
    Route("GET", "/portal/api/about", ("public",), "/portal/api/about"),
    Route("GET", "/portal/api/privacy", ("public",), "/portal/api/privacy"),
    Route("GET", "/portal/api/login/options", ("public",), "/portal/api/login/options"),
    Route("POST", "/portal/api/login", ("public",), "/portal/api/login", {}, disruptive=True),
    Route("POST", "/portal/api/login/code", ("public",), "/portal/api/login/code", {}, disruptive=True),
    Route("POST", "/portal/api/logout", ("public",), "/portal/api/logout", disruptive=True),
    Route("POST", "/portal/api/password/forgot", ("public",), "/portal/api/password/forgot", {}),
    Route("POST", "/portal/api/password/link/check", ("public",), "/portal/api/password/link/check", {}),
    Route("POST", "/portal/api/password/link", ("public",), "/portal/api/password/link", {}, disruptive=True),
    Route("POST", "/portal/api/sso/start", ("public",), "/portal/api/sso/start", {}, disruptive=True),
    Route("GET", "/portal/sso/callback", ("public",), "/portal/sso/callback", disruptive=True, confined_check=False),
    Route("GET", "/portal/api/v1/openapi.json", ("public",), "/portal/api/v1/openapi.json", confined_check=False),
    # ---------------------------------------------------------------- the signed-in user's own
    Route("GET", "/portal/api/config", S, "/portal/api/config"),
    Route("GET", "/portal/api/session", S, "/portal/api/session"),
    Route("GET", "/portal/api/preferences", S, "/portal/api/preferences"),
    Route("PUT", "/portal/api/preferences", S, "/portal/api/preferences", {}),
    Route("POST", "/portal/api/password", S, "/portal/api/password", {}, disruptive=True),
    Route("GET", "/portal/api/sessions", S, "/portal/api/sessions"),
    Route("DELETE", "/portal/api/sessions/<ref>", S, "/portal/api/sessions/{ref}", other="session"),
    Route("POST", "/portal/api/sessions/end-others", S, "/portal/api/sessions/end-others", disruptive=True),
    Route("GET", "/portal/api/second-factor", S, "/portal/api/second-factor"),
    Route("POST", "/portal/api/second-factor/setup", S, "/portal/api/second-factor/setup", {}),
    Route("POST", "/portal/api/second-factor/confirm", S, "/portal/api/second-factor/confirm", {}),
    Route("POST", "/portal/api/second-factor/recovery", S, "/portal/api/second-factor/recovery", {}),
    Route("DELETE", "/portal/api/second-factor", S, "/portal/api/second-factor", {}),
    # ---------------------------------------------------------------- records
    Route("GET", "/portal/api/records", S, "/portal/api/records"),
    Route("GET", "/portal/api/record", S, "/portal/api/record?key=01&value={gtin}", other=REC),
    Route("POST", "/portal/api/record", ED, "/portal/api/record", {"key": "01", "value": "{gtin}", "description": "x",
          "links": [{"linkType": "gs1:pip", "url": "https://example.org/taken", "hreflang": ["en"], "title": "t"}]},
          other=REC),
    Route("POST", "/portal/api/record/warnings", ED, "/portal/api/record/warnings", {"key": "01", "value": "{gtin}",
          "links": [{"linkType": "gs1:recallStatus", "url": "https://example.org/r"}]}, other=REC, expect="ignored"),
    Route("DELETE", "/portal/api/record", ED, "/portal/api/record?key=01&value={gtin}", other=REC),
    Route("POST", "/portal/api/records/fix-serials", ED, "/portal/api/records/fix-serials",
          {"key": "01", "value": "{gtin}"}, other=REC),
    Route("GET", "/portal/api/history", S, "/portal/api/history?key=01&value={gtin}", other=REC),
    Route("GET", "/portal/api/qrcode", S, "/portal/api/qrcode?key=01&value={gtin}", other=REC),
    Route("GET", "/portal/api/epc", S, "/portal/api/epc?key=01&value={gtin}", other=REC),
    Route("POST", "/portal/api/digital-link", S, "/portal/api/digital-link", {"key": "01", "value": "{gtin}"},
          other=REC),
    Route("POST", "/portal/api/code/read", S, "/portal/api/code/read", {"text": "01{gtin}"}),
    Route("GET", "/portal/api/gcp/lookup", S, "/portal/api/gcp/lookup?key=01&value={gtin}", other=REC,
          expect="ignored"),
    Route("POST", "/portal/api/export", S, "/portal/api/export", {"format": "csv", "only": ["/01/{gtin}|"]},
          other=REC, expect="ignored"),
    Route("POST", "/portal/api/import/preview", ED, "/portal/api/import/preview", {"filename": "x.csv", "labels": {},
          "content": "{sheet}"}, other=REC, expect="ignored"),
    Route("POST", "/portal/api/import/apply", ED, "/portal/api/import/apply", {"token": "{itoken}"}, other="import"),
    Route("GET", "/portal/api/import/status", ED, "/portal/api/import/status?token={itoken}", other="import"),
    Route("POST", "/portal/api/import/cancel", ED, "/portal/api/import/cancel", {"token": "{itoken}"},
          other="import"),
    Route("POST", "/portal/api/links/check", ED, "/portal/api/links/check", {"urls": []}),
    Route("POST", "/portal/api/links/jobs", ED, "/portal/api/links/jobs", {"urls": []}),
    Route("GET", "/portal/api/links/jobs/<token>", ED, "/portal/api/links/jobs/{token}", other="job"),
    Route("POST", "/portal/api/links/jobs/<token>/cancel", ED, "/portal/api/links/jobs/{token}/cancel", other="job"),
    Route("GET", "/portal/api/links/last", S, "/portal/api/links/last"),
    # ---------------------------------------------------------------- users and API keys
    Route("GET", "/portal/api/users", AD, "/portal/api/users"),
    Route("POST", "/portal/api/users", AD, "/portal/api/users", {}),
    Route("PUT", "/portal/api/users/<username>", AD, "/portal/api/users/{user}", {"role": "reader"}, other="user",
          server="reach"),
    Route("POST", "/portal/api/users/<username>/reset", AD, "/portal/api/users/{user}/reset", other="user",
          server="reach"),
    Route("DELETE", "/portal/api/users/<username>", AD, "/portal/api/users/{user}", other="user", server="reach"),
    Route("DELETE", "/portal/api/users/<username>/second-factor", AD, "/portal/api/users/{user}/second-factor",
          other="user", server="reach"),
    Route("GET", "/portal/api/keys", AD, "/portal/api/keys"),
    Route("POST", "/portal/api/keys", AD, "/portal/api/keys", {}),
    Route("DELETE", "/portal/api/keys/<key_id>", AD, "/portal/api/keys/{key}", other="key"),
    Route("PUT", "/portal/api/keys/<key_id>/addresses", AD, "/portal/api/keys/{key}/addresses", {}, other="key"),
    # ---------------------------------------------------------------- the organisation's settings
    Route("GET", "/portal/api/organisation", AD, "/portal/api/organisation?id={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("PUT", "/portal/api/exports/limits", AD, "/portal/api/exports/limits", {}),
    Route("PUT", "/portal/api/resolution/strict", AD, "/portal/api/resolution/strict", {}),
    Route("PUT", "/portal/api/second-factor/required", AD, "/portal/api/second-factor/required", {}),
    Route("PUT", "/portal/api/safety/checks", AD, "/portal/api/safety/checks", {}),
    Route("PUT", "/portal/api/approval/required", AD, "/portal/api/approval/required", {}),
    Route("PUT", "/portal/api/reason/required", AD, "/portal/api/reason/required", {}),
    Route("PUT", "/portal/api/signature/required", AD, "/portal/api/signature/required", {}),
    Route("GET", "/portal/api/approvals", ED, "/portal/api/approvals"),
    Route("POST", "/portal/api/approvals/<pending_id>/approve", ED, "/portal/api/approvals/{pending}/approve",
          other="pending"),
    Route("POST", "/portal/api/approvals/<pending_id>/reject", ED, "/portal/api/approvals/{pending}/reject",
          {"reason": "matrix"}, other="pending"),
    Route("DELETE", "/portal/api/approvals/<pending_id>", ED, "/portal/api/approvals/{pending}", other="pending"),
    Route("PUT", "/portal/api/targets/hosts", AD, "/portal/api/targets/hosts", {}),
    Route("PUT", "/portal/api/targets/required", SV, "/portal/api/targets/required", {}),
    Route("GET", "/portal/api/alerts", AD, "/portal/api/alerts?tenant={tenant}", other="tenant", expect="ignored",
          server="reach"),
    Route("GET", "/portal/api/domains", AD, "/portal/api/domains"),
    Route("POST", "/portal/api/domains", AD, "/portal/api/domains", {}),
    Route("PUT", "/portal/api/domains/<name>", AD, "/portal/api/domains/{domain}", {"mode": "redirect"},
          other="domain"),
    Route("POST", "/portal/api/domains/<name>/verify", AD, "/portal/api/domains/{domain}/verify", other="domain"),
    Route("POST", "/portal/api/domains/<name>/check", AD, "/portal/api/domains/{domain}/check", other="domain"),
    Route("DELETE", "/portal/api/domains/<name>", AD, "/portal/api/domains/{domain}", other="domain"),
    Route("GET", "/portal/api/branding", AD, "/portal/api/branding"),
    Route("PUT", "/portal/api/branding/<prefix>", AD, "/portal/api/branding/{prefix}", {"name": "Taken over"},
          other="brand"),
    Route("GET", "/portal/api/branding/<prefix>/logo", AD, "/portal/api/branding/{prefix}/logo", other="brand"),
    Route("DELETE", "/portal/api/branding/<prefix>", AD, "/portal/api/branding/{prefix}", other="brand"),
    Route("GET", "/portal/api/sso", AD, "/portal/api/sso"),
    Route("PUT", "/portal/api/sso/<scope>", AD, "/portal/api/sso/{scope}", {**SSO_CONFIG, "domains": "taken.example"},
          other="sso", server="outside"),
    Route("DELETE", "/portal/api/sso/<scope>", AD, "/portal/api/sso/{scope}", other="sso", server="outside"),
    Route("POST", "/portal/api/sso/<scope>/test", AD, "/portal/api/sso/{scope}/test", other="sso",
          server="outside"),
    Route("POST", "/portal/api/sso/<scope>/verify", AD, "/portal/api/sso/{scope}/verify",
          {"domain": "betanova.example"}, other="sso", server="outside"),
    Route("POST", "/portal/api/sso/<scope>/approve", SV, "/portal/api/sso/{scope}/approve",
          {"domain": "betanova.example"}, other="sso", server="outside"),
    # ---------------------------------------------------------------- the audit trail and the request log
    Route("GET", "/portal/api/audit", AD, "/portal/api/audit?tenant={tenant}", other="tenant", expect="ignored",
          server="reach"),
    Route("GET", "/portal/api/audit.csv", AD, "/portal/api/audit.csv?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("GET", "/portal/api/audit/verify", AD, "/portal/api/audit/verify?receipt={receipt}", other="receipt",
          server="outside"),
    Route("GET", "/portal/api/requests", S, "/portal/api/requests?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("GET", "/portal/api/requests.csv", S, "/portal/api/requests.csv?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("GET", "/portal/api/requests/places", S, "/portal/api/requests/places?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("GET", "/portal/api/requests/daily", S, "/portal/api/requests/daily?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("GET", "/portal/api/requests/retention", S, "/portal/api/requests/retention"),
    Route("PUT", "/portal/api/requests/retention", AD, "/portal/api/requests/retention",
          {"tenant": "{tenant}", "days": 30}, other="tenant", server="reach"),
    Route("GET", "/portal/api/requests/api", AD, "/portal/api/requests/api?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("GET", "/portal/api/overview", S, "/portal/api/overview?tenant={tenant}", other="tenant",
          expect="ignored", server="reach"),
    Route("POST", "/portal/api/overview/export", S, "/portal/api/overview/export",
          {"format": "csv", "tenant": "{tenant}"}, other="tenant", expect="ignored", server="reach"),
    # ---------------------------------------------------------------- the installation (server administrators)
    Route("PUT", "/portal/api/appearance", SV, "/portal/api/appearance", {}),
    Route("DELETE", "/portal/api/appearance", SV, "/portal/api/appearance"),
    Route("PUT", "/portal/api/privacy", AD + ("server",), "/portal/api/privacy", {}),
    Route("GET", "/portal/api/forwarding", SV, "/portal/api/forwarding"),
    Route("PUT", "/portal/api/forwarding/fallback", SV, "/portal/api/forwarding/fallback", {}),
    Route("POST", "/portal/api/forwarding/rules", SV, "/portal/api/forwarding/rules", {}),
    Route("PUT", "/portal/api/forwarding/rules/<prefix>", SV, "/portal/api/forwarding/rules/7790000", {}),
    Route("DELETE", "/portal/api/forwarding/rules/<prefix>", SV, "/portal/api/forwarding/rules/7790000"),
    Route("GET", "/portal/api/tenants", SV, "/portal/api/tenants"),
    Route("POST", "/portal/api/tenants", SV, "/portal/api/tenants", {}),
    Route("PUT", "/portal/api/tenants/<tenant_id>", SV, "/portal/api/tenants/{tenant}", {"name": "Taken over"},
          other="tenant", server="reach"),
    Route("DELETE", "/portal/api/tenants/<tenant_id>", SV, "/portal/api/tenants/{tenant}", other="tenant",
          server="reach"),
    Route("PUT", "/portal/api/exports/maximum", SV, "/portal/api/exports/maximum", {}),
    Route("GET", "/portal/api/gcp", SV, "/portal/api/gcp"),
    Route("POST", "/portal/api/gcp", SV, "/portal/api/gcp", {}),
    Route("POST", "/portal/api/legacy-records", SV + ("no-support",), "/portal/api/legacy-records",
          {"format": "nope"}),
    Route("POST", "/portal/api/support", SV, "/portal/api/support", {"tenant": "{tenant}", "reason": "matrix"},
          other="tenant", server="reach", disruptive=True),
    Route("DELETE", "/portal/api/support", SV, "/portal/api/support", disruptive=True),
    # ---------------------------------------------------------------- the tenant API (API keys)
    Route("GET", "/portal/api/v1/", ("key", ""), "/portal/api/v1/"),
    Route("GET", "/portal/api/v1/records", ("key", "records:read"), "/portal/api/v1/records"),
    Route("GET", "/portal/api/v1/records/<key>/<path:value>", ("key", "records:read"),
          "/portal/api/v1/records/01/{gtin}", other=REC),
    Route("PUT", "/portal/api/v1/records/<key>/<path:value>", ("key", "records:write"),
          "/portal/api/v1/records/01/{gtin}", V1REC, other=REC),
    Route("DELETE", "/portal/api/v1/records/<key>/<path:value>", ("key", "records:write"),
          "/portal/api/v1/records/01/{gtin}", other=REC),
    Route("GET", "/portal/api/v1/labels/<key>/<path:value>", ("key", "labels:read"),
          "/portal/api/v1/labels/01/{gtin}", other=REC),
    Route("GET", "/portal/api/v1/pending/<pending_id>", ("key", "records:read"), "/portal/api/v1/pending/{pending}",
          other="pending"),
    Route("GET", "/portal/api/v1/stats", ("key", "stats:read"), "/portal/api/v1/stats"),
]
GATE_CODES = {"auth.required", "password.mustChange", "access.role", "access.serverAdmin", "api.keyMissing",
              "api.keyInvalid", "api.scope"}
MUST_CHANGE_ALLOWED = set(portal.MUST_CHANGE_ALLOWED)
ROLES = ("reader", "editor", "admin")


def refusal(actor: Actor, route: Route):
    """What the gates answer this actor: None when they let it through, else (status, code); pages answer 302."""
    gates = route.gates
    if gates[0] == "public":
        return None
    if gates[0] == "key":
        if actor.kind != "key":
            return 401, "api.keyMissing"
        return (403, "api.scope") if gates[1] and gates[1] not in actor.scopes else None
    signed_in_now = actor.kind == "user" and not actor.disabled
    if gates[0] == "page":
        return None if signed_in_now else (302, None)
    if not signed_in_now:
        return 401, "auth.required"
    if actor.must_change and route.rule not in MUST_CHANGE_ALLOWED:
        return 403, "password.mustChange"
    for gate in gates[1:]:
        if gate == "editor" and ROLES.index(actor.scope_role) < ROLES.index("editor"):
            return 403, "access.role"
        if gate == "admin" and actor.role != "admin":
            return 403, "access.role"
        if gate == "server" and not actor.server:
            return 403, "access.serverAdmin"
        if gate == "no-support" and actor.support:
            return 403, "access.serverAdmin"
    return None


def fill(template, target: dict):
    """The template (a URL or a JSON body) with its {placeholders} replaced; URL values percent-encoded."""
    if isinstance(template, dict):
        return {k: fill(v, target) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, target) for v in template]
    if isinstance(template, str):
        return re.sub(r"\{(\w+)\}", lambda m: str(target[m.group(1)]), template)
    return template


def sheet_of(value: str) -> str:
    text = ("key;value;qualifiers;description;linkType;url;language\n"
            f"01;{value};;Imported;gs1:pip;https://example.org/imported;en\n")
    return base64.b64encode(text.encode()).decode()


def neutral(actor: Actor) -> dict:
    """The objects of a request that is about the actor's own scope, or about nothing that exists."""
    value = NEW[actor.home or "operator"]
    return {"gtin": value, "sheet": sheet_of(value), "user": "nobody-here", "key": "k-000000000000",
            "domain": "none.example", "prefix": "7790000", "scope": "t-000000000000", "tenant": "t-000000000000",
            "token": "0" * 32, "itoken": "0" * 32, "ref": "0" * 16, "receipt": "operator/audit:1:" + "0" * 64,
            "pending": "0" * 24}


OTHER_RECORDS = {   # the records another scope holds, as seen from each home (and each limited actor)
    "A": [BETA, OPER], "B": [ACME_IN, OPER], "operator": [BETA, ACME_IN]}


def other_targets(actor: Actor, route: Route) -> list[dict]:
    """The other scope's objects this actor calls the route with."""
    base = neutral(actor)
    if route.other == REC:
        values = list(OTHER_RECORDS[actor.home or "operator"])
        if actor.name in ("acme-limited", "acme-key-limited"):
            values.append(ACME_OUT)                      # its own organisation's, outside its prefix
        return [{**base, "gtin": v, "sheet": sheet_of(v)} for v in values]
    objects = {"user": {"user": "beta-reader"}, "key": {"key": B_KEY_ID}, "domain": {"domain": B_DOMAIN},
               "brand": {"prefix": B_PREFIX}, "sso": {"scope": B_ID}, "job": {"token": B_JOB},
               "import": {"itoken": B_IMPORT}, "session": {"ref": B_SESSION}, "tenant": {"tenant": B_ID},
               "receipt": {"receipt": B_RECEIPT}, "pending": {"pending": B_PENDING}}
    return [{**base, **objects[route.other]}]


def foreign_identifiers(actor: Actor) -> list[str]:
    homes = [h for h in FOREIGN if h != actor.home]
    return [s for h in homes for s in FOREIGN[h]]


def leaks(actor: Actor, r, asked: str) -> list[str]:
    """The other scopes' identifiers in an answer, leaving out those the request itself carried."""
    text = r.get_data().decode("utf-8", "replace")
    text += " ".join(f"{k}: {v}" for k, v in r.headers.items() if k.lower() in ("location", "content-disposition"))
    text, asked = text.lower(), asked.lower()
    return [s for s in foreign_identifiers(actor) if s.lower() in text and s.lower() not in asked]


def asked(url: str, body) -> str:
    """What a request carried, to tell an echo of it from a leak (an imported sheet decoded)."""
    text = url + json.dumps(body or {})
    if isinstance(body, dict) and isinstance(body.get("content"), str):
        try:
            text += base64.b64decode(body["content"]).decode("utf-8", "replace")
        except ValueError:
            pass
    return text


def outcome(r) -> str:
    return f"{r.status_code} {code(r) or ''}".strip()


# ===================================================================================================== 1. completeness
rules = {(m, rule.rule) for rule in portal.app.url_map.iter_rules() for m in rule.methods - {"HEAD", "OPTIONS"}
         if rule.endpoint != "static"}
rows = {(r.method, r.rule) for r in ROUTES}
check("every route of the portal and the tenant API has a row in the matrix", not rules - rows, sorted(rules - rows))
check("every row of the matrix names a route of the application", not rows - rules, sorted(rows - rules))
check("each route and method has one row", len(rows) == len(ROUTES), len(ROUTES) - len(rows))


# ===================================================================================================== 2. the other organisation
def snapshot() -> dict:
    """The portal's stored state that a refused call must not change, document by document (what time and counting
    change on every call — sessions' last use, failure counters, the journal of refusals, rate counters, the request
    log — left out), and the data entry API's records."""
    volatile = {"sessions", "login_failures", "api_rate", "journal", "journal_heads", "anonymous_failures", "workers",
                "locks", "api_requests", "requests_daily", "linkcheck_cache"}
    db = store.db()
    out = {f"{name}/{d.get('_id')}": json.dumps({k: v for k, v in d.items() if k != "lastUsed"}, default=str,
                                                sort_keys=True)
           for name in db.list_collection_names() if name not in volatile for d in db[name].find()}
    out.update({f"data entry API/{k}": json.dumps(v, default=str, sort_keys=True) for k, v in mock_data_entry.DB.items()})
    return out


def changes(old: dict, new: dict) -> list[str]:
    """The documents added, removed or changed, with the fields that differ."""
    out = []
    for k in sorted(set(old) | set(new)):
        if old.get(k) == new.get(k):
            continue
        if k not in old or k not in new:
            out.append(f"{k} {'added' if k not in old else 'removed'}")
            continue
        a, b = json.loads(old[k]), json.loads(new[k])
        out.append(f"{k}: " + ", ".join(f for f in sorted(set(a) | set(b)) if a.get(f) != b.get(f)) if
                   isinstance(a, dict) and isinstance(b, dict) else k)
    return out


before = snapshot()
for route in [r for r in ROUTES if r.other]:
    problems, calls = [], 0
    for actor in ACTORS:
        if route.other != REC and actor.home == "B":
            continue                                      # its own organisation's objects
        if actor.server and (route.server == "reach" or (route.server == "outside" and not actor.support)):
            continue                                      # a server administrator reaches it by design
        for target in other_targets(actor, route):
            url, body = fill(route.url, target), fill(route.body, target)
            r = send(actor, route.method, url, body)
            calls += 1
            if route.expect == "refused" and r.status_code < 400:
                problems.append(f"{actor.name} {url}: {outcome(r)}")
            if r.status_code >= 500:
                problems.append(f"{actor.name} {url}: {outcome(r)}")
            if actor.confined and (found := leaks(actor, r, asked(url, body))):
                problems.append(f"{actor.name} {url}: answer names {found}")
            if route.disruptive:
                restore(actor)
    word = "refused" if route.expect == "refused" else "answered without it"
    check(f"another scope's {route.other}: {route.method} {route.rule} {word}", calls and not problems, problems[:6])
after = snapshot()
# the callers' own import previews (a sheet of another scope's codes, answered as a preview of their own scope) are
# the only documents a call on another scope's objects may add
previews = [c for c in changes(before, after) if c.startswith("jobs/") and c.endswith(" added")
            and json.loads(after[c[:-len(" added")]]).get("type") == "import"]
changed = [c for c in changes(before, after) if c not in previews]
check("nothing of any scope changed by the calls on another scope's objects (records, users, keys, domains, brands, "
      "single sign-on, jobs, tokens, settings)", not changed, changed)

# ===================================================================================================== 3 and 4. the gate, confinement
for route in ROUTES:
    wrong, leaked = [], []
    for actor in ACTORS:
        url, body = fill(route.url, neutral(actor)), fill(route.body, neutral(actor))
        r = send(actor, route.method, url, body)
        expected = refusal(actor, route)
        if expected is None:
            if code(r) in GATE_CODES or (route.gates[0] == "page" and r.status_code == 302):
                wrong.append(f"{actor.name}: {outcome(r)}, expected through")
            elif r.status_code >= 500:
                wrong.append(f"{actor.name}: {outcome(r)}")
        elif expected[0] == 302:
            if r.status_code != 302 or "/portal/login" not in r.headers.get("Location", ""):
                wrong.append(f"{actor.name}: {outcome(r)}, expected 302 to the sign-in page")
        elif (r.status_code, code(r)) != expected:
            wrong.append(f"{actor.name}: {outcome(r)}, expected {expected[0]} {expected[1]}")
        if route.confined_check and actor.confined and (found := leaks(actor, r, asked(url, body))):
            leaked.append(f"{actor.name}: {found}")
        if route.disruptive:
            restore(actor)
    gates = " ".join(g for g in route.gates if g) or "public"
    check(f"gate: {route.method} {route.rule} as {gates}, for every actor", not wrong, wrong[:6])
    if route.confined_check:
        check(f"confined: {route.method} {route.rule} names nothing of another scope", not leaked, leaked[:6])

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
