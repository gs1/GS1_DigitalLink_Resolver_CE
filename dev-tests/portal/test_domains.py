"""
The organisations' own domains in the portal (Documentation/adr/0009-tenant-domains.md), through the portal's Flask
test client: who manages which domains (an organisation's administrators, the operator's by server administrators,
every domain listed for them, support access read only, nobody else); the rules of a name, a stem, a mode, uniqueness
and the limit; the proof by a DNS TXT record (looked up through a replaced domains.txt_records) and the daily look
again; default prefixes; the domain a label, the Digital Link preview, a record and the tenant API carry; the check
through the domain (domains.probe replaced); the certificate's state as the server's task reports it and the task's last
run (ADR 0009, section 7); the journal; the texts in both languages.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_domains.py
"""
import os
import re
import sys
import tempfile
import threading
from datetime import timedelta

import requests
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3393
sys.path[:0] = [HERE, PORTAL]

os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_ORIGIN="https://id.example.org", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")   # a real MongoDB when PORTAL_DB_URI is set
os.environ.setdefault("PORTAL_DB_NAME", f"devtest_domains_{os.getpid()}")
os.environ["PORTAL_WORKER"] = "external"
os.environ["PORTAL_MONITOR_MINUTES"] = "0"

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import apikeys  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import domains  # noqa: E402
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
failures = []
ORIGIN = {"Origin": "https://id.example.org"}


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def client(username, password):
    c = portal.app.test_client()
    c.post("/portal/api/login", json={"username": username, "password": password}, headers=ORIGIN)
    return c


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


acme = tenants.create("Acme Foods", ["7891234", "7891235"], "root")
beta = tenants.create("Beta Drinks", ["7895555"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
users.create("edu", "edu-password-long", "editor", tenant=acme["id"], must_change=False)
users.create("bia", "bia-password-long", "admin", tenant=beta["id"], must_change=False)
root, ana, edu, bia = (client(u, f"{u}-password-long") for u in ("root", "ana", "edu", "bia"))
ACME = "07891234500014"
ACME2 = "0789123500001" + str((10 - sum(int(d) * (3 if i % 2 == 0 else 1)
                                             for i, d in enumerate(reversed("0789123500001"))) % 10) % 10)
ana.post("/portal/api/record", json={"key": "01", "value": ACME, "description": "Acme", "links": [
    {"linkType": "gs1:pip", "url": "https://acme.example.com/p", "hreflang": ["en"], "title": "t"}]}, headers=ORIGIN)

TXT = {}
domains.txt_records = lambda name: list(TXT.get(name, []))

# ================================================================== who manages which domains
r = ana.post("/portal/api/domains", json={"domain": "ID.Acme.Example.", "stem": "gs1/", "mode": "direct"}, headers=ORIGIN)
check("an organisation's administrator adds a domain (name tidied, stem with its slash)", r.status_code == 201
      and r.get_json()["item"]["domain"] == "id.acme.example" and r.get_json()["item"]["stem"] == "/gs1"
      and not r.get_json()["item"]["verified"], r.get_json())
item = r.get_json()["item"]
check("…with the TXT record to add", item["txtName"] == "_gs1resolver.id.acme.example"
      and re.fullmatch(r"gs1resolver-verify=[0-9a-f]{32}", item["txtValue"]), item)
check("an editor may not", edu.post("/portal/api/domains", json={"domain": "x.acme.example"}, headers=ORIGIN).status_code == 403
      and edu.get("/portal/api/domains").status_code == 403)
check("another organisation does not see it", bia.get("/portal/api/domains").get_json()["domains"] == [])
r = root.post("/portal/api/domains", json={"domain": "go.operator.example", "mode": "redirect"}, headers=ORIGIN)
check("a server administrator adds the operator's", r.status_code == 201, r.get_json())
listed = root.get("/portal/api/domains").get_json()
check("…and sees every domain with its organisation", listed["every"] and
      {d["domain"]: d.get("organisation") for d in listed["domains"]} == {"id.acme.example": "Acme Foods",
                                                                          "go.operator.example": None}, listed)
check("…but cannot change an organisation's", code(root.put("/portal/api/domains/id.acme.example",
      json={"stem": ""}, headers=ORIGIN)) == "domains.unknown")
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "Ticket 3"}, headers=ORIGIN)
listed = root.get("/portal/api/domains").get_json()
check("support access: the organisation's domains, read only", [d["domain"] for d in listed["domains"]]
      == ["id.acme.example"] and listed["readOnly"] and not listed["every"], listed)
r = root.post("/portal/api/domains", json={"domain": "z.acme.example"}, headers=ORIGIN)
check("…a change refused (403 domains.readOnly)", r.status_code == 403 and code(r) == "domains.readOnly", r.status_code)
root.delete("/portal/api/support", headers=ORIGIN)

# ================================================================== rules
for payload, expected in [({"domain": "localhost"}, "domains.nameInvalid"),
                          ({"domain": "192.168.0.1"}, "domains.nameInvalid"),
                          ({"domain": "acme"}, "domains.nameInvalid"),
                          ({"domain": "-x.acme.example"}, "domains.nameInvalid"),
                          ({"domain": "a b.example"}, "domains.nameInvalid"),
                          ({"domain": "id.example.org"}, "domains.installationName"),
                          ({"domain": "https://id.acme.example/gs1"}, "domains.exists"),
                          ({"domain": "y.acme.example", "stem": "/01"}, "domains.stemInvalid"),
                          ({"domain": "y.acme.example", "stem": "/a/b/c/d"}, "domains.stemInvalid"),
                          ({"domain": "y.acme.example", "stem": "/a b"}, "domains.stemInvalid"),
                          ({"domain": "y.acme.example", "mode": "proxy"}, "domains.modeInvalid")]:
    r = ana.post("/portal/api/domains", json=payload, headers=ORIGIN)
    check(f"refused: {payload} → {expected}", r.status_code == 422 and code(r) == expected, (r.status_code, code(r)))
# a stem the installation's proxy would give to the portal, the data entry API or the home page (ADR 0045)
reserved = {stem: code(ana.post("/portal/api/domains", json={"domain": "y.acme.example", "stem": stem}, headers=ORIGIN))
            for stem in ("/portal", "/api", "/apiary/x", "/swaggerui", "/home/x", "/.well-known", "/PORTAL", "/Api")}
check("refused: a stem whose first segment goes elsewhere at the proxy (/portal, /api…, /swaggerui, /home, /.well-known;"
      " any case) → domains.stemInvalid (ADR 0045)", set(reserved.values()) == {"domains.stemInvalid"}, reserved)


def stem_or_code(stem: str) -> str:
    try:
        return domains.clean_stem(stem)
    except users.UserError as error:
        return str(error)


kept = [stem_or_code(s) for s in ("/portalx", "/gs1/api", "/homes", "/my-api")]
check("…but the same words further in or longer are a stem like any other",
      kept == ["/portalx", "/gs1/api", "/homes", "/my-api"], kept)
r = bia.post("/portal/api/domains", json={"domain": "id.acme.example"}, headers=ORIGIN)
check("a claim does not reserve the name: another organisation claims it too (ADR 0035)", r.status_code == 201
      and not r.get_json()["item"]["verified"] and r.get_json()["item"]["domain"] == "id.acme.example", r.get_json())
claims = sorted(d["_id"] for d in store.col("domains").find({"name": "id.acme.example"}))
check("…each claim under its own key (the name and the scope); neither is the domain yet",
      claims == sorted([f"id.acme.example {acme['id']}", f"id.acme.example {beta['id']}"])
      and store.col("domains").find_one({"_id": "id.acme.example"}) is None, claims)
check("…each organisation sees its own claim only", [d["domain"] for d in bia.get("/portal/api/domains").get_json()["domains"]]
      == ["id.acme.example"] and [d["domain"] for d in ana.get("/portal/api/domains").get_json()["domains"]]
      == ["id.acme.example"])
check("…which the same organisation cannot claim twice", code(ana.post("/portal/api/domains",
      json={"domain": "id.acme.example"}, headers=ORIGIN)) == "domains.exists")
r = bia.get("/portal/api/domains").get_json()["domains"][0]
check("…a claim not verified is deleted after 7 days (shown on its card)", r["expiresAt"] and
      abs((store.parse_iso(r["expiresAt"]) - store.parse_iso(r["created"])).total_seconds() - 7 * 86400) < 5, r)
r = ana.post("/portal/api/domains", json={"domain": "açaí.acme.example"}, headers=ORIGIN)
check("an internationalised name is kept in Punycode", r.status_code == 201
      and r.get_json()["item"]["domain"] == "açaí.acme.example".encode("idna").decode(), r.get_json())
for n in range(8):
    ana.post("/portal/api/domains", json={"domain": f"d{n}.acme.example"}, headers=ORIGIN)
r = ana.post("/portal/api/domains", json={"domain": "eleven.acme.example"}, headers=ORIGIN)
check("at most 10 per organisation", code(r) == "domains.tooMany" and r.get_json()["params"]["max"] == 10, code(r))
for n in range(8):
    ana.delete(f"/portal/api/domains/d{n}.acme.example", headers=ORIGIN)

# ================================================================== proof by DNS
r = ana.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
check("verify without the TXT record: refused, with the record to add", code(r) == "domains.txtMissing"
      and r.get_json()["params"]["value"] == item["txtValue"], r.get_json())
TXT["_gs1resolver.id.acme.example"] = ["v=spf1 -all", item["txtValue"]]
r = ana.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
check("with it: verified", code(r) == "domains.verified" and r.get_json()["item"]["verified"]
      and r.get_json()["item"]["seenAt"], r.get_json())
check("…the first claim proved becomes the domain (key: the name; no expiry) and the other claims go",
      [(d["_id"], d.get("tenant"), "expiresAt" in d) for d in store.col("domains").find({"name": "id.acme.example"})]
      == [("id.acme.example", acme["id"], False)], list(store.col("domains").find({"name": "id.acme.example"})))
check("…then another organisation cannot claim it", code(bia.post("/portal/api/domains", json={"domain": "id.acme.example"},
                                                                 headers=ORIGIN)) == "domains.exists"
      and bia.get("/portal/api/domains").get_json()["domains"] == [])
TXT.clear()
r = ana.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
check("the record removed later: still verified (printed codes keep working)", r.status_code == 200
      and r.get_json()["item"]["verified"], r.get_json())
doc = store.col("domains").find_one({"_id": "id.acme.example"})
store.col("domains").update_one({"_id": "id.acme.example"}, {"$set": {"seenAt": doc["seenAt"] - timedelta(days=2)}})
check("the daily look again records nothing when the record is gone (2 days: not lapsed yet)",
      domains.recheck_all() == [] and store.col("domains").find_one({"_id": "id.acme.example"})["verified"]
      and "lapsedAt" not in store.col("domains").find_one({"_id": "id.acme.example"}))
TXT["_gs1resolver.id.acme.example"] = [item["txtValue"]]
check("…and when it was last seen when it is there", domains.recheck_all() == []
      and store.col("domains").find_one({"_id": "id.acme.example"})["seenAt"] > doc["seenAt"])
seen = store.col("domains").find_one({"_id": "id.acme.example"})["seenAt"]
TXT.clear()
domains.recheck_all()
check("…once a day", store.col("domains").find_one({"_id": "id.acme.example"})["seenAt"] == seen)
TXT["_gs1resolver.id.acme.example"] = [item["txtValue"]]
check("the look again is part of the worker's housekeeping (QR code and single sign-on domains)",
      portal.recheck_domains in portal.HOUSEKEEPING and domains.recheck_all not in portal.HOUSEKEEPING)

# ================================================================== defaults and labels
r = ana.put("/portal/api/domains/id.acme.example", json={"defaultFor": ["7895555"]}, headers=ORIGIN)
check("a default prefix must be the organisation's", code(r) == "domains.prefixOutside")
r = ana.put("/portal/api/domains/id.acme.example", json={"defaultFor": ["7891234"]}, headers=ORIGIN)
check("default for one of its prefixes", r.status_code == 200 and r.get_json()["item"]["defaultFor"] == ["7891234"])
ana.post("/portal/api/domains", json={"domain": "two.acme.example"}, headers=ORIGIN)
r = ana.put("/portal/api/domains/two.acme.example", json={"defaultFor": ["7891234"]}, headers=ORIGIN)
check("a prefix is the default of one domain at most", code(r) == "domains.prefixTaken"
      and r.get_json()["params"]["domain"] == "id.acme.example", r.get_json())
r = root.put("/portal/api/domains/go.operator.example", json={"defaultFor": ["7891234"]}, headers=ORIGIN)
check("the operator's default prefixes cannot be an organisation's", code(r) == "domains.prefixOutside")
cfg = ana.get("/portal/api/config").get_json()["domains"]
check("the configuration gives the label panel the verified domains only", cfg == {
    "installation": "https://id.example.org",
    "verified": [{"domain": "id.acme.example", "url": "https://id.acme.example/gs1", "defaultFor": ["7891234"]}]}, cfg)


def preview(c, value, **extra):
    r = c.post("/portal/api/digital-link", json={"key": "01", "value": value, **extra}, headers=ORIGIN)
    return r.get_json().get("uri") if r.status_code == 200 else (r.status_code, code(r))


check("the Digital Link of a record of a default prefix carries the domain and its stem",
      preview(ana, ACME) == f"https://id.acme.example/gs1/01/{ACME}", preview(ana, ACME))
check("…of another prefix, the installation's", preview(ana, ACME2) == f"https://id.example.org/01/{ACME2}")
check("…the installation's when chosen", preview(ana, ACME, domain="installation") == f"https://id.example.org/01/{ACME}")
check("…a verified domain chosen for any prefix of the organisation",
      preview(ana, ACME2, domain="id.acme.example") == f"https://id.acme.example/gs1/01/{ACME2}")
check("…a domain not verified: 422 domains.unusable", preview(ana, ACME, domain="two.acme.example")
      == (422, "domains.unusable"))
check("…another organisation's domain: 422", preview(bia, "07895555000017", domain="id.acme.example")
      == (422, "domains.unusable"))
check("…data attributes after the domain's path too", str(preview(ana, ACME, attributes=[]))
      .startswith("https://id.acme.example/gs1/"))
record = ana.get(f"/portal/api/record?key=01&value={ACME}").get_json()
check("the record's Digital Link uses its default domain", record["digitalLink"] == f"https://id.acme.example/gs1/01/{ACME}",
      record.get("digitalLink"))
r = ana.get(f"/portal/api/qrcode?key=01&value={ACME}&domain=id.acme.example")
check("the label with a domain", r.status_code == 200 and r.mimetype == "image/svg+xml")
r = ana.get(f"/portal/api/qrcode?key=01&value={ACME}&domain=nope.example")
check("…a domain the scope does not have: 422", r.status_code == 422 and code(r) == "domains.unusable")
long_qr = ana.get(f"/portal/api/qrcode?key=01&value={ACME}&version=1&domain=id.acme.example")
check("…the longer address is what the QR code holds (version 1 is too small for it)", long_qr.status_code == 422
      and code(long_qr) == "qr.tooSmall", code(long_qr))
key, _ = apikeys.create("Labels", ["labels:read", "records:read"], 30, [], acme["id"], "ana")
api = portal.app.test_client()
auth = {"Authorization": f"Bearer {key}"}
r = api.get(f"/portal/api/v1/records/01/{ACME}", headers=auth)
check("tenant API: the record's Digital Link on its default domain", r.get_json()["digitalLink"]
      == f"https://id.acme.example/gs1/01/{ACME}", r.get_json())
check("…labels take domain=", api.get(f"/portal/api/v1/labels/01/{ACME}?domain=installation", headers=auth).status_code == 200
      and api.get(f"/portal/api/v1/labels/01/{ACME}?domain=nope.example", headers=auth).status_code == 422)

# ================================================================== the check through the domain


class Answer:
    def __init__(self, status, headers=None, body=None):
        self.status_code, self.headers, self._body = status, headers or {}, body

    def json(self):
        return self._body


ANSWERS = {}


def probe(url):
    found = ANSWERS.get(url)
    if isinstance(found, Exception):
        raise found
    return found or Answer(404)


domains.probe = probe
ANSWERS["https://id.acme.example/.well-known/gs1resolver"] = Answer(200, {"Content-Type": "application/json"},
                                                                     {"resolverRoot": "https://id.acme.example/gs1"})
r = ana.post("/portal/api/domains/id.acme.example/check", json={}, headers=ORIGIN)
check("check of a direct domain: the description file answers", code(r) == "domains.checkOk"
      and r.get_json()["item"]["check"]["ok"], r.get_json())
ANSWERS["https://id.acme.example/.well-known/gs1resolver"] = Answer(200, {"Content-Type": "text/html"}, None)
r = ana.post("/portal/api/domains/id.acme.example/check", json={}, headers=ORIGIN)
check("…a page that is not this resolver's", code(r) == "domains.checkNotResolver", code(r))
ANSWERS["https://id.acme.example/.well-known/gs1resolver"] = requests.ConnectionError("refused")
r = ana.post("/portal/api/domains/id.acme.example/check", json={}, headers=ORIGIN)
check("…no answer", code(r) == "domains.checkUnreachable" and r.get_json()["params"]["detail"] == "ConnectionError")
ANSWERS["https://id.acme.example/.well-known/gs1resolver"] = PermissionError("private")
r = ana.post("/portal/api/domains/id.acme.example/check", json={}, headers=ORIGIN)
check("…a private address is not requested", code(r) == "domains.checkPrivate")
ana.put("/portal/api/domains/two.acme.example", json={"mode": "redirect", "stem": "/id"}, headers=ORIGIN)
expected = f"https://id.example.org/01/{ACME}?linkType=all"
ANSWERS[f"https://two.acme.example/id/01/{ACME}?linkType=all"] = Answer(308, {"Location": expected})
r = ana.post("/portal/api/domains/two.acme.example/check", json={}, headers=ORIGIN)
check("check of a redirecting domain: a code of the organisation redirected with its path and query",
      code(r) == "domains.checkOk", r.get_json())
ANSWERS[f"https://two.acme.example/id/01/{ACME}?linkType=all"] = Answer(302, {"Location": "https://id.example.org/"})
r = ana.post("/portal/api/domains/two.acme.example/check", json={}, headers=ORIGIN)
check("…a redirect that loses the path", code(r) == "domains.checkRedirect" and "302" in r.get_json()["params"]["detail"])
kept = {d["domain"]: d for d in ana.get("/portal/api/domains").get_json()["domains"]}["two.acme.example"]["check"]
check("…the last check is kept", kept and kept["problem"] == "domains.checkRedirect", kept)
saved_probe = domains.probe
del domains.probe
import importlib  # noqa: E402
fresh = importlib.reload(domains)
try:
    fresh.probe("https://127.0.0.1/x")
    refused = False
except PermissionError:
    refused = True
check("the real probe refuses a private address (the link checker's guard)", refused)
domains.probe, domains.txt_records = probe, (lambda name: list(TXT.get(name, [])))

# ================================================================== the certificate on the host (ADR 0009, section 7)
def card(c, name):
    return next((d for d in c.get("/portal/api/domains").get_json()["domains"] if d["domain"] == name), {})


hosts = store.col("domain_hosts")
cert = card(ana, "id.acme.example").get("certificate")
check("a verified domain pointing here: certificate pending until the server's task reports",
      cert and cert["state"] == "pending" and cert["until"] is None, cert)
check("…a domain redirected by the organisation's own server needs none here",
      card(ana, "two.acme.example").get("certificate") is None, card(ana, "two.acme.example"))
until = store.now() + timedelta(days=80)
hosts.insert_one({"_id": "id.acme.example", "state": "served", "checkedAt": store.now(), "attempts": 0,
                  "nextAttemptAt": None, "error": None, "certificateUntil": until})
cert = card(ana, "id.acme.example").get("certificate")
check("…served, with the certificate's end", cert and cert["state"] == "served" and cert["until"] == store.iso(until), cert)
nxt = store.now() + timedelta(minutes=20)
hosts.update_one({"_id": "id.acme.example"}, {"$set": {"state": "failed", "attempts": 3, "nextAttemptAt": nxt,
                                                        "error": "certificate", "certificateUntil": None}})
cert = card(ana, "id.acme.example").get("certificate")
check("…failed, with the reason, the attempts and the next attempt", cert and (cert["state"], cert["error"], cert["attempts"],
      cert["nextAttemptAt"]) == ("failed", "certificate", 3, store.iso(nxt)), cert)
hosts.update_one({"_id": "id.acme.example"}, {"$set": {"state": "whatever"}})
check("…a state the portal does not know reads as pending", card(ana, "id.acme.example")["certificate"]["state"] == "pending")
store.col("domains").insert_one({"_id": "new.acme.example", "tenant": acme["id"], "mode": "direct", "verified": False,
                                 "token": "x" * 32, "defaultFor": []})
hosts.insert_one({"_id": "new.acme.example", "state": "served"})
check("…none for a domain not verified, whatever the host says", card(ana, "new.acme.example").get("certificate") is None)
store.col("domains").delete_one({"_id": "new.acme.example"})
hosts.delete_one({"_id": "new.acme.example"})
page = root.get(f"/portal/api/organisation?id={acme['id']}").get_json()
check("the organisation's page shows the state too", any(d["domain"] == "id.acme.example" and d["certificate"]
                                                         for d in page["domains"]), page["domains"])
listing = root.get("/portal/api/domains").get_json()
check("the server's task never ran: late, for server administrators", listing["hostRun"] == {"at": None, "ok": False,
                                                                                             "late": True}, listing["hostRun"])
check("…not shown to an organisation's administrators", ana.get("/portal/api/domains").get_json()["hostRun"] is None)
store.set_setting("domains.hostRun", {"at": store.now() - timedelta(minutes=4), "ok": True})
run = root.get("/portal/api/domains").get_json()["hostRun"]
check("…ran 4 minutes ago: not late", run["late"] is False and run["ok"] is True and run["at"], run)
store.set_setting("domains.hostRun", {"at": store.now() - timedelta(minutes=16), "ok": True})
check("…16 minutes ago: late (it runs every 5)", root.get("/portal/api/domains").get_json()["hostRun"]["late"] is True)
hosts.insert_one({"_id": "two.acme.example", "state": "failed", "attempts": 1})

# ================================================================== removal and the journal
r = ana.delete("/portal/api/domains/two.acme.example", headers=ORIGIN)
check("removed", code(r) == "domains.removed" and store.col("domains").count_documents({"_id": "two.acme.example"}) == 0)
check("…with the host's report of it: added again, it starts over", hosts.count_documents({"_id": "two.acme.example"}) == 0)
actions = {e["action"] for e in store.col("journal").find({"tenant": acme["id"]})}
check("the journal: added, verified, changed, removed", {"domain-create", "domain-verify", "domain-update",
                                                         "domain-remove"} <= actions, actions)

# ================================================================== claims that expire, proofs that lapse (ADR 0035)
check("claims expire by a TTL index on expiresAt", ([("expiresAt", 1)], {"expireAfterSeconds": 0})
      in store.INDEXES["domains"] and ([("name", 1)], {}) in store.INDEXES["domains"])
bia.post("/portal/api/domains", json={"domain": "late.acme.example"}, headers=ORIGIN)
store.col("domains").update_one({"name": "late.acme.example"}, {"$set": {"expiresAt": store.now() - timedelta(seconds=1)}})
check("a claim whose time is up is neither listed nor found (before the TTL deletes it)",
      bia.get("/portal/api/domains").get_json()["domains"] == []
      and code(bia.post("/portal/api/domains/late.acme.example/verify", json={}, headers=ORIGIN)) == "domains.unknown")
past = store.now() - timedelta(seconds=1)
check("…also when the database has not deleted it yet (the TTL monitor runs about once a minute)",
      [d["_id"] for d in domains._live([{"_id": "a", "verified": False, "expiresAt": past}, {"_id": "b", "verified": True},
                                        {"_id": "c", "verified": False, "expiresAt": past + timedelta(days=1)}])]
      == ["b", "c"])
r = ana.post("/portal/api/domains", json={"domain": "late.acme.example"}, headers=ORIGIN)
r2 = bia.post("/portal/api/domains", json={"domain": "late.acme.example"}, headers=ORIGIN)
check("…and keeps nobody from claiming the name, its own organisation included", r.status_code == 201
      and r2.status_code == 201, (r.get_json(), r2.get_json()))
ana.delete("/portal/api/domains/late.acme.example", headers=ORIGIN)
bia.delete("/portal/api/domains/late.acme.example", headers=ORIGIN)
check("removing a claim leaves the others", store.col("domains").count_documents({"name": "late.acme.example"}) == 0)

lapse_doc = store.col("domains").find_one({"_id": "id.acme.example"})
hosts_col = store.col("domain_hosts")
hosts_col.replace_one({"_id": "id.acme.example"}, {"_id": "id.acme.example", "state": "served"}, upsert=True)
r = bia.post("/portal/api/domains", json={"domain": "id.acme.example"}, headers=ORIGIN)
check("a verified domain that has not lapsed cannot be claimed", code(r) == "domains.exists")
TXT.clear()
store.col("domains").update_one({"_id": "id.acme.example"}, {"$set": {"seenAt": store.now() - timedelta(days=6, hours=23)}})
check("the record missing for less than 7 days: not lapsed", domains.recheck_all() == []
      and "lapsedAt" not in store.col("domains").find_one({"_id": "id.acme.example"}))
store.col("domains").update_one({"_id": "id.acme.example"}, {"$set": {"seenAt": store.now() - timedelta(days=7, hours=1)}})
mails = []
real_send = portal.notify.send
portal.notify.send = lambda user, template, **params: mails.append((user, template, params)) or True
lapsed_count = portal.recheck_domains()
lapse_doc = store.col("domains").find_one({"_id": "id.acme.example"})
check("missing for 7 days at the daily look: lapsed (still verified: the resolver keeps serving it)",
      lapsed_count == 1 and lapse_doc.get("lapsedAt") and lapse_doc["verified"], lapse_doc)
event = store.col("journal").find_one({"action": "domain-lapsed"})
check("…journalled in the organisation's trail, by the housekeeping ('-')", event and event.get("tenant") == acme["id"]
      and event["user"] == "-" and event["detail"].startswith("id.acme.example record missing since ")
      and not event.get("byOperator"), event)
check("…and its administrators told (alert-domain-lapsed, with the record and the days)",
      [(u, t) for u, t, _ in mails] == [("ana", "alert-domain-lapsed")] and mails[0][2]["domain"] == "id.acme.example"
      and mails[0][2]["record"] == "_gs1resolver.id.acme.example" and mails[0][2]["days"] == 7
      and mails[0][2]["seen"].endswith(" UTC"), mails)
store.col("domains").update_one({"_id": "id.acme.example"}, {"$set": {"seenAt": lapse_doc["seenAt"] - timedelta(days=2)}})
check("…once (the next looks change nothing and tell nobody)", portal.recheck_domains() == 0 and len(mails) == 1
      and store.col("journal").count_documents({"action": "domain-lapsed"}) == 1)
portal.notify.send = real_send
item_lapsed = next(d for d in ana.get("/portal/api/domains").get_json()["domains"] if d["domain"] == "id.acme.example")
check("the screen shows when it lapsed", item_lapsed["lapsedAt"] and item_lapsed["verified"]
      and item_lapsed["expiresAt"] is None, item_lapsed)
check("a lapsed domain is no longer offered for labels: not the default, not in the label panel, not a choice",
      preview(ana, ACME) == f"https://id.example.org/01/{ACME}"
      and ana.get("/portal/api/config").get_json()["domains"]["verified"] == []
      and preview(ana, ACME, domain="id.acme.example") == (422, "domains.unusable"), preview(ana, ACME))
TXT["_gs1resolver.id.acme.example"] = [item["txtValue"]]
r = ana.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
check("the record published again and verified: no longer lapsed, journalled as verified again",
      r.status_code == 200 and not r.get_json()["item"]["lapsedAt"]
      and "lapsedAt" not in store.col("domains").find_one({"_id": "id.acme.example"})
      and preview(ana, ACME) == f"https://id.acme.example/gs1/01/{ACME}"
      and store.col("journal").count_documents({"action": "domain-verify", "tenant": acme["id"]}) == 2, r.get_json())
store.col("domains").update_one({"_id": "id.acme.example"}, {"$set": {"lapsedAt": store.now(),
                                                                      "seenAt": store.now() - timedelta(days=8)}})
domains.recheck_all()
check("…or seen again by the daily look", "lapsedAt" not in store.col("domains").find_one({"_id": "id.acme.example"}))
TXT.clear()
store.col("domains").update_one({"_id": "id.acme.example"}, {"$set": {"seenAt": store.now() - timedelta(days=8)}})
domains.recheck_all()
r = bia.post("/portal/api/domains", json={"domain": "id.acme.example"}, headers=ORIGIN)
check("a lapsed domain can be claimed by another organisation", r.status_code == 201, r.get_json())
bia_value = r.get_json()["item"]["txtValue"]
TXT["_gs1resolver.id.acme.example"] = [item["txtValue"]]
r = bia.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
check("…which proves it with its own record only", code(r) == "domains.txtMissing", r.get_json())
TXT["_gs1resolver.id.acme.example"] = [bia_value]
r = bia.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
taken = store.col("domains").find_one({"_id": "id.acme.example"})
check("…and takes it over: the domain is now the other organisation's, verified, not lapsed",
      code(r) == "domains.verified" and taken["tenant"] == beta["id"] and taken["verified"]
      and "lapsedAt" not in taken and store.col("domains").count_documents({"name": "id.acme.example"}) == 1, taken)
check("…the first organisation's domain and the host's report of it gone", "id.acme.example" not in
      [d["domain"] for d in ana.get("/portal/api/domains").get_json()["domains"]] and hosts_col.count_documents({"_id": "id.acme.example"}) == 0)
event = store.col("journal").find_one({"action": "domain-released"})
check("…journalled in the first organisation's trail", event and event.get("tenant") == acme["id"]
      and event["detail"] == "id.acme.example proved elsewhere", event)
r = ana.post("/portal/api/domains", json={"domain": "id.acme.example"}, headers=ORIGIN)
check("…and the first organisation cannot claim it back while it holds", code(r) == "domains.exists")
store.col("domains").insert_one({"_id": f"id.acme.example {acme['id']}", "name": "id.acme.example", "tenant": acme["id"],
                                 "mode": "direct", "stem": "", "defaultFor": [], "token": "c" * 32, "verified": False,
                                 "created": store.now(), "expiresAt": store.now() + timedelta(days=1)})
TXT["_gs1resolver.id.acme.example"] = ["gs1resolver-verify=" + "c" * 32]
r = ana.post("/portal/api/domains/id.acme.example/verify", json={}, headers=ORIGIN)
check("…a claim made before (kept by an earlier version) cannot take over a domain that has not lapsed",
      code(r) == "domains.exists" and store.col("domains").find_one({"_id": "id.acme.example"})["tenant"] == beta["id"])
hosts_col.replace_one({"_id": "id.acme.example"}, {"_id": "id.acme.example", "state": "served"}, upsert=True)
ana.delete("/portal/api/domains/id.acme.example", headers=ORIGIN)
check("…removing that claim leaves the domain and the host's report of it",
      store.col("domains").find_one({"_id": "id.acme.example"})["tenant"] == beta["id"]
      and hosts_col.count_documents({"_id": "id.acme.example"}) == 1)
bia.delete("/portal/api/domains/id.acme.example", headers=ORIGIN)

store.col("domains").insert_many([
    {"_id": "old.acme.example", "tenant": acme["id"], "mode": "direct", "stem": "", "defaultFor": [],
     "token": "a" * 32, "verified": False, "created": store.now()},
    {"_id": "kept.acme.example", "tenant": acme["id"], "mode": "direct", "stem": "", "defaultFor": [],
     "token": "b" * 32, "verified": True, "verifiedAt": store.now(), "created": store.now()}])
changed = domains.upgrade()
old = store.col("domains").find_one({"name": "old.acme.example"})
check("the upgrade: an unverified domain of an earlier version becomes a claim (7 days from now)", changed == 2
      and old["_id"] == f"old.acme.example {acme['id']}" and old["token"] == "a" * 32
      and abs((old["expiresAt"] - store.now()).total_seconds() - 7 * 86400) < 5
      and store.col("domains").find_one({"_id": "old.acme.example"}) is None, old)
check("…a verified one gets its name and keeps its key", store.col("domains").find_one(
      {"_id": "kept.acme.example"}).get("name") == "kept.acme.example")
check("…and a second run changes nothing", domains.upgrade() == 0)
check("…which the portal runs at start", "domains.upgrade()" in open(os.path.join(PORTAL, "app.py")).read())
store.col("domains").delete_many({"name": {"$in": ["old.acme.example", "kept.acme.example"]}})

# stems saved before the rule refused them (ADR 0045 §2.7, F-027's residual (3))
store.col("domains").insert_many([
    {"_id": "st1.acme.example", "name": "st1.acme.example", "tenant": acme["id"], "mode": "direct", "stem": "/portal",
     "defaultFor": [], "token": "d" * 32, "verified": True, "verifiedAt": store.now(), "created": store.now()},
    {"_id": "st2.example.org", "name": "st2.example.org", "tenant": None, "mode": "redirect", "stem": "/Api/x",
     "defaultFor": [], "token": "e" * 32, "verified": True, "verifiedAt": store.now(), "created": store.now()},
    {"_id": "st3.acme.example", "name": "st3.acme.example", "tenant": acme["id"], "mode": "direct", "stem": "/portalx",
     "defaultFor": [], "token": "f" * 32, "verified": True, "verifiedAt": store.now(), "created": store.now()}])
before = store.col("journal").count_documents({"action": "domain-update"})
retired = portal.retire_refused_stems()
stems = {d["_id"]: d["stem"] for d in store.col("domains").find({"_id": {"$regex": "^st[123]"}})}
check("a stem saved before the rule refused it is removed (/portal, /Api/x); an accepted one (/portalx) is kept",
      retired == 2 and stems == {"st1.acme.example": "", "st2.example.org": "", "st3.acme.example": "/portalx"}, stems)
check("…so the labels made from then on carry the domain alone",
      domains.base_url(store.col("domains").find_one({"_id": "st1.acme.example"})) == "https://st1.acme.example")
events = {e.get("tenant"): e for e in store.col("journal").find({"action": "domain-update",
                                                                 "detail": {"$regex": r"^st[123]\."}})}
check("…journalled in each scope's trail, by the housekeeping ('-'), naming the stem removed",
      set(events) == {acme["id"], None} and all(e["user"] == "-" and not e.get("byOperator") for e in events.values())
      and events[acme["id"]]["detail"].startswith("st1.acme.example stem=/portal removed")
      and events[None]["detail"].startswith("st2.example.org stem=/Api/x removed"), events)
check("…and a second run changes nothing", portal.retire_refused_stems() == 0
      and store.col("journal").count_documents({"action": "domain-update"}) == before + 2)
check("…which the worker's hourly housekeeping runs", portal.retire_refused_stems in portal.HOUSEKEEPING)
store.col("domains").update_one({"_id": "st1.acme.example"}, {"$set": {"stem": "/gs1"}})   # changed meanwhile


class StaleRead:
    """The domains collection, its find() answering with what it held before an administrator changed the stem."""
    def __init__(self, col):
        self.col = col

    def find(self, *args, **kwargs):
        return [{**d, "stem": "/portal"} if d["_id"] == "st1.acme.example" else d for d in self.col.find(*args, **kwargs)]

    def __getattr__(self, name):
        return getattr(self.col, name)


real_col = domains._col
domains._col = lambda: StaleRead(real_col())
try:
    stale = domains.retire_refused_stems()
finally:
    domains._col = real_col
check("…a stem an administrator changed after it was read is left as they saved it",
      stale == [] and store.col("domains").find_one({"_id": "st1.acme.example"})["stem"] == "/gs1", stale)
store.col("domains").delete_many({"_id": {"$regex": "^st[123]"}})

# ================================================================== texts
i18n = open(os.path.join(PORTAL, "static", "i18n.js"), encoding="utf-8").read()
codes = set(re.findall(r'"(domains\.[A-Za-z.]+)"', open(os.path.join(PORTAL, "domains.py")).read()
                       + open(os.path.join(PORTAL, "app.py")).read()))
codes |= {"menu.domains", "label.domain", "label.domainDefault", "domains.mode.direct", "domains.mode.redirect",
          "domains.cert.pending", "domains.cert.served", "domains.cert.failed", "domains.certPending", "domains.certServed",
          "domains.certServedUntil", "domains.certFailed", "domains.certError.certificate", "domains.certError.nginx",
          "domains.hostRun", "domains.hostRunLate", "domains.hostRunNever", "domains.lapsedBadge", "domains.lapsed",
          "domains.pendingUntil", "audit.action.domain-lapsed", "audit.action.domain-released"}
missing = sorted(c for c in codes if i18n.count(f'"{c}"') != 2)
check(f"every domains text in both languages ({len(codes)})", not missing, missing)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
