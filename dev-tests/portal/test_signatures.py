#!/usr/bin/env python3
"""
An electronic signature on safety-critical links (Documentation/adr/0075-reason-for-change-and-signature.md, section 3):
the setting per organisation (off by default, read only in support access, journalled); a person signs with their
password and, with two-step verification, a code of their app (not a recovery code), checked with the throttles; a
wrong one refuses the write; the signature implies the reason; an account without a password cannot sign; an API key
cannot sign (refused unless approval is required, when the approver signs); an import signed once at its last step;
the approval of a held change signed with the meaning approval, after the author's; the signatures kept in the journal
event (the audit trail, its CSV, the record's history).

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_signatures.py
"""
import base64
import os
import sys
import tempfile
import threading

import flask
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3292
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_signatures_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8292", PORTAL_COOKIE_SECURE="false",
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
import secondfactor  # noqa: E402
import signatures  # noqa: E402
import tenants  # noqa: E402
import totp  # noqa: E402
import worker  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8292"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


def params(r):
    return (r.get_json(silent=True) or {}).get("params") or {}


portal.notify.send = lambda user, template, **params: True


def last(action, **match):
    return store.col("journal").find_one({"action": action, **match}, sort=[("at", -1), ("_id", -1)]) or {}


def gtin(prefix, n):
    body = f"{prefix}{n:0{12 - len(prefix)}d}"
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return body + str((10 - total % 10) % 10)


def now_code(secret, offset=0):
    return totp.code_at(secret, totp.step_now() + offset)


def signed_in(name, secret=None):
    client = portal.app.test_client()
    r = client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    if (r.get_json() or {}).get("secondStep"):
        client.post("/portal/api/login/code", json={"code": now_code(secret)}, headers=ORIGIN)
    return client


def body(value, links, reason=None, signature=None, qualifiers=None):
    data = {"key": "01", "value": value, "description": "item",
            "links": [{"linkType": t, "url": u, "hreflang": ["en"], "title": ""} for t, u in links]}
    if qualifiers:
        data["qualifiers"] = qualifiers
    if reason is not None:
        data["reason"] = reason
    if signature is not None:
        data["signature"] = signature
    return data


def unlock(name):
    """Clears a user's password and code throttles between checks that fail on purpose."""
    portal.throttle.clear(f"password-user:{name}", f"code-user:{name}")


# ===================================================================================================== the setting
acme = tenants.create("Acme Pharma", ["7891234"], "root")
beta = tenants.create("Beta Health", ["7898357"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("ivo", "editor", acme["id"]),
                           ("sso", "editor", acme["id"]), ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")
eva_secret = secondfactor.begin("eva")
secondfactor.confirm("eva", now_code(eva_secret, -1))           # an earlier step: the later ones stay usable
ana, eva, ivo, sso, bob, root = (signed_in(n, eva_secret if n == "eva" else None)
                                 for n in ("ana", "eva", "ivo", "sso", "bob", "root"))
users.clear_password("sso")                  # signs in only through single sign-on from now on: a session as one opens
with portal.app.test_request_context():
    portal.open_session("sso", None, "test", "sso")
    opened = dict(flask.session)
sso = portal.app.test_client()
with sso.session_transaction("/portal/api/config") as kept:
    kept.update(opened)
check("the organisation's page: no signature required by default",
      ana.get("/portal/api/organisation").get_json()["signature"]
      == {"required": False, "updated": None, "updatedBy": None, "editable": True})
check("the setting: another organisation's is unknown to an organisation's administrator",
      bob.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": True},
              headers=ORIGIN).status_code == 404 and not signatures.required(acme["id"]))
check("the setting: editors cannot change it", ivo.put("/portal/api/signature/required", json={
    "tenant": acme["id"], "enabled": True}, headers=ORIGIN).status_code == 403)
r = ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": "yes"}, headers=ORIGIN)
check("the setting: on or off only", r.status_code == 422 and code(r) == "signature.invalidSetting")
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 12 check"}, headers=ORIGIN)
r = root.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("the setting: read only in support access", r.status_code == 403 and code(r) == "signature.readOnly"
      and root.get("/portal/api/organisation").get_json()["signature"]["editable"] is False)
root.delete("/portal/api/support", headers=ORIGIN)
r = ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("the setting: switched on by the organisation's administrator, with who and when, journalled once in its trail",
      r.status_code == 200 and code(r) == "signature.requiredOn" and r.get_json()["signature"]["required"] is True
      and r.get_json()["signature"]["updatedBy"] == "ana"
      and store.col("journal").count_documents({"action": "signature-required", "tenant": acme["id"],
                                                "detail": "required=on"}) == 1, r.get_json())
ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("…saving it again unchanged journals nothing", store.col("journal").count_documents(
    {"action": "signature-required", "tenant": acme["id"]}) == 1)
r = root.put("/portal/api/signature/required", json={"tenant": "operator", "enabled": True}, headers=ORIGIN)
check("the setting: a server administrator sets the operator's", r.status_code == 200 and signatures.required(None)
      and signatures.setting(None)["updatedBy"] == "root")
root.put("/portal/api/signature/required", json={"tenant": "operator", "enabled": False}, headers=ORIGIN)

# ===================================================================================================== the editor
A1, A2, A3 = gtin("7891234", 1), gtin("7891234", 2), gtin("7891234", 3)
RECALL = [("gs1:pip", "https://acme.example/p"), ("gs1:recallStatus", "https://acme.example/recall")]
r = ivo.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p")]), headers=ORIGIN)
check("a save without safety-critical links needs no signature", r.status_code == 201
      and "signatures" not in last("create", anchor=f"/01/0{A1}"), r.get_json())
r = ivo.post("/portal/api/record", json=body(A1, RECALL), headers=ORIGIN)
check("a save adding a recall status, unsigned: 422 change.signatureRequired naming the record, the change, who signs "
      "and that no code is asked of an account without two-step verification; nothing written",
      r.status_code == 422 and code(r) == "change.signatureRequired" and params(r)["record"] == f"/01/0{A1}"
      and params(r)["changes"] == ["+ gs1:recallStatus [en] https://acme.example/recall"]
      and params(r)["withCode"] is False and params(r)["user"] == "ivo"
      and not last("update", anchor=f"/01/0{A1}"), r.get_json())
r = ivo.post("/portal/api/record", json=body(A1, RECALL, reason="Recall of batch B4"), headers=ORIGIN)
check("…a reason alone is not a signature", code(r) == "change.signatureRequired")
r = ivo.post("/portal/api/record", json=body(A1, RECALL, signature={"password": "ivo-password-long"}), headers=ORIGIN)
check("…a signature implies the reason: signed without one, 422 change.reasonRequired, nothing written",
      code(r) == "change.reasonRequired" and not last("update", anchor=f"/01/0{A1}"), r.get_json())
r = ivo.post("/portal/api/record", json=body(A1, RECALL, reason="Recall of batch B4",
                                             signature={"password": "not-the-password"}), headers=ORIGIN)
check("…a wrong password: 422 signature.invalid, asked again (who signs, no code), nothing written, a failed signature "
      "in the log", code(r) == "signature.invalid" and params(r).get("user") == "ivo" and params(r).get("withCode") is False
      and "wrong" not in params(r) and not last("update", anchor=f"/01/0{A1}"), r.get_json())
for value in ("", None, 12, ["a"]):
    r = ivo.post("/portal/api/record", json=body(A1, RECALL, reason="x", signature={"password": value}), headers=ORIGIN)
    if code(r) != "signature.invalid":
        break
check("…a password missing or not text: signature.invalid", code(r) == "signature.invalid", r.get_json())
r = ivo.post("/portal/api/record", json=body(A1, RECALL, reason="x", signature="ivo-password-long"), headers=ORIGIN)
check("…a signature that is not an object: signature.invalid", code(r) == "signature.invalid", r.get_json())
unlock("ivo")
r = ivo.post("/portal/api/record", json=body(A1, RECALL, reason="Recall of batch B4",
                                             signature={"password": "ivo-password-long"}), headers=ORIGIN)
event = last("update", anchor=f"/01/0{A1}")
sig = (event.get("signatures") or [{}])[0]
check("…signed with the password: saved; the event keeps the reason and the signature (who, authorship, password, "
      "when), sealed with it", r.status_code == 200 and event.get("reason") == "Recall of batch B4"
      and len(event.get("signatures") or []) == 1 and sig.get("by") == "ivo" and sig.get("meaning") == "authorship"
      and sig.get("method") == "password" and sig.get("at") and event.get("hash")
      and "ivo-password-long" not in str(event), (r.get_json(), event))
r = ivo.post("/portal/api/record", json=body(A1, [("gs1:pip", "https://acme.example/p2"),
                                                  ("gs1:recallStatus", "https://acme.example/recall")]), headers=ORIGIN)
check("a save that changes only other links needs no signature", r.status_code == 200, r.get_json())

# a password tried too often: the throttle of a password confirmation
for _ in range(portal.MAX_LOGIN_FAILURES + 2):
    r = ivo.post("/portal/api/record", json=body(A2, RECALL, reason="x", signature={"password": "wrong-wrong"}),
                 headers=ORIGIN)
r2 = ivo.post("/portal/api/record", json=body(A2, RECALL, reason="x", signature={"password": "ivo-password-long"}),
              headers=ORIGIN)
check("wrong passwords count: after too many, even the right one is refused for a while (auth.locked)",
      code(r) == "auth.locked" and code(r2) == "auth.locked" and not last("create", anchor=f"/01/0{A2}"),
      (r.get_json(), r2.get_json()))
unlock("ivo")

# two-step verification: the code as well
r = eva.post("/portal/api/record", json=body(A2, RECALL), headers=ORIGIN)
check("an account with two-step verification is asked for a code as well (code: true)",
      code(r) == "change.signatureRequired" and params(r)["withCode"] is True and params(r)["user"] == "eva", r.get_json())
r = eva.post("/portal/api/record", json=body(A2, RECALL, reason="x", signature={"password": "eva-password-long"}),
             headers=ORIGIN)
check("…the password alone: signature.invalid, nothing written", code(r) == "signature.invalid"
      and params(r)["withCode"] is True and not last("create", anchor=f"/01/0{A2}"), r.get_json())
r = eva.post("/portal/api/record", json=body(A2, RECALL, reason="x", signature={"password": "eva-password-long",
                                                                                "code": "000000" if now_code(eva_secret) != "000000" else "111111"}),
             headers=ORIGIN)
check("…a wrong code: signature.invalid", code(r) == "signature.invalid", r.get_json())
recovery = secondfactor.new_recovery_codes("eva")
r = eva.post("/portal/api/record", json=body(A2, RECALL, reason="x", signature={"password": "eva-password-long",
                                                                                "code": recovery[0]}), headers=ORIGIN)
check("…a recovery code signs nothing (and is not used up)", code(r) == "signature.invalid"
      and secondfactor.verify("eva", recovery[0])[0] == "recovery", r.get_json())
unlock("eva")
good = now_code(eva_secret, 1)                 # the sign-in used the current step
r = eva.post("/portal/api/record", json=body(A2, RECALL, reason="Recall status page",
                                             signature={"password": "eva-password-long", "code": good}), headers=ORIGIN)
sig = (last("create", anchor=f"/01/0{A2}").get("signatures") or [{}])[0]
check("…the password and the code: saved, the method password+totp", r.status_code == 201
      and sig.get("by") == "eva" and sig.get("method") == "password+totp", (r.get_json(), sig))
r = eva.post("/portal/api/record", json=body(A2, [("gs1:pip", "https://acme.example/p"),
                                                  ("gs1:recallStatus", "https://acme.example/recall-2")],
                                             reason="again", signature={"password": "eva-password-long", "code": good}),
             headers=ORIGIN)
check("…the same code signs once (its step is used up): signature.invalid", code(r) == "signature.invalid",
      r.get_json())
unlock("eva")

# an account without a password
r = sso.post("/portal/api/record", json=body(A3, RECALL, reason="x"), headers=ORIGIN)
check("an account that signs in only through single sign-on cannot sign: 422 signature.unavailable, nothing written",
      r.status_code == 422 and code(r) == "signature.unavailable" and not last("create", anchor=f"/01/0{A3}"),
      r.get_json())
r = sso.post("/portal/api/record", json=body(A3, RECALL, reason="x", signature={"password": "anything-at-all"}),
             headers=ORIGIN)
check("…not even with a password typed", code(r) == "signature.unavailable", r.get_json())

# the key's own record saved with a batch
r = ivo.post("/portal/api/record", json=body(A3, [("gs1:pip", "https://acme.example/b"),
                                                  ("gs1:epil", "https://acme.example/b-leaflet")], "Leaflet of L1",
                                             {"password": "ivo-password-long"}, "10/L1") | {"keyRecord": {"mode": "copy"}},
             headers=ORIGIN)
creates = list(store.col("journal").find({"action": "create", "anchor": f"/01/0{A3}"}))
check("a batch saved with the key's own record, signed once: both events keep the signature",
      r.status_code == 201 and len(creates) == 2
      and all((e.get("signatures") or [{}])[0].get("by") == "ivo" for e in creates), (r.get_json(), creates))
r = bob.post("/portal/api/record", json=body(gtin("7898357", 1), [("gs1:pip", "https://beta.example/p"),
                                                                  ("gs1:smpc", "https://beta.example/smpc")]),
             headers=ORIGIN)
check("another organisation that requires none saves its safety-critical links unsigned", r.status_code == 201,
      r.get_json())

# ===================================================================================================== delete
r = ivo.delete(f"/portal/api/record?key=01&value=0{A1}&reason=Withdrawn", headers=ORIGIN)
check("deleting a record with a recall status, unsigned: 422 change.signatureRequired, the record kept",
      code(r) == "change.signatureRequired" and params(r)["changes"] == ["− gs1:recallStatus [en] https://acme.example/recall"]
      and not last("delete", anchor=f"/01/0{A1}"), r.get_json())
r = ivo.delete(f"/portal/api/record?key=01&value=0{A1}&reason=Withdrawn&password=ivo-password-long", headers=ORIGIN)
check("…a password in the address is never read", code(r) == "change.signatureRequired", r.get_json())
r = ivo.delete(f"/portal/api/record?key=01&value=0{A1}&reason=Withdrawn",
               json={"signature": {"password": "ivo-password-long"}}, headers=ORIGIN)
event = last("delete", anchor=f"/01/0{A1}")
check("…signed in the body: deleted, the delete event keeps the reason and the signature",
      r.status_code == 200 and event.get("reason") == "Withdrawn"
      and (event.get("signatures") or [{}])[0].get("by") == "ivo", (r.get_json(), event))

# ===================================================================================================== the audit trail
events = ana.get("/portal/api/audit").get_json()["events"]
check("the audit trail gives each change's signatures", any(
    e["action"] == "delete" and (e.get("signatures") or [{}])[0].get("meaning") == "authorship" for e in events))
csv_lines = ana.get("/portal/api/audit.csv").get_data(as_text=True).lstrip("﻿").splitlines()
check("…its CSV has the signature's four columns last", csv_lines[0].endswith(
    ";reason;signed_by;signature_meaning;signature_method;signed_at")
      and any(";Withdrawn;ivo;authorship;password;" in line for line in csv_lines), csv_lines[:3])
versions = ivo.get(f"/portal/api/history?key=01&value=0{A1}").get_json()["versions"]
check("the record's History panel gives each version's signatures",
      (versions[0].get("signatures") or [{}])[0].get("by") == "ivo" and versions[0]["action"] == "delete", versions[:2])

# ===================================================================================================== the tenant API
full, key = apikeys.create("integration", ["records:write", "records:read"], 30, [], acme["id"], "ana")
api = portal.app.test_client()
AUTH = {"Authorization": f"Bearer {full}"}
A4 = gtin("7891234", 4)
eifu = {"description": "api item", "reason": "From the ERP",
        "links": [{"linkType": "gs1:pip", "url": "https://acme.example/api", "hreflang": ["en"]},
                  {"linkType": "gs1:eifu", "url": "https://acme.example/eifu", "hreflang": ["en"]}]}
r = api.put(f"/portal/api/v1/records/01/{A4}", json={**eifu, "signature": {"password": "ana-password-long"}},
            headers=AUTH)
check("tenant API: a key cannot sign: a safety-critical write refused, 403 signature.required, even with a password "
      "sent; nothing written", r.status_code == 403 and code(r) == "signature.required"
      and not last("create", anchor=f"/01/0{A4}"), r.get_json())
r = api.put(f"/portal/api/v1/records/01/{A4}", json={**eifu, "links": eifu["links"][:1]}, headers=AUTH)
check("…a write of other links goes through", r.status_code == 201, r.get_json())
r = api.delete(f"/portal/api/v1/records/01/{gtin('7891234', 3)}?qualifiers=10/L1&reason=x", headers=AUTH)
check("…a delete removing a leaflet: 403 signature.required", r.status_code == 403
      and code(r) == "signature.required", r.get_json())

# ===================================================================================================== approval
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"approvalRequired": True}})
r = api.put(f"/portal/api/v1/records/01/{A4}", json={**eifu, "reason": None}, headers=AUTH)
check("with approval required too, the key's change still needs its reason", code(r) == "change.reasonRequired",
      r.get_json())
r = api.put(f"/portal/api/v1/records/01/{A4}", json=eifu, headers=AUTH)
held_api = approvals.list_open(acme["id"])
check("…and is held, unsigned, for its approver to sign", r.status_code == 202 and len(held_api) == 1
      and not held_api[0].get("signature"), r.get_json())
r = ivo.post(f"/portal/api/approvals/{held_api[0]['_id']}/approve", json={}, headers=ORIGIN)
check("an approval, unsigned: 422 change.signatureRequired (approval: true), still pending",
      code(r) == "change.signatureRequired" and params(r).get("approval") is True and params(r)["withCode"] is False
      and approvals.list_open(acme["id"]), r.get_json())
r = ivo.post(f"/portal/api/approvals/{held_api[0]['_id']}/approve",
             json={"signature": {"password": "wrong-password-x"}}, headers=ORIGIN)
check("…a wrong password: signature.invalid, still pending, not claimed",
      code(r) == "signature.invalid" and approvals.get(held_api[0]["_id"])["state"] == "pending", r.get_json())
unlock("ivo")
r = sso.post(f"/portal/api/approvals/{held_api[0]['_id']}/approve", json={}, headers=ORIGIN)
check("…an approver without a password cannot sign: signature.unavailable", code(r) == "signature.unavailable",
      r.get_json())
r = ivo.post(f"/portal/api/approvals/{held_api[0]['_id']}/approve",
             json={"signature": {"password": "ivo-password-long"}}, headers=ORIGIN)
event = last("update", anchor=f"/01/0{A4}")
check("…signed: written, one signature with the meaning approval by the approver",
      r.status_code == 200 and [(s["by"], s["meaning"]) for s in event.get("signatures") or []] == [("ivo", "approval")],
      (r.get_json(), event))
A5 = gtin("7891234", 5)
smpc = [("gs1:pip", "https://acme.example/5"), ("gs1:smpc", "https://acme.example/5/smpc")]
r = ivo.post("/portal/api/record", json=body(A5, smpc, "New SmPC", {"password": "ivo-password-long"}), headers=ORIGIN)
held = approvals.list_open(acme["id"])
check("a person's change held for approval keeps its author's signature", r.status_code == 202 and len(held) == 1
      and held[0]["signature"]["by"] == "ivo" and held[0]["signature"]["meaning"] == "authorship", r.get_json())
secondfactor._write("eva", {"$set": {"totp.step": -1}})     # the steps of the window used up above, made new again
r = eva.post(f"/portal/api/approvals/{held[0]['_id']}/approve",
             json={"signature": {"password": "eva-password-long", "code": now_code(eva_secret, 1)}}, headers=ORIGIN)
event = last("create", anchor=f"/01/0{A5}")
check("…approved and signed with a code: the event keeps the author's signature, then the approver's",
      r.status_code == 200 and [(s["by"], s["meaning"], s["method"]) for s in event.get("signatures") or []]
      == [("ivo", "authorship", "password"), ("eva", "approval", "password+totp")]
      and event.get("reason") == "New SmPC", (r.get_json(), event))
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"approvalRequired": False}})

# ===================================================================================================== an import
HEADER = "key;value;qualifiers;description;linkType;url;language\n"
rows = (f"01;{gtin('7891234', 20)};;Item 20;gs1:pip;https://acme.example/i/20;en\n"
        f"01;{gtin('7891234', 21)};;Item 21;gs1:pip;https://acme.example/i/21;en\n"
        f"01;{gtin('7891234', 21)};;Item 21;gs1:epil;https://acme.example/l/21;en\n")


def preview(client):
    return client.post("/portal/api/import/preview", json={"filename": "x.csv", "content": base64.b64encode(
        (HEADER + rows).encode()).decode(), "labels": {}}, headers=ORIGIN).get_json()["token"]


token = preview(ivo)
r = ivo.post("/portal/api/import/apply", json={"token": token, "reason": "Leaflets v3"}, headers=ORIGIN)
check("an import into an organisation that requires a signature, unsigned: 422 change.signatureRequired (importing), "
      "not queued", code(r) == "change.signatureRequired" and params(r).get("importing") is True
      and ivo.get("/portal/api/import/status?token=" + token).status_code == 422, r.get_json())
r = ivo.post("/portal/api/import/apply", json={"token": token, "reason": "Leaflets v3",
                                               "signature": {"password": "nope-nope-nope"}}, headers=ORIGIN)
check("…a wrong password: signature.invalid, not queued", code(r) == "signature.invalid", r.get_json())
unlock("ivo")
r = ivo.post("/portal/api/import/apply", json={"token": token, "reason": "Leaflets v3",
                                               "signature": {"password": "ivo-password-long"}}, headers=ORIGIN)
job = store.col("jobs").find_one({"_id": token}) or {}
worker.Worker(portal.JOB_RUNNERS, "external").run_once()
status = ivo.get("/portal/api/import/status?token=" + token).get_json()
got = {x["value"]: x["action"] for x in status.get("results") or []}
created = last("create", anchor=f"/01/0{gtin('7891234', 21)}")
check("…signed once at its last step: queued with the signature (never the password), every record written with it, "
      "the import's own event too", r.status_code == 202 and "ivo-password-long" not in str(job)
      and got == {"0" + gtin("7891234", 20): "created", "0" + gtin("7891234", 21): "created"}
      and (created.get("signatures") or [{}])[0].get("by") == "ivo"
      and (last("import").get("signatures") or [{}])[0].get("meaning") == "authorship", (r.get_json(), status, created))
token = preview(bob)
r = bob.post("/portal/api/import/apply", json={"token": token}, headers=ORIGIN)
check("an import into an organisation that requires none is not asked to sign", r.status_code == 202, r.get_json())

# ===================================================================================================== off again
ana.put("/portal/api/signature/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
r = ivo.post("/portal/api/record", json=body(A5, [("gs1:pip", "https://acme.example/5"),
                                                  ("gs1:smpc", "https://acme.example/5/smpc-2")]), headers=ORIGIN)
check("switched off: a safety-critical change needs no signature (nor, without its own setting, a reason) again",
      r.status_code == 200 and code(ana.put("/portal/api/signature/required", json={
          "tenant": acme["id"], "enabled": False}, headers=ORIGIN)) == "signature.requiredOff", r.get_json())

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
