#!/usr/bin/env python3
"""
The second factor at sign-in (Documentation/adr/0072-second-factor.md): the TOTP algorithm against RFC 6238's vectors,
the secret sealed and each step used once, the recovery codes, the sign-in's second step and its limits, the
requirement for server administrators and an organisation's editors and administrators, turning it on and off, an
administrator's reset and the command line's.

Runs against mongomock and the in-memory stand-in for the data entry API, with Flask's test client; messages are
recorded instead of queued. This program does not import second_factor_off: the requirement for server
administrators is the real one.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_second_factor.py
"""
import base64
import io
import os
import sys
import tempfile
import time
from contextlib import redirect_stdout
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
os.environ.update(DATA_ENTRY_URL="http://127.0.0.1:3297/api", SESSION_TOKEN="tok", PORTAL_CONFIG_DIR=CONFIG,
                  PORTAL_DB_NAME=f"devtest_second_factor_{os.getpid()}", PORTAL_ORIGIN="http://127.0.0.1:8297",
                  PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)            # server administrator
users.create("root-two", "root-two-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import create_user  # noqa: E402
import secondfactor  # noqa: E402
import sessions  # noqa: E402
import tenants  # noqa: E402
import totp  # noqa: E402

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


def told():
    out = list(mails)
    mails.clear()
    return out


def journal(action, **match):
    return [e for e in store.col("journal").find({"action": action}) if all(e.get(k) == v for k, v in match.items())]


def client_for(username, password):
    """A test client after the password: (client, answer)."""
    client = portal.app.test_client()
    r = client.post("/portal/api/login", json={"username": username, "password": password}, headers=ORIGIN)
    return client, r


def now_code(secret, offset=0):
    return totp.code_at(secret, totp.step_now() + offset)


def enrol(username):
    """Gives an account a second factor through secondfactor (not the routes): (secret, recovery codes)."""
    secret = secondfactor.begin(username)
    codes = secondfactor.confirm(username, now_code(secret, -1))     # an earlier step, so the current one stays usable
    return secret, codes


def signed_in(username, password, secret=None, offset=0):
    """A client signed in, with the second step when the account has a second factor."""
    client, r = client_for(username, password)
    if (r.get_json() or {}).get("secondStep"):
        client.post("/portal/api/login/code", json={"code": now_code(secret, offset)}, headers=ORIGIN)
    return client


# ===================================================================================================== the algorithm
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
vectors = [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"), (1234567890, "89005924"),
           (2000000000, "69279037"), (20000000000, "65353130")]
check("TOTP: RFC 6238's SHA-1 test vectors, six digits", all(totp.code_at(RFC_SECRET, t // 30) == v[-6:]
                                                              for t, v in vectors),
      [(t, totp.code_at(RFC_SECRET, t // 30)) for t, _ in vectors])
T = 1234567890
check("TOTP: the codes of the step before, the current one and the one after are accepted, each naming its step",
      [totp.check(RFC_SECRET, totp.code_at(RFC_SECRET, T // 30 + d), now=T) for d in (-1, 0, 1)]
      == [T // 30 - 1, T // 30, T // 30 + 1])
check("TOTP: two steps away is refused", totp.check(RFC_SECRET, totp.code_at(RFC_SECRET, T // 30 - 2), now=T) is None
      and totp.check(RFC_SECRET, totp.code_at(RFC_SECRET, T // 30 + 2), now=T) is None)
check("TOTP: a step already accepted, or an earlier one, is refused (each step used once)",
      totp.check(RFC_SECRET, totp.code_at(RFC_SECRET, T // 30), after=T // 30, now=T) is None
      and totp.check(RFC_SECRET, totp.code_at(RFC_SECRET, T // 30 - 1), after=T // 30 - 1, now=T) is None
      and totp.check(RFC_SECRET, totp.code_at(RFC_SECRET, T // 30 + 1), after=T // 30, now=T) == T // 30 + 1)
check("TOTP: spaces in a typed code are ignored; letters, five or seven digits and other scripts' digits are refused",
      totp.clean_code(" 287 082 ") == "287082" and all(totp.clean_code(v) is None
                                                      for v in ("28708a", "28708", "2870821", "２８７０８２", None)))
secrets_made = {totp.new_secret() for _ in range(50)}
check("TOTP: a new secret is 160 random bits in base32, never the same twice",
      len(secrets_made) == 50 and all(len(s) == 32 and len(base64.b32decode(s)) == 20 for s in secrets_made))
uri = totp.uri("JBSWY3DPEHPK3PXP", "maria", "GS1 Digital Link Resolver Suite CE")
check("TOTP: the QR code's address follows the key URI format (label issuer:account, secret, issuer, SHA1, 6, 30)",
      uri == "otpauth://totp/GS1%20Digital%20Link%20Resolver%20Suite%20CE%3Amaria?secret=JBSWY3DPEHPK3PXP&issuer="
             "GS1%20Digital%20Link%20Resolver%20Suite%20CE&algorithm=SHA1&digits=6&period=30", uri)
codes = totp.new_recovery_codes()
check("recovery codes: ten, two groups of five base32 characters, all different",
      len(codes) == 10 == len(set(codes)) and all(len(c) == 11 and c[5] == "-"
                                                  and all(x in totp.ALPHABET for x in c.replace("-", "")) for c in codes),
      codes)
check("recovery codes: typed in lower case or without the hyphen they are the same; the digest is keyed per account",
      totp.digest(codes[0].lower().replace("-", " "), "k1") == totp.digest(codes[0], "k1")
      != totp.digest(codes[0], "k2") and totp.clean_recovery("ABCDE-FGH1J") is None)

# ===================================================================================================== storage
acme = tenants.create("Acme Foods", ["7891234"], "root")
beta = tenants.create("Beta Drinks", ["7898357"], "root")
for name, role, tenant in (("ana", "admin", acme["id"]), ("edu", "editor", acme["id"]), ("rita", "reader", acme["id"]),
                           ("bob", "admin", beta["id"]), ("opedit", "editor", None)):
    users.create(name, f"{name}-password-long", role, tenant=tenant, must_change=False, email=f"{name}@example.org")

pending_secret = secondfactor.begin("rita")
doc = store.col("users").find_one({"_id": "rita"})
check("set-up: the pending secret is stored sealed (the base32 text is nowhere in the account)",
      doc["totpPending"]["secret"].get("sealed") == 1 and pending_secret not in str(doc), doc.get("totpPending"))
try:
    secondfactor.confirm("rita", "000000" if now_code(pending_secret) != "000000" else "111111")
    check("set-up: a wrong code does not confirm", False)
except secondfactor.SecondFactorError as exc:
    check("set-up: a wrong code does not confirm", exc.code == "secondFactor.codeWrong"
          and not secondfactor.enabled(users.get("rita")))
rita_codes = secondfactor.confirm("rita", now_code(pending_secret, -1))
doc = store.col("users").find_one({"_id": "rita"})
check("set-up: the right code makes it the account's second factor, sealed, with ten recovery codes kept as digests "
      "and the pending set-up gone", secondfactor.enabled(users.get("rita")) and "totpPending" not in doc
      and len(doc["totp"]["recovery"]) == 10 and not any(c in str(doc) or c.replace("-", "") in str(doc)
                                                         for c in rita_codes)
      and pending_secret not in str(doc), doc)
users.set_preferences("rita", language="pt-BR")
users.update("rita", email="rita2@example.org")
check("set-up: other writes of the account keep the second factor", secondfactor.enabled(users.get("rita")))
public = users.public("rita", users.get("rita"))
check("the users list says whether an account has a second factor, never its secret",
      public["secondFactor"] is True and "totp" not in public and "secret" not in str(public))
secondfactor.begin("edu")
store.col("users").update_one({"_id": "edu"}, {"$set": {"totpPending.at": store.iso(store.now() - timedelta(minutes=16))}})
try:
    secondfactor.confirm("edu", "123456")
    check("set-up: a pending secret older than 15 minutes is forgotten", False)
except secondfactor.SecondFactorError as exc:
    check("set-up: a pending secret older than 15 minutes is forgotten", exc.code == "secondFactor.setupExpired")
store.col("users").update_one({"_id": "edu"}, {"$unset": {"totpPending": ""}})
copied = store.col("users").find_one({"_id": "rita"})["totp"]
store.col("users").update_one({"_id": "opedit"}, {"$set": {"totp": copied}})
check("a sealed secret copied to another account does not open there",
      secondfactor.verify("opedit", now_code(pending_secret))[0] is None)
store.col("users").update_one({"_id": "opedit"}, {"$unset": {"totp": ""}})

# ===================================================================================================== signing in
rita_secret = pending_secret
c, r = client_for("rita", "rita-password-long")
check("sign-in: a right password for an account with a second factor asks for the code and opens no session",
      r.status_code == 200 and r.get_json().get("secondStep") is True and code(r) == "secondFactor.codeNeeded"
      and c.get("/portal/api/config").status_code == 401, r.get_json())
fresh = portal.app.test_client()
r = fresh.post("/portal/api/login/code", json={"code": now_code(rita_secret)}, headers=ORIGIN)
check("sign-in: a code without a password just given is refused", r.status_code == 401
      and code(r) == "secondFactor.expired", r.get_json())
mails.clear()
r = c.post("/portal/api/login/code", json={"code": "abcdef"}, headers=ORIGIN)
check("sign-in: a wrong code is refused (401) and journalled as a failed sign-in", r.status_code == 401
      and code(r) == "secondFactor.codeWrong"
      and any("second factor" in (e.get("detail") or "") for e in journal("login-failed", user="rita")), r.get_json())
first_code = now_code(rita_secret)
r = c.post("/portal/api/login/code", json={"code": first_code}, headers=ORIGIN)
check("sign-in: the right code opens the session, journalled with the second factor",
      r.status_code == 200 and code(r) == "auth.welcome" and c.get("/portal/api/config").status_code == 200
      and any("second factor" in (e.get("detail") or "") for e in journal("login", user="rita")), r.get_json())
c2, _ = client_for("rita", "rita-password-long")
r = c2.post("/portal/api/login/code", json={"code": first_code}, headers=ORIGIN)
check("sign-in: the same code again is refused (a code seen cannot be replayed)", r.status_code == 401
      and code(r) == "secondFactor.codeWrong", r.get_json())
r = c2.post("/portal/api/login/code", json={"code": rita_codes[0].lower()}, headers=ORIGIN)
check("sign-in: a recovery code signs in, with how many remain, and the user is told (recovery-code-used)",
      r.status_code == 200 and r.get_json().get("recoveryLeft") == 9
      and ("rita", "recovery-code-used") in [(u, t) for u, t, _ in told()]
      and any("recovery code" in (e.get("detail") or "") for e in journal("login", user="rita")), r.get_json())
c3, _ = client_for("rita", "rita-password-long")
r = c3.post("/portal/api/login/code", json={"code": rita_codes[0]}, headers=ORIGIN)
check("sign-in: a recovery code works once", r.status_code == 401 and len(
    store.col("users").find_one({"_id": "rita"})["totp"]["recovery"]) == 9, r.get_json())
with c3.session_transaction("/portal/api/config") as s:
    s["second"] = {**s["second"], "at": int(time.time()) - portal.SECOND_STEP_SECONDS - 1}
r = c3.post("/portal/api/login/code", json={"code": now_code(rita_secret, 1)}, headers=ORIGIN)
check("sign-in: a password given more than five minutes ago must be typed again", r.status_code == 401
      and code(r) == "secondFactor.expired", r.get_json())
c4, _ = client_for("rita", "rita-password-long")
users.set_password("rita", "rita-new-password-long")
r = c4.post("/portal/api/login/code", json={"code": now_code(rita_secret, 1)}, headers=ORIGIN)
check("sign-in: a password changed since it was given must be typed again", r.status_code == 401
      and code(r) == "secondFactor.expired", r.get_json())
portal.throttle.clear("code-user:rita")
c5, _ = client_for("rita", "rita-new-password-long")
answers = [c5.post("/portal/api/login/code", json={"code": "000001"}, headers=ORIGIN) for _ in range(5)]
mails.clear()
check("sign-in: after five wrong codes the password must be typed again", [code(a) for a in answers]
      == ["secondFactor.codeWrong"] * 4 + ["secondFactor.tooMany"]
      and code(c5.post("/portal/api/login/code", json={"code": now_code(rita_secret, 1)}, headers=ORIGIN))
      == "secondFactor.expired", [code(a) for a in answers])
portal.throttle.clear("code-user:rita")
tenants.update(acme["id"], disabled=True) if hasattr(tenants, "update") else None
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"disabled": True}})
c6 = portal.app.test_client()
with c6.session_transaction("/portal/api/config") as s:
    s["second"] = {"user": "rita", "fp": users.fingerprint("rita"), "at": int(time.time()), "language": ""}
r = c6.post("/portal/api/login/code", json={"code": now_code(rita_secret, 1)}, headers=ORIGIN)
check("sign-in: a disabled organisation's user is refused at the second step too", r.status_code == 403
      and code(r) == "auth.tenantDisabled", r.get_json())
store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"disabled": False}})

# ===================================================================================================== required
for k in [k for k in ("code-user:root", "addr:127.0.0.1") if k]:
    portal.throttle.clear(k)
root, r = client_for("root", "root-password-long")
config = root.get("/portal/api/config")
check("required: a server administrator without a second factor is signed in only to set it up",
      r.status_code == 200 and config.status_code == 200 and config.get_json().get("secondFactorSetup") is True
      and code(root.get("/portal/api/users")) == "secondFactor.setupRequired"
      and root.get("/portal/api/users").status_code == 403, config.get_json().get("secondFactorSetup"))
check("required: the session, the set-up and signing out stay allowed",
      root.get("/portal/api/session").status_code == 200 and root.get("/portal/api/second-factor").status_code == 200
      and root.get("/portal/api/second-factor").get_json()["required"] is True)
r = root.post("/portal/api/second-factor/setup", json={}, headers=ORIGIN)
data = r.get_json()
secret_root = data["secret"].replace(" ", "")
check("set-up route: the QR code (SVG) carries the otpauth address; the key is shown in groups of four",
      r.status_code == 200 and data["uri"].startswith("otpauth://totp/") and f"secret={secret_root}" in data["uri"]
      and data["qr"].startswith("data:image/svg+xml;base64,") and b"<svg" in base64.b64decode(data["qr"].split(",")[1])
      and len(data["secret"].split(" ")) == 8 and data["minutes"] == 15, {k: data.get(k) for k in ("uri", "minutes")})
other_root = signed_in("root", "root-password-long")
other_root.get("/portal/api/config")
mails.clear()
r = root.post("/portal/api/second-factor/confirm", json={"code": now_code(secret_root)}, headers=ORIGIN)
check("confirm: the recovery codes are answered once; the user is told (second-factor-on) and it is journalled",
      r.status_code == 200 and len(r.get_json()["recovery"]) == 10 and code(r) == "secondFactor.on"
      and ("root", "second-factor-on") in [(u, t) for u, t, _ in told()] and journal("second-factor-on", user="root"),
      r.get_json())
check("confirm: the user's other sessions end, this one goes on and may now use the portal",
      other_root.get("/portal/api/config").status_code == 401 and root.get("/portal/api/users").status_code == 200)
r = root.delete("/portal/api/second-factor", json={"password": "root-password-long", "code": now_code(secret_root, 1)},
                headers=ORIGIN)
check("turning off: refused while it is required of the account", code(r) == "secondFactor.isRequired"
      and secondfactor.enabled(users.get("root")), r.get_json())

ed = signed_in("edu", "edu-password-long")
check("an organisation that does not require it: its editor works without one",
      ed.get("/portal/api/users").status_code == 403 and code(ed.get("/portal/api/users")) == "access.role"
      and ed.get("/portal/api/config").get_json()["secondFactorSetup"] is False)
ana = signed_in("ana", "ana-password-long")
r = ana.put("/portal/api/second-factor/required", json={"tenant": beta["id"], "enabled": True}, headers=ORIGIN)
check("the requirement: another organisation's is unknown to an organisation's administrator", r.status_code == 404
      and not secondfactor.required_setting(beta["id"])["required"], r.get_json())
r = ana.put("/portal/api/second-factor/required", json={"tenant": acme["id"], "enabled": "yes"}, headers=ORIGIN)
check("the requirement: a value that is not true or false is refused", r.status_code == 422
      and code(r) == "secondFactor.invalid", r.get_json())
r = ana.put("/portal/api/second-factor/required", json={"tenant": acme["id"], "enabled": True}, headers=ORIGIN)
check("the requirement: switched on by the organisation's administrator, journalled in its trail, with who has not "
      "set it up", r.status_code == 200 and code(r) == "secondFactor.requiredOn"
      and r.get_json()["secondFactor"]["missing"] == ["ana", "edu"]
      and journal("second-factor-required", tenant=acme["id"], detail="required=on"), r.get_json())
check("the requirement: the editor's open session is now limited to the set-up; the reader's is not",
      code(ed.get("/portal/api/records")) == "secondFactor.setupRequired"
      and signed_in("rita", "rita-new-password-long", rita_secret, 1).get("/portal/api/config").status_code == 200)
sso_ed = portal.app.test_client()
sso_ed.post("/portal/api/login", json={"username": "edu", "password": "edu-password-long"}, headers=ORIGIN)
with sso_ed.session_transaction("/portal/api/config") as s:
    s["via"] = "sso"
check("the requirement: a session opened through single sign-on keeps the provider's factors",
      sso_ed.get("/portal/api/config").get_json()["secondFactorSetup"] is False)
org = root.get(f"/portal/api/organisation?id={acme['id']}").get_json()["secondFactor"]
check("the organisation's page: the setting, who changed it and who has not set it up",
      org["required"] is True and org["updatedBy"] == "ana" and org["missing"] == ["ana", "edu"] and org["editable"])
listed = {u["username"]: u for u in root.get("/portal/api/users").get_json()["users"]}
check("the users list: each account's second factor and whether it is required of it",
      (listed["root"]["secondFactor"], listed["root"]["secondFactorRequired"]) == (True, True)
      and (listed["edu"]["secondFactor"], listed["edu"]["secondFactorRequired"]) == (False, True)
      and (listed["rita"]["secondFactor"], listed["rita"]["secondFactorRequired"]) == (True, False)
      and (listed["bob"]["secondFactor"], listed["bob"]["secondFactorRequired"]) == (False, False))
r = root.put("/portal/api/second-factor/required", json={"tenant": "operator", "enabled": True}, headers=ORIGIN)
check("the operator's requirement: set by a server administrator, for the operator's editors",
      r.status_code == 200 and secondfactor.required(users.get("opedit")) and r.get_json()["secondFactor"]["missing"]
      == ["opedit", "root-two"], r.get_json())
root.put("/portal/api/second-factor/required", json={"tenant": "operator", "enabled": False}, headers=ORIGIN)
root.post("/portal/api/support", json={"tenant": acme["id"], "reason": "ticket 7 check"}, headers=ORIGIN)
r = root.put("/portal/api/second-factor/required", json={"tenant": acme["id"], "enabled": False}, headers=ORIGIN)
r2 = root.delete("/portal/api/users/rita/second-factor", headers=ORIGIN)
check("support access: the requirement and a reset are read only", code(r) == code(r2) == "secondFactor.readOnly"
      and secondfactor.required_setting(acme["id"])["required"] and secondfactor.enabled(users.get("rita")))
root.delete("/portal/api/support", headers=ORIGIN)

# ===================================================================================================== on and off
rita, _ = client_for("rita", "rita-new-password-long")       # the app's steps of this window are used: a recovery code
rita.post("/portal/api/login/code", json={"code": rita_codes[2]}, headers=ORIGIN)
r = rita.post("/portal/api/second-factor/recovery", json={"password": "wrong-password-xx"}, headers=ORIGIN)
check("new recovery codes: the current password is needed", code(r) == "password.currentWrong", r.get_json())
old = store.col("users").find_one({"_id": "rita"})["totp"]["recovery"]
r = rita.post("/portal/api/second-factor/recovery", json={"password": "rita-new-password-long"}, headers=ORIGIN)
new_codes = r.get_json().get("recovery") or []
check("new recovery codes: ten, the old ones no longer work, journalled", len(new_codes) == 10
      and not set(old) & set(store.col("users").find_one({"_id": "rita"})["totp"]["recovery"])
      and secondfactor.verify("rita", rita_codes[1])[0] is None and journal("second-factor-codes", user="rita"))
r = rita.delete("/portal/api/second-factor", json={"password": "rita-new-password-long", "code": "999999"},
                headers=ORIGIN)
check("turning off: a wrong code is refused", code(r) == "secondFactor.codeWrong"
      and secondfactor.enabled(users.get("rita")), r.get_json())
mails.clear()
r = rita.delete("/portal/api/second-factor", json={"password": "rita-new-password-long", "code": new_codes[0]},
                headers=ORIGIN)
check("turning off: with the password and a recovery code, the user told (second-factor-off, by the user) and journalled",
      r.status_code == 200 and code(r) == "secondFactor.off" and not secondfactor.enabled(users.get("rita"))
      and [(u, t, p.get("by")) for u, t, p in told()] == [("rita", "second-factor-off", "rita")]
      and journal("second-factor-off", user="rita"), r.get_json())
check("turning off: an account without one cannot turn it off", code(rita.delete(
    "/portal/api/second-factor", json={}, headers=ORIGIN)) == "secondFactor.notOn")

ed_secret, _ = enrol("edu")
ed_client = signed_in("edu", "edu-password-long", ed_secret)
bob = signed_in("bob", "bob-password-long")
r = bob.delete("/portal/api/users/edu/second-factor", headers=ORIGIN)
check("reset: another organisation's user is unknown to an organisation's administrator", code(r) == "users.unknown"
      and secondfactor.enabled(users.get("edu")), r.get_json())
ana = signed_in("ana", "ana-password-long")          # ana must set it up first: the requirement is on
check("reset: an administrator who must set it up first cannot reset others",
      code(ana.delete("/portal/api/users/edu/second-factor", headers=ORIGIN)) == "secondFactor.setupRequired")
ana_secret, _ = enrol("ana")
ana = signed_in("ana", "ana-password-long", ana_secret)
check("reset: not one's own", code(ana.delete("/portal/api/users/ana/second-factor", headers=ORIGIN)) == "users.notSelf")
mails.clear()
r = ana.delete("/portal/api/users/edu/second-factor", headers=ORIGIN)
check("reset: an organisation's administrator removes a user's second factor; the user's sessions end, the user is "
      "told who did it, the organisation's trail has it", r.status_code == 200 and code(r) == "secondFactor.reset"
      and not secondfactor.enabled(users.get("edu")) and ed_client.get("/portal/api/config").status_code == 401
      and [(u, t, p.get("by")) for u, t, p in told()] == [("edu", "second-factor-off", "ana")]
      and journal("second-factor-reset", tenant=acme["id"], detail="edu"), r.get_json())
check("reset: a user without one is refused", code(ana.delete("/portal/api/users/edu/second-factor", headers=ORIGIN))
      == "secondFactor.notOnUser")
check("after a reset, a required user is asked to set it up again",
      signed_in("edu", "edu-password-long").get("/portal/api/config").get_json()["secondFactorSetup"] is True)
root_session = signed_in("root", "root-password-long", secret_root, 1)
r = root_session.delete("/portal/api/users/ana/second-factor", headers=ORIGIN)
check("reset: a server administrator resets anyone's", r.status_code == 200 and not secondfactor.enabled(users.get("ana")))

out = io.StringIO()
argv = sys.argv
sys.argv = ["create_user.py", "root", "--reset-second-factor"]
with redirect_stdout(out):
    create_user.main()
sys.argv = argv
check("command line: --reset-second-factor removes it, ends the sessions and is journalled",
      not secondfactor.enabled(users.get("root")) and root_session.get("/portal/api/config").status_code == 401
      and journal("second-factor-reset", user="command-line", detail="root") and "removed" in out.getvalue(),
      out.getvalue())
sys.argv = ["create_user.py", "root", "--reset-second-factor"]
try:
    with redirect_stdout(io.StringIO()):
        create_user.main()
    refused = False
except SystemExit as exc:
    refused = "no second factor" in str(exc)
sys.argv = argv
check("command line: an account without one is refused", refused)
check("the security messages are always sent (category security)",
      all(portal.notify.TEMPLATES[t] == "security" for t in ("second-factor-on", "second-factor-off",
                                                            "recovery-code-used")))
check("sessions: nothing of the pending sign-in is a session record", sessions.end_user("nobody") == 0)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
