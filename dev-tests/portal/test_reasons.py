#!/usr/bin/env python3
"""
A reason for change on safety-critical links (Documentation/adr/0075-reason-for-change-and-signature.md, section 2):
the setting per organisation (off by default, read only in support access, journalled), the reason cleaned and limited,
required for a write that changes a safety-critical link from every way in (the editor and the key's own record saved
with it, a record deleted, an import, the tenant API) and only then, kept in the journal event (the audit trail, its
search and CSV, the record's history), kept by a change held for approval and written with it.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_reasons.py
"""
import base64
import os
import sys
import tempfile
import threading

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3296
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_reasons_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8296", PORTAL_COOKIE_SECURE="false",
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
import approvals  # noqa: E402
import reasons  # noqa: E402
import tenants  # noqa: E402
import worker  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8296"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


portal.notify.send = lambda user, template, **params: True


def last(action, **match):
    return store.col("journal").find_one({"action": action, **match}, sort=[("at", -1), ("_id", -1)]) or {}


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


def signed_in(name):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    return client


def body(value, links, qualifiers=None, reason=None):
    data = {"key": "01", "value": value, "description": "item",
            "links": [{"linkType": t, "url": u, "hreflang": ["en"], "title": ""} for t, u in links]}
    if qualifiers:
        data["qualifiers"] = qualifiers
    if reason is not None:
        data["reason"] = reason
    return data


# ===================================================================================================== the reason
check("a reason cleaned: trimmed, line breaks and runs of spaces made one space, control and invisible characters "
      "removed; empty is none", reasons.clean("  Recall\n\tof  batch​ B43\x07 ") == "Recall of batch B43"
      and reasons.clean("   ") is None and reasons.clean(None) is None and reasons.clean("") is None)
try:
    reasons.clean("x" * 501)
    long_refused = False
except reasons.ReasonError as exc:
    long_refused = exc.code == "change.reasonTooLong" and exc.params == {"max": 500}
try:
    reasons.clean(["a list"])
    kind_refused = False
except reasons.ReasonError as exc:
    kind_refused = exc.code == "change.reasonInvalid"
check("…at most 500 characters (change.reasonTooLong), and only text (change.reasonInvalid)",
      long_refused and kind_refused and reasons.clean("é" * 500) == "é" * 500)

# ===================================================================================================== the setting
acme = tenants.create("Acme Pharma", ["7891234"], "root")
beta = tenants.create("Beta Health", ["7898357"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("ivo", "editor", acme["id"]),
                           ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
ana, eva, ivo, bob, root = (signed_in(n) for n in ("ana", "eva", "ivo", "bob", "root"))
check("the organisation's page: no reason required by default",
      ana.get("/portal/api/organisation").get_json()["reason"]
      == {"required": False, "updated": None, "updatedBy": None, "editable": True})
check("the setting: another organisation's is unknown to an organisation's administrator",
      bob.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN).status_code
      == 404 and not reasons.required(acme["id"]))
check("the setting: editors cannot change it", eva.put("/portal/api/reason/required", json={
    "tenant": acme["id"], "enabled": True}, headers=ORIGIN).status_code == 403)
r = ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": "yes"}, headers=ORIGIN)
check("the setting: on or off only", r.status_code == 422 and code(r) == "reason.invalid")
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 12 check"}, headers=ORIGIN)
r = root.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("the setting: read only in support access", r.status_code == 403 and code(r) == "reason.readOnly"
      and root.get("/portal/api/organisation").get_json()["reason"]["editable"] is False)
root.delete("/portal/api/support", headers=ORIGIN)
r = ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("the setting: switched on by the organisation's administrator, with who and when, journalled once in its trail",
      r.status_code == 200 and code(r) == "reason.requiredOn" and r.get_json()["reason"]["required"] is True
      and r.get_json()["reason"]["updatedBy"] == "ana"
      and store.col("journal").count_documents({"action": "reason-required", "tenant": acme["id"],
                                                "detail": "required=on"}) == 1, r.get_json())
ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("…saving it again unchanged journals nothing", store.col("journal").count_documents(
    {"action": "reason-required", "tenant": acme["id"]}) == 1)
r = root.put("/portal/api/reason/required", json={"tenant": "operator", "enabled": True}, headers=ORIGIN)
check("the setting: a server administrator sets the operator's", r.status_code == 200 and reasons.required(None)
      and reasons.setting(None)["updatedBy"] == "root")
root.put("/portal/api/reason/required", json={"tenant": "operator", "enabled": False}, headers=ORIGIN)

# ===================================================================================================== the editor
A1, A2, B1 = gtin("7891234", 1), gtin("7891234", 2), gtin("7898357", 1)
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p")]), headers=ORIGIN)
check("a save without safety-critical links needs no reason", r.status_code == 201 and "reason" not in last(
    "create", anchor=f"/01/0{A1}"), r.get_json())
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")]), headers=ORIGIN)
check("a save adding a recall status without a reason: 422 change.reasonRequired naming the record and the change; "
      "nothing written", r.status_code == 422 and code(r) == "change.reasonRequired"
      and r.get_json()["params"]["record"] == f"/01/0{A1}"
      and r.get_json()["params"]["changes"] == ["+ gs1:recallStatus [en] https://acme.example/recall"]
      and not last("update", anchor=f"/01/0{A1}"), r.get_json())
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")],
                                             reason="   "), headers=ORIGIN)
check("…a reason of spaces is none", r.status_code == 422 and code(r) == "change.reasonRequired")
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")],
                                             reason="x" * 501), headers=ORIGIN)
check("…a reason too long: 422 change.reasonTooLong", r.status_code == 422 and code(r) == "change.reasonTooLong")
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")],
                                             reason="Voluntary recall\nof all batches"), headers=ORIGIN)
event = last("update", anchor=f"/01/0{A1}")
check("…with a reason: saved, and the journal event keeps the reason, cleaned, sealed with it",
      r.status_code == 200 and event.get("reason") == "Voluntary recall of all batches" and event.get("hash"),
      (r.get_json(), event))
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p2"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")]), headers=ORIGIN)
check("a save that changes only other links needs no reason", r.status_code == 200, r.get_json())
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p3"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")],
                                             reason="New product page"), headers=ORIGIN)
check("…but a reason given is kept all the same", r.status_code == 200
      and last("update", anchor=f"/01/0{A1}").get("reason") == "New product page")
r = eva.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p3"),
                                                  ("gs1:recallStatus", "https://acme.example/recall-2")]), headers=ORIGIN)
check("a changed address of a recall status needs one", code(r) == "change.reasonRequired"
      and r.get_json()["params"]["changes"] == ["~ gs1:recallStatus [en] https://acme.example/recall → "
                                                "https://acme.example/recall-2"], r.get_json())
r = eva.post("/portal/api/record", json=body(A2, [("gs1:pip", "https://acme.example/b"),
                                                  ("gs1:epil", "https://acme.example/b-leaflet")], "10/L1",
                                             ) | {"keyRecord": {"mode": "copy"}}, headers=ORIGIN)
check("a batch saved with the key's own record, both with a leaflet: one refusal, nothing written",
      code(r) == "change.reasonRequired" and not last("create", anchor=f"/01/0{A2}"), r.get_json())
r = eva.post("/portal/api/record", json=body(A2, [("gs1:pip", "https://acme.example/b"),
                                                  ("gs1:epil", "https://acme.example/b-leaflet")], "10/L1",
                                             reason="Leaflet of batch L1") | {"keyRecord": {"mode": "copy"}},
             headers=ORIGIN)
creates = list(store.col("journal").find({"action": "create", "anchor": f"/01/0{A2}"}))
check("…with a reason: both records written, both events keep it", r.status_code == 201 and len(creates) == 2
      and all(e.get("reason") == "Leaflet of batch L1" for e in creates), (r.get_json(), creates))
r = bob.post("/portal/api/record", json=body(B1, [("gs1:pip", "https://beta.example/p"),
                                                  ("gs1:smpc", "https://beta.example/smpc")]), headers=ORIGIN)
check("another organisation that requires none saves its safety-critical links without a reason",
      r.status_code == 201, r.get_json())

# ===================================================================================================== delete
r = eva.delete(f"/portal/api/record?key=01&value=0{A1}", headers=ORIGIN)
check("deleting a record with a recall status without a reason: 422, the record kept",
      r.status_code == 422 and code(r) == "change.reasonRequired"
      and r.get_json()["params"]["changes"] == ["− gs1:recallStatus [en] https://acme.example/recall"]
      and not last("delete", anchor=f"/01/0{A1}"), r.get_json())
r = eva.delete(f"/portal/api/record?key=01&value=0{A1}&reason=Product%20withdrawn", headers=ORIGIN)
check("…with ?reason=: deleted, the delete event keeps it", r.status_code == 200
      and last("delete", anchor=f"/01/0{A1}").get("reason") == "Product withdrawn", r.get_json())

# ===================================================================================================== the audit trail
events = ana.get("/portal/api/audit").get_json()["events"]
check("the audit trail gives each change's reason", any(e.get("reason") == "Product withdrawn"
                                                        and e["action"] == "delete" for e in events))
found = ana.get("/portal/api/audit?q=withdrawn").get_json()["events"]
check("…its text search finds a change by its reason", [e["action"] for e in found] == ["delete"], found)
csv_text = ana.get("/portal/api/audit.csv").get_data(as_text=True)
check("…its CSV has a column reason (then the signature's, ADR 0075 §3)", ";by_operator;reason;signed_by;" in
      csv_text.lstrip("﻿").splitlines()[0]
      and any(line.endswith(";Product withdrawn;;;;") for line in csv_text.splitlines()), csv_text[:300])
versions = eva.get(f"/portal/api/history?key=01&value=0{A1}").get_json()["versions"]
check("the record's History panel gives each version's reason",
      [v.get("reason") for v in versions][:3] == ["Product withdrawn", "New product page", None], versions)

# ===================================================================================================== the tenant API
full, key = apikeys.create("integration", ["records:write", "records:read"], 30, [], acme["id"], "ana")
api = portal.app.test_client()
A3 = gtin("7891234", 3)
eifu = {"description": "api item", "links": [{"linkType": "gs1:pip", "url": "https://acme.example/api", "hreflang": ["en"]},
                                             {"linkType": "gs1:eifu", "url": "https://acme.example/eifu", "hreflang": ["en"]}]}
r = api.put(f"/portal/api/v1/records/01/{A3}", json=eifu, headers={"Authorization": f"Bearer {full}"})
check("tenant API: a write with instructions for use without a reason: 422 change.reasonRequired",
      r.status_code == 422 and code(r) == "change.reasonRequired", r.get_json())
r = api.put(f"/portal/api/v1/records/01/{A3}", json={**eifu, "reason": "From the ERP"},
            headers={"Authorization": f"Bearer {full}"})
check("…with the body's reason: saved, the event by the key keeps it", r.status_code == 201
      and last("create", anchor=f"/01/0{A3}").get("reason") == "From the ERP"
      and last("create", anchor=f"/01/0{A3}")["user"] == f"api:{key['_id']}", r.get_json())
r = api.put(f"/portal/api/v1/records/01/{A3}", json={**eifu, "reason": 12}, headers={"Authorization": f"Bearer {full}"})
check("…a reason that is not text: 422 (the body's kinds)", r.status_code == 422, r.get_json())
r = api.delete(f"/portal/api/v1/records/01/{A3}", headers={"Authorization": f"Bearer {full}"})
check("tenant API: deleting it without a reason: 422", r.status_code == 422 and code(r) == "change.reasonRequired")
r = api.delete(f"/portal/api/v1/records/01/{A3}?reason=Discontinued", headers={"Authorization": f"Bearer {full}"})
check("…with ?reason=: deleted, the event keeps it", r.status_code == 200
      and last("delete", anchor=f"/01/0{A3}").get("reason") == "Discontinued", r.get_json())

# ===================================================================================================== an import
HEADER = "key;value;qualifiers;description;linkType;url;language\n"
rows = (f"01;{gtin('7891234', 20)};;Item 20;gs1:pip;https://acme.example/i/20;en\n"
        f"01;{gtin('7891234', 21)};;Item 21;gs1:pip;https://acme.example/i/21;en\n"
        f"01;{gtin('7891234', 21)};;Item 21;gs1:epil;https://acme.example/l/21;en\n")


def run_import(reason=None):
    p = eva.post("/portal/api/import/preview", json={"filename": "x.csv", "content": base64.b64encode(
        (HEADER + rows).encode()).decode(), "labels": {}}, headers=ORIGIN).get_json()
    eva.post("/portal/api/import/apply", json={"token": p.get("token"), **({"reason": reason} if reason else {})},
             headers=ORIGIN)
    worker.Worker(portal.JOB_RUNNERS, "external").run_once()
    status = eva.get("/portal/api/import/status?token=" + p["token"]).get_json()
    return {r["value"]: (r["action"], r.get("code")) for r in status.get("results") or []}


got = run_import()
check("an import without a reason: the record with a leaflet fails with change.reasonRequired, the other is written",
      got == {"0" + gtin("7891234", 20): ("created", None), "0" + gtin("7891234", 21): ("failed", "change.reasonRequired")},
      got)
got = run_import("Leaflets, version 3")
event = last("import")
check("an import with a reason: written, the record's event and the import's own keep it",
      got == {"0" + gtin("7891234", 21): ("created", None)}
      and last("create", anchor=f"/01/0{gtin('7891234', 21)}").get("reason") == "Leaflets, version 3"
      and event.get("reason") == "Leaflets, version 3", (got, event))

# ===================================================================================================== approval
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"approvalRequired": True}})
A4 = gtin("7891234", 4)
r = eva.post("/portal/api/record", json=body(A4, [("gs1:pip", "https://acme.example/4"),
                                                  ("gs1:smpc", "https://acme.example/4/smpc")]), headers=ORIGIN)
check("with approval too: the reason is asked first, nothing held without it", code(r) == "change.reasonRequired"
      and not approvals.list_open(acme["id"]), r.get_json())
r = eva.post("/portal/api/record", json=body(A4, [("gs1:pip", "https://acme.example/4"),
                                                  ("gs1:smpc", "https://acme.example/4/smpc")],
                                             reason="New SmPC"), headers=ORIGIN)
pending = approvals.list_open(acme["id"])
check("…held with its author's reason, which the Approvals screen shows", r.status_code == 202 and len(pending) == 1
      and pending[0]["changeReason"] == "New SmPC"
      and ivo.get("/portal/api/approvals").get_json()["pending"][0]["changeReason"] == "New SmPC", r.get_json())
r = ivo.post(f"/portal/api/approvals/{pending[0]['_id']}/approve", json={}, headers=ORIGIN)
event = last("create", anchor=f"/01/0{A4}")
check("…approved by another person: written with the author's reason and the approval named",
      r.status_code == 200 and event.get("reason") == "New SmPC" and "approval=" in (event.get("detail") or ""),
      (r.get_json(), event))
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"approvalRequired": False}})

# ===================================================================================================== off again
ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
r = eva.post("/portal/api/record", json=body(A4, [("gs1:pip", "https://acme.example/4"),
                                                  ("gs1:smpc", "https://acme.example/4/smpc-2")]), headers=ORIGIN)
check("switched off: a safety-critical change needs no reason again", r.status_code == 200
      and code(ana.put("/portal/api/reason/required", json={"tenant": acme["id"], "enabled": False},
                       headers=ORIGIN)) == "reason.requiredOff", r.get_json())

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
