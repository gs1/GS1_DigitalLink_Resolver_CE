"""
Development test for the data entry API (no Docker, no MongoDB): token protection and registration rules.

Builds the real data entry application with the database layer replaced by an in-memory stub and
checks, through Flask's test client:
  * every data entry operation except /heartbeat refuses requests without a token (401) or with a
    wrong token (403), including /index and /summary;
  * the Swagger description declares the BearerAuth scheme on every protected operation, so the
    "Authorize" button of /api/docs sends the token with them;
  * the registration rules of GS1-Conformant Resolver 1.2.1, section 2.5.9 (qualifiers allowed for each
    key, AI 235 alone, no AI 22 or AI 10 with AI 21) on POST /new and PUT, and the informative qualifiers
    of a serial-number record: stored, returned, listed in /summary, changed and cleared by PUT;
  * POST /new on a record that exists merges its links as PUT does, and a list writes every record of a key (a
    record sent twice merged); PUT and a DELETE of links with qualifiers no record of the key has answer 404 and
    change nothing;
  * a DELETE with {"removeRecord": true, "qualifiers": [...]} removes one record and keeps the key's others in one
    conditional write of the document (ADR 0023), read again when another writer changed it; the database layer's
    conditional write on mongomock;
  * the browser's rules (ADR 0038): the Swagger UI's policy (this origin only, never framed) and the policy of every
    other answer (nothing at all); the Swagger UI opened in Chromium starts and the policy refuses nothing;
  * a body that is not JSON (or, for PUT and DELETE, not an object) and a record without a link of its default link
    type answer 400 and change nothing;
  * a record's revision (ADR 0058): the same function in the data entry API and the portal; If-Match and
    If-None-Match on PUT, POST /new and both DELETEs (412 with nothing written, the new revision answered), checked
    inside the conditional write (another writer between the read and the write: refused);
  * a PUT's removeLinks (ADR 0059): the links named removed in the same write as the links sent, removedLinks
    answered, a malformed list, a link both sent and named or a record left without links refused with 400.

  pip install -r data_entry_server/src/requirements.txt
  python dev-tests/resolver/test_data_entry_api.py
"""
import glob
import json
import re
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

db = types.ModuleType("data_entry_db")
db.read_index = lambda: {"response_status": 200, "data": ["01_09506000134352"]}
db.read_all_documents = lambda: {"response_status": 200, "data": []}
db.read_document = lambda document_id: {"response_status": 404, "error": "not found"}
sys.modules["data_entry_db"] = db

sys.path.insert(0, os.path.join(REPO, "data_entry_server", "src"))
from __init__ import create_app  # noqa: E402  (the data entry package's own factory)

client = create_app().test_client()
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


PROTECTED = [("get", "/api/index"), ("get", "/api/summary"), ("get", "/api/01/09506000134352"),
             ("get", "/api/01/09506000134352/10/ABC"), ("put", "/api/01/09506000134352"),
             ("delete", "/api/01/09506000134352"), ("post", "/api/new")]

for method, path in PROTECTED:
    r = getattr(client, method)(path, json={})
    check(f"{method.upper()} {path} without token → 401", r.status_code == 401, r.status_code)
    r = getattr(client, method)(path, json={}, headers={"Authorization": "Bearer wrong"})
    check(f"{method.upper()} {path} with a wrong token → 403", r.status_code == 403, r.status_code)

r = client.get("/api/index", headers={"Authorization": f"Bearer {TOKEN}"})
check("GET /api/index with the token → 200 and the list", r.status_code == 200
      and r.get_json().get("data") == ["/01/09506000134352"], r.get_data(as_text=True))
r = client.get("/api/summary", headers={"Authorization": f"Bearer {TOKEN}"})
check("GET /api/summary with the token → 200", r.status_code == 200, r.status_code)
r = client.get("/api/heartbeat")
check("GET /api/heartbeat stays public", r.status_code == 200, r.status_code)

spec = client.get("/api/swagger.json").get_json()
paths = spec.get("paths", {})
check("Swagger: BearerAuth scheme defined", "BearerAuth" in (spec.get("securityDefinitions") or {}))
for method, path in PROTECTED:
    swagger_path = path.replace("/api", "", 1)
    swagger_path = swagger_path.replace("/01/09506000134352/10/ABC", "/{anchor_ai_code}/{anchor_ai}/{extra_segments}")
    swagger_path = swagger_path.replace("/01/09506000134352", "/{anchor_ai_code}/{anchor_ai}")
    operation = (paths.get(swagger_path) or {}).get(method) or {}
    check(f"Swagger: {method.upper()} {swagger_path} declares BearerAuth",
          {"BearerAuth": []} in (operation.get("security") or []), operation.get("security"))


# ---------------------------------------------------------------- registration rules and informative qualifiers
import copy  # noqa: E402
import data_entry_logic  # noqa: E402

STORE = {}
db.read_document = lambda document_id: ({"response_status": 200, "data": copy.deepcopy(STORE[document_id])}
                                        if document_id in STORE else {"response_status": 404, "error": "not found"})
db.create_document = lambda doc: ({"response_status": 409, "error": "exists"} if doc["_id"] in STORE else
                                  (STORE.__setitem__(doc["_id"], copy.deepcopy(doc)), {"response_status": 201})[1])


def stored_write(doc, expected):
    """data_entry_db.write_document_if_unchanged() on STORE: written only while the stored document is the one read."""
    if STORE.get(doc["_id"]) != expected:
        return {"response_status": 409, "error": "changed"}
    if doc["data"]:
        STORE[doc["_id"]] = copy.deepcopy(doc)
    else:
        STORE.pop(doc["_id"])
    return {"response_status": 200}


db.write_document_if_unchanged = stored_write
db.read_all_documents = lambda: {"response_status": 200, "data": copy.deepcopy(list(STORE.values()))}
data_entry_logic.data_entry_db = db
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PIP = [{"linktype": "gs1:pip", "href": "https://example.com/p", "title": "Product", "hreflang": ["en"]}]


def post(doc):
    return client.post("/api/new", json=doc, headers=AUTH)


def entry(anchor="/01/09506000134352", **extra):
    return {"anchor": anchor, "itemDescription": "x", "defaultLinktype": "gs1:pip", "links": PIP, **extra}


REFUSED = [
    ("GTIN with batch and serial (rule 2)", entry(qualifiers=[{"10": "B1"}, {"21": "S1"}])),
    ("GTIN with variant and serial (rule 2)", entry(qualifiers=[{"22": "V1"}, {"21": "S1"}])),
    ("ITIP with batch and serial (rule 2)", entry("/8006/095060001343520102", qualifiers=[{"10": "B1"}, {"21": "S1"}])),
    ("TPX with a batch (rule 1)", entry(qualifiers=[{"235": "T1"}, {"10": "B1"}])),
    ("a qualifier the key does not take", entry(qualifiers=[{"17": "261231"}])),
    ("a qualifier on SSCC", entry("/00/095060001343520000", qualifiers=[{"21": "S1"}])),
    ("AI 415 without AI 8020", entry("/415/9506000134376")),
    ("the same AI twice", entry(qualifiers=[{"10": "B1"}, {"10": "B2"}])),
    ("informative qualifiers without a serial", entry(qualifiers=[{"10": "B1"}], informativeQualifiers=[{"22": "V1"}])),
    ("informative serial", entry(qualifiers=[{"21": "S1"}], informativeQualifiers=[{"21": "S2"}])),
    ("informative qualifiers on a GLN", entry("/414/9506000134376", qualifiers=[{"254": "D1"}], informativeQualifiers=[{"10": "B1"}])),
    ("qualifiers that are not one-entry objects", entry(qualifiers=[{"10": "B1", "21": "S1"}])),
]
for name, doc in REFUSED:
    r = post(doc)
    check(f"POST /new refuses {name} → 400", r.status_code == 400 and r.get_json().get("error"), r.get_data(as_text=True))
r = post([entry(qualifiers=[{"10": "B1"}]), entry(qualifiers=[{"10": "B1"}, {"21": "S1"}])])
check("POST /new with a list refuses the whole list when one item breaks a rule, naming it",
      r.status_code == 400 and "Item 2" in r.get_json().get("error", "") and not STORE, r.get_data(as_text=True))

ACCEPTED = [
    ("GTIN", entry()), ("GTIN with variant and batch", entry(qualifiers=[{"22": "V1"}, {"10": "B1"}])),
    ("GTIN with a template batch", entry(qualifiers=[{"10": "{lotnumber}"}])),
    ("GTIN with TPX", entry(qualifiers=[{"235": "T1"}])),
    ("AI 415 with AI 8020", entry("/415/9506000134376", qualifiers=[{"8020": "R1"}])),
    ("GLN with extension", entry("/414/9506000134376", qualifiers=[{"254": "D1"}])),
    ("serial with informative variant and batch",
     entry(qualifiers=[{"21": "S1"}], informativeQualifiers=[{"22": "V1"}, {"10": "B1"}])),
]
for name, doc in ACCEPTED:
    r = post(doc)
    check(f"POST /new accepts {name}", r.status_code in (200, 201), r.get_data(as_text=True))

r = client.get("/api/01/09506000134352", headers=AUTH)
serial = [e for e in r.get_json().get("data", []) if e.get("qualifiers") == [{"21": "S1"}]]
check("GET returns the informative qualifiers of the serial record",
      serial and serial[0].get("informativeQualifiers") == [{"22": "V1"}, {"10": "B1"}], r.get_json())
others = [e for e in r.get_json().get("data", []) if "informativeQualifiers" in e and e.get("qualifiers") != [{"21": "S1"}]]
check("GET: no other record carries informative qualifiers", not others, others)
lines = client.get("/api/summary", headers=AUTH).get_json().get("data", [])
check("/summary lists the informative qualifiers",
      any(l.get("qualifiers") == [{"21": "S1"}] and l.get("informativeQualifiers") == [{"22": "V1"}, {"10": "B1"}] for l in lines), lines)

r = client.put("/api/01/09506000134352", json={"qualifiers": [{"21": "S1"}], "informativeQualifiers": [{"10": "B2"}]}, headers=AUTH)
data = client.get("/api/01/09506000134352", headers=AUTH).get_json()["data"]
check("PUT replaces the informative qualifiers", r.status_code == 200 and any(
    e.get("qualifiers") == [{"21": "S1"}] and e.get("informativeQualifiers") == [{"10": "B2"}] for e in data), data)
r = client.put("/api/01/09506000134352", json={"qualifiers": [{"21": "S1"}], "itemDescription": "y"}, headers=AUTH)
data = client.get("/api/01/09506000134352", headers=AUTH).get_json()["data"]
check("PUT without the field keeps the informative qualifiers", any(
    e.get("qualifiers") == [{"21": "S1"}] and e.get("informativeQualifiers") == [{"10": "B2"}] for e in data), data)
r = client.put("/api/01/09506000134352", json={"qualifiers": [{"21": "S1"}], "informativeQualifiers": []}, headers=AUTH)
data = client.get("/api/01/09506000134352", headers=AUTH).get_json()["data"]
check("PUT with an empty list clears them", any(
    e.get("qualifiers") == [{"21": "S1"}] and "informativeQualifiers" not in e for e in data), data)
r = client.put("/api/01/09506000134352", json={"qualifiers": [{"22": "V1"}, {"10": "B1"}], "informativeQualifiers": [{"22": "V2"}]},
               headers=AUTH)
check("PUT refuses informative qualifiers on a batch record → 400", r.status_code == 400, r.get_data(as_text=True))
r = post(entry(qualifiers=[{"21": "S1"}], informativeQualifiers=[{"10": "B9"}]))
data = client.get("/api/01/09506000134352", headers=AUTH).get_json()["data"]
check("POST /new on an existing serial record updates its informative qualifiers", any(
    e.get("qualifiers") == [{"21": "S1"}] and e.get("informativeQualifiers") == [{"10": "B9"}] for e in data), data)


def batch_links():
    data = client.get("/api/01/09506000134352", headers=AUTH).get_json()["data"]
    return next((e.get("links") for e in data if e.get("qualifiers") == [{"10": "B1"}]), None)


# The merge of POST /new on an existing record is PUT's, on (linktype, hreflang, context) (official pull request #128)
post(entry(qualifiers=[{"10": "B1"}]))
r = post(entry(qualifiers=[{"10": "B1"}]))
links = batch_links()
stored = [e for e in STORE["01_09506000134352"]["data"] if e["qualifiers"] == [{"10": "B1"}]]
check("POST /new of the same record again does not duplicate its links",
      r.status_code in (200, 201) and links is not None and len(links) == 1 and len(stored[0]["linkset"]) == 1,
      (links, stored))
post(entry(qualifiers=[{"10": "B1"}], links=[{**PIP[0], "href": "https://example.com/p2"}]))
links = batch_links()
check("POST /new on an existing record: a link of the same type, languages and context replaced in place",
      links is not None and [l.get("href") for l in links] == ["https://example.com/p2"], links)
post(entry(qualifiers=[{"10": "B1"}], links=[{**PIP[0], "hreflang": ["pt"], "href": "https://example.com/pt"}]))
links = batch_links()
check("POST /new on an existing record: a link in other languages added",
      links is not None and sorted(l.get("href") for l in links) == ["https://example.com/p2", "https://example.com/pt"], links)

# A list sent to POST /new writes every record of a key, the document once: the official code stopped at the first
# record when the document existed, and a new document kept a record sent twice as two entries
stored = [e["qualifiers"] for e in STORE["01_09506000134352"]["data"]]
r = post([entry(qualifiers=[{"10": "L1"}]), entry(qualifiers=[{"10": "L2"}])])
after = [e["qualifiers"] for e in STORE["01_09506000134352"]["data"]]
check("POST /new with a list on a key that exists stores every record, keeping the others",
      r.status_code == 201 and after == stored + [[{"10": "L1"}], [{"10": "L2"}]], (r.status_code, after))
PT = [{**PIP[0], "hreflang": ["pt"], "href": "https://example.com/pt"}]
r = post([entry("/01/09506000134369"), entry("/01/09506000134369", links=PT)])
data = STORE.get("01_09506000134369", {}).get("data", [])
links = client.get("/api/01/09506000134369", headers=AUTH).get_json().get("data", [{}])[0].get("links", [])
check("POST /new with a list naming a record twice, new key: one record, its links merged",
      r.status_code == 201 and len(data) == 1 and sorted(l.get("href") for l in links)
      == ["https://example.com/p", "https://example.com/pt"], (data, links))
r = post([entry("/01/09506000134369", links=[{**PIP[0], "href": "https://example.com/p2"}]),
          entry("/01/09506000134369", qualifiers=[{"10": "L1"}])])
data = client.get("/api/01/09506000134369", headers=AUTH).get_json().get("data", [])
own = next((e.get("links") for e in data if not e.get("qualifiers")), [])
check("POST /new with a list on a key that exists: its record merged, a new record added",
      r.status_code == 201 and len(data) == 2 and sorted(l.get("href") for l in own)
      == ["https://example.com/p2", "https://example.com/pt"] and any(e.get("qualifiers") == [{"10": "L1"}] for e in data),
      data)

# PUT and a DELETE of links name one record by its qualifiers: none of the key's records with them is a 404, not a
# change to the key's first record
before = copy.deepcopy(STORE)
r = client.put("/api/01/09506000134352", json={"qualifiers": [{"10": "B404"}], "links": PIP}, headers=AUTH)
check("PUT with qualifiers no record of the key has → 404 naming the record, nothing changed",
      r.status_code == 404 and "/10/B404" in r.get_json().get("error", "") and STORE == before, r.get_data(as_text=True))
r = client.delete("/api/01/09506000134352", json={"qualifiers": [{"10": "B404"}],
                                                   "links": [{"linktype": "gs1:pip", "hreflang": ["en"], "context": []}]},
                  headers=AUTH)
check("DELETE of links with qualifiers no record of the key has → 404, nothing removed",
      r.status_code == 404 and STORE == before, r.get_data(as_text=True))
post(entry("/01/09521234000013", qualifiers=[{"10": "B1"}]))
before = copy.deepcopy(STORE)
r = client.put("/api/01/09521234000013", json={"itemDescription": "z", "links": PIP}, headers=AUTH)
check("PUT without qualifiers on a key with only a batch record → 404, the batch unchanged",
      r.status_code == 404 and STORE == before, r.get_data(as_text=True))
r = client.delete("/api/01/09521234000013", json={"links": [{"linktype": "gs1:pip", "hreflang": ["en"], "context": []}]},
                  headers=AUTH)
check("DELETE of links without qualifiers on that key → 404, the batch keeps its link",
      r.status_code == 404 and STORE == before, r.get_data(as_text=True))

# ---------------------------------------------------------------- error answers: 400 for a body that cannot be used
# The official handlers read the body inside their catch-all (a body that was not JSON answered 500), POST /new of a
# record without a link of its default link type answered a status made of two dictionary keys, and a DELETE whose
# body was a list deleted the whole document
db.delete_document = lambda document_id: (STORE.pop(document_id, None), {"response_status": 200})[1]
JSON = {**AUTH, "Content-Type": "application/json"}
before = copy.deepcopy(STORE)
r = client.post("/api/new", data="{,}", headers=JSON)
check("POST /new with a body that is not JSON → 400 saying so", r.status_code == 400
      and "not valid JSON" in (r.get_json() or {}).get("error", ""), (r.status_code, r.get_data(as_text=True)))
r = post(entry("/01/09506000134376", links=[]))
check("POST /new of a record without a link of its default link type → 400 naming the type, nothing stored",
      r.status_code == 400 and "gs1:pip" in (r.get_json() or {}).get("error", "") and STORE == before,
      (r.status, r.get_data(as_text=True)))
r = post([entry("/01/09506000134376"), entry("/01/09506000134376", qualifiers=[{"10": "B1"}], links=[])])
check("POST /new with a list, one record without a link of its default link type → 400, nothing stored",
      r.status_code == 400 and STORE == before, (r.status, r.get_data(as_text=True)))
r = client.post("/api/new", data='"text"', headers=JSON)
check("POST /new with a body that is neither an object nor a list → 400", r.status_code == 400 and STORE == before,
      (r.status, r.get_data(as_text=True)))
r = client.put("/api/01/09506000134352", data="{,}", headers=JSON)
r2 = client.put("/api/01/09506000134352", data="[]", headers=JSON)
check("PUT with a body that is not JSON, or not an object → 400, nothing changed",
      r.status_code == r2.status_code == 400 and STORE == before, (r.status_code, r2.status_code))
r = client.delete("/api/01/09506000134352", data="{,}", headers=JSON)
check("DELETE with a body that is not JSON → 400, the document kept", r.status_code == 400 and STORE == before,
      (r.status_code, r.get_data(as_text=True)))
r = client.delete("/api/01/09506000134352", data='[{"linktype": "gs1:pip"}]', headers=JSON)
check("DELETE with a body that is not an object → 400, the document kept (the official code deleted it)",
      r.status_code == 400 and STORE == before, (r.status_code, r.get_data(as_text=True)))
# a body that names no link is not a request to delete everything (the official code deleted the whole document)
for body in ({}, {"qualifiers": [{"10": "B1"}]}, {"links": []}, {"links": "gs1:pip"}, {"links": ["gs1:pip"]}):
    r = client.delete("/api/01/09506000134352", json=body, headers=AUTH)
    check(f"DELETE with a body that names no link ({json.dumps(body)[:30]}) → 400, the document kept",
          r.status_code == 400 and "links" in (r.get_json() or {}).get("error", "") and STORE == before,
          (r.status_code, r.get_data(as_text=True)))
r = client.post("/api/validate", data="{,}", headers=JSON)
check("POST /validate with a body that is not JSON → 400 saying so", r.status_code == 400
      and "not valid JSON" in (r.get_json() or {}).get("error", ""), (r.status_code, r.get_data(as_text=True)))

# ---------------------------------------------------------------- POST /validate: what POST /new would refuse, nothing stored
before = copy.deepcopy(STORE)
r = client.post("/api/validate", json=[entry(qualifiers=[{"10": "B1"}]), entry(qualifiers=[{"10": "B1"}, {"21": "S1"}])],
                headers=AUTH)
problems = (r.get_json() or {}).get("problems")
check("POST /validate names the item POST /new would refuse and why", r.status_code == 200 and len(problems) == 1
      and problems[0]["item"] == 2 and "rule 2" in problems[0]["error"], r.get_json())
check("…and stores nothing", STORE == before)
r = client.post("/api/validate", json=entry(), headers=AUTH)
check("…one entry, valid: no problem", r.status_code == 200 and r.get_json()["problems"] == [], r.get_json())
check("…needs the token", client.post("/api/validate", json=entry()).status_code == 401)

# ---------------------------------------------------------------- one record removed, the key's others kept (ADR 0023)
# The official API deleted whole documents only, so its callers deleted the key and wrote the other records back: a
# window in which every code of the key answered 404, for good when the second call failed. DELETE with
# {"removeRecord": true, "qualifiers": [...]} removes one record in one write of the document, provided the document is
# still the one read (write_document_if_unchanged); a document changed in between is read again.
WRITES = []


def write_if_unchanged(doc, expected):
    WRITES.append(doc["_id"])
    return stored_write(doc, expected)


db.write_document_if_unchanged = write_if_unchanged
WHOLE = []
db.delete_document = lambda document_id: (WHOLE.append(document_id), STORE.pop(document_id, None),
                                          {"response_status": 200})[2]
STORE.clear()
post([entry(), entry(qualifiers=[{"10": "R1"}]), entry(qualifiers=[{"10": "R2"}]),
      entry(qualifiers=[{"21": "S1"}], informativeQualifiers=[{"10": "R1"}])])
KEY = "01_09506000134352"
quals = lambda: [e["qualifiers"] for e in STORE[KEY]["data"]]
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "R1"}]}, headers=AUTH)
check("DELETE with removeRecord removes the batch's record → 200, removed 1, 3 remaining", r.status_code == 200
      and r.get_json().get("removed") == 1 and r.get_json().get("remaining") == 3, r.get_data(as_text=True))
check("…in one conditional write of the document, never a whole delete", WRITES == [KEY] and not WHOLE, (WRITES, WHOLE))
check("…the key's other records kept, the serial number's informative batch too",
      quals() == [[], [{"10": "R2"}], [{"21": "S1"}]]
      and STORE[KEY]["data"][2].get("informativeQualifiers") == [{"10": "R1"}], STORE[KEY]["data"])
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "R9"}]}, headers=AUTH)
check("…a record the key does not have → 404 naming it, nothing changed", r.status_code == 404
      and "/10/R9" in r.get_json().get("error", "") and len(quals()) == 3, r.get_data(as_text=True))
r = client.delete("/api/01/09506000134999", json={"removeRecord": True, "qualifiers": []}, headers=AUTH)
check("…a key without a document → 404", r.status_code == 404, r.status_code)
r = client.delete("/api/01/09506000134352", json={"removeRecord": True}, headers=AUTH)
check("…no qualifiers: the key's own record removed, its batch and serial kept", r.status_code == 200
      and quals() == [[{"10": "R2"}], [{"21": "S1"}]], quals())
for body in ({"removeRecord": False, "qualifiers": [{"10": "R2"}]}, {"removeRecord": "yes", "qualifiers": [{"10": "R2"}]},
             {"removeRecord": True, "qualifiers": [{"10": "R2"}], "links": PIP},
             {"removeRecord": True, "qualifiers": {"10": "R2"}}, {"removeRecord": True, "qualifiers": [{"10": 2}]},
             {"removeRecord": True, "qualifiers": [{"10": "R2", "21": "S1"}]}):
    r = client.delete("/api/01/09506000134352", json=body, headers=AUTH)
    check(f"…a malformed record delete ({json.dumps(body)[:48]}) → 400, nothing removed", r.status_code == 400
          and "removeRecord" in r.get_json().get("error", "") and len(quals()) == 2, (r.status_code, quals()))
# another writer changes the document between the read and the write: read again, its change kept
real_read, raced = db.read_document, []


def racing_read(document_id):
    answer = real_read(document_id)
    if not raced:
        raced.append(1)
        STORE[KEY]["data"].append(copy.deepcopy(STORE[KEY]["data"][0]) | {"qualifiers": [{"10": "R3"}]})
    return answer


db.read_document = racing_read
WRITES.clear()
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "R2"}]}, headers=AUTH)
db.read_document = real_read
check("…a document changed by another writer in between: read again, removed, the other writer's record kept",
      r.status_code == 200 and len(WRITES) == 2 and quals() == [[{"21": "S1"}], [{"10": "R3"}]], (WRITES, quals()))
db.write_document_if_unchanged = lambda doc, expected: {"response_status": 409, "error": "changed"}
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "R3"}]}, headers=AUTH)
check("…a document that keeps changing → 409 after three attempts, nothing removed", r.status_code == 409
      and len(quals()) == 2, (r.status_code, quals()))
db.write_document_if_unchanged = write_if_unchanged
for q in ([{"21": "S1"}], [{"10": "R3"}]):
    r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": q}, headers=AUTH)
check("…the last record removed: the document goes with it", r.status_code == 200 and KEY not in STORE
      and not WHOLE, (r.status_code, STORE.get(KEY)))

# ---------------------------------------------------------------- every write conditional: no lost update (F-009, ADR 0027)
# The official code read a key's document, changed it in memory and replaced it by its _id: of two writers that read
# the same document the second undid the first, and both were answered 200. Every write now goes through
# write_document_if_unchanged() (or create_document(), which refuses an _id created in the meantime); a refusal reads
# the document again and applies the change on top of the other writer's.
LEAFLET = [{"linktype": "gs1:epil", "href": "https://example.com/leaflet", "title": "Leaflet", "hreflang": ["en"]}]
SAFETY = [{"linktype": "gs1:safetyInfo", "href": "https://example.com/safety", "title": "Safety", "hreflang": ["en"]}]


def racing(other_writer, times=1):
    """read_document that lets another writer change the store right after the first `times` reads."""
    seen = []

    def read(document_id):
        answer = real_read(document_id)
        if len(seen) < times:
            seen.append(1)
            other_writer()
        return answer
    return read


def linktypes(key, qualifiers):
    for item in data_entry_logic._convert_mongo_linkset_to_v3(STORE[key]) if key in STORE else []:
        if data_entry_logic._do_qualifiers_match(item.get("qualifiers") or [], qualifiers):
            return sorted(l["linktype"] for l in item.get("links") or [])
    return None


def other_put(qualifiers, links):
    """Another writer's PUT, straight through the logic (as a second replica of the API would do it)."""
    return lambda: data_entry_logic.update_document(KEY, {"qualifiers": qualifiers, "links": links})


STORE.clear()
post([entry(), entry(qualifiers=[{"10": "L1"}])])
WRITES.clear()
db.read_document = racing(other_put([{"10": "L1"}], LEAFLET))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=AUTH)
db.read_document = real_read
check("PUT racing another writer's PUT on another record of the key → 200, read again and written on top",
      r.status_code == 200 and WRITES.count(KEY) == 3, (r.status_code, WRITES))
check("…the other writer's link kept (the official code lost it), this one written too",
      linktypes(KEY, [{"10": "L1"}]) == ["gs1:epil", "gs1:pip"] and linktypes(KEY, []) == ["gs1:pip", "gs1:safetyInfo"],
      STORE[KEY]["data"])

db.read_document = racing(other_put([], LEAFLET))
r = post(entry(qualifiers=[{"10": "L2"}]))
db.read_document = real_read
check("POST /new adding a record while another writer changes the key → 200, both changes kept",
      r.status_code == 200 and linktypes(KEY, [{"10": "L2"}]) == ["gs1:pip"]
      and "gs1:epil" in linktypes(KEY, []), (r.status_code, STORE[KEY]["data"]))

db.read_document = racing(other_put([{"10": "L2"}], LEAFLET))
r = client.delete("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=AUTH)
db.read_document = real_read
check("DELETE of links racing another writer → 200, the links removed and the other writer's link kept",
      r.status_code == 200 and "gs1:safetyInfo" not in linktypes(KEY, [])
      and linktypes(KEY, [{"10": "L2"}]) == ["gs1:epil", "gs1:pip"], (r.status_code, STORE[KEY]["data"]))

NEW_KEY = "01_09521234000013"
db.read_document = racing(lambda: data_entry_logic.create_document(entry("/01/09521234000013", qualifiers=[{"10": "X1"}])))
r = post(entry("/01/09521234000013", qualifiers=[{"10": "X2"}]))
db.read_document = real_read
check("POST /new creating a key another writer creates at the same moment → read again, both records kept",
      r.status_code == 200 and [e["qualifiers"] for e in STORE[NEW_KEY]["data"]] == [[{"10": "X1"}], [{"10": "X2"}]],
      (r.status_code, STORE.get(NEW_KEY)))

before = copy.deepcopy(STORE)
db.write_document_if_unchanged = lambda doc, expected: {"response_status": 409, "error": "changed"}
answers = [client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=AUTH),
           post(entry(qualifiers=[{"10": "L3"}])),
           client.delete("/api/01/09506000134352", json={"qualifiers": [{"10": "L2"}], "links": LEAFLET}, headers=AUTH)]
db.write_document_if_unchanged = write_if_unchanged
check("a key that keeps changing → 409 for PUT, POST /new and DELETE of links, nothing written",
      [a.status_code for a in answers] == [409, 409, 409] and STORE == before,
      [(a.status_code, a.get_data(as_text=True)[:80]) for a in answers])
db.write_document_if_unchanged = lambda doc, expected: {"response_status": 409, "error": "changed"}
r = post([entry("/01/09521234000020"), entry(qualifiers=[{"10": "L4"}])])
db.write_document_if_unchanged = write_if_unchanged
check("…a list sent to POST /new stops at the item not written: 409 naming it, the written ones listed",
      r.status_code == 409 and "09506000134352" in r.get_json().get("error", "")
      and len(r.get_json().get("written", [])) == 1 and "01_09521234000020" in STORE, r.get_data(as_text=True)[:300])
db.write_document_if_unchanged = lambda doc, expected: {"response_status": 500, "error": "Database error: down"}
r = post(entry(qualifiers=[{"10": "L5"}]))
db.write_document_if_unchanged = write_if_unchanged
check("…a failed write of an existing key → its error status (the official code answered 200)", r.status_code == 500,
      (r.status_code, r.get_data(as_text=True)[:120]))

# the database layer itself (data_entry_db.write_document_if_unchanged) on mongomock: one conditional operation
import importlib.util  # noqa: E402
try:
    import mongomock  # noqa: E402
except ImportError:
    mongomock = None
if mongomock:
    spec = importlib.util.spec_from_file_location("real_data_entry_db",
                                                  os.path.join(REPO, "data_entry_server", "src", "data_entry_db.py"))
    real_db = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_db)
    coll = mongomock.MongoClient()["resolver_ce"]["gs1resolver"]
    real_db._resolver_collection = coll
    one, two = {"qualifiers": [], "linkset": {"a": 1}}, {"qualifiers": [{"10": "B"}], "linkset": {"a": 2}}
    coll.insert_one({"_id": "01_1", "defaultLinktype": "gs1:pip", "data": [one, two]})
    read = lambda: coll.find_one({"_id": "01_1"})
    stale = real_db.write_document_if_unchanged({"_id": "01_1", "defaultLinktype": "gs1:pip", "data": [one]},
                                                {"_id": "01_1", "defaultLinktype": "gs1:pip", "data": [two]})
    check("database layer: records no longer the ones read → 409, the document untouched",
          stale["response_status"] == 409 and read()["data"] == [one, two], stale)
    stale = real_db.write_document_if_unchanged({"_id": "01_1", "defaultLinktype": "gs1:pip", "data": [one]},
                                                {**read(), "defaultLinktype": "gs1:epil"})
    check("database layer: the key's default link type no longer the one read → 409, the document untouched",
          stale["response_status"] == 409 and read()["data"] == [one, two], stale)
    done = real_db.write_document_if_unchanged({"_id": "01_1", "defaultLinktype": "gs1:pip", "data": [one]}, read())
    check("database layer: the document still the one read → replaced without the record", done["response_status"] == 200
          and read()["data"] == [one], done)
    check("database layer: no unconditional replace left (update_document gone)", not hasattr(real_db, "update_document"))
    done = real_db.write_document_if_unchanged({"_id": "01_1", "defaultLinktype": "gs1:pip", "data": []}, read())
    check("database layer: no record left → the document deleted", done["response_status"] == 200
          and read() is None, done)
    gone = real_db.write_document_if_unchanged({"_id": "01_1", "data": []}, {"_id": "01_1", "data": [one]})
    check("database layer: a document already gone → 409", gone["response_status"] == 409, gone)
    # document ids (ADR 0049, finding U-004): the slash after the AI only, a value's own "_" kept both ways
    check("database layer: an anchor's id and back, a value's '_' kept",
          [real_db._reformat_id_for_db(a) for a in ("/8004/A_B", "8004_A_B", "/01/09506000134352", "/8004/A/B")]
          == ["8004_A_B", "8004_A_B", "01_09506000134352", "8004_A/B"]
          and [real_db._reformat_id_for_external_use(i) for i in ("8004_A_B", "/8004/A_B")] == ["/8004/A_B"] * 2)
    coll.insert_one({"_id": "8004_A_B", "defaultLinktype": "gs1:pip", "data": [one]})
    check("database layer: /8004/A_B reads its document", real_db.read_document("/8004/A_B")["response_status"] == 200)
    missing = real_db.read_document("8004_A_C")
    check("database layer: a missing document named by its own anchor", missing["response_status"] == 404
          and "/8004/A_C" in missing["error"] and "/8004/A/C" not in missing["error"], missing)
    # a link type is a field name of the stored document: the database refuses one holding a NUL (finding F-042)
    refused = real_db.create_document({"_id": "01_2", "data": [{"linkset": [{"https://gs1.org/voc/pip\x00": []}]}]})
    check("database layer: a field name holding a NUL is refused by the database (its 500, which the API's own check "
          "now prevents)", refused["response_status"] == 500 and coll.find_one({"_id": "01_2"}) is None, refused)
else:
    print("SKIP the database layer on mongomock (pip install mongomock)")
STORE.clear()
link_types = [post(entry(defaultLinktype="gs1:pip\x00", links=[{**PIP[0], "linktype": "gs1:pip\x00"}])),
              post(entry(links=[*PIP, {**PIP[0], "linktype": "gs1:epil\n", "href": "https://example.com/l"}])),
              post(entry(links=[*PIP, {**PIP[0], "linktype": "gs1:e pil", "href": "https://example.com/l"}])),
              post(entry(links=[*PIP, {**PIP[0], "linktype": "gs1:épil", "href": "https://example.com/l"}]))]
post(entry())
written = copy.deepcopy(STORE)
link_types.append(client.put("/api/01/09506000134352", json={"qualifiers": [], "links": [
    {**PIP[0], "linktype": "gs1:x\x00", "href": "https://example.com/x"}]}, headers=AUTH))
check("a link type holding a NUL, a line break, a space or a character outside ASCII → 400 naming it, nothing written "
      "(POST /new, PUT; finding F-042: the NUL answered 500)", [r.status_code for r in link_types] == [400] * 5
      and all("printable ASCII" in (r.get_json(silent=True) or {}).get("error", "") for r in link_types)
      and STORE == written, [(r.status_code, r.get_data(as_text=True)[:120]) for r in link_types])
STORE.clear()

# ---------------------------------------------------------------- a record's revision: If-Match / If-None-Match (ADR 0058)
# A save from a record opened minutes before replaced another user's save in between (the residual of F-009 that ADR
# 0027 left). The writes take an optional If-Match ("<revision>" or *) or If-None-Match: *, checked against the record
# as read inside the conditional write; 412 with nothing written when they do not hold; the answer gives the new
# revision.
import revision  # noqa: E402

spec = importlib.util.spec_from_file_location("portal_revision", os.path.join(REPO, "portal", "revision.py"))
portal_revision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portal_revision)


def record_of(qualifiers):
    """The record as GET gives it (the v3 entry with these qualifiers), or None."""
    r = client.get("/api/01/09506000134352", headers=AUTH)
    if r.status_code != 200:
        return None
    return next((e for e in r.get_json()["data"] if data_entry_logic._do_qualifiers_match(e.get("qualifiers") or [],
                                                                                            qualifiers)), None)


def rev_of(qualifiers):
    return revision.of(record_of(qualifiers))


def if_match(value):
    return {**AUTH, "If-Match": f'"{value}"'}


STORE.clear()
post([entry(), entry(qualifiers=[{"10": "L1"}]), entry(qualifiers=[{"21": "S1"}], informativeQualifiers=[{"10": "L1"}])])
samples = [record_of([]), record_of([{"10": "L1"}]), record_of([{"21": "S1"}])]
check("revision: the data entry API's and the portal's functions give the same value for every record",
      all(revision.of(e) == portal_revision.of(e) for e in samples) and len({revision.of(e) for e in samples}) == 3,
      [(revision.of(e), portal_revision.of(e)) for e in samples])
check("revision: 20 hexadecimal digits; none for a record that does not exist",
      re.fullmatch(r"[0-9a-f]{20}", revision.of(samples[0]) or "") is not None and revision.of(None) is None,
      revision.of(samples[0]))
other_default = dict(samples[0], defaultLinktype="gs1:epil", anchor="/01/1")
check("revision: the key's default link type and the anchor are not part of it; the description and links are",
      revision.of(other_default) == revision.of(samples[0])
      and revision.of(dict(samples[0], itemDescription="y")) != revision.of(samples[0])
      and revision.of(dict(samples[0], links=[])) != revision.of(samples[0]), samples[0])
check("revision: the headers read as the standard writes them (quotes, W/, lists, *)",
      revision.tags('"a1"') == ["a1"] and revision.tags('W/"a1", "b2"') == ["a1", "b2"] and revision.tags("*") == ["*"]
      and revision.tags("a1") == ["a1"] and revision.tags("") is None and revision.tags(None) is None)

before = rev_of([])
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=if_match(before))
check("PUT with If-Match of the record as read → 200, written, the new revision answered",
      r.status_code == 200 and linktypes(KEY, []) == ["gs1:pip", "gs1:safetyInfo"]
      and r.get_json().get("revision") == rev_of([]) != before, (r.status_code, r.get_data(as_text=True)[:200]))
snapshot = copy.deepcopy(STORE)
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": LEAFLET}, headers=if_match(before))
check("PUT with If-Match of an earlier revision → 412, nothing written, the current revision answered",
      r.status_code == 412 and STORE == snapshot and r.get_json().get("revision") == rev_of([])
      and "changed" in r.get_json().get("error", ""), (r.status_code, r.get_data(as_text=True)[:200]))
r = client.put("/api/01/09506000134352", json={"qualifiers": [{"10": "L9"}], "links": LEAFLET}, headers=if_match(before))
check("PUT with If-Match on a record that does not exist → 412 (not 404)", r.status_code == 412 and STORE == snapshot,
      r.status_code)
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": LEAFLET},
               headers={**AUTH, "If-Match": f'W/"{before}", "{rev_of([])}"'})
check("PUT with a list naming the current revision (and W/) → 200", r.status_code == 200
      and "gs1:epil" in linktypes(KEY, []), r.status_code)
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": PIP}, headers={**AUTH, "If-Match": "*"})
check("PUT with If-Match: * on an existing record → 200", r.status_code == 200, r.status_code)
snapshot = copy.deepcopy(STORE)
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": PIP}, headers={**AUTH, "If-None-Match": "*"})
check("PUT with If-None-Match: * on an existing record → 412, nothing written", r.status_code == 412
      and STORE == snapshot, r.status_code)
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": PIP}, headers=AUTH)
check("PUT without the headers → 200 as before (the official API's behaviour)", r.status_code == 200, r.status_code)

snapshot = copy.deepcopy(STORE)
r = client.post("/api/new", json=entry(qualifiers=[{"10": "L1"}]), headers={**AUTH, "If-None-Match": "*"})
check("POST /new with If-None-Match: * naming an existing record → 412, nothing written", r.status_code == 412
      and STORE == snapshot, r.status_code)
r = client.post("/api/new", json=entry(qualifiers=[{"10": "L7"}]), headers={**AUTH, "If-None-Match": "*"})
check("POST /new with If-None-Match: * for a new record → written, its revision answered",
      r.status_code == 200 and r.get_json().get("revision") == rev_of([{"10": "L7"}]) is not None,
      (r.status_code, r.get_data(as_text=True)[:200]))
r = client.post("/api/new", json=[entry("/01/09521234000037"), entry(qualifiers=[{"10": "L8"}]),
                                  entry(qualifiers=[{"10": "L1"}])], headers={**AUTH, "If-None-Match": "*"})
check("POST /new with a list and If-None-Match: * stops at the key holding a record that exists (412), nothing of "
      "that key written, the keys before it written", r.status_code == 412 and record_of([{"10": "L8"}]) is None
      and "01_09521234000037" in STORE and len(r.get_json().get("written", [])) == 1,
      (r.status_code, r.get_data(as_text=True)[:200]))
stale = rev_of([{"10": "L1"}])
client.put("/api/01/09506000134352", json={"qualifiers": [{"10": "L1"}], "itemDescription": "Batch one"}, headers=AUTH)
snapshot = copy.deepcopy(STORE)
r = client.post("/api/new", json=entry(qualifiers=[{"10": "L1"}]), headers=if_match(stale))
check("POST /new with If-Match of an earlier revision → 412, nothing written", r.status_code == 412
      and STORE == snapshot, r.status_code)

snapshot = copy.deepcopy(STORE)
r = client.delete("/api/01/09506000134352", json={"qualifiers": [{"10": "L1"}], "links": PIP}, headers=if_match(stale))
check("DELETE of links with If-Match of an earlier revision → 412, nothing removed", r.status_code == 412
      and STORE == snapshot, r.status_code)
client.put("/api/01/09506000134352", json={"qualifiers": [{"10": "L1"}], "links": LEAFLET}, headers=AUTH)
current = rev_of([{"10": "L1"}])
r = client.delete("/api/01/09506000134352", json={"qualifiers": [{"10": "L1"}], "links": LEAFLET},
                  headers=if_match(current))
check("DELETE of links with If-Match of the record as read → 200, removed, the new revision answered",
      r.status_code == 200 and linktypes(KEY, [{"10": "L1"}]) == ["gs1:pip"]
      and r.get_json().get("revision") == rev_of([{"10": "L1"}]) != current, (r.status_code, r.get_data(as_text=True)[:200]))
snapshot = copy.deepcopy(STORE)
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "L1"}]},
                  headers=if_match(current))
check("DELETE of a record with If-Match of an earlier revision → 412, the record kept", r.status_code == 412
      and STORE == snapshot, r.status_code)
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "L1"}]},
                  headers=if_match(rev_of([{"10": "L1"}])))
check("DELETE of a record with If-Match of the record as read → 200, removed, no revision left",
      r.status_code == 200 and record_of([{"10": "L1"}]) is None and r.get_json().get("revision") is None,
      (r.status_code, r.get_data(as_text=True)[:200]))
r = client.delete("/api/01/09506000134352", json={"removeRecord": True, "qualifiers": [{"10": "L1"}]},
                  headers={**AUTH, "If-Match": "*"})
check("DELETE of a record already gone with If-Match: * → 412", r.status_code == 412, r.status_code)

# the check and the write are one step: another writer between the read and the write fails the write, the
# operation reads again and the check refuses
client.put("/api/01/09506000134352", json={"qualifiers": [], "links": [dict(SAFETY[0], href="https://example.com/s0")]},
           headers=AUTH)
read_rev = rev_of([])
db.read_document = racing(lambda: data_entry_logic.update_document(KEY, {"qualifiers": [], "itemDescription": "Theirs"}))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=if_match(read_rev))
db.read_document = real_read
check("PUT with If-Match racing another writer on the same record → 412, the other writer's change kept, this one not",
      r.status_code == 412 and record_of([])["itemDescription"] == "Theirs"
      and [l["href"] for l in record_of([])["links"] if l["linktype"] == "gs1:safetyInfo"] == ["https://example.com/s0"],
      (r.status_code, record_of([])))
read_rev = rev_of([])
db.read_document = racing(other_put([{"10": "L7"}], LEAFLET))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=if_match(read_rev))
db.read_document = real_read
check("…racing another writer on another record of the key → read again, the record unchanged, written (200)",
      r.status_code == 200 and "gs1:safetyInfo" in linktypes(KEY, []) and "gs1:epil" in linktypes(KEY, [{"10": "L7"}]),
      (r.status_code, linktypes(KEY, [])))

# ---------------------------------------------------------------- a PUT that also removes links (ADR 0059)
# The portal's save that removed links was two calls, a PUT and then a DELETE of links: a failure or a conflict on the
# second left the first applied (the second residual of F-009). A PUT's optional removeLinks names links removed in
# the same conditional write.
NAMED_LEAFLET = [{"linktype": "gs1:epil", "hreflang": ["en"]}]
client.put("/api/01/09506000134352", json={"qualifiers": [], "links": LEAFLET}, headers=AUTH)
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY, "removeLinks": NAMED_LEAFLET},
               headers=AUTH)
check("PUT with removeLinks → 200, the links sent merged and those named removed in one write, removedLinks 1, the "
      "new revision answered", r.status_code == 200 and linktypes(KEY, []) == ["gs1:pip", "gs1:safetyInfo"]
      and r.get_json().get("removedLinks") == 1 and r.get_json().get("revision") == rev_of([]),
      (r.status_code, r.get_data(as_text=True)[:200], linktypes(KEY, [])))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY, "removeLinks": NAMED_LEAFLET},
               headers=AUTH)
check("…the same PUT again: 200, removedLinks 0 (a link already gone is not an error)", r.status_code == 200
      and r.get_json().get("removedLinks") == 0, (r.status_code, r.get_data(as_text=True)[:200]))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY}, headers=AUTH)
check("…a PUT without removeLinks answers no removedLinks (as before)", r.status_code == 200
      and "removedLinks" not in r.get_json(), r.get_data(as_text=True)[:200])
snapshot = copy.deepcopy(STORE)
for name, body in [
        ("not a list", {"removeLinks": {"linktype": "gs1:epil"}}),
        ("a link without its linktype", {"removeLinks": [{"hreflang": ["en"]}]}),
        ("an hreflang that is not a list of strings", {"removeLinks": [{"linktype": "gs1:epil", "hreflang": "en"}]}),
        ("a link both sent and named", {"links": SAFETY, "removeLinks": [{"linktype": "gs1:safetyInfo",
                                                                          "hreflang": ["en"]}]}),
        ("every link of the record named", {"removeLinks": [{"linktype": "gs1:pip", "hreflang": ["en"]},
                                                            {"linktype": "gs1:safetyInfo", "hreflang": ["en"]}]})]:
    r = client.put("/api/01/09506000134352", json={"qualifiers": [], **body}, headers=AUTH)
    check(f"PUT with removeLinks {name} → 400 saying why, nothing written", r.status_code == 400 and STORE == snapshot
          and ("at least one link" in r.get_json().get("error", "") if name.startswith("every") else
               "removeLinks" in r.get_json().get("error", "")), (r.status_code, r.get_data(as_text=True)[:200]))
read_rev = rev_of([])
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": LEAFLET,
                                               "removeLinks": [{"linktype": "gs1:safetyInfo", "hreflang": ["en"]}]},
               headers=if_match("0" * 20))
check("PUT with removeLinks and If-Match of an earlier revision → 412, nothing added and nothing removed",
      r.status_code == 412 and STORE == snapshot, r.status_code)
db.read_document = racing(other_put([], [dict(LEAFLET[0], linktype="gs1:faqs", href="https://example.com/faqs")]))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": LEAFLET,
                                               "removeLinks": [{"linktype": "gs1:safetyInfo", "hreflang": ["en"]}]},
               headers=AUTH)
db.read_document = real_read
check("…racing another writer who adds a link: read again, both changes kept (the link named removed, theirs kept)",
      r.status_code == 200 and linktypes(KEY, []) == ["gs1:epil", "gs1:faqs", "gs1:pip"], (r.status_code, linktypes(KEY, [])))
read_rev = rev_of([])
db.read_document = racing(lambda: data_entry_logic.update_document(KEY, {"qualifiers": [], "itemDescription": "Other"}))
r = client.put("/api/01/09506000134352", json={"qualifiers": [], "links": SAFETY,
                                               "removeLinks": [{"linktype": "gs1:faqs", "hreflang": ["en"]}]},
               headers=if_match(read_rev))
db.read_document = real_read
check("…with If-Match, racing another writer on the same record → 412, nothing of this PUT applied",
      r.status_code == 412 and linktypes(KEY, []) == ["gs1:epil", "gs1:faqs", "gs1:pip"], (r.status_code, linktypes(KEY, [])))

# ---------------------------------------------------------------- values checked by the GS1 Barcode Syntax Engine (F11)
ENGINE = os.environ.get("GS1_SYNTAX_ENGINE")
if ENGINE:
    import shutil  # noqa: E402
    # the image's own toolkit script, beside the engine of the tests (its import "gs1encoder" resolves there)
    script = os.path.join(ENGINE, "_data_entry_check.mjs")
    shutil.copyfile(os.path.join(REPO, "data_entry_server", "src", "gs1-digitallink-toolkit", "callGS1encoder.js"), script)
    data_entry_logic.TOOLKIT = script
    STORE.clear()
    for name, doc, good in [
            ("a GTIN with a wrong check digit", entry("/01/09506000134353"), False),
            ("a GTIN of 13 digits", entry("/01/9506000134352"), False),
            ("a batch longer than 20 characters", entry(qualifiers=[{"10": "B" * 21}]), False),
            ("a serial with a character outside the set (é)", entry(qualifiers=[{"21": "Sé1"}]), False),
            ("an informative batch too long", entry(qualifiers=[{"21": "S1"}], informativeQualifiers=[{"10": "B" * 21}]), False),
            ("an SSCC with a wrong check digit", entry("/00/095060001343520001"), False),
            ("a valid GTIN with variant and batch", entry(qualifiers=[{"22": "V1"}, {"10": "B1"}]), True),
            ("a batch with brackets and other characters of the set", entry(qualifiers=[{"10": "A(1)-B/2+%"}]), True),
            ("a template batch (left out of the check)", entry(qualifiers=[{"10": "{lotnumber}"}]), True),
            ("a valid SSCC", entry("/00/095060001343520000"), True),
            ("a valid GLN with extension", entry("/414/9506000134376", qualifiers=[{"254": "D1"}]), True)]:
        r = post(doc)
        if good:
            check(f"engine: POST /new accepts {name}", r.status_code in (200, 201), r.get_data(as_text=True))
        else:
            error = (r.get_json(silent=True) or {}).get("error", "")
            check(f"engine: POST /new refuses {name} → 400, saying so", r.status_code == 400 and "not valid GS1 data" in error,
                  (r.status_code, error))
    r = post([entry(qualifiers=[{"10": "B2"}]), entry("/01/09506000134353")])
    check("engine: a list with one invalid item refused whole, naming it", r.status_code == 400
          and "Item 2" in r.get_json().get("error", ""), r.get_data(as_text=True))
    r = client.put("/api/01/09506000134352", json={"qualifiers": [{"22": "V1"}, {"10": "B1"}],
                                                    "informativeQualifiers": []}, headers=AUTH)
    check("engine: PUT of a valid record accepted", r.status_code == 200, r.get_data(as_text=True))
    post(entry(qualifiers=[{"21": "S7"}]))
    r = client.put("/api/01/09506000134352", json={"qualifiers": [{"21": "S7"}],
                                                    "informativeQualifiers": [{"10": "B" * 21}]}, headers=AUTH)
    check("engine: PUT refuses an invalid value (an informative batch too long) → 400", r.status_code == 400
          and "not valid GS1 data" in r.get_json().get("error", ""), r.get_data(as_text=True))
    # a control character in a value: never GS1 data; a NUL cannot be passed to the script at all (finding F-035: 500)
    nul_answers = [post(entry("/414/9506000134376", qualifiers=[{"254": "EXT\x001"}])),
                   post(entry(qualifiers=[{"21": "S8"}], informativeQualifiers=[{"10": "B\x00"}])),
                   client.put("/api/01/09506000134352", json={"qualifiers": [{"21": "S7"}],
                                                               "informativeQualifiers": [{"10": "B\x001"}]}, headers=AUTH),
                   post(entry(qualifiers=[{"10": "B\n1"}]))]
    check("engine: a value holding a NUL or another control character → 400 naming it, never 500 (POST /new, an "
          "informative qualifier, PUT)", [r.status_code for r in nul_answers] == [400] * 4
          and all("control character" in (r.get_json(silent=True) or {}).get("error", "") for r in nul_answers),
          [(r.status_code, r.get_data(as_text=True)[:120]) for r in nul_answers])
    # a value ending in "|" or "\" changed the element string the engine read (finding F-037): serial S1| was checked
    # as S1, a GIAI ending in "\" swallowed the next AI
    bar_answers = [post(entry(qualifiers=[{"21": "S9|"}], informativeQualifiers=[{"10": "AB"}])),
                   post(entry(qualifiers=[{"21": "S9\\"}], informativeQualifiers=[{"10": "AB"}])),
                   post(entry("/8004/9506000ABC\\", qualifiers=[{"7040": "1A2B"}])),
                   post(entry("/8004/9506000ABC|", qualifiers=[{"7040": "1A2B"}]))]
    check("engine: a value or a key ending in '|' or '\\' (outside GS1's sets 82 and 39) → 400 before the engine reads "
          "another element string, nothing stored", [r.status_code for r in bar_answers] == [400] * 4
          and all("character sets 82 and 39" in (r.get_json(silent=True) or {}).get("error", "") for r in bar_answers)
          and not any(k.startswith("8004_") for k in STORE),
          [(r.status_code, r.get_data(as_text=True)[:120]) for r in bar_answers])
    r = post(entry("/8010/9506000#A1", qualifiers=[{"8011": "12"}]))
    check("engine: a CPID with '#' (set 39) still reaches the engine and is stored", r.status_code in (200, 201),
          r.get_data(as_text=True)[:200])
    r = client.post("/api/validate", json=[entry(qualifiers=[{"10": "B\x00"}])], headers=AUTH)
    check("engine: POST /validate names the item with a NUL in a value, never 500", r.status_code == 200
          and "control character" in str(r.get_json().get("problems")), (r.status_code, r.get_data(as_text=True)[:200]))
    check("engine: an argument the script cannot be given is a refusal, not an exception",
          data_entry_logic._engine_accepts("(01)09506000134352(10)A\x00B")[0] is False)
    data_entry_logic.TOOLKIT = os.path.join(ENGINE, "missing-script.mjs")
    r = post(entry("/01/09506000134353"))
    check("without the engine (no script): values not checked, as before", r.status_code in (200, 201), r.status_code)
else:
    print("SKIP values checked by the GS1 Barcode Syntax Engine (set GS1_SYNTAX_ENGINE)")

# ---- Target addresses (finding U-003, ADR 0048) ----
# The official API stored any href (javascript:, data:, http:, an address inside the operator's network) and the
# resolver redirected to it. Every target sent to POST /new, PUT and POST /validate now follows the portal's rule
# (ADR 0037): https, a public host name, no user information, no IP address; a target the key's document already holds
# is accepted as it is, so records saved before keep working and the portal's rewrites of them are not refused.
TKEY, TANCHOR = "01_09506000134369", "/01/09506000134369"


def target_entry(href, anchor=TANCHOR, **extra):
    return {"anchor": anchor, "itemDescription": "t", "defaultLinktype": "gs1:pip",
            "links": [{"linktype": "gs1:pip", "href": "https://example.com/ok", "title": "Ok", "hreflang": ["en"]},
                      {"linktype": "gs1:epil", "href": href, "title": "T", "hreflang": ["en"]}], **extra}


BAD_TARGETS = [
    ("javascript:", "javascript:alert(document.cookie)", "https address"),
    ("data:", "data:text/html,<script>alert(1)</script>", "https address"),
    ("http:", "http://example.com/p", "https address"),
    ("no scheme", "//example.com/p", "https address"),
    ("a port that is not a number", "https://example.com:abc/p", "numeric port"),
    ("user information", "https://user:pass@example.com/p", "user or password"),
    ("an IPv4 address", "https://127.0.0.1/p", "IP address"),
    ("an IPv4 address as one number", "https://2130706433/p", "IP address"),
    ("an IPv6 address", "https://[::1]/p", "IP address"),
    ("localhost", "https://localhost/p", "public host"),
    ("a name without a dot", "https://intranet/p", "public host"),
    ("a .internal name", "https://db.internal/p", "public host"),
    ("a .home.arpa name", "https://router.home.arpa/p", "public host"),
    ("a percent sign in the host", "https://ex%61mple.com/p", "public host"),
    ("a space", "https://exa mple.com/p", "control or invisible"),
    ("a line break", "https://example.com/p\r\nX-Injected: 1", "control or invisible"),
    ("an empty target", "", "needs a target"),
    ("a target that is not text", 123, "needs a target"),
]
for name, href, reason in BAD_TARGETS:
    STORE.pop(TKEY, None)
    r = post(target_entry(href))
    error = (r.get_json() or {}).get("error", "")
    check(f"targets: POST /new refuses {name} → 400 naming link 2 and why, nothing stored", r.status_code == 400
          and error.startswith("link 2 (") and reason in error and TKEY not in STORE, (r.status_code, error))
r = post([target_entry("https://example.com/a", "/01/09506000134376"), target_entry("http://example.com/b")])
check("targets: POST /new with a list refuses the whole list for one target, naming the item", r.status_code == 400
      and "Item 2: link 2" in r.get_json().get("error", "") and "01_09506000134376" not in STORE and TKEY not in STORE,
      r.get_data(as_text=True))
V2 = {"identificationKeyType": "01", "identificationKey": "09506000134369", "itemDescription": "v2",
      "qualifierPath": "/", "responses": [{"linkType": "gs1:pip", "targetUrl": "http://example.com/v2",
                                            "linkTitle": "v2", "mimeType": "text/html", "ianaLanguage": "en",
                                            "defaultLinkType": True}]}
r = post(V2)
check("targets: a v2 entry's targetUrl follows the same rule → 400", r.status_code == 400
      and "link 1 ('http://example.com/v2')" in r.get_json().get("error", "") and TKEY not in STORE,
      r.get_data(as_text=True))
for name, href in [("a path", "https://example.com/p?x=1#f"), ("a port", "https://example.com:8443/p"),
                   ("an internationalised name", "https://exämple.com.br/p"),
                   ("a template in the path", "https://example.com/p/{gtin}")]:
    STORE.pop(TKEY, None)
    r = post(target_entry(href))
    check(f"targets: POST /new accepts {name}", r.status_code in (200, 201) and TKEY in STORE, r.get_data(as_text=True))

# PUT: a new target follows the rule; the document is not changed
before = copy.deepcopy(STORE)
r = client.put("/api" + TANCHOR, json={"links": [{"linktype": "gs1:smpc", "href": "https://10.0.0.5/admin", "title": "x",
                                         "hreflang": ["en"]}]}, headers=AUTH)
check("targets: PUT refuses a new target outside the rule → 400, the document unchanged", r.status_code == 400
      and "IP address" in r.get_json().get("error", "") and STORE == before, r.get_data(as_text=True))

# A target the key's document already holds (stored before the rule) is accepted as it is
STORE.pop(TKEY, None)
check("targets: (setup) a record written with a valid target", post(target_entry("https://example.com/b")).status_code == 201)
STORE[TKEY]["data"][0]["linkset"][0]["https://gs1.org/voc/epil"][0]["href"] = "http://legacy.example.com/leaflet"
r = client.put("/api" + TANCHOR, json={"itemDescription": "renamed", "links": [
    {"linktype": "gs1:epil", "href": "http://legacy.example.com/leaflet", "title": "T", "hreflang": ["en"]}]},
    headers=AUTH)
check("targets: PUT keeping a target the document already holds → 200", r.status_code == 200
      and STORE[TKEY]["data"][0]["linkset"][0]["itemDescription"] == "renamed", r.get_data(as_text=True))
r = post(target_entry("http://legacy.example.com/leaflet", qualifiers=[{"10": "L1"}]))
check("targets: POST /new of another record of the key with that target → accepted (the portal's rewrites)",
      r.status_code in (200, 201) and len(STORE[TKEY]["data"]) == 2, r.get_data(as_text=True))
r = client.post("/api/validate", json=[target_entry("http://legacy.example.com/leaflet", qualifiers=[{"21": "S9"}]),
                                       target_entry("http://legacy.example.com/leaflet", "/01/09506000134383")],
                headers=AUTH)
problems = (r.get_json() or {}).get("problems")
check("targets: POST /validate accepts the target its key holds and names it for another key", r.status_code == 200
      and [p["item"] for p in problems] == [2] and "https address" in problems[0]["error"], r.get_json())
r = client.put("/api" + TANCHOR, json={"links": [{"linktype": "gs1:smpc", "href": "http://legacy.example.com/other",
                                         "title": "x", "hreflang": ["en"]}]}, headers=AUTH)
check("targets: …but not another http target on the same key → 400", r.status_code == 400, r.get_data(as_text=True))

# The same rule as the portal's (portal/gs1.py normalise_url, ADR 0037), address by address
sys.path.append(os.path.join(REPO, "portal"))
import gs1 as portal_gs1  # noqa: E402
import target_rule  # noqa: E402
SAME = ["https://example.com/p", "http://example.com/p", "javascript:alert(1)", "data:,x", "ftp://example.com/p",
        "https://user@example.com/p", "https://:@example.com/p", "https://example.com:x/p", "https://example.com:8443/",
        "https://127.0.0.1/", "https://127.1/", "https://0x7f.1/", "https://0177.0.0.1/", "https://2130706433/",
        "https://[::1]/", "https://[fe80::1]/", "https://localhost/", "https://localhost./", "https://a.localhost/",
        "https://printer.local/", "https://x.localdomain/", "https://x.internal/", "https://x.intranet/",
        "https://x.lan/", "https://router.home.arpa/", "https://x.corp/", "https://x.test/", "https://x.onion/",
        "https://x.alt/", "https://intranet/", "https://a..b.com/", "https://%31%32%37.0.0.1/", "https://ex_ample.com/",
        "https://exämple.com/", "https://１２７.0.0.1/", "https://127。0。0。1/", "https://example.example/",
        "https://example.invalid/", "https://exa mple.com/", "https://example.com/\u200b", "https://example.com\\@x.com/",
        "https://example.com/p\tq", "https:///p", "https://example.com/{gtin}", "https://{host}.example.com/",
        "https://xn--exmple-cua.com/", "https://example.com./p",
        # characters IDNA drops from a host, which hid an address or a private name from both rules (finding F-041)
        "https://127.0.0.1\ufe00/", "https://192.168.1.1\u034f/", "https://169.254.169.254\u180b/",
        "https://router.local\ufe0f/", "https://metadata.google.internal\U000e0100/", "https://exa\u00admple.com/",
        "https://example.com/p\ufe00"]


def portal_code(url):
    try:
        portal_gs1.normalise_url(url, 1)
        return None
    except portal_gs1.ValidationError as error:
        return error.code


differ = [(u, portal_code(u), target_rule.target_problem(u)) for u in SAME
          if portal_code(u) != (None if target_rule.target_problem(u) is None else "link." + target_rule.target_problem(u))]
check(f"targets: the API's rule refuses the {len(SAME)} sample addresses as the portal's does, with the same codes",
      not differ, differ)
check("targets: …the same private top-level names", target_rule.PRIVATE_TOP_NAMES == portal_gs1.PRIVATE_TOP_NAMES,
      target_rule.PRIVATE_TOP_NAMES ^ portal_gs1.PRIVATE_TOP_NAMES)
check("targets: …a character IDNA drops from a host refused by the API (urlChars), never stored as a link to the "
      "address it hides (finding F-041)", all(target_rule.target_problem(u) == "urlChars" for u in SAME[-7:])
      and target_rule.DEFAULT_IGNORABLE == portal_gs1.DEFAULT_IGNORABLE, [target_rule.target_problem(u) for u in SAME[-7:]])
check("targets: …a target with spaces around it refused, not trimmed (the portal trims what a person typed)",
      target_rule.target_problem(" https://example.com/p") == "urlChars")
# ADR 0037 §2.4 (F-020's residual 5): the installation's own private names, TARGET_PRIVATE_NAMES, read by both rules
PRIVATE = {"https://intra.example.com/p": "link.urlHost", "https://a.intra.example.com/p": "link.urlHost",
           "https://INTRA.example.com./p": "link.urlHost", "https://corp.example.net/p": "link.urlHost",
           "https://b.corp.example.net/p": "link.urlHost", "https://xn--bcher-kva.example/": "link.urlHost",
           "https://bücher.example/": "link.urlHost", "https://xintra.example.com/p": None,
           "https://intra.example.com.br/p": None, "https://example.com/p": None}
os.environ["TARGET_PRIVATE_NAMES"] = "intra.example.com, *.corp.example.net Bücher.example bad/name"
both = {u: (portal_code(u), target_rule.target_problem(u)) for u in PRIVATE}
del os.environ["TARGET_PRIVATE_NAMES"]
check("targets: TARGET_PRIVATE_NAMES: each name and every name under it refused by both rules (urlHost), others not",
      all(p == PRIVATE[u] and (None if a is None else "link." + a) == PRIVATE[u] for u, (p, a) in both.items()), both)
check("targets: …a value that is not a host name ignored; without the variable those names are public again",
      portal_gs1.private_names() == () and portal_code("https://intra.example.com/p") is None
      and target_rule.target_problem("https://intra.example.com/p") is None)

# ---- Anchors and document ids (ADR 0049, finding U-004) ----
# The official API stored an anchor of any shape under an id with every "/" turned into "_", skipped the registration
# and value checks for anything but two slashes, and read every "_" back as "/": a key value with "_" came back under
# another anchor, and /8004/A/B and /8004/A_B were one document.
STORE.clear()
BAD_ANCHORS = [
    ("three slashes (a qualifier in the anchor)", "/01/09506000134352/10/ABC"),
    ("one slash", "/01"), ("no leading slash", "01/09506000134352"), ("a doubled slash", "//01/09506000134352"),
    ("an empty value", "/01/"), ("an AI that is not a primary key (17)", "/17/261231"), ("an unknown AI", "/99/X"),
    ("an AI that is not digits", "/gtin/09506000134352"), ("a space in the value", "/8004/9506000AB 12"),
    ("a character outside ASCII", "/8004/9506000ABÄ"), ("a control character", "/8004/9506000AB\x01"),
    ("a trailing slash", "/01/09506000134352/"),
]
for name, anchor in BAD_ANCHORS:
    r = post(entry(anchor))
    check(f"anchors: POST /new refuses {name} → 400 naming the anchor, nothing stored", r.status_code == 400
          and "an anchor is /AI/value" in r.get_json().get("error", "") and not STORE, r.get_data(as_text=True))
r = post(entry(None))
check("anchors: POST /new without an anchor → 400", r.status_code == 400 and not STORE, r.get_data(as_text=True))
r = post({"identificationKeyType": "01", "identificationKey": "09506000134352/10/X", "itemDescription": "x",
          "qualifierPath": "/", "responses": [{"linkType": "gs1:pip", "targetUrl": "https://example.com/p",
                                               "linkTitle": "P", "mimeType": "text/html", "ianaLanguage": "en",
                                               "defaultLinkType": True}]})
check("anchors: a v2 entry whose key has a slash → 400, nothing stored", r.status_code == 400
      and "an anchor is /AI/value" in r.get_json().get("error", "") and not STORE, r.get_data(as_text=True))
V2 = {"identificationKeyType": "01", "identificationKey": "09506000134352", "itemDescription": "x", "qualifierPath": "/",
      "responses": [{"linkType": "gs1:pip", "targetUrl": "https://example.com/p", "linkTitle": "P",
                     "mimeType": "text/html", "ianaLanguage": "en", "defaultLinkType": True}]}
r = post(V2)
check("anchors: a v2 entry with a valid key accepted", r.status_code == 201 and list(STORE) == ["01_09506000134352"],
      r.get_data(as_text=True))
STORE.clear()
r = post([entry(), entry("/01/09506000134352/21/S1")])
check("anchors: a list with one malformed anchor refused whole, naming the item", r.status_code == 400
      and r.get_json().get("error", "").startswith("Item 2: anchor") and not STORE, r.get_data(as_text=True))
r = client.post("/api/validate", json=[entry(), entry("/99/X")], headers=AUTH)
check("anchors: POST /validate names the malformed anchor", r.status_code == 200
      and [p["item"] for p in r.get_json()["problems"]] == [2], r.get_json())
check("anchors: the API's primary keys are the portal's", data_entry_logic.KEY_AIS == set(portal_gs1.PRIMARY_KEYS),
      data_entry_logic.KEY_AIS ^ set(portal_gs1.PRIMARY_KEYS))

GIAI = "/8004/9506000AB_12"
r = post(entry(GIAI))
check("anchors: a key value with '_' accepted, stored under one id", r.status_code == 201
      and list(STORE) == ["8004_9506000AB_12"], (r.get_data(as_text=True), list(STORE)))
r = client.get("/api/8004/9506000AB_12", headers=AUTH)
check("anchors: …read back under its own anchor (the official code answered /8004/9506000AB/12)", r.status_code == 200
      and [e["anchor"] for e in r.get_json()["data"]] == [GIAI], r.get_json())
lines = client.get("/api/summary", headers=AUTH).get_json().get("data", [])
check("anchors: …listed in /summary under its own anchor", [l["anchor"] for l in lines] == [GIAI], lines)
db.read_index = lambda: {"response_status": 200, "data": list(STORE)}
r = client.get("/api/index", headers=AUTH)
check("anchors: …and in /index", r.get_json().get("data") == [GIAI], r.get_json())
r = client.put("/api/8004/9506000AB_12", json={"itemDescription": "renamed"}, headers=AUTH)
data = client.get("/api/8004/9506000AB_12", headers=AUTH).get_json()["data"]
check("anchors: …changed by PUT (its anchor passes the rule)", r.status_code == 200
      and [e["itemDescription"] for e in data] == ["renamed"], (r.get_data(as_text=True), data))
before = copy.deepcopy(STORE)
for method in ("get", "put", "delete"):
    r = getattr(client, method)("/api/8004_9506000AB/12", json={"itemDescription": "x"} if method == "put" else None,
                                headers=AUTH)
    check(f"anchors: {method.upper()} /api/8004_9506000AB/12 (an AI part with '_') → 400, not the document of "
          f"{GIAI}", r.status_code == 400 and STORE == before, (r.status_code, r.get_data(as_text=True)[:120]))
r = client.get("/api/8004/9506000AB/12", headers=AUTH)
check("anchors: GET of a path with more segments → 400, not the document of " + GIAI, r.status_code == 400
      and "9506000AB_12" not in r.get_data(as_text=True), r.get_data(as_text=True)[:200])
check("anchors: an anchor's document id and back, one to one",
      data_entry_logic.convert_path_to_document_id(GIAI) == "8004_9506000AB_12"
      and data_entry_logic.document_id_to_anchor("8004_9506000AB_12") == GIAI)
try:
    data_entry_logic.convert_path_to_document_id("/8004/9506000AB/12")
    check("anchors: no document id for /8004/9506000AB/12 (the official code gave it the id of " + GIAI + ")", False)
except ValueError:
    check("anchors: no document id for /8004/9506000AB/12 (the official code gave it the id of " + GIAI + ")", True)

# documents written by the official code from anchors of other shapes: readable and removable, never written again
STORE["01_09506000134352_10_X"] = {"_id": "01_09506000134352_10_X", "defaultLinktype": "gs1:pip",
                                   "data": copy.deepcopy(STORE["8004_9506000AB_12"]["data"])}
STORE["gtin_1"] = {"_id": "gtin_1", "defaultLinktype": "gs1:pip", "data": copy.deepcopy(STORE["8004_9506000AB_12"]["data"])}
lines = client.get("/api/summary", headers=AUTH).get_json().get("data", [])
check("anchors: an old document of another shape listed in /summary under the anchor its id now reads",
      sorted(l["anchor"] for l in lines) == sorted([GIAI, "/01/09506000134352_10_X", "/gtin/1"]), lines)
old = copy.deepcopy(STORE["gtin_1"])
r = client.put("/api/gtin/1", json={"itemDescription": "x"}, headers=AUTH)
check("anchors: …PUT of an old document whose anchor breaks the rule → 400, unchanged", r.status_code == 400
      and "an anchor is /AI/value" in r.get_json().get("error", "") and STORE["gtin_1"] == old, r.get_data(as_text=True))
r = client.delete("/api/gtin/1", headers=AUTH)
check("anchors: …DELETE of it removes it", r.status_code == 200 and "gtin_1" not in STORE, r.get_data(as_text=True))

# ---- Error answers without the exception's text (ADR 0050, finding U-006) ----
import ast  # noqa: E402
import logging  # noqa: E402

SECRET = "db-host.internal:27017 (secret detail)"


def answers_from_exception(folder):
    """Every answer built from an exception's text (the official code answered 'Database error: ' + str(e) and the like):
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

    def text(self):
        return "\n".join(self.lines)


def secret_free(answer):
    return SECRET not in json.dumps(answer) and "secret detail" not in json.dumps(answer)


found = answers_from_exception(os.path.join("data_entry_server", "src"))
check("error answers: no answer of the data entry API built from an exception's text", not found, found)
log = LogLines()
logging.getLogger().addHandler(log)
real_read = db.read_document


def failing_read(document_id):
    raise RuntimeError(SECRET)


db.read_document = failing_read
requests = {"POST /new": lambda: post(entry(qualifiers=[{"10": "E1"}])),
            "PUT": lambda: client.put("/api/01/09506000134352", json={"itemDescription": "y"}, headers=AUTH),
            "DELETE of links": lambda: client.delete("/api/01/09506000134352", json={"links": PIP}, headers=AUTH),
            "DELETE of a record": lambda: client.delete("/api/01/09506000134352", headers=AUTH,
                                                        json={"removeRecord": True, "qualifiers": [{"10": "E1"}]})}
for name, send in requests.items():
    log.lines.clear()
    r = send()
    check(f"error answers: {name} on a failure → 500 with a fixed text, not the exception's",
          r.status_code == 500 and secret_free(r.get_data(as_text=True)) and "log" in r.get_json().get("error", ""),
          (r.status_code, r.get_data(as_text=True)[:200]))
    check(f"error answers: …the exception's text and its traceback in the service's log ({name})",
          SECRET in log.text() and "Traceback" in log.text(), log.text()[-300:])
db.read_document = real_read
real_write = db.create_document
db.create_document = failing_read
log.lines.clear()
r = post(entry("/01/09521234000099"))
db.create_document = real_write
check("error answers: POST /new whose write fails → 500 with a fixed text, the traceback in the service's log",
      r.status_code == 500 and secret_free(r.get_data(as_text=True)) and SECRET in log.text()
      and "Traceback" in log.text(), (r.status_code, r.get_data(as_text=True)[:200], log.text()[-300:]))
real_create = data_entry_logic.create_document
data_entry_logic.create_document = failing_read
r = post(entry())
data_entry_logic.create_document = real_create
check("error answers: a failure outside the data entry logic (the route's own abort) → 500 without the text",
      r.status_code == 500 and secret_free(r.get_data(as_text=True)), (r.status_code, r.get_data(as_text=True)[:200]))
r = client.post("/api/new", data="5", content_type="application/json", headers=AUTH)
check("error answers: a body neither an object nor a list → 400 that does not repeat the body",
      r.status_code == 400 and not r.get_json().get("error", "").rstrip().endswith("5"), r.get_data(as_text=True))
if mongomock:
    from pymongo import errors as pymongo_errors  # noqa: E402
    from bson import errors as bson_errors  # noqa: E402

    class FailingCollection:
        """A database that fails every operation with a message naming its host, as PyMongo's errors do."""
        def __init__(self, error=pymongo_errors.ServerSelectionTimeoutError):
            self.error = error

        def _fail(self, *args, **kwargs):
            raise self.error(SECRET)
        find_one = insert_one = find = replace_one = delete_one = _fail

    log.lines.clear()
    real_db._resolver_collection = FailingCollection()
    layer = {"create": real_db.create_document({"_id": "01_1", "data": [{}]}),
             "read": real_db.read_document("/01/1"), "index": real_db.read_index(),
             "summary": real_db.read_all_documents(), "conditional write":
             real_db.write_document_if_unchanged({"_id": "01_1", "data": [{}]}, {"_id": "01_1", "data": []}),
             "delete": real_db.delete_document("/01/1")}
    check("database layer: a database that fails → 500 with a fixed text in every operation, never its message",
          all(a["response_status"] == 500 and secret_free(a) for a in layer.values()), layer)
    check("database layer: …its message in the log, once per operation", log.text().count(SECRET) >= 6,
          log.text()[-400:])
    real_db._resolver_collection = FailingCollection(bson_errors.InvalidId)
    invalid = [real_db.read_document("/01/1"), real_db.read_index(), real_db.delete_document("/01/1")]
    check("database layer: an invalid id → 400 with a fixed text", all(a["response_status"] == 400 and secret_free(a)
                                                                         for a in invalid), invalid)
    duplicate = FailingCollection(pymongo_errors.DuplicateKeyError)
    duplicate.find_one = lambda *a, **k: None
    real_db._resolver_collection = duplicate
    twice = real_db.create_document({"_id": "01_1", "data": [{}]})
    check("database layer: a document written in between (duplicate key) → 409 naming the document, not the index",
          twice["response_status"] == 409 and "01_1" in twice["error"] and secret_free(twice), twice)
    real_db._resolver_collection = coll
logging.getLogger().removeHandler(log)

# ---- The browser's rules (ADR 0038, finding F-021) ----
r = client.get("/api/docs")
csp = r.headers.get("Content-Security-Policy", "")
check("CSP: the Swagger UI calls and loads nothing outside this origin, and nothing frames it",
      "default-src 'self'" in csp and "connect-src 'self'" in csp and "frame-ancestors 'none'" in csp
      and "object-src 'none'" in csp and "base-uri 'none'" in csp and "https:" not in csp, csp)
check("…no type guessed", r.headers.get("X-Content-Type-Options") == "nosniff", dict(r.headers))
for path, headers in [("/api/index", AUTH), ("/api/swagger.json", {}), ("/api/heartbeat", {})]:
    r = client.get(path, headers=headers)
    check(f"CSP: GET {path} may load nothing", r.headers.get("Content-Security-Policy") ==
          "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
          and r.headers.get("X-Content-Type-Options") == "nosniff", (r.status_code, r.headers.get("Content-Security-Policy")))
try:
    import threading
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, client.application, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        refused = []
        page.on("console", lambda m: refused.append(m.text) if "Content Security Policy" in m.text else None)
        page.goto(f"http://127.0.0.1:{server.server_port}/api/docs")
        page.wait_for_selector(".swagger-ui .info .title", timeout=15000)
        check("Chromium: the Swagger UI starts under its policy and reads the description",
              "GS1 Resolver Community Edition API" in page.inner_text(".swagger-ui .info .title")
              and page.locator(".opblock-tag").count() > 0, page.inner_text(".swagger-ui .info"))
        check("Chromium: the policy refused nothing on the Swagger UI", not refused, refused[:3])
        browser.close()
    server.shutdown()
except Exception as exc:  # noqa: BLE001  (a browser that cannot start is a failure, not a skip)
    check("Chromium: the Swagger UI under its policy", False, repr(exc))

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
