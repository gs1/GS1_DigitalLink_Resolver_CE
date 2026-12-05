# ADR 0071 — Phase 2 of the security assessment: an authorisation matrix, fuzzing of the resolver's paths, a second pass over the findings

| | |
|---|---|
| Status | **Accepted** (4 December 2026) |
| Backlog item | 10.2, phase 2 of the security assessment ([ADR 0020](0020-security-assessment.md) §2.1); gap G-22, threats T-T1 and T-R1 of the [threat model](../threat-model.md), whose section 10 describes the two programs |
| Decided by | the owner's decision of 4 December 2026 (order *a*: the name, then 10.2, then release 3.5.0, then the pull request to GS1), the owner away: the recommended option taken at each point of section 4 — three parts, each its own delivery (the matrix, the fuzzing, the second pass); the matrix's expectations as one access class per route, each actor's answer derived from it; the fuzzing driven by a seeded generator of the project's own, with no new dependency |
| Amends | [ADR 0020](0020-security-assessment.md) §2.1 (what phase 2 delivers and in which order) |

## 1. Context

Phase 1 reviewed the code by area and every finding of the private register was fixed with a development test that
fails before its fix (ADR 0020 §2.4); the residuals were done or accepted (ADR 0069). Those tests prove each finding
gone. They do not prove that the controls hold on routes and inputs nobody thought of, nor that the next route keeps
them: the portal answers 119 route-and-method pairs, every one written with the feature it serves, and each decides for
itself which decorator it carries and whether it checks the record's, the user's or the domain's owner. The threat
model names the consequence (T-T1): the data entry API hands every organisation's records to the portal, and each
caller filters; one missed filter shows everything. Its section 10 planned two permanent programs for phase 2 — an
authorisation matrix of every route, role and organisation, and a fuzzer of the resolver's path parser — and ADR 0020
asked for a second, independent pass that tries to refute each finding.

## 2. Decision

1. **Three parts, in this order, each its own delivery** (one topic per commit, as every change):
   - **A — the authorisation matrix**, `dev-tests/portal/test_authz_matrix.py` (group `portal`);
   - **B — the fuzzing of the resolver's paths**, `dev-tests/resolver/test_fuzz_paths.py` (group `resolver`), then, in
     a later delivery, the same generator fed to the portal's and the data entry API's validators to find the values
     one of the three accepts and another refuses;
   - **C — the second pass**: each finding of the register (F-001 to F-033, U-001 to U-006) attacked again by another
     path than the one its test covers; a fix that holds is noted in the register, one that does not is a new finding.
2. **What the matrix asserts.**
   - *Completeness*: the program reads the portal's every rule (`app.url_map`, the tenant API included); a route and
     method with no row in its expectations, or a row with no route, fails it. A new route cannot be forgotten.
   - *The gate*: each row names its route's **gates**, in the order the route applies them — `public`, `page` (a
     page that sends the signed-out to the sign-in page), `session` (any signed-in account; the temporary password's
     gate applies except to the calls it allows), `editor` (the request's role at least editor), `admin` (the
     account's role administrator), `server` (a server administrator), `no-support` (not during support access),
     `key:<scope>` (an API key with that scope). Each actor's expected answer is derived from the class: the anonymous caller gets 401 (`auth.required`,
     or `api.keyMissing` on the tenant API), an account with a temporary password 403 `password.mustChange`, a role
     below the class 403 `access.role`, an organisation's administrator on a server route 403 `access.serverAdmin`, a
     key without the scope 403 `api.scope`; an actor the class admits is never refused with one of those codes (a body
     the view then refuses, 400, 404 or 422, or an owner check's 403, still passed the gate). The program reads
     behaviour, never the decorators.
   - *The organisations*: every route that takes an object of an organisation — a record, a user, an API key, a
     domain, a brand, a single sign-on scope, a job token, an organisation's id, a session — is called by each actor
     with the **other** organisation's object as well as its own. The other's object is refused (the row says 403,
     404 or 422); no identifier of the other organisation (its id, name, prefixes, keys of its records, user names,
     e-mail addresses, key ids, domain names) appears in any answer, lists included; and its state — records, users,
     keys, domains, brands, single sign-on settings, limits and settings — is identical before and after the sweep.
   - *The actors* (threat model §10.2): two organisations and the operator, each with a reader, an editor and an
     administrator; a user limited to one prefix; a server administrator outside and inside support access; a disabled
     user; a user with a temporary password; API keys of each scope, with and without prefixes; the anonymous caller.
3. **What the fuzzing asserts** (threat model §10.3), on the resolver in process with the real GS1 Barcode Syntax
   Engine and records authored by the real data entry code: never a 500; a redirect's target is one of the registered
   targets of that key (with the request's own query string) on the registered host; the level that answers is the
   most specific registered level that matches exactly; the same request always gives the same answer; no answer
   carries another key's data; each request's cost is bounded. Inputs: paths built from GS1 Digital Link's grammar
   (keys, qualifiers in every order, percent-encoding of every character of GS1's character sets 82 and 39, doubled
   and encoded slashes, empty segments, very long values), compressed and EPC forms, query strings, `Host`, `Accept`
   and `Accept-Language`, against a fixed set of records with template records and every qualifier level.
4. **Reproducible, with a longer run on demand.** The generator is seeded: the CI runs a fixed seed and a number of
   cases that fits the group's time; `FUZZ_SEED` and `FUZZ_CASES` give another seed or a longer run, and a failure
   prints the seed and the case that reproduce it.
5. **Findings follow ADR 0020.** Anything the matrix, the fuzzing or the second pass finds goes into the private
   register first and is fixed with its test (the program that found it, or a narrower check) before any public
   document describes it; the public record gains its row with the fix (ADR 0055). A program never ships with a check
   that fails: the delivery that adds the check carries the fix.
6. **Mutation checks**, as for every program: a decorator removed, an owner check removed, a list's filter removed,
   a redirect target changed — each makes the program fail.

## 3. Design

- **The matrix's table**: one row per route and method — the access class, the kind of object it takes and where (path,
  query, body), the answer expected for the other organisation's object, and a function that builds the request for an
  actor and a target. Calls that end the caller's session (sign-out, a password change, *end other sessions*) or remove
  an object (a user, a key, a domain, a brand, a single sign-on scope, an organisation) use objects made for the purpose,
  and an actor whose session ended signs in again before its next call. The sweep against the other organisation runs
  first; then every route is called by every actor with objects of its own scope, or with none that exist, so that
  the gate decides and nothing of another scope is touched.
- **The harness**: the portal through Flask's test client with mongomock and the in-memory stand-in for the data entry
  API (`mock_data_entry.py`), as `test_tenants.py`; the CI's *database* job keeps running MongoDB for the store itself.
- **The fuzzer's harness**: the resolver through Flask's test client as in `test_resolver.py`; the engine's library in
  the process (`gs1_syntax.py`), so a case costs microseconds; compressed links through the toolkit's processes.
- **Documents**: the developer guide's list of programs and counts, `dev-tests/README.md`, `features.md`'s *Checks*,
  the test inventory; the threat model's G-22 and section 10 say what each part covers once it is delivered.

## 4. Options considered

| Point | Chosen (recommended) | Not chosen |
|---|---|---|
| Delivery | three parts, one delivery each, the matrix first (T-T1 is the threat with the widest consequence) | one delivery for all of phase 2 (too large to review; nothing delivered until the end) |
| The matrix's expectations | one access class per route, each actor's answer derived from it | a status written for every route × actor cell (about 1,800 cells to keep by hand; a mistake in one hides in the bulk); expectations read from the decorators (tests the declarations, not the behaviour) |
| The fuzzer's generator | a seeded generator of the project's own, from GS1 Digital Link's grammar, with no new dependency | Hypothesis (a new test dependency to lock and keep; its shrinking matters less when the generator prints the case); a coverage-guided fuzzer such as Atheris (native builds, not reproducible in the time of a CI job) |
| Where the fuzzer runs | in the resolver's process, with the real engine | against a running composition (Docker is not reachable in the sandbox; the nginx-level paths stay with `dev-tests/home`) |
| The second pass | after the two programs, finding by finding, its results in the private register | before the programs (the programs give it a base to work from) |

## 5. Consequences

- A new route must say who may call it before any test passes: the table is the one place where the access of every
  route is written, and the program proves it holds.
- The portal group takes longer (the matrix makes a few thousand calls against mongomock); the resolver group runs a
  fixed number of fuzz cases. A longer fuzz run is a command away when the parser changes.
- The programs prove the absence of the failures they look for, on the inputs they try; they do not replace the
  independent penetration test before production (ADR 0020, phase 4).

## 6. Delivery and findings

- **A — the matrix** (`4cebd20`): 284 checks over 120 routes and methods; 19 mutations, all caught. It found nothing.
- **B — the fuzzing** (this delivery): `dev-tests/resolver/test_fuzz_paths.py`, 3,000 cases by default; 8 mutations,
  all caught. The requests reach the resolver as the installation's proxy passes them on — the URI as received in
  `RAW_URI`, `Host` the upstream's name, the public name in `X-Forwarded-Host` — so that an answer naming the
  upstream is seen. It found **F-034**: a path with repeated slashes in the key or at its end (`//01/<GTIN>`,
  `/01//<GTIN>`, `/01/<GTIN>//`) was answered by Werkzeug's routing with a 308 to the same path, built from the
  request's scheme and `Host`: behind the proxy, `http://resolver-web/api/01/<GTIN>`, a name that exists only inside
  the containers' network, so the scan led nowhere; and the redirect decoded a `%2F` inside a value. Repeated slashes
  in the qualifiers were already read as nothing. *Fixed* (deliberate change to the official code): the resolver reads
  repeated slashes as one before routing (`CollapsedSlashes` in `web_server/src/__init__.py`, in the path and the raw
  URI, inside the time budget and outside the domains' middleware), and Werkzeug's merging of slashes is off, so no
  redirect is built from the request's `Host`. Checks: the fuzzing program's, and one in `test_domains_resolver.py`
  for an organisation's domain with a stem; both fail before the fix.
- **B, continued — the validators compared** (this delivery): `dev-tests/resolver/test_validators_compared.py`, a new
  program rather than a part of the fuzzer, because its harness is another (the portal's module, the data entry API's
  checks and the resolver, values rather than requests); the generator moved to `dev-tests/resolver/fuzz_gs1.py`,
  shared by both, the fuzzer's cases unchanged. 2,500 cases by default over the sixteen keys: what the portal accepts
  the data entry API stores and the resolver resolves; what the data entry API stores the resolver resolves; the
  resolver accepts a GS1 Digital Link exactly when the engine accepts it whole; every other difference between the
  validators is one of a list in the program, each with its reason (the portal's normalisation of what people type,
  its narrower character sets, a GTIN-13 read as GTIN-14 by the resolver, a `/` that GS1's set 82 allows and the data
  entry API's anchors do not), and each listed difference must still occur. The data entry API asks the engine through
  the toolkit's script; the program asks the same engine in the process and compares the two on a sample. 11
  mutations of the three validators, all caught but one that a second defence also covers (caught by
  `test_data_entry_api.py`). It found four:
  - **F-035**: a value of a qualifier holding a NUL made the data entry API answer 500 (the toolkit's script cannot be
    given it as an argument). *Fixed*: control characters in a qualifier's value are refused with the registration
    rules, and an argument the script cannot be given is a refusal.
  - **F-036**: the resolver checked a key's value without the slashes at its end, but looked it up with them, so
    `/01/<GTIN>%2F` was answered as an unknown key (forwarding rules, the resolver of last resort) instead of 400.
    *Fixed*: only the slash before the AI is removed (`web_logic._encoded_identifier`).
  - **F-037**: the element string the data entry API builds for the engine gave a meaning to a value ending in `\`
    (it escaped the next AI's bracket) or `|` (dropped before it): the engine checked another reading, and the API
    stored a value no request could resolve. *Fixed*: a value with a character outside GS1's sets 82 and 39 is refused
    before the element string is built.
  - **F-038**: the same in the portal's QR code data attributes — `99` ending in `\` before `17` gave a code without the
    expiry date while its printed lines showed it — and a character that is not ASCII made the engine's binding fail
    on its own error markup (500). *Fixed*: such a value is refused, in the engine's words and with its markup, before
    the element string is built (`syntax.Engine.digital_link`).
- **C — the second pass** (this delivery): every finding, F-001 to F-038 and U-001 to U-006, attacked again by a path
  other than the one its own test covers, grouped by area — the resolver (other spellings of what a request names,
  each database read failing in turn, the real PyMongo with nothing listening, `HEAD` and `OPTIONS`, every form of
  `X-Forwarded-Host`), data entry and integrity (the official data entry API's other fields and routes, path variants
  on the real nginx, other content types and encodings of a body, what IDNA does to a target's host, the label's
  other symbol), authentication and sessions (user names in other cases, the answers to an existing and a missing
  name, the e-mail addresses single sign-on matches), requests the server makes, domains, availability and the
  journal, and the infrastructure (every kind of the resolver's answers for the browser's rules). Thirty-eight held;
  each is a line in the private register. Six did not, and gave four new findings, each fixed here with checks that
  fail without its fix (10 mutations, all caught):
  - **F-039** (F-003, F-010): the resolver finds a link type in a record without regard to case, but the strict mode
    and the choice offered to a browser compared the safety-critical terms exactly, so `linkType=gs1:recallstatus`
    for a batch with no record was answered by the product's recall status despite the strict mode, and
    `linkType=gs1:EPIL` in a browser was redirected instead of offered the choice. *Fixed*: the terms compared without
    regard to case (`resolution.safety_term()`, used by `applies()` and by `web_logic._handle_link_type()`).
  - **F-040** (F-038): the label's GS1 DataMatrix was built from its human-readable lines with parentheses as the AI
    delimiters, so a `(` inside a data attribute — GS1's set 82 has it, and the engine and the QR code read the value
    whole — opened another AI in the symbol: `99 = x(17)261231` carried an expiry date nobody set. *Fixed*: the symbol
    is built from the (AI, value) pairs with square brackets, which neither set 82 nor set 39 holds.
  - **F-041** (F-020, U-003): both target rules accepted, in a host, characters that IDNA maps to nothing (Unicode's
    default-ignorable code points, such as the variation selectors), and a browser — and the resolver, writing the
    host in Punycode — read the host without them: `https://127.0.0.1` followed by U+FE00 reached `127.0.0.1`.
    *Fixed*: those characters refused anywhere in a target by both rules (`link.urlChars`), and in a host by the
    portal's host rule, which forwarding and the lists of hosts use.
  - **F-042** (F-035): a NUL in a link type, which becomes a field name of the stored document, made the database
    refuse the document and the data entry API answer 500. *Fixed*: a link type must be printable ASCII without
    spaces (400 naming it).

