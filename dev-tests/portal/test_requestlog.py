"""
The log of resolver requests as the portal reads it (Documentation/adr/0006-resolver-request-log.md), through the
portal's Flask test client: who sees which events (organisations, the operator, a user's own prefixes, server
administrators, support access), the filters, pages and the CSV export, the daily aggregates the worker makes (time
zone, finished days, replacement, the lock, retention), the requests per day, and the log of the tenant API's calls;
the browser family and the approximate location in rows, filters, the CSV and the aggregates, and the retention set in
the portal, global and per organisation, with the housekeeping that applies it (ADR 0006, section 8). Events are
written straight into resolver_log.requests, as the resolver would.

Runs against mongomock unless PORTAL_DB_URI names a real MongoDB (the portal's user may only read resolver_log there,
so this program is not run on a real database).

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_requestlog.py
"""
import csv
import io
import json
import os
import re
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3397
sys.path[:0] = [HERE, PORTAL]

os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_ORIGIN="https://id.example.org", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_TIME_ZONE="America/Sao_Paulo")
os.environ["PORTAL_DB_URI"] = "mongomock://"
os.environ["PORTAL_DB_NAME"] = f"devtest_requestlog_{os.getpid()}"
os.environ["PORTAL_WORKER"] = "embedded"
for name in ("RESOLVER_LOG_DAYS", "PORTAL_STATS_DAYS", "PORTAL_MAIL_HOST"):
    os.environ.pop(name, None)

import mock_data_entry  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import journal  # noqa: E402
import requestlog  # noqa: E402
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


EVENTS = requestlog.events()
UTC = timezone.utc
NOW = datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def event(cp=None, ai="01", v=None, t=None, o="redirect", dev="mobile", **extra):
    doc = {"t": t or NOW - timedelta(minutes=5), "m": "GET", "f": "uri", "s": 307, "o": o, "dev": dev, "ms": 10}
    if cp:
        doc.update(ai=ai, v=v or ("0" + cp), cp=cp)
    doc["expiresAt"] = doc["t"] + timedelta(days=90)
    doc.update(extra)
    return EVENTS.insert_one(doc).inserted_id


acme = tenants.create("Acme Foods", ["7891234"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
users.create("leo", "leo-password-long", "reader", tenant=acme["id"], prefixes=["78912345"], must_change=False)
users.create("oto", "oto-password-long", "editor", must_change=False)
users.create("opa", "opa-password-long", "admin", prefixes=["9506"], must_change=False)   # an operator admin, limited
root = client("root", "root-password-long")
ana, leo, oto = client("ana", "ana-password-long"), client("leo", "leo-password-long"), client("oto", "oto-password-long")

ACME_IN = "7891234500017"          # inside leo's 78912345
ACME_OUT = "7891234100015"         # Acme, outside 78912345
OPER = "9506000134352"             # the operator's
OTHER = "7790001000014"            # the operator's too (no organisation holds 779)
ids = {
    "acme_in": event(ACME_IN, lang="pt-br", lt="pip", ns=["language"]),   # a leaflet in another language (ADR 0028)
    "acme_out": event(ACME_OUT, o="unknown", s=404),
    "oper": event(OPER, o="noLink", s=404),
    "other": event(OTHER, dev="desktop"),
    "probe": event(None, o="invalid", s=400, p="=HYPERLINK(\"http://x\")"),
    "bot": event(OPER, dev="automated"),
    # a GS1 code read wrong, whose value a person (or a probe) chose: /01/=HYPERLINK(...)
    "formula": EVENTS.insert_one({"t": NOW - timedelta(minutes=4), "m": "GET", "f": "uri", "s": 400, "o": "invalid",
                                  "dev": "mobile", "ai": "01", "v": "=HYPERLINK(\"http://x\")",
                                  "expiresAt": NOW + timedelta(days=90)}).inserted_id,
}


def seen(c, query=""):
    r = c.get("/portal/api/requests" + query)
    return r, {e["id"] for e in (r.get_json() or {}).get("events", [])}


def ids_of(*names):
    return {str(ids[n]) for n in names}


# ================================================================== who sees what
r, got = seen(root)
check("a server administrator sees the whole installation (automated requests hidden by default, and an event "
      "without a key recorded before ADR 0006 section 11)", got == ids_of("acme_in", "acme_out", "oper", "other", "formula"),
      got)
rows = {e["id"]: e for e in r.get_json()["events"]}
check("…with the organisation of each event", rows[str(ids["acme_in"])]["organisation"] == "Acme Foods"
      and rows[str(ids["oper"])]["organisation"] is None and r.get_json()["whole"] is True, rows[str(ids["acme_in"])])
_, got = seen(root, "?automated=1")
check("automated=1 shows automated requests too", str(ids["bot"]) in got, got)
r, got = seen(ana)
check("an organisation's administrator sees its events only", got == ids_of("acme_in", "acme_out"), got)
check("…without an organisation column", "organisation" not in r.get_json()["events"][0] and r.get_json()["whole"] is False,
      r.get_json()["events"][0])
_, got = seen(leo)
check("a user limited to a prefix sees that prefix's events only", got == ids_of("acme_in"), got)
_, got = seen(oto)
check("an operator user sees the operator's events (no organisation's, none without a key)", got == ids_of("oper", "other"), got)
opa = client("opa", "opa-password-long")
_, got = seen(opa)
check("a server administrator limited to a prefix sees the operator's events of that prefix only", got == ids_of("oper"), got)
check("support access: a server administrator sees the organisation's events only",
      root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "Ticket 7"}, headers=ORIGIN).status_code == 200
      and seen(root)[1] == ids_of("acme_in", "acme_out"), seen(root)[1])
root.delete("/portal/api/support", headers=ORIGIN)
row = rows[str(ids["acme_in"])]
check("an event's row: anchor, outcome, device, language, link type, time", row["anchor"] == "/01/0" + ACME_IN
      and row["outcome"] == "redirect" and row["device"] == "mobile" and row["language"] == "pt-br"
      and row["linkType"] == "pip" and row["ms"] == 10 and row["at"].endswith("Z"), row)
check("an event's row: the preferences not served (Resolution-Fallback, ADR 0028 section 6)",
      row["notServed"] == ["language"] and rows[str(ids["other"])]["notServed"] == [], (row, rows[str(ids["other"])]))

# a prefix moved to another organisation takes its history along
users.remove("opa")                                  # limited to 9506: a prefix cannot be given while he holds it
beta = tenants.create("Beta Ltd", ["9506"], "root")
_, got = seen(oto)
check("a prefix given to an organisation: its events leave the operator's view", got == ids_of("other"), got)
users.create("bea", "bea-password-long", "reader", tenant=beta["id"], must_change=False)
_, got = seen(client("bea", "bea-password-long"))
check("…and appear in the organisation's", got == ids_of("oper"), got)
users.remove("bea")
tenants.remove(beta["id"])
_, got = seen(oto)
check("…and come back when the organisation is removed", got == ids_of("oper", "other"), got)

# ================================================================== filters and pages
_, got = seen(root, "?outcome=notFound")
check("outcome=notFound: unknown codes and missing link types", got == ids_of("acme_out", "oper"), got)
_, got = seen(root, "?outcome=unknown")
check("outcome=unknown", got == ids_of("acme_out"), got)
_, got = seen(root, "?outcome=notServed")
check("outcome=notServed: answers that did not serve the language or market asked", got == ids_of("acme_in"), got)
_, got = seen(oto, "?outcome=notServed")
check("…within the account's scope (none of the operator's)", got == set(), got)
_, got = seen(root, "?device=desktop")
check("device=desktop", got == ids_of("other"), got)
_, got = seen(root, "?device=automated")
check("device=automated shows them without automated=1", got == ids_of("bot"), got)
_, got = seen(root, "?code=" + ACME_IN)
check("code: a GTIN-13 (the company part)", got == ids_of("acme_in"), got)
_, got = seen(root, "?code=0" + ACME_IN)
check("code: the GTIN-14", got == ids_of("acme_in"), got)
_, got = seen(root, "?code=7891234")
check("code: a GS1 Company Prefix", got == ids_of("acme_in", "acme_out"), got)
_, got = seen(root, "?code=/01/0" + OPER)
check("code: an anchor", got == ids_of("oper"), got)
_, got = seen(root, "?code=.%2A")
check("code: regular-expression characters are taken literally", got == set(), got)
for query, expected in [("?outcome=everything", "requests.badFilter"), ("?device=fridge", "requests.badFilter"),
                        ("?from=yesterday", "requests.badDate"), ("?limit=x", "requests.badFilter"),
                        ("?before=nonsense", "requests.badFilter")]:
    r = root.get("/portal/api/requests" + query)
    check(f"refused: {query} → {expected}", r.status_code == 422 and code(r) == expected, (r.status_code, r.get_json()))

# periods in the installation's time zone (America/Sao_Paulo, UTC-3)
day = date(2026, 3, 10)
early = event(OTHER, t=datetime(2026, 3, 11, 2, 30))         # 23:30 on the 10th in São Paulo
late = event(OTHER, t=datetime(2026, 3, 11, 3, 30))          # 00:30 on the 11th
_, got = seen(root, "?from=2026-03-10&to=2026-03-10")
check("from/to are days of PORTAL_TIME_ZONE: 02:30 UTC on the 11th belongs to the 10th", got == {str(early)}, got)
_, got = seen(root, "?from=2026-03-11&to=2026-03-11")
check("…and 03:30 UTC to the 11th", got == {str(late)}, got)

bulk = [event(OTHER, t=datetime(2026, 2, 1, 12, 0, 0) + timedelta(seconds=i // 2)) for i in range(7)]  # same seconds
pages, cursor, guard = [], "", 0
while guard < 10:
    r = root.get("/portal/api/requests?from=2026-02-01&to=2026-02-01&limit=3" + (f"&before={cursor}" if cursor else ""))
    data = r.get_json()
    pages.append([e["id"] for e in data["events"]])
    cursor = data["next"]
    guard += 1
    if not cursor:
        break
flat = [i for p in pages for i in p]
check("pages of 3: every event once, newest first, ties on the second kept apart",
      [len(p) for p in pages] == [3, 3, 1] and sorted(flat) == sorted(str(i) for i in bulk) and len(set(flat)) == 7
      and flat == [str(i) for i in sorted(bulk, key=lambda x: (EVENTS.find_one({"_id": x})["t"], x), reverse=True)], pages)

# ================================================================== CSV export
r = root.get("/portal/api/requests.csv")
text = r.get_data().decode("utf-8")
check("CSV: UTF-8 with BOM, ';', a header", r.status_code == 200 and text.startswith("﻿at;method;form")
      and r.mimetype == "text/csv", text[:80])
table = list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=";"))
probe_row = next((row for row in table if row and "HYPERLINK" in ";".join(row)), [])
check("CSV: a code's value cannot become a formula in Excel", any(c.startswith("'=HYPERLINK") for c in probe_row), probe_row)
check("CSV: a server administrator's export names the organisation", table[0][-1] == "organisation"
      and any(row[-1] == "Acme Foods" for row in table[1:]), table[0])
acme_line = next((row for row in table if row and row[table[0].index("value")] == "0" + ACME_IN), [])
check("CSV: a column notServed after level, 'language' for a leaflet in another language",
      table[0][table[0].index("level") + 1] == "notServed" and acme_line[table[0].index("notServed")] == "language",
      (table[0], acme_line))
check("CSV: the export is a journal event", any(e["action"] == "requests-export" and e["user"] == "root"
                                               for e in journal.search(limit=20)), journal.search(limit=3))
r = ana.get("/portal/api/requests.csv")
table = list(csv.reader(io.StringIO(r.get_data().decode("utf-8").lstrip("﻿")), delimiter=";"))
check("CSV of an organisation: its events only, no organisation column", len(table) == 3 and table[0][-1] == "path", table)

# ================================================================== aggregates
for collection in (EVENTS, requestlog.daily()):
    collection.delete_many({})
store.col("settings").delete_one({"_id": requestlog.SETTING_FINAL})
D1 = date(2026, 10, 1)
def at(day, hour, minute=0):            # a time of the installation's day, as stored (UTC)
    return datetime(day.year, day.month, day.day, hour, minute) + timedelta(hours=3)


for i in range(10):
    event(ACME_IN, t=at(D1, 9, i), ms=i + 1, lang="pt-br" if i < 7 else "en", lt="pip" if i == 0 else None)
event(ACME_IN, t=at(D1, 23, 50), o="unknown", s=404, dev="automated", ms=100)
event(OTHER, t=at(D1, 12), ms=50, f="compressed")
event(None, t=at(D1, 13), o="invalid", s=400, ms=1)
event(OTHER, t=at(D1 + timedelta(days=1), 0, 10), ms=5)          # the next day
counted = requestlog.aggregate(now=datetime.combine(D1 + timedelta(days=2), datetime.min.time(), UTC) + timedelta(hours=6))
check("the first run counts from the oldest event's day to today", counted == 3, counted)
doc = requestlog.daily().find_one({"_id": f"{D1.isoformat()}|01|0{ACME_IN}"}) or {}
check("a key's day: totals, automated, outcomes, devices, forms",
      doc.get("total") == 11 and doc.get("automated") == 1 and doc.get("outcome") == {"redirect": 10, "unknown": 1}
      and doc.get("device") == {"mobile": 10, "automated": 1} and doc.get("form") == {"uri": 11}
      and doc.get("cp") == ACME_IN, doc)
check("…languages and link types as lists, most frequent first", doc.get("language") == [["pt-br", 7], ["en", 3]]
      and doc.get("linkType") == [["pip", 1]], doc.get("language"))
check("…the time taken: sum and maximum", doc.get("ms") == 55 + 100 and doc.get("msMax") == 100, doc)
check("…the 23:50 event (02:50 UTC the next day) counted on its own day", doc.get("total") == 11, doc.get("total"))
whole = requestlog.daily().find_one({"_id": f"{D1.isoformat()}|*"}) or {}
check("the installation's day: every event, also those without a key, and the number of keys",
      whole.get("total") == 13 and whole.get("keys") == 2 and whole.get("outcome", {}).get("invalid") == 1
      and whole.get("form") == {"uri": 12, "compressed": 1} and "ai" not in whole, whole)
check("…percentiles of the time taken (nearest rank)", (whole.get("p50"), whole.get("p95"), whole.get("p99")) == (6, 100, 100),
      (whole.get("p50"), whole.get("p95"), whole.get("p99")))
check("…expiry: the day's end plus PORTAL_STATS_DAYS (800)",
      whole.get("expiresAt") == datetime(2026, 10, 2) + timedelta(days=800), whole.get("expiresAt"))
check("no document for an event without a key", requestlog.daily().count_documents({"day": D1.isoformat()}) == 3,
      list(requestlog.daily().find({"day": D1.isoformat()}, {"_id": 1})))
final = store.get_setting(requestlog.SETTING_FINAL)
check("finished days are recorded (06:00 local: yesterday is finished)", final == (D1 + timedelta(days=1)).isoformat(), final)

EVENTS.delete_many({"cp": OTHER, "t": {"$lt": at(D1 + timedelta(days=1), 0)}})
event(ACME_OUT, t=at(D1 + timedelta(days=2), 8))
counted = requestlog.aggregate(now=datetime.combine(D1 + timedelta(days=2), datetime.min.time(), UTC) + timedelta(hours=7))
check("a later run counts only the days not finished (today)", counted == 1, counted)
check("…a finished day is not counted again", requestlog.daily().find_one({"_id": f"{D1.isoformat()}|*"})["total"] == 13)
requestlog.count_day(D1)
check("counting a day again replaces it: keys no longer seen are removed",
      requestlog.daily().find_one({"_id": f"{D1.isoformat()}|01|0{OTHER}"}) is None
      and requestlog.daily().find_one({"_id": f"{D1.isoformat()}|*"})["total"] == 12, list(requestlog.daily().find({"day": D1.isoformat()}, {"_id": 1})))
store.set_setting(requestlog.SETTING_FINAL, None)
store.col("settings").delete_one({"_id": requestlog.SETTING_FINAL})
counted = requestlog.aggregate(now=datetime.combine(D1 + timedelta(days=3), datetime.min.time(), UTC) + timedelta(hours=3, minutes=5))
check("just after midnight, yesterday is not yet finished", store.get_setting(requestlog.SETTING_FINAL)
      == (D1 + timedelta(days=1)).isoformat(), store.get_setting(requestlog.SETTING_FINAL))
with store.lock("request-stats"):
    check("another replica holding the lock: the run is skipped", requestlog.aggregate() == 0)
os.environ["RESOLVER_LOG_DAYS"] = "0"
check("RESOLVER_LOG_DAYS=0: nothing is counted", requestlog.aggregate() == 0)
del os.environ["RESOLVER_LOG_DAYS"]
check("the worker's housekeeping runs the aggregates", requestlog.aggregate in portal.HOUSEKEEPING)
os.environ["PORTAL_TIME_ZONE"] = "Mars/Olympus"
check("an unknown time zone: UTC", str(requestlog.zone()) == "UTC")
os.environ["PORTAL_TIME_ZONE"] = "America/Sao_Paulo"

# ================================================================== requests per day
EVENTS.delete_many({})
requestlog.daily().delete_many({})
store.col("settings").delete_one({"_id": requestlog.SETTING_FINAL})
today = requestlog.today()
yesterday = today - timedelta(days=1)
start, _ = requestlog.day_bounds(yesterday)
for minutes, cp in [(60, ACME_IN), (61, ACME_IN), (62, OTHER)]:
    event(cp, t=start + timedelta(minutes=minutes))
event(ACME_IN, t=NOW - timedelta(seconds=30), o="unknown", s=404)
event(OTHER, t=NOW - timedelta(seconds=20), dev="automated")
requestlog.count_day(yesterday)
r = root.get("/portal/api/requests/daily?days=7")
days = (r.get_json() or {}).get("days", [])
check("per day: the last 7 days, oldest first, today included", [d["day"] for d in days]
      == [(today - timedelta(days=6 - i)).isoformat() for i in range(7)] and r.get_json()["timeZone"] == "America/Sao_Paulo",
      [d["day"] for d in days])
check("…yesterday from the aggregates, today from the raw events", days[-2]["total"] == 3 and days[-1]["total"] == 2
      and days[-1]["automated"] == 1 and days[-1]["outcome"].get("unknown") == 1, days[-2:])
days = ana.get("/portal/api/requests/daily?days=2").get_json()["days"]
check("…an organisation's days count its keys only", [d["total"] for d in days] == [2, 1], days)
days = oto.get("/portal/api/requests/daily?days=2").get_json()["days"]
check("…the operator's too", [d["total"] for d in days] == [1, 1], days)
check("days=x refused", code(root.get("/portal/api/requests/daily?days=x")) == "requests.badFilter")

# ================================================================== the tenant API's calls
r = ana.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:read"], "days": 30}, headers=ORIGIN)
key = (r.get_json() or {}).get("key", "")
key_id = key[3:15]
auth = {"Authorization": f"Bearer {key}"}
api_client = portal.app.test_client()
api_client.get("/portal/api/v1/", headers=auth)
api_client.get(f"/portal/api/v1/records/01/0{ACME_IN}?qualifiers=/10/SECRETBATCH", headers=auth)
api_client.get("/portal/api/v1/records")                                     # no key
calls = list(store.col("api_requests").find({}, {"_id": 0}).sort("t", 1))
calls = [c for c in calls if "key" in c] + [c for c in calls if "key" not in c]   # the counted minute sorts first
check("each call is recorded", len(calls) == 3, calls)
check("…with the key and its organisation", calls[0].get("key") == key_id and calls[0].get("tenant") == acme["id"]
      and calls[0].get("op") == "/portal/api/v1/" and calls[0].get("s") == 200 and calls[0].get("m") == "GET", calls[0])
check("…the route's template, never the record or the query string",
      calls[1].get("op") == "/portal/api/v1/records/<key>/<path:value>" and ACME_IN not in json.dumps(calls, default=str)
      and "SECRETBATCH" not in json.dumps(calls, default=str), calls[1])
check("…a call without a key: no key, its status", "key" not in calls[2] and calls[2].get("s") == 401, calls[2])
# ADR 0031 §2.2: calls without a valid key are counted, one document per minute, method, operation and status
check("…counted in the document of its minute (bucket, count, total time), not stored alone",
      calls[2].get("n") == 1 and calls[2].get("b", "").endswith("|GET|/portal/api/v1/records|401")
      and calls[2]["t"].second == 0 and calls[2]["t"].microsecond == 0 and "ms" in calls[2], calls[2])
_minute = calls[2]["t"]
store.col("api_requests").update_one({"b": calls[2]["b"]}, {"$set": {"ms": 0}})
for _ in range(4):
    api_client.get("/portal/api/v1/records")                                 # no key
api_client.get("/portal/api/v1/records", headers={"Authorization": "Bearer gk_unknown"})   # a key that is not valid
counted = list(store.col("api_requests").find({"key": {"$exists": False}}))
_total = sum(d["n"] for d in counted)
check("further calls without a valid key in that minute add to the same document",
      _total == 6 and len(counted) == len({d["t"] for d in counted}), counted)   # a new minute may have begun

check("…the key's secret appears nowhere", key[16:] not in json.dumps(calls, default=str))
r = ana.get("/portal/api/requests/api")
listed = (r.get_json() or {}).get("calls", [])
check("an organisation's administrator sees its calls with the key's name", [c["keyName"] for c in listed] == ["ERP", "ERP"]
      and listed[0]["operation"] == "/portal/api/v1/records/<key>/<path:value>", listed)
check("a user who is not an administrator cannot", leo.get("/portal/api/requests/api").status_code == 403)
listed = root.get("/portal/api/requests/api").get_json()["calls"]
check("a server administrator sees every call, with the organisation", len(listed) == 3
      and {c["organisation"] for c in listed} == {"Acme Foods", None}, listed)
_anon = [c for c in listed if not c["key"]]
check("…the counted minute as one row with its count and average time",
      len(_anon) == len(counted) and sum(c["count"] for c in _anon) == 6 and _anon[-1]["status"] == 401
      and _anon[-1]["ms"] == round(counted[0]["ms"] / counted[0]["n"])
      and all(c["count"] == 1 for c in listed if c["key"]), listed)
check("…the overview adds the counts up (requestlog.api_call_count)",
      requestlog.api_call_count({}) == 2 + 6 and requestlog.api_call_count({"s": {"$gte": 400}}) == 7,
      requestlog.api_call_count({}))
_ov = root.get("/portal/api/overview?days=7").get_json() or {}
_gov = ((_ov.get("governance") or {}).get("apiCalls")) or {}
check("…in the overview's governance tiles", _gov.get("calls") == 2 + 6 and _gov.get("refused") == 7, _gov)
_real_now = store.now
store.now = lambda: _minute + timedelta(minutes=1, seconds=5)
try:
    requestlog.record_api_call(None, "GET", "/portal/api/v1/records", 401, 7)
    requestlog.record_api_call(None, "GET", "/portal/api/v1/records", 429, 3)
    requestlog.record_api_call(None, "PUT", "/portal/api/v1/records", 401, 2)
finally:
    store.now = _real_now
_next = list(store.col("api_requests").find({"t": _minute + timedelta(minutes=1)}))
check("…the next minute, another status or another method: a document of its own",
      len(_next) == 3 and all(d["n"] == 1 for d in _next), _next)


class _RacingCalls:
    """api_requests as another replica makes the minute's document between our look and our insert."""
    def __init__(self, real):
        self.real, self.calls = real, []

    def update_one(self, query, change, upsert=False):
        self.calls.append(upsert)
        if upsert:
            from pymongo.errors import DuplicateKeyError
            self.real.update_one(query, change, upsert=True)
            raise DuplicateKeyError("E11000 duplicate key error")
        return self.real.update_one(query, change)


_racing = _RacingCalls(store.col("api_requests"))
_real_calls = requestlog.api_calls
requestlog.api_calls = lambda: _racing
try:
    requestlog.record_api_call(None, "DELETE", "/portal/api/v1/records", 401, 1)
finally:
    requestlog.api_calls = _real_calls
_raced = store.col("api_requests").find_one({"m": "DELETE", "key": {"$exists": False}})
check("…a replica that made the minute's document first: the call is added to it, not lost",
      _racing.calls == [True, False] and _raced and _raced["n"] == 2, (_racing.calls, _raced))
store.col("api_requests").delete_many({"t": {"$gte": _minute + timedelta(minutes=1)}})
store.col("api_requests").delete_many({"m": "DELETE"})
listed = root.get(f"/portal/api/requests/api?key={key_id}&limit=1").get_json()
check("filter by key, pages", len(listed["calls"]) == 1 and listed["next"], listed)
os.environ["RESOLVER_LOG_DAYS"] = "0"
api_client.get("/portal/api/v1/", headers=auth)
check("RESOLVER_LOG_DAYS=0: calls are not recorded", store.col("api_requests").count_documents({}) == 3)
api_client.get("/portal/api/v1/records")
check("…nor counted", requestlog.api_call_count({}) == 2 + 6)
del os.environ["RESOLVER_LOG_DAYS"]

# ================================================================== browser, location, retention (ADR 0006, section 8)
EVENTS.delete_many({})
requestlog.daily().delete_many({})
store.col("settings").delete_one({"_id": requestlog.SETTING_FINAL})
located = {
    "chrome": event(ACME_IN, br="chrome", c="BR", rg="Sao Paulo", ci="Campinas", ll=[-22.9, -47.1]),
    "safari": event(ACME_IN, br="safari", c="BR", rg="Sao Paulo", ci="Campinas", ll=[-22.9, -47.1]),
    "app": event(ACME_OUT, br="app", c="PT", rg="Lisbon", ci="Lisbon", ll=[38.7, -9.1]),
    "country": event(OPER, br="chrome", c="ZA"),
}
rows = {e["id"]: e for e in root.get("/portal/api/requests").get_json()["events"]}
row = rows.get(str(located["chrome"]), {})
check("a row: browser, region and city beside the country", (row.get("browser"), row.get("country"), row.get("region"),
                                                             row.get("city")) == ("chrome", "BR", "Sao Paulo", "Campinas"), row)
check("…a country alone", rows.get(str(located["country"]), {}).get("city") is None
      and rows.get(str(located["country"]), {}).get("country") == "ZA", rows.get(str(located["country"])))
_, found = seen(root, "?browser=chrome")
check("filter by browser", found == {str(located["chrome"]), str(located["country"])}, found)
_, found = seen(root, "?country=br")
check("filter by country (either case)", found == {str(located["chrome"]), str(located["safari"])}, found)
check("…an unknown browser or a malformed country refused", code(root.get("/portal/api/requests?browser=netscape"))
      == "requests.badFilter" and code(root.get("/portal/api/requests?country=BRA")) == "requests.badFilter")
_, found = seen(ana, "?country=PT")
check("…within the scope only", found == {str(located["app"])}, found)
check("…the city's position as latitude and longitude", (row.get("latitude"), row.get("longitude")) == (-22.9, -47.1)
      and rows.get(str(located["country"]), {}).get("latitude") is None, row)
EVENTS.insert_one({"t": NOW, "ai": "01", "v": "0" + OPER, "cp": OPER, "o": "redirect", "dev": "mobile", "br": "chrome"})
m = root.get("/portal/api/requests/places").get_json() or {}
check("the map: requests per country, most first, and the requests without a location counted apart",
      m.get("countries") == [["BR", 2], ["PT", 1], ["ZA", 1]] and m.get("total") == 5 and m.get("located") == 4, m)
check("…per place with the city's position, a country alone without one",
      m.get("places") == [{"country": "BR", "region": "Sao Paulo", "city": "Campinas", "position": [-22.9, -47.1], "requests": 2},
                          {"country": "PT", "region": "Lisbon", "city": "Lisbon", "position": [38.7, -9.1], "requests": 1},
                          {"country": "ZA", "region": None, "city": None, "position": None, "requests": 1}], m.get("places"))
# A probe a resolver before 23 October 2026 recorded with its first segment as the key (/wp-admin/setup-config.php)
probe = EVENTS.insert_one({"t": NOW, "ai": "wp-admin", "v": "setup-config.php", "o": "unknown", "s": 404,
                           "dev": "desktop", "br": "chrome", "c": "CN", "rg": "Beijing", "ci": "Beijing",
                           "ll": [39.9, 116.4]}).inserted_id
_, found = seen(root, "")
m = root.get("/portal/api/requests/places").get_json() or {}
check("an event whose key is no GS1 primary key (a probe recorded by an earlier resolver): not listed, not on the map",
      str(probe) not in found and len(found) == 5 and m.get("total") == 5 and "CN" not in dict(m.get("countries", [])),
      (found, m.get("countries")))
m = root.get(f"/portal/api/requests/places?tenant={acme['id']}").get_json() or {}
check("the map for the overview of one organisation chosen by a server administrator: its requests only",
      m.get("countries") == [["BR", 2], ["PT", 1]] and m.get("total") == 3 and m.get("whole") is False, m)
m = root.get("/portal/api/requests/places?tenant=operator").get_json() or {}
check("…of the operator", m.get("countries") == [["ZA", 1]] and m.get("total") == 2, m)
check("…an organisation that does not exist refused",
      code(root.get("/portal/api/requests/places?tenant=nobody")) == "tenants.unknown")
m = ana.get("/portal/api/requests/places?tenant=operator").get_json() or {}
check("…the choice ignored for anyone but a server administrator: their own scope",
      m.get("countries") == [["BR", 2], ["PT", 1]] and m.get("total") == 3, m)
EVENTS.delete_one({"_id": probe})
m = root.get("/portal/api/requests/places?browser=safari").get_json() or {}
check("…with the list's filters", m.get("countries") == [["BR", 1]] and m.get("total") == 1, m)
m = ana.get("/portal/api/requests/places").get_json() or {}
check("…within the scope only", m.get("countries") == [["BR", 2], ["PT", 1]] and m.get("whole") is False, m)
check("…a filter that cannot be read refused", code(root.get("/portal/api/requests/places?country=BRA")) == "requests.badFilter")
EVENTS.delete_one({"cp": OPER, "c": {"$exists": False}, "br": "chrome"})
text = root.get("/portal/api/requests.csv?browser=chrome").get_data().decode("utf-8").lstrip("\ufeff")
table = list(csv.reader(io.StringIO(text), delimiter=";"))
head = table[0]
check("CSV: browser, region, city and the city's position after the country",
      head[head.index("country"):head.index("country") + 6] == ["country", "browser", "region", "city", "latitude",
                                                                 "longitude"]
      and any(r[head.index("city")] == "Campinas" and r[head.index("latitude")] == "-22.9" for r in table[1:]), head)
# the local day of the events (event()'s default time, five minutes before NOW), not today() nor NOW's: a run that starts
# just before midnight local time ends on the next day, and one that starts in the first five minutes after it has its
# events on the day before (CI run 44978787931 at 03:03 UTC, 00:03 in PORTAL_TIME_ZONE)
NOW_DAY = (NOW - timedelta(minutes=5)).replace(tzinfo=UTC).astimezone(requestlog.zone()).date()
requestlog.count_day(NOW_DAY)
doc = requestlog.daily().find_one({"_id": f"{NOW_DAY.isoformat()}|01|0{ACME_IN}"}) or {}
check("aggregates: browsers, countries and places per key", doc.get("browser") == {"chrome": 1, "safari": 1}
      and doc.get("country") == {"BR": 2} and doc.get("place") == [["BR|Sao Paulo|Campinas", 2]], doc)
whole = requestlog.daily().find_one({"_id": f"{NOW_DAY.isoformat()}|*"}) or {}
check("…and for the installation", whole.get("browser") == {"chrome": 2, "safari": 1, "app": 1}
      and whole.get("country") == {"BR": 2, "PT": 1, "ZA": 1}
      and sorted(whole.get("place") or []) == [["BR|Sao Paulo|Campinas", 2], ["PT|Lisbon|Lisbon", 1]], whole)
usage = root.get("/portal/api/overview?days=7").get_json()["usage"]
check("the overview: browsers, countries and cities", usage.get("browser") == [["chrome", 2], ["app", 1], ["safari", 1]]
      and usage.get("country")[0] == ["BR", 2] and usage.get("place")[0] == ["BR|Sao Paulo|Campinas", 2], usage)
usage = ana.get("/portal/api/overview?days=7").get_json()["usage"]
check("…an organisation's own", dict(usage.get("country")) == {"BR": 2, "PT": 1}, usage.get("country"))
r = root.post("/portal/api/overview/export", json={"days": 7, "format": "csv",
                                                  "labels": {"requests.browser.chrome": "Chrome"}}, headers=ORIGIN)
text = r.get_data().decode("utf-8")
check("…in the overview's export", r.status_code == 200 and "Campinas, Sao Paulo, BR: 2" in text and "Chrome: 2" in text,
      text[:300])

# ------------------------------------------------------------------ retention
r = root.get("/portal/api/requests/retention")
ret = r.get_json() or {}
check("retention: the installation's days, its default (RESOLVER_LOG_DAYS) and the maximum",
      (ret.get("enabled"), ret.get("days"), ret.get("default"), ret.get("max")) == (True, 90, 90, 3650), ret)
acme_row = next((o for o in ret.get("organisations", []) if o["id"] == acme["id"]), {})
check("…a server administrator sets it and every organisation's", ret.get("canSetGlobal") is True
      and acme_row.get("editable") is True and acme_row.get("days") == 90 and acme_row.get("logDays") is None, ret)
check("…the space: the log's events (sizes when the database says them), an organisation's events",
      ret.get("space", {}).get("events") == 4 and acme_row.get("space", {}).get("events") == 3, (ret.get("space"), acme_row))
ret = ana.get("/portal/api/requests/retention").get_json()
check("an organisation's administrator: its own organisation only, editable, not the installation's",
      [o["id"] for o in ret["organisations"]] == [acme["id"]] and ret["organisations"][0]["editable"]
      and ret["canSetGlobal"] is False and ret["space"] is None, ret)
ret = leo.get("/portal/api/requests/retention").get_json()
check("a reader: the days that apply, nothing to manage", ret["organisations"] == [] and ret["scopeDays"] == 90, ret)
r = ana.put("/portal/api/requests/retention", json={"days": 30}, headers=ORIGIN)
check("an organisation's administrator cannot set the installation's", r.status_code == 403, r.status_code)
r = leo.put("/portal/api/requests/retention", json={"tenant": acme["id"], "days": 30}, headers=ORIGIN)
check("a reader cannot set its organisation's", r.status_code == 403, r.status_code)
for bad in (0, -5, "abc", 4000, True, 2.5):
    r = root.put("/portal/api/requests/retention", json={"days": bad}, headers=ORIGIN)
    check(f"the installation's days {bad!r} refused", r.status_code == 422 and code(r) == "requests.retentionInvalid"
          and r.get_json()["params"]["max"] == 3650, r.get_json())
r = root.put("/portal/api/requests/retention", json={"days": 120}, headers=ORIGIN)
check("a server administrator sets the installation's days", r.status_code == 200 and r.get_json()["days"] == 120
      and store.get_setting(requestlog.SETTING_DAYS) == 120, r.get_json())
check("…the operator's users see them", oto.get("/portal/api/config").get_json()["requestLog"]["days"] == 120)
r = ana.put("/portal/api/requests/retention", json={"tenant": acme["id"], "days": 200}, headers=ORIGIN)
check("an organisation cannot keep longer than the installation", r.status_code == 422
      and code(r) == "requests.retentionInvalid" and r.get_json()["params"]["max"] == 120, r.get_json())
r = ana.put("/portal/api/requests/retention", json={"tenant": acme["id"], "days": 30}, headers=ORIGIN)
check("its administrator sets fewer days", r.status_code == 200 and r.get_json()["days"] == 30
      and store.col("tenants").find_one({"_id": acme["id"]}).get("logDays") == 30, r.get_json())
check("…its users see them", leo.get("/portal/api/config").get_json()["requestLog"]["days"] == 30
      and ana.get("/portal/api/requests").get_json()["days"] == 30)
check("…the operator's do not", oto.get("/portal/api/config").get_json()["requestLog"]["days"] == 120)
r = ana.put("/portal/api/requests/retention", json={"tenant": "no-such", "days": 30}, headers=ORIGIN)
check("an unknown organisation: 404", r.status_code == 404, r.status_code)
other = tenants.create("Other Org", ["7790002"], "root")
r = ana.put("/portal/api/requests/retention", json={"tenant": other["id"], "days": 10}, headers=ORIGIN)
check("an administrator cannot set another organisation's", r.status_code == 403, r.status_code)
events_now = journal.search(limit=50)
check("each change is a journal event, in the organisation's trail and the operator's",
      any(e["action"] == "requestlog-retention" and e.get("tenant") == acme["id"] and e["detail"] == "days=30"
          for e in events_now)
      and any(e["action"] == "requestlog-retention" and not e.get("tenant") and e["detail"] == "global days=120"
              for e in events_now), [e for e in events_now if e["action"] == "requestlog-retention"])
root.put("/portal/api/requests/retention", json={"days": 20}, headers=ORIGIN)
ret = root.get("/portal/api/requests/retention").get_json()
acme_row = next(o for o in ret["organisations"] if o["id"] == acme["id"])
check("the installation's days lowered below an organisation's: the organisation keeps the installation's",
      acme_row["logDays"] == 30 and acme_row["days"] == 20 and leo.get("/portal/api/config").get_json()["requestLog"]["days"] == 20,
      acme_row)
r = root.put("/portal/api/requests/retention", json={"tenant": acme["id"], "days": None}, headers=ORIGIN)
check("an organisation's days removed: the installation's again", r.status_code == 200 and r.get_json()["days"] == 20
      and "logDays" not in store.col("tenants").find_one({"_id": acme["id"]}), r.get_json())
r = root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "checking the retention"}, headers=ORIGIN)
r = root.put("/portal/api/requests/retention", json={"tenant": acme["id"], "days": 10}, headers=ORIGIN)
check("support access is read only", r.status_code == 403, r.status_code)
root.delete("/portal/api/support", headers=ORIGIN)

# ------------------------------------------------------------------ the most space the log may use (section 9)
ret = root.get("/portal/api/requests/retention").get_json()
check("space limit: none by default; a server administrator is told the largest", ret.get("maxBytes") is None
      and ret.get("maxMegabytes") == 10_000_000 and "used" in ret.get("space", {}), ret)
ret = ana.get("/portal/api/requests/retention").get_json()
check("…an organisation's administrator is not", ret.get("maxBytes") is None and ret.get("maxMegabytes") is None, ret)
r = ana.put("/portal/api/requests/retention", json={"maxMegabytes": 500}, headers=ORIGIN)
check("…nor sets it", r.status_code == 403 and store.get_setting(requestlog.SETTING_MAX) is None, r.status_code)
for bad in (0, -1, "abc", 10_000_001, True, 2.5):
    r = root.put("/portal/api/requests/retention", json={"maxMegabytes": bad}, headers=ORIGIN)
    check(f"space limit {bad!r} refused", r.status_code == 422 and code(r) == "requests.spaceInvalid"
          and r.get_json()["params"]["max"] == 10_000_000, r.get_json())
days_before = store.get_setting(requestlog.SETTING_DAYS)
r = root.put("/portal/api/requests/retention", json={"maxMegabytes": "500"}, headers=ORIGIN)
check("a server administrator sets 500 MB", r.status_code == 200 and code(r) == "requests.spaceSaved"
      and r.get_json()["maxBytes"] == 500 * 1048576 and store.get_setting(requestlog.SETTING_MAX) == 500 * 1048576
      and root.get("/portal/api/requests/retention").get_json()["maxBytes"] == 500 * 1048576, r.get_json())
ret = ana.get("/portal/api/requests/retention").get_json()
check("…an organisation's administrator still does not see it", ret.get("maxBytes") is None, ret.get("maxBytes"))
check("…the days are left as they were", store.get_setting(requestlog.SETTING_DAYS) == days_before == 20, days_before)
r = root.put("/portal/api/requests/retention", json={"maxMegabytes": None}, headers=ORIGIN)
check("…removed: no limit", r.status_code == 200 and r.get_json()["maxBytes"] is None
      and store.get_setting(requestlog.SETTING_MAX) is None, r.get_json())
spaced = [e["detail"] for e in journal.search(limit=50) if e["action"] == "requestlog-space"]
check("…each change is a journal event", spaced[:2] == ["max=-", "max=500 MB"], spaced)

EVENTS.delete_many({})
trim = {n: event(OPER, t=NOW - timedelta(days=n)) for n in range(10, 0, -1)}
fake = {"count": 10, "storageSize": 10_000, "freeStorageSize": 0, "totalIndexSize": 0}
check("housekeeping without a limit: nothing deleted", requestlog.apply_size_limit(fake) == 0 and EVENTS.count_documents({}) == 10)
store.set_setting(requestlog.SETTING_MAX, 10_000)
check("…within the limit: nothing deleted", requestlog.apply_size_limit(fake) == 0 and EVENTS.count_documents({}) == 10)
store.set_setting(requestlog.SETTING_MAX, 8_000)
deleted = requestlog.apply_size_limit(fake)
left = sorted(n for n, i in trim.items() if EVENTS.find_one({"_id": i}))
check("…beyond it: the oldest deleted, down to 95 % of the limit (3 of 10 events of 1,000 bytes for 8,000)",
      deleted == 3 and left == list(range(1, 8)), (deleted, left))
check("…a journal event", any(e["action"] == "requestlog-trimmed" and e["detail"] == "events=3" for e in journal.search(limit=20)))
check("…the database without sizes (mongomock): nothing deleted", requestlog.apply_size_limit() == 0
      and EVENTS.count_documents({}) == 7)
with store.lock("request-size"):
    check("…another replica holding the lock: skipped", requestlog.apply_size_limit(fake) == 0)
check("…run by the worker's housekeeping, after the retention by days",
      portal.HOUSEKEEPING.index(requestlog.apply_size_limit) == portal.HOUSEKEEPING.index(requestlog.apply_retention) + 1)
store.col("settings").delete_one({"_id": requestlog.SETTING_MAX})

# ------------------------------------------------------------------ the housekeeping that applies it
EVENTS.delete_many({})
store.col("api_requests").delete_many({})
store.set_setting(requestlog.SETTING_DAYS, 60)
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"logDays": 30}})
old = {"acme40": event(ACME_IN, t=NOW - timedelta(days=40)), "acme20": event(ACME_OUT, t=NOW - timedelta(days=20)),
       "oper40": event(OPER, t=NOW - timedelta(days=40)), "oper70": event(OPER, t=NOW - timedelta(days=70)),
       "probe70": event(None, t=NOW - timedelta(days=70), o="invalid", s=400, p="/x")}
store.col("api_requests").insert_many([{"t": NOW - timedelta(days=40), "tenant": acme["id"], "op": "/a"},
                                       {"t": NOW - timedelta(days=40), "op": "/b"}])
deleted = requestlog.apply_retention()
left = {name for name, i in old.items() if EVENTS.find_one({"_id": i})}
check("housekeeping: an organisation's events older than its days deleted, the installation's older than its own",
      left == {"acme20", "oper40"} and deleted == 3, (left, deleted))
check("…and the tenant API's calls likewise", [c["op"] for c in store.col("api_requests").find()] == ["/b"],
      list(store.col("api_requests").find({}, {"_id": 0})))
store.set_setting(requestlog.SETTING_DAYS, 35)
requestlog.apply_retention()
check("…the installation's days shortened: its older events go at the next run",
      {name for name, i in old.items() if EVENTS.find_one({"_id": i})} == {"acme20"})
with store.lock("request-retention"):
    check("…another replica holding the lock: skipped", requestlog.apply_retention() == 0)
check("…run by the worker's housekeeping", requestlog.apply_retention in portal.HOUSEKEEPING)
key_doc = {"_id": "k1", "tenant": acme["id"]}
requestlog.record_api_call(key_doc, "GET", "/portal/api/v1/", 200, 3)
call = store.col("api_requests").find_one({"key": "k1"})
check("a tenant API call is kept its organisation's days", round((call["expiresAt"] - call["t"]).total_seconds() / 86400) == 30,
      call)
os.environ["RESOLVER_LOG_DAYS"] = "0"
check("RESOLVER_LOG_DAYS=0: nothing applied, nothing to set", requestlog.apply_retention() == 0
      and code(root.put("/portal/api/requests/retention", json={"days": 10}, headers=ORIGIN)) == "requests.retentionOff"
      and root.get("/portal/api/requests/retention").get_json()["enabled"] is False)
del os.environ["RESOLVER_LOG_DAYS"]
store.col("settings").delete_one({"_id": requestlog.SETTING_DAYS})
store.col("tenants").update_many({}, {"$unset": {"logDays": ""}})
tenants.remove(other["id"])
EVENTS.delete_many({})

# ================================================================== counted, not stored (ADR 0006, section 11)
import monitor  # noqa: E402
COUNTS = requestlog.counts()
for collection in (EVENTS, COUNTS, requestlog.daily()):
    collection.delete_many({})
for name in (requestlog.SETTING_FINAL, requestlog.SETTING_FOLDED):
    store.col("settings").delete_one({"_id": name})
D2 = date(2026, 9, 10)


def count(b, n, cp=None, ai="01", v=None, o="redirect", dev="automated", ms=0, longest=0, **extra):
    """A count as the resolver writes it: requests of one quarter of an hour (b, UTC) and one group."""
    doc = {"b": b, "n": n, "ms": ms, "msMax": longest, "o": o, "dev": dev, "f": "uri",
           "expiresAt": b + timedelta(days=90), **extra}
    if cp:
        doc.update(ai=ai, v=v or ("0" + cp), cp=cp)
    COUNTS.insert_one(doc)


event(ACME_IN, t=at(D2, 9), ms=4)                                          # a person's scan, stored
count(at(D2, 9, 15), 40, ACME_IN, ms=400, longest=30)                      # an automated client's 40 requests
count(at(D2, 10), 5, None, o="invalid", dev="mobile", ms=5, longest=2, br="safari")   # 5 without a key, a browser
count(at(D2 - timedelta(days=1), 23, 45), 7, ACME_IN)                      # 23:45 the day before
count(at(D2, 23, 45), 3, ACME_IN, o="unknown")                             # 23:45 local, 02:45 UTC the next day
requestlog.count_day(D2)
requestlog.count_day(D2 - timedelta(days=1))
doc = requestlog.daily().find_one({"_id": f"{D2.isoformat()}|01|0{ACME_IN}"}) or {}
check("a day counted with the requests counted, not stored: a key's total, automated, outcomes and times",
      doc.get("total") == 44 and doc.get("automated") == 43 and doc.get("outcome") == {"redirect": 41, "unknown": 3}
      and doc.get("ms") == 404 and doc.get("msMax") == 30, doc)
whole = requestlog.daily().find_one({"_id": f"{D2.isoformat()}|*"}) or {}
check("…the installation's day: the counts without a key too, with their devices and browsers",
      whole.get("total") == 49 and whole.get("outcome", {}).get("invalid") == 5 and whole.get("keys") == 1
      and whole.get("device") == {"mobile": 6, "automated": 43} and whole.get("browser") == {"safari": 5}, whole)
check("…the times' percentiles are the stored events' only", (whole.get("p50"), whole.get("p95")) == (4, 4),
      (whole.get("p50"), whole.get("p95")))
check("…a count of 23:45 the day before stays on that day",
      (requestlog.daily().find_one({"_id": f"{(D2 - timedelta(days=1)).isoformat()}|*"}) or {}).get("total") == 7)
moment = max(NOW - timedelta(minutes=5), requestlog.day_bounds(requestlog.today())[0])   # today, also at 00:01
quarter = moment.replace(minute=moment.minute // 15 * 15, second=0)
event(OTHER, t=moment)
count(quarter, 6, OTHER)
count(quarter, 2, ACME_IN, o="unknown")
days = root.get("/portal/api/requests/daily?days=1").get_json()["days"]
check("today's requests per day: the stored events and the counts", days[-1]["total"] == 9
      and days[-1]["automated"] == 8 and days[-1]["outcome"].get("unknown") == 2, days)
days = ana.get("/portal/api/requests/daily?days=1").get_json()["days"]
check("…an organisation's: its keys' counts only", days[-1]["total"] == 2, days)
found = requestlog.collect({}, True, requestlog.today(), requestlog.today())
check("…the overview's today (collect): the counts per key too", found["total"]["total"] == 9
      and found["keys"][("01", "0" + OTHER)]["total"] == 7 and found["keys"][("01", "0" + ACME_IN)]["automated"] == 2,
      (found["total"]["total"], {k: v["total"] for k, v in found["keys"].items()}))
spikes = monitor.spikes(NOW, [])
check("…the monitoring's 404s of the last hour count them", spikes["*"]["count"] == 2
      and spikes["*"]["codes"] == [["/01/0" + ACME_IN, 2]], spikes["*"])

# the events of before: deleted once their day is counted
for collection in (EVENTS, COUNTS):
    collection.delete_many({})
kept = event(ACME_IN, t=at(D2, 9))
event(OPER, t=at(D2, 10), dev="automated")
event(None, t=at(D2, 11), o="invalid", s=400, p="/wp-login.php")
EVENTS.update_one({"_id": event(None, t=at(D2, 11, 30), o="unknown", s=404, v="setup-config.php")},
                  {"$set": {"ai": "wp-admin"}})                # a probe recorded with a key that is none
later = event(OPER, t=at(D2 + timedelta(days=1), 9), dev="automated")
check("before any day is counted, nothing is deleted", requestlog.fold_noise() == 0 and EVENTS.count_documents({}) == 5)
store.set_setting(requestlog.SETTING_FINAL, D2.isoformat())
deleted = requestlog.fold_noise()
check("events of a counted day: the automated one, the one without a key and the one whose key is no primary key "
      "deleted, a person's kept", deleted == 3 and {d["_id"] for d in EVENTS.find({})} == {kept, later}, (deleted, list(EVENTS.find({}, {"t": 1}))))
check("…a journal event", any(e["action"] == "requestlog-folded" and e["detail"] == "events=3"
                             for e in journal.search(limit=20)))
check("…recorded how far it went: the end of the counted day",
      store.get_setting(requestlog.SETTING_FOLDED) == requestlog.day_bounds(D2)[1], store.get_setting(requestlog.SETTING_FOLDED))
event(OPER, t=at(D2, 12), dev="automated")          # written late into a day already gone through
check("…a later run looks only after it", requestlog.fold_noise() == 0 and EVENTS.count_documents({}) == 3)
store.set_setting(requestlog.SETTING_FINAL, (D2 + timedelta(days=1)).isoformat())
check("…the next counted day", requestlog.fold_noise() == 1 and later not in {d["_id"] for d in EVENTS.find({})})
with store.lock("request-fold"):
    check("another replica holding the lock: the run is skipped", requestlog.fold_noise() == 0)
check("the worker's housekeeping deletes them right after counting the days",
      portal.HOUSEKEEPING.index(requestlog.fold_noise) == portal.HOUSEKEEPING.index(requestlog.aggregate) + 1)
for collection in (EVENTS, COUNTS, requestlog.daily()):
    collection.delete_many({})
for name in (requestlog.SETTING_FINAL, requestlog.SETTING_FOLDED):
    store.col("settings").delete_one({"_id": name})
count(at(D2, 9), 12, ACME_IN)
counted = requestlog.aggregate(now=datetime.combine(D2 + timedelta(days=2), datetime.min.time(), UTC) + timedelta(hours=9))
check("a first run with counts only: from the oldest count's day",
      counted == 3 and (requestlog.daily().find_one({"_id": f"{D2.isoformat()}|*"}) or {}).get("total") == 12, counted)
for collection in (EVENTS, COUNTS, requestlog.daily()):
    collection.delete_many({})

# ================================================================== configuration and failures
cfg = ana.get("/portal/api/config").get_json()
check("configuration: the log's retention and the scope", cfg.get("requestLog") == {"days": 90, "whole": False}, cfg.get("requestLog"))
check("…a server administrator's view is the whole installation", root.get("/portal/api/config").get_json()["requestLog"]["whole"])
saved = requestlog.events


class Down:
    def find(self, *a, **k):
        from pymongo.errors import OperationFailure
        raise OperationFailure("not authorized on resolver_log", 13)
    aggregate = find


requestlog.events = lambda: Down()
r = root.get("/portal/api/requests")
check("the log cannot be read: 503 requests.unavailable", r.status_code == 503 and code(r) == "requests.unavailable", r.status_code)
requestlog.events = saved

i18n = open(os.path.join(PORTAL, "static", "i18n.js"), encoding="utf-8").read()
for message_code in ("requests.badDate", "requests.badFilter", "requests.unavailable", "requests.retentionInvalid",
                     "requests.retentionOff", "requests.retentionSaved", "audit.action.requestlog-retention",
                     "requests.spaceInvalid", "requests.spaceSaved", "audit.action.requestlog-space",
                     "audit.action.requestlog-trimmed", "audit.action.requestlog-folded", "requests.countedOnly"):
    check(f"{message_code} in both languages", i18n.count(f'"{message_code}"') == 2, i18n.count(f'"{message_code}"'))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
