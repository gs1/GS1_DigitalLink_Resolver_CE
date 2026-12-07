"""
A reason for change on safety-critical links (Documentation/adr/0075-reason-for-change-and-signature.md, section 2).

Each organisation (and the operator, for the keys no organisation holds) may require a reason for every write that
adds, changes or removes a link of the five safety-critical types (safetylinks.changes()): the tenant's
"reasonRequired" with …Updated and …By, or the setting SETTING; off by default. A reason is accepted with every record
write (the editor, a delete, an import, the tenant API), cleaned by clean(), and kept in the journal event of the change
(its field "reason") and in a change held for approval ("changeReason", written with it when approved).
"""
import re
import unicodedata

import store

SETTING = "safety.reason"
TENANT_FIELD = "reasonRequired"
MAX_LENGTH = 500
_SPACES = re.compile(r"\s+")


class ReasonError(ValueError):
    """A reason or a setting refused: the message code and its parameters (422)."""

    def __init__(self, code: str, **params):
        super().__init__(code)
        self.code, self.params = code, params


def clean(value) -> str | None:
    """A reason as it is kept: trimmed, control and format characters removed, runs of white space (line breaks
    included) made one space; None when empty. ReasonError change.reasonInvalid for a value that is not text,
    change.reasonTooLong beyond MAX_LENGTH characters."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ReasonError("change.reasonInvalid")
    text = "".join(" " if ch in "\t\n\r" else ch for ch in value
                   if ch in "\t\n\r" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    text = _SPACES.sub(" ", text).strip()
    if len(text) > MAX_LENGTH:
        raise ReasonError("change.reasonTooLong", max=MAX_LENGTH)
    return text or None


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
        raise ReasonError("reason.invalid")
    before = required(tenant_id)
    now = store.now()
    if tenant_id is None:
        store.set_setting(SETTING, {"enabled": value, "updated": store.iso(now), "updatedBy": user})
    else:
        store.col("tenants").update_one({"_id": tenant_id}, {"$set": {TENANT_FIELD: value,
                                                                      TENANT_FIELD + "Updated": now,
                                                                      TENANT_FIELD + "By": user}})
    return setting(tenant_id), before != value
