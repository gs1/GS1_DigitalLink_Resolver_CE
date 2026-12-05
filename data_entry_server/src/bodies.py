"""
The shape of the data entry API's request bodies (Documentation/adr/0067-data-entry-request-bodies.md; finding F-023,
the portal's own check being ADR 0040).

The official handlers read the fields of a body as they expect them and answered 500 to anything else: a link that is
not an object, a link type without its prefix ("pip" for "gs1:pip"), a language that is not a list, a list of
qualifiers that is null, an entry of a list that is a number. Each body is now checked before the logic: problem()
gives the first field that does not have its kind, as a text naming its place ("links[2].hreflang must be a list of
texts"), answered 400; None when the body may go on. Only the kinds are checked here; what the values may be (keys,
qualifiers allowed, targets, languages) is the logic's, which answers it with its own messages. A field absent is
left to the logic too, except those it cannot do without. Fields the API does not read are ignored, as before.
"""
from typing import Any

TEXT = "a text"
TEXTS = "a list of texts"
OBJECT = "an object"
LIST = "a list"
BOOLEAN = "true or false"


class Problem(Exception):
    """The first field of a body that does not have its kind."""


def _name(path: list) -> str:
    out = ""
    for part in path:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "the body"


def _kind(value: Any, kind: str, path: list) -> None:
    ok = {TEXT: lambda v: isinstance(v, str),
          TEXTS: lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
          OBJECT: lambda v: isinstance(v, dict),
          LIST: lambda v: isinstance(v, list),
          BOOLEAN: lambda v: isinstance(v, bool)}[kind](value)
    if not ok:
        raise Problem(f"{_name(path)} must be {kind}")


def _optional(body: dict, field: str, kind: str, path: list) -> None:
    if field in body:
        _kind(body[field], kind, path + [field])


def _required(body: dict, field: str, kind: str, path: list) -> None:
    if field not in body:
        raise Problem(f"{_name(path + [field])} is required")
    _kind(body[field], kind, path + [field])


def _link_type(value: Any, path: list) -> None:
    """A link type with its prefix, as the API stores it under https://gs1.org/voc/<name>: "gs1:pip". Printable ASCII
    without spaces, as the vocabulary's terms are: the name becomes a field name of the stored document, and a NUL in
    it made the database refuse the document, answered 500 (finding F-042, Documentation/adr/0071-adversarial-
    verification.md section 6)."""
    _kind(value, TEXT, path)
    prefix, _, name = value.partition(":")
    if not prefix or not name:
        raise Problem(f"{_name(path)} must be a link type with its prefix, such as gs1:pip")
    if not all("!" <= c <= "~" for c in value):
        raise Problem(f"{_name(path)} must be a link type of printable ASCII characters without spaces, such as gs1:pip")


def _context(link: dict, path: list) -> None:
    if "context" in link and not isinstance(link["context"], str):
        _kind(link["context"], TEXTS, path + ["context"])


def _pairs(body: dict, field: str, path: list) -> None:
    """Qualifiers: a list of objects whose values are texts ([{"10": "LOT1"}])."""
    if field not in body:
        return
    _kind(body[field], LIST, path + [field])
    for i, pair in enumerate(body[field]):
        _kind(pair, OBJECT, path + [field, i])
        for key, value in pair.items():
            _kind(value, TEXT, path + [field, i, key])


def _link(link: Any, path: list, whole: bool = True) -> None:
    """A v3 link: linktype and title texts (whole; href is left to target_rule.py, which answers it naming the link), hreflang a list of texts, type a text or null, context a
    text or a list of texts, fwqs true or false. A link that only names one (a DELETE's, a PUT's removeLinks) needs
    its linktype alone."""
    _kind(link, OBJECT, path)
    if whole or "linktype" in link:
        _required(link, "linktype", TEXT, path)
        _link_type(link["linktype"], path + ["linktype"])
    if whole:
        _required(link, "title", TEXT, path)    # the target (href) is the target rule's, which names the link
    _optional(link, "hreflang", TEXTS, path)
    if link.get("type") is not None:
        _kind(link["type"], TEXT, path + ["type"])
    _context(link, path)
    _optional(link, "fwqs", BOOLEAN, path)


def _links(body: dict, field: str, path: list, required: bool, whole: bool = True) -> None:
    if field not in body and not required:
        return
    (_required if required else _optional)(body, field, LIST, path)
    for i, link in enumerate(body[field]):
        _link(link, path + [field, i], whole)


def _v2_entry(entry: dict, path: list) -> None:
    """A Resolver CE v2 entry (converted to v3 by the logic): the key, its description and qualifier path, and
    responses with a link type, target, title, media type and language each."""
    for field in ("identificationKeyType", "identificationKey", "itemDescription"):
        _required(entry, field, TEXT, path)
    if "qualifierPath" in entry:
        _kind(entry["qualifierPath"], TEXT, path + ["qualifierPath"])
        parts = entry["qualifierPath"].strip("/").split("/") if entry["qualifierPath"] != "/" else []
        if not entry["qualifierPath"].startswith("/") or len(parts) % 2 or not all(parts):
            raise Problem(f"{_name(path + ['qualifierPath'])} must be '/' or '/AI/value' pairs")
    _required(entry, "responses", LIST, path)
    for i, response in enumerate(entry["responses"]):
        where = path + ["responses", i]
        _kind(response, OBJECT, where)
        _required(response, "linkType", TEXT, where)
        _link_type(response["linkType"], where + ["linkType"])
        for field in ("linkTitle", "mimeType"):        # targetUrl: the target rule's, which names the link
            _required(response, field, TEXT, where)
        _required(response, "language" if "language" in response else "ianaLanguage", TEXT, where)
        if "context" in response and not isinstance(response["context"], str):
            _kind(response["context"], TEXTS, where + ["context"])


def _entry(entry: Any, path: list) -> None:
    """One entry of POST /new or /validate: a v3 entry, or a v2 one (identificationKeyType)."""
    _kind(entry, OBJECT, path)
    if "identificationKeyType" in entry:
        _v2_entry(entry, path)
        return
    _required(entry, "anchor", TEXT, path)
    _required(entry, "defaultLinktype", TEXT, path)
    _optional(entry, "itemDescription", TEXT, path)
    _pairs(entry, "qualifiers", path)
    _pairs(entry, "informativeQualifiers", path)
    _links(entry, "links", path, required=True)


def _entries(body: Any) -> None:
    if isinstance(body, list):
        for i, entry in enumerate(body):
            _entry(entry, [i])
    else:
        _entry(body, [])


def _put(body: Any) -> None:
    """A PUT's body: the record's fields, its links merged, the links of removeLinks named (ADR 0059)."""
    _kind(body, OBJECT, [])
    _optional(body, "itemDescription", TEXT, [])
    _optional(body, "defaultLinktype", TEXT, [])
    _pairs(body, "qualifiers", [])
    if body.get("informativeQualifiers") is not None:
        _pairs(body, "informativeQualifiers", [])
    _links(body, "links", [], required=False)
    _links(body, "removeLinks", [], required=False, whole=False)


def _delete(body: Any) -> None:
    """A DELETE's body: the links to remove (named by linktype, hreflang and context) and the record's qualifiers,
    or removeRecord with the qualifiers (ADR 0023), which the route checks itself."""
    _kind(body, OBJECT, [])
    if "removeRecord" in body:
        return                                  # the route's own check of a record's removal (ADR 0023)
    _pairs(body, "qualifiers", [])
    _links(body, "links", [], required=False, whole=False)


CHECKS = {"entries": _entries, "put": _put, "delete": _delete}


def problem(body: Any, kind: str) -> str | None:
    """The first field of the body that does not have its kind, as a text naming it; None when it may go on. kind:
    "entries" (POST /new, POST /validate), "put" or "delete"."""
    try:
        CHECKS[kind](body)
    except Problem as exc:
        return str(exc)  # own message: the field's name and kind, written by this module
    return None
