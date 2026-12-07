#!/usr/bin/env python3
"""
Passwords found in public lists of breached passwords (Documentation/adr/0076-breached-passwords-and-api-key-
addresses.md, section 2): the list kept with the portal (its form, letter case ignored), refused wherever a person
chooses a password (a password change, a link that sets one, create_user.py, the first administrator from .env) with
nothing changed, and a correct one found at sign-in: signed in, but the password must be changed first (the reason
given, the other calls refused, journalled once), until a new one is set.

Runs against mongomock with Flask's test client.

  pip install -r portal/requirements.txt mongomock
  python dev-tests/portal/test_breached.py
"""
import gzip
import io
import os
import sys
import tempfile
from contextlib import redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
os.environ.update(DATA_ENTRY_URL="http://127.0.0.1:9/api", SESSION_TOKEN="tok", PORTAL_CONFIG_DIR=CONFIG,
                  PORTAL_DB_NAME=f"devtest_breached_{os.getpid()}", PORTAL_ORIGIN="http://127.0.0.1:8291",
                  PORTAL_COOKIE_SECURE="false", RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "external"
sys.path[:0] = [HERE, PORTAL]

import store  # noqa: E402
import users  # noqa: E402
users.create("root", "root-password-long", "admin", must_change=False)
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import breached  # noqa: E402
import tokens  # noqa: E402

ORIGIN = {"Origin": "http://127.0.0.1:8291"}
BREACHED = "Password1234"                 # in the list, in another letter case
GOOD = "seven-blue-otters-sing"
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def code(r):
    return (r.get_json(silent=True) or {}).get("code")


def sign_in(name, password):
    client = portal.app.test_client()
    r = client.post("/portal/api/login", json={"username": name, "password": password}, headers=ORIGIN)
    return client, r


def events(action, user):
    return store.col("journal").count_documents({"action": action, "user": user})


portal.notify.send = lambda user, template, **params: True

# ===================================================================================================== the list
raw = open(breached.LIST, "rb").read()
words = gzip.decompress(raw).decode("utf-8").splitlines()
check("the list: tens of thousands of passwords, each of at least 12 characters, in lower case, sorted, once each",
      40_000 < len(words) < 60_000 and all(len(w) >= users.MIN_PASSWORD_LENGTH and w == w.lower() for w in words)
      and words == sorted(set(words)), (len(words), words[:3]))
check("…compressed without a time stamp (the tool gives the same bytes again)", raw[4:8] == b"\x00\x00\x00\x00")
check("found(): letter case ignored; a phrase of one's own, an empty value and a value that is not text are not found",
      breached.found(BREACHED) and breached.found("PASSWORD1234") and breached.found("qwertyuiop12")
      and not breached.found(GOOD) and not breached.found("") and not breached.found(None)
      and not breached.found(12345678901234), "")
dockerfile = open(os.path.join(PORTAL, "Dockerfile"), encoding="utf-8").read()
check("…and the portal's image carries it (Dockerfile)", "COPY breached_passwords.txt.gz ./" in dockerfile)
check("…and the passwords the development tests use are not in it", not any(breached.found(p) for p in (
    "root-password-long", "a-long-test-password", "acme-temporary-pw1", "ana-password-long", "eva-password-long")))

# ===================================================================================================== a password change
users.create("ana", "ana-password-long", "editor", must_change=False, email="ana@example.org")
ana, _ = sign_in("ana", "ana-password-long")
r = ana.post("/portal/api/password", json={"currentPassword": "ana-password-long", "newPassword": BREACHED},
             headers=ORIGIN)
check("a password change to a breached password: 422 password.breached, the password unchanged",
      r.status_code == 422 and code(r) == "password.breached" and users.verify("ana", "ana-password-long")
      and not users.verify("ana", BREACHED), r.get_json())
r = ana.post("/portal/api/password", json={"currentPassword": "ana-password-long", "newPassword": "QWERTYUIOP12"},
             headers=ORIGIN)
check("…in any letter case", code(r) == "password.breached", r.get_json())
r = ana.post("/portal/api/password", json={"currentPassword": "ana-password-long", "newPassword": GOOD},
             headers=ORIGIN)
check("…a phrase of one's own: changed", r.status_code == 200 and users.verify("ana", GOOD), r.get_json())

# ===================================================================================================== a link
token = tokens.issue("ana", "reset")
anon = portal.app.test_client()
r = anon.post("/portal/api/password/link", json={"token": token, "newPassword": BREACHED}, headers=ORIGIN)
check("a recovery link with a breached password: 422 password.breached, the password unchanged, the link still usable",
      r.status_code == 422 and code(r) == "password.breached" and users.verify("ana", GOOD) and tokens.peek(token),
      r.get_json())
r = anon.post("/portal/api/password/link", json={"token": token, "newPassword": "ana-second-phrase-x"}, headers=ORIGIN)
check("…another password: set, the link used up", r.status_code == 200 and users.verify("ana", "ana-second-phrase-x")
      and not tokens.peek(token), r.get_json())
users.create("ivo", None, "editor", email="ivo@example.org")
token = tokens.issue("ivo", "invite")
r = anon.post("/portal/api/password/link", json={"token": token, "newPassword": BREACHED}, headers=ORIGIN)
check("an invitation with a breached password: refused alike", code(r) == "password.breached"
      and not (users.get("ivo") or {}).get("hash"), r.get_json())

# ===================================================================================================== signing in
users.set_password("eva", BREACHED.lower(), role="editor")      # chosen before the check
users.update("eva", disabled=False)
store.col("users").update_one({"_id": "eva"}, {"$set": {"mustChange": False}})
eva, r = sign_in("eva", BREACHED.lower())
account = users.get("eva")
check("a sign-in with a password in the list: signed in, told to change it (mustChange), the reason kept, journalled",
      r.status_code == 200 and r.get_json().get("mustChange") is True and account["mustChange"] is True
      and account.get("mustChangeReason") == "breached" and events("password-breached", "eva") == 1
      and users.verify("eva", BREACHED.lower()), (r.get_json(), account))
config = eva.get("/portal/api/config").get_json()
check("…the page learns why (mustChangeReason: breached)", config.get("mustChange") is True
      and config.get("mustChangeReason") == "breached", {k: config.get(k) for k in ("mustChange", "mustChangeReason")})
r = eva.get("/portal/api/records")
check("…other calls refused until the password is changed (403 password.mustChange)",
      r.status_code == 403 and code(r) == "password.mustChange", r.get_json())
again, r = sign_in("eva", BREACHED.lower())
check("…signing in again: still told, journalled once", r.get_json().get("mustChange") is True
      and events("password-breached", "eva") == 1, r.get_json())
r = again.post("/portal/api/password", json={"currentPassword": BREACHED.lower(), "newPassword": BREACHED.upper()},
               headers=ORIGIN)
check("…the new one cannot be another breached password", code(r) == "password.breached", r.get_json())
r = again.post("/portal/api/password", json={"currentPassword": BREACHED.lower(), "newPassword": "eva-own-new-phrase"},
               headers=ORIGIN)
account = users.get("eva")
check("…a new password of one's own: the account usable again, the reason cleared",
      r.status_code == 200 and not account["mustChange"] and not account.get("mustChangeReason")
      and "mustChangeReason" not in (store.col("users").find_one({"_id": "eva"}) or {}), (r.get_json(), account))
users.create("rui", "rui-password-long", "editor", must_change=True)
rui, r = sign_in("rui", "rui-password-long")
check("a temporary password not in the list: told to change it, without the breached reason",
      r.get_json().get("mustChange") is True and rui.get("/portal/api/config").get_json().get("mustChangeReason") is None
      and events("password-breached", "rui") == 0, r.get_json())

# ===================================================================================================== create_user.py
import create_user  # noqa: E402
import getpass  # noqa: E402


def run_cli(username, password):
    kept = getpass.getpass, sys.argv
    getpass.getpass = lambda prompt="": password
    sys.argv = ["create_user.py", username, "--role", "editor"]
    try:
        create_user.main()
        return 0, ""
    except SystemExit as exc:
        return exc.code, str(exc.code)
    finally:
        getpass.getpass, sys.argv = kept


status, text = run_cli("cli-user", BREACHED)
check("create_user.py: a breached password refused, nothing created", status != 0 and "breached" in text
      and users.get("cli-user") is None, text)
status, text = run_cli("cli-user", GOOD)
check("…a password of one's own: created", status == 0 and users.verify("cli-user", GOOD), text)

# ===================================================================================================== the first administrator
kept_load = users.load
users.load = lambda: {}
os.environ.update(PORTAL_ADMIN_USERNAME="first-admin", PORTAL_ADMIN_PASSWORD=BREACHED)
log = io.StringIO()
with redirect_stderr(log):
    portal._bootstrap_admin()
check("the first administrator from .env with a breached password: not created", users.get("first-admin") is None)
os.environ["PORTAL_ADMIN_PASSWORD"] = GOOD
portal._bootstrap_admin()
users.load = kept_load
check("…with a password of one's own: created", users.verify("first-admin", GOOD))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
