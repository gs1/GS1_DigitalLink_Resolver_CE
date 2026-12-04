"""
Fuzzing of the resolver's paths (Documentation/adr/0071-adversarial-verification.md; threat model, section 10.3): the
resolver's own code through Flask's test client, the GS1 Barcode Syntax Engine in the process (gs1_syntax.py) and the
GS1 Digital Link Toolkit's processes for compressed links, against a fixed set of records authored by the real data
entry code. Each case is a request built from the grammar of GS1 Digital Link and then bent: keys and qualifiers in
every order, values from GS1's character sets 82 and 39 percent-encoded in every way, doubled and encoded slashes,
empty segments, very long values, compressed and EPC forms, query strings, Host, Accept and Accept-Language.

Properties of every answer:
  - never a 500 (nor an exception);
  - a redirect goes to a target registered for the key asked for (the request's query string appended), on that key's
    host; the level that answers is the most specific registered level that applies to the qualifiers asked for;
  - no answer carries another key's data, nor a Host the installation does not know;
  - the same request gives the same answer;
  - each request reads a bounded number of documents and takes a bounded time.

Reproducible: FUZZ_SEED (default 20261204) and FUZZ_CASES (default 3000) choose the run; a failure prints the seed,
the case number and the request, which FUZZ_ONLY=<case number> replays alone.

  pip install -r web_server/src/requirements.txt
  GS1_SYNTAX_ENGINE_DIR=<engine> python dev-tests/resolver/test_fuzz_paths.py
  FUZZ_CASES=100000 FUZZ_SEED=7 python dev-tests/resolver/test_fuzz_paths.py     # a longer run on demand
"""
import copy
import importlib
import importlib.util
import json
import logging
import os
import random
import shutil
import sys
import time
import types
from urllib.parse import quote, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))
SEED = int(os.environ.get("FUZZ_SEED", "20261204"))
CASES = int(os.environ.get("FUZZ_CASES", "3000"))
ONLY = os.environ.get("FUZZ_ONLY")
MAX_SECONDS = float(os.environ.get("FUZZ_MAX_SECONDS", "2.0"))     # one request, on a slow CI runner
MAX_READS = 40                                                      # documents read by one request

# ---------------------------------------------------------------- stubs and authoring (as test_resolver.py)
fake_mongo = types.ModuleType("mongo_db_init")
fake_mongo.mongo = None
fake_mongo.init_mongo = lambda app: None
sys.modules["mongo_db_init"] = fake_mongo
sys.path.insert(0, os.path.join(REPO, "data_entry_server", "src"))
sys.modules["data_entry_db"] = types.ModuleType("data_entry_db")
data_entry = importlib.import_module("data_entry_logic")
DB = {}


def author(doc):
    result = data_entry._author_db_linkset_document(doc)
    assert result["response_status"] == 200, result
    document = result["data"]
    if document["_id"] in DB:
        DB[document["_id"]]["data"].extend(document["data"])
    else:
        DB[document["_id"]] = document


sys.path.pop(0)
sys.modules.pop("data_entry_logic")
sys.path.insert(0, os.path.join(REPO, "web_server", "src"))
_spec = importlib.util.spec_from_file_location("real_web_db", os.path.join(REPO, "web_server", "src", "web_db.py"))
real_web_db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_web_db)
web_db = types.ModuleType("web_db")
READS = [0]


def read_document(anchor):
    READS[0] += 1
    key = real_web_db._reformat_id(anchor)
    return {"response_status": 200, "data": copy.deepcopy(DB[key])} if key in DB else {"response_status": 404, "error": "nf"}


web_db.read_document = read_document
sys.modules["web_db"] = web_db
os.environ.setdefault("FQDN", "id.example.org")
os.environ.setdefault("MONGO_URI", "mongodb://unused")
os.environ.pop("PORTAL_DB_NAME", None)
import gs1_syntax  # noqa: E402
import web_logic  # noqa: E402

if shutil.which("node"):                             # the toolkit where the repository keeps it, as the image runs it
    web_logic.NODE_PATH = shutil.which("node")
    web_logic.TOOLKIT_DIR = os.path.join(REPO, "web_server", "src", "gs1-digitallink-toolkit")
from __init__ import create_app  # noqa: E402

logging.disable(logging.CRITICAL)                    # the refusals' log lines, thousands of them
client = create_app().test_client()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


check("the GS1 Barcode Syntax Engine answers in the process (gs1_syntax.py)", gs1_syntax.available(),
      f"GS1_SYNTAX_ENGINE_DIR={os.environ.get('GS1_SYNTAX_ENGINE_DIR')}")

# ---------------------------------------------------------------- the records
# Each key's targets are on a host of its own, k<n>.example, and its descriptions name it: an answer that names another
# key's host or description carries that key's data. Every level holds the same link types, so the most specific
# level that applies always answers (the walk-up to a level holding the type asked for is test_resolver.py's).


def links(host, path):
    return [{"linktype": "gs1:pip", "href": f"https://{host}/{path}/pip-en", "title": "P", "type": "text/html",
             "hreflang": ["en"]},
            {"linktype": "gs1:pip", "href": f"https://{host}/{path}/pip-pt", "title": "P", "type": "text/html",
             "hreflang": ["pt"]},
            {"linktype": "gs1:instructions", "href": f"https://{host}/{path}/ifu", "title": "I", "type": "text/html",
             "hreflang": ["en"]}]


K1, K2, K3, K4, K5 = "/01/09506000134352", "/01/09506000777719", "/414/9506000134352", "/00/095060001343999996", \
    "/8004/0950600013430"
KEYS = {   # anchor: (host, [(qualifiers, path of its targets)], description)
    K1: ("k1.example", [([], "key"), ([{"10": "L1"}], "lot-L1"), ([{"10": "L1"}, {"21": "S1"}], "lot-L1-ser-S1"),
                        ([{"22": "C1"}, {"10": "L2"}], "cpv-C1-lot-L2"), ([{"235": "TPX1"}], "tpx-1")], "Item k1"),
    K2: ("k2.example", [([], "key"), ([{"10": "{lot}"}], "lot/{lot}")], "Item k2"),
    K3: ("k3.example", [([], "key"), ([{"254": "EXT1"}], "ext-EXT1")], "Item k3"),
    K4: ("k4.example", [([], "key")], "Item k4"),
    K5: ("k5.example", [([], "asset/{0}/{1}")], "Item k5"),
}
for anchor, (host, levels, description) in KEYS.items():
    for qualifiers, path in levels:
        author({"anchor": anchor, "itemDescription": description, "defaultLinktype": "gs1:pip",
                **({"qualifiers": qualifiers} if qualifiers else {}), "links": links(host, path)})
UNKNOWN = ["/01/09506000134376", "/01/04012345000009", "/417/9506000134352", "/8003/09506000134352ABC"]
QUALIFIERS = {"01": ["22", "10", "21"], "414": ["254"], "00": [], "8004": [], "417": ["7040"], "8003": []}
TPX_QUALIFIERS = ["235"]                             # the GTIN's third-party serial, instead of 22/10/21
REGISTERED_VALUES = {"10": ["L1", "L2"], "21": ["S1", "S2"], "22": ["C1"], "254": ["EXT1"], "235": ["TPX1"],
                     "7040": ["1A2B"]}
HOSTS = {anchor: host for anchor, (host, _, _) in KEYS.items()}
DESCRIPTIONS = {anchor: description for anchor, (_, _, description) in KEYS.items()}

CSET82 = "!\"%&'()*+,-./0123456789:;<=>?ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghijklmnopqrstuvwxyz"
CSET39 = "#-/0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
OUTSIDE = [" ", "é", "€", "\u0000", "\n", "\t", "​", "﻿", "\\", "^", "`", "{", "}", "|", "~", "[", "]", "@", "$"]
UNIT = {"21", "235"}


def specificity(qualifiers):
    return (any(k in UNIT for q in qualifiers for k in q), len(qualifiers))


def expected_level(anchor, asked: dict):
    """The level that must answer a request for these qualifiers: the most specific registered level whose
    qualifiers are all asked for (a template matching any value), as GS1-Conformant Resolver 1.2.1, sections 2.5.9
    and 2.5.10 describe the walk-up; (qualifiers, the path of its targets with the template values put in)."""
    found = []
    for order, (qualifiers, path) in enumerate(KEYS[anchor][1]):
        values = {}
        applies = True
        for q in qualifiers:
            (ai, value), = q.items()
            if ai not in asked:
                applies = False
            elif value.startswith("{"):
                values[value] = asked[ai]
            elif value != asked[ai]:
                applies = False
        if applies:
            found.append((specificity(qualifiers), -order, qualifiers, values, path))
    if not found:
        return None
    _, _, qualifiers, values, path = max(found, key=lambda f: (f[0], f[1]))
    for template, value in values.items():
        path = path.replace(template, quote(value, safe=""))
    order = ["22", "10", "21", "235", "254"]
    pairs = sorted(((ai, values.get(v, v)) for q in qualifiers for ai, v in q.items()), key=lambda p: order.index(p[0]))
    return "".join(f"/{ai}/{quote(v, safe='')}" for ai, v in pairs), path


# ---------------------------------------------------------------- the generator
class Case:
    def __init__(self, n):
        self.n = n
        self.rng = random.Random(f"{SEED}:{n}")
        self.anchor = None            # the registered key asked for, when the request names one
        self.asked = None             # the qualifiers asked for, when the request is plain enough to predict its level
        self.raw_uri = True
        self.path, self.query, self.headers = "", "", {}
        self.hostile_host = None
        self.sent_query = ""


def value_for(rng, ai):
    roll = rng.random()
    if roll < 0.35:
        return rng.choice(REGISTERED_VALUES.get(ai, ["X1"])), True
    if roll < 0.70:
        charset = CSET39 if ai in ("7040",) else CSET82
        return "".join(rng.choice(charset) for _ in range(rng.randint(1, 20))), True
    if roll < 0.80:
        return "".join(rng.choice(CSET82) for _ in range(rng.randint(21, 400))), False      # too long
    if roll < 0.85:
        return "", False
    text = list(rng.choice(REGISTERED_VALUES.get(ai, ["X1"])))
    text.insert(rng.randrange(len(text) + 1), rng.choice(OUTSIDE))
    return "".join(text), False


def encode(rng, value):
    """A value as a path segment: percent-encoded as it should be, or in one of the ways clients and attackers do."""
    roll = rng.random()
    if roll < 0.70:
        return quote(value, safe=""), True
    if roll < 0.80:                                                  # every character encoded, in either case
        text = "".join(f"%{b:02X}" for b in value.encode())
        return (text.lower() if rng.random() < 0.5 else text), True
    if roll < 0.88:
        return quote(value, safe="/"), False                         # a slash left as it is
    if roll < 0.92:
        return quote(quote(value, safe=""), safe=""), False          # encoded twice
    if roll < 0.94:
        return quote(value, safe="") + rng.choice(["%FF", "%C3", "%E2%82", "%F0%9F%98%80"]), False   # stray bytes
    return quote(value, safe="!$&'()*+,;=:@/?"), False               # reserved characters left as they are


def key_segment(rng, anchor):
    """The primary key's AI and value, usually as registered, sometimes bent."""
    ai, value = anchor.strip("/").split("/", 1)
    roll = rng.random()
    if roll < 0.75:
        return ai, value, True
    variants = [
        (ai, value[1:] if ai == "01" and value.startswith("0") else value, ai == "01"),   # a GTIN-13
        (ai, value[:-1] + str((int(value[-1]) + 1) % 10) if value[-1].isdigit() else value, False),   # check digit
        (ai, value + "0", False), (ai, value[:-2], False), (ai, value.lower(), ai != "8004"),
        (ai, "".join(f"%{b:02X}" for b in value.encode()), True),
        ("0" + ai, value, False), (ai.lstrip("0") or "0", value, False),
        ("".join(f"%{b:02X}" for b in ai.encode()), value, True),
        (ai, value + rng.choice(["", "%2F", "/", "%00", "..", "%20"]), False),
        (ai, value + rng.choice(["%C3%A9", "%E2%82%AC", "%FF", "%C3%28", "%ED%A0%80"]), False),   # not ASCII, not UTF-8
    ]
    return rng.choice(variants)


def build(n) -> Case:
    case = Case(n)
    rng = case.rng
    kind = rng.random()
    if kind < 0.05:                                       # an EPC binary string, or something like one
        case.path = "/" + rng.choice(["eh", "ex"]) + "".join(rng.choice("0123456789abcdefABCDEF_-") for _ in
                                                            range(rng.randint(0, 80)))
    elif kind < 0.10:                                     # a compressed GS1 Digital Link, valid or bent
        base = rng.choice(COMPRESSED_LIST)
        if rng.random() < 0.5:
            case.anchor = COMPRESSED[base]
            case.path = "/" + base
        else:
            text = list(base)
            for _ in range(rng.randint(1, 3)):
                text[rng.randrange(len(text))] = rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
            case.path = "/" + "".join(text)
    elif kind < 0.13:                                     # whatever else a robot sends
        case.path = rng.choice(["/", "/wp-admin/setup-config.php", "/.well-known/gs1resolver", "/favicon.ico",
                                "/robots.txt", "/heartbeat", "/01", "/01/", "//01//09506000134352", "/%2e%2e/%2e%2e/etc",
                                "/01/09506000134352/../../x", "/" + "a" * rng.randint(1, 3000), "/_brand/9506000",
                                "/_click", "/01/%", "/01/%G0", "/01/09506000134352/10"])
    else:
        anchor = rng.choice(list(KEYS) * 3 + UNKNOWN)
        ai, value, plain = key_segment(rng, anchor)
        case.anchor = anchor if anchor in KEYS and plain else None
        choices = list(QUALIFIERS.get(anchor.split("/")[1], []))
        if anchor == K1 and rng.random() < 0.2:
            choices = TPX_QUALIFIERS
        chosen = [q for q in choices if rng.random() < 0.55]
        canonical = True
        if len(chosen) > 1 and rng.random() < 0.15:
            rng.shuffle(chosen)
            canonical = chosen == [q for q in choices if q in chosen]
        segments, asked = [ai, value], {}
        for q in chosen:
            v, good_value = value_for(rng, q)
            text, good_encoding = encode(rng, v)
            segments += [q, text]
            asked[q] = v
            plain = plain and good_value and good_encoding
        if rng.random() < 0.08:                           # a qualifier twice, a data attribute, a stray AI
            extra = rng.choice([["10", "L1"], ["17", "261231"], ["99", "x"], ["3103", "000123"], ["10"]])
            segments += extra
            plain = False
        path = "/" + "/".join(segments)
        if rng.random() < 0.06:
            path = path.replace("/", "//", rng.randint(1, 3))
            plain = False
        if rng.random() < 0.05:
            path += "/"
        case.path = path
        case.asked = asked if plain and canonical and case.anchor else None
    # query string
    roll = rng.random()
    if roll < 0.45:
        case.query = ""
    else:
        parts = []
        for _ in range(rng.randint(1, 4)):
            parts.append(rng.choice([
                "linkType=gs1:pip", "linkType=gs1:instructions", "linktype=GS1:PIP", "linkType=all", "linkType=linkset",
                "linkType=gs1:nothingRegistered", "linkType=" + quote("gs1:pip\"><script>"), "context=xx",
                "context=" + "c" * rng.randint(1, 200), "compress=true", "lang=en", "a", "a=", "=b", "a;b=c",
                "17=261231", "x=" + quote("".join(rng.choice(CSET82 + "é ") for _ in range(rng.randint(0, 40))), safe=""),
                "%ZZ=1", "q=%", "x=" + "y" * rng.randint(100, 3000)]))
        case.query = rng.choice(["&", ";"]).join(parts)
    # headers
    case.headers["Accept"] = rng.choice([None, "*/*", "text/html", "application/json", "application/linkset+json",
                                         "application/ld+json", "text/html,application/xhtml+xml,*/*;q=0.8",
                                         "application/json;q=0.1, text/html", "a/b;q=foo", "", "*" * 300])
    case.headers["Accept-Language"] = rng.choice([None, "en", "pt-BR,pt;q=0.9,en;q=0.5", "*", "xx-YY", "en;q=abc",
                                                  ",,,", "en-GB;q=0.8, fr;q=0.9", ";q=1", "a" * 300,
                                                  ",".join(f"l{i}" for i in range(200))])
    roll = rng.random()
    if roll < 0.80:
        case.headers["Host"] = "id.example.org"
    else:
        case.hostile_host = rng.choice(["evil.example", "ID.EXAMPLE.ORG", "id.example.org:8443", "localhost",
                                        "evil.example:443", "id.example.org.evil.example", "xn--e1a.example"])
        case.headers["Host"] = case.hostile_host
        if case.hostile_host.lower().split(":")[0] in ("id.example.org", "localhost"):
            case.hostile_host = None                      # the installation's own name, in another form
    case.raw_uri = rng.random() < 0.85
    return case


# ---------------------------------------------------------------- the compressed forms of a few registered links
def compressed_of(path):
    r = client.get("/api" + path + "?compress=true", headers={"Accept": "application/json"})
    link = (r.get_json(silent=True) or {}).get("COMPRESSED_LINK", "")
    return urlsplit(link).path.strip("/") if link else None


COMPRESSED = {}
for anchor, suffix in ((K1, ""), (K1, "/10/L1/21/S1"), (K3, "/254/EXT1"), (K2, "/10/ABC%2F1"), (K4, "")):
    found = compressed_of(anchor + suffix)
    if found:
        COMPRESSED[found] = anchor
check("compressed forms of the records made by the toolkit, for the cases that use them", len(COMPRESSED) >= 4,
      COMPRESSED)
COMPRESSED = dict(sorted(COMPRESSED.items()))
COMPRESSED_LIST = list(COMPRESSED)


# ---------------------------------------------------------------- one request
INTERNAL = "resolver-web"       # the upstream's name, the Host the installation's proxy sends (nginx.conf, location /)


def send(case: Case):
    """The request as the installation's proxy passes it on: the URI as received (RAW_URI, as gunicorn gives it), Host
    the upstream's name, the public name in X-Forwarded-Host."""
    url = "/api" + case.path + (("?" + case.query) if case.query else "")
    headers = {k: v for k, v in case.headers.items() if v is not None and k != "Host"}
    environ = {"HTTP_HOST": INTERNAL, "HTTP_X_FORWARDED_HOST": case.headers["Host"]}
    if case.raw_uri:
        environ["RAW_URI"] = url
    case.sent_query = urlsplit(url).query               # a '?' left in a value starts the query string
    READS[0] = 0
    started = time.perf_counter()
    r = client.get(url, headers=headers, environ_overrides=environ)
    return r, time.perf_counter() - started, READS[0]


def fingerprint(r) -> tuple:
    html = (r.mimetype or "").startswith("text/html")
    return r.status_code, r.headers.get("Location"), r.headers.get("Link"), None if html else r.get_data()


def problems_of(case: Case, r, seconds, reads) -> list[str]:
    out = []
    if r.status_code >= 500:
        out.append(f"answered {r.status_code}")
    if seconds > MAX_SECONDS:
        out.append(f"took {seconds:.2f} s")
    if reads > MAX_READS:
        out.append(f"read {reads} documents")
    text = r.get_data().decode("utf-8", "replace") + " " + " ".join(f"{k}: {v}" for k, v in r.headers.items())
    if case.anchor:
        for other, host in HOSTS.items():
            if other != case.anchor and (host in text or DESCRIPTIONS[other] in text):
                out.append(f"names {host}, another key's")
    if case.hostile_host and case.hostile_host.lower() in text.lower():
        out.append(f"names the request's Host {case.hostile_host}")
    if INTERNAL in text:
        out.append(f"names the installation's internal name {INTERNAL}")
    location = r.headers.get("Location", "")
    if r.status_code == 307 and case.anchor and location:
        parts = urlsplit(location)
        if parts.hostname != HOSTS[case.anchor]:
            out.append(f"redirected to {location}, not to {HOSTS[case.anchor]}")
        query = case.sent_query
        if query and not (location.endswith("?" + query) or location.endswith("&" + query)):
            out.append(f"redirected to {location} without the query string {query[:60]}")
    if case.asked is not None and r.status_code in (300, 307):
        expected = expected_level(case.anchor, case.asked)
        anchor_header = r.headers.get("Resolution-Anchor", "")
        if expected is None:
            out.append(f"answered {r.status_code} where no level applies")
        else:
            qualifier_path, target_path = expected
            want = case.anchor.split("/")[1] + "/" + case.anchor.split("/")[2] + qualifier_path
            if not anchor_header.endswith(want):
                out.append(f"answered by {anchor_header}, expected the level …/{want}")
            if r.status_code == 307 and "{" not in target_path:      # a serialised key's {0}/{1}: its host only
                base = location[:-len(case.sent_query) - 1] if case.sent_query else location
                if not base.startswith(f"https://{HOSTS[case.anchor]}/{target_path}/"):
                    out.append(f"redirected to {location}, expected a target of /{target_path}")
    return out


# ---------------------------------------------------------------- repeated slashes (finding F-034)
def plain(path, accept="application/json"):
    case = Case(-1)
    case.path, case.headers = path, {"Host": "id.example.org", "Accept": accept}
    r, _, _ = send(case)
    return r


single = {p: fingerprint(plain(p)) for p in (K1, K1 + "/10/L1", K3 + "/254/EXT1")}
doubled = {"//01/09506000134352": K1, "/01//09506000134352": K1, "/01/09506000134352//": K1,
           "//01//09506000134352//10//L1": K1 + "/10/L1", "/414//9506000134352/254//EXT1": K3 + "/254/EXT1"}
wrong = {p: fingerprint(plain(p))[:2] for p, same in doubled.items() if fingerprint(plain(p)) != single[same]}
check("a path with repeated slashes is answered as the same path with single ones, never redirected", not wrong, wrong)

# ---------------------------------------------------------------- the run
counts = {"cases": 0, "predicted": 0}
statuses = {}
bad = []
again_bad = []
started = time.perf_counter()
numbers = [int(ONLY)] if ONLY else range(CASES)
for n in numbers:
    case = build(n)
    r, seconds, reads = send(case)
    statuses[r.status_code] = statuses.get(r.status_code, 0) + 1
    found = problems_of(case, r, seconds, reads)
    if n % 4 == 0 or ONLY:
        r2, _, _ = send(case)
        if fingerprint(r2) != fingerprint(r):
            again_bad.append(f"case {n} {case.path}?{case.query}: {fingerprint(r)[:3]} then {fingerprint(r2)[:3]}")
    if found:
        bad.append(f"case {n} (FUZZ_SEED={SEED} FUZZ_ONLY={n}) {case.headers} {case.path}?{case.query[:80]}: "
                   + "; ".join(found))
    counts["cases"] += 1
    counts["predicted"] += case.asked is not None
elapsed = time.perf_counter() - started
print(f"# {counts['cases']} cases in {elapsed:.1f} s, seed {SEED}; statuses {dict(sorted(statuses.items()))}")
for line in bad[:20] + again_bad[:10]:
    print("#", line[:600])

check("every case answered, never a 500, each within its time and reads",
      not [b for b in bad if "answered 5" in b or " took " in b or "documents" in b],
      [b for b in bad if "answered 5" in b or " took " in b or "documents" in b][:5])
check("a redirect goes to a target registered for the key asked for, on its host, with the request's query string",
      not [b for b in bad if "redirected to" in b], [b for b in bad if "redirected to" in b][:5])
check("the level that answers is the most specific registered level that applies to the qualifiers asked for",
      not [b for b in bad if "answered by" in b or "no level applies" in b],
      [b for b in bad if "answered by" in b or "no level applies" in b][:5])
check("no answer carries another key's host or description", not [b for b in bad if "another key's" in b],
      [b for b in bad if "another key's" in b][:5])
check("no answer names a Host the installation does not know, nor its internal name",
      not [b for b in bad if "the request's Host" in b or "internal name" in b],
      [b for b in bad if "the request's Host" in b or "internal name" in b][:5])
check("the same request gives the same answer", not again_bad, again_bad[:5])
if not ONLY:
    check("the cases reach every kind of answer (redirect, linkset, choice, refusal, unknown code)",
          all(statuses.get(s) for s in (200, 307, 400, 404)), statuses)
    check("the cases predict the answering level of many requests (one in ten at least)",
          counts["predicted"] * 10 >= counts["cases"], counts)

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
