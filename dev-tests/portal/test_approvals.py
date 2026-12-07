#!/usr/bin/env python3
"""
Approval by a second person (Documentation/adr/0073-safety-critical-links.md, section 4): the setting per organisation
(off by default, two people at least, read only in support access), a write that changes a safety-critical link held
as a pending change from every way in (the editor and the key's own record saved with it, a record deleted, an import,
the tenant API), one pending change per record at a time, the approval by another editor or administrator (never the
author, never in support access, within the approver's prefixes) through the normal path with the record's revision,
the conflict when the record changed, the rejection with its reason, the withdrawal, the expiry, the Approvals screen's
data, the messages and the journal.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_approvals.py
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
DATA_ENTRY_PORT = 3297
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_approvals_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8297", PORTAL_COOKIE_SECURE="false",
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
import safetylinks  # noqa: E402
import tenants  # noqa: E402
import worker  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8297"}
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


def told(template=None):
    out = [m for m in mails if template is None or m[1] == template]
    mails.clear()
    return out


def journal(action):
    return list(store.col("journal").find({"action": action}).sort("at", 1))


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


def signed_in(name, password=None):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": password or f"{name}-password-long"},
                headers=ORIGIN)
    return client


def body(value, links, qualifiers=None, description="item"):
    data = {"key": "01", "value": value, "description": description,
            "links": [{"linkType": t, "url": u, "hreflang": [lang], "title": ""} for t, u, lang in links]}
    if qualifiers:
        data["qualifiers"] = qualifiers
    return data


def record(client, value, qualifiers=""):
    return client.get(f"/portal/api/record?key=01&value={value}" + (f"&qualifiers={qualifiers}" if qualifiers else
                                                                     "")).get_json()


def links_of(client, value, qualifiers=""):
    return sorted((l["linkType"], l["url"]) for l in record(client, value, qualifiers).get("links") or [])


def revision(client, value, qualifiers=""):
    return {"If-Match": f'"{record(client, value, qualifiers)["revision"]}"', **ORIGIN}


acme = tenants.create("Acme Pharma", ["7891234"], "root")
beta = tenants.create("Beta Health", ["7898357"], "root")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False, email="ana@example.org")
users.create("bob", "bob-password-long", "admin", tenant=beta["id"], must_change=False, email="bob@example.org")
users.create("rui", "rui-password-long", "reader", tenant=acme["id"], must_change=False, email="rui@example.org")
ana, bob, rui, root = signed_in("ana"), signed_in("bob"), signed_in("rui"), signed_in("root")
PIP, EPIL = "gs1:pip", "gs1:epil"

# ===================================================================================================== the setting
org = ana.get("/portal/api/organisation").get_json()
check("the setting is off by default; the Security tab's data says how many people can approve",
      org["approval"]["required"] is False and org["approval"]["approvers"] == 1 and org["approval"]["editable"] is True,
      org.get("approval"))
r = ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("it cannot be switched on with a single editor or administrator (422 approval.tooFew)",
      r.status_code == 422 and code(r) == "approval.tooFew" and r.get_json()["params"]["count"] == 1, r.get_json())
users.create("dan", "dan-password-long", "editor", tenant=acme["id"], must_change=False, email="dan@example.org")
store.col("users").update_one({"_id": "dan"}, {"$set": {"disabled": True}})
r = ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("…a disabled editor does not count, nor a reader", code(r) == "approval.tooFew"
      and approvals.approvers(acme["id"]) == ["ana"], (code(r), approvals.approvers(acme["id"])))
users.create("eva", "eva-password-long", "editor", tenant=acme["id"], must_change=False, email="eva@example.org")
eva = signed_in("eva")
r = eva.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("an editor cannot set it (403)", r.status_code == 403, r.status_code)
r = bob.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("another organisation's administrator: as if it did not exist (404)", r.status_code == 404
      and code(r) == "tenants.unknown", r.get_json())
r = ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": "yes"}, headers=ORIGIN)
check("a value that is not true or false is refused (422 approval.invalid)", code(r) == "approval.invalid", r.get_json())
r = ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
data = r.get_json()
check("with two people the organisation's administrator switches it on; who and when kept",
      r.status_code == 200 and code(r) == "approval.requiredOn" and data["approval"]["required"] is True
      and data["approval"]["approvers"] == 2 and data["approval"]["updatedBy"] == "ana" and data["approval"]["updated"],
      data)
check("…journalled in the organisation's trail (approval-setting)",
      [(e.get("tenant"), e.get("detail")) for e in journal("approval-setting")] == [(acme["id"], "required=on")])
r = ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("…saving it again changes nothing and journals nothing", r.status_code == 200
      and len(journal("approval-setting")) == 1)
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 9 check"}, headers=ORIGIN)
r = root.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
check("support access: read only (403 approval.readOnly), the tab not editable",
      code(r) == "approval.readOnly" and root.get("/portal/api/organisation").get_json()["approval"]["editable"] is False,
      r.get_json())
root.delete("/portal/api/support", headers=ORIGIN)
r = root.put("/portal/api/approval/required", json={"tenant": "operator", "enabled": True}, headers=ORIGIN)
check("the operator's codes: a server administrator alone cannot switch it on either", code(r) == "approval.tooFew",
      r.get_json())
check("the Approvals screen is offered to the organisation's editors and administrators once it is on; not to a "
      "reader, not to another organisation",
      eva.get("/portal/api/config").get_json()["approvals"] is True
      and ana.get("/portal/api/config").get_json()["approvals"] is True
      and rui.get("/portal/api/config").get_json()["approvals"] is False
      and bob.get("/portal/api/config").get_json()["approvals"] is False)

# ===================================================================================================== held from the editor
A1, A2, A3 = gtin("7891234", 1), gtin("7891234", 2), gtin("7891234", 3)
r = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1", "en")]), headers=ORIGIN)
check("a save that changes no safety-critical link is written at once", r.status_code == 201
      and links_of(eva, A1) == [(PIP, "https://acme.example/p1")], (r.status_code, r.get_json()))
told()
r = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1", "en"),
                                                  (EPIL, "https://acme.example/leaflet-v1", "en")]),
             headers=revision(eva, A1))
held = r.get_json()
check("a save that adds a patient leaflet is held: 202 approval.pending with the pending change's id, its expiry "
      "(7 days) and its lines", r.status_code == 202 and held["code"] == "approval.pending" and held["pending"]
      and held["expiresAt"][:10] == store.iso(store.now() + timedelta(days=7))[:10]
      and [(c["change"], c["linktype"]) for c in held["changes"]] == [("added", EPIL)], held)
check("…nothing of the record changed", links_of(eva, A1) == [(PIP, "https://acme.example/p1")])
got = told()
check("…the organisation's other editors and administrators are told (approval-requested, with the lines, the expiry "
      "and the link to the Approvals screen); not its author, not a reader; nothing told as changed yet",
      [(u, t) for u, t, _ in got] == [("ana", "approval-requested")]
      and "+ gs1:epil [en] https://acme.example/leaflet-v1" in got[0][2]["changes"]
      and got[0][2]["by"] == "eva" and got[0][2]["link"].endswith("/portal/#approvals")
      and got[0][2]["expires"] == held["expiresAt"][:10], got)
check("…journalled (approval-requested) in the organisation's trail, naming the record and how it came",
      [(e["user"], e.get("tenant")) for e in journal("approval-requested")] == [("eva", acme["id"])]
      and f"record=/01/0{A1}" in journal("approval-requested")[0]["detail"]
      and "via=editor" in journal("approval-requested")[0]["detail"], journal("approval-requested"))
view = record(eva, A1)["pendingApproval"]
check("opening the record shows its pending change: author, date, lines, own", view and view["author"] == "eva"
      and view["own"] is True and view["id"] == held["pending"] and view["changes"][0]["linktype"] == EPIL, view)
check("…and to another editor it is not their own", record(ana, A1)["pendingApproval"]["own"] is False)
r = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1", "en"),
                                                  (EPIL, "https://acme.example/other", "en")]), headers=ORIGIN)
check("one at a time: another change of its safety-critical links is refused (409 approval.pendingExists, naming the "
      "author and the date)", r.status_code == 409 and code(r) == "approval.pendingExists"
      and r.get_json()["params"]["author"] == "eva" and r.get_json()["params"]["at"], r.get_json())
check("…by anyone (an administrator too)", code(ana.post("/portal/api/record", json=body(
    A1, [(PIP, "https://acme.example/p1", "en"), (EPIL, "https://acme.example/x", "en")]), headers=ORIGIN))
      == "approval.pendingExists")
r = ana.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1-new", "en")],
                                              description="renamed"), headers=ORIGIN)
check("…while a change that touches only its other links or its description is written at once",
      r.status_code == 200 and links_of(ana, A1) == [(PIP, "https://acme.example/p1-new")]
      and record(ana, A1)["description"] == "renamed", (r.status_code, r.get_json()))

# ===================================================================================================== approve
r = eva.post(f"/portal/api/approvals/{held['pending']}/approve", json={}, headers=ORIGIN)
check("its author cannot approve it (403 approval.ownChange)", r.status_code == 403 and code(r) == "approval.ownChange",
      r.get_json())
told()
r = ana.post(f"/portal/api/approvals/{held['pending']}/approve", json={}, headers=ORIGIN)
check("the record changed since it was read: the approval is refused (409 approval.recordChanged), the record kept",
      r.status_code == 409 and code(r) == "approval.recordChanged"
      and links_of(ana, A1) == [(PIP, "https://acme.example/p1-new")], (r.status_code, r.get_json()))
got = told()
check("…the pending change discarded (conflict), its author told (approval-conflict) and it journalled",
      approvals.get(held["pending"])["state"] == "conflict"
      and [(u, t) for u, t, _ in got] == [("eva", "approval-conflict")] and got[0][2]["by"] == "ana"
      and len(journal("approval-conflict")) == 1 and record(eva, A1)["pendingApproval"] is None, got)
r = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1-new", "en"),
                                                  (EPIL, "https://acme.example/leaflet-v1", "en")]),
             headers=revision(eva, A1))
second = r.get_json()
check("its author sends it again: a new pending change", r.status_code == 202 and second["pending"] != held["pending"],
      second)
told()
r = ana.post(f"/portal/api/approvals/{second['pending']}/approve", json={}, headers=ORIGIN)
check("another editor or administrator approves it: written by the normal path (200 approval.approved)",
      r.status_code == 200 and code(r) == "approval.approved" and r.get_json()["approval"]["state"] == "approved"
      and links_of(ana, A1) == [(EPIL, "https://acme.example/leaflet-v1"), (PIP, "https://acme.example/p1-new")],
      (r.status_code, r.get_json()))
got = told()
check("…its author told (approval-approved, by whom) and the administrators told of the change as it takes effect "
      "(safety-link-changed)", sorted((u, t) for u, t, _ in got)
      == [("ana", "safety-link-changed"), ("eva", "approval-approved")]
      and next(p for u, t, p in got if t == "approval-approved")["by"] == "ana", got)
event = [e for e in journal("update") if e.get("anchor") == f"/01/0{A1}"][-1]
check("…the journal's record event is the approver's, with the pending change's id and its author in its detail",
      event["user"] == "ana" and f"approval={second['pending']}" in event.get("detail", "")
      and "author=eva" in event.get("detail", ""), event)
check("…approval-approved journalled; the record has no pending change any more",
      len(journal("approval-approved")) == 1 and record(eva, A1)["pendingApproval"] is None)
r = ana.post(f"/portal/api/approvals/{second['pending']}/approve", json={}, headers=ORIGIN)
check("approving it again: 409 approval.closed", r.status_code == 409 and code(r) == "approval.closed"
      and r.get_json()["params"]["state"] == "approved", r.get_json())

# ===================================================================================================== new records, deletes, the key's record
r = eva.post("/portal/api/record", json=body(A2, [(PIP, "https://acme.example/p2", "en"),
                                                  (EPIL, "https://acme.example/l2", "en")]),
             headers={"If-None-Match": "*", **ORIGIN})
new = r.get_json()
check("a new record with a safety-critical link is held whole: it does not exist until approved",
      r.status_code == 202 and record(eva, A2)["exists"] is False, (r.status_code, new))
r = ana.post(f"/portal/api/approvals/{new['pending']}/approve", json={}, headers=ORIGIN)
check("…approved, it is created as sent", r.status_code == 200 and record(ana, A2)["exists"] is True
      and links_of(ana, A2) == [(EPIL, "https://acme.example/l2"), (PIP, "https://acme.example/p2")], r.get_json())
told()
r = eva.delete(f"/portal/api/record?key=01&value={A2}", headers=revision(eva, A2))
gone = r.get_json()
check("deleting a record with safety-critical links is held (kind delete); the record stays",
      r.status_code == 202 and approvals.get(gone["pending"])["kind"] == "delete" and record(eva, A2)["exists"] is True
      and [c["change"] for c in gone["changes"]] == ["removed"], (r.status_code, gone))
r = ana.post(f"/portal/api/approvals/{gone['pending']}/approve", json={}, headers=ORIGIN)
check("…approved, the record is deleted", r.status_code == 200 and record(ana, A2)["exists"] is False, r.get_json())
r = eva.post("/portal/api/record", json={**body(A3, [(PIP, "https://acme.example/p3", "en"),
                                                     (EPIL, "https://acme.example/l3", "en")], qualifiers={"10": "L1"}),
                                         "keyRecord": {"mode": "copy", "description": "every unit"}}, headers=ORIGIN)
key_held = r.get_json()
pending = approvals.get(key_held.get("pending"))
check("a qualified record saved with the key's own record: both held together, the key's lines named",
      r.status_code == 202 and pending["keyDoc"] and record(eva, A3)["exists"] is False
      and record(eva, A3, "/10/L1")["exists"] is False
      and any(c.get("on") == f"/01/0{A3}" for c in pending["changes"]), (r.status_code, key_held))
r = ana.post(f"/portal/api/approvals/{key_held['pending']}/approve", json={}, headers=ORIGIN)
check("…approved, both are written", r.status_code == 200 and record(ana, A3)["exists"] is True
      and record(ana, A3, "/10/L1")["exists"] is True, r.get_json())

# ===================================================================================================== reject, withdraw
told()
r = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1-new", "en")]),
             headers=revision(eva, A1))
removal = r.get_json()
check("removing a safety-critical link from a record is held", r.status_code == 202
      and [c["change"] for c in removal["changes"]] == ["removed"], removal)
told()
r = rui.post(f"/portal/api/approvals/{removal['pending']}/reject", json={"reason": "no"}, headers=ORIGIN)
check("a reader cannot reject (403)", r.status_code == 403)
r = bob.post(f"/portal/api/approvals/{removal['pending']}/reject", json={"reason": "no"}, headers=ORIGIN)
check("another organisation's administrator: as if it did not exist (404 approval.unknown)",
      r.status_code == 404 and code(r) == "approval.unknown", r.get_json())
r = eva.post(f"/portal/api/approvals/{removal['pending']}/reject", json={"reason": "mine"}, headers=ORIGIN)
check("its author cannot reject it (403 approval.ownChange)", code(r) == "approval.ownChange")
r = ana.post(f"/portal/api/approvals/{removal['pending']}/reject", json={"reason": "The leaflet must stay."},
             headers=ORIGIN)
got = told()
check("another editor or administrator rejects it with a reason: discarded, the record unchanged, its author told "
      "with the reason (approval-rejected), journalled", r.status_code == 200 and code(r) == "approval.rejected"
      and approvals.get(removal["pending"])["state"] == "rejected"
      and approvals.get(removal["pending"])["reason"] == "The leaflet must stay."
      and (EPIL, "https://acme.example/leaflet-v1") in links_of(ana, A1)
      and [(u, t) for u, t, _ in got] == [("eva", "approval-rejected")] and got[0][2]["reason"] == "The leaflet must stay."
      and len(journal("approval-rejected")) == 1, (r.get_json(), got))
r = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1-new", "en")]),
             headers=revision(eva, A1))
mine = r.get_json()
r = ana.delete(f"/portal/api/approvals/{mine['pending']}", headers=ORIGIN)
check("only its author withdraws it (403 approval.notOwn)", r.status_code == 403 and code(r) == "approval.notOwn")
r = eva.delete(f"/portal/api/approvals/{mine['pending']}", headers=ORIGIN)
check("its author withdraws it: discarded, journalled (approval-withdrawn), nobody told",
      r.status_code == 200 and code(r) == "approval.withdrawn" and approvals.get(mine["pending"])["state"] == "withdrawn"
      and len(journal("approval-withdrawn")) == 1 and told("approval-rejected") == [], r.get_json())

# ===================================================================================================== the Approvals screen's data
r1 = eva.post("/portal/api/record", json=body(A1, [(PIP, "https://acme.example/p1-new", "en")]),
              headers=revision(eva, A1)).get_json()
A4 = gtin("7891234", 4)
r2 = ana.post("/portal/api/record", json=body(A4, [(PIP, "https://acme.example/p4", "en"),
                                                   ("gs1:recallStatus", "https://acme.example/recall", "en")]),
              headers=ORIGIN).get_json()
listing = eva.get("/portal/api/approvals").get_json()
check("the Approvals screen lists the organisation's pending changes, newest first, with their lines, author, way in "
      "and expiry, and whether each is one's own",
      [p["id"] for p in listing["pending"]] == [r2["pending"], r1["pending"]] and listing["required"] is True
      and listing["approvers"] == 2 and listing["days"] == 7
      and [p["own"] for p in listing["pending"]] == [False, True] and listing["pending"][0]["via"] == "editor"
      and listing["pending"][0]["author"] == "ana" and listing["pending"][0]["changes"][0]["linktype"] == "gs1:recallStatus",
      listing)
check("…not another organisation's (empty), not to a reader (403)",
      bob.get("/portal/api/approvals").get_json()["pending"] == [] and rui.get("/portal/api/approvals").status_code == 403)
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 9 check"}, headers=ORIGIN)
support_list = root.get("/portal/api/approvals")
r = root.post(f"/portal/api/approvals/{r2['pending']}/approve", json={}, headers=ORIGIN)
check("support access (a reader's): neither the list nor an approval (403)", support_list.status_code == 403
      and r.status_code == 403 and approvals.get(r2["pending"])["state"] == "pending", (support_list, r.status_code))
root.delete("/portal/api/support", headers=ORIGIN)
users.create("lia", "lia-password-long", "editor", tenant=acme["id"], prefixes=["78912349"], must_change=False)
lia = signed_in("lia")
r = lia.post(f"/portal/api/approvals/{r2['pending']}/approve", json={}, headers=ORIGIN)
check("an approver whose prefixes do not cover the record cannot approve it (403 access.prefix)",
      r.status_code == 403 and code(r) == "access.prefix" and approvals.get(r2["pending"])["state"] == "pending",
      r.get_json())
real_access = portal.check_access


def raced(anchor):
    """Another approver takes the change between this request's read of it and its own claim."""
    approvals.claim(approvals.get(r2["pending"]))
    return real_access(anchor)


portal.check_access = raced
r = eva.post(f"/portal/api/approvals/{r2['pending']}/approve", json={}, headers=ORIGIN)
portal.check_access = real_access
check("two approvers at once: the second is refused (409 approval.closed), the change written once",
      r.status_code == 409 and code(r) == "approval.closed" and record(eva, A4)["exists"] is False, r.get_json())
r = ana.post(f"/portal/api/approvals/{r2['pending']}/approve", json={}, headers=ORIGIN)
check("…while it is being approved, it is not open to another approval", code(r) == "approval.closed", r.get_json())
approvals.release(approvals.get(r2["pending"]))
real_store = portal.store_record


def refusing(*args, **kwargs):
    raise portal.UpstreamError("upstream.createRejected", 502, "test")


portal.store_record = refusing
r = eva.post(f"/portal/api/approvals/{r2['pending']}/approve", json={}, headers=ORIGIN)
portal.store_record = real_store
check("an approval the data entry API refuses for another reason leaves the change pending",
      r.status_code == 502 and approvals.get(r2["pending"])["state"] == "pending", (r.status_code, r.get_json()))
r = eva.post(f"/portal/api/approvals/{r2['pending']}/approve", json={}, headers=ORIGIN)
check("…and it can then be approved", r.status_code == 200 and record(eva, A4)["exists"] is True, r.get_json())

# ===================================================================================================== the expiry
told()
old = approvals.get(r1["pending"])
store.col("pending_changes").update_one({"_id": old["_id"]}, {"$set": {"expiresAt": store.now() - timedelta(minutes=1)}})
check("past its expiry a pending change no longer blocks the record, before the hourly task",
      record(eva, A1)["pendingApproval"] is None)
check("…and cannot be approved (409 approval.closed)",
      code(ana.post(f"/portal/api/approvals/{old['_id']}/approve", json={}, headers=ORIGIN)) == "approval.closed")
count = portal.expire_approvals()
got = told()
check("the housekeeping task discards the pending changes past their expiry, tells their authors (approval-expired) "
      "and journals it", count == 1 and approvals.get(old["_id"])["state"] == "expired"
      and [(u, t) for u, t, _ in got] == [("eva", "approval-expired")]
      and [(e["user"], e.get("tenant")) for e in journal("approval-expired")] == [("-", acme["id"])], (count, got))
check("…it runs hourly with the housekeeping; a closed one is kept 30 days, an open one a day past its expiry (TTL)",
      portal.expire_approvals in portal.HOUSEKEEPING
      and abs((approvals.get(old["_id"])["purgeAt"] - store.now()) - timedelta(days=30)) < timedelta(minutes=1)
      and ([("purgeAt", 1)], {"expireAfterSeconds": 0}) in store.INDEXES["pending_changes"])

# ===================================================================================================== an import
HEADER = "key;value;qualifiers;description;linkType;url;language\n"
rows = (f"01;{gtin('7891234', 20)};;Item 20;gs1:pip;https://acme.example/i/20;en\n"
        f"01;{gtin('7891234', 21)};;Item 21;gs1:pip;https://acme.example/i/21;en\n"
        f"01;{gtin('7891234', 21)};;Item 21;gs1:epil;https://acme.example/l/21;en\n")
told()
p = eva.post("/portal/api/import/preview", json={"filename": "x.csv", "content": base64.b64encode(
    (HEADER + rows).encode()).decode(), "labels": {}}, headers=ORIGIN).get_json()
eva.post("/portal/api/import/apply", json={"token": p.get("token")}, headers=ORIGIN)
worker.Worker(portal.JOB_RUNNERS, "external").run_once()
status = eva.get("/portal/api/import/status?token=" + p["token"]).get_json()
got = told()
actions = sorted((r["value"], r["action"]) for r in status.get("results") or [])
check("an import: a record without safety-critical changes written, one with them sent for approval (result pending, "
      "with its lines)", actions == [("0" + gtin("7891234", 20), "created"), ("0" + gtin("7891234", 21), "pending")]
      and [r for r in status["results"] if r["action"] == "pending"][0]["changes"][0]["linktype"] == EPIL, status)
check("…the approvers told (not an editor whose prefixes do not cover the record), no summary of a change not "
      "written; the pending change says it came from an import",
      [(u, t) for u, t, _ in got if t != "import-finished"] == [("ana", "approval-requested")]
      and approvals.list_open(acme["id"])[0]["via"] == "import", got)
check("…the import's journal entry counts the pending records", "pending=1" in journal("import")[-1]["detail"],
      journal("import")[-1])

# ===================================================================================================== the tenant API
full, key = apikeys.create("integration", ["records:write", "records:read"], 30, [], acme["id"], "ana")
write_only, _ = apikeys.create("writer", ["records:write"], 30, [], acme["id"], "ana")
other, _ = apikeys.create("beta", ["records:read"], 30, [], beta["id"], "bob")
api = portal.app.test_client()
A5 = gtin("7891234", 5)
r = api.put(f"/portal/api/v1/records/01/{A5}", json={"description": "api item", "links": [
    {"linkType": "gs1:pip", "url": "https://acme.example/api", "hreflang": ["en"]},
    {"linkType": "gs1:eifu", "url": "https://acme.example/eifu", "hreflang": ["en"]}]},
    headers={"Authorization": f"Bearer {full}"})
answer = r.get_json()
check("tenant API: a write with instructions for use answers 202 {code, pending, expiresAt, url}; nothing written",
      r.status_code == 202 and answer["code"] == "approval.pending" and answer["pending"] and answer["expiresAt"]
      and answer["url"] == f"/portal/api/v1/pending/{answer['pending']}" and record(ana, A5)["exists"] is False, answer)
check("…its author is the key, and it came by the API", approvals.get(answer["pending"])["author"] == f"api:{key['_id']}"
      and approvals.get(answer["pending"])["via"] == f"api:{key['_id']}")
state = api.get(answer["url"], headers={"Authorization": f"Bearer {full}"}).get_json()
check("…GET /pending/<id> gives its state (pending), its lines and its expiry", state.get("state") == "pending"
      and state["changes"][0]["linktype"] == "gs1:eifu" and "own" not in state, state)
check("…another organisation's key does not find it (404 approval.unknown); a key without records:read is refused",
      code(api.get(answer["url"], headers={"Authorization": f"Bearer {other}"})) == "approval.unknown"
      and api.get(answer["url"], headers={"Authorization": f"Bearer {write_only}"}).status_code == 403)
r = api.delete(f"/portal/api/v1/records/01/{A4}", headers={"Authorization": f"Bearer {full}"})
check("…a delete of a record with a recall status answers 202 too", r.status_code == 202
      and approvals.get(r.get_json()["pending"])["kind"] == "delete", r.get_json())
ana.post(f"/portal/api/approvals/{answer['pending']}/approve", json={}, headers=ORIGIN)
state = api.get(answer["url"], headers={"Authorization": f"Bearer {full}"}).get_json()
check("…once approved, its state says so and the record is written; nobody told by e-mail as its author",
      state["state"] == "approved" and state["closedBy"] == "ana" and record(ana, A5)["exists"] is True
      and not [m for m in mails if m[0].startswith("api:")], state)

# ===================================================================================================== off again
r = ana.put("/portal/api/approval/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
A6 = gtin("7891234", 6)
r2 = eva.post("/portal/api/record", json=body(A6, [(EPIL, "https://acme.example/l6", "en")]), headers=ORIGIN)
check("switched off, a change of safety-critical links is written at once (and told)", code(r) == "approval.requiredOff"
      and r2.status_code == 201 and record(eva, A6)["exists"] is True and told("safety-link-changed"), r2.get_json())
check("the messages: approval-requested an alert, the four to the author security",
      portal.notify.TEMPLATES["approval-requested"] == "alerts"
      and all(portal.notify.TEMPLATES[t] == "security" for t in ("approval-approved", "approval-rejected",
                                                                 "approval-expired", "approval-conflict")))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
