"""
Development test: malformed request bodies sent to the data entry API (finding F-023's residual 2,
Documentation/adr/0067-data-entry-request-bodies.md; the portal's own sweep is dev-tests/portal/test_malformed.py).

Builds the real data entry application with the database layer replaced by an in-memory store and checks, through
Flask's test client:
  * every write route (POST /new and /validate with one entry, a list and a v2 entry; PUT and both DELETEs, on a key
    and with qualifiers in the path) answers a body that is not JSON, is nested past the parser, or is not one object
    where an object is needed with 400, never 500;
  * each field of bodies.py of another kind is answered 400 naming its place (links[0].hreflang …), nothing stored;
  * a valid body for each route, with every place replaced in turn by values of every kind, is never answered 500,
    and every refusal carries an error text;
  * a link type without its prefix, a v2 qualifier path of odd segments, a removal's own refusals left to their route;
  * valid bodies still pass, and a Resolver CE v2 entry with two languages for one link is accepted (the official
    converter read the other format's field and refused it).

  pip install -r data_entry_server/src/requirements.txt
  python dev-tests/resolver/test_data_entry_bodies.py
"""
import copy
import logging
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("RESOLVER_REPO", os.path.join(HERE, "..", ".."))
TOKEN = "test-token"
os.environ.update(SESSION_TOKEN=TOKEN, MONGO_URI="mongodb://unused")

fake_mongo = types.ModuleType("mongo_db_init")
fake_mongo.mongo = None
fake_mongo.init_mongo = lambda app: None
sys.modules["mongo_db_init"] = fake_mongo

STORE = {}
db = types.ModuleType("data_entry_db")
db.read_index = lambda: {"response_status": 200, "data": list(STORE)}
db.read_all_documents = lambda: {"response_status": 200, "data": copy.deepcopy(list(STORE.values()))}
db.read_document = lambda doc_id: ({"response_status": 200, "data": copy.deepcopy(STORE[doc_id])} if doc_id in STORE
                                   else {"response_status": 404, "error": "not found"})
db.create_document = lambda doc: ({"response_status": 409, "error": "exists"} if doc["_id"] in STORE else
                                  (STORE.__setitem__(doc["_id"], copy.deepcopy(doc)), {"response_status": 201})[1])


def stored_write(doc, expected):
    if STORE.get(doc["_id"]) != expected:
        return {"response_status": 409, "error": "changed"}
    if doc["data"]:
        STORE[doc["_id"]] = copy.deepcopy(doc)
    else:
        STORE.pop(doc["_id"])
    return {"response_status": 200}


db.write_document_if_unchanged = stored_write
db.delete_document = lambda doc_id: (STORE.pop(doc_id, None), {"response_status": 200})[1]
sys.modules["data_entry_db"] = db

sys.path.insert(0, os.path.join(REPO, "data_entry_server", "src"))
from __init__ import create_app  # noqa: E402  (the data entry package's own factory)
import bodies  # noqa: E402
import data_entry_logic  # noqa: E402

data_entry_logic.data_entry_db = db
logging.disable(logging.CRITICAL)            # the sweep's refusals and failures are not this program's output
client = create_app().test_client()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


KEY = "/01/09506000134352"
PIP = [{"linktype": "gs1:pip", "href": "https://example.com/p", "title": "Product", "hreflang": ["en"]}]
EPIL = {"linktype": "gs1:epil", "href": "https://example.com/l", "title": "Leaflet", "hreflang": ["en"]}
ENTRY = {"anchor": KEY, "itemDescription": "x", "defaultLinktype": "gs1:pip", "links": PIP + [EPIL],
         "qualifiers": [], "informativeQualifiers": []}
V2 = {"identificationKeyType": "01", "identificationKey": "09506000134352", "itemDescription": "x",
      "qualifierPath": "/", "active": True,
      "responses": [{"linkType": "gs1:pip", "ianaLanguage": "en", "context": "xx", "mimeType": "text/html",
                     "linkTitle": "Product", "targetUrl": "https://example.com/p", "defaultLinkType": True,
                     "defaultIanaLanguage": True, "defaultContext": True, "defaultMimeType": True, "fwqs": True,
                     "active": True}]}
PUT_BODY = {"itemDescription": "x", "defaultLinktype": "gs1:pip", "links": PIP, "qualifiers": [],
            "removeLinks": [{"linktype": "gs1:epil", "hreflang": ["en"]}]}
DELETE_LINKS = {"links": [{"linktype": "gs1:epil", "hreflang": ["en"]}], "qualifiers": []}
DELETE_RECORD = {"removeRecord": True, "qualifiers": []}
ROUTES = [("post", "/api/new", ENTRY), ("post", "/api/new", [ENTRY]), ("post", "/api/new", V2),
          ("post", "/api/validate", ENTRY), ("post", "/api/validate", [ENTRY]),
          ("put", "/api" + KEY, PUT_BODY), ("delete", "/api" + KEY, DELETE_LINKS),
          ("delete", "/api" + KEY, DELETE_RECORD)]
VALUES = [None, True, 0, -1, 1.5, 10 ** 30, "", "x", "A" * 5000, [], [1], ["x"], [None], [[]], [{}], {}, {"a": 1},
          {"anchor": None}]


def seed():
    STORE.clear()
    client.post("/api/new", json=ENTRY, headers=AUTH)


def send(method, path, body=None, raw=None):
    if raw is not None:
        return getattr(client, method)(path, data=raw, headers={**AUTH, "Content-Type": "application/json"})
    return getattr(client, method)(path, json=body, headers=AUTH)


def places(value, path=()):
    """Every place of a body: the body itself, each field and each item of a list, at every depth."""
    yield path
    if isinstance(value, dict):
        for key, item in value.items():
            yield from places(item, path + (key,))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from places(item, path + (i,))


def replaced(value, path, new):
    if not path:
        return new
    out = copy.deepcopy(value)
    here = out
    for part in path[:-1]:
        here = here[part]
    here[path[-1]] = new
    return out


# ---- Valid bodies still pass ----
seed()
check("valid: POST /new of one entry stores it", send("post", "/api/new", ENTRY).status_code in (200, 201)
      and "01_09506000134352" in STORE)
answers = {}
for method, path, body in ROUTES:
    seed()
    answers[(method, path, str(body)[:30])] = send(method, path, body).status_code
check("valid: every route's own body is accepted (2xx)", all(200 <= s < 300 for s in answers.values()), answers)

# ---- Bodies that are not one JSON value the route can take ----
RAW = ["[", "{", "null", "1", '"x"', "true", "{" * 3000 + "}" * 3000, "\xff\xfe"]
raw_answers = []
for method, path, body in ROUTES:
    # (a DELETE without a body removes the whole key, as the official API does)
    for raw in RAW + (["[1]", "[]"] if method != "post" else []) + ([""] if method != "delete" else []):
        seed()
        raw_answers.append((method, path, raw[:8], send(method, path, raw=raw).status_code))
check(f"not JSON, nested past the parser, or not an object where one is needed: 400 on every route "
      f"({len(raw_answers)} requests)", all(a[3] == 400 for a in raw_answers), [a for a in raw_answers if a[3] != 400])
seed()
r = send("post", "/api/new", [1, ENTRY])
check("…an entry of a list that is not an object: 400 naming it, nothing stored",
      r.status_code == 400 and r.get_json()["error"] == "[0] must be an object", r.get_json())

# ---- Each field of another kind: 400 naming its place ----
NAMED = [
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "hreflang"), "en"), "links[0].hreflang must be a list of texts"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "linktype"), "pip"),
     "links[0].linktype must be a link type with its prefix, such as gs1:pip"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "linktype"), None), "links[0].linktype must be a text"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "linktype"), "gs1:pip\x00"),       # a NUL answered 500 (F-042)
     "links[0].linktype must be a link type of printable ASCII characters without spaces, such as gs1:pip"),
    ("post", "/api/new", replaced(V2, ("responses", 0, "linkType"), "gs1:p ip"),
     "responses[0].linkType must be a link type of printable ASCII characters without spaces, such as gs1:pip"),
    ("put", "/api" + KEY, replaced(PUT_BODY, ("removeLinks", 0, "linktype"), "gs1:\u00e9pil"),
     "removeLinks[0].linktype must be a link type of printable ASCII characters without spaces, such as gs1:pip"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "title"), 3), "links[0].title must be a text"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "context"), [1]), "links[0].context must be a list of texts"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0, "fwqs"), "no"), "links[0].fwqs must be true or false"),
    ("post", "/api/new", replaced(ENTRY, ("links",), {"a": 1}), "links must be a list"),
    ("post", "/api/new", replaced(ENTRY, ("links", 0), "x"), "links[0] must be an object"),
    ("post", "/api/new", replaced(ENTRY, ("qualifiers",), [{"10": 5}]), "qualifiers[0].10 must be a text"),
    ("post", "/api/new", replaced(ENTRY, ("informativeQualifiers",), "x"), "informativeQualifiers must be a list"),
    ("post", "/api/new", replaced(ENTRY, ("anchor",), 1), "anchor must be a text"),
    ("post", "/api/new", {k: v for k, v in ENTRY.items() if k != "defaultLinktype"}, "defaultLinktype is required"),
    ("post", "/api/new", {k: v for k, v in ENTRY.items() if k != "links"}, "links is required"),
    ("post", "/api/new", [ENTRY, replaced(ENTRY, ("itemDescription",), [])], "[1].itemDescription must be a text"),
    ("post", "/api/new", replaced(V2, ("responses", 0, "ianaLanguage"), ["en"]),
     "responses[0].ianaLanguage must be a text"),
    ("post", "/api/new", replaced(V2, ("responses", 0, "linkType"), "pip"),
     "responses[0].linkType must be a link type with its prefix, such as gs1:pip"),
    ("post", "/api/new", replaced(V2, ("qualifierPath",), "/10"), "qualifierPath must be '/' or '/AI/value' pairs"),
    ("post", "/api/new", replaced(V2, ("responses",), None), "responses must be a list"),
    ("post", "/api/validate", replaced(ENTRY, ("links", 0, "hreflang"), [1]), "links[0].hreflang must be a list of texts"),
    ("put", "/api" + KEY, replaced(PUT_BODY, ("links", 0, "hreflang"), None), "links[0].hreflang must be a list of texts"),
    ("put", "/api" + KEY, replaced(PUT_BODY, ("links", 0), None), "links[0] must be an object"),
    ("put", "/api" + KEY, replaced(PUT_BODY, ("qualifiers",), None), "qualifiers must be a list"),
    ("put", "/api" + KEY, replaced(PUT_BODY, ("removeLinks", 0, "linktype"), "epil"),
     "removeLinks[0].linktype must be a link type with its prefix, such as gs1:pip"),
    ("delete", "/api" + KEY, replaced(DELETE_LINKS, ("qualifiers",), None), "qualifiers must be a list"),
    ("delete", "/api" + KEY, replaced(DELETE_LINKS, ("links", 0, "hreflang"), 1), "links[0].hreflang must be a list of texts"),
]
named_answers = []
for method, path, body, expected in NAMED:
    seed()
    before = copy.deepcopy(STORE)
    r = send(method, path, body)
    named_answers.append((r.status_code, (r.get_json() or {}).get("error"), STORE == before, expected))
check(f"a field of another kind: 400 naming its place, nothing changed ({len(NAMED)} cases)",
      all(a[:3] == (400, a[3], True) for a in named_answers), [a for a in named_answers if a[:3] != (400, a[3], True)])
seed()
r = send("delete", "/api" + KEY, {"removeRecord": "yes", "qualifiers": [{"10": 2}]})
check("…a record's removal keeps its own refusal (ADR 0023)", r.status_code == 400
      and "removeRecord" in r.get_json()["error"], r.get_json())
seed()
r = send("post", "/api/new", replaced(ENTRY, ("links", 0, "href"), 7))
check("…a target that is not a text keeps the target rule's answer, naming the link (ADR 0048)", r.status_code == 400
      and r.get_json()["error"].startswith("link 1"), r.get_json())
check("…fields the API does not read are still ignored", bodies.problem({**ENTRY, "comment": [1, {}]}, "entries") is None)

# ---- The sweep: every place of every route's body, every kind of value ----
swept, broken, mute = 0, [], []
for method, path, body in ROUTES:
    for place in list(places(body)):
        for value in VALUES:
            seed()
            r = send(method, path, replaced(body, place, value))
            swept += 1
            if r.status_code >= 500:
                broken.append((method, path, place, repr(value)[:30], r.status_code))
            elif r.status_code >= 400 and not r.get_data(as_text=True).strip():
                mute.append((method, path, place, repr(value)[:30], r.status_code))
check(f"sweep: {swept} bodies (every place of every route's body replaced by {len(VALUES)} values) never answered 500",
      not broken and swept > 1500, broken[:10])
check("…every refusal says why", not mute, mute[:10])

# ---- A Resolver CE v2 entry with two languages for one link (the official converter read 'language') ----
STORE.clear()
two = copy.deepcopy(V2)
second = {k: v for k, v in two["responses"][0].items() if k != "defaultLinkType"}
second["ianaLanguage"] = "pt"
two["responses"].append(second)
r = send("post", "/api/new", two)
read = client.get("/api" + KEY, headers=AUTH).get_json() or {}
langs = [link.get("hreflang") for record in read.get("data") or [] for link in record.get("links") or []]
check("a Resolver CE v2 entry with two languages for one link: stored as one link with both", r.status_code in (200, 201)
      and langs == [["en", "pt"]], (r.status_code, r.get_json(), langs))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
