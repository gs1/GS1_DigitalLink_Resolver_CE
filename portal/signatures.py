"""
An electronic signature on changes of safety-critical links (Documentation/adr/0075-reason-for-change-and-signature.md,
section 3).

Each organisation (and the operator, for the keys no organisation holds) may require a signature for every write that
adds, changes or removes a link of the five safety-critical types (safetylinks.changes()) and for the approval of such
a change held for a second person (ADR 0073 §4): the tenant's "signatureRequired" with …Updated and …By, or the setting
SETTING; off by default. The requirement implies the reason for change of section 2 (reasons.py) for the same changes.

A person signs with their password and, when they use two-step verification (ADR 0072), a code of their app (not a
recovery code); sign() checks both and gives the signature kept in the journal event of the change (its field
"signatures", a list: the author's, then the approver's): {"by", "meaning" (authorship | approval), "method"
(password | password+totp), "at"}. An API key is not a person and cannot sign; an account without a password in the
portal (single sign-on only) cannot sign either. The sign-in throttle is the caller's (app.py).
"""
import secondfactor
import store
import totp
import users

SETTING = "safety.signature"
TENANT_FIELD = "signatureRequired"
MEANINGS = ("authorship", "approval")
METHOD_PASSWORD, METHOD_TOTP = "password", "password+totp"


class SignatureError(ValueError):
    """A signature or its setting refused: the message code, its HTTP status and its parameters."""

    def __init__(self, code: str, status: int = 422, wrong: str | None = None, **params):
        super().__init__(code)
        self.code, self.status, self.params = code, status, params
        self.wrong = wrong                             # "password" or "code", for the throttle: never answered


# ----------------------------------------------------------------------------------------------- the setting
def setting(tenant_id: str | None) -> dict:
    """{"required", "updated", "updatedBy"} of a scope (None: the operator's codes)."""
    if tenant_id is None:
        value = store.get_setting(SETTING) or {}
        on, updated, by = value.get("enabled"), value.get("updated"), value.get("updatedBy")
    else:
        doc = store.col("tenants").find_one({"_id": tenant_id}) or {}
        on, updated, by = doc.get(TENANT_FIELD), doc.get(TENANT_FIELD + "Updated"), doc.get(TENANT_FIELD + "By")
    return {"required": on is True, "updated": store.iso(updated) if updated else None, "updatedBy": by}


def required(tenant_id: str | None) -> bool:
    return setting(tenant_id)["required"]


def set_required(tenant_id: str | None, value, user: str) -> tuple[dict, bool]:
    """Switches the requirement of a scope on or off; (the setting now, whether it changed)."""
    if not isinstance(value, bool):
        raise SignatureError("signature.invalidSetting")
    before = required(tenant_id)
    now = store.now()
    if tenant_id is None:
        store.set_setting(SETTING, {"enabled": value, "updated": store.iso(now), "updatedBy": user})
    else:
        store.col("tenants").update_one({"_id": tenant_id}, {"$set": {TENANT_FIELD: value,
                                                                      TENANT_FIELD + "Updated": now,
                                                                      TENANT_FIELD + "By": user}})
    return setting(tenant_id), before != value


# ----------------------------------------------------------------------------------------------- signing
def can_sign(username: str | None) -> bool:
    """Whether an account has a password in the portal to sign with (not one that signs in only through single
    sign-on)."""
    account = users.get(username) if username else None
    return bool(account and account.get("hash") and not account.get("disabled"))


def needs_code(username: str | None) -> bool:
    """Whether the account signs with a code of its app as well (two-step verification on, ADR 0072)."""
    return bool(username) and secondfactor.enabled(users.get(username))


def ask(username: str | None) -> dict:
    """The parameters of a request to sign: whether a code is asked as well (withCode), and who signs."""
    return {"withCode": needs_code(username), "user": username}


def check_form(value) -> tuple[str, str]:
    """(password, code) of a signature sent as {"password", "code"?}; SignatureError signature.invalid otherwise."""
    if not isinstance(value, dict) or not isinstance(value.get("password"), str) or not value["password"]:
        raise SignatureError("signature.invalid")
    code = value.get("code")
    if code is not None and not isinstance(code, str):
        raise SignatureError("signature.invalid")
    return value["password"], code or ""


def sign(username: str, value, meaning: str) -> dict:
    """The signature of an account with its password and, when it uses two-step verification, a code of its app (a
    code's step is used up, as at sign-in): {"by", "meaning", "method", "at"}. SignatureError signature.unavailable
    (no password in the portal), signature.invalid (a wrong password or code: nothing is said of which)."""
    if meaning not in MEANINGS:
        raise ValueError(meaning)
    password, code = check_form(value)
    if not can_sign(username):
        raise SignatureError("signature.unavailable")
    if not users.verify(username, password):
        raise SignatureError("signature.invalid", wrong="password")
    method = METHOD_PASSWORD
    if needs_code(username):
        if not totp.clean_code(code):                  # a recovery code signs nothing
            raise SignatureError("signature.invalid", wrong="code")
        kind, _ = secondfactor.verify(username, code)
        if kind != "code":
            raise SignatureError("signature.invalid", wrong="code")
        method = METHOD_TOTP
    return {"by": username, "meaning": meaning, "method": method, "at": store.iso(store.now())}

