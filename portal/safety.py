"""
The portal's warnings on safety-critical link types (Documentation/adr/0022-answering-level.md, section 2.5): given a
record about to be saved and the other records of its key, what a request for that record would receive from a less
specific level, and which batch or serial values are close to an existing one. A warning never refuses a save; the
editor, the tenant API (answer "warnings") and the spreadsheet import's preview show the same list.

Each warning is {"code", "params"}, its text in every language under the same code (portal/static/i18n.js, locales/):

- "warning.walkUp": a qualified record lacks safety-critical types that a less specific record of the key holds:
  {"types": ["gs1:recallStatus", …], "level": the qualifiers of the level that answers ([["10", "L1"]]; [] for the
  key's own record), "strict": whether the strict mode
  withholds them (404) instead of answering with that level's links};
- "warning.productLevel": a record of the key alone holds safety-critical types while the key has batch or serial
  records: {"types", "count" (batch or serial records), "values": the qualifiers of the first five, "strict"};
- "warning.nearDuplicate": a batch or serial value equal to another of the key's but for letter case, spaces,
  hyphens, dots, slashes, or O and I for 0 and 1: {"ai", "value", "existing"};
- "warning.noLanguage": links of safety-critical types that declare no language, which the resolver gives to a
  request in any language without saying so (Documentation/adr/0028-language-fallback.md): {"types"};
- "warning.languageGap": safety-critical types whose links lack languages that other links of the record have (a
  request in that language receives the type in another language, ADR 0028; compared as the resolver does, serves()):
  {"gaps": [{"type", "missing": [tags]}]}.
"""
from resolution import SAFETY_CRITICAL

import gs1

# The qualifiers whose records the strict mode requires (a batch, a serial number, a TPX), and the values compared for
# near duplicates: the same three
STRICT_QUALIFIERS = ("10", "21", "235")
SAFETY_TYPES = tuple("gs1:" + code for code in SAFETY_CRITICAL)
_FOLD = str.maketrans({"O": "0", "I": "1", " ": None, "-": None, ".": None, "/": None})
_UNITS = ("21", "235")
_SHOWN = 5


def fold(value: str) -> str:
    """A batch or serial value as compared for near duplicates: upper case, without spaces, hyphens, dots and slashes,
    the letters O and I read as the digits 0 and 1."""
    return str(value).upper().translate(_FOLD)


def safety_types(links) -> list[str]:
    """The safety-critical link types among links ({"linktype"} as stored, or {"linkType"} as the editor sends them),
    in the order of SAFETY_TYPES."""
    held = {link.get("linktype") or link.get("linkType") for link in links or [] if isinstance(link, dict)}
    return [t for t in SAFETY_TYPES if t in held]


def _languages(link) -> list[str]:
    """The languages a link declares (hreflang), without 'und'."""
    tags = link.get("hreflang") or []
    tags = [tags] if isinstance(tags, str) else tags
    return [str(t) for t in tags if t and str(t).lower() != "und"]


def serves(tags, wanted: str) -> bool:
    """Whether links in the languages tags serve a request for wanted, as the resolver decides it
    (web_logic._language_match, RFC 4647 lookup): the same tag, a shorter form of it (pt for pt-BR) or a more
    specific one (pt-BR for pt); case ignored."""
    wanted = wanted.lower()
    return any(t == wanted or wanted.startswith(t + "-") or t.startswith(wanted + "-") for t in map(str.lower, tags))


def language_warnings(links) -> list[dict]:
    """The warnings of ADR 0028 for the links of one record: safety-critical types with a link that declares no
    language, and safety-critical types (every link with a language) that do not serve a language another link of
    the record has, by the resolver's rule (serves())."""
    rows = [link for link in links or [] if isinstance(link, dict)]

    def of(code):
        return [link for link in rows if (link.get("linktype") or link.get("linkType")) == code]

    held = safety_types(rows)
    unmarked = [t for t in held if any(not _languages(link) for link in of(t))]
    record, seen = [], set()
    for link in rows:
        for tag in _languages(link):
            if tag.lower() not in seen:
                seen.add(tag.lower())
                record.append(tag)
    gaps = []
    for t in held:
        if t in unmarked:
            continue
        own = [tag for link in of(t) for tag in _languages(link)]
        missing = [tag for tag in record if not serves(own, tag)]
        if missing:
            gaps.append({"type": t, "missing": missing})
    warnings = []
    if unmarked:
        warnings.append({"code": "warning.noLanguage", "params": {"types": unmarked}})
    if gaps:
        warnings.append({"code": "warning.languageGap", "params": {"gaps": gaps}})
    return warnings


def _template(pairs) -> bool:
    return any(str(v).startswith("{") for _, v in pairs)


def _specificity(pairs) -> tuple[bool, int]:
    """The resolver's order of the levels that apply to a request (web_logic.read_document): a unit's record first."""
    return any(q in _UNITS for q, _ in pairs), len(pairs)


class KeyRecords:
    """The records of one key, read once for many calls of check() (an import's preview checks every record of a
    file against the same key's records; the Resolution tab every batch and serial record): their qualifiers in path
    order, indexed by qualifier set and by folded batch or serial value, so that each call looks up what it needs
    instead of going through every record of the key (F-014, ADR 0064). check() with a list builds one for itself."""

    def __init__(self, entries):
        # (qualifier pairs, the set of them, record) by position; templates such as {lotnumber} left out as check() does
        self.records = []
        self.by_set: dict[frozenset, list[int]] = {}
        self.by_fold: dict[tuple[str, str], list[tuple[int, str]]] = {}
        self.qualified = []                       # positions of the records naming a batch, serial number or TPX
        for entry in entries or []:
            pairs = gs1.pairs_from(entry.get("qualifiers"))
            if _template(pairs):
                continue
            index, key = len(self.records), frozenset(pairs)
            self.records.append((pairs, key, entry))
            self.by_set.setdefault(key, []).append(index)
            if any(q in STRICT_QUALIFIERS for q, _ in pairs):
                self.qualified.append(index)
            for q, v in pairs + gs1.pairs_from(entry.get("informativeQualifiers")):
                if q in STRICT_QUALIFIERS:
                    self.by_fold.setdefault((q, fold(v)), []).append((index, v))

    def broader(self, requested: set, own: frozenset) -> list[int]:
        """The positions, in the key's order, of the records whose qualifiers a request carrying requested holds,
        other than the record's own set (own)."""
        found = []
        if len(requested) <= 12:                  # the subsets of what a request carries: a few qualifiers
            items = sorted(requested)
            for mask in range(1 << len(items)):
                key = frozenset(items[i] for i in range(len(items)) if mask >> i & 1)
                if key != own:
                    found.extend(self.by_set.get(key, ()))
        else:
            found = [i for i, (_, key, _) in enumerate(self.records) if key != own and key <= requested]
        return sorted(found)


def check(pairs, informative, links, entries, strict: bool) -> list[dict]:
    """The warnings for a record of a key: its qualifiers and informative ones (lists of (AI, value)), the links it
    will hold, the key's records as the data entry API returns them (the record itself among them or not; a list, or a
    KeyRecords made from it) and whether the strict mode is on for the key's organisation."""
    pairs, informative = [tuple(p) for p in pairs], [tuple(p) for p in informative or []]
    own = set(pairs)
    key_records = entries if isinstance(entries, KeyRecords) else KeyRecords(entries)
    records, own_key = key_records.records, frozenset(own)
    warnings = []
    held = set(safety_types(links))
    requested = own | set(informative)

    if pairs:
        # Section 2.5.9: a request for this record walks up to the records whose qualifiers it carries
        broader = sorted(((records[i][0], records[i][2]) for i in key_records.broader(requested, own_key)),
                         key=lambda item: _specificity(item[0]), reverse=True)
        answered, by_level = set(held), []
        for p, entry in broader:
            missing = [t for t in safety_types(entry.get("links")) if t not in answered]
            if missing:
                answered.update(missing)
                # withheld when the level names none of the request's batch or serial numbers
                withheld = strict and any(q in STRICT_QUALIFIERS for q, _ in requested) and \
                    not any(q in STRICT_QUALIFIERS for q, _ in p)
                by_level.append({"code": "warning.walkUp",
                                 "params": {"types": missing, "level": [list(q) for q in p],
                                            "strict": bool(withheld)}})
        warnings.extend(by_level)
    elif held:
        qualified = [records[i][0] for i in key_records.qualified]
        if qualified:
            warnings.append({"code": "warning.productLevel",
                             "params": {"types": sorted(held, key=SAFETY_TYPES.index), "count": len(qualified),
                                        "values": [[list(q) for q in p] for p in qualified[:_SHOWN]],
                                        "strict": bool(strict)}})
    warnings.extend(language_warnings(links))

    seen = set()
    for ai, value in pairs + informative:
        if ai not in STRICT_QUALIFIERS or str(value).startswith("{"):
            continue
        for index, v in key_records.by_fold.get((ai, fold(value)), ()):
            if records[index][1] != own_key and v != value and (ai, v) not in seen:
                seen.add((ai, v))
                warnings.append({"code": "warning.nearDuplicate", "params": {"ai": ai, "value": value, "existing": v}})
    return warnings


def lacking(lines) -> list[dict]:
    """The batch and serial records, among the record summaries of one scope (GET /summary?links=true), that lack a
    safety-critical type a less specific record of their key holds: [{"anchor", "qualifiers", "types"}]
    (the count on the organisation's Resolution tab)."""
    by_key: dict[str, list[dict]] = {}
    for line in lines:
        by_key.setdefault(line.get("anchor") or "", []).append(line)
    found = []
    for anchor, entries in sorted(by_key.items()):
        key_records = KeyRecords(entries)         # read once for every record of the key (ADR 0064)
        for entry in entries:
            pairs = gs1.pairs_from(entry.get("qualifiers"))
            informative = gs1.pairs_from(entry.get("informativeQualifiers"))
            if not any(q in STRICT_QUALIFIERS for q, _ in pairs) or _template(pairs):
                continue
            types = [t for w in check(pairs, informative, entry.get("links"), key_records, False)
                     if w["code"] == "warning.walkUp" for t in w["params"]["types"]]
            if types:
                found.append({"anchor": anchor, "qualifiers": [list(p) for p in pairs], "types": types})
    return found
