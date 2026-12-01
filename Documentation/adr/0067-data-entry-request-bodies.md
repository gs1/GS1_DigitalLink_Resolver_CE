# ADR 0067 — The data entry API's request bodies checked before the logic

| | |
|---|---|
| Status | **Accepted** (1 December 2026) |
| Backlog item | 10.1, the security assessment ([ADR 0020](0020-security-assessment.md)); residual (2) of finding F-023 ([ADR 0040](0040-request-bodies.md) §4), code from the official project |
| Decided by | the owner's standing instruction for the assessment's residuals (every residual, one per delivery, in the proposed order), the owner away: the recommended option taken — one check of the kind of every field of a body, in a module of the data entry API, before its logic; the resolver's web server, which reads no body, proved by a sweep. Not taken: a catch-all turning a `TypeError` into 400 (it hides the API's own faults, which ADR 0050 logs); a JSON Schema per route (a second description of the same fields, with a dependency the image does not have) |
| Amends | the official data entry API's handlers; closes residual (2) of ADR 0040 |

## 1. Context

ADR 0040 checks every JSON body the portal receives before its route. The resolver's web server and the official
data entry API were not swept (finding F-023, residual 2). A sweep of the data entry API — every place of a valid
body for each write route (`POST /new` with one entry, a list and a v2 entry; `POST /validate`; `PUT`; both
`DELETE`s) replaced by 18 values of every kind, 2,086 requests — found 148 answered 500: a link type without its
prefix (`pip` for `gs1:pip`, read as `split(':')[1]`), `links` or a link that is not a list or an object, `hreflang`
that is not a list, `qualifiers` that are `null`, an entry of a list that is a number. The API's own exception
handling (ADR 0050) gave a fixed text, but a client error is not a server failure: the client is not told what to
correct, and the operator's log fills with tracebacks. The same sweep found a valid Resolver CE v2 entry refused: two
languages for one link made the converter read the Global Office format's `language` field ("Missing key during
conversion"). The resolver's web server answers `GET` only; nothing there reads a body.

## 2. Decision

- `data_entry_server/src/bodies.py`: `problem(body, kind)` checks the kind of each field the logic reads and gives
  the first that does not have it, naming its place (`links[2].hreflang must be a list of texts`, `[0] must be an
  object`, `defaultLinktype is required`); `_json_body(kind=…)` answers it 400 `{"response_status": 400, "error"}`
  before the logic, for `POST /new` and `/validate` (`entries`: a v3 entry, a v2 entry, or a list of them), `PUT`
  (`put`) and `DELETE` (`delete`).
- Kinds only: what the values may be (keys, qualifiers allowed, targets, languages) stays with the logic, which
  answers with its own messages — a target (`href`, `targetUrl`) with the target rule (ADR 0048), which names the
  link; a record's removal (`removeRecord`) with its route (ADR 0023). Fields the logic cannot do without are required
  (`anchor`, `defaultLinktype`, `links`; a link's `linktype` and `title`; a v2 entry's key, description, responses and
  each response's link type, title, media type and language). Fields the API does not read are ignored, as before.
- `_convert_v2_to_v3()` merges a second language of a link from the language of either format.
- The resolver's web server is unchanged: a write method on any of its routes is refused 405 by the framework, and a
  `GET`'s body is never read.

## 3. Consequences

- No body sent to the data entry API is answered 500 any more for its shape; the client is told which field to
  correct. A client that sent a link type without its prefix, or a `title` that is not a text, now gets 400 instead of
  500; nothing such a request sent was ever stored.
- A Resolver CE v2 entry with two languages for one link is accepted, as the format intends (recorded in the
  CHANGELOG as a deliberate change of the official behaviour).
- Residuals: query strings and path parameters are not part of the check (as in ADR 0040); a field the API does not
  read is not checked, and a future use of one must add it here (the sweep, seeded with the route's valid body, would
  show it).

## 4. Delivery

`data_entry_server/src/bodies.py` (new), `data_entry_namespace.py` (`_json_body(kind)`), `data_entry_logic.py`
(`_convert_v2_to_v3()`). Tests: `dev-tests/resolver/test_data_entry_bodies.py` (new: bodies that are not JSON or
not objects on every write route; each field of another kind named; the sweep of every place of every route's valid
body by 18 values, never 500 and every refusal saying why; a removal and a target keeping their refusals; the v2
entry with two languages) and `test_resolver.py` (a write method with any body on every route of the web server, 405;
every route `GET` only; a `GET` with a malformed body answered as without one); 10 mutations, all caught.
