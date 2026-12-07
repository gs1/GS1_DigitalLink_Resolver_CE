"""
Safety-critical links as a class (Documentation/adr/0073-safety-critical-links.md): every change of one told to the
organisation's administrators, and the scheduled checks of their addresses.

The five types are resolution.SAFETY_CRITICAL (recallStatus, safetyInfo, epil, smpc, eifu), recognised in any case
(finding F-039). A change is found by comparing a record's links before and after a write, by the record's own link
identity (gs1.link_key(): type, languages, context): a safety-critical link added, removed, or kept with another address.

Scheduled checks: per scope (an organisation, or None for the codes no organisation holds) a frequency, "daily" (the
default), "weekly" or "off" (the tenant's "safetyChecks" with …Updated and …By, or the setting SETTING). The worker's
housekeeping calls scheduled_checks() hourly; a scope whose last run is older than its period has its safety-critical
addresses checked by the link checker, counted against its daily budget (ADR 0060). The state of each scope is a
document of the "safety_checks" collection:
    {"_id": "<tenant id>" | "*", "firstSeen", "lastRun", "count", "failedOnce": [url, …], "failing": [{url,
     problem, params, records}], "waitingBudget"}
An address that fails in two runs in a row raises the monitor's alert "safety:<scope>" (monitor._update(): the message,
a daily reminder, the history, and a message when every address answers again).
"""
import logging
from datetime import timedelta

from pymongo.errors import PyMongoError

import gs1
import linkcheck
import monitor
import notify
import resolution
import store
import tenants

log = logging.getLogger("portal.safetylinks")

SETTING = "safety.checks"
TENANT_FIELD = "safetyChecks"
FREQUENCIES = ("daily", "weekly", "off")
DEFAULT = "daily"
PERIODS = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
STATE = "safety_checks"
MAX_LINES = 50                 # lines of an import's summary or an alert
TYPES = {t.lower() for t in resolution.SAFETY_CRITICAL}


class SafetyError(ValueError):
    """A setting refused; code is a message code for the browser."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code = code
        self.params = params


def is_critical(linktype) -> bool:
    """Whether a link type is one of the five, in any case, with or without its gs1: prefix."""
    text = str(linktype or "").strip()
    if ":" in text:
        prefix, _, text = text.partition(":")
        if prefix.lower() != "gs1":
            return False
    return text.lower() in TYPES


# ----------------------------------------------------------------------------------------------- changes
def changes(before, after) -> list[dict]:
    """The safety-critical links added, removed or changed between two lists of a record's links:
    [{"change": "added" | "removed" | "changed", "linktype", "hreflang", "context", "before", "after"}]."""
    old = {gs1.link_key(l): l for l in before or [] if isinstance(l, dict) and is_critical(l.get("linktype"))}
    new = {gs1.link_key(l): l for l in after or [] if isinstance(l, dict) and is_critical(l.get("linktype"))}
    found = []
    for key in sorted(set(old) | set(new)):
        a, b = old.get(key), new.get(key)
        if a and b and (a.get("href") or "") == (b.get("href") or ""):
            continue
        kind = "added" if not a else "removed" if not b else "changed"
        found.append({"change": kind, "linktype": key[0], "hreflang": list(key[1]), "context": list(key[2]),
                      "before": (a or {}).get("href"), "after": (b or {}).get("href")})
    return found


def line(change: dict) -> str:
    """One change as the messages show it: "+ gs1:epil [pt] https://…", "− …", "~ … old → new"."""
    where = "[" + (",".join(change["hreflang"]) or "-") + "]"
    if change["context"]:
        where += " {" + ",".join(change["context"]) + "}"
    if change["change"] == "added":
        return f"+ {change['linktype']} {where} {change['after']}"
    if change["change"] == "removed":
        return f"− {change['linktype']} {where} {change['before']}"
    return f"~ {change['linktype']} {where} {change['before']} → {change['after']}"


def record_text(anchor: str, pairs) -> str:
    """A record as the messages name it: its key and qualifiers in the Digital Link's path form."""
    return anchor + gs1.qualifier_path(list(pairs or []))


def tell(tenant: str | None, record: str, found: list[dict], by: str) -> int:
    """safety-link-changed to the scope's administrators; how many messages were queued. Never raises."""
    try:
        return sum(bool(notify.send(name, "safety-link-changed", record=record, by=by, at=notify.now_text(),
                                    changes="\n".join(line(c) for c in found)))
                   for name in monitor.recipients(tenant))
    except PyMongoError as exc:
        log.warning("Safety-critical change of %s not told: %s", record, exc)
        return 0


def tell_import(batch: list[dict], by: str) -> int:
    """safety-links-imported, one message per scope to its administrators, for the records of an import that changed
    safety-critical links (batch: [{"tenant", "record", "changes"}]). Never raises."""
    sent = 0
    for tenant in sorted({e["tenant"] for e in batch}, key=lambda t: t or ""):
        entries = [e for e in batch if e["tenant"] == tenant]
        lines = [f"{e['record']}: {line(c)}" for e in entries for c in e["changes"]]
        text = "\n".join(lines[:MAX_LINES]) + (f"\n(+{len(lines) - MAX_LINES})" if len(lines) > MAX_LINES else "")
        try:
            for name in monitor.recipients(tenant):
                sent += bool(notify.send(name, "safety-links-imported", count=len(entries), by=by,
                                         at=notify.now_text(), changes=text))
        except PyMongoError as exc:
            log.warning("Safety-critical changes of an import not told: %s", exc)
    return sent


# ----------------------------------------------------------------------------------------------- the setting
def frequency(tenant_id: str | None) -> dict:
    """{"frequency", "updated", "updatedBy"} of a scope (None: the operator's codes)."""
    if tenant_id is None:
        value = store.get_setting(SETTING) or {}
        freq, updated, by = value.get("frequency"), value.get("updated"), value.get("updatedBy")
    else:
        doc = store.col("tenants").find_one({"_id": tenant_id}) or {}
        freq, updated, by = doc.get(TENANT_FIELD), doc.get(TENANT_FIELD + "Updated"), doc.get(TENANT_FIELD + "By")
    return {"frequency": freq if freq in FREQUENCIES else DEFAULT,
            "updated": store.iso(updated) if updated else None, "updatedBy": by}


def set_frequency(tenant_id: str | None, value, user: str) -> tuple[dict, bool]:
    """Sets a scope's frequency; (the setting now, whether it changed)."""
    if value not in FREQUENCIES:
        raise SafetyError("safety.frequencyInvalid")
    before = frequency(tenant_id)["frequency"]
    now = store.now()
    if tenant_id is None:
        store.set_setting(SETTING, {"frequency": value, "updated": store.iso(now), "updatedBy": user})
    else:
        store.col("tenants").update_one({"_id": tenant_id}, {"$set": {TENANT_FIELD: value,
                                                                      TENANT_FIELD + "Updated": now,
                                                                      TENANT_FIELD + "By": user}})
    return frequency(tenant_id), before != value


def _scope_id(tenant_id: str | None) -> str:
    return tenant_id or "*"


def last_run(tenant_id: str | None) -> dict:
    """What the Resolution tab shows: {"lastRun", "count", "failing", "waitingBudget"} of a scope."""
    doc = store.col(STATE).find_one({"_id": _scope_id(tenant_id)}) or {}
    return {"lastRun": store.iso(doc.get("lastRun")) if doc.get("lastRun") else None, "count": doc.get("count", 0),
            "failing": list(doc.get("failing") or []), "waitingBudget": bool(doc.get("waitingBudget"))}


def view(tenant_id: str | None) -> dict:
    return {**frequency(tenant_id), **last_run(tenant_id)}


# ----------------------------------------------------------------------------------------------- the checks
def addresses(lines: list[dict], tenant_list: list[dict]) -> dict:
    """The safety-critical addresses of every record, per scope: {scope (tenant id or None): {url: [record, …]}}.
    lines: the data entry API's summary with links."""
    found: dict = {}
    for entry in lines:
        anchor = entry.get("anchor") or ""
        if not gs1.split_anchor(anchor):
            continue
        scope = tenants.owner(anchor, tenant_list)
        record = record_text(anchor, gs1.pairs_from(entry.get("qualifiers")))
        for link in entry.get("links") or []:
            if isinstance(link, dict) and is_critical(link.get("linktype")) and link.get("href"):
                names = found.setdefault(scope, {}).setdefault(link["href"], [])
                label = f"{record} {link['linktype']}"
                if label not in names:
                    names.append(label)
    return found


FIRST_WAIT = timedelta(hours=1)    # a scope seen for the first time is first checked an hour later


def due(tenant_id: str | None, now) -> bool:
    """Whether a scope's checks are due: its period has passed since its last run; a scope never run is first checked
    FIRST_WAIT after the housekeeping first saw it (an installation just started, or an organisation just created,
    sends no requests at once)."""
    freq = frequency(tenant_id)["frequency"]
    if freq == "off":
        return False
    sid = _scope_id(tenant_id)
    doc = store.col(STATE).find_one({"_id": sid}) or {}
    if doc.get("lastRun"):
        return now - doc["lastRun"] >= PERIODS[freq]
    if not doc.get("firstSeen"):
        store.col(STATE).update_one({"_id": sid}, {"$set": {"firstSeen": now}}, upsert=True)
        return False
    return now - doc["firstSeen"] >= FIRST_WAIT


def check_scope(tenant_id: str | None, urls: dict, now) -> dict:
    """Checks one scope's addresses (urls: {url: [record, …]}) and updates its state and alert; the new state."""
    sid = _scope_id(tenant_id)
    state = store.col(STATE).find_one({"_id": sid}) or {}
    try:
        linkcheck.reserve(tenant_id, len(urls))
    except linkcheck.OverBudget:
        store.col(STATE).update_one({"_id": sid}, {"$set": {"waitingBudget": True}}, upsert=True)
        return {"waitingBudget": True}
    results = linkcheck.check_many(sorted(urls)) if urls else {}
    failed = sorted(u for u, r in results.items() if not r.get("ok"))
    once = set(state.get("failedOnce") or [])
    failing = [{"url": u, "problem": results[u].get("problem"), "params": results[u].get("params") or {},
                "records": urls[u][:10]} for u in failed if u in once]
    doc = {"lastRun": now, "count": len(urls), "failedOnce": failed, "failing": failing, "waitingBudget": False}
    store.col(STATE).update_one({"_id": sid}, {"$set": doc}, upsert=True)
    text = "\n".join(f"  {f['url']} ({f['problem'] or '-'}) — {', '.join(f['records'])}"
                     for f in failing[:MAX_LINES]) or "-"
    monitor._update(f"safety:{sid}", "alert" if failing else "ok",
                    {"count": len(failing), "urls": [f["url"] for f in failing[:MAX_LINES]]}, now,
                    ("alert-safety-links", "alert-safety-links-ok"), tenant=tenant_id,
                    params={"count": len(failing), "links": text}, remind_hours=24)
    return doc


def scheduled_checks(read_summary, now=None) -> dict:
    """The housekeeping task: every scope that is due checked; {scope id: count of failing addresses, or "budget"}.
    read_summary: a function returning the data entry API's summary with links (app.summary_with_links). One replica
    at a time; nothing when no scope is due."""
    now = now or store.now()
    try:
        with store.lock("safety-checks", hold_seconds=3600, wait_seconds=0):
            tenant_list = tenants.load()
            scopes = [None] + [t["id"] for t in tenant_list if not t["disabled"]]
            todo = [s for s in scopes if due(s, now)]
            if not todo:
                return {}
            found = addresses(read_summary(), tenant_list)
            out = {}
            for scope in todo:
                state = check_scope(scope, found.get(scope, {}), now)
                out[_scope_id(scope)] = "budget" if state.get("waitingBudget") else len(state.get("failing") or [])
            return out
    except store.LockTimeout:
        return {}
