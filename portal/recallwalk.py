"""
Recall walk-ups (Documentation/adr/0074-safety-critical-hosts-and-recall-walk-ups.md, section 3): once a day per scope
(each organisation that is not disabled, and the operator's keys, "*"), the request log of the last 24 hours is read for
requests of the link type gs1:recallStatus (in any case, with or without its prefix) answered by a redirect or a choice
whose answering level ("lvl") is less specific than the request's key qualifiers ("q"): a walk-up as Resolution-Match
defines it (web_server/src/web_logic.answering_match(): a record naming the request's serial number covers its batch and
variant). They are grouped by key, request qualifiers (a serial number masked as the log keeps it) and the level that
answered.

The monitor's job runs run() with its other tasks (app.MONITORING); the state of each scope is the monitor's check
"recallwalk:<tenant id>" or "recallwalk:*" (monitor._update(): the alert alert-recall-walkup to the scope's
administrators, a daily reminder while it lasts, the history, alert-recall-walkup-ok when a day passes without any).
Its detail: {"count": requests, "codes": groups, "groups": [{"code", "level", "requests"}] (the first MAX_LINES),
"noLog": the scope keeps no request log}. A scope whose retention is 0 days, or a log that cannot be read, is "unknown":
nothing to say either way, and an alert under way is neither resolved nor reminded.

The strict mode (ADR 0022, section 2.4) answers such requests 404 ("withheld"): they are not walk-ups and are not counted.
"""
import logging
from datetime import timedelta

from pymongo.errors import PyMongoError

import monitor
import requestlog
import store
import tenants

log = logging.getLogger("portal.recallwalk")

KIND = "recallwalk"
EVERY = timedelta(days=1)               # each scope checked once a day
WINDOW = timedelta(hours=24)            # over the requests of the last 24 hours
MAX_LINES = 20                          # groups in a message and on the Resolution tab
UNIT_QUALIFIERS = frozenset({"21", "235"})   # a serial number, a third party controlled serial (as the resolver)
LINK_TYPE = {"$regex": "^(gs1:)?recallstatus$", "$options": "i"}
ANSWERED = ("redirect", "choice")


def doc_id(tenant_id: str | None) -> str:
    return f"{KIND}:{tenant_id or '*'}"


def level_ais(level) -> list[str]:
    """The AIs of a stored level: "/10/L1/21/*" → ["10", "21"]; "" (the key's own record) → []."""
    parts = [p for p in str(level or "").strip("/").split("/") if p != ""]
    return parts[0::2]


def walked(q, level) -> bool:
    """Whether a request with the key qualifiers q ({AI: value}) was answered by a less specific record than it asked
    for: the level names fewer of its qualifiers, and not its serial number (answering_match() in the resolver)."""
    asked = set(q or {})
    named = set(level_ais(level))
    if not asked:
        return False
    return not (asked <= named or asked & named & UNIT_QUALIFIERS)


def find(now, tenant_list: list[dict]) -> dict:
    """The walk-ups of the last 24 hours per scope (a tenant id, or "*" for the codes no organisation holds):
    {scope: {"count": requests, "groups": [{"code", "level", "requests"}], most requested first}}."""
    match = {"t": {"$gte": now - WINDOW, "$lt": now}, "o": {"$in": list(ANSWERED)}, "lt": LINK_TYPE,
             "ai": {"$in": requestlog.KEYS}, "q": {"$exists": True}, "lvl": {"$exists": True}}
    found: dict = {}
    for group in requestlog.events().aggregate([
            {"$match": match},
            {"$group": {"_id": {"ai": "$ai", "v": "$v", "cp": "$cp", "q": "$q", "lvl": "$lvl"}, "n": {"$sum": 1}}}]):
        g, n = group["_id"], group["n"]
        if not walked(g.get("q"), g.get("lvl")):
            continue
        anchor = f"/{g['ai']}/{g['v']}"
        scope = requestlog.owner_of(g.get("cp"), tenant_list) or "*"
        entry = found.setdefault(scope, {"count": 0, "groups": {}})
        key = (anchor + requestlog.qualifier_path(g.get("q")), anchor + str(g.get("lvl") or ""))
        entry["count"] += n
        entry["groups"][key] = entry["groups"].get(key, 0) + n
    return {scope: {"count": entry["count"],
                    "groups": [{"code": code, "level": level, "requests": n}
                               for (code, level), n in sorted(entry["groups"].items(), key=lambda kv: (-kv[1], kv[0]))]}
            for scope, entry in found.items()}


def lines(groups: list[dict], total: int) -> str:
    """The groups as a message lists them: "  /01/…/10/B43  (9) → /01/…", and "(+N)" for those left out."""
    text = "\n".join(f"  {g['code']}  ({g['requests']}) → {g['level']}" for g in groups[:MAX_LINES]) or "-"
    return text + (f"\n  (+{total - MAX_LINES})" if total > MAX_LINES else "")


def due(tenant_id: str | None, now) -> bool:
    """Whether a scope's daily check is due: never checked, or checked a day ago or more."""
    doc = monitor._col().find_one({"_id": doc_id(tenant_id)}) or {}
    return not doc.get("checkedAt") or now - doc["checkedAt"] >= EVERY


def check_scope(tenant_id: str | None, found: dict | None, days: int, now) -> str | None:
    """Stores one scope's result and sends what it calls for (monitor._update()); the message sent, or None.
    found: find()'s result (None: the log could not be read); days: the scope's retention of the request log."""
    if found is None or not days:
        detail = {"count": 0, "codes": 0, "groups": [], "noLog": not days}
        return monitor._update(doc_id(tenant_id), "unknown", detail, now,
                               ("alert-recall-walkup", "alert-recall-walkup-ok"), tenant=tenant_id)
    entry = found.get(tenant_id or "*") or {"count": 0, "groups": []}
    groups = entry["groups"]
    detail = {"count": entry["count"], "codes": len(groups), "groups": groups[:MAX_LINES], "noLog": False}
    return monitor._update(doc_id(tenant_id), "alert" if groups else "ok", detail, now,
                           ("alert-recall-walkup", "alert-recall-walkup-ok"), tenant=tenant_id,
                           params={"count": entry["count"], "codes": lines(groups, len(groups))},
                           remind_hours=EVERY.total_seconds() / 3600)


def run(now=None) -> dict:
    """The monitor's task: every scope whose daily check is due, checked; {check id: message sent} for those that sent
    one. One replica at a time; nothing when monitoring is off or no scope is due."""
    if not monitor.minutes():
        return {}
    now = now or store.now()
    try:
        with store.lock("recall-walkups", hold_seconds=600, wait_seconds=0):
            tenant_list = tenants.load()
            scopes = [None] + [t["id"] for t in tenant_list if not t.get("disabled")]
            todo = [s for s in scopes if due(s, now)]
            if not todo:
                return {}
            try:
                found = find(now, tenant_list)
            except PyMongoError as exc:
                log.warning("Recall walk-ups not checked, the request log cannot be read: %s", exc)
                found = None
            out = {}
            for scope in todo:
                sent = check_scope(scope, found, requestlog.days_for(scope, tenant_list), now)
                if sent:
                    out[doc_id(scope)] = sent
            return out
    except store.LockTimeout:
        return {}


def view(tenant_id: str | None, tenant_list: list[dict]) -> dict:
    """What the Resolution tab shows: {"checkedAt", "state", "count", "codes", "groups", "noLog"}; noLog follows the
    scope's retention now (0 days: the check has no data)."""
    try:
        doc = monitor._col().find_one({"_id": doc_id(tenant_id)}) or {}
    except PyMongoError:
        doc = {}
    detail = doc.get("detail") or {}
    return {"checkedAt": store.iso(doc.get("checkedAt")) if doc.get("checkedAt") else None,
            "state": doc.get("state"), "count": detail.get("count", 0), "codes": detail.get("codes", 0),
            "groups": list(detail.get("groups") or []), "noLog": not requestlog.days_for(tenant_id, tenant_list)}
