#!/usr/bin/env python3
"""
The daily check of recall walk-ups (Documentation/adr/0074-safety-critical-hosts-and-recall-walk-ups.md, section 3):
requests for gs1:recallStatus of the last 24 hours answered by a less specific record than the one asked for, found in
the request log per scope (each organisation, the operator's keys), the alert alert-recall-walkup to the scope's
administrators with the codes and batches, the daily reminder, alert-recall-walkup-ok when a day passes without any,
the scopes without a request log, the history and the Alerts screen, the Resolution tab's data.

Runs against mongomock with Flask's test client; messages are recorded instead of queued.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_recall_walkups.py
"""
import os
import sys
import tempfile
from datetime import timedelta

from pymongo.errors import PyMongoError

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
os.environ.update(DATA_ENTRY_URL="http://127.0.0.1:3297/api", SESSION_TOKEN="tok", PORTAL_CONFIG_DIR=CONFIG,
                  PORTAL_DB_NAME=f"devtest_recall_walkups_{os.getpid()}", PORTAL_ORIGIN="http://127.0.0.1:8297",
                  PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
os.environ.pop("PORTAL_MONITOR_MINUTES", None)
os.environ.pop("RESOLVER_LOG_DAYS", None)
sys.path[:0] = [HERE, PORTAL]

import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import monitor  # noqa: E402
import recallwalk  # noqa: E402
import requestlog  # noqa: E402
import tenants  # noqa: E402

ORIGIN = {"Origin": "http://127.0.0.1:8297"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


mails = []
monitor.notify.send = lambda user, template, **params: mails.append((user, template, params)) or True


def told():
    out = list(mails)
    mails.clear()
    return out


def signed_in(name, password):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": password}, headers=ORIGIN)
    return client


# ===================================================================================================== a walk-up
check("a walk-up: a batch answered by the key's record, or a batch and variant by the variant's",
      recallwalk.walked({"10": "B43"}, "") and recallwalk.walked({"22": "V1", "10": "B44"}, "/22/V1")
      and recallwalk.walked({"10": "C78", "21": None}, "/10/C78"))
check("not a walk-up: the batch's own record, a serial number's record (it covers its batch: Resolution-Match), a "
      "request without qualifiers",
      not recallwalk.walked({"10": "B43"}, "/10/B43") and not recallwalk.walked({"10": "B", "21": None}, "/21/*")
      and not recallwalk.walked({}, "") and not recallwalk.walked(None, None))
check("the AIs of a stored level", recallwalk.level_ais("/10/L1/21/*") == ["10", "21"] and recallwalk.level_ais("") == [])

# ===================================================================================================== the request log
acme = tenants.create("Acme Pharma", ["7891234"], "root")
beta = tenants.create("Beta Devices", ["7898357"], "root")
gamma = tenants.create("Gamma Labs", ["7899999"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("bob", "admin", beta["id"]),
                           ("gil", "admin", gamma["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
store.col("tenants").update_one({"_id": gamma["id"]}, {"$set": {"disabled": True}})
EVENTS = requestlog.events()
NOW = store.now().replace(microsecond=0)
A, B, OP, G = "07891234000014", "07898357000017", "09506000134352", "07899999000013"


def asked(value, q, lvl, n=1, lt="recallStatus", o="redirect", hours_ago=1.0, at=None):
    """n events of a request for the link type lt of /01/<value> with the key qualifiers q, answered at the level lvl."""
    doc = {"t": (at or NOW) - timedelta(hours=hours_ago), "m": "GET", "f": "uri", "s": 307, "ai": "01", "v": value,
           "cp": value[1:], "lt": lt, "o": o, "dev": "mobile", "expiresAt": NOW + timedelta(days=90)}
    if q is not None:
        doc["q"] = q
    if lvl is not None:
        doc["lvl"] = lvl
    EVENTS.insert_many([dict(doc) for _ in range(n)])


asked(A, {"10": "B43"}, "", n=6)                                  # a batch with no record: the product's answered
asked(A, {"10": "B43"}, "", n=3, lt="gs1:RECALLSTATUS")           # the link type in any case, with the prefix
asked(A, {"22": "V1", "10": "B44"}, "/22/V1", n=3, o="choice")    # a choice of the variant's level
asked(A, {"10": "C78", "21": None}, "/10/C78", n=2)               # a serial number answered by its batch's record
asked(A, {"10": "B43"}, "", n=4, lt="pip")                         # another link type
asked(A, {"10": "B43"}, "", n=4, lt="gs1:recallStatusX")           # not the link type
asked(A, {"10": "B45"}, "/10/B45", n=5)                            # the batch's own record: exact
asked(A, {"10": "B46", "21": None}, "/21/*", n=5)                  # the serial number's record: exact
asked(A, {"10": "B47"}, "", n=5, o="withheld")                     # the strict mode answered 404
asked(A, {"10": "B48"}, "", n=5, hours_ago=25)                     # more than 24 hours ago
asked(A, {"10": "B49"}, None, n=5)                                 # an older resolver: no level kept
asked(A, None, "", n=5)                                            # no qualifiers asked
asked(B, {"10": "X1"}, "", n=2)                                     # another organisation
asked(OP, {"10": "OP1"}, "", n=1)                                   # a code no organisation holds
asked(G, {"10": "G1"}, "", n=7)                                     # a disabled organisation's
found = recallwalk.find(NOW, tenants.load())
check("found per scope: the organisation's walk-ups only (link type in any case, with or without gs1:, a redirect or "
      "a choice, the last 24 hours), most requested first, with the level that answered",
      found[acme["id"]] == {"count": 14, "groups": [
          {"code": f"/01/{A}/10/B43", "level": f"/01/{A}", "requests": 9},
          {"code": f"/01/{A}/22/V1/10/B44", "level": f"/01/{A}/22/V1", "requests": 3},
          {"code": f"/01/{A}/10/C78/21/*", "level": f"/01/{A}/10/C78", "requests": 2}]}, found.get(acme["id"]))
check("…another organisation's and the operator's (\"*\": codes no organisation holds) kept apart",
      found[beta["id"]]["count"] == 2 and found["*"]["groups"] == [
          {"code": f"/01/{OP}/10/OP1", "level": f"/01/{OP}", "requests": 1}], (found.get(beta["id"]), found.get("*")))

# ===================================================================================================== the alert
out = recallwalk.run(NOW)
got = told()
by = {(u, t): p for u, t, p in got}
check("the daily check: an alert to each scope's administrators (alert-recall-walkup), the operator's to the server "
      "administrators; not to editors, nor for a disabled organisation",
      sorted((u, t) for u, t, _ in got) == [("ana", "alert-recall-walkup"), ("bob", "alert-recall-walkup"),
                                            ("root", "alert-recall-walkup")]
      and out == {f"recallwalk:{acme['id']}": "alert", f"recallwalk:{beta['id']}": "alert", "recallwalk:*": "alert"},
      (out, got))
check("…how many requests and the codes and batches, each with its number of requests and the record that answered",
      by[("ana", "alert-recall-walkup")]["count"] == 14 and by[("ana", "alert-recall-walkup")]["codes"].splitlines()
      == [f"  /01/{A}/10/B43  (9) → /01/{A}", f"  /01/{A}/22/V1/10/B44  (3) → /01/{A}/22/V1",
          f"  /01/{A}/10/C78/21/*  (2) → /01/{A}/10/C78"] and by[("ana", "alert-recall-walkup")]["since"],
      by.get(("ana", "alert-recall-walkup")))
check("…a disabled organisation is not checked", store.col("alerts").find_one({"_id": f"recallwalk:{gamma['id']}"})
      is None)
checked = store.col("alerts").find_one({"_id": f"recallwalk:{acme['id']}"})["checkedAt"]
check("not again before the day has passed", recallwalk.run(NOW + timedelta(hours=5)) == {} and told() == []
      and store.col("alerts").find_one({"_id": f"recallwalk:{acme['id']}"})["checkedAt"] == checked)
ana, bob, root = (signed_in(n, f"{n}-password-long") for n in ("ana", "bob", "root"))
view = ana.get("/portal/api/organisation").get_json()["recallWalkups"]
check("the Resolution tab: the last check, its state, the requests, the codes and batches, the groups, a request log "
      "kept", view["checkedAt"] and view["state"] == "alert" and view["count"] == 14 and view["codes"] == 3
      and [g["code"] for g in view["groups"]] == [f"/01/{A}/10/B43", f"/01/{A}/22/V1/10/B44", f"/01/{A}/10/C78/21/*"]
      and view["noLog"] is False, view)
check("…the operator's for a server administrator", root.get("/portal/api/organisation").get_json()["recallWalkups"]
      ["groups"] == [{"code": f"/01/{OP}/10/OP1", "level": f"/01/{OP}", "requests": 1}])
active = monitor.states(acme["id"], False)["active"]
check("the organisation's administrators see the alert among theirs (kind recallwalk, the count for the overview); "
      "another organisation's see only their own",
      [(e["kind"], e["detail"]["count"]) for e in active] == [("recallwalk", 14)]
      and [e["id"] for e in monitor.states(beta["id"], False)["active"]] == [f"recallwalk:{beta['id']}"]
      and [h["kind"] for h in monitor.history(acme["id"], False)] == ["recallwalk"])
r = ana.get("/portal/api/alerts?kind=recallwalk")
check("the Alerts screen filters by the kind recallwalk (and safety, ADR 0073)", r.status_code == 200
      and [a["check"] for a in r.get_json()["alerts"]] == [f"recallwalk:{acme['id']}"]
      and "recallwalk" in r.get_json()["kinds"] and "safety" in r.get_json()["kinds"]
      and ana.get("/portal/api/alerts?kind=safety").status_code == 200, r.get_json())

DAY2 = NOW + timedelta(days=1, minutes=1)
asked(A, {"10": "B43"}, "", n=2, at=DAY2)
out = recallwalk.run(DAY2)
got = told()
check("a day later, still walk-ups: a reminder to the administrators, with the day's requests; a scope without any "
      "now is resolved (alert-recall-walkup-ok)",
      sorted((u, t) for u, t, _ in got) == [("ana", "alert-recall-walkup"), ("bob", "alert-recall-walkup-ok"),
                                            ("root", "alert-recall-walkup-ok")]
      and out[f"recallwalk:{acme['id']}"] == "reminder"
      and next(p for u, t, p in got if u == "ana")["codes"] == f"  /01/{A}/10/B43  (2) → /01/{A}", (out, got))
check("…the resolved alert ends in the history", monitor.history(beta["id"], False)[0]["endedAs"] == "ok"
      and store.col("alerts").find_one({"_id": f"recallwalk:{beta['id']}"})["state"] == "ok")

# ===================================================================================================== no data
DAY3 = DAY2 + timedelta(days=1, minutes=1)
asked(A, {"10": "B43"}, "", n=2, at=DAY3)
os.environ["RESOLVER_LOG_DAYS"] = "0"
out = recallwalk.run(DAY3)
view = ana.get("/portal/api/organisation").get_json()["recallWalkups"]
check("no request log kept (retention 0): nothing to say, the alert neither reminded nor resolved, and the tab says so",
      out == {} and told() == [] and store.col("alerts").find_one({"_id": f"recallwalk:{acme['id']}"})["state"]
      == "unknown" and view["state"] == "unknown" and view["noLog"] is True and view["groups"] == [], (out, view))
os.environ.pop("RESOLVER_LOG_DAYS")
DAY4 = DAY3 + timedelta(days=1, minutes=1)
real_events = requestlog.events


class Unreadable:
    def aggregate(self, *args, **kwargs):
        raise PyMongoError("not authorised")


requestlog.events = lambda: Unreadable()
out = recallwalk.run(DAY4)
requestlog.events = real_events
check("a request log that cannot be read: nothing to say either (unknown), no message",
      out == {} and told() == [] and store.col("alerts").find_one({"_id": "recallwalk:*"})["state"] == "unknown"
      and ana.get("/portal/api/organisation").get_json()["recallWalkups"]["noLog"] is False)

# ===================================================================================================== many codes
DAY5 = DAY4 + timedelta(days=1, minutes=1)
for i in range(25):
    asked(A, {"10": f"M{i:02d}"}, "", n=1 + (i == 7), at=DAY5)
out = recallwalk.run(DAY5)
message = next(p for u, t, p in told() if u == "ana")
detail = store.col("alerts").find_one({"_id": f"recallwalk:{acme['id']}"})["detail"]
check("many codes: the first 20 in the message and on the tab, the most requested first, how many more said",
      message["count"] == 26 and len(message["codes"].splitlines()) == 21 and message["codes"].splitlines()[-1]
      == "  (+5)" and message["codes"].startswith(f"  /01/{A}/10/M07  (2)") and detail["codes"] == 25
      and len(detail["groups"]) == 20, (message, detail))

# ===================================================================================================== the task
DAY6 = DAY5 + timedelta(days=1, minutes=1)
with store.lock("recall-walkups", hold_seconds=60, wait_seconds=0):
    check("one replica at a time (another holding the lock: nothing)", recallwalk.run(DAY6) == {})
os.environ["PORTAL_MONITOR_MINUTES"] = "0"
check("monitoring off: no check", recallwalk.run(DAY6) == {}
      and store.col("alerts").find_one({"_id": "recallwalk:*"})["checkedAt"] < DAY6)
os.environ.pop("PORTAL_MONITOR_MINUTES")
check("the monitoring task runs it", recallwalk.run in portal.MONITORING)
check("the two messages are alerts (administrators may switch them off)",
      all(portal.notify.TEMPLATES[t] == "alerts" for t in ("alert-recall-walkup", "alert-recall-walkup-ok")))
check("an editor does not see the organisation's page", signed_in("eva", "eva-password-long").get(
    "/portal/api/organisation").status_code == 403)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
