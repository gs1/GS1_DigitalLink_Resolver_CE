"""
Approval by a second person (Documentation/adr/0073-safety-critical-links.md, section 4).

With the setting on for the organisation that owns a key (the tenant's "approvalRequired" with …Updated and …By, or the
setting SETTING for the operator's codes), a write that changes a safety-critical link (safetylinks.changes()) is not
sent to the data entry API: the whole write is kept as a pending change, written only when another editor or
administrator of the same organisation approves it. A pending change is a document of the "pending_changes" collection:
    {"_id", "tenant", "anchor", "pairs", "qpath", "record", "kind": "save" | "delete", "doc", "keyDoc", "revision",
     "author", "via": "editor" | "import" | "api:<key id>", "changes", "created", "expiresAt", "state", "closedAt",
     "closedBy", "reason", "purgeAt"}
state is "pending" ("approving" while an approval writes it) until it is approved, rejected, withdrawn, expired or
found in conflict with the record; purgeAt (a TTL index) removes it a day after its expiry while pending, 30 days after
it was closed (the tenant API's GET /pending/<id> answers for that long).
"""
import secrets
from datetime import timedelta

from pymongo import ReturnDocument

import gs1
import store
import users

SETTING = "safety.approval"
TENANT_FIELD = "approvalRequired"
COLLECTION = "pending_changes"
DAYS = 7                       # a pending change not approved in a week expires
KEEP_DAYS = 30                 # how long a closed one is still answered
APPROVER_ROLES = ("editor", "admin")
STATES = ("pending", "approving", "approved", "rejected", "withdrawn", "expired", "conflict")
OPEN = ["pending", "approving"]
MAX_REASON = 500


class ApprovalError(ValueError):
    """A request about approvals refused: code is a message code for the browser, status the HTTP status."""

    def __init__(self, code: str, status: int = 422, **params):
        super().__init__(code)
        self.code = code
        self.status = status
        self.params = params


class Held(Exception):
    """A write kept as a pending change instead of being written (the editor and the tenant API answer 202)."""

    def __init__(self, pending: dict):
        super().__init__(pending["_id"])
        self.pending = pending


def _col():
    return store.col(COLLECTION)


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


def approvers(tenant_id: str | None, anchor: str | None = None) -> list[str]:
    """The enabled editors and administrators of a scope (None: the operator's users, server administrators
    included), by name: who may approve a change of its records; with anchor, only those whose GS1 Company Prefixes
    cover it."""
    return [name for name, account in sorted(users.load().items())
            if (account.get("tenant") or None) == tenant_id and not account.get("disabled")
            and account.get("role") in APPROVER_ROLES
            and (anchor is None or gs1.within_prefixes(anchor, account.get("prefixes")))]


def set_required(tenant_id: str | None, value, user: str) -> tuple[dict, bool]:
    """Switches the approval of a scope on or off; (the setting now, whether it changed). ApprovalError
    approval.tooFew while fewer than two people could approve."""
    if not isinstance(value, bool):
        raise ApprovalError("approval.invalid")
    before = required(tenant_id)
    if value and not before and len(approvers(tenant_id)) < 2:
        raise ApprovalError("approval.tooFew", count=len(approvers(tenant_id)))
    now = store.now()
    if tenant_id is None:
        store.set_setting(SETTING, {"enabled": value, "updated": store.iso(now), "updatedBy": user})
    else:
        store.col("tenants").update_one({"_id": tenant_id}, {"$set": {TENANT_FIELD: value,
                                                                      TENANT_FIELD + "Updated": now,
                                                                      TENANT_FIELD + "By": user}})
    return setting(tenant_id), before != value


def view(tenant_id: str | None) -> dict:
    """What the Security tab shows: the setting and how many people can approve."""
    return {**setting(tenant_id), "approvers": len(approvers(tenant_id))}


# ----------------------------------------------------------------------------------------------- pending changes
def find_open(anchor: str, qpath: str, now=None) -> dict | None:
    """The record's pending change still open (not past its expiry), or None."""
    now = now or store.now()
    return _col().find_one({"anchor": anchor, "qpath": qpath, "state": {"$in": OPEN}, "expiresAt": {"$gt": now}})


def create(tenant: str | None, anchor: str, pairs: list, qpath: str, record: str, kind: str, doc: dict | None,
           revision: str | None, author: str, via: str, changes: list[dict], key_doc: dict | None = None,
           change_reason: str | None = None, signature: dict | None = None) -> dict:
    """Keeps a write as a pending change, with its author's reason for change (ADR 0075 §2.4) and electronic signature
    (§3.2, written with it when approved); the document stored."""
    now = store.now()
    expires = now + timedelta(days=DAYS)
    pending = {"_id": secrets.token_hex(12), "tenant": tenant, "anchor": anchor, "pairs": [list(p) for p in pairs],
               "qpath": qpath, "record": record, "kind": kind, "doc": doc, "keyDoc": key_doc, "revision": revision,
               "author": author, "via": via, "changes": changes, "created": now, "expiresAt": expires,
               "state": "pending", "purgeAt": expires + timedelta(days=1), "changeReason": change_reason,
               "signature": signature}
    _col().insert_one(pending)
    return pending


def get(pending_id) -> dict | None:
    if not isinstance(pending_id, str) or not pending_id:
        return None
    return _col().find_one({"_id": pending_id})


def is_open(pending: dict, now=None) -> bool:
    return pending.get("state") == "pending" and pending.get("expiresAt") is not None \
        and pending["expiresAt"] > (now or store.now())


def claim(pending: dict) -> dict | None:
    """Takes a pending change still open for its approval (state "approving"), so that two approvers never write it
    twice; None when another request took or closed it first."""
    return _col().find_one_and_update({"_id": pending["_id"], "state": "pending"}, {"$set": {"state": "approving"}},
                                      return_document=ReturnDocument.AFTER)


def release(pending: dict) -> None:
    """Gives back a pending change whose approval failed for another reason than the record (it stays pending)."""
    _col().update_one({"_id": pending["_id"], "state": "approving"}, {"$set": {"state": "pending"}})


def close(pending: dict, state: str, by: str, reason: str | None = None) -> dict | None:
    """Closes a pending change still open (or being approved) with its final state (approved, rejected, withdrawn,
    expired, conflict); the document closed, or None when another request closed it first."""
    now = store.now()
    fields = {"state": state, "closedAt": now, "closedBy": by, "purgeAt": now + timedelta(days=KEEP_DAYS)}
    if reason:
        fields["reason"] = reason[:MAX_REASON]
    return _col().find_one_and_update({"_id": pending["_id"], "state": {"$in": OPEN}},
                                      {"$set": fields}, return_document=ReturnDocument.AFTER)


def list_open(tenant: str | None, now=None) -> list[dict]:
    """The scope's pending changes still open, newest first."""
    now = now or store.now()
    return list(_col().find({"tenant": tenant, "state": {"$in": OPEN}, "expiresAt": {"$gt": now}}).sort("created", -1))


def count_open(tenant: str | None) -> int:
    return _col().count_documents({"tenant": tenant, "state": {"$in": OPEN}, "expiresAt": {"$gt": store.now()}})


def due_to_expire(now=None) -> list[dict]:
    """The pending changes past their expiry and not yet closed."""
    return list(_col().find({"state": {"$in": OPEN}, "expiresAt": {"$lte": now or store.now()}}))


def public(pending: dict, viewer: str | None = None) -> dict:
    """A pending change as the Approvals screen, the editor and the tenant API show it."""
    return {"id": pending["_id"], "record": pending["record"], "anchor": pending["anchor"],
            "description": (pending.get("doc") or {}).get("itemDescription") or "",
            "qualifiers": [list(p) for p in pending.get("pairs") or []], "kind": pending["kind"],
            "changes": pending.get("changes") or [], "author": pending["author"], "via": pending["via"],
            "created": store.iso(pending["created"]), "expiresAt": store.iso(pending["expiresAt"]),
            "state": pending["state"],
            "closedAt": store.iso(pending["closedAt"]) if pending.get("closedAt") else None,
            "closedBy": pending.get("closedBy"), "reason": pending.get("reason"),
            "changeReason": pending.get("changeReason"),
            "own": viewer is not None and pending["author"] == viewer}
