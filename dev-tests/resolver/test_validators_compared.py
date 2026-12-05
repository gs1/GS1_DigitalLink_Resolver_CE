"""
The three validators of GS1 values compared (Documentation/adr/0071-adversarial-verification.md, part B): the values
of test_fuzz_paths.py's generator (fuzz_gs1.py) given to

  - the portal's checks (portal/gs1.py: normalise_key, normalise_qualifiers and split_informative, as POST
    /portal/api/record and the import read a key and its qualifiers);
  - the data entry API's (data_entry_logic.py: registration_problem and value_problem, as POST /new checks an entry;
    the GS1 Barcode Syntax Engine through the toolkit's script, here through the same engine in the process, the
    stand-in compared with the script itself on a sample);
  - the resolver's (the GS1 Digital Link a client asks for, through the resolver's own code with the engine in the
    process, gs1_syntax.py).

Each case is a primary key of one of the sixteen kinds, valid or bent, with qualifiers the key accepts or not, values
of GS1's character sets or outside them. Properties:
  - what the portal accepts, the data entry API stores, and the resolver resolves to the record stored;
  - what the data entry API stores, the resolver resolves to the record stored;
  - where two validators disagree on the same value, the difference is one of EXPECTED below, each with its reason; a
    difference not listed fails, and so does a listed one the run never meets (a list that no longer says the truth).

Reproducible: FUZZ_SEED (default 20261204) and FUZZ_CASES (default 2500) choose the run; a failure prints the case
number, which FUZZ_ONLY=<case number> replays alone.

  GS1_SYNTAX_ENGINE_DIR=<engine build> GS1_SYNTAX_ENGINE=<engine's Node.js binding> \
      python dev-tests/resolver/test_validators_compared.py
"""
import copy
import importlib
import importlib.util
import logging
import os
import random
import re
import shutil
import subprocess  # nosec B404  # the data entry API's own toolkit script, an argument list, no shell
import sys
import types
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))
SEED = int(os.environ.get("FUZZ_SEED", "20261204"))
DEFAULT_CASES = 2500
CASES = int(os.environ.get("FUZZ_CASES", str(DEFAULT_CASES)))
ONLY = os.environ.get("FUZZ_ONLY")
SAMPLE = 40                     # cases whose engine verdict is compared with the toolkit's script itself
sys.path.insert(0, HERE)
import fuzz_gs1  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


# ---------------------------------------------------------------- the portal's module
sys.path.insert(0, os.path.join(REPO, "portal"))
_spec = importlib.util.spec_from_file_location("portal_gs1", os.path.join(REPO, "portal", "gs1.py"))
portal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(portal)
sys.path.pop(0)

# ---------------------------------------------------------------- the data entry API's module (as test_fuzz_paths.py)
fake_mongo = types.ModuleType("mongo_db_init")
fake_mongo.mongo = None
fake_mongo.init_mongo = lambda app: None
sys.modules["mongo_db_init"] = fake_mongo
sys.path.insert(0, os.path.join(REPO, "data_entry_server", "src"))
entry_db = types.ModuleType("data_entry_db")
entry_db.read_document = lambda document_id: {"response_status": 404, "error": "nf"}   # every key new
sys.modules["data_entry_db"] = entry_db
data_entry = importlib.import_module("data_entry_logic")
sys.path.pop(0)
sys.modules.pop("data_entry_logic")

# ---------------------------------------------------------------- the resolver (as test_fuzz_paths.py)
sys.path.insert(0, os.path.join(REPO, "web_server", "src"))
_spec = importlib.util.spec_from_file_location("real_web_db", os.path.join(REPO, "web_server", "src", "web_db.py"))
real_web_db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_web_db)
web_db = types.ModuleType("web_db")
DB = {}


def read_document(anchor):
    key = real_web_db._reformat_id(anchor)
    return {"response_status": 200, "data": copy.deepcopy(DB[key])} if key in DB else {"response_status": 404, "error": "nf"}


web_db.read_document = read_document
sys.modules["web_db"] = web_db
os.environ.setdefault("FQDN", "id.example.org")
os.environ.setdefault("MONGO_URI", "mongodb://unused")
os.environ.pop("PORTAL_DB_NAME", None)
import gs1_syntax  # noqa: E402
from __init__ import create_app  # noqa: E402

logging.disable(logging.CRITICAL)
client = create_app().test_client()
check("the GS1 Barcode Syntax Engine answers in the process (gs1_syntax.py)", gs1_syntax.available(),
      f"GS1_SYNTAX_ENGINE_DIR={os.environ.get('GS1_SYNTAX_ENGINE_DIR')}")

# The data entry API asks the engine through the toolkit's script, a Node.js process per entry (seconds for a run of
# this size); here the same engine answers in the process: the element string as ai_data_str, then get_dl_uri(), as
# the script does. The stand-in is compared with the script on the first SAMPLE element strings below.
SCRIPT_VERDICTS = []
real_engine_accepts = data_entry._engine_accepts


def engine_in_process(element_string):
    valid, message = gs1_syntax._verdict(element_string)
    if len(SCRIPT_VERDICTS) < SAMPLE:
        SCRIPT_VERDICTS.append((element_string, valid))
    return (True, "") if valid else (False, message)


data_entry._engine_accepts = engine_in_process

# ---------------------------------------------------------------- the cases
c = portal.gtin_check_digit
VALID_KEYS = {
    "01": ["09506000134352", "9506000134352", "95060001343"[:7] + "0" * 4 + str(c("95060000000"))],   # GTIN-14, -13, -12
    "8006": ["095060001343520102"], "8013": ["9506000AB" + portal.gmn_check_pair("9506000AB")],
    "8010": ["9506000-A1"], "414": ["9506000134376"], "415": ["9506000134376"], "417": ["9506000134376"],
    "8017": ["95060001234567890" + str(c("95060001234567890"))], "8018": ["950600012345678907"],
    "255": ["9506000134352", "9506000134352123"], "00": ["095060001343999996"], "253": ["9506000134352ABC"],
    "401": ["9506000ABC-1"], "402": ["95060001234567893"], "8003": ["09506000134352ABC"], "8004": ["9506000ABC"],
}
REGISTERED = {"22": ["C1"], "10": ["L1", "a.b-c_d"], "21": ["S1"], "235": ["TPX1"], "254": ["EXT1"], "7040": ["1A2B"],
              "8011": ["123"], "8019": ["456"], "8020": ["REF1"]}
NUMERIC_QUALIFIERS = {"8011", "8019"}
STRAY = ["17", "99", "3103", "11"]       # data attributes and other AIs that qualify no key


def qualifier_choices(ai):
    """The qualifiers a case may give a key: those of the portal and those of the data entry API (they differ)."""
    return [q for q in portal.QUALIFIER_ORDER if q in set(portal.key_qualifiers(ai)) | data_entry.KEY_QUALIFIERS.get(ai, set())]


def key_value(rng, ai):
    """A key's value: a valid one, or bent as test_fuzz_paths.py bends it, or with what people type in numbers."""
    value = rng.choice(VALID_KEYS[ai])
    roll = rng.random()
    if roll < 0.55:
        return ai, value
    if roll < 0.65 and value.isdigit():
        at = rng.randrange(1, len(value))
        return ai, value[:at] + rng.choice([" ", "-", ".", "\u200b"]) + value[at:]
    if roll < 0.68:
        return ai, value + "/" * rng.randint(1, 2)          # a '/' of set 82 at the end (finding F-036)
    if roll < 0.71:
        return ai, value + rng.choice(["|", "\\"])         # what an element string reads otherwise (finding F-037)
    bent_ai, bent, _ = fuzz_gs1.key_segment(rng, f"/{ai}/{value}")
    return bent_ai, bent


class Case:
    def __init__(self, n):
        self.n = n
        rng = random.Random(f"{SEED}:{n}")
        ai = rng.choice(sorted(VALID_KEYS))
        self.ai, self.value = key_value(rng, ai)
        self.pairs = []
        for q in qualifier_choices(ai):
            if rng.random() < 0.45:
                if q in NUMERIC_QUALIFIERS and rng.random() < 0.5:
                    v = str(rng.randint(0, 10 ** rng.randint(1, 13)))
                else:
                    v, _ = fuzz_gs1.value_for(rng, q, REGISTERED)
                    if rng.random() < 0.04:          # what an element string reads otherwise (finding F-037)
                        v += rng.choice(["|", "\\"])
                self.pairs.append((q, v))
        if rng.random() < 0.06:
            self.pairs.append((rng.choice(STRAY), "1"))

    def __repr__(self):
        return f"case {self.n} (FUZZ_ONLY={self.n}): /{self.ai}/{self.value!r} {self.pairs!r}"


def order(pairs):
    return sorted(pairs, key=lambda p: portal.QUALIFIER_ORDER.index(p[0]) if p[0] in portal.QUALIFIER_ORDER else 99)


# ---------------------------------------------------------------- the verdicts
def portal_verdict(case):
    """(the anchor, the record's qualifiers, the informative ones) the portal would send, or the message code."""
    try:
        value = portal.normalise_key(case.ai, case.value)
        pairs = portal.normalise_qualifiers(case.ai, case.pairs)
    except portal.ValidationError as error:
        return error.code
    own, informative = portal.split_informative(case.ai, pairs)
    return f"/{case.ai}/{value}", own, informative


def entry_of(anchor, own, informative, n):
    return {"anchor": anchor, "itemDescription": "Item", "defaultLinktype": "gs1:pip",
            **({"qualifiers": portal.qualifier_list(own)} if own else {}),
            **({"informativeQualifiers": portal.qualifier_list(informative)} if informative else {}),
            "links": [{"linktype": "gs1:pip", "href": f"https://t.example/case-{n}", "title": "P", "type": "text/html",
                       "hreflang": ["en"]}]}


def raw_entry(case):
    """The entry a client of the data entry API sends for the case: the values as given, a serial number's variant and
    batch as informative qualifiers (the API's own rule, INFORMATIVE_QUALIFIERS)."""
    pairs = order(case.pairs)
    informative = data_entry.INFORMATIVE_QUALIFIERS.get(case.ai, set()) if "21" in dict(pairs) else set()
    return entry_of(f"/{case.ai}/{case.value}", [p for p in pairs if p[0] not in informative],
                    [p for p in pairs if p[0] in informative], case.n)


def entry_verdict(entry):
    """None when the data entry API stores the entry, else its message."""
    return data_entry.registration_problem(entry) or data_entry.target_problem(entry, set()) \
        or data_entry.value_problem(entry)


def path_of(entry):
    pairs = order([p for field in ("qualifiers", "informativeQualifiers") for item in entry.get(field, [])
                   for p in item.items()])
    ai, value = entry["anchor"][1:].split("/", 1)        # the slash before the AI only: a value may end in one
    return f"/{quote(ai, safe='')}/{quote(value, safe='')}" + "".join(f"/{q}/{quote(v, safe='')}" for q, v in pairs)


def resolve(entry, stored):
    """The resolver's answer to the entry's GS1 Digital Link: "resolves" (307 to the entry's target), "refused" (400),
    "unknown" (404) or the status; with stored, the entry authored first by the data entry API's own code."""
    DB.clear()
    if stored:
        result = data_entry._author_db_linkset_document(entry)
        if result["response_status"] != 200:
            return f"not authored: {result}"
        DB[result["data"]["_id"]] = result["data"]
    r = client.get("/api" + path_of(entry), headers={"Accept": "text/html" if stored else "application/json"},
                   environ_overrides={"HTTP_HOST": "resolver-web", "HTTP_X_FORWARDED_HOST": "id.example.org",
                                      "RAW_URI": "/api" + path_of(entry)})
    if r.status_code == 307 and r.headers.get("Location", "").startswith(entry["links"][0]["href"]):
        return "resolves"
    if r.status_code == 404 and (r.get_json(silent=True) or {}).get("response_status") != 404:
        return "not routed"                  # Werkzeug's router matched no route (a newline in a segment)
    return {400: "refused", 404: "unknown"}.get(r.status_code, f"answered {r.status_code} {r.headers.get('Location')}")


def engine_verdict(entry):
    """The GS1 Barcode Syntax Engine's own verdict on the entry's GS1 Digital Link, whole (the resolver's reference)."""
    return gs1_syntax.check("https://id.gs1.org" + path_of(entry))


# ---------------------------------------------------------------- the differences expected, each with its reason
# Each entry: (name, reason, which pair it explains, predicate on a row). A difference between two validators on the
# same case must match one of them; each must be met by a run of the default size.
def portal_sent(row):
    return entry_of(*row["portal"], row["case"].n) if accepted(row["portal"]) else None


def accepted(verdict):
    return not isinstance(verdict, str)


def gtin13(row):
    return row["case"].ai == "01" and len(row["case"].value) == 13 and row["case"].value.isdigit()


def changed_key(row):
    return accepted(row["portal"]) and row["portal"][0] != f"/{row['case'].ai}/{row['case'].value}"


def changed_qualifiers(row):
    if not accepted(row["portal"]):
        return False
    _, own, informative = row["portal"]
    return sorted(own + informative) != sorted(row["case"].pairs)


EXPECTED = [
    ("the portal stores a GTIN-8, GTIN-12 or GTIN-13 as GTIN-14",
     "a convenience of the portal's forms (PORTAL_EXCEPTIONS['short_gtin']): the URI and the stored anchor always carry "
     "14 digits, which the data entry API's element string needs",
     ("portal", "entry"), lambda row: changed_key(row) and row["case"].ai == "01"
     and len(re.sub(r"\D", "", row["case"].value)) in (8, 12, 13) and row["portal_entry"] is None),
    ("the portal removes what people type inside a number",
     "spaces, full stops, hyphens and invisible characters are dropped from keys of digits (portal/gs1.py "
     "normalise_key, NUMERIC_KINDS); the data entry API takes the value as sent",
     ("portal", "entry"), lambda row: changed_key(row) and row["portal_entry"] is None
     and re.sub(r"[\s.\-\u200b]", "", row["case"].value) == row["portal"][0].split("/")[2]),
    ("the portal ignores a blank qualifier and trims a qualifier's value",
     "a field of the form left empty is no qualifier (normalise_qualifiers); the data entry API refuses an empty value "
     "and a value with a control character, which it is sent as typed",
     ("portal", "entry"), lambda row: changed_qualifiers(row) and row["portal_entry"] is None),
    ("the portal's character sets are narrower than GS1's",
     "keys: letters, digits, '.' and '-'; qualifiers: also '_'; CPID without '#' and '/' (PORTAL_EXCEPTIONS: the other "
     "characters of set 82 need percent-encoding in a URI and were read back wrongly by the official data entry code)",
     ("portal", "entry"), lambda row: not accepted(row["portal"]) and row["entry"] is None
     and row["portal"] in ("key.chars", "qualifier.invalid", "key.cpidChars")),
    ("a '/' in a key's value: valid GS1 data, not an anchor the data entry API stores",
     "set 82 holds '/', so the engine and the resolver accept /401/<GINC>%2F; the API's document ids cannot hold a '/' "
     "(ADR 0049, finding U-004); only where the engine accepts the whole value (finding F-036)",
     ("entry", "resolver"), lambda row: "/" in row["case"].value and (row["entry"] or "").startswith("anchor ")
     and row["engine"] is True and row["resolver"] == "unknown"),
    ("a GTIN-13 in a URI, read as its GTIN-14 by the resolver",
     "the resolver puts the leading zero before it checks the syntax (web_namespace._confirm_gtin_14, as the official "
     "code); the engine, and the data entry API's element string, ask for 14 digits",
     ("entry", "resolver"), lambda row: gtin13(row) and "value is too short" in (row["entry"] or "")),
    ("the engine refuses a GTIN-13 that the resolver reads as its GTIN-14",
     "the same leading zero, seen from the engine's side: the resolver checks /01/0<GTIN-13>",
     ("engine", "resolver"), lambda row: gtin13(row) and row["engine"] is False
     and gs1_syntax.check("https://id.gs1.org" + path_of(dict(row["raw"], anchor="/01/0" + row["case"].value))) is True),
]
met = {name: 0 for name, *_ in EXPECTED}


def explained(row, pair):
    for name, _, pairs, predicate in EXPECTED:
        if pairs == pair and predicate(row):
            met[name] += 1
            return True
    return False


# ---------------------------------------------------------------- the run
rows, unexplained, portal_lost, entry_lost, engine_differs = [], [], [], [], []
numbers = [int(ONLY)] if ONLY else range(CASES)
for n in numbers:
    case = Case(n)
    raw = raw_entry(case)
    row = {"case": case, "portal": portal_verdict(case), "entry": entry_verdict(raw), "resolver": resolve(raw, False),
           "engine": engine_verdict(raw), "portal_entry": None, "raw": raw}
    if accepted(row["portal"]):
        sent = portal_sent(row)
        row["portal_entry"] = entry_verdict(sent)
        resolved = resolve(sent, True) if row["portal_entry"] is None else None
        if row["portal_entry"] is not None or resolved != "resolves":
            portal_lost.append(f"{case}: the portal sends {sent['anchor']} {sent.get('qualifiers')} "
                               f"{sent.get('informativeQualifiers')}; data entry: {row['portal_entry']}; resolver: {resolved}")
    if row["entry"] is None:
        resolved = resolve(raw, True)
        if resolved != "resolves":
            entry_lost.append(f"{case}: stored by the data entry API, the resolver answers {resolved}")
    empty = any(v == "" for _, v in case.pairs)     # no GS1 Digital Link carries one: a repeated slash, read as one (F-034)
    if not empty and (row["resolver"] == "unknown") != (row["engine"] is True) \
            and not explained(row, ("engine", "resolver")):
        engine_differs.append(f"{case}: resolver {row['resolver']}, engine {row['engine']} on {path_of(raw)[:120]}")
    P, D, R = accepted(row["portal"]), row["entry"] is None, row["resolver"] == "unknown"
    if P != D and not explained(row, ("portal", "entry")):
        unexplained.append(f"{case}: portal {'accepts' if P else row['portal']}, data entry {'accepts' if D else row['entry'][:120]}")
    if D != R and not empty and not explained(row, ("entry", "resolver")):
        unexplained.append(f"{case}: data entry {'accepts' if D else row['entry'][:120]}, resolver {row['resolver']}")
    rows.append(row)

counts = {"portal": sum(accepted(r["portal"]) for r in rows), "data entry": sum(r["entry"] is None for r in rows),
          "resolver": sum(r["resolver"] == "unknown" for r in rows), "cases": len(rows)}
print(f"# {len(rows)} cases, seed {SEED}; accepted: {counts}; differences met: {met}")
for line in (portal_lost + entry_lost + engine_differs + unexplained)[:25]:
    print("#", line[:400])

check("what the portal accepts, the data entry API stores and the resolver resolves to the record stored",
      not portal_lost, portal_lost[:3])
check("what the data entry API stores, the resolver resolves to the record stored", not entry_lost, entry_lost[:3])
check("the resolver accepts the syntax of a GS1 Digital Link exactly when the engine accepts it whole, but for a listed "
      "difference", not engine_differs,
      engine_differs[:3])
check("every difference between the portal and the data entry API, and between the data entry API and the resolver, "
      "is one listed with its reason", not unexplained, unexplained[:5])
if not ONLY and CASES >= DEFAULT_CASES:
    check("every listed difference is met by the run (the list still says the truth)", all(met.values()),
          [name for name, count in met.items() if not count])
    check("the cases reach every verdict of each validator (accepted and refused by each, a record resolved)",
          all(0 < value < len(rows) for key, value in counts.items() if key != "cases"), counts)

# The stand-in for the toolkit's script: the same verdicts as the script itself, which the data entry API runs
ENGINE_JS = os.environ.get("GS1_SYNTAX_ENGINE")
if ENGINE_JS and shutil.which("node"):
    script = os.path.join(ENGINE_JS, "_data_entry_check.mjs")
    shutil.copyfile(os.path.join(REPO, "data_entry_server", "src", "gs1-digitallink-toolkit", "callGS1encoder.js"), script)
    data_entry.TOOLKIT = script
    sample = SCRIPT_VERDICTS + [(text, valid) for text, valid in
                                [("(01)09506000134352(10)A\\(1)", True), ("(01)9506000134352", False)]]
    differ = [(text, valid) for text, valid in sample if real_engine_accepts(text)[0] is not valid]
    check(f"the engine in the process gives the toolkit's script's verdict ({len(sample)} element strings, "
          f"{sum(1 for _, v in sample if not v)} of them refused)", not differ and any(not v for _, v in sample), differ[:3])
else:
    check("the toolkit's script and Node.js are available (GS1_SYNTAX_ENGINE)", False, ENGINE_JS)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
