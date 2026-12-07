"""
The second factor at sign-in (Documentation/adr/0072-second-factor.md): an account's TOTP secret and recovery codes,
and the setting that requires a second factor of an organisation's editors and administrators. The algorithm is in
totp.py.

Stored in the account (users.py):
    "totp": {"secret": <sealed>, "since": "<ISO date>", "step": <last step accepted>, "recovery": [<digest>, …]}
    "totpPending": {"secret": <sealed>, "at": "<ISO date>"}     a set-up not yet confirmed (PENDING_MINUTES)
The secrets are sealed (sealed.py, ADR 0044) for the place "totp:<user name>:<uid>", so a secret copied to another
account does not open. Every change runs under the users lock (users.locked()), like the rest of the account, so a
step accepted once cannot be accepted again by a concurrent sign-in and no other write of the account loses the fields.

Required: always for server administrators; for an organisation's editors and administrators when its administrators
switch it on ("secondFactorRequired" in the tenant, with …Updated and …By; for the operator's own editors and
administrators the setting SETTING). Readers are never required.
"""
from datetime import datetime, timedelta, timezone

import sealed
import store
import totp
import users

PENDING_MINUTES = 15
SETTING = "second-factor-required"
TENANT_FIELD = "secondFactorRequired"
REQUIRED_ROLES = ("editor", "admin")
FEW_RECOVERY_CODES = 2      # the page warns when this many or fewer remain


class SecondFactorError(Exception):
    """A request refused; code is a message code for the browser."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code = code
        self.params = params


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _place(username: str, account: dict) -> str:
    return f"totp:{username}:{account.get('uid') or ''}"


def _key(username: str, account: dict) -> str:
    """The key of the account's recovery code digests."""
    return f"recovery:{username}:{account.get('uid') or ''}"


def _account(username: str) -> dict:
    account = users.get(username)
    if not account:
        raise users.UserError("users.unknown", user=username)
    return account


def _write(username: str, change: dict) -> None:
    store.col("users").update_one({"_id": username}, change)


def enabled(account: dict | None) -> bool:
    """Whether the account has a second factor."""
    return bool(account and isinstance(account.get("totp"), dict) and account["totp"].get("secret"))


def state(account: dict) -> dict:
    """{"on", "since", "recoveryLeft", "fewRecovery"}: what the user's Options show."""
    data = account.get("totp") if enabled(account) else None
    left = len(data.get("recovery") or []) if data else 0
    return {"on": bool(data), "since": data.get("since") if data else None, "recoveryLeft": left,
            "fewRecovery": bool(data) and left <= FEW_RECOVERY_CODES}


# --------------------------------------------------------------------------- setting up
def begin(username: str) -> str:
    """A new secret for the account, kept unconfirmed for PENDING_MINUTES; the current one, if any, stays in use
    until the new one is confirmed. Returns the secret (base32) for the QR code."""
    secret = totp.new_secret()
    with users.locked():
        account = _account(username)
        _write(username, {"$set": {"totpPending": {"secret": sealed.seal(secret, _place(username, account)),
                                                   "at": _iso(_now())}}})
    return secret


def _pending_secret(username: str, account: dict) -> str | None:
    pending = account.get("totpPending") or {}
    at = store.parse_iso(pending.get("at"))
    if not at or store.now() - at > timedelta(minutes=PENDING_MINUTES):
        return None
    return sealed.open_value(pending.get("secret"), _place(username, account))


def confirm(username: str, code) -> list[str]:
    """Confirms the pending secret with a code of the app: it becomes the account's second factor (replacing an
    earlier one) with new recovery codes, which are returned (the only time they are seen)."""
    with users.locked():
        account = _account(username)
        secret = _pending_secret(username, account)
        if not secret:
            raise SecondFactorError("secondFactor.setupExpired")
        step = totp.check(secret, code)
        if step is None:
            raise SecondFactorError("secondFactor.codeWrong")
        codes = totp.new_recovery_codes()
        key = _key(username, account)
        _write(username, {"$set": {"totp": {"secret": sealed.seal(secret, _place(username, account)),
                                            "since": _iso(_now()), "step": step,
                                            "recovery": [totp.digest(c, key) for c in codes]}},
                          "$unset": {"totpPending": ""}})
    return codes


def new_recovery_codes(username: str) -> list[str]:
    """New recovery codes for an account with a second factor; the old ones stop working."""
    with users.locked():
        account = _account(username)
        if not enabled(account):
            raise SecondFactorError("secondFactor.notOn")
        codes = totp.new_recovery_codes()
        key = _key(username, account)
        _write(username, {"$set": {"totp.recovery": [totp.digest(c, key) for c in codes]}})
    return codes


def remove(username: str) -> bool:
    """Removes the account's second factor (turned off, or reset by an administrator); whether it had one."""
    with users.locked():
        account = _account(username)
        had = enabled(account)
        _write(username, {"$unset": {"totp": "", "totpPending": ""}})
    return had


# --------------------------------------------------------------------------- signing in
def verify(username: str, value) -> tuple[str | None, int]:
    """Checks a code of the app or a recovery code for the account: ("code" | "recovery" | None, recovery codes
    left). A code's step is remembered, so it and every earlier step are refused afterwards; a recovery code is used
    up."""
    with users.locked():
        account = users.get(username)
        if not enabled(account):
            return None, 0
        data = account["totp"]
        recovery = list(data.get("recovery") or [])
        if totp.clean_code(value):
            secret = sealed.open_value(data.get("secret"), _place(username, account))
            step = totp.check(secret, value, after=int(data.get("step", -1))) if secret else None
            if step is None:
                return None, len(recovery)
            _write(username, {"$set": {"totp.step": step}})
            return "code", len(recovery)
        if totp.clean_recovery(value):
            wanted = totp.digest(value, _key(username, account))
            if wanted in recovery:
                recovery.remove(wanted)
                _write(username, {"$set": {"totp.recovery": recovery}})
                return "recovery", len(recovery)
        return None, len(recovery)


# --------------------------------------------------------------------------- required
def required_setting(tenant_id: str | None) -> dict:
    """{"required", "updated", "updatedBy"}: whether an organisation (None: the operator's scope) requires a second
    factor of its editors and administrators."""
    if tenant_id is None:
        value = store.get_setting(SETTING) or {}
        on, updated, by = bool(value.get("enabled")), value.get("updated"), value.get("updatedBy")
    else:
        doc = store.col("tenants").find_one({"_id": tenant_id}) or {}
        on, updated, by = bool(doc.get(TENANT_FIELD)), doc.get(TENANT_FIELD + "Updated"), doc.get(TENANT_FIELD + "By")
    return {"required": on, "updated": store.iso(updated) if updated else None, "updatedBy": by}


def set_required(tenant_id: str | None, enabled_value, user: str) -> tuple[dict, bool]:
    """Switches the requirement of an organisation (None: the operator's scope) on or off; (the setting now, whether
    it changed)."""
    if not isinstance(enabled_value, bool):
        raise SecondFactorError("secondFactor.invalid")
    before = required_setting(tenant_id)["required"]
    now = store.now()
    if tenant_id is None:
        store.set_setting(SETTING, {"enabled": enabled_value, "updated": store.iso(now), "updatedBy": user})
    else:
        store.col("tenants").update_one({"_id": tenant_id}, {"$set": {TENANT_FIELD: enabled_value,
                                                                      TENANT_FIELD + "Updated": now,
                                                                      TENANT_FIELD + "By": user}})
    return required_setting(tenant_id), before != enabled_value


def required(account: dict | None, settings: dict | None = None) -> bool:
    """Whether a second factor is required of the account: a server administrator always; an editor or administrator
    when the account's organisation (or the operator, for its own users) requires it. settings: {tenant id or None:
    bool}, read once by a caller that asks for many accounts."""
    if not account:
        return False
    if users.is_server_admin(account):
        return True
    if account.get("role") not in REQUIRED_ROLES:
        return False
    tenant = account.get("tenant") or None
    if settings is not None and tenant in settings:
        return settings[tenant]
    return required_setting(tenant)["required"]


def missing(tenant_id: str | None) -> list[str]:
    """The enabled accounts of an organisation (None: the operator's) of whom a second factor is required and who have
    none yet, by name."""
    settings = {tenant_id: required_setting(tenant_id)["required"]}
    return [name for name, account in sorted(users.load().items())
            if (account.get("tenant") or None) == tenant_id and not account["disabled"]
            and required(account, settings) and not enabled(account)]
