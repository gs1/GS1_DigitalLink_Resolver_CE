#!/usr/bin/env python3
"""
The addresses an API key may be used from (Documentation/adr/0076-breached-passwords-and-api-key-addresses.md,
section 3): the list cleaned (addresses and networks of both families kept as networks, once each; a value that is
neither, or one that allows every address, refused; at most 20), given when a key is created and changed later by the
scope's administrators (journalled; another scope's key unknown; a revoked key refused; editors refused), and every
call of the tenant API from another address refused (403 api.addressNotAllowed) before the key's rate is counted; a
key without addresses usable from anywhere, as before.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; the client's
address is the last X-Forwarded-For value, as the installation's proxy sets it.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_api_addresses.py
"""
import os
import sys
import tempfile
import threading

from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
DATA_ENTRY_PORT = 3291
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_api_addresses_{os.getpid()}",
                  PORTAL_ORIGIN="http://127.0.0.1:8290", PORTAL_COOKIE_SECURE="false",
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
import tenants  # noqa: E402

threading.Thread(target=make_server("127.0.0.1", DATA_ENTRY_PORT, mock_data_entry.app, threaded=True).serve_forever,
                 daemon=True).start()
ORIGIN = {"Origin": "http://127.0.0.1:8290"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


def refused(values):
    try:
        apikeys.clean_addresses(values)
        return None
    except users.UserError as exc:
        return exc.code, exc.params


portal.notify.send = lambda user, template, **params: True

# ===================================================================================================== the list
check("addresses kept as networks: an IPv4 address /32, an IPv6 network from any of its addresses, once each, in order",
      apikeys.clean_addresses(["203.0.113.10", " 2001:db8:42::7/48 ", "203.0.113.10/32", "198.51.100.0/24", ""])
      == ["203.0.113.10/32", "2001:db8:42::/48", "198.51.100.0/24"])
check("…a text split on white space; nothing (None, [], spaces) is any address",
      apikeys.clean_addresses("203.0.113.10\n198.51.100.7") == ["203.0.113.10/32", "198.51.100.7/32"]
      and apikeys.clean_addresses(None) == [] and apikeys.clean_addresses([]) == [] and apikeys.clean_addresses(" ") == [])
check("…a value that is neither an address nor a network refused, naming it (apikeys.addressInvalid)",
      refused(["203.0.113.10", "example.org"]) == ("apikeys.addressInvalid", {"value": "example.org"})
      and refused(["203.0.113.300"])[0] == "apikeys.addressInvalid" and refused({"a": 1})[0] == "apikeys.addressInvalid")
check("…a network that allows every address refused (0.0.0.0/0, ::/0)",
      refused(["0.0.0.0/0"]) == ("apikeys.addressInvalid", {"value": "0.0.0.0/0"})
      and refused(["::/0"])[0] == "apikeys.addressInvalid")
check("…at most 20 (apikeys.addressTooMany)", refused([f"203.0.113.{n}" for n in range(21)])
      == ("apikeys.addressTooMany", {"max": 20}) and len(apikeys.clean_addresses([f"203.0.113.{n}" for n in range(20)])) == 20)
key = {"addresses": ["203.0.113.10/32", "2001:db8:42::/48", "198.51.100.0/24"]}
check("allowed(): an address in one of the networks (IPv4, IPv6, IPv4 written as IPv6), not one outside, not one "
      "that cannot be read; any address when the key names none",
      apikeys.allowed(key, "203.0.113.10") and apikeys.allowed(key, "198.51.100.200")
      and apikeys.allowed(key, "2001:db8:42:1::9") and apikeys.allowed(key, "::ffff:203.0.113.10")
      and not apikeys.allowed(key, "203.0.113.11") and not apikeys.allowed(key, "2001:db8:43::1")
      and not apikeys.allowed(key, "?") and not apikeys.allowed(key, None)
      and apikeys.allowed({}, "192.0.2.1") and apikeys.allowed({"addresses": []}, "?"))

# ===================================================================================================== the screen
acme = tenants.create("Acme Pharma", ["7891234"], "root")
beta = tenants.create("Beta Health", ["7898357"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("eva", "editor", acme["id"]), ("bob", "admin", beta["id"])):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")


def signed_in(name):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": name, "password": f"{name}-password-long"}, headers=ORIGIN)
    return client


ana, eva, bob = signed_in("ana"), signed_in("eva"), signed_in("bob")
r = ana.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:read"], "addresses": ["203.0.113.10", "nope"]},
             headers=ORIGIN)
check("a key with an address refused: 422 apikeys.addressInvalid, nothing created",
      r.status_code == 422 and code(r) == "apikeys.addressInvalid" and not apikeys.load(acme["id"]), r.get_json())
r = ana.post("/portal/api/keys", json={"name": "ERP", "scopes": ["records:read"],
                                       "addresses": ["203.0.113.10", "2001:db8:42::/48"]}, headers=ORIGIN)
erp_key, erp = r.get_json().get("key"), r.get_json().get("item") or {}
check("a key created with its addresses: kept as networks, shown on the screen and journalled with their count",
      r.status_code == 201 and erp.get("addresses") == ["203.0.113.10/32", "2001:db8:42::/48"]
      and ana.get("/portal/api/keys").get_json()["keys"][0]["addresses"] == ["203.0.113.10/32", "2001:db8:42::/48"]
      and "addresses=2" in (store.col("journal").find_one({"action": "api-key-create"}) or {}).get("detail", ""),
      r.get_json())
r = ana.post("/portal/api/keys", json={"name": "Labels", "scopes": ["records:read"]}, headers=ORIGIN)
open_key, opened = r.get_json().get("key"), r.get_json().get("item") or {}
check("a key without addresses: an empty list (any address), the stored key without the field",
      opened.get("addresses") == [] and "addresses" not in (store.col("api_keys").find_one({"_id": opened["id"]}) or {}))

# ===================================================================================================== the tenant API
api = portal.app.test_client()


def call(key_text, address):
    return api.get("/portal/api/v1/records?limit=1", headers={"Authorization": f"Bearer {key_text}",
                                                              "X-Forwarded-For": address})


r = call(erp_key, "192.0.2.50")
check("a call from another address: 403 api.addressNotAllowed", r.status_code == 403
      and code(r) == "api.addressNotAllowed", r.get_json())
check("…not counted against the key's rate", store.col("api_rate").count_documents(
    {"_id": {"$regex": f"^{erp['id']}:"}}) == 0)
r = call(erp_key, "203.0.113.10")
check("a call from a named address: answered", r.status_code == 200, r.get_json())
r = call(erp_key, "2001:db8:42::1234")
check("…and from an address of a named network", r.status_code == 200, r.get_json())
r = call(erp_key, "10.0.0.1, 203.0.113.10")
check("…the address is the last one the proxy wrote, not one the client put first", r.status_code == 200)
r = call(erp_key, "203.0.113.10, 10.0.0.1")
check("…so a client cannot put a named address first to pass", r.status_code == 403
      and code(r) == "api.addressNotAllowed", r.get_json())
r = call(open_key, "192.0.2.50")
check("a key without addresses: answered from anywhere, as before", r.status_code == 200, r.get_json())
r = api.get("/portal/api/v1/records?limit=1", headers={"Authorization": "Bearer rk_000000000000.wrong",
                                                        "X-Forwarded-For": "203.0.113.10"})
check("an unknown key is still 401 api.keyInvalid (the address is checked after the key)", r.status_code == 401
      and code(r) == "api.keyInvalid", r.get_json())

# ===================================================================================================== changed later
r = eva.put(f"/portal/api/keys/{erp['id']}/addresses", json={"addresses": []}, headers=ORIGIN)
check("an editor cannot change a key's addresses", r.status_code == 403)
r = bob.put(f"/portal/api/keys/{erp['id']}/addresses", json={"addresses": []}, headers=ORIGIN)
check("…nor another organisation's administrator (apikeys.unknown)", code(r) == "apikeys.unknown", r.get_json())
r = ana.put(f"/portal/api/keys/{erp['id']}/addresses", json={"addresses": ["::/0"]}, headers=ORIGIN)
check("…a list refused leaves the key as it was", code(r) == "apikeys.addressInvalid"
      and (store.col("api_keys").find_one({"_id": erp["id"]}) or {}).get("addresses") == ["203.0.113.10/32",
                                                                                          "2001:db8:42::/48"])
r = ana.put(f"/portal/api/keys/{erp['id']}/addresses", json={"addresses": ["192.0.2.0/24"]}, headers=ORIGIN)
event = store.col("journal").find_one({"action": "apikey-addresses"}) or {}
check("the scope's administrator changes them: saved, shown, journalled with the counts before and after",
      r.status_code == 200 and code(r) == "apikeys.addressesSaved" and r.get_json()["item"]["addresses"] == ["192.0.2.0/24"]
      and event.get("tenant") == acme["id"] and "addresses=2->1" in event.get("detail", ""), (r.get_json(), event))
check("…and the calls follow at once", call(erp_key, "192.0.2.50").status_code == 200
      and code(call(erp_key, "203.0.113.10")) == "api.addressNotAllowed")
r = ana.put(f"/portal/api/keys/{erp['id']}/addresses", json={"addresses": []}, headers=ORIGIN)
check("…emptied: any address again", r.status_code == 200 and call(erp_key, "198.18.0.1").status_code == 200)
ana.delete(f"/portal/api/keys/{opened['id']}", headers=ORIGIN)
r = ana.put(f"/portal/api/keys/{opened['id']}/addresses", json={"addresses": ["192.0.2.1"]}, headers=ORIGIN)
check("a revoked key's addresses cannot be changed (apikeys.notActive)", code(r) == "apikeys.notActive", r.get_json())

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
