"""
Server-side session records of the portal (Documentation/adr/0034-session-records.md, finding F-016).

The signed session cookie carries a random session id (256 bits) under "sid"; the "sessions" collection of the
portal's database keeps one document per open session, under the id's SHA-256 (a copy of the database gives no
usable cookie):

    {"_id": "<sha256 hex>", "user": "maria", "via": "password" | "sso", "created": <date>, "seen": <date>,
     "expiresAt": <date>, "browser": "firefox", "system": "windows"}

browser and system are coarse names read from the User-Agent at sign-in (agent()), from short fixed lists, so that
the user can tell their sessions apart on the list of their sessions (ADR 0066); neither the address nor the whole
User-Agent is kept.

A request is signed in only while its cookie is validly signed (Flask, the idle limit) and names a record of the
same user that has not expired. Ending a record ends the session for every copy of the cookie: signing out ends
this one; a password change ends the others (this browser gets a new id); a password set or cleared, an account
disabled or removed and an organisation disabled end them all (users.py, tenants.py).

expiresAt is the idle limit after the last renewal plus the renewal interval (so the record never ends before the
cookie's own idle limit), capped at the absolute limit after the sign-in; MongoDB removes a document once it has
passed (TTL index, store.py) and the date is also checked here. A record is renewed at most once per renewal
interval (a minute, or a quarter of the idle limit when shorter), not at every request.
"""
import hashlib
import re
import secrets
from datetime import timedelta

import store

COOKIE_KEY = "sid"
VIAS = ("password", "sso")
REF_LENGTH = 16          # the first characters of the digest name a session on the list of one's sessions (ADR 0066)
REF_PATTERN = re.compile(r"[0-9a-f]{%d}" % REF_LENGTH)

# Most specific first: Edge's and Opera's User-Agents also name Chrome and Safari, Chrome's names Safari, and so on.
BROWSERS = (("edge", r"Edg(?:e|A|iOS)?/"), ("opera", r"OPR/|Opera"), ("samsung", r"SamsungBrowser/"),
            ("firefox", r"Firefox/|FxiOS/"), ("chrome", r"Chrome/|CriOS/|Chromium/"), ("safari", r"Safari/"))
SYSTEMS = (("ios", r"iPhone|iPad|iPod"), ("android", r"Android"), ("chromeos", r"CrOS"), ("windows", r"Windows"),
           ("macos", r"Macintosh|Mac OS X"), ("linux", r"Linux|X11"))


def _col():
    return store.col("sessions")


def digest(sid) -> str:
    """The key under which a session id is stored."""
    return hashlib.sha256(str(sid or "").encode("utf-8")).hexdigest()


def renewal_seconds(idle_seconds: float) -> float:
    """How often a record's end is moved forward while the session is used."""
    return min(60.0, idle_seconds / 4)


def _end(created, seen, idle_seconds: float, max_seconds: float):
    return min(seen + timedelta(seconds=idle_seconds + renewal_seconds(idle_seconds)),
               created + timedelta(seconds=max_seconds))


def agent(user_agent) -> tuple:
    """(browser, system) named by a User-Agent, each from BROWSERS / SYSTEMS or "other": all that is kept of it."""
    text = str(user_agent or "")[:512]
    browser = next((name for name, pattern in BROWSERS if re.search(pattern, text)), "other")
    system = next((name for name, pattern in SYSTEMS if re.search(pattern, text)), "other")
    return browser, system


def open_record(user: str, via: str, idle_seconds: float, max_seconds: float, user_agent=None) -> str:
    """A new session of the user; returns its id, for the cookie (only its digest is stored)."""
    if via not in VIAS:
        raise ValueError(f"sign-in method {via!r} unknown")
    sid = secrets.token_urlsafe(32)
    now = store.now()
    browser, system = agent(user_agent)
    _col().insert_one({"_id": digest(sid), "user": user, "via": via, "created": now, "seen": now,
                       "expiresAt": _end(now, now, idle_seconds, max_seconds), "browser": browser, "system": system})
    return sid


def ref(sid) -> str:
    """The name of a session on the list of the user's sessions: the first REF_LENGTH characters of its digest
    (not the id, which only the cookie carries)."""
    return digest(sid)[:REF_LENGTH]


def list_user(user: str, current=None) -> list:
    """The user's open sessions, this browser's first, then the most recently used: [{id, via, browser, system,
    created, seen, current}] (ADR 0066)."""
    mine = digest(current) if isinstance(current, str) and current else None
    rows = [{"id": record["_id"][:REF_LENGTH], "via": record.get("via") if record.get("via") in VIAS else "password",
             "browser": record.get("browser") or "other", "system": record.get("system") or "other",
             "created": record["created"], "seen": record["seen"], "current": record["_id"] == mine}
            for record in _col().find({"user": user, "expiresAt": {"$gt": store.now()}})]
    rows.sort(key=lambda row: (not row["current"], -row["seen"].timestamp()))
    return rows


def _record_end(user: str, keep=None, only=None) -> None:
    """Notes on the account when its sessions were ended other than by signing out (a new password, a reset, signing
    out elsewhere: users field "sessionsEnded" {at, keep, only}, digests), so that a queued import applied in one of
    them stops (finding F-024, Documentation/adr/0041-queued-import-account.md §2.4)."""
    store.col("users").update_one({"_id": user}, {"$set": {"sessionsEnded": {
        "at": store.now(), "keep": digest(keep) if keep else None, "only": only}}})


def ended(record: dict | None, session_digest: str | None, since) -> bool:
    """Whether the account's "sessionsEnded" (record) ended the session named by session_digest after since: every
    session but the kept one, or that one session. A job without its session (prepared before) is not stopped."""
    if not record or not session_digest or not record.get("at") or since is None or record["at"] <= since:
        return False
    if record.get("only"):
        return record["only"] == session_digest
    return record.get("keep") != session_digest


def end_ref(user: str, name: str, keep=None) -> int:
    """Ends the user's session named name on the list (never the one named by keep); returns how many (0 or 1)."""
    if not isinstance(name, str) or not REF_PATTERN.fullmatch(name):
        return 0
    query = {"user": user, "_id": {"$regex": "^" + name}}
    if keep:
        query["_id"]["$ne"] = digest(keep)
    record = _col().find_one(query)
    if not record:
        return 0
    _record_end(user, only=record["_id"])
    return _col().delete_one({"_id": record["_id"], "user": user}).deleted_count


def valid(sid, user: str, idle_seconds: float, max_seconds: float) -> bool:
    """Whether the session id names an open session of the user; renews its end when due."""
    if not isinstance(sid, str) or not 20 <= len(sid) <= 100 or not user:
        return False
    now = store.now()
    record = _col().find_one({"_id": digest(sid), "user": user, "expiresAt": {"$gt": now}})
    if not record:
        return False
    if now - record["seen"] >= timedelta(seconds=renewal_seconds(idle_seconds)):
        _col().update_one({"_id": record["_id"], "user": user},
                          {"$set": {"seen": now, "expiresAt": _end(record["created"], now, idle_seconds, max_seconds)}})
    return True


def end(sid) -> None:
    """Ends one session (signing out)."""
    if isinstance(sid, str) and sid:
        _col().delete_one({"_id": digest(sid)})


def end_user(user: str, keep=None) -> int:
    """Ends every session of the user (but the one named by keep); returns how many."""
    query = {"user": user, **({"_id": {"$ne": digest(keep)}} if keep else {})}
    _record_end(user, keep)
    return _col().delete_many(query).deleted_count


def end_users(names) -> int:
    """Ends every session of these users (an organisation disabled); returns how many."""
    names = list(names)
    return _col().delete_many({"user": {"$in": names}}).deleted_count if names else 0
