#!/usr/bin/env python3
"""
Portal session limits and the community notice: the session ends after PORTAL_SESSION_IDLE_MINUTES without use and, whatever the
use, PORTAL_SESSION_MAX_HOURS after the sign-in; the page warns before either end, renews the session
while the user works in it, follows other tabs, and goes to the sign-in page at the end.

The limits are shortened (15 seconds without use, warning 4 seconds before) so the test takes about two
minutes. The server rules are checked with Flask's test client, the page in Chromium (Playwright) against
the in-memory stand-in for the data entry API.

  pip install -r portal/requirements.txt playwright && playwright install chromium
  python dev-tests/portal/test_session.py
"""
import os
import sys
import tempfile
import threading
import time

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
PORT, DATA_ENTRY_PORT = 8198, 3198
IDLE = 15                       # seconds without use
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_session_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_SESSION_IDLE_MINUTES=str(IDLE / 60))
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")   # a real MongoDB when PORTAL_DB_URI is set
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import users  # noqa: E402
users.set_password("tester", "a-long-test-password")
users.create("newcomer", "a-temporary-password", "reader")      # must change the password at sign-in
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)

for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()

BASE = f"http://127.0.0.1:{PORT}/portal/"
ORIGIN = {"Origin": f"http://127.0.0.1:{PORT}"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def signed_in_client(username="tester", password="a-long-test-password"):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": username, "password": password}, headers=ORIGIN)
    return client


# ---------------------------------------------------------------- server rules (test client)
client = signed_in_client()
info = client.get("/portal/api/config").get_json().get("session", {})
check("configuration carries the session limits", info.get("idleSeconds") == IDLE and info.get("warningSeconds") == 4
      and info.get("maxHours") == 12 and 12 * 3600 - 5 <= info.get("endsIn", 0) <= 12 * 3600, info)
check("keep-alive answers the same limits", client.get("/portal/api/session").get_json().get("idleSeconds") == IDLE)

with client.session_transaction("/portal/api/config") as s:                      # signed in longer ago than the absolute limit
    s["since"] = int(time.time()) - 12 * 3600 - 1
answer = client.get("/portal/api/config")
check("absolute limit: a call after 12 hours is refused", answer.status_code == 401
      and answer.get_json().get("code") == "auth.required", answer.status_code)
page = client.get("/portal/")
check("absolute limit: the page goes to the sign-in page with the reason",
      page.status_code == 302 and page.headers["Location"].endswith("login?reason=expired"), page.headers.get("Location"))

client = signed_in_client()
with client.session_transaction("/portal/api/config") as s:                      # session opened before the limit existed
    s.pop("since")
check("a session without a sign-in time keeps working (counted from now)",
      client.get("/portal/api/config").status_code == 200)
with client.session_transaction("/portal/api/config") as s:
    since = s.get("since", 0)
check("… and gets a sign-in time", abs(since - time.time()) < 5, since)

newcomer = signed_in_client("newcomer", "a-temporary-password")
check("keep-alive allowed while a new password is due", newcomer.get("/portal/api/session").status_code == 200)
check("other calls still refused while a new password is due", newcomer.get("/portal/api/records").status_code == 403)

idle = signed_in_client()
renewed = signed_in_client()
time.sleep(IDLE * 0.6)
check("keep-alive within the idle limit", renewed.get("/portal/api/session").status_code == 200)
time.sleep(IDLE * 0.6)
check("idle limit counts from the last call: renewed session still open",
      renewed.get("/portal/api/config").status_code == 200)
check("idle limit: a session without calls for longer is refused", idle.get("/portal/api/config").status_code == 401)


# ---------------------------------------------------------------- server-side session records (finding F-016, ADR 0034)
# The cookie names a session record in the portal's database; signing out, a password change or reset, disabling or
# removing the account and disabling its organisation end the records, so a copy of the cookie stops working too.
import sessions  # noqa: E402
import store  # noqa: E402
import tenants  # noqa: E402

COOKIE = portal.app.config["SESSION_COOKIE_NAME"]


def copy_of(client):
    """A second browser holding a copy of the client's session cookie (as a thief would)."""
    other = portal.app.test_client()
    other.set_cookie(COOKIE, client.get_cookie(COOKIE, path="/portal").value, path="/portal")
    return other


def session_of(client) -> dict:
    with client.session_transaction("/portal/api/config") as s:
        return dict(s)


owner = signed_in_client()
thief = copy_of(owner)
check("a copied cookie works while its session is open", thief.get("/portal/api/config").status_code == 200)
owner.post("/portal/api/logout", json={}, headers=ORIGIN)
answer = thief.get("/portal/api/config")
check("signing out ends the session for a copied cookie too", answer.status_code == 401
      and answer.get_json().get("code") == "auth.required", answer.status_code)
check("…and a copied cookie's page goes to the sign-in page", thief.get("/portal/").status_code == 302)

owner = signed_in_client()
sid = session_of(owner).get("sid", "")
record = store.col("sessions").find_one({"_id": sessions.digest(sid)}) if sid else None
check("the cookie carries a random session id of at least 256 bits", len(sid) >= 43, sid)
check("the database keeps the id's SHA-256, never the id", record is not None and record["_id"] != sid
      and store.col("sessions").count_documents({"_id": sid}) == 0, record)
check("…with the user, how it was opened and when it ends", record and record["user"] == "tester"
      and record.get("via") == "password" and record["expiresAt"] > store.now(), record)
check("…which is at most the absolute limit after the sign-in",
      record and record["expiresAt"] <= record["created"] + portal.timedelta(hours=portal.SESSION_MAX_HOURS), record)
check("the records expire by themselves (TTL index on expiresAt)",
      ([("expiresAt", 1)], {"expireAfterSeconds": 0}) in store.INDEXES.get("sessions", []))
seen = record["seen"] if record else None
owner.get("/portal/api/config")
owner.get("/portal/api/config")
check("calls within a few seconds do not write the record each time",
      (store.col("sessions").find_one({"_id": sessions.digest(sid)}) or {}).get("seen") == seen)
store.col("sessions").update_one({"_id": sessions.digest(sid)},
                                 {"$set": {"seen": store.now() - portal.timedelta(seconds=IDLE)}})
owner.get("/portal/api/config")
renewed_record = store.col("sessions").find_one({"_id": sessions.digest(sid)}) or {}
check("a call after a while renews the record's end (sliding, never past the absolute limit)",
      renewed_record.get("seen", store.now()) > store.now() - portal.timedelta(seconds=5)
      and renewed_record.get("expiresAt", store.now()) > store.now() + portal.timedelta(seconds=IDLE), renewed_record)
capped = store.col("sessions").find_one({"_id": sessions.digest(sessions.open_record("capped", "sso", 600, 60))})
check("a record never outlives the absolute limit, whatever the idle limit",
      capped and capped["via"] == "sso" and capped["expiresAt"] == capped["created"] + portal.timedelta(seconds=60), capped)
store.col("sessions").delete_one({"_id": sessions.digest(sid)})
check("a valid cookie whose record is gone is refused", owner.get("/portal/api/config").status_code == 401)

owner = signed_in_client()
store.col("sessions").update_one({"_id": sessions.digest(session_of(owner)["sid"])}, {"$set": {"user": "newcomer"}})
check("a record of another user does not open the session", owner.get("/portal/api/config").status_code == 401)

owner = signed_in_client()
with owner.session_transaction("/portal/api/config") as s:      # a cookie signed before the records existed
    s.pop("sid")
check("a session opened before the records existed ends (sign in again)",
      owner.get("/portal/api/config").status_code == 401)
check("…with the reason on the sign-in page", owner.get("/portal/").headers.get("Location", "").endswith("?reason=expired"))

owner = signed_in_client()
thief = copy_of(owner)
old_sid = session_of(owner)["sid"]
changed = owner.post("/portal/api/password", json={"currentPassword": "a-long-test-password",
                                                   "newPassword": "another-long-test-password"}, headers=ORIGIN)
check("a password change keeps this browser signed in", changed.status_code == 200
      and owner.get("/portal/api/config").status_code == 200, changed.get_json())
check("…under a new session id", session_of(owner).get("sid") not in (None, old_sid))
check("…and ends the copy of the cookie taken before it", thief.get("/portal/api/config").status_code == 401)
users.set_password("tester", "a-long-test-password")            # back, for the checks below

users.create("victim", "a-long-victim-password", "editor", must_change=False)
victim = signed_in_client("victim", "a-long-victim-password")
thief = copy_of(victim)
admin = signed_in_client()
admin.put("/portal/api/users/victim", json={"disabled": True}, headers=ORIGIN)
admin.put("/portal/api/users/victim", json={"disabled": False}, headers=ORIGIN)
check("disabling an account ends its sessions, even after it is enabled again",
      thief.get("/portal/api/config").status_code == 401 and victim.get("/portal/api/config").status_code == 401)
check("…its records are gone", store.col("sessions").count_documents({"user": "victim"}) == 0)
victim = signed_in_client("victim", "a-long-victim-password")
admin.post("/portal/api/users/victim/reset", json={}, headers=ORIGIN)
check("an administrator's password reset ends the user's sessions",
      store.col("sessions").count_documents({"user": "victim"}) == 0
      and victim.get("/portal/api/config").status_code == 401)
users.set_password("victim", "a-long-victim-password")
victim = signed_in_client("victim", "a-long-victim-password")
users.clear_password("victim")                                  # an administrator's reset by link (mail on)
check("a password removed for a reset by link ends the user's sessions",
      store.col("sessions").count_documents({"user": "victim"}) == 0)

organisation = tenants.create("Copied cookies Ltd", ["7890123"], by="tester")
users.create("member", "a-long-member-password", "editor", must_change=False, tenant=organisation["id"])
member = signed_in_client("member", "a-long-member-password")
thief = copy_of(member)
admin.put(f"/portal/api/tenants/{organisation['id']}", json={"disabled": True}, headers=ORIGIN)
admin.put(f"/portal/api/tenants/{organisation['id']}", json={"disabled": False}, headers=ORIGIN)
check("disabling an organisation ends its users' sessions, even after it is enabled again",
      thief.get("/portal/api/config").status_code == 401
      and store.col("sessions").count_documents({"user": "member"}) == 0)
member = signed_in_client("member", "a-long-member-password")
admin.delete("/portal/api/users/member", headers=ORIGIN)
check("removing an account ends its sessions", store.col("sessions").count_documents({"user": "member"}) == 0)
check("an administrator's own session survives what it did to others", admin.get("/portal/api/config").status_code == 200)


# ---------------------------------------------------------------- the list of one's sessions (F-016's residual, ADR 0066)
# The user sees their open sessions (browser and system read at sign-in, how, when) and ends any other one, or all of
# them but this browser's; nobody else's session can be named, listed or ended.
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.1 Mobile/15E148 Safari/604.1")
AGENTS = {
    FIREFOX: ("firefox", "windows"), IPHONE: ("safari", "ios"),
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 "
    "Edg/131.0.0.0": ("edge", "windows"),
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
    "Safari/537.36": ("chrome", "macos"),
    "Mozilla/5.0 (Linux; Android 14; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/26.0 "
    "Chrome/122.0.0.0 Mobile Safari/537.36": ("samsung", "android"),
    "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
    "Safari/537.36 OPR/115.0.0.0": ("opera", "chromeos"),
    "curl/8.5.0": ("other", "other"), "": ("other", "other"), None: ("other", "other"),
}
check("the browser and system are read from the User-Agent, most specific first",
      all(sessions.agent(ua) == want for ua, want in AGENTS.items()),
      {ua: sessions.agent(ua) for ua, want in AGENTS.items() if sessions.agent(ua) != want})
check("…and nothing but a name from the short lists is kept", all(
    set(sessions.agent(ua)) <= {n for n, _ in sessions.BROWSERS} | {n for n, _ in sessions.SYSTEMS} | {"other"}
    for ua in ("<script>alert(1)</script> Firefox/1", "x" * 10000)))


def client_with(agent, username="tester", password="a-long-test-password"):
    client = portal.app.test_client()
    client.post("/portal/api/login", json={"username": username, "password": password},
                headers={**ORIGIN, "User-Agent": agent})
    return client


store.col("sessions").delete_many({"user": "tester"})
laptop, phone = client_with(FIREFOX), client_with(IPHONE)
record = store.col("sessions").find_one({"_id": sessions.digest(session_of(phone)["sid"])}) or {}
check("a sign-in keeps the browser and system it was made with, not the User-Agent itself",
      record.get("browser") == "safari" and record.get("system") == "ios" and IPHONE not in str(record), record)
listed = laptop.get("/portal/api/sessions")
rows = (listed.get_json() or {}).get("sessions", [])
check("the list gives the user's open sessions, this browser's first and marked", listed.status_code == 200
      and len(rows) == 2 and rows[0]["current"] and not rows[1]["current"]
      and (rows[0]["browser"], rows[0]["system"], rows[1]["browser"], rows[1]["system"])
      == ("firefox", "windows", "safari", "ios"), rows)
check("…with how and when each was opened and last used, as ISO dates",
      all(r["via"] == "password" and r["created"].endswith("Z") and r["seen"].endswith("Z") for r in rows), rows)
check("…named by a part of the digest only: neither the cookie's id nor the whole digest",
      all(len(r["id"]) == sessions.REF_LENGTH for r in rows) and session_of(phone)["sid"] not in listed.get_data(as_text=True)
      and sessions.digest(session_of(phone)["sid"]) not in listed.get_data(as_text=True), rows)
check("…exactly the fields the page shows", all(set(r) == {"id", "via", "browser", "system", "created", "seen", "current"}
                                                for r in rows), rows)
check("the list needs a session", portal.app.test_client().get("/portal/api/sessions").status_code == 401)
users.create("neighbour", "a-long-neighbour-password", "editor", must_change=False)
other_user = client_with(IPHONE, "neighbour", "a-long-neighbour-password")
check("…and nobody else's", {r["id"] for r in laptop.get("/portal/api/sessions").get_json()["sessions"]}
      == {d["_id"][:sessions.REF_LENGTH] for d in store.col("sessions").find({"user": "tester"})}
      and len(other_user.get("/portal/api/sessions").get_json()["sessions"]) == 1)
# mongomock deletes a document whose TTL date has passed when it is read: the record ends in half an hour, and the
# list is asked an hour from now, as MongoDB's TTL monitor (about once a minute) may leave it there that long.
store.col("sessions").insert_one({"_id": "f" * 64, "user": "tester", "via": "password", "created": store.now(),
                                  "seen": store.now(), "expiresAt": store.now() + portal.timedelta(minutes=30)})
real_now = store.now
store.now = lambda: real_now() + portal.timedelta(hours=1)
try:
    later = sessions.list_user("tester")
finally:
    store.now = real_now
check("an expired record is not listed (the TTL monitor may not have run yet)",
      store.col("sessions").count_documents({"_id": "f" * 64}) == 1 and all(r["id"] != "f" * 16 for r in later), later)
store.col("sessions").delete_one({"_id": "f" * 64})
store.col("sessions").insert_one({"_id": "e" * 64, "user": "tester", "created": store.now(), "seen": store.now() -
                                  portal.timedelta(hours=1), "expiresAt": store.now() + portal.timedelta(minutes=5)})
old = [r for r in laptop.get("/portal/api/sessions").get_json()["sessions"] if r["id"] == "e" * sessions.REF_LENGTH]
check("a record made before browsers were kept is listed as an unknown browser, by password, last",
      old and old[0]["browser"] == old[0]["system"] == "other" and old[0]["via"] == "password"
      and laptop.get("/portal/api/sessions").get_json()["sessions"][-1]["id"] == "e" * sessions.REF_LENGTH, old)
store.col("sessions").delete_one({"_id": "e" * 64})

phone_ref = rows[1]["id"]
here_ref = rows[0]["id"]
answer = laptop.delete(f"/portal/api/sessions/{here_ref}", headers=ORIGIN)
check("this browser's own session is not ended from the list (signing out does that)", answer.status_code == 400
      and answer.get_json().get("code") == "sessions.isCurrent" and laptop.get("/portal/api/config").status_code == 200,
      answer.get_json())
neighbour = client_with(FIREFOX, "neighbour", "a-long-neighbour-password")
answer = neighbour.delete(f"/portal/api/sessions/{phone_ref}", headers=ORIGIN)
check("another user cannot end someone's session, even knowing its name", answer.status_code == 404
      and answer.get_json().get("code") == "sessions.unknown" and phone.get("/portal/api/config").status_code == 200,
      answer.get_json())
for bad in ("abc", "g" * sessions.REF_LENGTH, "." * sessions.REF_LENGTH, phone_ref.upper(), phone_ref + "0", "^", ".*"):
    if laptop.delete(f"/portal/api/sessions/{bad}", headers=ORIGIN).status_code != 404:
        check(f"a malformed name ends nothing ({bad!r})", False)
check("malformed names, patterns included, end nothing", phone.get("/portal/api/config").status_code == 200
      and store.col("sessions").count_documents({"user": "tester"}) == 2)
FOREIGN = {"Origin": "https://attacker.example"}
check("ending a session is refused from another site",
      laptop.delete(f"/portal/api/sessions/{phone_ref}", headers=FOREIGN).status_code == 403
      and phone.get("/portal/api/config").status_code == 200)
thief = copy_of(phone)
answer = laptop.delete(f"/portal/api/sessions/{phone_ref}", headers=ORIGIN)
check("the user ends another of their sessions from the list", answer.status_code == 200
      and answer.get_json().get("code") == "sessions.ended", answer.get_json())
check("…and that browser, and every copy of its cookie, is signed out", phone.get("/portal/api/config").status_code == 401
      and thief.get("/portal/api/config").status_code == 401)
check("…while this browser stays signed in", laptop.get("/portal/api/config").status_code == 200)
again = laptop.delete(f"/portal/api/sessions/{phone_ref}", headers=ORIGIN)
check("a session already ended is answered as unknown", again.status_code == 404
      and again.get_json().get("code") == "sessions.unknown", again.get_json())
journal_col = store.col("journal")
ended = journal_col.find_one({"action": "sessions-end", "user": "tester"}, sort=[("at", -1)]) or {}
check("ending a session is in the journal, with how many, in the sessions' category",
      ended.get("detail") == "1" and ended.get("category") == "session", ended)

phone, tablet = client_with(IPHONE), client_with(FIREFOX)
copies = [copy_of(phone), copy_of(tablet)]
answer = laptop.post("/portal/api/sessions/end-others", json={}, headers=ORIGIN)
check("signing out everywhere else ends every other session of the user", answer.status_code == 200
      and answer.get_json().get("code") == "sessions.endedOthers" and answer.get_json().get("count") == 2
      and answer.get_json().get("params") == {"count": 2}, answer.get_json())
check("…every copy of their cookies included", all(c.get("/portal/api/config").status_code == 401
                                                    for c in [phone, tablet, *copies]))
check("…but not this browser's, nor anybody else's", laptop.get("/portal/api/config").status_code == 200
      and neighbour.get("/portal/api/config").status_code == 200
      and [r["current"] for r in laptop.get("/portal/api/sessions").get_json()["sessions"]] == [True])
ended = journal_col.find_one({"action": "sessions-end", "user": "tester"}, sort=[("at", -1)]) or {}
check("…and is in the journal with the count", ended.get("detail") == "2", ended)
answer = laptop.post("/portal/api/sessions/end-others", json={}, headers=ORIGIN)
check("with no other session, it ends none", answer.status_code == 200 and answer.get_json().get("count") == 0)
check("signing out everywhere else needs a session and is refused from another site",
      portal.app.test_client().post("/portal/api/sessions/end-others", json={}, headers=ORIGIN).status_code == 401
      and laptop.post("/portal/api/sessions/end-others", json={}, headers=FOREIGN).status_code == 403)
users.remove("neighbour")

# ---------------------------------------------------------------- the client's address (finding F-004)
# The installation's proxy sets X-Forwarded-For to the one client address it resolved through its trusted proxies
# (frontend_proxy_server/nginx.conf); what a client wrote before it reaches the portal only when nginx is bypassed or
# misconfigured, and must never be the address the throttle counts or the audit trail records.
import store  # noqa: E402
from datetime import timedelta  # noqa: E402

portal.FAILURE_PAUSE = 0                                 # the half second after each wrong password, not tested here
anonymous = portal.app.test_client()
for n in range(portal.MAX_ADDRESS_FAILURES):            # a first address rotated at every attempt, as a forger would
    anonymous.post("/portal/api/login", json={"username": f"nobody{n}", "password": "wrong"},
                   headers={**ORIGIN, "X-Forwarded-For": f"10.9.8.{n}, 198.51.100.7"})
answer = anonymous.post("/portal/api/login", json={"username": "tester", "password": "a-long-test-password"},
                        headers={**ORIGIN, "X-Forwarded-For": "10.9.8.250, 198.51.100.7"})
check("throttle per address: a forged first X-Forwarded-For address rotated at every attempt does not escape it",
      answer.status_code == 429 and answer.get_json().get("code") == "auth.locked", answer.status_code)
for n in range(portal.MAX_ADDRESS_FAILURES):            # failures from 198.51.100.8 naming a victim's address first
    anonymous.post("/portal/api/login", json={"username": f"nobody{n}", "password": "wrong"},
                   headers={**ORIGIN, "X-Forwarded-For": "203.0.113.20, 198.51.100.8"})
answer = portal.app.test_client().post("/portal/api/login", json={"username": "tester", "password": "a-long-test-password"},
                                       headers={**ORIGIN, "X-Forwarded-For": "203.0.113.20"})
check("…and failures cannot be charged to another address by writing it first", answer.status_code == 200,
      answer.status_code)
store.col("login_failures").delete_many({})
anonymous.post("/portal/api/login", json={"username": "tester", "password": "wrong"},
               headers={**ORIGIN, "X-Forwarded-For": "10.9.8.7, 203.0.113.21"})
traced = store.col("journal").find_one({"action": "login-failed", "user": "tester"}) or {}
check("the audit trail records the address the proxy set, not the one the client wrote",
      traced.get("detail") == "203.0.113.21", traced.get("detail"))
store.col("login_failures").delete_many({})

# ---------------------------------------------------------------- failed sign-ins naming no account (ADR 0031 §2.3)
# Counted per hour, one journal event per finished hour; a failure naming an account is journalled at once (above).
import failcount  # noqa: E402
import journal  # noqa: E402

failcount._counters().delete_many({})
events_before = store.col("journal").count_documents({"action": "login-failed"})
for n, address in enumerate(["203.0.113.40", "203.0.113.41", "203.0.113.40", "203.0.113.42"]):
    anonymous.post("/portal/api/login", json={"username": f"ghost{n}", "password": "wrong"},
                   headers={**ORIGIN, "X-Forwarded-For": address})
anonymous.post("/portal/api/login", json={"username": "", "password": "x"}, headers={**ORIGIN, "X-Forwarded-For": "203.0.113.43"})
counters = list(failcount._counters().find({}))
check("failed sign-ins naming no account write no journal event each",
      store.col("journal").count_documents({"action": "login-failed"}) == events_before,
      store.col("journal").count_documents({"action": "login-failed"}) - events_before)
check("…they are counted in one document of the hour, with the addresses seen (an empty name too)",
      len(counters) == 1 and counters[0]["n"] == 5 and counters[0]["kind"] == "sign-in"
      and sorted(counters[0]["addrs"]) == ["203.0.113.40", "203.0.113.41", "203.0.113.42", "203.0.113.43"]
      and counters[0]["hour"].minute == 0 and counters[0]["journaled"] is False
      and counters[0]["expiresAt"] > counters[0]["hour"] + timedelta(days=failcount.KEEP_DAYS), counters)
check("…the sign-in throttle still counts them per address",
      store.col("login_failures").count_documents({"key": "addr:203.0.113.40"}) == 2)
for n in range(failcount.SAMPLE + 5):
    failcount.note("sign-in", f"198.51.100.{100 + n}")
counter = failcount._counters().find_one({})
check(f"…at most {failcount.SAMPLE} addresses kept, whatever the crowd", counter["n"] == 5 + failcount.SAMPLE + 5
      and len(counter["addrs"]) == failcount.SAMPLE, counter)
check("the hour in progress is not journalled yet", failcount.journal_closed_hours() == 0
      and store.col("journal").count_documents({"action": "login-failed"}) == events_before)
check("the worker's hourly housekeeping runs it", failcount.journal_closed_hours in portal.HOUSEKEEPING)
_real_now = store.now
store.now = lambda: _real_now() + timedelta(hours=1)
_real_append = journal.append
journal.append = lambda *a, **k: (_ for _ in ()).throw(OSError("journal unreachable"))
try:
    try:
        failcount.journal_closed_hours()
        refused = False
    except OSError:
        refused = True
    check("a journal that cannot be written gives the counter back, for the next run",
          refused and failcount._counters().find_one({})["journaled"] is False)
    journal.append = _real_append
    written = failcount.journal_closed_hours()
    again = failcount.journal_closed_hours()
finally:
    journal.append = _real_append
    store.now = _real_now
summary = store.col("journal").find_one({"action": "login-failed", "count": {"$exists": True}}) or {}
check("after the hour: one journal event, once, however many workers run", written == 1 and again == 0
      and store.col("journal").count_documents({"action": "login-failed"}) == events_before + 1, (written, again))
check("…by '-' in the operator's trail, sealed, with the count, the hour and the first addresses",
      summary.get("user") == "-" and "tenant" not in summary and summary.get("count") == counter["n"]
      and summary.get("seq") is not None and f'{counter["n"]} failed sign-ins with a user name of no account' in summary.get("detail", "")
      and f'{counter["hour"]:%Y-%m-%d %H:00} and' in summary.get("detail", "") and "203.0.113.41" in summary.get("detail", "")
      and summary.get("detail", "").endswith("and others"), summary)
_actions, _ = journal.counts(journal.scope_query(None, operator_view=True), counter["hour"],
                             counter["hour"] + timedelta(hours=3))
check("…the overview counts the failures it stands for", _actions.get("login-failed", 0) >= counter["n"], _actions)
failcount._counters().delete_many({})
store.col("login_failures").delete_many({})


# ---------------------------------------------------------------- no lock by user name alone (finding F-005)
# Wrong passwords for a user name delay that user name from that address only, more after each failure; an address
# is limited whatever the user names it tries; the owner signs in from elsewhere.
def sign_in_from(address, password, username="tester"):
    return portal.app.test_client().post("/portal/api/login", json={"username": username, "password": password},
                                         headers={**ORIGIN, "X-Forwarded-For": address})


answers = [sign_in_from("198.51.100.30", "wrong") for _ in range(portal.MAX_LOGIN_FAILURES + 3)]
check("five and more wrong passwords from one address: 401, then a wait from that address",
      [a.status_code for a in answers[:portal.FREE_FAILURES]] == [401] * portal.FREE_FAILURES
      and all(a.status_code == 429 for a in answers[portal.FREE_FAILURES:]), [a.status_code for a in answers])
for _ in range(portal.FREE_FAILURES):                    # a second guessing address: the user name counts six failures
    sign_in_from("198.51.100.31", "wrong")
check("the account's owner still signs in from another address (six failures of the user name from two addresses)",
      portal.throttle.count("user:tester") >= portal.MAX_LOGIN_FAILURES
      and sign_in_from("203.0.113.31", "a-long-test-password").status_code == 200)
waiting = sign_in_from("198.51.100.30", "a-long-test-password")
body = waiting.get_json() or {}
check("from the guessing address even the right password waits: 429 auth.wait with seconds and Retry-After",
      waiting.status_code == 429 and body.get("code") == "auth.wait"
      and 0 < body.get("params", {}).get("seconds", 0) <= portal.FIRST_DELAY_SECONDS
      and waiting.headers.get("Retry-After") == str(body["params"]["seconds"]), (waiting.status_code, body))
check("the wait is not a failure: the address's own count did not grow while it waited",
      portal.throttle.count("user-addr:tester|198.51.100.30") == portal.FREE_FAILURES)
store.col("login_failures").update_many({"key": "user-addr:tester|198.51.100.30"},
                                        {"$set": {"at": store.now() - timedelta(seconds=portal.FIRST_DELAY_SECONDS + 1)}})
check("once the wait has passed, the right password signs in from that address too",
      sign_in_from("198.51.100.30", "a-long-test-password").status_code == 200)
check("…and a sign-in forgets the user name's failures from that address",
      portal.throttle.count("user-addr:tester|198.51.100.30") == 0)
for n in range(portal.MAX_ADDRESS_FAILURES - 1):         # one address trying many user names (password spraying)
    sign_in_from("198.51.100.40", "wrong", username=f"sprayed{n}")
check("one address may try many user names up to its limit", sign_in_from("198.51.100.40", "a-long-test-password").status_code == 200)
sign_in_from("198.51.100.40", "wrong", username="sprayed-last")
answer = sign_in_from("198.51.100.40", "a-long-test-password")
check("then the address waits 15 minutes whatever the user name (auth.locked in minutes)",
      answer.status_code == 429 and (answer.get_json() or {}).get("code") == "auth.locked"
      and (answer.get_json() or {}).get("params", {}).get("minutes") == 15, answer.get_json())
check("a sign-in of one's own does not reset the address's count",
      portal.throttle.count("addr:198.51.100.40") == portal.MAX_ADDRESS_FAILURES)
signed_in = portal.app.test_client()
signed_in.post("/portal/api/login", json={"username": "tester", "password": "a-long-test-password"},
               headers={**ORIGIN, "X-Forwarded-For": "203.0.113.32"})
for n in range(portal.MAX_LOGIN_FAILURES):              # after the owner signed in: wrong passwords from elsewhere
    sign_in_from(f"198.51.100.5{n}", "wrong")
changed = signed_in.post("/portal/api/password", json={"currentPassword": "wrong", "newPassword": "another-long-password"},
                         headers={**ORIGIN, "X-Forwarded-For": "203.0.113.32"})
check("others' wrong sign-in passwords do not lock the owner's password change",
      changed.status_code != 429 and (changed.get_json() or {}).get("code") == "password.currentWrong",
      (changed.status_code, changed.get_json()))
store.col("login_failures").delete_many({})


# ---------------------------------------------------------------- the page (Chromium)
def sign_in(page):
    page.goto(BASE)
    page.fill("#username", "tester")
    page.fill("#password", "a-long-test-password")
    page.click("#login-submit")
    page.wait_for_url("**/portal/#overview")                  # sign-in opens the overview (ADR 0007)
    page.goto(BASE)
    page.wait_for_function("document.body.dataset.role")


with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda e: (print(f"FAIL page error: {e}"), failures.append(f"page error: {e}")))

    page.goto(BASE + "login")
    notice = "not by GS1 or any GS1 Member Organisation. Whoever operates this installation is responsible"
    check("sign-in page: community notice in the footer", notice in page.inner_text("#notice"), page.inner_text("#notice"))
    sign_in(page)
    check("portal: community notice in the footer", notice in page.inner_text("#notice") and page.is_visible("#notice"))
    check("no warning right after the sign-in", not page.is_visible("#session-dialog"))
    page.wait_for_selector("#session-dialog[open]", timeout=(IDLE + 2) * 1000)
    text = page.inner_text("#session-text")
    check("idle warning shown before the end, with a countdown",
          "because it has not been used" in text and "0:0" in text, text)
    check("idle warning offers to stay signed in and to sign out",
          page.is_visible("#session-continue") and page.is_visible("#session-signout")
          and not page.is_visible("#session-close") and page.inner_text("#session-continue") == "Stay signed in")
    page.click("#session-continue")
    page.wait_for_timeout(500)
    check("staying signed in closes the warning", not page.is_visible("#session-dialog"))
    page.wait_for_timeout(5000)                               # past the first idle limit
    status = page.evaluate("fetch('api/config').then(r => r.status)")
    check("… and renews the session on the server", status == 200, status)

    # Work in the page without server calls: key presses renew the session quietly.
    start = time.time()
    shown = False
    while time.time() - start < IDLE + 6:
        page.keyboard.press("Shift")                            # a key press with no server call
        shown = shown or page.is_visible("#session-dialog")
        page.wait_for_timeout(1500)
    check("key presses count as use: no warning while working", not shown)
    check("… and the page is still signed in", "/portal/" in page.url and "login" not in page.url, page.url)

    # Other tabs: calls made in one tab keep the other one open.
    other = ctx.new_page()
    other.goto(BASE)
    other.wait_for_function("document.body.dataset.role")
    start = time.time()
    shown = False
    while time.time() - start < IDLE + 4:
        other.evaluate("fetch('api/session')")               # not through api(): renews the server only
        other.evaluate("localStorage.setItem('gs1resolver.portal.lastContact', String(Date.now()))")
        shown = shown or page.is_visible("#session-dialog")
        page.wait_for_timeout(2000)
    check("a call in another tab keeps this tab open", not shown and "login" not in page.url, page.url)
    other.close()

    # Without use the page goes to the sign-in page, which explains why.
    page.wait_for_url("**/login?reason=expired", timeout=(IDLE + 4) * 1000)
    check("idle end: the page goes to the sign-in page", "reason=expired" in page.url, page.url)
    check("… which says the session has ended", "session has ended" in page.inner_text("#login-status"),
          page.inner_text("#login-status"))

    # Absolute limit: a warning that cannot be extended, then the sign-in page.
    portal.SESSION_MAX_HOURS = 12 / 3600                       # 12 seconds after the sign-in
    sign_in(page)
    start = time.time()
    while not page.is_visible("#session-dialog") and time.time() - start < 15:
        page.keyboard.press("Shift")
        page.wait_for_timeout(500)
    text = page.inner_text("#session-text") if page.is_visible("#session-dialog") else ""
    check("absolute limit: warning before the end", "limit of" in text and "sign in again" in text, text)
    check("… without the option to stay signed in", not page.is_visible("#session-continue")
          and page.is_visible("#session-close"))
    page.click("#session-close")
    page.wait_for_timeout(500)
    check("… which can be closed", not page.is_visible("#session-dialog"))
    page.wait_for_url("**/login?reason=expired", timeout=10000)
    check("absolute end: the page goes to the sign-in page", "reason=expired" in page.url, page.url)
    portal.SESSION_MAX_HOURS = 12

    # The list of one's sessions in the Options dialog (ADR 0066): this browser marked, another ended from the list,
    # then every other one at once.
    store.col("sessions").delete_many({"user": "tester"})
    phone_ctx = browser.new_context(locale="en-GB", user_agent=IPHONE)
    phone_page = phone_ctx.new_page()
    sign_in(phone_page)
    sign_in(page)
    page.click("#user-button"); page.click("#menu-options")
    page.wait_for_selector("#sessions-list li:nth-child(2)")
    items = page.locator("#sessions-list li")
    first, second = items.nth(0).inner_text(), items.nth(1).inner_text()
    check("Options: the user's sessions, this browser's first and marked",
          items.count() == 2 and "This browser" in first and "This browser" not in second
          and "Safari on iOS" in second and "Password · signed in" in second, (first, second))
    check("…another one has its own sign-out button, named for screen readers; this browser's has none",
          items.nth(0).locator("button").count() == 0
          and items.nth(1).locator("button").get_attribute("aria-label") == "Sign out of Safari on iOS")
    items.nth(1).locator("button").click()
    page.wait_for_function("() => document.querySelectorAll('#sessions-list li').length === 1")
    check("…ending it from the list leaves this browser alone, says so and offers nothing more to end",
          page.inner_text("#sessions-status") == "Session ended." and page.is_visible("#sessions-none")
          and page.is_disabled("#sessions-end-others"), page.inner_text("#sessions-status"))
    status = phone_page.evaluate("fetch('api/config').then(r => r.status)")
    check("…and the other browser is signed out", status == 401, status)
    sign_in(phone_page)
    page.click("#options-close"); page.click("#user-button"); page.click("#menu-options")
    page.wait_for_selector("#sessions-list li:nth-child(2)")
    page.click("#sessions-end-others")
    page.wait_for_function("() => document.querySelectorAll('#sessions-list li').length === 1")
    check("Sign out of every other session: says how many and leaves only this browser",
          page.inner_text("#sessions-status") == "Sessions ended: 1. Only this browser is still signed in."
          and phone_page.evaluate("fetch('api/config').then(r => r.status)") == 401, page.inner_text("#sessions-status"))
    page.select_option("#locale", "pt-BR")
    page.wait_for_timeout(300)
    check("…in the page's language, at once", "Este navegador" in page.inner_text("#sessions-list")
          and "Senha · entrou em" in page.inner_text("#sessions-list"), page.inner_text("#sessions-list"))
    page.select_option("#locale", "en-GB")
    page.click("#options-close")
    phone_ctx.close()

    # Portuguese wording.
    pt = browser.new_context(locale="pt-BR").new_page()
    sign_in(pt)
    pt.wait_for_selector("#session-dialog[open]", timeout=(IDLE + 2) * 1000)
    check("Portuguese notice in the footer", "não pela GS1 nem por qualquer Organização-Membro GS1" in pt.inner_text("#notice"))
    check("Portuguese warning", "Por falta de uso" in pt.inner_text("#session-text")
          and pt.inner_text("#session-continue") == "Continuar conectado", pt.inner_text("#session-text"))
    pt.click("#session-signout")
    pt.wait_for_url("**/login?reason=signedOut", timeout=5000)
    check("signing out from the warning", "reason=signedOut" in pt.url, pt.url)
    browser.close()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
