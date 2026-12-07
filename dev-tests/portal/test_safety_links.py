#!/usr/bin/env python3
"""
Safety-critical links as a class, part one (Documentation/adr/0073-safety-critical-links.md, sections 2 and 3): every
change of a safety-critical link told to the organisation's administrators (the editor, a record deleted, the tenant
API, an import summarised), and the scheduled checks of their addresses (the frequency per organisation, the first
wait, two failures before an alert, the reminder, the message when they answer again, the daily budget, the
Resolution tab's data).

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued and the link checker answers from a table.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_safety_links.py
"""
import base64
import os
import sys
import tempfile
import threading
from datetime import timedelta

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3295
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_safety_links_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8295", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_API_RATE_PER_MINUTE="100000")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import apikeys  # noqa: E402
import linkcheck  # noqa: E402
import monitor  # noqa: E402
import safetylinks  # noqa: E402
import tenants  # noqa: E402
import worker  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8295"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


mails = []
portal.notify.send = lambda user, template, **params: mails.append((user, template, params)) or True
safetylinks.notify.send = portal.notify.send
monitor.notify.send = portal.notify.send


def told(template=None):
    out = [m for m in mails if template is None or m[1] == template]
    mails.clear()
    return out


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


def signed_in(name, password):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": password}, headers=ORIGIN)
    return client


def body(value, links, qualifiers=None):
    data = {"key": "01", "value": value, "description": "item",
            "links": [{"linkType": t, "url": u, "hreflang": [lang], "title": title} for t, u, lang, title in links]}
    if qualifiers:
        data["qualifiers"] = qualifiers
    return data


# ===================================================================================================== the class
check("the five types are recognised in any case, with or without gs1:, and only them",
      all(safetylinks.is_critical(t) for t in ("gs1:epil", "gs1:EPIL", "recallStatus", "gs1:recallstatus",
                                                "GS1:safetyInfo", "smpc", "gs1:eifu"))
      and not any(safetylinks.is_critical(t) for t in ("gs1:pip", "other:epil", "", None, "gs1:epilx")))
before = [{"linktype": "gs1:epil", "href": "https://a.example/old", "hreflang": ["en"], "title": "Leaflet"},
          {"linktype": "gs1:pip", "href": "https://a.example/pip", "hreflang": ["en"]},
          {"linktype": "gs1:smpc", "href": "https://a.example/smpc", "hreflang": ["en"]}]
after = [{"linktype": "gs1:epil", "href": "https://a.example/new", "hreflang": ["en"], "title": "Other title"},
         {"linktype": "gs1:pip", "href": "https://a.example/pip2", "hreflang": ["en"]},
         {"linktype": "gs1:recallStatus", "href": "https://a.example/recall", "hreflang": ["pt"]}]
found = safetylinks.changes(before, after)
check("a change: the address of a link kept, a link added, a link removed; another type's change is not one",
      [(c["change"], c["linktype"]) for c in found]
      == [("changed", "gs1:epil"), ("added", "gs1:recallStatus"), ("removed", "gs1:smpc")], found)
check("a title or the order of links is not a change; a link of another language is another link",
      safetylinks.changes(before, list(reversed([{**l, "title": "x"} for l in before]))) == []
      and [c["change"] for c in safetylinks.changes(before[:1], [{**before[0], "hreflang": ["pt"]}])]
      == ["removed", "added"])
check("each change in one line: + added, − removed, ~ before → after, with the type and the languages",
      [safetylinks.line(c) for c in found] == ["~ gs1:epil [en] https://a.example/old → https://a.example/new",
                                                "+ gs1:recallStatus [pt] https://a.example/recall",
                                                "− gs1:smpc [en] https://a.example/smpc"])

# ===================================================================================================== told
acme = tenants.create("Acme Foods", ["7891234"], "root")
beta = tenants.create("Beta Drinks", ["7898357"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("bob", "admin", beta["id"]),
                           ("root2", "admin", None)):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
eva = signed_in("eva", "eva-password-long")
A1 = gtin("7891234", 1)
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p", "en", "Page"),
                                                  ("gs1:epil", "https://acme.example/leaflet", "en", "Leaflet")]),
             headers=ORIGIN)
got = told()
check("editor: a record created with a patient leaflet tells the organisation's administrators (safety-link-changed): "
      "the record, who, when and the line; not its editors nor another organisation's",
      r.status_code in (200, 201) and [(u, t) for u, t, _ in got] == [("ana", "safety-link-changed")]
      and got[0][2]["record"] == f"/01/0{A1}" and got[0][2]["by"] == "eva"
      and got[0][2]["changes"] == "+ gs1:epil [en] https://acme.example/leaflet" and got[0][2]["at"], (r.get_json(), got))
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p2", "en", "Page"),
                                                  ("gs1:epil", "https://acme.example/leaflet", "en", "New title")]),
             headers=ORIGIN)
check("editor: a save that changes no safety-critical address tells nobody", r.status_code == 200 and told() == [],
      r.get_json())
eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p2", "en", "Page"),
                                              ("gs1:epil", "https://acme.example/leaflet-v2", "en", "Leaflet"),
                                              ("gs1:recallStatus", "https://acme.example/recall", "en", "Recall")]),
         headers=ORIGIN)
got = told()
check("editor: a changed address and an added recall status, in one message",
      len(got) == 1 and got[0][2]["changes"].splitlines()
      == ["~ gs1:epil [en] https://acme.example/leaflet → https://acme.example/leaflet-v2",
          "+ gs1:recallStatus [en] https://acme.example/recall"], got)
eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p2", "en", "Page"),
                                              ("gs1:epil", "https://acme.example/leaflet-v2", "en", "Leaflet")]),
         headers=ORIGIN)
check("editor: a recall status removed", [p["changes"] for _, _, p in told()]
      == ["− gs1:recallStatus [en] https://acme.example/recall"])
eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/b", "en", "Page"),
                                              ("gs1:safetyInfo", "https://acme.example/b-safety", "en", "Safety")],
                                         "/10/L1"), headers=ORIGIN)
got = told()
check("editor: a batch record names its qualifiers", [p["record"] for _, _, p in got] == [f"/01/0{A1}/10/L1"], got)
r = eva.delete(f"/portal/api/record?key=01&value={A1}&qualifiers=/10/L1", headers=ORIGIN)
got = told()
check("a record deleted removes its safety-critical links: told", r.status_code == 200
      and [p["changes"] for _, _, p in got] == ["− gs1:safetyInfo [en] https://acme.example/b-safety"],
      (r.get_json(), got))
root = signed_in("root", "root-password-long")
O1 = gtin("9506000", 77)
root.post("/portal/api/record", json=body(O1, [("gs1:pip", "https://op.example/p", "en", "Page"),
                                               ("gs1:smpc", "https://op.example/smpc", "en", "SmPC")]), headers=ORIGIN)
check("a code no organisation holds: the server administrators are told",
      sorted(u for u, t, _ in told()) == ["root", "root2"])
mail_failed = {"n": 0}
real_recipients = monitor.recipients
monitor.recipients = lambda tenant=None: (_ for _ in ()).throw(portal.PyMongoError("down"))
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/b", "en", "Page"),
                                                  ("gs1:epil", "https://acme.example/leaflet-v3", "en", "Leaflet")]),
             headers=ORIGIN)
monitor.recipients = real_recipients
check("a failure to tell never fails the save", r.status_code == 200 and told() == [], r.get_json())

full, key = apikeys.create("integration", ["records:write", "records:read"], 30, [], acme["id"], "ana")
api = portal.app.test_client()
A2 = gtin("7891234", 2)
r = api.put(f"/portal/api/v1/records/01/{A2}", json={"description": "api item", "links": [
    {"linkType": "gs1:pip", "url": "https://acme.example/api", "hreflang": ["en"], "title": "Page"},
    {"linkType": "gs1:eifu", "url": "https://acme.example/eifu", "hreflang": ["en"], "title": "IFU"}]},
    headers={"Authorization": f"Bearer {full}"})
got = told()
check("tenant API: a record written with instructions for use is told, by the key",
      r.status_code in (200, 201) and [(u, t) for u, t, _ in got] == [("ana", "safety-link-changed")]
      and got[0][2]["by"] == f"api:{key['_id']}" and "+ gs1:eifu" in got[0][2]["changes"], (r.status_code, got))

HEADER = "key;value;qualifiers;description;linkType;url;language\n"
rows = "".join(f"01;{gtin('7891234', n)};;Item {n};gs1:pip;https://acme.example/i/{n};en\n"
               f"01;{gtin('7891234', n)};;Item {n};gs1:epil;https://acme.example/l/{n};en\n" for n in range(10, 13))
rows += f"01;{gtin('7891234', 13)};;Item 13;gs1:pip;https://acme.example/i/13;en\n"
ana = signed_in("ana", "ana-password-long")
p = ana.post("/portal/api/import/preview", json={"filename": "x.csv", "content": base64.b64encode(
    (HEADER + rows).encode()).decode(), "labels": {}}).get_json()
ana.post("/portal/api/import/apply", json={"token": p.get("token")})
worker.Worker(portal.JOB_RUNNERS, "external").run_once()
got = told()
summaries = [g for g in got if g[1] == "safety-links-imported"]
check("an import: one summary per organisation to its administrators (safety-links-imported), the records with "
      "changes counted and listed, none one by one", [(u, t) for u, t, _ in summaries] == [("ana", "safety-links-imported")]
      and summaries[0][2]["count"] == 3 and len(summaries[0][2]["changes"].splitlines()) == 3
      and not [g for g in got if g[1] == "safety-link-changed"], got)
check("…each line names its record", summaries and all(line.startswith("/01/") and ": + gs1:epil" in line
                                                     for line in summaries[0][2]["changes"].splitlines()))
batch = [{"tenant": acme["id"], "record": f"/01/{n}", "changes": [{"change": "added", "linktype": "gs1:epil",
                                                                   "hreflang": ["en"], "context": [], "after": "u",
                                                                   "before": None}]} for n in range(60)]
safetylinks.tell_import(batch, "ana")
long = told()
check("…a long import lists the first 50 lines and how many more", long and long[0][2]["count"] == 60
      and len(long[0][2]["changes"].splitlines()) == 51 and long[0][2]["changes"].endswith("(+10)"))

# ===================================================================================================== the setting
check("the organisation's page: the scheduled checks, daily by default, never run yet",
      ana.get("/portal/api/organisation").get_json()["safetyChecks"]
      == {"frequency": "daily", "updated": None, "updatedBy": None, "lastRun": None, "count": 0, "failing": [],
          "waitingBudget": False, "editable": True})
r = ana.put("/portal/api/safety/checks", json={"tenant": beta["id"], "frequency": "off"}, headers=ORIGIN)
check("the setting: another organisation's is unknown to an organisation's administrator", r.status_code == 404
      and safetylinks.frequency(beta["id"])["frequency"] == "daily")
r = ana.put("/portal/api/safety/checks", json={"tenant": acme["id"], "frequency": "hourly"}, headers=ORIGIN)
check("the setting: daily, weekly or off only", r.status_code == 422 and code(r) == "safety.frequencyInvalid")
check("the setting: editors cannot change it", eva.put("/portal/api/safety/checks", json={
    "tenant": acme["id"], "frequency": "off"}, headers=ORIGIN).status_code == 403)
r = ana.put("/portal/api/safety/checks", json={"tenant": acme["id"], "frequency": "weekly"}, headers=ORIGIN)
check("the setting: weekly, by the organisation's administrator, journalled in its trail",
      r.status_code == 200 and code(r) == "safety.checksSaved" and r.get_json()["safetyChecks"]["frequency"] == "weekly"
      and r.get_json()["safetyChecks"]["updatedBy"] == "ana"
      and store.col("journal").find_one({"action": "safety-checks", "tenant": acme["id"], "detail": "frequency=weekly"}),
      r.get_json())
r = root.put("/portal/api/safety/checks", json={"tenant": "operator", "frequency": "daily"}, headers=ORIGIN)
check("the setting: a server administrator sets the operator's", r.status_code == 200
      and safetylinks.frequency(None)["updatedBy"] == "root")
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 9 check"}, headers=ORIGIN)
r = root.put("/portal/api/safety/checks", json={"tenant": acme["id"], "frequency": "off"}, headers=ORIGIN)
check("the setting: read only in support access", r.status_code == 403 and code(r) == "safety.readOnly"
      and root.get("/portal/api/organisation").get_json()["safetyChecks"]["editable"] is False)
root.delete("/portal/api/support", headers=ORIGIN)
told()                                                   # the support access's own message (ADR 0068)

# ===================================================================================================== the checks
answers = {}
calls = []


def fake_check(url):
    calls.append(url)
    ok = answers.get(url, True)
    return {"url": url, "ok": ok, "problem": None if ok else "linkcheck.httpError", "status": 200 if ok else 404,
            "finalUrl": url, "params": {} if ok else {"status": 404}}


linkcheck.check_url = fake_check
ana.put("/portal/api/safety/checks", json={"tenant": acme["id"], "frequency": "daily"}, headers=ORIGIN)
root.put("/portal/api/safety/checks", json={"tenant": beta["id"], "frequency": "off"}, headers=ORIGIN)
t0 = store.now()
out = safetylinks.scheduled_checks(portal.summary_with_links, now=t0)
check("checks: a scope seen for the first time is not checked at once", out == {} and calls == [], (out, calls))
check("…nor half an hour later", safetylinks.scheduled_checks(portal.summary_with_links, now=t0 + timedelta(minutes=30))
      == {} and calls == [])
t1 = t0 + timedelta(minutes=61)
answers["https://acme.example/l/10"] = False
out = safetylinks.scheduled_checks(portal.summary_with_links, now=t1)
acme_urls = {u for u in calls}
check("checks: an hour later every due scope is checked, only its safety-critical addresses (not other types), "
      "each once; an organisation that switched them off is not", "https://acme.example/l/10" in acme_urls
      and "https://acme.example/eifu" in acme_urls and "https://op.example/smpc" in acme_urls
      and not any("/i/" in u or u.endswith("/p2") for u in acme_urls) and len(calls) == len(set(calls))
      and set(out) == {acme["id"], "*"}, (out, sorted(calls)))
first_mails = told()
check("checks: a first failure raises no alert", out[acme["id"]] == 0 and first_mails == []
      and (store.col("alerts").find_one({"_id": f"safety:{acme['id']}"}) or {}).get("state") == "ok",
      (out, first_mails, store.col("alerts").find_one({"_id": f"safety:{acme['id']}"})))
calls.clear()
check("checks: not again before the day has passed",
      safetylinks.scheduled_checks(portal.summary_with_links, now=t1 + timedelta(hours=5)) == {} and calls == [])
t2 = t1 + timedelta(days=1)
out = safetylinks.scheduled_checks(portal.summary_with_links, now=t2)
got = told()
alert = store.col("alerts").find_one({"_id": f"safety:{acme['id']}"}) or {}
check("checks: the same address failing the next day raises the organisation's alert (alert-safety-links to its "
      "administrators: how many, the address, its problem and its records)",
      out[acme["id"]] == 1 and alert.get("state") == "alert" and [(u, t) for u, t, _ in got]
      == [("ana", "alert-safety-links")] and got[0][2]["count"] == 1
      and "https://acme.example/l/10 (linkcheck.httpError)" in got[0][2]["links"]
      and f"/01/0{gtin('7891234', 10)} gs1:epil" in got[0][2]["links"], (out, got))
view = ana.get("/portal/api/organisation").get_json()["safetyChecks"]
check("the Resolution tab: the last run, how many addresses, the failing one with its records",
      view["lastRun"] and view["count"] >= 4 and [f["url"] for f in view["failing"]] == ["https://acme.example/l/10"]
      and view["failing"][0]["records"] == [f"/01/0{gtin('7891234', 10)} gs1:epil"], view)
states = monitor.states(acme["id"], False)
check("the organisation's administrators see the alert among theirs (kind safety); another organisation's do not",
      [e["kind"] for e in states["active"]] == ["safety"]
      and not monitor.states(beta["id"], False)["active"]
      and [h["kind"] for h in monitor.history(acme["id"], False)] == ["safety"])
out = safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=1, minutes=1))
check("checks: still failing a day later: a reminder", [(u, t) for u, t, _ in told()] == [("ana", "alert-safety-links")])
answers.pop("https://acme.example/l/10")
safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=2, minutes=2))
check("checks: when every address answers again, the administrators are told (alert-safety-links-ok)",
      [(u, t) for u, t, _ in told()] == [("ana", "alert-safety-links-ok")]
      and store.col("alerts").find_one({"_id": f"safety:{acme['id']}"})["state"] == "ok")
ana.put("/portal/api/safety/checks", json={"tenant": acme["id"], "frequency": "weekly"}, headers=ORIGIN)
calls.clear()
safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=4))
check("checks: weekly waits seven days", not any("acme.example" in u for u in calls))
safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=9, minutes=3))
check("…and checks after them", any("acme.example" in u for u in calls))
os.environ["PORTAL_LINKCHECK_DAILY_LIMIT"] = "2"
calls.clear()
out = safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=20))
check("checks: a scope whose addresses exceed its daily budget of link checks waits, and the tab says so",
      out.get(acme["id"]) == "budget" and not any("acme.example" in u for u in calls)
      and ana.get("/portal/api/organisation").get_json()["safetyChecks"]["waitingBudget"] is True, out)
os.environ.pop("PORTAL_LINKCHECK_DAILY_LIMIT")
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"disabled": True}})
calls.clear()
safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=40))
check("checks: a disabled organisation is not checked", not any("acme.example" in u for u in calls))
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"disabled": False}})
store.col("safety_checks").update_one({"_id": "lock-test"}, {"$set": {}}, upsert=True)
with store.lock("safety-checks", hold_seconds=60, wait_seconds=0):
    check("checks: one replica at a time (another holding the lock: nothing)",
          safetylinks.scheduled_checks(portal.summary_with_links, now=t2 + timedelta(days=60)) == {})
check("the housekeeping runs the checks", portal.safety_checks in portal.HOUSEKEEPING)
check("the four messages are alerts (administrators may switch them off)",
      all(portal.notify.TEMPLATES[t] == "alerts" for t in ("safety-link-changed", "safety-links-imported",
                                                          "alert-safety-links", "alert-safety-links-ok")))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
