"""
Development test for the Resolver CE web and data entry code of this branch (no Docker, no MongoDB).

Documents are authored with the real data-entry code (data_entry_logic) and resolved with the real
web server code through Flask's test client; MongoDB and the GS1 toolkit are stubbed.

  pip install -r web_server/src/requirements.txt jsonschema
  python dev-tests/resolver/test_resolver.py          # RESOLVER_REPO=<path> to test another checkout
"""
import base64
import copy
import glob
import importlib
import importlib.util
import json
import os
import re
import shutil
import sys
import types

import jsonschema

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))
SCHEMA = json.load(open(os.path.join(HERE, "linkset-schema.json")))   # https://ref.gs1.org/standards/resolver/linkset-schema
# https://ref.gs1.org/standards/resolver/description-file-schema (version 1.2.0)
DESCRIPTION_SCHEMA = json.load(open(os.path.join(HERE, "description-file-schema.json")))

# ---------------------------------------------------------------- stubs and authoring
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
# the real mapping of an anchor to a document id (web_db._reformat_id), on a dictionary instead of MongoDB
_spec = importlib.util.spec_from_file_location("real_web_db", os.path.join(REPO, "web_server", "src", "web_db.py"))
real_web_db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_web_db)
web_db = types.ModuleType("web_db")


def read_document(anchor):
    key = real_web_db._reformat_id(anchor)
    return {"response_status": 200, "data": copy.deepcopy(DB[key])} if key in DB else {"response_status": 404, "error": "nf"}


web_db.read_document = read_document
sys.modules["web_db"] = web_db
os.environ.setdefault("FQDN", "id.example.org")
os.environ["RESOLVER_ORG_NAME"] = "Example Org"      # an operator is configured from start-up (footer of the pages)
os.environ.setdefault("MONGO_URI", "mongodb://unused")
import web_logic  # noqa: E402
REAL_TOOLKIT = web_logic._call_gs1_toolkit           # the production check (gs1_syntax.py, else Node.js)
if shutil.which("node"):                             # the toolkit where the repository keeps it, as the image runs it
    web_logic.NODE_PATH = shutil.which("node")
    web_logic.TOOLKIT_DIR = os.path.join(REPO, "web_server", "src", "gs1-digitallink-toolkit")
web_logic._call_gs1_toolkit = lambda s: True
ENGINE = os.environ.get("GS1_SYNTAX_ENGINE")        # optional: the real GS1 Barcode Syntax Engine


def engine_check(ai_data_string):
    """What the resolver's toolkit call does in production: accept or refuse the GS1 Digital Link URI (or an
    element string), with the GS1 Barcode Syntax Engine."""
    script = os.path.join(ENGINE, "_resolver_check.mjs")
    if not os.path.exists(script):
        with open(script, "w") as fh:
            fh.write('import {GS1encoder} from "gs1encoder"; const g = new GS1encoder(); await g.init();'
                     'const a = process.argv[2];'
                     'try { if (a.startsWith("https://")) g.dataStr = a; else { g.aiDataStr = a; g.getDLuri(null); } }'
                     'catch (e) { g.free(); process.exit(1); } g.free();')
    import subprocess
    return subprocess.run(["node", script, ai_data_string], cwd=ENGINE, capture_output=True).returncode == 0
from __init__ import create_app  # noqa: E402

client = create_app().test_client()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def get(path, accept="*/*", language="pt-BR,pt;q=0.9", cookie=None):
    if cookie:
        client.set_cookie("gs1resolver_lang", cookie, domain="localhost")
    else:
        client.delete_cookie("gs1resolver_lang", domain="localhost")
    return client.get("/api" + path, headers={"Accept": accept, "Accept-Language": language})


# ---------------------------------------------------------------- fixtures (the scenario used during development)
G = "/01/07898357410015"
author({"anchor": G, "itemDescription": "Teste 01", "defaultLinktype": "gs1:instructions", "links": [
    {"linktype": "gs1:instructions", "href": "https://www.codigo2d.com.br", "title": "Código 2D", "type": "text/html", "hreflang": ["pt"]},
    {"linktype": "gs1:pip", "href": "https://www.codigo2d.com.br/produto", "title": "Produto", "type": "text/html", "hreflang": ["pt"], "fwqs": False}]})
author({"anchor": G, "qualifiers": [{"10": "123"}], "itemDescription": "Teste Lote", "defaultLinktype": "gs1:instructions", "links": [
    {"linktype": "gs1:instructions", "href": "https://www.example.org", "title": "Lote 123", "type": "text/html", "hreflang": ["pt"]}]})

# ---------------------------------------------------------------- redirection
redirects = [
    (G, "https://www.codigo2d.com.br"),
    (G + "?linkType=gs1:instructions", "https://www.codigo2d.com.br?linkType=gs1:instructions"),
    (G + "?linkType=instructions", "https://www.codigo2d.com.br?linkType=instructions"),
    (G + "?linkType=https://gs1.org/voc/instructions", "https://www.codigo2d.com.br"),
    (G + "?linkType=https://ref.gs1.org/voc/instructions", "https://www.codigo2d.com.br"),
    (G + "?linkType=defaultLink", "https://www.codigo2d.com.br"),
    (G + "?linkType=defaultlink", "https://www.codigo2d.com.br"),
    (G + "?linkType=pip&x=1", "https://www.codigo2d.com.br/produto"),          # fwqs false: no query string
    (G + "/10/123", "https://www.example.org"),
    (G + "/10/123/", "https://www.example.org"),                                  # trailing slash
    (G + "/10/123?linkType=pip", "https://www.codigo2d.com.br/produto"),       # inherited from the GTIN level
    (G + "/10/111", "https://www.codigo2d.com.br"),                            # unknown batch walks up the tree
    (G + "/10/123/21/ABC", "https://www.example.org"),                           # serial within the batch
]
for path, expected in redirects:
    r = get(path)
    location = r.headers.get("Location", "")
    check(f"307 {path}", r.status_code == 307 and location.startswith(expected), f"{r.status_code} {location}")

# GS1 Digital Link data attributes (URI Syntax 4.10) in the query string, as the portal puts them in QR
# codes: passed on to the target exactly as sent, in order and encoding (Resolver standard 2.12,
# requirement 19), also for a link with "fwqs": false (the option was removed in release 1.2.0). The
# resolver does not judge them: an invalid date is passed on too.
data_attributes = [
    (G + "?17=261231&3103=000500", "https://www.codigo2d.com.br?17=261231&3103=000500"),
    (G + "/10/123?17=261231", "https://www.example.org?17=261231"),
    (G + "?linkType=gs1:instructions&17=261231", "https://www.codigo2d.com.br?linkType=gs1:instructions&17=261231"),
    (G + "?99=A%28B%29%2FC%26D&17=261231", "https://www.codigo2d.com.br?99=A%28B%29%2FC%26D&17=261231"),
    (G + "?linkType=pip&17=261231", "https://www.codigo2d.com.br/produto?linkType=pip&17=261231"),  # fwqs false ignored
    (G + "?17=261231;3103=000500", "https://www.codigo2d.com.br?17=261231;3103=000500"),    # ';' delimiter (4.11)
    (G + "?flag&17=261231", "https://www.codigo2d.com.br?flag&17=261231"),                 # a key without a value
    (G + "?17=261399", "https://www.codigo2d.com.br?17=261399"),
]
for path, expected in data_attributes:
    r = get(path)
    check(f"data attributes passed on: {path}", r.status_code == 307 and r.headers.get("Location") == expected,
          f"{r.status_code} {r.headers.get('Location')}")

for path in [G + "?linkType=gs1:recallStatus", G + "?linkType=gs1:linkset", G + "/10/123?linkType=recallStatus", "/01/07891234567895"]:
    r = get(path)
    check(f"404 {path}", r.status_code == 404, r.status_code)

# ---------------------------------------------------------------- linkset
for path, accept in [(G + "/10/123", "application/linkset+json"), (G + "?linkType=linkset", "*/*"), (G + "/10/111?linkType=linkset", "application/json")]:
    r = get(path, accept)
    body = r.get_json()
    try:
        jsonschema.validate(body, SCHEMA)
        valid = True
    except jsonschema.ValidationError as exc:
        valid = exc.message
    check(f"linkset valid {path}", r.status_code == 200 and valid is True, valid)
    check(f"linkset context header {path}", "json-ld#context" in (r.headers.get("Link") or ""), r.headers.get("Link"))
r = get(G + "/10/123?linkType=linkset", "application/ld+json")
check("JSON-LD on request", r.content_type.startswith("application/ld+json") and "@context" in r.get_json())
# F22: the gs1: prefix is https://ref.gs1.org/voc/ (section 2.14); stored documents keep https://gs1.org/voc/ keys
check("JSON-LD context: gs1 is https://ref.gs1.org/voc/", r.get_json()["@context"].get("gs1") == "https://ref.gs1.org/voc/",
      r.get_json()["@context"].get("gs1"))
for path in [G, G + "/10/123"]:
    text = get(path + "?linkType=linkset", "application/linkset+json").get_data(as_text=True)
    keys = [k for item in json.loads(text)["linkset"] for k in item if k.startswith("http")]
    check(f"linkset link types in https://ref.gs1.org/voc/ {path}",
          keys and all(k.startswith("https://ref.gs1.org/voc/") for k in keys) and "https://gs1.org/voc/" not in text, keys)
check("documents keep the https://gs1.org/voc/ keys", "https://gs1.org/voc/pip" in DB["01_07898357410015"]["data"][0]["linkset"][0])
check("public link type key: GS1 addresses folded, other namespaces kept",
      [web_logic.public_linktype_key(k) for k in ("https://gs1.org/voc/pip", "http://www.gs1.org/voc/epil",
                                                    "https://ref.gs1.org/voc/smpc", "https://example.org/rel/x")]
      == ["https://ref.gs1.org/voc/pip", "https://ref.gs1.org/voc/epil", "https://ref.gs1.org/voc/smpc", "https://example.org/rel/x"])

# ---------------------------------------------------------------- HTML pages and language
cases = [("pt-BR,pt;q=0.9", None, "pt-BR"), ("pt-BR,pt;q=0.9", "en-GB", "en-GB"), ("en-GB", None, "en-GB"),
         ("en-GB", "pt-BR", "pt-BR"), ("nl-NL", "bogus", "en-GB"), ("de-DE", "bogus", "de"), ("en;q=0.5,pt;q=0.9", None, "pt-BR")]
for language, cookie, expected in cases:
    r = get(G + "?linkType=gs1:recallStatus", "text/html", language, cookie)
    html = r.get_data(as_text=True)
    check(f"HTML 404 lang={language} cookie={cookie}", r.status_code == 404 and f'<html lang="{expected}"' in html
          and "GS1 Digital Link Resolver Suite CE" in html and 'id="lang"' in html, r.status_code)
r = get(G + "?linkType=linkset", "text/html")
check("HTML linkset page", r.status_code == 200 and r.content_type.startswith("text/html"))
html = r.get_data(as_text=True)
check("HTML linkset page (the item's page, ADR 0011): one level, no level headings, the code in human readable form",
      "<h2>" not in html.split("<main>", 1)[1] and "(01) 07898357410015" in html, html[html.find("<main>"):][:300])
r = get(G + "/10/123?linkType=linkset", "text/html")
batch_html = r.get_data(as_text=True)
check("HTML linkset page: levels named from the absolute anchors (batch and product)", "<h2>Lote 123</h2>" in batch_html
      and "<h2>Produto (todas as unidades)</h2>" in batch_html, batch_html[batch_html.find("<h2>"):][:200])
# Targets that are not web addresses (stored through the API, which takes any href) are listed, not linked
UNSAFE = "/01/07890000000772"
author({"anchor": UNSAFE, "itemDescription": "Unsafe targets", "defaultLinktype": "gs1:pip", "links": [
    {"linktype": "gs1:pip", "href": "https://example.org/ok", "title": "Web page", "type": "text/html", "hreflang": ["en"]},
    {"linktype": "gs1:epil", "href": "javascript:alert(document.cookie)", "title": "Script", "type": "text/html", "hreflang": ["en"]},
    {"linktype": "gs1:smpc", "href": " JavaScript:alert(1)", "title": "Script 2", "type": "text/html", "hreflang": ["en"]},
    {"linktype": "gs1:faqs", "href": "data:text/html,<script>alert(1)</script>", "title": "Data", "type": "text/html", "hreflang": ["en"]}]})
unsafe_html = get(UNSAFE + "?linkType=linkset", "text/html").get_data(as_text=True)
check("HTML linkset page: an https target linked (through the click route)", unsafe_html.count('href="/_click?') == 1)
check("HTML linkset page: javascript: and data: targets listed without a link",
      "javascript:" not in unsafe_html.lower().split('<script type="application/ld+json">')[0].split("<script>")[0]
      and 'href="data:' not in unsafe_html and 'href=" javascript' not in unsafe_html.lower()
      and unsafe_html.count('class="off"') == 3 and "Script 2" in unsafe_html, unsafe_html[unsafe_html.find("<main>"):][:900])
unsafe_404 = get(UNSAFE + "?linkType=gs1:recallStatus", "text/html").get_data(as_text=True)
check("HTML 404 page lists the same targets without links", 'class="unlinked"' in unsafe_404 and "javascript:alert" not in unsafe_404)
check("HTML pages: logo links to the home page", '<a class="brand" href="/" title="Página inicial do Resolver">' in html)
embedded = re.search(r'<img src="data:image/svg\+xml;base64,([A-Za-z0-9+/=]+)"', html)
check("…the footer links to the installation's privacy notice, in the page's language (ADR 0017)",
      '<a href="/portal/privacy">Aviso de privacidade</a>' in html)
check("…the project's logo embedded as SVG, not GS1's", embedded is not None and 'alt="GS1"' not in html
      and base64.b64decode(embedded.group(1)).startswith(b"<svg") and b"Digital Link Resolver" in base64.b64decode(embedded.group(1)))
check("CORS exposes Link", "Link" in (get(G).headers.get("Access-Control-Expose-Headers") or ""))

# ---------------------------------------------------------------- upstream regression expectations (tests/setup_test.py)
for f in glob.glob(os.path.join(REPO, "tests", "test_*.json")):
    data = json.load(open(f))
    for doc in data if isinstance(data, list) else [data]:
        author(doc)
upstream = [
    ("/01/09506000134376", {}, "https://dalgiardino.com/medicinal-compound/pil.html"),
    ("/01/09506000134376/21/HELLOWORLD", {}, "pil.html?serial=HELLOWORLD"),
    ("/01/09506000134376/10/LOT01", {}, "pil.html?lot=LOT01"),
    ("/8004/0950600013430000001", {}, "assets/8004/0950600013430000001.html"),
    ("/8004/095060001343999999", {}, "assets?giai=095060001343999999"),
]
for path, headers, expected in upstream:
    r = client.get("/api" + path, headers=headers)
    check(f"upstream {path}", r.status_code == 307 and expected in r.headers.get("Location", ""), r.headers.get("Location"))
for link_type in ["gs1:hasRetailers", "gs1:pip", "gs1:recipeInfo", "gs1:sustainabilityInfo"]:
    for language in ["en", "es", "vi", "ja"]:
        r = client.get("/api/01/09506000134352?linktype=" + link_type, headers={"Accept-Language": language, "Accept": "*/*"})
        location = r.headers.get("Location", "")
        check(f"upstream {link_type} {language}", r.status_code == 307 and f"test_lt={link_type}" in location
              and f"test_lang={language}" in location, location)

# ---------------------------------------------------------------- data entry summary
data_entry.data_entry_db.read_all_documents = lambda: {"response_status": 200, "data": [copy.deepcopy(d) for d in DB.values()]}
summary = data_entry.read_summary()
lines = summary.get("data") or []
batch_line = [l for l in lines if l.get("qualifiers")]
check("summary: one line per entry", summary.get("response_status") == 200 and len(lines) == sum(len(d["data"]) for d in DB.values()), summary)
check("summary: fields", all({"anchor", "itemDescription", "defaultLinktype", "linkCount"} <= set(l) for l in lines), lines[:1])
check("summary: batch entry keeps its qualifiers", bool(batch_line) and batch_line[0]["qualifiers"] == [{"10": "123"}], batch_line[:1])
check("summary: sorted by anchor", [l["anchor"] for l in lines] == sorted(l["anchor"] for l in lines))
with_links = data_entry.read_summary(True).get("data") or []
check("summary with links: every link included", all(len(l.get("links") or []) == l["linkCount"] for l in with_links)
      and "links" not in lines[0], with_links[:1])

# ---------------------------------------------------------------- resolver description file
for var in ("RESOLVER_ORG_NAME", "RESOLVER_ORG_URL", "RESOLVER_CONTACT_STREET", "RESOLVER_CONTACT_LOCALITY", "RESOLVER_CONTACT_REGION",
            "RESOLVER_CONTACT_POSTCODE", "RESOLVER_CONTACT_COUNTRY", "RESOLVER_CONTACT_TELEPHONE"):
    os.environ.pop(var, None)
r = client.get("/api/.well-known/gs1resolver")
d = r.get_json()
check("description: JSON", r.status_code == 200 and r.content_type.startswith("application/json"), r.content_type)
check("description: resolverRoot from FQDN", d.get("resolverRoot") == "https://id.example.org", d.get("resolverRoot"))
check("description: template contact when no operator is set", d.get("contact") == {"fn": "My Organisation"}, d.get("contact"))
os.environ.update(RESOLVER_ORG_NAME="Example Org", RESOLVER_CONTACT_LOCALITY="São Paulo",
                  RESOLVER_CONTACT_COUNTRY="Brazil", RESOLVER_CONTACT_TELEPHONE="+55 11 0000 0000")
d = client.get("/api/.well-known/gs1resolver").get_json()
check("description: contact from RESOLVER_*",
      d.get("contact") == {"fn": "Example Org", "hasAddress": {"locality": "São Paulo", "country-name": "Brazil"},
                           "hasTelephone": "tel:+55-11-0000-0000"}, d.get("contact"))
check("description: other properties kept", d.get("supportedPrimaryKeys") == ["all"] and "activeLinkTypes" in d)
os.environ["RESOLVER_ORG_URL"] = "https://www.example.org"
d = client.get("/api/.well-known/gs1resolver").get_json()
check("description: operator's web address as vCard hasURL (for the home page link)",
      d.get("contact", {}).get("hasURL") == "https://www.example.org", d.get("contact"))
try:
    jsonschema.validate(d, DESCRIPTION_SCHEMA)
    valid = True
except jsonschema.ValidationError as exc:
    valid = exc.message
check("description: validates against the official description file schema", valid is True, valid)

# The operator is set by each installation (RESOLVER_ORG_NAME, RESOLVER_ORG_URL): nothing in the code
# names an organisation, and the footer of the resolver's pages shows whatever is configured.
for path in [G + "?linkType=linkset", G + "?linkType=gs1:recallStatus", "/01/07891234567895"]:
    for language, sentence in (("pt-BR", "Serviço GS1 Digital Link operado por Example Org"),
                               ("en-GB", "GS1 Digital Link service operated by Example Org")):
        page_html = get(path, "text/html", language).get_data(as_text=True)
        check(f"HTML page footer names the configured operator {path} {language}", sentence in page_html,
              page_html[-400:])

# ---------------------------------------------------------------- every primary key (URI Syntax 1.7, section 4.3)
KEY_EXAMPLES = {"01": "09506000999999", "8006": "095060001343520102", "8013": "1987654Ad4X4bL5ttr2310c2K",
                "8010": "9506000ABC-1", "414": "9506000134376", "417": "9506000134376", "8017": "950600013437612342",
                "8018": "950600013437612342", "255": "95060001343761234", "00": "095060001343520000",
                "253": "9506000134376ABC", "401": "9506000ABC", "402": "95060001343760123",
                "8003": "09506000134352ABC", "8004": "9506000ABC123"}
if ENGINE:
    web_logic._call_gs1_toolkit = engine_check
for ai, value in KEY_EXAMPLES.items():
    anchor = f"/{ai}/{value}"
    author({"anchor": anchor, "itemDescription": f"Key {ai}", "defaultLinktype": "gs1:pip", "links": [
        {"linktype": "gs1:pip", "href": f"https://example.org/key/{ai}", "title": "t", "type": "text/html", "hreflang": ["en"]}]})
    r = get(anchor)
    check(f"resolves {anchor}" + (" (real syntax engine)" if ENGINE else ""),
          r.status_code == 307 and r.headers.get("Location") == f"https://example.org/key/{ai}", (r.status_code, r.headers.get("Location")))
    r = get(anchor + "?linkType=linkset", "application/linkset+json")
    check(f"linkset for {anchor}", r.status_code == 200 and anchor in r.get_data(as_text=True), r.status_code)
# ---------------------------------------------------------------- key qualifiers (sections 4.4 and 4.9)
def link(href):
    return [{"linktype": "gs1:pip", "href": href, "title": "t", "type": "text/html", "hreflang": ["en"]}]


Q = "/01/09506000999982"       # a GTIN with a record per level: product, variant, variant + batch
author({"anchor": Q, "itemDescription": "Cascade", "defaultLinktype": "gs1:pip", "links": link("https://example.org/product")})
author({"anchor": Q, "qualifiers": [{"22": "V1"}], "itemDescription": "Cascade", "defaultLinktype": "gs1:pip",
        "links": link("https://example.org/variant")})
author({"anchor": Q, "qualifiers": [{"22": "V1"}, {"10": "L1"}], "itemDescription": "Cascade", "defaultLinktype": "gs1:pip",
        "links": link("https://example.org/variant-batch")})
for path, target in [(Q + "/22/V1/10/L1/21/S1", "variant-batch"), (Q + "/22/V1/10/L2", "variant"),
                     (Q + "/22/V2/10/L1", "product"), (Q + "/22/V1", "variant"), (Q + "/10/L1", "product")]:
    r = get(path)
    check(f"walk-up {path} → {target}", r.status_code == 307 and r.headers.get("Location") == f"https://example.org/{target}",
          (r.status_code, r.headers.get("Location")))
# A serial-number record keeps its variant and batch as information only (Resolver 2.5.9, rule 2): the
# resolver chooses records by their qualifiers alone, and the informative ones never reach the linkset.
U = "/01/09506000999975"
author({"anchor": U, "itemDescription": "Unit", "defaultLinktype": "gs1:pip", "links": link("https://example.org/u-product")})
author({"anchor": U, "qualifiers": [{"10": "B42"}], "itemDescription": "Unit", "defaultLinktype": "gs1:pip",
        "links": link("https://example.org/u-batch")})
author({"anchor": U, "qualifiers": [{"21": "S1"}], "informativeQualifiers": [{"22": "V1"}, {"10": "B42"}],
        "itemDescription": "Unit", "defaultLinktype": "gs1:pip", "links": link("https://example.org/u-serial")})
for path, target in [(U + "/22/V1/10/B42/21/S1", "u-serial"), (U + "/21/S1", "u-serial"), (U + "/10/OTHER/21/S1", "u-serial"),
                     (U + "/10/B42/21/S2", "u-batch"), (U + "/10/B42", "u-batch"), (U + "/22/V1", "u-product")]:
    r = get(path)
    check(f"informative qualifiers: {path} → {target}", r.status_code == 307 and r.headers.get("Location") == f"https://example.org/{target}",
          (r.status_code, r.headers.get("Location")))
r = get(U + "/22/V1/10/B42/21/S1?linkType=linkset", "application/linkset+json")
body = r.get_data(as_text=True)
try:
    jsonschema.validate(r.get_json(), SCHEMA)
    valid = True
except jsonschema.ValidationError as exc:
    valid = exc.message
check("informative qualifiers: not in the linkset, which stays valid", "informative" not in body and valid is True
      and "u-serial" in body and "u-batch" in body and "u-product" in body, (valid, body[:300]))

# Rule 4 of section 2.5.9: the linkset of /01/{gtin}/22/V/10/L/21/S is the union of the records 01+21,
# 01+22+10, 01+10, 01+22 and 01 (01+235 does not apply); the serial number's record answers the redirect.
R4 = "/01/09506000999982"
for qualifiers, name in [([], "key"), ([{"22": "V"}], "variant"), ([{"10": "L"}], "batch"),
                         ([{"22": "V"}, {"10": "L"}], "variant-batch"), ([{"21": "S"}], "serial"), ([{"235": "T"}], "tpx")]:
    author({"anchor": R4, **({"qualifiers": qualifiers} if qualifiers else {}), "itemDescription": "R4",
            "defaultLinktype": "gs1:pip", "links": link(f"https://example.org/r4-{name}")})
r = get(R4 + "/22/V/10/L/21/S")
check("rule 4: the serial number's record answers", r.headers.get("Location") == "https://example.org/r4-serial",
      (r.status_code, r.headers.get("Location")))
body = get(R4 + "/22/V/10/L/21/S?linkType=linkset", "application/linkset+json").get_data(as_text=True)
check("rule 4: the linkset is the union of 01+21, 01+22+10, 01+10, 01+22 and 01, without 01+235",
      all(f"r4-{n}" in body for n in ("serial", "variant-batch", "batch", "variant", "key")) and "r4-tpx" not in body, body[:400])
r = get(R4 + "/22/V/10/L")
check("rule 4: a variant's batch answers before the batch or the variant",
      r.headers.get("Location") == "https://example.org/r4-variant-batch", r.headers.get("Location"))
body = get(R4 + "/235/T?linkType=linkset", "application/linkset+json").get_data(as_text=True)
check("rule 4: the linkset of 01+235 is 01+235 and 01", "r4-tpx" in body and "r4-key" in body and "r4-batch" not in body, body[:300])

QUALIFIED = [("/415/9506000134376", [{"8020": "INV-1"}]), ("/414/9506000134376", [{"254": "EXT1"}]),
             ("/417/9506000134376", [{"7040": "1ABC"}]), ("/8004/9506000ABC123", [{"7040": "1ABC"}]),
             ("/8018/950600013437612342", [{"8019": "123"}]), ("/8010/9506000ABC-1", [{"8011": "123"}]),
             ("/01/09506000999999", [{"235": "TPX123"}])]
for anchor, qualifiers in QUALIFIED:
    author({"anchor": anchor, "qualifiers": qualifiers, "itemDescription": "q", "defaultLinktype": "gs1:pip",
            "links": link("https://example.org/q" + anchor.replace("/", "-"))})
    path = anchor + "".join(f"/{k}/{v}" for q in qualifiers for k, v in q.items())
    r = get(path)
    check(f"resolves {path}" + (" (real syntax engine)" if ENGINE else ""),
          r.status_code == 307 and r.headers.get("Location") == "https://example.org/q" + anchor.replace("/", "-"),
          (r.status_code, r.headers.get("Location")))

# ---------------------------------------------------------------- choosing a link (section 2.6.3, examples 5 to 13)
# The sample data of table 2-4: the default link type gs1:pip in English (first, so the default) and French,
# gs1:whatsInTheBox in three language/context variants, gs1:relatedVideo with no language.
X = "/01/09506000999913"
author({"anchor": X, "itemDescription": "Examples", "defaultLinktype": "gs1:pip", "links": [
    {"linktype": "gs1:pip", "href": "https://example.com/en/defaultPage", "title": "Default", "type": "text/html", "hreflang": ["en"]},
    {"linktype": "gs1:pip", "href": "https://example.com/fr/defaultPage", "title": "Défaut", "type": "text/html", "hreflang": ["fr"]},
    {"linktype": "gs1:whatsInTheBox", "href": "https://example.com/en/packContents/GB", "title": "Box", "type": "text/html", "hreflang": ["en"], "context": ["GB"]},
    {"linktype": "gs1:whatsInTheBox", "href": "https://example.com/fr/packContents/FR", "title": "Boîte", "type": "text/html", "hreflang": ["fr"], "context": ["FR"]},
    {"linktype": "gs1:whatsInTheBox", "href": "https://example.com/fr/packContents/CH", "title": "Boîte CH", "type": "text/html", "hreflang": ["fr"], "context": ["CH"]},
    {"linktype": "gs1:relatedVideo", "href": "https://example.com/video/abcd", "title": "Video"}]})


def location_of(path, language=None, accept="*/*"):
    headers = {"Accept": accept}
    if language is not None:
        headers["Accept-Language"] = language
    r = client.get("/api" + path, headers=headers)
    return r.status_code, (r.headers.get("Location") or "").split("?")[0]


for name, path, language, expected in [
    ("example 5: no language → the default", X, None, (307, "https://example.com/en/defaultPage")),
    ("example 6: fr → the French default", X, "fr", (307, "https://example.com/fr/defaultPage")),
    ("example 7: de → the default, not 300", X, "de", (307, "https://example.com/en/defaultPage")),
    ("q-values: fr;q=0.5, en;q=0.9 → English", X, "fr;q=0.5, en;q=0.9", (307, "https://example.com/en/defaultPage")),
    ("lookup: fr-CA → fr", X, "fr-CA,fr;q=0.8", (307, "https://example.com/fr/defaultPage")),
    ("example 8: relatedVideo, no language on the link", X + "?linkType=gs1:relatedVideo", "de", (307, "https://example.com/video/abcd")),
    ("example 9: instructions → 404", X + "?linkType=gs1:instructions", "en", (404, "")),
    ("example 10: pip + en", X + "?linkType=gs1:pip", "en", (307, "https://example.com/en/defaultPage")),
    ("example 11: pip + vi → 300", X + "?linkType=gs1:pip", "vi", (300, "")),
    ("example 12: whatsInTheBox + fr + CH", X + "?linkType=gs1:whatsInTheBox&context=CH", "fr", (307, "https://example.com/fr/packContents/CH")),
    ("example 13: whatsInTheBox + en + CH → language first", X + "?linkType=gs1:whatsInTheBox&context=CH", "en", (307, "https://example.com/en/packContents/GB")),
    ("linkType=defaultLink", X + "?linkType=gs1:defaultLink", "fr", (307, "https://example.com/en/defaultPage")),
    ("linkType=defaultLinkMulti + fr", X + "?linkType=gs1:defaultLinkMulti", "fr", (307, "https://example.com/fr/defaultPage")),
]:
    got = location_of(path, language)
    check(f"choosing a link, {name}", got == expected, got)
r = client.get("/api" + X + "?linkType=gs1:pip", headers={"Accept": "*/*", "Accept-Language": "vi"})
body = r.get_json(force=True, silent=True) or {}
try:
    jsonschema.validate(body, SCHEMA)
    valid = True
except jsonschema.ValidationError as exc:
    valid = exc.message
item = (body.get("linkset") or [{}])[0]
check("300: a valid linkset of the two gs1:pip links, with the anchor of their level",
      r.status_code == 300 and r.content_type.startswith("application/linkset+json") and valid is True
      and item.get("anchor") == "https://id.example.org" + X and len(item.get("https://ref.gs1.org/voc/pip", [])) == 2,
      (r.status_code, valid, body))
r = client.get("/api" + X + "?linkType=gs1:pip", headers={"Accept": "text/html", "Accept-Language": "vi"})
html300 = r.get_data(as_text=True)
check("300 for a browser: an HTML page listing both links", r.status_code == 300 and "text/html" in r.content_type
      and "example.com/en/defaultPage" in html300 and "example.com/fr/defaultPage" in html300)

# ---------------------------------------------------------------- the level that answered (ADR 0022, section 2.2)
ROOT = "https://" + os.environ["FQDN"]


def resolution(path, accept="*/*", language="en"):
    r = client.get("/api" + path, headers={"Accept": accept, "Accept-Language": language})
    return r.status_code, r.headers.get("Resolution-Anchor"), r.headers.get("Resolution-Match")


for path, level, match in [
        (Q, Q, "exact"),                                                   # the product, asked as the product
        (Q + "/22/V1", Q + "/22/V1", "exact"),
        (Q + "/22/V1/10/L1", Q + "/22/V1/10/L1", "exact"),
        (Q + "/22/V1/10/L2", Q + "/22/V1", "walk-up"),                      # a batch with no record of its own
        (Q + "/10/L1", Q, "walk-up"),                                       # the batch's record needs its variant
        (Q + "/22/V1/10/L1/21/S1", Q + "/22/V1/10/L1", "walk-up"),          # a serial within a registered batch
        (U + "/22/V1/10/B42/21/S1", U + "/21/S1", "exact"),                 # a unit's record covers batch and variant
        (U + "/10/OTHER/21/S1", U + "/21/S1", "exact"),
        (U + "/10/B42/21/S2", U + "/10/B42", "walk-up"),
        (U + "/21/S9", U, "walk-up"),                                       # a serial nobody registered
        (G + "/10/123?linkType=pip", G, "walk-up"),                        # the batch's record has no gs1:pip
        (G + "/10/123?linkType=gs1:instructions", G + "/10/123", "exact")]:
    got = resolution(path)
    check(f"Resolution-Anchor and -Match of {path}: {level} ({match})", got == (307, ROOT + level, match), got)
got = resolution(X + "?linkType=gs1:pip", language="vi")
check("300: Resolution-Anchor names the level whose links are offered", got == (300, ROOT + X, "exact"), got)
got = resolution(X + "?linkType=gs1:pip", "text/html", "vi")
check("300 for a browser: the same headers", got == (300, ROOT + X, "exact"), got)
check("no Resolution headers on a linkset (its anchors name the levels)",
      resolution(Q + "/22/V1/10/L2?linkType=linkset", "application/linkset+json") == (200, None, None))
check("no Resolution headers on a 404", resolution(Q + "?linkType=gs1:epil") == (404, None, None))
check("no Resolution headers on an unknown key", resolution("/01/09506000999906") == (404, None, None))
os.environ["FQDN_ALIASES"] = "id.brand.example"      # another of the installation's names (ADR 0039)
r = client.get("/api" + Q + "/10/L1", headers={"Accept": "*/*", "X-Forwarded-Host": "id.brand.example"})
check("Resolution-Anchor on the name the request was made on, like the linkset's anchors",
      r.headers.get("Resolution-Anchor") == "https://id.brand.example" + Q, r.headers.get("Resolution-Anchor"))
del os.environ["FQDN_ALIASES"]
r = client.get("/api" + Q + "/10/L1", headers={"Accept": "*/*", "X-Forwarded-Host": "id.brand.example"})
check("…on the installation's name when that name is not one of its names (ADR 0039)",
      r.headers.get("Resolution-Anchor") == ROOT + Q, r.headers.get("Resolution-Anchor"))
# ---------------------------------------------------------------- the notice on the pages (ADR 0022, section 2.3)
def page_of(path, language="en-GB,en;q=0.9"):
    r = client.get("/api" + path, headers={"Accept": "text/html", "Accept-Language": language})
    return r.status_code, r.get_data(as_text=True)


status, html = page_of(Q + "/22/V1/10/L2?linkType=linkset")
check("item's page of a batch without a record: a notice naming the batch and the level whose links are shown",
      status == 200 and 'class="level-notice"' in html and "Batch/lot L2 has no information of its own" in html
      and "The links below belong to this level: Variant V1." in html, html[html.find("<main"):][:600])
check("…above the links", html.find('class="level-notice"') < html.find("example.org/variant"))
status, html = page_of(Q + "/22/V1/10/L2?linkType=linkset", "pt-BR,pt;q=0.9")
check("…in the visitor's language (pt-BR)", "Lote L2 não tem informações próprias" in html
      and "Os links abaixo são deste nível: Variante V1." in html, html[html.find("<main"):][:600])
status, html = page_of(U + "/21/S9?linkType=linkset")
check("…a serial nobody registered: its unit named, the product's level shown",
      "Item (serial S9) has no information of its own" in html and "this level: Product (every unit)." in html)
for path in (Q + "/22/V1/10/L1?linkType=linkset", Q + "?linkType=linkset", U + "/22/V1/10/B42/21/S1?linkType=linkset"):
    status, html = page_of(path)
    check(f"no notice when the request's own level answers: {path}", status == 200 and "level-notice" not in html,
          html[html.find("<main"):][:300])
status, html = page_of(X + "/10/ZZ9?linkType=gs1:pip", "vi")
check("choice page (300) of a batch without a record: the notice too",
      status == 300 and "Batch/lot ZZ9 has no information of its own" in html, (status, html[html.find("<main"):][:400]))
status, html = page_of(X + "?linkType=gs1:pip", "vi")
check("…not when the choice is the request's own level", status == 300 and "has no information of its own" not in html)
check("…but the notice of a language not served (ADR 0028): Vietnamese asked, none of the links in it",
      "in your language" in html, html[html.find("<main"):][:400])
status, html = page_of(Q + "/10/" + "%3Ci%3EX" + "?linkType=linkset")
notice = html[html.find('class="level-notice"'):][:900]
check("a batch value with markup is shown as text in the notice, decoded",
      status == 200 and "Batch/lot &lt;i&gt;X has no information" in notice and "<i>X" not in html,
      html[html.find("<main"):][:400])
r = client.get("/api" + Q + "/22/V1/10/L2?linkType=linkset", headers={"Accept": "application/linkset+json"})
check("the linkset itself is unchanged: no private key of the notice in it",
      r.status_code == 200 and "_match" not in r.get_data(as_text=True) and "_anchor" not in r.get_data(as_text=True))

expose = get(Q).headers.get("Access-Control-Expose-Headers") or ""
check("CORS exposes Resolution-Anchor and Resolution-Match",
      "Resolution-Anchor" in expose and "Resolution-Match" in expose, expose)
body = client.get("/api" + X + "?linkType=linkset", headers={"Accept": "application/linkset+json"}).get_json(force=True)
item = body["linkset"][0]
check("linkset: gs1:defaultLink is the first default-type link; gs1:defaultLinkMulti lists both (2.5.8)",
      item["https://ref.gs1.org/voc/defaultLink"][0]["href"] == "https://example.com/en/defaultPage"
      and [l["href"] for l in item.get("https://ref.gs1.org/voc/defaultLinkMulti", [])]
      == ["https://example.com/en/defaultPage", "https://example.com/fr/defaultPage"], item)
author({"anchor": "/01/09506000999920", "itemDescription": "No media type", "defaultLinktype": "gs1:pip", "links": [
    {"linktype": "gs1:pip", "href": "https://example.com/a", "title": "A", "hreflang": ["en"]},
    {"linktype": "gs1:pip", "href": "https://example.com/b", "title": "B", "hreflang": ["fr"]}]})
got = location_of("/01/09506000999920?linkType=gs1:pip", "de")
check("links without a media type: no 400 (was a TypeError)", got[0] == 300, got)

# Query string (2.12), unspecified media type and HTML linkset (2.10), errors (2.4.1), description file (3)
r = client.get("/api" + X + "?linkType=linkset")             # no Accept header at all
check("no Accept header: the linkset as an HTML page, with the linkset embedded as JSON-LD",
      r.status_code == 200 and "text/html" in r.content_type
      and '<script type="application/ld+json">' in r.get_data(as_text=True), r.content_type)
check("a single unknown path segment → 400, not 500", get("/notadigitallink").status_code == 400, get("/notadigitallink").status_code)
check("…and an HTML page for a browser", get("/notadigitallink", "text/html").status_code == 400)
description = get("/.well-known/gs1resolver").get_json(force=True)
check("description file: no internal _id; termsOfUse only when RESOLVER_TERMS_URL is set",
      "_id" not in description and "termsOfUse" not in description, list(description)[:6])

# A value with '/', written %2F (URI Syntax 1.7, 4.2): one segment, not two
SL = "/01/09506000999937"
author({"anchor": SL, "itemDescription": "Slash", "defaultLinktype": "gs1:pip", "links": link("https://example.org/slash-product")})
author({"anchor": SL, "qualifiers": [{"10": "A/B"}], "itemDescription": "Slash", "defaultLinktype": "gs1:pip",
        "links": link("https://example.org/slash-batch")})
check("batch A/B (%2F) finds its record", location_of(SL + "/10/A%2FB") == (307, "https://example.org/slash-batch"),
      location_of(SL + "/10/A%2FB"))
check("batch A/C (%2F) walks up to the GTIN", location_of(SL + "/10/A%2FC") == (307, "https://example.org/slash-product"),
      location_of(SL + "/10/A%2FC"))
body = client.get("/api" + SL + "/10/A%2FB?linkType=linkset", headers={"Accept": "application/linkset+json"}).get_json(force=True)
check("…and its anchor keeps the value encoded", body["linkset"][0]["anchor"].endswith("/10/A%2FB"), body["linkset"][0]["anchor"])

# ---------------------------------------------------------------- EPC binary strings (Resolver 2.3, EPCB 1.0.0)
author({"anchor": "/01/09528765123457", "itemDescription": "EPCB example", "defaultLinktype": "gs1:pip",
        "links": link("https://example.org/epcb")})
author({"anchor": "/01/79521141123453", "itemDescription": "TDS annex E.3", "defaultLinktype": "gs1:pip",
        "links": link("https://example.org/e3")})
EPCB_EH, EPCB_EX = "/eh30164596f40c0e5cbe991a83", "/exMBZFlvQMDly-mRqD"       # EPCB 4.2.1 and 4.2.2, SGTIN-96


def full_location(path):
    r = client.get("/api" + path, headers={"Accept": "*/*"})
    return r.status_code, r.headers.get("Location")


def linkset_anchor(path):
    r = client.get("/api" + path + "?linkType=linkset", headers={"Accept": "application/linkset+json"})
    return r.get_json(force=True)["linkset"][0]["anchor"] if r.status_code == 200 else r.status_code


for path in (EPCB_EH, EPCB_EX):
    check(f"EPC binary string {path} resolves as /01/09528765123457/21/123456789123",
          location_of(path) == (307, "https://example.org/epcb"), location_of(path))
    anchor, expected = linkset_anchor(path), linkset_anchor("/01/09528765123457/21/123456789123")
    check(f"…its linkset is the decompressed URI's, same anchor {path}", anchor == expected and "/01/09528765123457" in anchor
          and "/eh" not in anchor and "/ex" not in anchor, (anchor, expected))
check("the request's own query string is passed on (and linkType applies)",
      full_location(EPCB_EH + "?linkType=gs1:pip&x=1") == (307, "https://example.org/epcb?linkType=gs1:pip&x=1"),
      full_location(EPCB_EH + "?linkType=gs1:pip&x=1"))
DSGTIN = "/ehfb342cde795211411234538566cb0afc4"                              # TDS annex E.3, DSGTIN+ (17)220630
check("DSGTIN+ date passed on as a data attribute", full_location(DSGTIN) == (307, "https://example.org/e3?17=220630"),
      full_location(DSGTIN))
check("…before the request's own query string", full_location(DSGTIN + "?x=1") == (307, "https://example.org/e3?17=220630&x=1"),
      full_location(DSGTIN + "?x=1"))
SGTIN_PP = "/ehfd3795211411234538566cb0afc525065f1876f0d996d800"            # TDS annex E.3, SGTIN++ (id.example.com)
check("SGTIN++ resolves here; the hostname in the EPC is not used", location_of(SGTIN_PP) == (307, "https://example.org/e3"),
      location_of(SGTIN_PP))
AIDC = "/ehf7b07898357410015624b510031ec5cd67c0"      # SGTIN+ S1 with +AIDC (10)123 and (17)261231
check("+AIDC batch goes to the path (batch record), expiry date to the query string",
      full_location(AIDC) == (307, "https://www.example.org?17=261231"), full_location(AIDC))
for path, problem in [("/eh", "no EPC binary string"), ("/eh00000000000000000000000000", "unprogrammed header"),
                      ("/ehfe00", "reserved header"), ("/eh3500e86f8000a9e000000586", "GID-96, no GS1 Digital Link"),
                      ("/eh30164596f40c0e5cbe991a830001", "data after the end of the EPC")]:
    r = get(path)
    body = r.get_json(force=True) or {}
    check(f"400 for an EPC binary string that does not decode ({problem})",
          r.status_code == 400 and "EPC binary string" in body.get("error", ""), (r.status_code, body))
r = client.get("/api/eh3500e86f8000a9e000000586")                                 # no Accept header: HTML
check("…as an HTML page for a browser", r.status_code == 400 and r.mimetype == "text/html", (r.status_code, r.mimetype))
r = get("/EH30164596f40c0e5cbe991a83")
check("upper-case 'EH' is not an EPC binary string (RE3): 400", r.status_code == 400, r.status_code)

if ENGINE:
    r = get("/00/095060001343520001")
    check("wrong SSCC check digit refused by the syntax engine", r.status_code == 400, r.status_code)
    r = get("/415/9506000134376")
    check("415 without its required 8020 refused by the syntax engine", r.status_code == 400, r.status_code)
    r = get("/01/09506000999999/235/TPX123/10/L1")
    check("UPUI combined with a batch refused by the syntax engine", r.status_code == 400, r.status_code)
    # Section 2.4.1 with the engine's GS1 Digital Link parser (URI Syntax 1.7, 4.9 and 4.10)
    for path, problem in [(G + "/21/S1/10/L1", "qualifiers out of order"), (G + "/17/261231", "a data attribute in the path"),
                          (G + "/99/ABC", "an AI that is not a qualifier of the key"), (G + "/10", "a qualifier without a value")]:
        r = get(path)
        check(f"400 for {problem}: {path}", r.status_code == 400, r.status_code)
    r = get(SL + "/10/A%2FB")
    check("a valid value with '/' passes the engine", r.status_code == 307, r.status_code)
    r = get("/ehf7b09506000134352624b5725813")                # SGTIN+ with +AIDC (7258) and none of what it needs
    check("data attributes decoded from an EPC are checked by the engine (7258 without 8018 and 7259): 400",
          r.status_code == 400 and "7258" in (r.get_json(force=True) or {}).get("error", ""), (r.status_code, r.get_data(as_text=True)[:200]))
    check("EPCB example passes the engine", location_of(EPCB_EH) == (307, "https://example.org/epcb"), location_of(EPCB_EH))
    check("DSGTIN+ with its date passes the engine", location_of(DSGTIN)[0] == 307, location_of(DSGTIN))
else:
    print("SKIP real syntax engine checks (set GS1_SYNTAX_ENGINE, see dev-tests/portal/test_keys.py)")

# ---------------------------------------------------------------- template records (official code; U-001)
# A record whose qualifier is a template ({lot}) answers any value, which goes into its links. The value comes from the
# request: it must stay data inside the address registered, percent-encoded, never able to change the linkset's
# structure (the official code replaced it in the linkset's JSON text and parsed that again, so a value with quotes
# could replace the target). The same holds for the {0}/{1} templates of a serialised key (GIAI, GRAI…).
from urllib.parse import quote, unquote, urlsplit  # noqa: E402
T = "/01/09506000777719"
author({"anchor": T, "itemDescription": "Template", "defaultLinktype": "gs1:pip", "qualifiers": [{"10": "{lot}"}],
        "links": [{"linktype": "gs1:pip", "href": "https://brand.example/lot/{lot}?ref=dl", "title": "Lot {lot}",
                   "type": "text/html", "hreflang": ["en"]}]})
r = get(T + "/10/ABC123")
check("template record: the batch's value goes into the target", r.status_code == 307
      and r.headers.get("Location", "").startswith("https://brand.example/lot/ABC123?ref=dl"), r.headers.get("Location"))
# every value below is in GS1's character set 82, so the resolver accepts it as a batch number
for label, value in (("quotes that close the string and add an href", '","href":"//ab.cd'),
                     ("a single quote, parentheses and a comma", "A'(B),C"), ("a slash and a question mark", "A/B?x=1"),
                     ("a colon, a semicolon and an equals sign", "x:1;y=2"), ("a percent sign and an ampersand", "5%&6")):
    r = get(T + "/10/" + quote(value, safe=""))
    location = r.headers.get("Location", "")
    parts = urlsplit(location)
    check(f"template record, a value with {label}: the registered host and path, the value encoded in one segment",
          r.status_code == 307 and parts.hostname == "brand.example" and parts.path.startswith("/lot/")
          and unquote(parts.path[len("/lot/"):]) == value and parts.query.startswith("ref=dl"), f"{r.status_code} {location}")
r = get(T + "/10/" + quote('","href":"//ab.cd', safe="") + "?linkType=linkset", accept="application/linkset+json")
links = [link for item in (r.get_json(silent=True) or {}).get("linkset", []) for key, value in item.items()
         if key.startswith("https://ref.gs1.org/voc/") for link in value]
check("template record, injected value in the linkset: every link to the registered host, the title showing the value as text",
      r.status_code == 200 and links and all(urlsplit(link["href"]).hostname == "brand.example"
                                             and link["title"] == 'Lot ","href":"//ab.cd' for link in links), links)
GI = "/8004/0950600013430"
author({"anchor": GI, "itemDescription": "Assets", "defaultLinktype": "gs1:pip",
        "links": [{"linktype": "gs1:pip", "href": "https://brand.example/asset/{0}/{1}", "title": "Asset {1}",
                   "type": "text/html", "hreflang": ["en"]}]})
# the official search for the longest stored prefix is a binary search: with this anchor it finds it for a rest of
# seven or eight characters
r = get(GI + "7777777")
check("serialised key template ({0}/{1}): the key's prefix and the rest go into the target", r.status_code == 307
      and r.headers.get("Location", "").startswith("https://brand.example/asset/0950600013430/7777777"),
      r.headers.get("Location"))
r = get(GI + quote('7","x":"', safe=""))
location = r.headers.get("Location", "")
check("serialised key template, a rest with quotes: the registered host, the rest encoded in one segment",
      r.status_code == 307 and urlsplit(location).hostname == "brand.example"
      and unquote(urlsplit(location).path) == '/asset/0950600013430/7","x":"', f"{r.status_code} {location}")

# Document ids (ADR 0049, finding U-004): a value's own "_" kept, a %2F in a value never read as the slash after the AI
UNDER = "/8004/0950600013A_B"
author({"anchor": UNDER, "itemDescription": "Asset", "defaultLinktype": "gs1:pip",
        "links": [{"linktype": "gs1:pip", "href": "https://brand.example/a_b", "title": "A_B", "type": "text/html",
                   "hreflang": ["en"]}]})
r = get(UNDER)
check("a key value with '_' resolves to its own record", r.status_code == 307
      and r.headers.get("Location") == "https://brand.example/a_b", f"{r.status_code} {r.headers.get('Location')}")
r = get("/8004/0950600013A%2FB")
check("…the value A/B (a %2F) does not read the record of A_B (the official code turned every '/' into '_')",
      r.status_code != 307 and "brand.example/a_b" not in r.headers.get("Location", ""),
      f"{r.status_code} {r.headers.get('Location')}")
answers = [get(p, accept="application/json") for p in (G + "%2F", G + "%2F%2F", "/8013/9506000ABR7%2F", "/8013/9506000ABR7",
                                                        "/401/9506000ABC-1%2F")]
check("a key's value ending in %2F is checked whole by the syntax engine: a GTIN or a GMN that the slash makes invalid "
      "→ 400, not an unknown key; a GINC whose set allows the '/' → syntax accepted (finding F-036)",
      [r.status_code for r in answers] == [400, 400, 400, 404, 404]
      and "401_9506000ABC-1/" in answers[4].get_data(as_text=True),
      [(r.status_code, r.get_data(as_text=True)[:80]) for r in answers])
check("web_db: an anchor's id keeps the value's '_' and turns only the slash after the AI",
      [real_web_db._reformat_id(a) for a in ("/01/09506000134352", "01/09506000134352", "8004_A_B", "/8004/A_B",
                                             "8004_A/B", "/8004/A/B")]
      == ["01_09506000134352", "01_09506000134352", "8004_A_B", "8004_A_B", "8004_A/B", "8004_A/B"])

# Error answers without the exception's text (ADR 0050, finding U-006)
import ast  # noqa: E402
import logging  # noqa: E402
from pymongo import errors as pymongo_errors  # noqa: E402

SECRET = "db-host.internal:27017 (secret detail)"


def answers_from_exception(folder):
    """Every answer built from an exception's text (the official code answered 'Unexpected error occurred. Details: ' + str(e) and the like):
    dev-tests/exception_answers.py, the rule shared with the portal's routes (ADR 0050 §2.5): a return, abort() or raise
    in an except block using the exception, a name taken from it, or a traceback; '# own message' and '# log only'
    mark the lines that may."""
    sys.path.insert(0, os.path.join(REPO, "dev-tests"))
    import exception_answers
    return exception_answers.findings(os.path.join(REPO, folder))


class LogLines(logging.Handler):
    """The service's log as an operator reads it, tracebacks included."""
    def __init__(self):
        super().__init__()
        self.lines = []
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))

    def emit(self, record):
        self.lines.append(self.format(record))


found = answers_from_exception(os.path.join("web_server", "src"))
check("error answers: no answer of the resolver built from an exception's text", not found, found)
log = LogLines()
logging.getLogger().addHandler(log)


class FailingCollection:
    def find_one(self, *args, **kwargs):
        raise pymongo_errors.ServerSelectionTimeoutError(SECRET)


real_web_db._resolver_collection = FailingCollection()
failed = real_web_db.read_document(UNDER)
real_web_db._resolver_collection = None
check("error answers: web_db on a database that fails → 500 with a fixed text, not its message (host and port)",
      failed["response_status"] == 500 and SECRET not in json.dumps(failed) and "log" in failed["error"], failed)
real_unserved = web_logic.unserved


def failing_unserved(*args, **kwargs):
    raise RuntimeError(SECRET)


web_logic.unserved = failing_unserved
r = get(UNDER)
web_logic.unserved = real_unserved
check("error answers: a failure while choosing the link → 500 with a fixed text, not the exception's",
      r.status_code == 500 and SECRET not in r.get_data(as_text=True)
      and "log" in (r.get_json() or {}).get("error", ""), (r.status_code, r.get_data(as_text=True)[:200]))
text = "\n".join(log.lines)
check("error answers: …both in the resolver's log, with the traceback", text.count(SECRET) >= 2 and "Traceback" in text,
      text[-400:])
logging.getLogger().removeHandler(log)

# ---------------------------------------------------------------- a records' database that fails (ADR 0051, F-031)
# web_db answers 500 when MongoDB cannot be read (above). The official code read that like a missing document: 404, the
# page "no information registered for this product", the request log's "unknown", the resolver of last resort.
PAGE_TEXTS = json.load(open(os.path.join(REPO, "web_server", "src", "page_texts.json"), encoding="utf-8"))
reads = []


def failing_read(anchor):
    reads.append(anchor)
    return {"response_status": 500, "error": "Database error: see the resolver's log"}


web_db.read_document = failing_read
r = get(G)
check("records' database down: a registered code → 503 with Retry-After, not 404", r.status_code == 503
      and r.headers.get("Retry-After") == web_logic.records_retry_after() == "5", 
      (r.status_code, dict(r.headers)))
check("…JSON: the fixed text that asks to try again, not 'No document found'", (r.get_json() or {}).get("error")
      == web_logic.RECORDS_UNAVAILABLE and "No document" not in r.get_data(as_text=True), r.get_data(as_text=True)[:200])
r = get(G + "/10/123", accept="text/html")
html = r.get_data(as_text=True)
check("…a browser: the page that asks to try again (error.other), not 'no information registered'",
      r.status_code == 503 and r.headers.get("Retry-After") == web_logic.records_retry_after()
      and PAGE_TEXTS["pt-BR"]["pages"]["error.other.title"] in html
      and PAGE_TEXTS["pt-BR"]["pages"]["error.404.title"] not in html, (r.status_code, html[:300]))
r = get(G + "?linkType=linkset", accept="application/linkset+json")
check("…a linkset asked for: 503", r.status_code == 503 and r.headers.get("Retry-After"), r.status_code)
r = client.head("/api" + G, headers={"Accept": "*/*"})
check("…HEAD: 503 with Retry-After", r.status_code == 503 and r.headers.get("Retry-After"), r.status_code)
reads.clear()
r = get(GI + "7777777")
check("…a serialised key: 503 after the first read, no search for a shorter stored prefix",
      r.status_code == 503 and len(reads) == 1, (r.status_code, reads))


def failing_after(count):
    """The database answers the first count reads (from the dictionary), then fails."""
    def read(anchor):
        if len(reads) >= count:
            return failing_read(anchor)
        reads.append(anchor)
        return read_document(anchor)
    return read


reads.clear()
web_db.read_document = failing_after(2)
r = get(GI + "7777777")
check("…the database failing during the search for a serialised key's prefix: 503, not 404 nor a shorter prefix",
      r.status_code == 503 and len(reads) == 3, (r.status_code, reads))
reads.clear()
web_db.read_document = failing_after(100)
get(GI + "7777777")
searched = len(reads)                     # the reads of the whole search: the exact key, the binary search, the scan
reads.clear()
web_db.read_document = failing_after(searched - 1)
r = get(GI + "7777777")
check("…and while reading the longest prefix found again (its last read): 503", r.status_code == 503
      and searched > 3, (r.status_code, searched))
web_db.read_document = failing_read
r = get("/_click?a=" + G + "&l=0&i=0&t=instructions", accept="text/html")
check("…an item page's button: 503 with Retry-After, not 404 'Not a link of this item'",
      r.status_code == 503 and r.headers.get("Retry-After") and "Not a link" not in r.get_data(as_text=True),
      (r.status_code, r.get_data(as_text=True)[:200]))
r = get("/01/0789835741001X")
check("…an invalid code: still 400 (the syntax is checked before the database)", r.status_code == 400, r.status_code)
web_db.read_document = read_document
r = get(G)
check("records' database back: the same code redirected again", r.status_code == 307, r.status_code)
r = get("/_click?a=" + G + "&l=0&i=0&t=instructions", accept="text/html")
check("…and the item page's button too", r.status_code == 302, r.status_code)

# ---------------------------------------------------------------- one time budget for the database (ADR 0052, F-032)
# Every database read of a request shares RESOLVER_DB_TIMEOUT_MS (db_budget.py). Without it each read waited for
# PyMongo's server selection timeout (30 s) in turn: a GET read six times while MongoDB was unreachable and answered its
# 503 after three minutes. Run here with the real PyMongo client and nothing listening on the database's address.
import db_budget  # noqa: E402
import subprocess  # noqa: E402

saved = os.environ.pop(db_budget.SETTING, None)
check("time budget: 5 s by default, and Retry-After the same", db_budget.seconds() == 5.0
      and web_logic.records_retry_after() == "5" and not db_budget.invalid(), db_budget.seconds())
budgets = {}
for value in ("2500", "500", "60000", "499", "60001", "0", "-1", "abc", "5s", "2.5", ""):
    os.environ[db_budget.SETTING] = value
    budgets[value] = (db_budget.seconds(), web_logic.records_retry_after(), db_budget.invalid())
check("…RESOLVER_DB_TIMEOUT_MS in milliseconds, Retry-After rounded up to whole seconds",
      budgets["2500"] == (2.5, "3", False) and budgets["500"] == (0.5, "1", False)
      and budgets["60000"] == (60.0, "60", False), budgets)
check("…a value outside 500 to 60000 or not a whole number: the default, and said to be invalid",
      all(budgets[v] == (5.0, "5", True) for v in ("499", "60001", "0", "-1", "abc", "5s", "2.5"))
      and budgets[""] == (5.0, "5", False), budgets)
os.environ.pop(db_budget.SETTING, None)
if saved is not None:
    os.environ[db_budget.SETTING] = saved
check("…the budget wraps the whole application, the domains' middleware included",
      isinstance(client.application.wsgi_app, db_budget.Budget)
      and type(client.application.wsgi_app.app).__name__ == "CollapsedSlashes"      # repeated slashes (F-034)
      and type(client.application.wsgi_app.app.app).__name__ == "Middleware", type(client.application.wsgi_app))

OUTAGE = r"""
import json, logging, os, sys, time
sys.path.insert(0, os.getcwd())
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
from __init__ import create_app
client = create_app().test_client()
answers = []
for accept in ("*/*", "text/html", "*/*"):
    start = time.monotonic()
    r = client.get("/api/01/09506000134376", headers={"Accept": accept})
    answers.append([r.status_code, r.headers.get("Retry-After"), r.mimetype, round(time.monotonic() - start, 2),
                    r.get_data(as_text=True)])
print(json.dumps(answers))
"""


def outage(budget_ms):
    """A GET three times with the real resolver and PyMongo, nothing listening on the database's address."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RESOLVER_DB_", "MONGO_", "DATA_ENTRY_DB_"))}
    env.update({"RESOLVER_DB_USERNAME": "resolver_web", "RESOLVER_DB_PASSWORD": "pw-of-its-own",
                "RESOLVER_DB_HOST": "127.0.0.1:9", "FQDN": "id.example.org", "RESOLVER_DB_TIMEOUT_MS": budget_ms})
    try:
        run = subprocess.run([sys.executable, "-c", OUTAGE], cwd=os.path.join(REPO, "web_server", "src"), env=env,
                             capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return None, "more than 60 s"
    try:
        return json.loads(run.stdout.strip().splitlines()[-1]), run.stderr
    except (ValueError, IndexError):
        return None, run.stderr[-500:]


answers, log_text = outage("500")
first = answers[0] if answers else [None] * 5
check("MongoDB unreachable (the real PyMongo client, a 0.5 s budget): 503 within the budget, not after each read's 30 s",
      answers is not None and first[0] == 503 and first[3] is not None and first[3] < 2.5,
      [a[:4] for a in answers] if answers else log_text)
check("…JSON: the text that asks to try again, Retry-After of the budget in whole seconds (1)",
      answers is not None and first[1] == "1" and web_logic.RECORDS_UNAVAILABLE in first[4], first)
TRY_AGAIN = {texts["pages"]["error.other.title"] for texts in PAGE_TEXTS.values()}
check("…a browser: the page that asks to try again, within the budget too", answers is not None
      and answers[1][0] == 503 and answers[1][2] == "text/html" and answers[1][1] == "1" and answers[1][3] < 2.5
      and any(title in answers[1][4] for title in TRY_AGAIN), answers and answers[1][:4])
check("…the next request: within the budget as well (the caches keep their last values)", answers is not None
      and answers[2][0] == 503 and answers[2][3] < 2.5, answers)
check("…the budget written in the resolver's log at start", "A request may spend 0.5 s reading MongoDB" in log_text,
      log_text[-300:])
answers, log_text = outage("abc")
check("…an invalid RESOLVER_DB_TIMEOUT_MS: a warning at start and the default of 5 s",
      "RESOLVER_DB_TIMEOUT_MS must be a whole number of milliseconds from 500 to 60000: 5000 is used" in log_text
      and "A request may spend 5.0 s reading MongoDB" in log_text and answers is not None
      and answers[0][0] == 503 and answers[0][1] == "5" and 4.5 < answers[0][3] < 8, (answers, log_text[-300:]))

# ---------------------------------------------------------------- the engine in the resolver's process (gs1_syntax.py)
ENGINE_DIR = os.environ.get("GS1_SYNTAX_ENGINE_DIR")
if ENGINE_DIR:
    import subprocess  # noqa: E402
    import threading  # noqa: E402
    import time  # noqa: E402
    import gs1_syntax  # noqa: E402
    check("the GS1 Barcode Syntax Engine loads in the resolver's process", gs1_syntax.available())
    DL = "https://id.gs1.org"
    PARITY = [G, G + "/10/ABC", G + "/22/V1/10/L1/21/S1", G + "/21/S1/10/L1", G + "/17/261231", G + "/99/ABC", G + "/10",
              "/01/07898357410016", G + "/10/A%2FB", G + "/10/ABC?17=261231", G + "?17=261399", G + "?3103=000500",
              "/00/095060001343520000", "/00/095060001343520001", "/414/9506000134376/254/D1", "/8006/095060001343520102/22/V1",
              "/8006/095060001343520102/21/S1", "/253/9506000134376ABC", "/01/9506000134352"]
    if ENGINE:
        differing = [(path, gs1_syntax.check(DL + path), engine_check(DL + path)) for path in PARITY
                     if gs1_syntax.check(DL + path) != engine_check(DL + path)]
        check(f"in-process answers equal Node.js's for {len(PARITY)} URIs, valid and invalid", not differing, differing)
        differing = [s for s in ("(01)07898357410015(10)ABC", "(01)07898357410016", "(01)07898357410015(17)261399",
                                     "(17)261231", "(22)V1", "(255)95060001343761234(01)09506000134352",
                                     "(91)ABC", "(400)ORD1")
                     if gs1_syntax.check(s) != engine_check(s)]
        check("…and for element strings", not differing, differing)
    check("valid and invalid URIs told apart in-process",
          gs1_syntax.check(DL + G + "/10/ABC") is True and gs1_syntax.check(DL + G + "/21/S1/10/L1") is False
          and gs1_syntax.check(DL + "/01/07898357410016") is False)

    # a resolution with the production check starts no Node.js process
    started = []
    real_popen = web_logic.subprocess.Popen
    web_logic.subprocess.Popen = lambda *a, **k: started.append(a) or real_popen(*a, **k)
    web_logic._call_gs1_toolkit = REAL_TOOLKIT
    r_ok, r_bad = get(G + "/10/ABC"), get(G + "/21/S1/10/L1")
    check("production check: a valid code resolves and an invalid one is 400, without starting Node.js",
          r_ok.status_code in (300, 307) and r_bad.status_code == 400 and not started,
          (r_ok.status_code, r_bad.status_code, started))

    # without the library the check falls back to Node.js, as the official code always did
    asked = []
    real_ask = web_logic._ask_toolkit
    web_logic._ask_toolkit = lambda op, arg: asked.append((op, arg)) or (False, "Error: refused")
    loaded = gs1_syntax._module
    gs1_syntax._module = False
    answer = REAL_TOOLKIT(DL + G + "/10/ABC")
    gs1_syntax._module = loaded
    web_logic._ask_toolkit = real_ask
    web_logic.subprocess.Popen = real_popen
    web_logic._call_gs1_toolkit = lambda s: True
    check("without the engine's library the check asks the toolkit's Node.js process and follows its answer",
          answer is False and asked == [("check", DL + G + "/10/ABC")], (answer, asked))
    run = subprocess.run([sys.executable, "-c", "import gs1_syntax; gs1_syntax.check('y'); print(gs1_syntax.available(), gs1_syntax.check('x'))"],
                         cwd=os.path.join(REPO, "web_server", "src"), capture_output=True, text=True,
                         env={**os.environ, "GS1_SYNTAX_ENGINE_DIR": "/nonexistent"})
    check("a missing library is reported once and answers None (the caller then starts Node.js)",
          run.stdout.strip() == "False None" and run.stderr.count("each check starts Node.js") == 1, (run.stdout, run.stderr[-300:]))

    # recent answers are kept; every thread has its own engine context
    before = gs1_syntax._verdict.cache_info().hits
    gs1_syntax.check(DL + G + "/10/ABC")
    check("a repeated check is answered from the cache", gs1_syntax._verdict.cache_info().hits == before + 1)
    wrong = []

    def worker(n):
        for i in range(300):
            path = f"{G}/10/T{n}-{i}" if i % 3 else f"{G}/21/S{n}-{i}/10/L"
            if gs1_syntax.check(DL + path) is not bool(i % 3):
                wrong.append(path)
    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("eight threads checking at once get every answer right", not wrong, wrong[:5])
    start = time.perf_counter()
    for i in range(2000):
        gs1_syntax._verdict.__wrapped__(f"{DL}{G}/21/SPEED{i}")
    per_check = (time.perf_counter() - start) / 2000 * 1000
    check(f"an uncached check takes well under a millisecond ({per_check:.3f} ms; Node.js: tens of ms)", per_check < 1,
          per_check)
else:
    print("SKIP the engine in the resolver's process (set GS1_SYNTAX_ENGINE_DIR, see dev-tests/README.md)")

# ---------------------------------------------------------------- the toolkit's Node.js processes (ADR 0047)
# A one-segment path that may be a compressed GS1 Digital Link is decompressed by the GS1 Digital Link Toolkit in a
# Node.js process: refused by pattern first; at most TOOLKIT_PROCESSES processes, each started once and kept
# (toolkit-server.js, §2.7); one that does not answer within TOOLKIT_TIMEOUT killed; 503 when none is free in time.
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
NODE = shutil.which("node")
TOOLKIT_SRC = os.path.join(REPO, "web_server", "src", "gs1-digitallink-toolkit")


def stop_toolkit_processes():
    """Ends the processes kept between requests (each test below starts from none)."""
    with web_logic._toolkit_idle_lock:
        kept, web_logic._toolkit_idle[:] = list(web_logic._toolkit_idle), []
    for worker in kept:
        worker.stop()


def fake_toolkit(body: str) -> str:
    """A folder whose toolkit-server.js is this script."""
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "toolkit-server.js"), "w") as fh:
        fh.write(body)
    return folder


if NODE:
    real_popen = web_logic.subprocess.Popen
    started = []

    def counting_popen(args, **kwargs):
        process = real_popen(args, **kwargs)
        started.append((args, process))
        return process
    web_logic.subprocess.Popen = counting_popen
    web_logic.NODE_PATH = NODE
    web_logic.TOOLKIT_DIR = TOOLKIT_SRC
    stop_toolkit_processes()
    getattr(web_logic._uncompressed, "cache_clear", lambda: None)()
    requests_sent = []
    real_ask_process = web_logic._ToolkitProcess.ask

    def counting_ask(self, request, timeout):
        requests_sent.append(request)
        return real_ask_process(self, request, timeout)
    web_logic._ToolkitProcess.ask = counting_ask

    for segment in ("wp-login.php", "a%20b", "config.bak", "abc", "A" * 1025, "x~y", "a(b)"):
        r = get("/" + segment)
        check(f"one-segment path that cannot be a compressed GS1 Digital Link ({segment[:20]}): 400, no Node.js process",
              r.status_code == 400 and not started and not requests_sent, (r.status_code, len(started)))
    expected = location_of("/01/09506000134352")
    check("a compressed GS1 Digital Link (/ARFKk4XBoA) is decompressed by the toolkit and resolves as /01/09506000134352",
          location_of("/ARFKk4XBoA") == expected and expected[0] == 307 and len(started) == 1
          and started[0][0][1].endswith("toolkit-server.js") and len(started[0][0]) == 2
          and requests_sent == [{"op": "uncompress", "arg": "ARFKk4XBoA"}],
          (location_of("/ARFKk4XBoA"), [a for a, _ in started], requests_sent))
    location_of("/ARFKk4XBoA")
    check("…the same code again is not asked again (recent answers kept)", len(requests_sent) == 1, len(requests_sent))
    r = get("/ABCDabcd0123-_")
    check("a base64url segment that does not decompress: 400, its answer kept too",
          r.status_code == 400 and len(requests_sent) == 2 and get("/ABCDabcd0123-_").status_code == 400
          and len(requests_sent) == 2, (r.status_code, len(requests_sent)))
    check("…and the toolkit's own error text is not sent to the client",
          (r.get_json(force=True) or {}).get("error") == "Not a GS1 Digital Link", r.get_data(as_text=True)[:200])
    check("…answered by the same process, kept between requests (no Node.js start-up per request)",
          len(started) == 1 and started[0][1].poll() is None, (len(started), started[0][1].poll()))
    began = time.monotonic()
    for i in range(100):
        web_logic.uncompress_gs1_digital_link(f"SPEEDab{i:05d}")
    per_request = (time.monotonic() - began) / 100 * 1000
    check(f"a hundred codes not seen before: one process, a few milliseconds each ({per_request:.1f} ms; a Node.js "
          "start-up per request took tens)", len(started) == 1 and per_request < 15, (len(started), per_request))
    compressed = web_logic.compress_gs1_digital_link("/01/09506000134352")
    check("?compress=true is asked of the same process (/01/09506000134352 → /ARFKk4XBoA)",
          compressed.get("COMPRESSED") == "/ARFKk4XBoA" and len(started) == 1, (compressed, len(started)))

    # a process that ends when its input closes (the server process that started it has gone)
    worker = web_logic._toolkit_idle[0]
    worker.process.stdin.close()
    try:
        worker.process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    check("a toolkit process ends by itself when its input closes", worker.process.poll() == 0, worker.process.poll())
    r = get("/ENDEDab0123")
    check("…and the next request, finding it ended, is answered by a new process",
          r.status_code == 400 and len(started) == 2 and started[1][1].poll() is None, (r.status_code, len(started)))
    stop_toolkit_processes()

    # a process that does not answer: killed, 503 with Retry-After, the slot given back, the next request a new process
    web_logic.TOOLKIT_DIR = fake_toolkit("process.stdin.on('data', () => {}); setTimeout(() => {}, 30000);\n")
    saved_timeout, web_logic.TOOLKIT_TIMEOUT = web_logic.TOOLKIT_TIMEOUT, 0.5
    count = len(started)
    began = time.monotonic()
    r = get("/SLOWabcd0123")
    took = time.monotonic() - began
    check(f"a toolkit process with no answer after TOOLKIT_TIMEOUT: 503 with Retry-After within the limit ({took:.1f} s)",
          r.status_code == 503 and r.headers.get("Retry-After") == "1" and took < 3
          and (r.get_json(force=True) or {}).get("response_status") == 503, (r.status_code, dict(r.headers), took))
    check("…and that process was killed, not kept", started[-1][1].poll() is not None and not web_logic._toolkit_idle,
          started[-1][1].poll())
    r = client.get("/api/SLOWabcd0124", headers={"Accept": "text/html"})
    check("…as an HTML page for a browser (try again in a moment)", r.status_code == 503 and r.mimetype == "text/html"
          and r.headers.get("Retry-After") == "1", (r.status_code, r.mimetype))
    r = get("/SLOWabcd0123")
    check("…a timeout is not kept as the code's answer (the toolkit is asked again, by a new process)",
          r.status_code == 503 and len(started) == count + 3, len(started) - count)
    check("…and every slot is given back", web_logic._toolkit_slots._value == web_logic.TOOLKIT_PROCESSES,
          web_logic._toolkit_slots._value)
    web_logic.TOOLKIT_TIMEOUT = saved_timeout

    # a process that answers something else than a line of JSON: killed, 503
    web_logic.TOOLKIT_DIR = fake_toolkit("process.stdin.on('data', () => process.stdout.write('hello\\n'));\n")
    r = get("/JUNKabcd0123")
    check("a toolkit process answering something that is not JSON: 503, the process killed",
          r.status_code == 503 and started[-1][1].poll() is not None and not web_logic._toolkit_idle,
          (r.status_code, started[-1][1].poll()))

    # every process busy: the request waits TOOLKIT_WAIT for one, then 503 without starting another
    web_logic.TOOLKIT_DIR = TOOLKIT_SRC
    saved_wait, web_logic.TOOLKIT_WAIT = web_logic.TOOLKIT_WAIT, 0.2
    for _ in range(web_logic.TOOLKIT_PROCESSES):
        web_logic._toolkit_slots.acquire()
    count = len(started)
    r = get("/BUSYabcd0123")
    check(f"{web_logic.TOOLKIT_PROCESSES} toolkit processes busy: 503 with Retry-After, no other process",
          r.status_code == 503 and r.headers.get("Retry-After") == "1" and len(started) == count, (r.status_code, len(started)))
    for _ in range(web_logic.TOOLKIT_PROCESSES):
        web_logic._toolkit_slots.release()
    web_logic.TOOLKIT_WAIT = saved_wait

    # many requests at once: never more than TOOLKIT_PROCESSES processes, each kept for the next requests
    stop_toolkit_processes()
    count = len(started)
    answers = []

    def many(i):
        answers.append(web_logic.uncompress_gs1_digital_link(f"MANYabcd{i:04d}").get("SUCCESS"))
    threads = [threading.Thread(target=many, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(f"sixteen requests at once: at most {web_logic.TOOLKIT_PROCESSES} toolkit processes started, every request "
          f"answered ({len(started) - count})", 0 < len(started) - count <= web_logic.TOOLKIT_PROCESSES
          and len(answers) == 16, (len(started) - count, answers))
    check("…and kept for the next requests", len(web_logic._toolkit_idle) == len(started) - count
          and all(p.poll() is None for _, p in started[count:]), len(web_logic._toolkit_idle))

    # a process is replaced after TOOLKIT_REQUESTS requests
    stop_toolkit_processes()
    saved_requests, web_logic.TOOLKIT_REQUESTS = web_logic.TOOLKIT_REQUESTS, 3
    count = len(started)
    for i in range(4):
        web_logic.uncompress_gs1_digital_link(f"RECYab{i:04d}")
    check("a process that has answered TOOLKIT_REQUESTS requests is replaced by a new one",
          len(started) == count + 2 and started[count][1].poll() is not None and started[count + 1][1].poll() is None,
          (len(started) - count, [p.poll() for _, p in started[count:]]))
    web_logic.TOOLKIT_REQUESTS = saved_requests
    stop_toolkit_processes()
    web_logic._ToolkitProcess.ask = real_ask_process

    # the syntax check's fallback (the engine's library missing) answers 503 when the toolkit is busy, not 400
    import gs1_syntax  # noqa: E402
    web_logic.subprocess.Popen = real_popen
    web_logic._call_gs1_toolkit, saved_check = REAL_TOOLKIT, gs1_syntax.check
    gs1_syntax.check = lambda s: None
    web_logic.TOOLKIT_WAIT = 0.05
    for _ in range(web_logic.TOOLKIT_PROCESSES):
        web_logic._toolkit_slots.acquire()
    r = get(G + "/10/ABC")
    e = get(EPCB_EH)
    c = get(G + "?compress=true").get_json(force=True) or {}
    for _ in range(web_logic.TOOLKIT_PROCESSES):
        web_logic._toolkit_slots.release()
    gs1_syntax.check, web_logic._call_gs1_toolkit, web_logic.TOOLKIT_WAIT = saved_check, (lambda s: True), saved_wait
    check("without the engine's library, a busy toolkit makes a resolution 503 (not 400: the code may be valid)",
          r.status_code == 503 and r.headers.get("Retry-After") == "1", r.status_code)
    check("…an EPC binary string too", e.status_code == 503 and e.headers.get("Retry-After") == "1", e.status_code)
    check("…and a compression asked for answers 503 in its body", c.get("response_status") == 503, c)
    web_logic.subprocess.Popen = real_popen
    check("every toolkit process started here has ended", all(p.poll() is not None for _, p in started),
          [p.poll() for _, p in started])
else:
    print("SKIP the toolkit's Node.js processes (node not found)")

# The toolkit's limits as settings (ADR 0047 §2.8, residual (2) of U-002): read when the server process starts,
# a value outside its range keeps the default and create_app() warns; the limits are said in the log.
TOOLKIT_START = r"""
import json, logging, os, sys
sys.path.insert(0, os.getcwd())
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
from __init__ import create_app
create_app()
import web_logic
print(json.dumps([web_logic.TOOLKIT_PROCESSES, web_logic.TOOLKIT_WAIT, web_logic.TOOLKIT_TIMEOUT,
                  sorted(web_logic.TOOLKIT_INVALID)]))
"""


def toolkit_start(**settings):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RESOLVER_DB_", "MONGO_", "DATA_ENTRY_DB_",
                                                                    "RESOLVER_TOOLKIT_"))}
    env.update({"RESOLVER_DB_USERNAME": "resolver_web", "RESOLVER_DB_PASSWORD": "pw-of-its-own",
                "RESOLVER_DB_HOST": "127.0.0.1:9", "FQDN": "id.example.org", **settings})
    run = subprocess.run([sys.executable, "-c", TOOLKIT_START], cwd=os.path.join(REPO, "web_server", "src"), env=env,
                         capture_output=True, text=True, timeout=60)
    try:
        return json.loads(run.stdout.strip().splitlines()[-1]), run.stderr
    except (ValueError, IndexError):
        return None, run.stderr[-500:]


found, log_text = toolkit_start(RESOLVER_TOOLKIT_PROCESSES=" ")
check("the toolkit's limits by default (a setting left blank too): 2 processes, a turn waited for up to 1 s, an "
      "answer for up to 3 s, said in the log", found == [2, 1.0, 3.0, []] and "at most 2 Node.js processes in each server process, a turn waited "
      "for up to 1.00 s, an answer for up to 3.0 s" in log_text and "RESOLVER_TOOLKIT" not in log_text,
      (found, log_text[-400:]))
found, log_text = toolkit_start(RESOLVER_TOOLKIT_PROCESSES="4", RESOLVER_TOOLKIT_WAIT_MS=" 250 ",
                                RESOLVER_TOOLKIT_TIMEOUT_MS="30000")
check("…RESOLVER_TOOLKIT_PROCESSES, RESOLVER_TOOLKIT_WAIT_MS and RESOLVER_TOOLKIT_TIMEOUT_MS set them (milliseconds)",
      found == [4, 0.25, 30.0, []] and "at most 4 Node.js processes" in log_text, (found, log_text[-300:]))
found, log_text = toolkit_start(RESOLVER_TOOLKIT_PROCESSES="0", RESOLVER_TOOLKIT_WAIT_MS="1s",
                                RESOLVER_TOOLKIT_TIMEOUT_MS="30001")
check("…a value outside its range or not a whole number keeps the default, with a warning naming the setting and "
      "its range", found == [2, 1.0, 3.0, ["RESOLVER_TOOLKIT_PROCESSES", "RESOLVER_TOOLKIT_TIMEOUT_MS",
                                         "RESOLVER_TOOLKIT_WAIT_MS"]]
      and "RESOLVER_TOOLKIT_PROCESSES must be a whole number from 1 to 16: 2 is used." in log_text
      and "RESOLVER_TOOLKIT_WAIT_MS must be a whole number from 50 to 10000: 1000 is used." in log_text
      and "RESOLVER_TOOLKIT_TIMEOUT_MS must be a whole number from 500 to 30000: 3000 is used." in log_text,
      (found, log_text[-600:]))
example = open(os.path.join(REPO, ".env.example"), encoding="utf-8").read()
check("…each documented in .env.example with its default",
      all(f"# {name}={default}" in example for name, (default, _, _) in web_logic.TOOLKIT_SETTINGS.items()))

# ---------------------------------------------------------------- request bodies (F-023's residual 2, ADR 0067)
# The resolver's web server answers GET (and HEAD) only: a write method with any body, on every route of its table, is
# refused 405 by the framework before any handler, and a GET's body is never read.
client = create_app().test_client()
ROUTE_PATHS = ["/api/01/09506000134352", "/api/01/09506000134352/10/ABC", "/api/.well-known/gs1resolver",
               "/api/heartbeat", "/api/robots.txt", "/api/favicon.ico", "/api/_click?a=x", "/api/_brand/950600",
               "/api/SLOWabcd0124"]
BODIES = [b"[", b"null", b'{"links": [1]}', b"{" * 3000 + b"}" * 3000, b"\xff\xfe", b'"x"']
writes = [(method, path, getattr(client, method)(path, data=body, headers={"Content-Type": "application/json"}).status_code)
          for path in ROUTE_PATHS for method in ("post", "put", "patch", "delete") for body in BODIES[:3]]
check(f"bodies: a write method on the resolver's routes answers 405, never 500 ({len(writes)} requests)",
      all(status == 405 for _, _, status in writes), [w for w in writes if w[2] != 405][:5])
check("…every route of the web server's table answers GET only (no handler reads a body)",
      all(set(rule.methods) <= {"GET", "HEAD", "OPTIONS"} for rule in client.application.url_map.iter_rules()
          if rule.endpoint != "static"), sorted(r.rule for r in client.application.url_map.iter_rules()
                                                  if not set(r.methods) <= {"GET", "HEAD", "OPTIONS"}))
plain = client.get("/api/.well-known/gs1resolver")
with_bodies = [client.open("/api/.well-known/gs1resolver", method="GET", data=body,
                           headers={"Content-Type": "application/json"}) for body in BODIES]
check("…a GET with a malformed body is answered as without one",
      all(r.status_code == plain.status_code and r.get_data() == plain.get_data() for r in with_bodies),
      [r.status_code for r in with_bodies])

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
