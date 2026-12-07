"""
Monitoring and alerts by e-mail (Documentation/adr/0008-monitoring-and-alerts.md).

The job worker calls run() every PORTAL_MONITOR_MINUTES (app.MONITORING, worker.py); one replica at a time does the
checks (the "monitor" lock, not waited for). Each check keeps a document in the portal's collection "alerts":

    {_id: "resolver" | "settings" | "backup" | "certificate" | "logspace" | "gcptable" | "journal" | "secrets" | "hostname" | "404:*" |
          "404:<tenant id>",
     state: "ok" | "alert" | "unknown", since, checkedAt, failures, detail, notifiedAt, notifiedLevel, tenant}

Each alert raised is also recorded in "alert_history" (Documentation/adr/0013-administration-and-navigation.md):

    {_id, check: "resolver" | … | "404:<scope>", kind, tenant, raisedAt, endedAt (None while it lasts), endedAs
     ("ok" | "unknown"), detail, expiresAt}

kept HISTORY_DAYS after it was raised. A change of state decides the messages (category "alerts" of notify.py): one when a check goes into alert, a
reminder every REMIND_HOURS while it lasts, one when it is resolved (not for spikes of 404, which simply end). The
request log's space (Documentation/adr/0006-resolver-request-log.md, section 9) is an alert from SPACE_ALERT % of its
limit, with a message at each step of SPACE_STEP points it reaches (80, 85, 90, 95, 100) instead of daily reminders.
GS1's GCP length table in use (Documentation/adr/0015-gcp-length-table.md) is an alert from PORTAL_MONITOR_GCP_DAYS
days after the date GS1 gave it, reminded every GCP_REMIND_DAYS days.
The journal's hash chains (Documentation/adr/0026-journal-integrity.md, section 2.5) are an alert while the last
verification (the worker's daily one, or an administrator's) found a chain broken.
The resolver's caches of the portal's settings (finding F-033, Documentation/adr/0053-settings-age.md) are an alert
while the resolver's heartbeat, through the proxy, says "settings": "stale".
The example secrets of .env.example (Documentation/adr/0062-example-secrets-watched.md) are an alert, checked once an
hour and reminded every SECRETS_REMIND_DAYS days, while MongoDB's root password or the first portal user's password is
still the example outside development.
The host's nginx (finding F-022, Documentation/adr/0039-known-public-names.md §2.4) is an alert, checked once an hour
and reminded every HOSTNAME_REMIND_DAYS days, while a request for the installation's address under a made-up host
name (FORGED_HOST) is answered with that name in its Location or Link header: a site written before ADR 0039, which
redirected to the client's Host, until the installer is run again.
Server administrators receive the installation's alerts; an organisation's administrators its spikes of 404.

Settings (section 3.4 of the ADR):
  PORTAL_MONITOR_MINUTES       how often the worker checks; 0: monitoring off                       (5)
  PORTAL_MONITOR_URL           the resolver through the proxy   (http://frontend-proxy-service/.well-known/gs1resolver)
  PORTAL_MONITOR_PROBE         a GS1 Digital Link path of a registered code, checked through the proxy too (empty)
  PORTAL_MONITOR_BACKUP_HOURS  the longest time without a good backup                               (26)
  PORTAL_MONITOR_TLS_HOST      the host whose certificate is checked (empty or localhost: not)      (FQDN)
  PORTAL_MONITOR_CERT_DAYS     an alert when the certificate expires within this many days          (21)
  PORTAL_MONITOR_GCP_DAYS      an alert when GS1's GCP length table in use is this many days old; 0: not checked (90)
  PORTAL_ALERT_404_MIN         the fewest 404 "unknown" in an hour that make a spike                (20)
  PORTAL_ALERT_404_FACTOR      how many times the usual hourly number a spike is                     (3)
"""
import logging
import os
import socket
import ssl
from datetime import datetime, timedelta, timezone

import requests
from pymongo.errors import PyMongoError

import gcp
import example_secrets
import journal
import notify
import requestlog
import store
import tenants
import users

log = logging.getLogger("portal.monitor")

COLLECTION = "alerts"
BACKUP_SETTING = "backup.last"
REMIND_HOURS = 24
FAILURES_BEFORE_ALERT = 2
TIMEOUT_SECONDS = 10
CERT_EVERY = timedelta(hours=1)
SPIKE_WINDOW = timedelta(hours=1)
BASELINE_DAYS = 7
TOP_CODES = 5
DEFAULT_URL = "http://frontend-proxy-service/.well-known/gs1resolver"
SPACE_ALERT = 80
SPACE_STEP = 5
CHECKS = ("resolver", "settings", "backup", "certificate", "logspace", "gcptable", "journal", "secrets", "hostname")
SECRETS_EVERY = timedelta(hours=1)    # the first user's password is checked against the example once an hour
SECRETS_REMIND_DAYS = 7
GCP_REMIND_DAYS = 7
HOSTNAME_EVERY = timedelta(hours=1)   # the host's nginx asked under a made-up name once an hour
HOSTNAME_REMIND_DAYS = 7
FORGED_HOST = "made-up-name.invalid"  # a name nobody can own (RFC 2606), sent as the Host of the hostname check
HISTORY = "alert_history"
HISTORY_DAYS = 400


# ----------------------------------------------------------------------------------------------- settings
def _number(name: str, default, kind=int):
    text = (os.environ.get(name, "") or "").strip()
    try:
        value = kind(text) if text else default
        return value if value >= 0 else default
    except ValueError:
        log.warning("%s=%r is not a number: using %s.", name, text, default)
        return default


def minutes() -> float:
    """PORTAL_MONITOR_MINUTES (0: monitoring off)."""
    return _number("PORTAL_MONITOR_MINUTES", 5, float)


def monitor_url() -> str:
    return (os.environ.get("PORTAL_MONITOR_URL", "") or "").strip() or DEFAULT_URL


def probe_path() -> str:
    path = (os.environ.get("PORTAL_MONITOR_PROBE", "") or "").strip()
    return path if path.startswith("/") else ""


def backup_hours() -> float:
    return _number("PORTAL_MONITOR_BACKUP_HOURS", 26, float) or 26


def tls_host() -> str:
    """The host whose certificate is checked: PORTAL_MONITOR_TLS_HOST, else FQDN; "" when it is local."""
    raw = os.environ.get("PORTAL_MONITOR_TLS_HOST")
    host = (raw if raw is not None else os.environ.get("FQDN", "")).strip().lower()
    host = host.split("://")[-1].split("/")[0]
    return "" if host in ("", "localhost", "127.0.0.1", "::1") else host


def cert_days() -> int:
    return _number("PORTAL_MONITOR_CERT_DAYS", 21)


def gcp_days() -> int:
    """PORTAL_MONITOR_GCP_DAYS: the age of GS1's GCP length table that is reported (0: not checked)."""
    return _number("PORTAL_MONITOR_GCP_DAYS", 90)


def spike_min() -> int:
    return max(1, _number("PORTAL_ALERT_404_MIN", 20))


def spike_factor() -> float:
    return _number("PORTAL_ALERT_404_FACTOR", 3, float)


def _col():
    return store.col(COLLECTION)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ----------------------------------------------------------------------------------------------- the checks
def check_resolver() -> tuple[bool, dict]:
    """(answered, detail): the description file through the proxy answers 200, and the probe, when set, a 2xx or
    3xx (redirects are not followed: the target's own server is not the installation's)."""
    url = monitor_url()
    targets = [(url, lambda s: s == 200)]
    probe = probe_path()
    if probe:
        base = url.split("://", 1)[0] + "://" + url.split("://", 1)[-1].split("/", 1)[0]
        targets.append((base + probe, lambda s: 200 <= s < 400))
    for target, good in targets:
        try:
            answer = requests.get(target, timeout=TIMEOUT_SECONDS, allow_redirects=False)
        except requests.RequestException as exc:
            return False, {"url": target, "error": type(exc).__name__}
        if not good(answer.status_code):
            return False, {"url": target, "status": answer.status_code}
    return True, {"url": url, "probe": probe or None}


def heartbeat_url() -> str:
    """The resolver's heartbeat through the proxy: the host of PORTAL_MONITOR_URL, path /heartbeat."""
    url = monitor_url()
    return url.split("://", 1)[0] + "://" + url.split("://", 1)[-1].split("/", 1)[0] + "/heartbeat"


def check_settings() -> tuple[str, dict]:
    """("alert" | "ok" | "unknown", detail) from the resolver's heartbeat (finding F-033,
    Documentation/adr/0053-settings-age.md): an alert while it says "settings": "stale" (a cache of the portal's
    settings could not be read for longer than RESOLVER_SETTINGS_MAX_AGE_S); unknown when it does not answer (the check
    "resolver" covers that) or says nothing about them (a resolver older than the finding)."""
    url = heartbeat_url()
    try:
        answer = requests.get(url, timeout=TIMEOUT_SECONDS, allow_redirects=False)
        found = answer.json() if answer.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return "unknown", {"url": url}
    settings = found.get("settings") if isinstance(found, dict) else None
    state = {"stale": "alert", "current": "ok"}.get(settings, "unknown")
    return state, {"url": url}


def check_backup(now: datetime) -> tuple[str, dict]:
    """("ok" | "alert" | "unknown", detail) from the backup script's record (setting backup.last)."""
    last = store.get_setting(BACKUP_SETTING)
    if not isinstance(last, dict) or not last.get("at"):
        return "unknown", {}
    at = last["at"] if isinstance(last["at"], datetime) else store.parse_iso(str(last["at"]))
    good = last.get("lastOk") or (last["at"] if last.get("ok") else None)
    good = good if isinstance(good, datetime) or good is None else store.parse_iso(str(good))
    detail = {"at": store.iso(at), "ok": bool(last.get("ok")), "file": last.get("file"), "size": last.get("size"),
              "error": last.get("error"), "lastOk": store.iso(good) if good else None,
              "encrypted": last.get("encrypted") if isinstance(last.get("encrypted"), bool) else None}
    if not last.get("ok"):
        return "alert", {**detail, "reason": "failed"}
    if at is None or now - at > timedelta(hours=backup_hours()):
        return "alert", {**detail, "reason": "late", "hours": backup_hours()}
    # a backup written in clear (BACKUP_ENCRYPTION=off; ADR 0044 §2.5); a record without the field (an older script) is
    # not judged
    if last.get("encrypted") is False:
        return "alert", {**detail, "reason": "unencrypted",
                         "error": last.get("error") or "the archives are written unencrypted (BACKUP_ENCRYPTION=off)"}
    return "ok", detail


def tls_expiry(host: str, port: int = 443) -> datetime:
    """When the certificate the host presents expires (raises ssl.SSLError or OSError when it cannot be checked;
    ssl.SSLCertVerificationError when it does not verify, an expired one included)."""
    context = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=TIMEOUT_SECONDS) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            not_after = tls.getpeercert()["notAfter"]
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(not_after), timezone.utc).replace(tzinfo=None)


def check_certificate(now: datetime) -> tuple[str, dict]:
    host = tls_host()
    if not host:
        return "unknown", {"reason": "notChecked"}
    try:
        expires = tls_expiry(host)
    except ssl.SSLCertVerificationError as exc:
        return "alert", {"host": host, "reason": "invalid", "error": (exc.verify_message or str(exc))[:200]}
    except (OSError, ssl.SSLError) as exc:
        return "unknown", {"host": host, "reason": "unreachable", "error": type(exc).__name__}
    days = (expires - now).total_seconds() / 86400
    detail = {"host": host, "expires": store.iso(expires), "days": max(0, int(days))}
    return ("alert" if days < cert_days() else "ok"), detail


def check_space() -> tuple[str, dict]:
    """The request log's space against its limit: ("alert", …) from SPACE_ALERT %, "ok" below, "unknown" without a
    limit or when the database does not give the sizes. detail: used, max (bytes), percent, level (the step reached:
    80, 85 … 100)."""
    limit = requestlog.max_bytes()
    if not limit:
        return "unknown", {"reason": "noLimit"}
    measured = requestlog.space_share()
    if measured is None:
        return "unknown", {"reason": "notMeasured", "max": limit}
    percent = measured["share"] * 100
    level = min(100, int(percent // SPACE_STEP) * SPACE_STEP)
    detail = {"used": measured["used"], "max": limit, "percent": round(percent, 1), "level": level}
    return ("alert" if percent >= SPACE_ALERT else "ok"), detail


def gcp_age(now: datetime | None = None) -> dict | None:
    """The age of GS1's GCP length table in use, from the date GS1 gave it: {date, days, maxDays, old}; None without a
    list. old is False when the check is off (PORTAL_MONITOR_GCP_DAYS=0)."""
    found = gcp.info()
    if not found or not found.get("date"):
        return None
    dated = store.parse_iso(found["date"])
    days = max(0, int(((now or _now()) - dated).total_seconds() // 86400)) if dated else 0
    limit = gcp_days()
    return {"date": found["date"], "days": days, "maxDays": limit, "old": bool(limit) and days >= limit}


def check_gcp_table(now: datetime) -> tuple[str, dict]:
    """("alert" | "ok" | "unknown", detail): the GCP length table GS1 dated PORTAL_MONITOR_GCP_DAYS days ago or more is
    an alert; unknown without a list (it is optional) or with the check off."""
    if not gcp_days():
        return "unknown", {"reason": "notChecked"}
    age = gcp_age(now)
    if age is None:
        return "unknown", {"reason": "none"}
    return ("alert" if age["old"] else "ok"), {"date": age["date"], "days": age["days"], "max": age["maxDays"]}


def check_journal() -> tuple[str, dict]:
    """("alert" | "ok" | "unknown", detail) from the last verification of the journal's chains (journal.checkpoint(),
    once a day, or an administrator's): an alert while a chain is broken; unknown before the first verification.
    detail: at, chains (how many were verified), count and broken ([{chain, kind, seq}], the first ten)."""
    found = journal.last_verification()
    if not found or not found.get("at"):
        return "unknown", {"reason": "notVerified"}
    broken = list(found.get("broken") or [])
    detail = {"at": store.iso(found["at"]), "chains": found.get("chains"), "count": len(broken), "broken": broken[:10]}
    return ("alert" if broken else "ok"), detail


def check_secrets() -> tuple[str, dict]:
    """("alert" | "ok" | "unknown", detail) for the example secrets of .env.example still in use outside development
    (Documentation/adr/0062-example-secrets-watched.md): MongoDB's root password, as portal-db-init found it at its last
    start (the setting security.examples; unknown before it has run with this version), and the first portal user's
    password if it is still PORTAL_ADMIN_PASSWORD's example. detail: names (the settings, never a value), at."""
    if example_secrets.development():
        return "ok", {"names": [], "development": True}
    found = store.get_setting("security.examples")
    names = list((found or {}).get("names") or [])
    admin = os.environ.get("PORTAL_ADMIN_USERNAME", "").strip()
    example = example_secrets.EXAMPLE_VALUES["PORTAL_ADMIN_PASSWORD"]
    if admin and users.verify(admin, example):
        names.append("PORTAL_ADMIN_PASSWORD")
    if found is None and not names:
        return "unknown", {"reason": "notRecorded"}
    detail = {"names": names}
    if found and found.get("at"):
        detail["at"] = store.iso(found["at"])
    return ("alert" if names else "ok"), detail

def forged_answer(url: str) -> requests.Response:
    """The answer to url asked with the Host FORGED_HOST, redirects not followed (raises requests.RequestException)."""
    return requests.get(url, headers={"Host": FORGED_HOST}, allow_redirects=False, timeout=TIMEOUT_SECONDS)


def check_hostname() -> tuple[str, dict]:
    """("alert" | "ok" | "unknown", detail): the installation's address (tls_host(), over http and https) asked with
    the Host FORGED_HOST, not following redirects; an alert when an answer names that host in its Location or Link
    header (the host's nginx, or anything before the installation, repeating the client's Host; ADR 0039 §2.4);
    unknown when the host is local or neither scheme answers. detail: host, reflected (the schemes), location (the
    first such header, cut), unreachable (the schemes that did not answer)."""
    host = tls_host()
    if not host:
        return "unknown", {"reason": "notChecked"}
    reflected, unreachable, location = [], [], ""
    for scheme in ("http", "https"):
        try:
            answer = forged_answer(f"{scheme}://{host}/")
        except requests.RequestException:
            unreachable.append(scheme)
            continue
        for header in ("Location", "Link"):
            value = answer.headers.get(header) or ""
            if FORGED_HOST in value.lower():
                if scheme not in reflected:
                    reflected.append(scheme)
                location = location or value[:200]
    if len(unreachable) == 2:
        return "unknown", {"host": host, "reason": "unreachable", "unreachable": unreachable}
    detail = {"host": host, "reflected": reflected, "unreachable": unreachable}
    if reflected:
        detail["location"] = location
    return ("alert" if reflected else "ok"), detail


def _megabytes(n) -> str:
    return f"{n / requestlog.MEGABYTE:,.0f} MB" if isinstance(n, (int, float)) else ""


def _update_space(now: datetime) -> str | None:
    """Stores the space check's state: a message when it goes into alert and at each higher step, one when it falls
    back below SPACE_ALERT. Returns "alert", "step", "resolved" or None."""
    state, detail = check_space()
    previous = _col().find_one({"_id": "logspace"}) or {}
    was = previous.get("state")
    doc = {"state": state, "checkedAt": now, "detail": detail}
    params = {"percent": int(detail["percent"]) if "percent" in detail else "", "used": _megabytes(detail.get("used")),
              "max": _megabytes(detail.get("max"))}
    sent = None
    if state == "alert":
        doc["since"] = previous.get("since") if was == "alert" else now
        notified = (previous.get("notifiedLevel") or 0) if was == "alert" else 0
        if detail["level"] > notified:
            _tell("alert-log-space", since=_text(doc["since"]), **params)
            sent = "step" if notified else "alert"
            notified = detail["level"]
        doc["notifiedLevel"] = notified
    else:
        doc["since"] = previous.get("since") if was == state else now
        if was == "alert" and state == "ok":
            doc["resolvedAt"] = now
            _tell("alert-log-space-ok", since=_text(previous.get("since")), **params)
            sent = "resolved"
        doc["notifiedLevel"] = None
    _col().update_one({"_id": "logspace"}, {"$set": doc}, upsert=True)
    _remember("logspace", was, state, now, detail, None)
    return sent


def spikes(now: datetime, tenant_list: list[dict]) -> dict[str, dict]:
    """The 404 "unknown" of GS1 primary keys in the last hour per scope ("*" the installation, or a tenant id) with the usual hourly
    number of the BASELINE_DAYS days before: {scope: {"count", "usual", "codes": [[anchor, n]], "spike"}}."""
    start = now - SPIKE_WINDOW
    found: dict[str, dict] = {"*": {"count": 0, "codes": {}}}
    for t in tenant_list:
        found[t["id"]] = {"count": 0, "codes": {}}
    quarter = start.replace(minute=start.minute - start.minute % 15, second=0, microsecond=0)
    # codes nobody registered: requests with a GS1 primary key only, never a robot's probe (ADR 0006, section 14)
    keyed = {"ai": {"$in": requestlog.KEYS}}
    groups = [*requestlog.events().aggregate([
        {"$match": {"t": {"$gte": start, "$lt": now}, "o": "unknown", **keyed}},
        {"$group": {"_id": {"ai": "$ai", "v": "$v", "cp": "$cp"}, "n": {"$sum": 1}}}]),
        # and the counts of automated requests (ADR 0006, section 11), by whole quarters of an hour
        *requestlog.counts().aggregate([
            {"$match": {"b": {"$gte": quarter, "$lt": now}, "o": "unknown", **keyed}},
            {"$group": {"_id": {"ai": "$ai", "v": "$v", "cp": "$cp"}, "n": {"$sum": "$n"}}}])]
    for group in groups:
        g, n = group["_id"], group["n"]
        anchor = f"/{g['ai']}/{g['v']}"
        scopes = ["*"]
        owner = requestlog.owner_of(g.get("cp"), tenant_list)
        if owner:
            scopes.append(owner)
        for scope in scopes:
            found[scope]["count"] += n
            found[scope]["codes"][anchor] = found[scope]["codes"].get(anchor, 0) + n
    today = requestlog.today()
    first = (today - timedelta(days=BASELINE_DAYS)).isoformat()
    last = (today - timedelta(days=1)).isoformat()
    span = {"day": {"$gte": first, "$lte": last}}
    hours = BASELINE_DAYS * 24
    out = {}
    for scope, entry in found.items():
        if scope == "*":
            query = {**span, **keyed}
        else:
            tenant_scope = requestlog.scope_filter(tenant_list, scope, [], False)
            query = {"$and": [tenant_scope, span, keyed]}
        past = sum((doc.get("outcome") or {}).get("unknown", 0)
                   for doc in requestlog.daily().find(query, {"outcome": 1}))
        usual = past / hours
        count = entry["count"]
        codes = sorted(entry["codes"].items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_CODES]
        out[scope] = {"count": count, "usual": round(usual, 1), "codes": [list(c) for c in codes],
                      "spike": count >= spike_min() and count >= spike_factor() * usual}
    return out


# ----------------------------------------------------------------------------------------------- recipients
def recipients(tenant: str | None = None) -> list[str]:
    """Server administrators (tenant None) or the administrators of an organisation."""
    out = []
    for name, account in users.load().items():
        if account.get("role") != "admin" or account.get("disabled"):
            continue
        if tenant is None and users.is_server_admin(account):
            out.append(name)
        elif tenant is not None and account.get("tenant") == tenant:
            out.append(name)
    return sorted(out)


def _tell(template: str, tenant: str | None = None, **params) -> int:
    sent = 0
    for name in recipients(tenant):
        sent += bool(notify.send(name, template, **params))
    return sent


# ----------------------------------------------------------------------------------------------- state
def _update(doc_id: str, state: str, detail: dict, now: datetime, templates: tuple, tenant: str | None = None,
            params: dict | None = None, remind_hours: float = REMIND_HOURS, **extra) -> str | None:
    """Stores a check's new state and sends what the change calls for: templates = (alert, resolved or None), a
    reminder every remind_hours while it lasts. Returns the message sent ("alert", "reminder", "resolved") or None."""
    previous = _col().find_one({"_id": doc_id}) or {}
    was = previous.get("state")
    doc = {"state": state, "checkedAt": now, "detail": detail, **extra}
    if tenant:
        doc["tenant"] = tenant
    sent = None
    if state == "alert":
        doc["since"] = previous.get("since") if was == "alert" else now
        notified = previous.get("notifiedAt") if was == "alert" else None
        if notified is None or now - notified >= timedelta(hours=remind_hours):
            sent = "reminder" if notified is not None else "alert"
            _tell(templates[0], tenant, since=_text(doc["since"]), **(params or {}))
            doc["notifiedAt"] = now
        else:
            doc["notifiedAt"] = notified
    else:
        doc["since"] = previous.get("since") if was == state else now
        if was == "alert" and state == "ok":            # "unknown" (could not check) resolves nothing
            doc["resolvedAt"] = now
            if templates[1]:
                _tell(templates[1], tenant, since=_text(previous.get("since")), **(params or {}))
                sent = "resolved"
        doc["notifiedAt"] = None
    _col().update_one({"_id": doc_id}, {"$set": doc}, upsert=True)
    _remember(doc_id, was, state, now, detail, tenant)
    return sent


# checks kept per scope: "<kind>:<tenant id>", or "<kind>:*" for the installation's own; the failing safety-critical
# links (ADR 0073, safetylinks.py) and the recall walk-ups (ADR 0074 section 3, recallwalk.py) are set by their modules
SCOPED = ("404", "safety", "recallwalk")
KINDS = CHECKS + SCOPED             # the kinds the Alerts screen filters by


def _kind(doc_id: str) -> str:
    """The kind of a check: "404", "safety" (ADR 0073) and "recallwalk" (ADR 0074) are kept per scope, the others
    once."""
    prefix = doc_id.split(":", 1)[0]
    return prefix if prefix in SCOPED and ":" in doc_id else doc_id


def _remember(doc_id: str, was: str | None, state: str, now: datetime, detail: dict, tenant: str | None) -> None:
    """The alert history: a raised alert recorded, an ended one closed; a failure never stops the checks."""
    try:
        history = store.col(HISTORY)
        if state == "alert" and was != "alert":
            history.insert_one({"_id": f"{doc_id}@{now.strftime('%Y%m%dT%H%M%S')}", "check": doc_id,
                                "kind": _kind(doc_id), "tenant": tenant, "raisedAt": now, "endedAt": None,
                                "detail": detail, "expiresAt": now + timedelta(days=HISTORY_DAYS)})
        elif was == "alert" and state != "alert":
            history.update_many({"check": doc_id, "endedAt": None}, {"$set": {"endedAt": now, "endedAs": state}})
    except PyMongoError as exc:
        log.warning("Alert history not written (%s): %s", doc_id, exc)


def _text(moment) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC") if isinstance(moment, datetime) else ""


def run(now: datetime | None = None) -> dict:
    """One round of checks (the worker's monitoring task); one replica at a time. Returns the messages sent, per
    check ({"resolver": "alert"}), empty when nothing changed."""
    if not minutes():
        return {}
    try:
        with store.lock("monitor", hold_seconds=600, wait_seconds=0):
            return {name: sent for name, sent in _run(now or _now()).items() if sent}
    except store.LockTimeout:
        return {}


def _run(now: datetime) -> dict:
    found = {}
    # resolver: two failed rounds in a row
    answered, detail = check_resolver()
    previous = _col().find_one({"_id": "resolver"}) or {}
    failures = 0 if answered else int(previous.get("failures") or 0) + 1
    if answered:
        state = "ok"
    elif failures >= FAILURES_BEFORE_ALERT:
        state = "alert"
    else:
        state = previous.get("state") or "ok"             # a first failure: no change yet
    found["resolver"] = _update("resolver", state, detail, now, ("alert-resolver-down", "alert-resolver-up"),
                                params={"url": detail.get("url"), "problem": detail.get("error") or detail.get("status") or ""},
                                failures=failures)
    # the resolver's caches of the portal's settings (F-033)
    state, detail = check_settings()
    found["settings"] = _update("settings", state, detail, now, ("alert-settings-stale", "alert-settings-current"),
                                params={"url": detail.get("url") or ""})
    # backup
    state, detail = check_backup(now)
    found["backup"] = _update("backup", state, detail, now, ("alert-backup-failed", "alert-backup-ok"),
                              params={"at": detail.get("at") or "", "lastOk": detail.get("lastOk") or "-",
                                      "error": detail.get("error") or detail.get("reason") or ""})
    # certificate, once an hour
    cert = _col().find_one({"_id": "certificate"}) or {}
    if not cert.get("checkedAt") or now - cert["checkedAt"] >= CERT_EVERY:
        state, detail = check_certificate(now)
        found["certificate"] = _update("certificate", state, detail, now, ("alert-certificate", "alert-certificate-ok"),
                                       params={"host": detail.get("host") or "", "expires": detail.get("expires") or "",
                                               "days": detail.get("days", 0),
                                               "error": detail.get("error") or ""})
    # the request log's space against its limit
    found["logspace"] = _update_space(now)
    # the age of GS1's GCP length table, reminded weekly
    state, detail = check_gcp_table(now)
    found["gcptable"] = _update("gcptable", state, detail, now, ("alert-gcp-table", "alert-gcp-table-ok"),
                                params={"date": (detail.get("date") or "")[:10], "days": detail.get("days", ""),
                                        "max": detail.get("max", "")},
                                remind_hours=GCP_REMIND_DAYS * 24)
    # the journal's hash chains (ADR 0026)
    state, detail = check_journal()
    found["journal"] = _update("journal", state, detail, now, ("alert-journal", "alert-journal-ok"),
                               params={"count": detail.get("count", 0), "at": detail.get("at") or "",
                                       "chains": "\n".join(f"  {b['chain']}: {b['kind']}"
                                                           + (f" #{b['seq']}" if b.get("seq") else "")
                                                           for b in detail.get("broken") or []) or "-"})
    # the example secrets of .env.example (ADR 0062), once an hour: the first user's password is checked by its hash
    secrets_doc = _col().find_one({"_id": "secrets"}) or {}
    if not secrets_doc.get("checkedAt") or now - secrets_doc["checkedAt"] >= SECRETS_EVERY:
        state, detail = check_secrets()
        found["secrets"] = _update("secrets", state, detail, now, ("alert-secrets", "alert-secrets-ok"),
                                   params={"names": "\n".join(f"  {n}" for n in detail.get("names") or []) or "-"},
                                   remind_hours=SECRETS_REMIND_DAYS * 24)
    # the host's nginx under a made-up host name (F-022, ADR 0039 §2.4), once an hour
    host_doc = _col().find_one({"_id": "hostname"}) or {}
    if not host_doc.get("checkedAt") or now - host_doc["checkedAt"] >= HOSTNAME_EVERY:
        state, detail = check_hostname()
        found["hostname"] = _update("hostname", state, detail, now, ("alert-hostname", "alert-hostname-ok"),
                                    params={"url": f"https://{detail.get('host') or ''}/", "forged": FORGED_HOST,
                                            "location": detail.get("location") or "-"},
                                    remind_hours=HOSTNAME_REMIND_DAYS * 24)
    # spikes of 404 per scope
    tenant_list = tenants.load()
    for scope, entry in spikes(now, tenant_list).items():
        doc_id = f"404:{scope}"
        tenant = None if scope == "*" else scope
        codes = "\n".join(f"  {anchor}  ({n})" for anchor, n in entry["codes"]) or "-"
        found[doc_id] = _update(doc_id, "alert" if entry["spike"] else "ok", entry, now, ("alert-404-spike", None),
                                tenant=tenant, params={"count": entry["count"], "usual": entry["usual"],
                                                       "codes": codes})
    return found


# ----------------------------------------------------------------------------------------------- reading
def states(tenant: str | None, server_admin: bool) -> dict:
    """What the overview shows: {"checks": {name: {state, since, detail}} (server administrators),
    "active": [{id, kind, since, detail}] (the scope's alerts)}."""
    try:
        docs = list(_col().find({}))
    except PyMongoError:
        return {"checks": {}, "active": []}
    out = {"checks": {}, "active": []}
    for doc in docs:
        kind = _kind(doc["_id"])
        mine = server_admin if (kind not in SCOPED or doc["_id"].endswith(":*")) else (
            server_admin or doc.get("tenant") == tenant)
        if not mine:
            continue
        entry = {"id": doc["_id"], "kind": kind, "state": doc.get("state"), "since": store.iso(doc.get("since")),
                 "checkedAt": store.iso(doc.get("checkedAt")), "detail": _public(doc.get("detail") or {})}
        if kind in CHECKS:
            out["checks"][kind] = entry
        if doc.get("state") == "alert":
            out["active"].append(entry)
    out["active"].sort(key=lambda e: e["since"] or "")
    return out


def history(tenant: str | None, server_admin: bool, only_tenant: str | None = None, kind: str | None = None,
            since: datetime | None = None, until: datetime | None = None, limit: int = 500) -> list[dict]:
    """The alerts raised, newest first: a server administrator's every alert (or one organisation's: only_tenant, "-"
    for the installation's own); an organisation's administrator their organisation's spikes of 404, failing
    safety-critical links (ADR 0073) and recall walk-ups (ADR 0074)."""
    query: dict = {}
    if not server_admin:
        query["tenant"] = tenant or "-none-"
    elif only_tenant:
        query["tenant"] = None if only_tenant == "-" else only_tenant
    if kind:
        query["kind"] = kind
    if since or until:
        query["raisedAt"] = {**({"$gte": since} if since else {}), **({"$lt": until} if until else {})}
    out = []
    for doc in store.col(HISTORY).find(query).sort("raisedAt", -1).limit(limit):
        out.append({"id": doc["_id"], "check": doc["check"], "kind": doc["kind"], "tenant": doc.get("tenant"),
                    "raisedAt": store.iso(doc.get("raisedAt")), "endedAt": store.iso(doc.get("endedAt")),
                    "endedAs": doc.get("endedAs"), "detail": _public(doc.get("detail") or {})})
    return out


def _public(detail: dict) -> dict:
    return {k: (store.iso(v) if isinstance(v, datetime) else v) for k, v in detail.items()}
