# History of the Expansion Pack

How the GS1 Digital Link Resolver CE — Expansion Pack grew from the official GS1 Resolver CE v3, session
by session, with the decisions taken on the way and why. The day-by-day list of changes is in
[extensions/CHANGELOG.md](extensions/CHANGELOG.md); what each feature does today is in
[features.md](features.md).

The work was done in six working sessions between 22 September and 2 October 2026, against a staging
installation of the resolver run by the maintainer. Every increment was tested on that installation before
the next one started.

## Timeline

| Session | Dates (2026) | Delivery | Result |
|---|---|---|---|
| 0 — starting point | March | official commit `bf885fd` | GS1 Resolver CE v3, data entry by JSON API only |
| 1 — portal 1.0.0 | until 23 Sep | zip package with a patch for the official code | portal for GTINs and batches, conformance fixes, labels, backup |
| 2 — the fork | 25–29 Sep | 21 commits, `d51e398` → `7e7a62a` | fork with git history, installer, every key and qualifier, spreadsheets, link checker, governance |
| 3 — Expansion Pack | 29–30 Sep | 22 commits, `d4e5584` → `cf5ce10` | special characters, data attributes, QR options, new editor layout, other records of a key |
| 4 — search and documentation | 30 Sep – 1 Oct | `f4f3071` and the documentation commits | filters by key type and qualifier, code search, user guide, feature list, this history, developer guide, docstrings, Portuguese version |
| 5 — conformance review and 2.5.9 | 1 Oct | `324d85b` → `db8e342` and the documentation commits | clause-by-clause conformance review, registration model of Resolver 2.5.9 (informative batch and variant of a serial number), a default link above every record, resolution fixes (item 1.5) |
| 6 — EPC binary strings | 2 Oct | `51a0da8` → `4b9a7be` and the documentation commits | `/eh…` and `/ex…` decompressed for every EPC scheme with a GS1 Digital Link (item 1.6), from the TDT 2.2 artefacts and TDS 2.3; the proxy's upstream name fixed (every resolution through nginx had been a 500 since 1.5); four more candidate errata; confirmed on staging |
| 7 — GS1's resolver test suite | 2 Oct | `bc573c4` → `386a8c3` | GS1's own suite passes on staging (31 of 31), link types published in `https://ref.gs1.org/voc/` (F22), erratum E12, open backlog in the README |
| 8 — backlog, quick wins, CI | 13 Oct | `bc1c86b`, `1a1ca59`, `d68a883` and the documentation commits | backlog reordered around tenants, e-mail, API keys and custom domains; 30-minute idle session with a warning and a 12-hour limit; syntax box removed from the home page; community notice; development tests through pytest and on GitHub Actions |
| 9 — architecture for scale | 13 Oct | ADR 0001, then three code deliveries (`d783f3d`, `a072e9d`, `20f3304`) and the documentation commits | item 2.3: the portal's state in MongoDB, background jobs in a worker service, replicas of every stateless service behind a proxy that finds them by itself; gunicorn in every web service; nginx 1.30 |
| 10 — tenants | 13 Oct | ADR 0002, then two code deliveries (`1590b7e`, `675b6ca`), the documentation commit and a fix (`7c10048`) | item 2.4: organisations that own GS1 Company Prefixes, the server administrator, support access, an audit trail per organisation, an e-mail address per user |
| 11 — one source for the GS1 rules | 13 Oct | ADR 0003, then three code deliveries (`8e3d9c7`, `6f6ce19`, `e7c5a6d`) and the documentation commit | item 2.5: one engine release for every service, keys, qualifiers and formats from the GS1 Barcode Syntax Dictionary, the engine's messages translated, a weekly update check |
| 12 — e-mail and the tenant API | 14 Oct | ADRs 0004 and 0005, an installer fix (`f3d127d`), four code deliveries (`03c924b`, `fbe86f0`, `bb0b496`, `c469f29`) and two documentation commits | item 3.1: mail through an authenticated relay, invitations, password recovery by single-use link, security notices and notices of finished jobs with per-user preferences; item 3.2: a versioned API for organisations' systems with API keys |
| 13 — the request log | 14 Oct | ADR 0006, two code deliveries (`d633fcb`, `7b8967a`) and the documentation commit | item 4.1: every resolution request recorded by the resolver without personal data, daily counts per key, a Requests screen, the tenant API's calls recorded |

At the end of session 4 the fork changes or adds 70 files of the official project (about 16,000 lines
added) and is covered by 739 checks in the development tests, plus the installer test.

## Session 0 — the official project

GS1 Resolver Community Edition v3 (official commit `bf885fdf4888f0395229478bf6b50342c1f761a8`, March 2026):
a Python resolver (`web_server`), a data entry API (`data_entry_server`), MongoDB and an nginx front end,
run with Docker Compose. Records are entered by sending Resolver CE v3 JSON documents with a bearer token,
which needs technical knowledge, and running the GS1 conformance test suite against an installation
showed several defects (see session 1).

## Session 1 — a portal for non-technical users (version 1.0.0)

**Goal.** Let people who are not developers register where a product's QR code leads, and fix the
conformance defects found in the resolver.

**Architecture chosen.** A new service, `portal-service` (Flask behind gunicorn), serves the pages *and*
talks to the data entry API on the server side. The API token never reaches the browser, and the portal
chooses the safe sequence of API calls — the API appends on `POST /new`, merges on `PUT` and deletes whole
documents on `DELETE`, so a naive form would duplicate or lose targets. This "back end for the front end"
has remained the core of the design.

**Delivered** as a zip package (portal, `gs1br-resolver.patch` for the official code, Compose override,
description file, backup script, tests, `SHA256SUMS`), installed on the staging server and reported working
on 23 September as checkpoint 1.0.0:

- three-step form: GTIN with check-digit feedback and an optional batch/lot, description, targets with
  link type, language, default target and per-target query-string forwarding (`fwqs`);
- QR code labels (PNG, SVG in millimetres) following the *QR Codes powered by GS1* dimensions, with an
  optional branding mark (later removed);
- Brazilian Portuguese and British English, switched live, with message codes translated in the browser
  and the choice shared with the resolver's pages through a cookie;
- sign-in with session cookie, lockout after five failures, password change ending other sessions;
- resolver fixes: walk-up from an unknown batch to the GTIN, trailing slash, every `linkType` form,
  404 for a missing link type, RFC 9264 linkset valid against GS1's schema, JSON-LD context header,
  `fwqs`, HTML pages for browsers;
- a description file with the real resolver root, ports 8080 and 27017 bound to 127.0.0.1, daily MongoDB
  backup;
- development tests: 53 resolver checks and 16 portal checks in a real browser.

**Learnt during installation.** `FQDN` must hold a bare domain (a value with `https://` produced
`https://https://…` in linksets); Docker publishes ports past the host firewall, so ports must be bound to
127.0.0.1 behind a TLS proxy; restoring files for a patch must come from `HEAD` and not from the git index,
which held an already-patched copy.

**Left open.** Rotation of development secrets, a recorded run of the conformance suite, an off-server
backup copy, and a list of improvements: record list, spreadsheets, link checker, serial numbers and
variants, roles and prefixes, history and audit.

## Session 2 — the fork and the big features

**From patch to fork.** Carrying a patch over an untouched upstream checkout was fragile. The work moved
to a fork of the official repository on GitHub (branch `gs1br/develop`, made the default branch) — the
maintainer's first GitHub project. Every increment is delivered as a git bundle that the maintainer pulls
on a workstation and pushes, and the server follows with `git pull && docker compose up -d --build`. The
1.0.0 contents were rewritten as seven topic commits so that each can be reviewed on its own.

| Commit | Change | Why |
|---|---|---|
| `d51e398` | `.env.example` with development defaults + optional `.env` for real values; bind-address variables | keep the official variable names, commit only safe defaults |
| `766a652` | resolver conformance fixes and HTML pages; description file from the configuration | from 1.0.0, now as a reviewable commit |
| `126f507` | the portal (first user from `PORTAL_ADMIN_*`, named configuration volume) | from 1.0.0 |
| `ec1f1d7` | home page at `/` | the root of a resolver should explain itself to a person |
| `ba0c293` | backup of the database and the portal volume | users and metadata live outside MongoDB |
| `0733a3f`, `539bab0` | development tests; extensions documentation and changelog | |
| `e11f630` | `scripts/install.sh` for Ubuntu 22.04/24.04 | a third party should install it without this history |
| `5f8c7d7` | Compose restarts the proxy when a service is recreated | nginx resolves upstream names only at start-up |
| `a49f24d` | navigation back to the home page | |
| `db56b22` | record list with search; `GET /api/summary` | one call for every record instead of one per identifier |
| `1941e75` | token on `/api/index`; `BearerAuth` in Swagger | the official `/api/index` listed every identifier publicly (a notice for the official maintainers was drafted) |
| `429dce7`, `7339e3c` | spreadsheet import/export with preview; any BCP 47 language, lot templates, every wrong row at once | bulk work; testing with records made by other tools exposed assumptions |
| `0da20ee` | link checker with SSRF guard | broken targets are the commonest fault of a resolver |
| `e181ccc` | every primary key of URI Syntax 1.7 §4.3 | the portal was GTIN-only |
| `67d40bb` | every key qualifier (§4.4, 4.6, 4.9); AI 415 + 8020 | completes the identification side of the standard |
| `f14d8c4`, `85346a3` | README for the fork with screenshots; official README kept apart | |
| `71b15f2` | governance: roles, GS1 Company Prefixes per user, users screen, record history, audit trail | needed before anyone outside the operator uses the portal |
| `7e7a62a` | GS1 branding removed from labels; AI 415 name; qualifier 235 labelled TPX | labels must not imply endorsement |

**Decisions of this session.** Validation mirrors the GS1 Barcode Syntax Engine and the tests compare the
two; alphanumeric values are limited to letters, digits, `.`, `-` (and `_` in qualifiers); ITIP is offered
without qualifier 22, which the engine refuses; the GS1 Company Prefix of an identifier is read after the
indicator digit (GTIN-14, ITIP), the extension digit (SSCC) or the filler zero (GRAI); users created before
roles are administrators; one gunicorn worker with threads, because sign-in lockout and background jobs
live in memory.

## Session 3 — "Expansion Pack": hardening and data attributes

The fork got its public name, *GS1 Digital Link Resolver CE — Expansion Pack*, and the README stopped
naming an organisation or a maintainer: third-party installations must not be associated with any GS1
organisation. The operator shown on each installation comes only from its `.env`.

| Commit | Change | Why |
|---|---|---|
| `d4e5584`, `e99fc21` | README title; credits without the maintainer | neutrality of the published project |
| `9d12f9d` | import limits per format shown in the dialog; a huge CSV cell no longer causes an error 500 | users must know the limits before uploading |
| `1b58bfd` | special characters: ASCII digits only, invisible characters removed, NFC text, safe addresses, formula protection in exports, UTF-16 import, safe logging | text copied from documents and spreadsheets carries invisible and look-alike characters |
| `3f1ff37` | installer passwords with special characters | |
| `b33def6`, `92bfb5d` | level names on the HTML linkset page; only `http(s)` targets are links | clarity; the API accepts any `href`, so `javascript:` must never become a link |
| `13dbf05` | extensions documentation rewritten for every key and qualifier | |
| `289822d` → `764e360` | operator footer removed, then restored | the operator's name was already configurable, so it could stay |
| `cc72145` | operator's name linked to `RESOLVER_ORG_URL` (`contact.hasURL`) | |
| `4b42c6f` | **data attributes** (§4.10) in QR codes, validated by the GS1 Barcode Syntax Engine 1.4.1 (C library + Python binding built in a Docker stage) | GS1's own engine instead of re-implementing hundreds of AI rules; attributes are never stored |
| `1525f82` | QR version and error correction, HRI modes, attribute combo box, show-password button | artwork needs a fixed size; the native list failed on phones |
| `1746f19` | label block under the form at every width | chosen between two mock-ups (B) |
| `e71384d` | decimal families (310n, 392n…), no limit of 10 attributes | people type `1,5 kg`, not `3103=001500` |
| `08570e4`, `cf5ce10` | other records of the same key under *Open record*; 216 Portuguese AI names; localised association errors | a GTIN with dozens of batches needs a list; names in the user's language |

Each feature with a visible layout was first shown as mock-up images produced from the real portal and
approved before implementation. Screenshots in the README are regenerated by a script, with the GS1 logo
hidden.

## Session 4 — search by key type and qualifier; documentation

| Commit | Change |
|---|---|
| `f4f3071` | record list filters by primary key type and key qualifier, with counts; a pasted GS1 Digital Link or bracketed element string finds the exact record and the related ones |
| `d11c369` | "one other record" in the singular under *Open record* |
| `52a1087` | docstrings for every function written for the fork; map of `app.js` |
| documentation | [portal user guide](portal-user-guide.md) with screenshots, [features](features.md), this history, [developer guide](developer-guide.md), documentation index, README; then all of it in Brazilian Portuguese, with screenshots in Portuguese (removed on 14 October) |

"Key attributes" in the request was read as the key qualifiers of the standard: data attributes are never
stored, so they cannot be filtered.

## Session 5 — conformance review and the registration model of 2.5.9

| Commit | Change |
|---|---|
| `324d85b`, `b2bda36` | [conformance review](conformance-review.md) of the branch against URI Syntax 1.7 and Resolver 1.2.1: 23 findings, 7 candidate errata, staging results; backlog items 1.5 (resolution fixes) and 1.6 (EPC binary) proposed |
| `61babe1` | data entry API refuses registrations against 2.5.9 and keeps `informativeQualifiers`; the resolver prefers a serial-number record to a batch record |
| `83d1ba0` | portal: the batch and variant of a serial number are informative (approach C of the mock-ups), *This record applies to*; server side of the key's own record |
| `3a49ca9` | portal: dialog offering the key's own record when saving, *Status* filter and alert, import of keys without a record, *Copy targets from…*, confirmation on *Open record* |
| `4f81234` | resolver and proxy (item 1.5): default response and `gs1:defaultLinkMulti`, choice of a link (examples 5-13), request paths checked by the engine's Digital Link parser, `%2F` in values, raw query string, 400 instead of 500, 300 as a linkset, JSON-LD in HTML, description file |
| `db8e342` | portal (item 1.5): the per-target query-string option removed; `RESOLVER_TERMS_URL` |

Decisions of the owner: the per-link option to stop forwarding the query string is to be removed (item
1.5, F14); a serial number's batch and variant stay in the database as information, not only in the QR
code, so that they can be searched, filtered and exported; the key's own record is offered, with the same
targets preselected.

## Session 6 — EPC binary strings

| Commit | Change |
|---|---|
| `51a0da8` | `epc_binary.py`: EPC binary strings decoded to GS1 Digital Link — schemes before TDS 2.0 entirely from the TDT 2.2 artefacts (now in `web_server/src/tdt/`), `+` schemes with Table F and their +AIDC data, `++` schemes with their hostname; `test_epc_binary.py` checks every vector of TDS 2.3 annex E.3 and 800 random EPCs against the `epc-tds` library |
| `b9a7631` | proxy: the upstream `resolver_web` of item 1.5 renamed `resolver-web` — Werkzeug refused the underscore in the Host header, so every resolution through nginx was a 500 on staging since 1.5; `test_home.py` now checks the Host header |
| `895c4b1` | resolver: `/eh…` and `/ex…` resolved as the decompressed GS1 Digital Link (F6, rest of F7); data attributes checked by the engine and passed on; 400 when a string does not decode |

Decisions of the owner: the decoder covers every scheme at once (classic, `+` with +AIDC data, `++`); key
qualifiers carried by a tag go to the path and data attributes to the query string passed on to the target;
the hostname inside a `++` EPC is ignored and the resolver keeps its own stem. The implementation reads the
TDT artefacts (no scheme-specific code for the classic schemes) rather than using the `epc-tds` library,
which knows only part of the classic schemes and none of TDS 2.0; `epc-tds` serves as an independent check
in the tests.

Staging (2 October, through the proxy): a registered GTIN `/01/…` → 307; the same GTIN as SGTIN-96 in
`eh` and `ex` form → 307 to the same target; an SGTIN+ with +AIDC batch 123 and expiry date → 307 to the
batch record's target with `?17=261231`; a GID-96 → 400 with its reason. The first attempt answered 500
everywhere: that is how the upstream-name defect of item 1.5 came to light.

Candidate errata found by decoding: E8 (EPCB 4.2.2), E9 (TDS 2.3 annex E.3: SSCC++ and ITIP++ headers,
SGTIN++ and DSGTIN++ hostnames, an EPC URI), E10 (TDS 2.3 Tables 14-14 and 14-15), E11 (TDT artefact of
CPI-var) — section 6 of the conformance review.

## Session 7 — GS1's resolver test suite (item 1.4)

| Commit | Change |
|---|---|
| `bc573c4` | resolver: linksets and the JSON-LD context write `gs1:` link types in `https://ref.gs1.org/voc/` (Resolver 2.14, F22); stored documents unchanged |
| `cc95d77` | `test_gs1_suite.py`: GS1's resolver test suite, its JavaScript unchanged, in Chromium against the resolver code, with a Python version of its PHP helper; seven scenarios |

The suite's code was read and run in the sandbox before the owner ran it on staging. Staging (2 October,
`ef96276`, a GTIN with a default link in Portuguese and English and instructions in both): **31 of 31
tests pass**. In the sandbox one divergence remains, which staging does not exercise: under a batch with its
own default link, the suite expects the GTIN's language variants of the default (erratum E12; the resolver
keeps the batch's default). After `bc573c4` was installed: 31 of 31 again, link types in
`https://ref.gs1.org/voc/`, and the F9-F13 checks of the conformance review all as expected (307 to the
default link, 400, 400, 307 walking up with `%2F`, query string passed on as sent). The GTIN of the usual
deployment check answered 404 at the same time: its record had been deleted on staging, and a valid GTIN
without a record is a 404 (2.4.1). The open backlog is now listed in the README.

Decisions of the owner: link types are published in `https://ref.gs1.org/voc/` (option B of F22); the
behaviour under E12 is kept and becomes an erratum and an issue for the suite.

## Session 8 — backlog reordered, quick wins (item 2.1), continuous integration (item 2.2)

| Commit | Change |
|---|---|
| `bc1c86b` | README backlog rewritten from the owner's notes of 13 October: quick wins, architecture for scale with the portal's data in MongoDB, tenants with server and tenant administrators, e-mail, a tenant API with API keys, analytics per tenant with export, the tenant's own domain in the QR code, Verified by GS1 on the landing page, a load test |
| `1a1ca59` | portal: session ends after 30 minutes without use and 12 hours after the sign-in, warning two minutes before, renewal while the user works, shared between tabs; home page without the GS1 Digital Link syntax box; community notice in the README, the documentation and the footers; `test_session.py` |
| `d68a883` | continuous integration (item 2.2): `dev-tests/test_programs.py` runs every test program through pytest, by group, with a strict mode; workflow `.github/workflows/dev-tests.yml` with five parallel jobs and a set-up action that pins every version; the empty `main.yml` removed; status badge |

After a pause from 2 to 13 October the fork, the official project and GS1's suite had not changed. The
owner's notes were assessed one by one: all were kept, some merged with existing items. The order puts the
portal's data store and tenants before the API, e-mail and analytics, because all three need to know whose
data they handle. Two notes were narrowed: the Verified by GS1 link goes on the landing page only, since the
link type `gs1:verificationService` denotes a GS1 Lightweight Messaging service, not a web page; and a
tenant's own domain answers only for that tenant's prefixes, after a DNS proof that the domain is theirs.

Decisions of the owner: the notice names no organisation ("not by GS1 or any GS1 Member Organisation");
the session ends after 30 minutes without use, with a warning two minutes before and a 12-hour limit per
sign-in, both configurable.

Building the portal's syntax engine in the sandbox: the release archive could not be downloaded there, so
the same tag was cloned with git and built with the script's steps (the script itself is unchanged).

Continuous integration (item 2.2). The owner's decisions: a thin pytest layer over the existing programs
(not a rewrite of their checks); five jobs in parallel; every job required except the portal in Chromium and
the installer, which start as informative; a status badge in the README. Before the workflow was written the
baseline was run again (`a6be2ad`: 194 and 215 checks, then every program), and the layer was proved able to
fail: a deliberate change to the link checker made two checks fail and the layer reported them. The setup
steps were also run with Python 3.12, a clean cache folder and the pinned npm versions, as on a runner: every
program passed. The installer test, which needs root, was run as an ordinary user with password-less sudo.
The run logs of GitHub Actions need a sign-in, so the first results come from the owner.
The first run (Development tests #1, on `c7ca3aa`) was green in every job in 5 minutes 42 seconds, without a
cache, and every program reported the same check counts as in the sandbox.

## Session 9 — architecture for scale and the portal's data in MongoDB (item 2.3)

The fork, the official project and GS1's suite were unchanged since session 8; the baseline passed (1,143
checks in 14 programs, as in CI). Reading the portal confirmed where its state lives and found more of it in
memory than expected (import previews, the latest full link check, the link checker's cache). It also showed
that the official resolver and data entry services run Flask's built-in server and that every Compose
service has a fixed container name, which Compose cannot scale; both are left to step 4.

The owner decided the eight points of the item, all on the recommended options: a database of the portal's
own with a least-privilege user; background jobs in a MongoDB collection run by a worker container; sign-in
failures and caches in collections with TTL indexes; the session key in `.env`; journal retention by age
per category; automatic migration at start-up; `mongomock` in the test programs plus a CI job against a
real MongoDB; four deliveries. They are recorded in
[ADR 0001](adr/0001-portal-state-in-mongodb.md) (step 1).

| Commit | Change |
|---|---|
| `f9c38a2` | docs: the "How the main areas evolved" heading restored in both histories (lost in a session 8 documentation commit) |
| `076f19a` | ADR 0001 in English and Portuguese (step 1) |
| `d783f3d` | step 2: `store.py`, users, record metadata, journal with retention, sign-in failures and caches in MongoDB; `migrate.py`; `db_init.py` and the `portal-db-init` service; the installer generates `PORTAL_DB_PASSWORD` and `PORTAL_SECRET_KEY`; `test_store.py`, `test_store_mongodb.py` and the CI job on a real MongoDB |
| `d7644b1` | docs: step 2 in the changelog, features and histories |
| `a072e9d` | step 3: `jobs.py` and `worker.py`; imports and link checks as jobs; the `portal-worker` service and `PORTAL_WORKER`; queue, "not running" and failure messages in the browser; `worker` in the health check and in the installer's checks; `test_jobs.py`, `test_worker_processes.py`, e2e and installer scenarios |
| `f1e4577` | docs: step 3 in the changelog, features and histories |
| `20f3304` | step 4: replicas (`deploy.replicas` from `.env`, no fixed `container_name` on the replicable services); gunicorn in the resolver and the data entry API, `WEB_CONCURRENCY` processes everywhere; nginx 1.30 with `resolve` in every upstream; the portal's fallback session key safe under concurrent starts; replica counts in the installer; e2e and installer jobs required; `test_deploy.py`, replicas in `test_home.py` and `test_install.sh` |
| `c426dfd` | docs: step 4 in the changelog, features and histories |
| `3298da7` | dev-tests: every nginx temporary folder in the proxy test's work folder (the first CI run on nginx.org's nginx) |

Step 2. Three details changed while it was built, and ADR 0001 was brought in line: the portal's user is
made by a Python script in the portal's image (`db_init.py`), so that CI can run the same script against a
real MongoDB; the rule that keeps the last administrator runs under a lock document shared by every process,
because a standalone MongoDB has no multi-document transactions; and journal retention counts whole days
from the end of an event's day, which lets a changed value be applied one day at a time (mongomock cannot
compute dates in an update). The development sandbox cannot download MongoDB, so the programs run on
mongomock there and on a real `mongo:7` service container in CI; the CI job starts as informative. A
deliberate mutation (no lock around the changes of users) first passed the concurrent-removal check, since
mongomock rarely interleaves the two threads; a deterministic check (a change waits while another process
holds the lock) was added and catches it. Step 2 was confirmed on staging (2 users, 3 record metadata entries
and 55 journal events migrated) and the CI job on a real MongoDB passed its 76 checks at its first run.

Step 3. The owner settled the four open points on the recommended options: `PORTAL_WORKER=external`
(the `portal-worker` service, always in Compose) or `embedded` (a thread of the portal, for the tests and a
set-up without the service); an interrupted import continues from the first record not written; one worker
until step 4; no cancel button for now. The implementation added, and ADR 0001 now records: a limit of
three attempts per job, so a job that kills its worker cannot loop; writes conditional on the job still
being the worker's (`JobLost`); an immediate hand-back on SIGTERM; worker announcements, so the browser can
say that no worker is running instead of waiting in silence, and the health check and the installer can
report it; a link check that starts again rather than continuing (its cache answers what was done). The
programs that run imports use the embedded worker; `test_jobs.py` drives workers directly, and
`test_worker_processes.py` starts `worker.py` as processes sharing a queue, which needs a real MongoDB: it runs
in the CI job "database". In the sandbox it was also run against FerretDB (a MongoDB-compatible server on
SQLite, downloaded from GitHub) with TTL indexes switched off: it passed, and a deliberate mutation (claiming
running jobs too) failed three of its checks. Step 3 was confirmed on staging: the worker announced itself,
the health check reported it, *Check links* and an import of the exported spreadsheet finished, a check
waited with the "not running" warning while the worker was stopped and completed once it was started again;
the CI run of `f1e4577` was green in all six jobs (161 checks on the real MongoDB).

Step 4. The owner chose, all as recommended: nginx 1.30 finding replicas by itself; gunicorn in every web
service; replica counts in `.env`, one of each by default; the e2e and installer jobs required now, the
real-MongoDB job informative a little longer. Only the three replicable services that had a fixed container
name lost it; the database and the proxy, which cannot be replicated, keep their official names. Reading the
configuration showed that the plan of the ADR (nginx looking the names up at start-up, restarted by Compose
when a service is recreated) would serve replicas that existed when the proxy started but never one added
later, and that `--scale` is forgotten at the next update; hence `resolve` in the upstream blocks, which
needs nginx 1.27.3 or later and moved the proxy image from 1.25.1 to the 1.30 stable branch, and the counts
in `.env`, which the installer now writes. Running several gunicorn processes exposed a race in the portal's
fallback `secret.key` (a process could read the file another had created but not yet written, and sign
sessions with an empty key): the key is now written under another name and linked into place. Concurrent
starts of six processes did not reproduce the race; a deterministic check (eight threads asking while
writing the key is slow) fails on the earlier code and passes now. The proxy test runs the real
configuration on nginx 1.30 (built from source in the sandbox, from nginx.org in CI) with a small DNS server
of its own that answers the service names with replicas on `127.0.0.x`, and `test_deploy.py` starts each
image's gunicorn command. A rehearsal in the sandbox put two gunicorn replicas of the resolver and of the
data entry API behind that proxy: requests were shared evenly; the records themselves could not be stored,
because FerretDB refuses keys containing a dot, which the official records use.

Step 4 was confirmed on staging: after a backup and the four replica counts set to 2 in `.env`, `docker
compose up -d --build` replaced the containers with fixed names by two of each service
(`gs1_digitallink_resolver_ce-web-service-1`, `-2`, …) beside the single `database-server` and
`frontend-proxy-server`; the health check, both resolutions through the proxy and the two worker
announcements were as expected; twelve resolutions were shared six and six between the two `web-service`
replicas; in the browser, signing in, moving between screens across replicas, saving a product and a batch,
export, import and redirection all worked; GS1's resolver test suite passed again against the resolver now
running under gunicorn. The first CI run of `c426dfd` was green except the proxy test, which stopped before
its first check: nginx from nginx.org's package keeps its temporary folders in `/var/cache/nginx`, which the
runner's user cannot create; the test now keeps every temporary folder in its work folder (`3298da7`).

## Session 10 — tenants (item 2.4)

The owner started the session and left it to run while away, asking for the recommended option on every
question. The fork was at `fd8f67c` and the baseline passed (1,350 checks outside the browser and 366 in
it, as in CI). Reading the portal showed that one function, `allowed()`, already stood between every route
and the records: limiting it to the tenant of the request would limit everything at once.

The nine points of the item were settled on the recommended options and recorded in
[ADR 0002](adr/0002-tenants.md) (step 1): a `tenants` collection with one tenant per user; the operator's
administrators as server administrators, with no new role; read-only support access with a reason, recorded in
the tenant's trail; overlapping prefixes refused; nothing migrated (today's users become the operator's, who owns
whatever no tenant holds); ownership derived from the prefix; a `tenant` field on journal events; an optional,
unique e-mail address; three deliveries. The operator as owner of the unassigned prefixes is what lets an
installation update without any change: until the first tenant exists, every rule gives today's answer.

| Commit | Change |
|---|---|
| `4bb39cd` | docs: ADR 0002 in both languages (step 1) |
| `1590b7e` | step 2: `portal/tenants.py`; users with tenant and e-mail; `set_scope()` and `allowed()` by owner; the worker's check before each imported record; journal, history, record metadata and the last full link check per scope; tenants and support API; `create_user.py --tenant --email`; `test_tenants.py` |
| `675b6ca` | step 3: Organisations screen, support access and its banner, organisation and e-mail in Users, organisation in the account menu and the audit trail; translations; e2e; user guides and images |

Every protection of step 2 was mutation-checked: twelve changes to the code (ownership left out of `allowed()`,
another tenant's users manageable, overlaps accepted, the worker's check removed, the operator's view of the
audit trail widened, metadata shown to every scope, disabled tenants still signing in, support access able to
write, tenant administrators counted as the last server administrator, a tenant user's prefixes unchecked, the
History panel and the journal query without the tenant) each make `test_tenants.py` fail. The new queries also
ran on FerretDB, as far as its known gaps allow. Mock-ups could not be shown before the screens were built, as the
owner usually asks: the images of the finished screens (those of the user guide) were delivered for review before
the update reaches staging. Not yet confirmed on staging nor in CI.

Before the update was delivered, the deployment test of session 11 found that `portal/Dockerfile` copied the
portal's modules by name and left out `tenants.py`: the portal of `1590b7e` would not have started in a container.
The image now copies every module, and `test_deploy.py` starts the portal from the files the image would hold
(`7c10048`).

## Session 11 — one source for the GS1 rules (item 2.5)

Still with the owner away, and with item 2.4 not yet pushed, the owner asked to go on with the next item on top of
it, to be delivered together. The portal's GS1 rules were written three times (Python, JavaScript, and the
tests' comparison with the engine), the resolver and the data entry API installed whatever engine release was
newest at build time, and the engine's refusals reached the Portuguese interface in English.

The four questions of the item were settled on the recommended options and recorded in
[ADR 0003](adr/0003-gs1-rules-from-the-dictionary.md): the rules generated from the dictionary into a committed
file checked by a test, so the portal also works without the engine; one release in `docker-compose.yml`; every
message of the pinned release translated, with a test; a weekly job that opens an issue rather than a pull request.

| Commit | Change |
|---|---|
| `8d50280` | docs: ADR 0003 in both languages (step 1) |
| `7c10048` | deploy: every portal module in the image (the fix of item 2.4 above) |
| `8e3d9c7` | step 2: `x-gs1-syntax-engine` in `docker-compose.yml`, a build argument for the five services, the pinned `gs1encoder` in the official images, the build script and CI reading the same value; `test_deploy.py`, `test_keys.py` check it |
| `6f6ce19` | step 3: `gs1_dictionary.json` and its generator, `gs1dict.py`, `gs1.py` built from it, the browser's rules from `/config`, the comparison for the weekly issue, the weekly workflow; `test_dictionary.py` |
| `e7c5a6d` | step 4: the engine's message table and recogniser, the 211 messages in both languages, Portuguese names for (7041) and (8040)–(8043); `test_engine_messages.py` |

The tables built from the dictionary were compared with the hand-written ones before replacing them: the only
differences were the way two keys' shapes are written (417 and 8004, which accept the same records) and the
qualifiers' internal names. The comparison for the weekly issue was tried on the real dictionaries of 1.1.0 and
1.4.1 (it shows (7041) and (8040)–(8043) added and, the other way round, that the portal could not build its rules
from the older dictionary). Every new test was mutation-checked (three changes for the release, five for the
dictionary, eight for the messages). The GitHub API could not be reached from the sandbox, so the weekly
workflow's first real run will be on GitHub. Not yet confirmed on staging nor in CI.

## Session 12 — e-mail (item 3.1) and the tenant API (item 3.2)

The owner still could not reach the workstation or the server to apply the cumulative bundle of items 2.4 and 2.5,
and asked to go on with the next item and deliver everything in one bundle from `fd8f67c`, taking the recommended
option on every question. He sent the bundle of sessions 10 and 11 into the chat; the baseline on top of it
matched the end of session 11 exactly (1,904 checks).

Every question of [ADR 0004](adr/0004-e-mail.md) was settled on the recommended option: SMTP submission to a relay
the operator chooses (587 STARTTLS or 465 TLS, port 25 being blocked on Azure), settings in `.env` and mail off
without them; messages as jobs of the existing worker with retries; single-use links stored as hashes, with the
token in the fragment of the address; invitations by default when there is an address; recovery with the same
answer for everyone; security notices always and job notices on request, in the user's language; texts in the
code; Mailpit in a compose profile for trying it; three deliveries.

| Commit | Change |
|---|---|
| `a0ccc6a` | docs: ADR 0004 in both languages (step 1) |
| `f3d127d` | install: no setting written twice in `.env` on a re-run (an older defect found by the relay's test) |
| `03c924b` | step 2: `mail.py`, `mailtexts.py`, `tokens.py`, `notify.py`; the `mail` job and `notBefore`; recovery, links, invitations, resets by link, notices and preferences in `app.py`; the installer's relay step; Mailpit; `test_mail.py` with an SMTP relay of its own |
| `fbe86f0` | step 3: the sign-in page's recovery and link forms, the invitation on the users screen, Options → E-mail, the user guides' images; `test_mail_e2e.py` |

Writing the installer's test for the relay showed that a re-run wrote `FQDN`, `TLS_MODE`, a replica count and two
more settings twice in `.env`, the old value last, so a change made through the installer did not take effect: the
check of the managed keys looked for the name followed by a space, and the names at the end of a line of the list
are followed by a line break. Fixed in its own commit with a check that no key appears twice. The browser test of
the link page found that a link pasted into an open sign-in page changes only the fragment and does not load the
page again; the page now listens for it. All 16 protections of the server and the removal of the token from the
address bar were mutation-checked; one mutation (a disabled account's link accepted) escaped at first and got its
check. Mailpit's image cannot be pulled in the sandbox, so its first run is on staging. Not yet confirmed on
staging nor in CI.

**Item 3.2, the same night.** With item 3.1 delivered, the owner asked to go on with the next item, and decided
that the commits not yet pushed should name Claude as author with himself as co-author (until then he was the
author and Claude the co-author). The fifteen commits from `fd8f67c` were rewritten in order: each commit's
documents had the hashes of the earlier rewritten commits replaced, which worked because no commit cites a later
one (checked first); the result differed from the old tree only in those hashes (94 lines). From then on commits
are made that way.

Every question of [ADR 0005](adr/0005-tenant-api.md) was settled on the recommended option: the API served by the
portal at `/portal/api/v1`, so every rule applies unchanged; keys owned by organisations and created by their
administrators (a server administrator only for the operator's records); `rk_<id>.<secret>` shown once, only the
SHA-256 stored; scopes, optional prefixes, a required validity; a request limit per key in MongoDB; key creation
and revocation journalled, changes as record events of `api:<id>`; e-mail when a key is created and before it
expires; a hand-written OpenAPI 3.1 description checked by a test.

| Commit | Change |
|---|---|
| `326566d` | docs: ADR 0005 in both languages (step 1) |
| `bb0b496` | step 2: `apikeys.py`, `api_v1.py`, `openapi.json`; key endpoints, `remove_record()` and `label_response()` shared with the API, the expiry notice and the worker's hourly housekeeping; `test_api.py` |
| `c469f29` | step 3: the API keys screen and its images, the menu fix, the user guides; `test_api_e2e.py` |

All sixteen protections of the server were mutation-checked; one mutation (the expiry notice taken again) made
`expiring()` loop for ever, which the test cannot pass, but it stopped the mutation script with a timeout. The
browser test found two defects before delivery: one message key written twice in the catalogue (the column heading
"Created" replaced the message "Key … created"), now refused by a test, and a new key left in the page after
leaving the screen, now removed. Not yet confirmed on staging nor in CI.

## Session 13 — the log of resolver requests (item 4.1)

The owner still could not reach the workstation or the server, and asked to go on with the handover and deliver one
bundle with everything since `fd8f67c`, taking the recommended option on every question. He sent the bundle of
session 12 into the chat; the baseline on top of it matched the end of session 12 (1,743 checks without a browser,
465 in Chromium).

Every question of [ADR 0006](adr/0006-resolver-request-log.md) was settled on the recommended option: the resolver
records each request itself, after answering, from what the resolution knows; nothing that identifies the client
(no address, not even hashed; no User-Agent, only a device class; only the referrer's host; only the AIs of serial
numbers and data attributes); a bounded queue and a writer thread per process; a database of its own,
`resolver_log`, readable by the portal's user, with an expiry per event (90 days); daily aggregates per key by the
worker in the installation's time zone (800 days); ownership derived from the company part at query time; server
administrators see the whole installation; the tenant API's calls recorded by the portal; three deliveries.

| Commit | Change |
|---|---|
| `e519771` | docs: ADR 0006 in both languages (step 1) |
| `d633fcb` | step 2: `web_server/src/request_log.py` and the resolver's hooks; the read role in `db_init.py`; `portal/requestlog.py` (scope, listing, aggregates in the housekeeping, API calls); the portal's endpoints; the backup without `resolver_log`; the installer's time zone; `test_request_log.py`, `test_requestlog.py` |
| `7b8967a` | step 3: the Requests screen and its image, the user guides' section 16; `test_requests_e2e.py` |

The resolver's answers had to stay exactly as they were, while the log needs two facts only the resolution knows:
the level of the record that answered and why a 404 happened. `web_logic` returns them in private keys of its
results, which `web_namespace` removes before answering; the tests compare the 404 and 300 answers with the official
shape. mongomock deletes documents whose TTL date has passed when they are read, so a log switched off by an expiry
of zero days looked empty either way: the mutation "switch ignored" escaped until the test also counted what the
writer wrote. Another escaped mutation showed a test that searched for an escaped pattern, which matches the same
nothing with or without escaping. The browser test found the new menu item left out of the list of items that close
the menu. 26 mutations, all caught.

**Tests on staging, 14 October.** The owner applied the bundle on the workstation and on staging and followed a test
plan covering everything since `fd8f67c` (sessions 10 to 13). CI was green in every job. Two findings were not in the
code: `.env` held three settings twice from before the installer fix of session 12 (`f3d127d` stops new duplicates
but does not remove old ones), removed by hand; and the weekly engine check failed because a fork on GitHub has
Issues switched off by default (Settings → Features → Issues), after which it ran green. Organisations, the GS1
rules, e-mail, the tenant API and the Requests screen worked as described. The daily backup failed: `d633fcb` left
`resolver_log` out with `--nsExclude`, an option of `mongorestore` that `mongodump` does not have, and the script
stopped without a message of its own, leaving a partial file. `c1b3f78` puts the log back in the backup (it is small
and bounded by its expiry), reports `ERROR`, removes the partial file, and `test_deploy.py` now runs the script with a
stand-in `docker` and checks the dump's options (62 checks).

**Backlog, 14 October.** The owner removed item 4.4, a weekly summary by e-mail per organisation, from the open
backlog. No item depended on it, so nothing else moved; item 4.3, monitoring and alerts by e-mail, stays.

**Documentation in English only, 14 October.** The owner dropped the Brazilian Portuguese documentation
(`Documentation/pt-BR/`, the six ADRs in Portuguese and the Portuguese screenshots of the user guide): keeping every
document in two languages doubled the work of each delivery, and readers of other languages can use the translation
built into their browser. The portal, the resolver's pages, the home page and the e-mail messages keep Brazilian
Portuguese and British English, as before. The commits and sessions above that mention the Portuguese documents
describe them as they were.

## Session 14 — Claude Code cloud sessions

From 14 October the work moves from a chat project, whose sandbox could not push and delivered bundles for the
owner to apply and push, to Claude Code cloud sessions, which clone the fork and push to `gs1br/develop` themselves.
The owner's handover still opens each session. `CLAUDE.md` now holds the conventions that can be public (language,
commits, documents kept in step, tests), and a session start hook prepares the test environment the CI way; the
whole battery passed in the session before the push. The engine's release tarball is refused by the session's
proxy, so the hook builds the portal's engine from a git clone of the same release (`b9bd4ed`; 1,896 checks without a
browser and 493 in Chromium in the session).

**Item 4.2, the overview** (the owner away, every question on the recommended option; [ADR 0007](adr/0007-overview-indicators.md)).
A new view opened after sign-in, with the editor kept at the portal's address so that bookmarks and the guides stay
right; 7, 30 or 90 days against the period before; usage, resolution quality (the scanned codes nobody registered
first, each one click from the editor), record quality, operation and, for administrators, governance; computed on
request from the daily aggregates and today's raw events; Excel and CSV exports; `/v1/stats` for organisations'
systems with a new scope. Commit `16ceb9f`: `portal/overview.py`, `requestlog.collect()`, `journal.counts()`,
`app.visible_records()` shared with the record list, the view, both languages, `test_overview.py` (66) and
`test_overview_e2e.py` (27). The test of the aggregates first passed for the wrong reason: the embedded worker's
housekeeping at start-up had already marked the past days as finished before the test wrote its events, so the test
now clears that mark; three mutations escaped at first (a compressed link's answer, requests without a key in a code
list, an administrator limited to prefixes seeing others' changes) and the program gained a check for each, 18 of 18
caught. Sign-in landing on the overview changed five browser programs, which now open the editor themselves.

**Item 4.3, monitoring and alerts** ([ADR 0008](adr/0008-monitoring-and-alerts.md), recommended options; the record
went out with the docs commit of 4.2 by mistake, before its code). The worker checks every 5 minutes, one replica at a
time: the resolver through the proxy (two failed rounds), the backup's record, which the backup script now writes in
the portal's database, the certificate once an hour, and spikes of 404 per scope against the usual hour. Messages on a
change only, a daily reminder, a resolved message; category *alerts* on by default. Commit `57a5420`: `portal/monitor.py`,
the worker's second schedule, seven messages, `test_monitor.py` (62, 18 mutations caught), `test_deploy.py` (66: the
backup's record with the stand-in `docker`, and its mongosh script checked by `node --check`). Writing the test found
a defect older than the feature: preferences stored only the categories switched on, which worked for the jobs
category (off by default) but would have made alerts impossible to switch off. The backup test found that the error
text "mongodump failed" matched the stand-in's own pattern for the dump: the record now says "the database dump
failed". The CI job on a real MongoDB failed on `b9bd4ed` (a commit without code) and on `16ceb9f`; its logs cannot be
downloaded from the session (the log storage host is outside the network policy), so the job was run again to tell a
flaky run from a defect. It failed again on that run, and then passed on every run from the docs commit of item 4.3
onwards without a change to the code it tests: a cause outside the branch (an unpinned package or the `mongo:7`
image) that went away. The failed runs' log is still worth a look when the owner can download it.

**Item 5.1, the organisation's own domain** ([ADR 0009](adr/0009-tenant-domains.md), recommended options). Domains in
the portal proved by a DNS TXT record and never un-verified by a DNS hiccup; a default per prefix or a choice on the
label; the resolver recognising a verified direct domain from `X-Forwarded-Host`, removing its stem and refusing other
organisations' keys; the redirect mode left to the organisation's server and checked by the portal; certificates by
`scripts/custom-domains.sh` with the installer's template. Commit `0a6e42a`: `portal/domains.py`,
`web_server/src/domains.py`, the Domains view, the label's option, `test_domains.py` (59), `test_domains_resolver.py`
(29), `test_domains_e2e.py` (20), the host script in `test_deploy.py` (73). 25 mutations, all caught. The tests found
that the check of a direct domain asked for the description file under the stem, where it never is.

**Items 5.2 to 5.4, the label studio** ([ADR 0010](adr/0010-label-studio.md), one record for the three, recommended
options). Sizes as magnifications of both targets, a PDF written by the portal (no new dependency), EAN/UPC beside the
QR code for GTINs of consumer units, every format in a zip. Commit `d60421f`: `portal/linear.py`, the layout of
`portal/label.py` as rectangles and text lines drawn alike in SVG, PNG and PDF, the options in the editor and the
APIs, `test_label.py` (92). The symbols were checked with an independent decoder, zxing-cpp, which the session could
install but the CI does not have: the test keeps the module patterns it read back (UPC-E for every check digit) and
reads EAN-13 (every first digit), UPC-A and EAN-8 with OpenCV, which the CI has. Seven of the first mutations
escaped — parity tables, a zero-suppression rule, the left quiet zone, the linear X at other sizes, keys other than
the GTIN, names inside the zip — and the test gained a check for each: 18 of 18. The X-dimension figures (QR 0.396 to
0.990 mm, EAN/UPC 0.330 mm at 80 to 200 %, 22.85 mm bars) were checked against GS1 UK's and GS1 Canada's guides; a
draft of the General Specifications seen on the way lists other QR figures (0.375/0.625 mm), to be confirmed against
the ratified release.

**Items 6.1 and 6.2, the item's page** ([ADR 0011](adr/0011-item-page.md), one record for both, recommended options).
The resolver's linkset page for browsers became the item's page and a record's default target through a
`gs1:defaultLink` to `?linkType=linkset&view=page`, so a scan is still a conformant redirect and nothing changes for
apps; brands per prefix with logos uploaded to the portal and served by the resolver; clicks through a route that finds
the link again in the record; Verified by GS1 from an installation's URL template, off by default because the
service's address could not be confirmed from the session. Commit `3d59bc2`: `web_server/src/landing.py`,
`portal/branding.py`, the editor's option, the Item page view, the overview's page views and clicks,
`test_landing.py` (58), `test_item_page.py` (67), `test_item_page_e2e.py` (27); 41 mutations, all caught after seven
of the first escaped and the tests gained a check each (the longest prefix, the fallback when no link is in the
visitor's language, a key without Verified by GS1 answering 500, the branding cache, a server administrator's prefix
inside an organisation's, the installation's default for others, a `gs1:defaultLink` that is not the page). Writing it
found three things on the way: an automated client's views and clicks would have made the overview's scans wrong
(they are now logged as plain answers); the key's own record created with a batch would have copied the batch's page
(it gets its own); and the resolver's pages load Google's web fonts, which on a page every scan reaches would tell a
third party about each scan — the item's page now loads none (the other resolver pages are unchanged).

**Item 7.2, production readiness**, the parts that are code (the owner away; recommended options). The backup copies
each run off the server when `BACKUP_COPY_TO` names an rsync destination, and a copy that fails fails the run so that
the monitoring says so; `scripts/restore-rehearsal.sh` restores an archive into a throw-away container of the
database's own image, without network, and sets its counts next to the live ones; `scripts/rotate-secrets.sh` gives
the installer's secrets new values, MongoDB's root password changed in the database first and handed to `mongosh` on
standard input; the installer's final check now tries a scan of GS1's example GTIN through the whole chain and the
portal over the public address; a production checklist. Commit `449edef`: `test_deploy.py` 97, `test_install.sh` 91,
13 mutations caught. What remains of the item happens on the servers: a clean installation, the copy's destination,
a rehearsal, the staging secrets rotated.

**Item 7.4, load test**: the script (`dev-tests/load/load_test.py`, standard library only, an open model of arrivals,
a mix of scans, linksets and item pages, percentiles and thresholds; its User-Agent counted as automated) and the
procedure of the rehearsal; the rehearsal itself needs the staging server. Commit `37c5664`: `test_load.py` (17) against
a stand-in server; a mutation of the percentile's rounding escaped at first and the test gained a check.

**Item 7.3, default titles in the link's language** (finding F21): Portuguese for links in Portuguese, English
otherwise, a typed title kept, the portal's own titles shown empty so that they follow a change of language. Commit
`266dcf3`: `test_titles.py` (11). The rest of 7.3 (the Portuguese AI names, the logo) waits for the owner's review.

**Item 7.1, single sign-on and export limits** ([ADR 0012](adr/0012-single-sign-on.md), recommended options).
OpenID Connect per organisation, the provider chosen by the e-mail's domain, the account matched by e-mail and never
created, password sign-in off per organisation but never for server administrators (so that a provider that is down
locks nobody out for good), the client secret write-only in the portal's database rather than encrypted with the
session key (whose rotation would have broken every configuration silently); and `PORTAL_EXPORT_LIMITS` per role.
Commit `732b5c0`: `portal/sso.py`, the Organisation sign-in screen, the sign-in page's second form, `test_sso.py` (62) with
a stand-in provider, `test_sso_e2e.py` (17), `test_exports.py` (17). On the way: a throttle first put on the start of
single sign-on would have stopped an office signing in at nine behind one address, and was dropped (nothing secret is
checked there); an empty secret field, as the screen sends it, would have wiped the stored secret (a test caught it
through a mutation and the code keeps it); and the audit trail showed raw codes for eight journal actions of this and
earlier items, now named in both languages and guarded by a test.

**The CI job on a real MongoDB, again.** It failed on one run and its log could not be read from the session; the test
runner now turns each failed program's `FAIL` lines into an annotation of the job (`bd6e0d9`), which the API returns.
The next failure named `test_exports.py`: on a real MongoDB the request log's database is shared by every program of a
run, and another program's events were counted (`45fe9d7`). The one after named `test_store_mongodb.py`'s check that
`db_init` keeps the portal user's roles: it compared two lists in order, while MongoDB keeps roles as a set and may list
them in another order after `updateUser` — likely the cause of the two earlier, unexplained failures (`0855a82`).

**The backlog's "later" list**, all of it (recommended options). Exports follow the record list's filters, which stay in
the address (`3df0c50`). The data entry API checks the values of a registration with the engine of its image
(`a1131bb`, F11; about 50 ms a registration, so a 5,000-record import takes about four minutes more). The record search
reads raw scanner data with the portal's engine and RFID EPCs through the resolver, which already decodes them
(`576b48a`). Serial numbers registered with their batch can be fixed from the list (`8dbc85d`); writing it found that
deleting one record of a key rewrites the key's whole document, and that a sibling the API now refuses (an old rule-2
record, or — since `a1131bb` — a value the engine rejects) would have made both the rewrite and its restore fail, losing
the key's records: the data entry API now answers `POST /validate` and the portal asks it before any rewrite. The label
offers the EPC of a serial number for RFID and NFC tags (`e1b6917`), its encoder checked against the Tag Data
Standard's example, the resolver's decoder and the independent `epc-tds`.

**The first load test on staging** (15 October, the owner running the staging test plan): at 100 requests a second
through HTTPS the resolver answered 26.6 a second, p50 6.2 s, 29 % without an answer; `docker stats` under load showed
both resolver containers at 90–100 % CPU and their process count rising from 27 to about 110, the database at 2 %
and the proxy at 1 %. The cause was in the official code: a Node.js process started for every syntax check of a
request path (about 46 ms each here). The resolver now asks the engine's C library in its own process (`653ffc6`,
the owner's choice among three options; about 2 µs a check), built into its image with the portal's script at the
same release, Node.js kept as the fallback; `test_resolver.py` checks that both answer alike, and GS1's suite runs
through the new check.

**The staging tests of 15 and 16 October** confirmed the update to `0244bb8` (backup, settings, installer re-run,
monitoring alerts after correcting the plan: an alert needs two failed rounds five minutes apart) and produced
twenty-three notes from the owner. Two were bugs, both hidden by test doubles that did more than the real components:
the editor lost *Default target: the item's page* on reopening a record, because the official data entry API keeps a
`gs1:defaultLink` only as the document's `defaultLink` and leaves it out of what it returns, which the portal's
stand-in API did not; and a brand stayed with its old owner after its prefix moved to an organisation, because brands
recorded their owner when saved instead of deriving it from the prefixes. The rest became items 9.1 to 9.7 of the
README's backlog (item's page per record, administration and navigation, DataMatrix and label options, every link
type and language, browser and city in the request log without the IP address, domains without the terminal, nine
more interface languages), on the recommended options.

## Session 15 — the staging feedback, items 9.1 to 9.7

The owner, away from the server until 20 October, asked for packages P1 to P7 (items 9.1 to 9.7) in order, each a
complete delivery, every question on the recommended option (the triage of 16 October, section 4).

**Item 9.1, the item's page per record** (`cb67cf5`; ADR 0011 amended). Bug B1 was reproduced first, at its source: a new
test program, `test_mock_parity.py`, makes the portal's calls on its stand-in and on the real data entry API and
compares the records; before the fix it failed eleven times (the API dropping links of type `gs1:defaultLink`, and a
partial `DELETE` on such a record answering 400). The fix is in the API, which now returns the record's own
`gs1:defaultLink` links. Of the two models the triage left open, the ADR chose explicit default links per record — the
official model's own link type for a record's default — over the page as the address of a link of the key's shared
default type, which would have told applications asking for that type that the resolver's page was the brand's. The
records saved with the earlier, shared option were already in the new form, so nothing was migrated. B2 (a brand kept
by its old owner after its prefix moved) was fixed by deriving the owner at query time; the same pattern was looked for
in domains and single sign-on, which belong to the organisation itself, and found only in a domain's default prefixes.
The item's page now shows each link type once in the visitor's best language and uses the brand's logo as favicon.
2,621 checks in 39 programs without a browser; 24 mutations, all caught.

**Item 9.2, administration and navigation** (`a3b3cea`; ADR 0013). A sidebar built from the user menu rather than a
second list; an organisation's page that reads the modules the screens already use, with links to them, rather than
moving twelve screens into it; prefixes as rows and a prefix picker; the portal's own dialog for the fourteen
`confirm()` calls; the overview filtered by organisation for server administrators, with *Operation* theirs only; an
alert history from now on (earlier alerts were never recorded). The phone-width review became a test that opens every
screen at 390 pixels and measures the page's width. The e2e programs that confirmed through the browser's dialog now
click the portal's, and the guide's screenshots, which clicked near the left edge to close the user menu, clicked the
new sidebar instead: they now click in the hero band. 2,663 checks without a browser, 648 in Chromium; 24 mutations, all
caught.

**Item 9.3, labels** (`7f9892e`; ADR 0010 amended). libzint was chosen over a Data Matrix encoder written here, and every
symbol is read back in the tests by an independent decoder (zxing-cpp). The GS1 General Specifications could not be
fetched: the environment's network policy refuses gs1.org and the GS1 Member Organisations' sites, so the healthcare
and direct part marking ranges come from excerpts found by searching, and are left for the owner to check against the
current release; general distribution was left out for want of a source. Regenerating the guide's images showed that
since item 9.2 the element pictures were cut: a full-page capture lays the page out again without the sidebar, so an
element in view is now captured as it stands. 22 mutations, all caught.

**Item 9.4, every link type and language** (`1e40f8c`). The link types are generated from the vocabulary's JSON-LD
rather than typed in: gs1.org is refused here, so the tests read version 1.16 from the vocabulary's GitHub repository at
a pinned commit, as the GS1 rules are read from the dictionary. The deprecated types and the resolver's own
`gs1:defaultLink` and `gs1:defaultLinkMulti` are left out. The English titles the portal gave before were kept rather
than replaced by the vocabulary's, so that records saved with them still read as the portal's own. The language field
became a search over a list rather than a longer menu, the names given by the browser so that they follow the
interface's language. 15 mutations, all caught.

**Item 9.5, browser, location and retention** (`b768463`; ADR 0006 amended). The address is looked up where it arrives,
in the resolver, and never leaves the function: looking it up later in the worker would have meant storing it until
then. City names, not coordinates, are kept, and the map is searched by name, so the screen suggests no more precision
than the address gives. DB-IP's free database was chosen over MaxMind's, which needs an account; its download site is
refused by the session's network policy, so the tests write their own MMDB file and the first real download is part of
the staging checks. Retention needed the portal to delete events, which its database user could not: rather than a
second writer, a role with the single right to delete events of the log. 27 mutations, all caught, two of them after the tests were strengthened (the database role
is checked on CI only).

**Item 9.6, domains without the terminal** (`0bfe208`; ADR 0009 amended). The portal was kept away from the host: a web
application able to write nginx sites and run Certbot would be root to whoever took it over, so the operator's script
runs on a schedule instead and reports what it did into the portal's database, which the card reads. Running it every 5
minutes made Let's Encrypt's limits matter — a domain whose DNS is not ready would fail twelve times an hour — hence the
growing waits. The script's JavaScript for mongosh now travels as an environment variable of the container rather than
inside a quoted command line. 16 mutations, all caught.

**Item 9.7, interface languages** (`3d66bdd`; ADR 0014). About 1,900 texts were translated into nine languages by nine
Claude agents working in parallel from the English, with the Portuguese as a reference and one glossary of GS1 terms;
a script checked each file (same keys, same placeholders, nothing empty) before it was merged. The session's usage
limit stopped the agents twice; each resumed from the files it had written. The portal loads a language only when it
is used, so pages do not carry eleven catalogues. Arabic needed the styles rewritten with logical properties; a browser
test now checks that the content stays beside the sidebar, which a first version missed. The names of the GS1
Application Identifiers were left in GS1's English for the new languages: official names come from each Member
Organisation. 13 mutations: 12 caught, one equivalent.

**Four items added by the owner** on 17 October became 9.8 to 9.11 of the backlog, numbered in the order recommended
rather than the order given: export limits set in the portal (small, and on screens that exist); the GS1 Company
Prefix's length from GS1's table, which the EPC of keys other than the GTIN needs for its partition; an EPC for every
key the Tag Data Standard encodes; and the project's documentation last, since it describes everything before it. The
table the owner attached (`GCPPrefixFormatList` of 17 September 2026, 212,486 prefixes) says it has been restricted since
December 2025; the repository is public, so the table stays out of it and the server administrator uploads it, the
tests using a small table of their own in the same format.

## Session 16 — the owner's additions, items 9.8 to 9.11

The owner, away from the server until 20 October, asked for items 9.8 to 9.11 in that order, each a complete delivery,
every question on the recommended option of the handover (section 8a), mock-ups delivered without waiting, and a section
of the staging test plan for each.

**Item 9.8, export limits in the portal** (`f0c1d4f`; ADR 0012 amended). The limits moved from `.env` to the portal:
an installation maximum on *Organisations* and each organisation's limits per role on a new *Exports* tab of its page.
The maximum caps an organisation's administrators too — otherwise it would not hold "for every company", as asked —
while server administrators keep no limit. The tenant API had no notion of an export; its record listing is the
closest, so it is truncated at the limit set for API keys rather than refused (an organisation's systems page through
everything), and refused at 0. `PORTAL_EXPORT_LIMITS` is read once, so an upgrade keeps the limits in force. The
mock-up showed, by chance, that the *New organisation* form's prefixes label had used the label studio's card class
since item 9.2: fixed in passing. 18 mutations: 17 caught, one equivalent (a redundant check on fractions, removed).
2,989 checks in 43 programs without a browser, 736 in 14 Chromium programs.

**Item 9.9, the GCP length table** (`5dd6bfe`; ADR 0015). GS1's list is restricted since December 2025 and the fork is
public, so the server administrator uploads it and the tests use a small table in its format; the owner's copy of the
list of 17 September 2026 was used once, outside the repository, to check the parser and the timings (212,486 entries,
0.9 s to parse, 0.25 s to store, a lookup in about 10 µs). Its 9.2 MB do not pass the 1 MB the proxies and the portal
accept, and raising that on the host's nginx would mean editing every server's site: the page compresses the file
instead (0.7 MB), and a command in the container loads larger ones. The upload is the portal's only route that takes a
body other than JSON; its types (`application/gzip`, `application/xml`) are ones a form of another site cannot send, so
the rule that guards against cross-site requests still holds, and a test proves the form types are refused. The real
list showed that the staging installation's prefix `7898357` is part of a 9-digit company prefix in GS1's list, which
the new warning beside an organisation's prefixes now says. 22 mutations, all caught (three after the tests were
strengthened). 3,068 checks in 44 programs without a browser, 756 in 15 Chromium programs.

**Item 9.10, an EPC for every key** (`6c7c755`; ADR 0010 amended). Rather than a table per scheme typed from the
standard, the encoder reads the same Tag Data Translation artefacts as the resolver's decoder and runs them the other
way, so that one engine covers the eleven keys and a test can decode every result back. That round trip found a defect
in the resolver: with a 12-digit company prefix, the empty reference of an SGLN, GRAI, GDTI or SGCN was decoded as "0",
giving a key one digit too long — and the independent library the tests had compared with for months, `epc-tds`, had
the same defect, so the comparison agreed on the wrong answer. Those cases are now checked against the standard. The
comparison with `epc-tds` was widened to the other schemes through their tag URIs, which showed three of its limits
(serials cut at `.` or `:`, escapes not undone, leading zeros of an SGCN serial dropped); the cases are left out with
the reason, and the TDT artefact's rule is followed. The TDS 2.0 "+" schemes were left for later: no tag URI, less
support in readers. 18 mutations, all caught. 3,112 checks in 44 programs without a browser, 763 in 15 Chromium programs.

**Item 9.11, the documentation** (`6b8737e`; ADR 0016). The tests' check names were already the most complete and
current description of the software, so the inventory is drawn from them rather than written: the pytest layer keeps
each program's `PASS` lines and a script groups them by area, with a section that gathers every search and filter from
every screen, the search by EPC included. Each of the 197 features now cites the checks that prove it, and a new test
fails when one cites none or cites words no check holds. Mapping them showed three features with no check at all — the
order of data attributes, an import that never deletes, a CSV cell above 128 KB — which gained one each, and two counts
of the developer guide that had drifted before this session. The checks of the documents themselves read the inventory,
so their own count is left out of the comparison (it would depend on itself). The operator's guide gained a table of
contents and the label studio's Data Matrix and EPC sections it lacked; the user guide a table of every search and filter
and one of every administration task; `features.md` lost a section that had collected the item's page, labels, domains
and monitoring under "Request log"; the tenant API got a reference page generated from its OpenAPI description. 12
mutations, all caught. 3,129 checks in 45 programs without a browser, 765 in 15 Chromium programs; the inventory holds
4,061 with the CI-only program's.

## Session 17 — the staging tests of 20 October and the owner's notes

The staging tests of 20 October passed (every box of P1–P7 and 9.8–9.11) and left two findings; the owner decided both,
answered the checks of the handover and added notes from the tests. Each became a delivery, the recommended option
taken where the owner was away.

**Finding F1, a limit by size for the request log** (`2425487`; ADR 0006 §9). The owner chose the third option put to
them: a most space on disk beside the days, with alerts from 80 % of it and at every further 5 %. The obvious measure,
the collection's size on disk, never falls: MongoDB reuses the pages of deleted documents but does not shrink its
files, so a limit on it would keep deleting once reached. What counts is the used pages (`storageSize −
freeStorageSize`) plus the indexes. The housekeeping trims down to 95 % rather than to the limit itself, and the alerts
remember the step last told instead of reminding every day, so a log held at its limit by the housekeeping stays quiet.
16 mutations, all caught (two after the tests were strengthened: a threshold of 75 % and the limit shown to an
organisation's administrator went unnoticed at first). **Finding F2** (`5421bd3`): considered validated by the owner;
the procedure used on staging went into the operator's guide.

**Upgrading the official resolver** (`0c76bf0`). The official project and the fork share the database image, the
database and the document format, so an installation needs no conversion, only the right folder: Docker Compose names
the volume after it, and a fresh clone elsewhere would start with an empty database. The script therefore upgrades in
place, after a backup, keeping the official branch for the way back. The installer already kept an existing database's
default password with a warning; the script writes the credentials into `.env` before it runs. Because `git switch`
may replace the running script, its body is one block that bash reads before running it. 11 mutations, all caught.
3,181 checks in 45 programs without a browser, 769 in 15 Chromium programs; the inventory holds 4,117.

**Turkish, the menus' order, every target language** (`984f2ce`; ADR 0014 §7). The 1,703 messages of the portal, the
22 e-mails, the resolver's pages and the home page were written in Turkish with a short glossary added to the
translation guide; the owner decided that no native review will be arranged and that corrections come from the
community. The menus now list the Latin alphabet's languages first: the rule is written three times (portal, home page,
resolver), so each place has its own check. The target languages' field used the browser's `datalist`, which shows only
the entries that match the field's current value — with `pt` in it, Portuguese alone — so the list looked short; it
was replaced by the portal's own list, scrolled, counted, filtered by the part after the last comma. Building it showed
that a list placed with fixed coordinates under a field near the bottom of the window ends up off-screen or behind the
page; it now lives inside the field's box and opens upwards when there is no room below. 12 mutations, all caught.

**A map of where requests come from** (`a287a64`; ADR 0006 §10). The log had the names of countries, regions and cities but,
by the decision of 17 October, no coordinates; placing cities by their names would have needed a gazetteer and guesses
between namesakes, while the GeoIP database already gives each city a point. That point is now kept, rounded to a
tenth of a degree, so it says no more than the city's name. The map is d3 over Natural Earth's countries, served by the
portal and loaded only when the box is opened; a click on a country zooms to it and lists its regions and cities, and
the map follows the list's filters. Adding the map's texts replaced, unnoticed at first, an existing message of the
same name (the Google Maps link's title): the location check of the end-to-end test caught it. 12 mutations, all
caught.

**The X-dimension, checked** (`6350211`; ADR 0010 §7.6). The owner sent section 5.12 of the General Specifications,
release 26.0, with the decision tree and its thirteen tables. Retail and direct part marking matched what had been
built from secondary sources in session 15; *healthcare* did not — its range was table 11's, the GSRN's, and the
healthcare tables are three, with ranges up to 1.52 mm. Rather than correct one line, each table a label of the portal
can follow became an environment, and the key now decides which are offered, as the tree's first questions do. The
page received the environments as a JSON object, whose keys Flask sorts: the "first is the default" rule picked
*distribution* for a GTIN until each environment carried its rank. One of 11 mutations (table 8 given table 2's
values) went unnoticed while the checks compared only the sizes; they now compare the ranges. The PDF stays out of the
repository.

**The logo and the layout** (`3a17b40`). The owner asked for a logo in the same blue that recalls a resolver, possibly
with a QR code: the mark is a QR code whose lower-right corner, the one without a finder pattern, holds a node
branching into three links. It replaced the GS1 logo in every header, which the screenshots of the guides had been
hiding until now; they show the new one. The sign-in page looked pushed to the right because the room for the
sidebar was kept on every page, the sign-in page included; it is now kept only on the page that has the sidebar, and
the sign-in form lines up under the title. The content may now take 96rem of a wide monitor, and the list of requests
lets long words wrap, so its nine columns fit a 1,280-pixel screen with the side menu (the follow-up noted in the
previous handover). 13 mutations: 11 caught (one after the resolver's check decoded the embedded logo instead of
trusting its type), one equivalent at the tested width (the *New organisation* grid replaced by the former flex row),
and one showed a rule to be unnecessary (narrower cells), which was removed.

**The privacy notice** (`37b14e8`; ADR 0017). The owner asked for a footer link on every page to a notice the operator
writes in the portal, open without signing in, with its changes kept as versions, and for a first text placing the use
of the software on whoever operates the instance, not on GS1 nor on its contributors, "as is". The handover had proposed
only a setting with an external address; the owner's version keeps the notice in the installation itself. Each
publication is a new document whose number is its `_id`, so two administrators publishing at once cannot overwrite
each other: the second is refused. The text is plain, with three marks, rendered with `textContent` only — a notice
cannot carry a script to every visitor; the end-to-end test proved it only after a paragraph of markup with no address
in it was added (one of 21 mutations escaped until then). The default notice was written in the twelve languages; the
operator adapts it before production.

**The owner's other answers** (documents only). Whether the GeoIP database's licence allows any use, commercial
included: DB-IP's *IP to City Lite* is under Creative Commons Attribution 4.0, which allows commercial use with the
attribution the screens already show; the question widened into an inventory of every component, data source and
service with its licence (`Documentation/third-party.md`), which found nothing that restricts commercial use — MongoDB's
SSPL constrains offering MongoDB itself as a service, not running an application on it — and recorded what an operator
must do, trademarks included. The load test of 15 October was written up with what it did not measure and the tests
recommended before production. The native review of the nine draft languages will not be arranged (the files are in
the repository for contributions); single sign-on was not tested on staging (contributions welcome); there is no e-mail
relay for now; the Verified by GS1 address stays as it is; production readiness (7.2) waits for the owner; the
Portuguese AI names (7.3) stay open; the errata material (8.1) was prepared for the owner to send.

**Forwarding** (`8673873`; ADR 0018). Before the staging round, the owner asked for a default destination for the keys
the resolver does not know — GS1's global resolver unless the operator says otherwise — and for destinations by
prefix, both switched on and off in the portal, with indicators in the overview. The resolver reads them from the
portal's database as it already reads domains and brands, so a change needs no restart. Two choices were the
recommended ones, the owner being away: the resolver of last resort stays off after installation, because switching
it on changes the answer to every unknown key (and GS1's test suite expects a 404); and a prefix rule wins over the
resolver's own records, as the owner described it — "any key with the prefix is simply sent on". The per-rule counts
come from the counts per key matched against the current rules, which spares the request log a field. Looking at the
screen showed that the side menu cut *Organisation management* (from the previous delivery): long names now wrap,
with a check. 33 mutations, all caught.

**The installation's appearance** (`fbb44ff`; ADR 0019). The owner asked for a function like the item's page brands
that lets the operator change the logo, the colours and the title *GS1 Resolver Community Edition*, with a button that
restores the original. One setting in the portal's database holds them; the portal and the home page apply it through
a small public style sheet that redefines the pages' own design tokens, and the resolver reads it as it reads brands
and forwarding. The points the owner left open took the recommended option, the owner being away: three colours
rather than every token (twelve colours would be easy to make unreadable), colours refused when white text falls
below WCAG's 4.5:1 rather than a mere warning, the title replacing the product's name in every text (the tab titles
too) and the description file keeping the software's name. Replacing the name in the texts had to happen before their
placeholders were filled, or the screen's own hint, which names the original title, would have named the new one; a
mutation showed it. 28 mutations: 27 caught (one only after it was aimed at the cache's check inside the lock, the outer one being a shortcut); the last showed the logo's own `nosniff` header to be redundant — every answer of the portal carries it — and it was removed.

Right after, the owner asked not to forget the page's HTML title and the favicon (`d23f518`). The title had been
replaced only by the pages' scripts, so the portal first showed the original, and the favicon stayed the project's. The
portal now serves its three pages with the title, logo and icon in their HTML (the home page, plain files behind the
proxy, still sets them from its script), and an icon of its own was added rather than the logo scaled down, because a
logo is usually wide and unreadable at 16 pixels. 14 more mutations, all caught; one of them was caught at first for
the wrong reason — it broke the script's syntax — and was rewritten until a check caught it for the right one.

## Session 18 — the staging tests of 21 October

The staging round of session 17's deliveries, run by the owner on the head `5251e13`, with each finding fixed as it
came.

**The space limit's Save reloaded the page** (`4797247`). Typing 0 in *Most space on disk* and saving reloaded the
page instead of refusing the value, and nothing happened after it. The space form's handler had been registered inside
the days form's handler, so it existed only once the days had been saved in the same page. The end-to-end test saved
the days first and never met that page; its space checks now start on a freshly loaded page and check that the
refusal leaves the page in place (the old code fails it).

**The linear barcode's own size** (`83b06a3`; ADR 0010 §7.7). Testing the label environments, the owner asked whether
the percentage applied to the linear barcode too — it did, each symbol at its own target — and then whether the two
sizes should be separate. The tables give each symbol its own range, and one size for both had locked the 2D symbol at
100 % beside an EAN-13 in tables 2 and 8. The EAN/UPC now takes a size of its own, by default the 2D symbol's or the
nearest its range allows; the API without the new parameter draws what it drew before. Writing the zip's README showed
that it called the percentage of the target a "magnification", which is measured against 0.330 mm and differs outside
retail: it now gives both. 16 mutations, all caught.

**New organisation's button** (`890c383`). On a wide screen the prefixes' column took the spare width and pushed
*Create organisation* to the far right. The existing check ran at 1,280 pixels, where there is little spare width, and
passed with the old layout; the new one runs at 1,920.

**A wrong check digit in the test plan.** The forwarding check used `09521234000019`, whose check digit is 3: the
resolver rightly refused it before forwarding. The plan was corrected and its other codes verified.

**Item 7.3 dropped** by the owner: the review of the Portuguese AI names will not be arranged.

**Automated requests and requests without a key counted, not listed** (`e05420a`; ADR 0006 §11). The owner found the
log flooded and proposed not recording invalid and automated requests at all. Two things in the code argued for less:
the daily counts are built from the events, so recording nothing would have changed the overview's figures; and an
invalid GS1 code read by a phone is a misprinted label, worth keeping. A count on staging decided it: of 89,500 events
in seven days, 92.6 % came from automated clients — most of them with a valid key — and 3.1 % had no key; about 125
were people. The owner chose to count those without storing them. The resolver writes one count per quarter of an hour
and per group of the aggregates (a quarter of an hour, because every time zone is a whole number of them from UTC),
and the portal reads counts wherever it reads events to count them. The events of before go once their day is counted,
rather than being converted into counts: a crash between the two halves of a conversion would count some twice. The
first test run showed that the writer's own tests feed it bare dictionaries with no key — now counted — and that the
counts' indexes must not be made with the events' (a stand-in collection has no database); a check of today's figures
was written so that it does not depend on the hour. 20 mutations, all caught.

## Session 19 — two follow-ups

While the owner ran the rest of the staging round, two of the small follow-ups were built, on the owner's request and
on the recommended options.

**Stopping a running import or link check** (`2bdae36`; ADR 0001 §3.3.1). Step 3 of item 2.3 had left the cancel button
for later. A job is stopped only where its own writes happen — after a record of an import, at a link check's progress
write — so an import never stops half way through a record, and the heartbeat, which runs in a thread of its own,
never stops one. Two cases were found while writing the tests: a stop asked as the last record is written must let the
import finish rather than call it stopped, and a worker that is shut down or dies with a job marked to stop must
cancel it rather than hand it back to the queue. The browser's request to stop sends an empty JSON body: the portal
refuses any write without one (the same-origin rule), which the first test run showed. A first time limit for the
stopped link check was too tight, because the stop is seen only at the next progress write, once a second; the test
now uses enough addresses to tell a stopped check from a finished one. 17 mutations, all caught.

**An alert when GS1's GCP length table is old** (`83b266d`; ADR 0008 §3.1). The age is counted from the date GS1
gave the list, not from the upload, so an old file uploaded today is still reported; the reminder is weekly, since
an old list makes some results less accurate and nothing stops. The end-to-end test's lists are dated, so the limit
it runs with is computed from today: the list of 17 September stays recent and the one of 1 March old whatever the day
the test runs. 12 mutations, all caught.

**Werkzeug 3.1.9** (`949ab50`). The owner asked to take the official project's pull request #129, a Dependabot bump of
the resolver's Werkzeug from 3.1.7. The data entry API pinned the same version, and the CI and the session hook install
both services' requirements in one pip command, which cannot satisfy two pins of one package: both moved. The whole
battery passed with it.

## Session 20 — the official project's pull request #128

With no new findings from staging, the owner took the recommended follow-up: compare the official project's open pull
request #128 with the fork. Of its three fixes, two were already in the fork — the resolver adds a query string to an
address that has one with `&` (`_append_query()`), and the rewritten `read_document()` answers a pair on every path.
The third, `POST /new` duplicating the links of a record that exists, was still there (`5d04806`). Taken as proposed,
it passed the first two new checks and failed the third: in MongoDB a record's `linkset` holds one object keyed by link
type URIs, not links, so `_find_matching_link()` found every object equal and `update()` replaced the type's links — a
link in another language removed the English one. The fix goes through the v3 format, as `PUT` does. The portal's
stand-in for the API appended too, and `test_mock_parity.py` had left the case out because the portal "never does
it"; it does, when two people create the same record at once and on the restore after a failed rewrite, so the
stand-in merges now and the parity program covers it. 6 mutations, the pull request's own fix among them, all caught.

Found on the way and left for the owner: `PUT` with qualifiers that no record of the key has answers 200 and writes
the links into the key's first record (official code; the portal only puts records that exist).

## Session 21 — a record the key does not have

The owner finished the staging sections of sessions 19 and 20 with nothing found, and the follow-up recommended at the
end of session 20 was taken: `PUT` with qualifiers that no record of the key has (`8dbe297`). The same fallback to the
document's first record was in `delete_links()`, so a `DELETE` of links for such a record removed the first record's
links of the same type and languages; both answer 404 now. One existing check, *PUT refuses informative qualifiers
on a batch record*, sent a batch the key did not have and passed only because the fallback checked the key's own
record; it now names a batch that exists. The first parity check of the `DELETE` asked to remove a link the first
record did not have, so the official code answered 404 as well and its mutation went uncaught; it now names one the
first record has. 8 mutations, all caught.

## Session 22 — a list of a key's records

Nothing new on staging or in the plan's threads, and nothing new in the official repository (`master` still the
fork's base; no pull request after #129). Looking for other places where the data entry API quietly wrote less than
it was sent, after session 21's fallback to the first record, found one: `_process_document_upsert()` returned after
the first entry of a document that existed, so `POST /new` with a list of several records of a registered key stored
only the first and answered 201; a new key kept a record listed twice as two entries (`9e0c266`). It came with the
official change that made a list use the upsert instead of deleting and creating the document (official commit
`aae5ebc`, for issue #121). The portal's stand-in wrote every record, so the parity program now compares lists too. 5 mutations,
all caught. The container's Chromium had moved to build 1243 while the pinned Playwright looks for 1194, so the
browser programs could not start until a folder of links gave 1243 the old names (for the session only; the hook is
unchanged).

The owner ran the sections of sessions 21 and 22 on staging the same day. The first version of the session 22 script
answered 500: the body reached the server as JSON it could not read (most likely a character changed when copying
from the browser), and the official handlers turn that into 500. The plan's script now writes the bodies to files and
checks them before sending; it passed. The same handlers, read again, showed that a `DELETE` whose body was a list
deleted the whole document, and that `POST /new` of a record without a link of its default link type answered a
status made of two dictionary keys; both answer 400 now, with a body that is not JSON (`dc3e97e`). 8 mutations, all
caught. Last, the session start hook took over the session's Chromium workaround (`c4c5192`): it reads the builds
the pinned Playwright wants and links the image's newer ones under their names; the e2e group passed with its
variables alone.

## Session 23 — browser tests that wait for the sign-in

Nothing new on staging, in the plan's threads or in the official repository. The check that failed once in session
22's battery, *wrong password message*, paused a fixed 900 ms after the click; with the sign-in slowed by 1.5 s the
old code failed it and three other checks, and the portal program stopped after its seventh. The six sign-ins of the
portal and mail programs now wait for what they expect, up to 10 s, and a timeout fails only the check that follows
(`76fa572`); the other programs' `sign_in()` helpers already waited for the overview's address. Both mutations
behaved as intended: the slow sign-in passes, a changed wrong-password text fails that one check.

The owner then ran GS1's resolver test suite on staging: a GTIN passed, two others failed with *No default link
found*, all link type tests skipped. The failing runs were on a second name of the installation (`.com.br`), the
passing one on `FQDN`; the owner suspected the item's page as default target. GS1's suite, run here unchanged with
four new scenarios, passed for the item's page and failed exactly as on staging for another name: the resolver wrote
every anchor on `FQDN`, and the suite looks for an anchor equal to the URI it asked for. The anchors, the `Link`
header, the JSON-LD `@id` and the description file's root are now on the name requested (`69063b0`, ADR 0009 §8).
The owner also approved the open question of session 22: a `DELETE` whose body names no link answers 400 instead of
deleting the whole document (`56b905d`); the standard covers resolution only. 13 mutations, all caught.

## Session 24 — robots out of the request list, and the map on the overview

The owner, back on staging, found the request list still full of robots probing random paths. Section 11 of ADR 0006
counts requests without a key instead of storing them, but a path of two segments such as
`/wp-admin/setup-config.php` reached the route `/<AI>/<value>`, which took `wp-admin` for the key. The resolver now
records a key only for a GS1 Digital Link primary key of the dictionary; events stored before leave the list at once
and are deleted once their day is counted (`a4a4f26`, ADR 0006 §12). The probes keep the official answer (400:
the staging run showed it; this record first said 404, see session 25). The owner also asked for the Requests screen's map on the overview, in the empty space under the most
scanned codes: it now shows the period's requests there, following a server administrator's choice of organisation
(`93236e7`, ADR 0006 §13). 7 mutations, all caught.

## Session 25 — people's figures count GS1 codes only

The owner ran the staging sections of sessions 23 and 24: all ticked. The robots' probes answered **400**, where the
plan said 404: the syntax check refuses such a path before the database is read, and the development test's
stand-in for the check accepted every path, so the rehearsal had given 404. The test now asks the GS1 Barcode Syntax
Engine and ADR 0006 §12 is corrected. The owner's answer to the question left open in session 24 (robots with a
browser's User-Agent counted as people in the whole installation's figures) was option A: the whole installation's
scans, shares and quality now count requests with a GS1 primary key, read from the documents per key as an
organisation's are, the requests without a GS1 code have a tile of their own, and the monitoring's 404 spikes count
primary keys only (`3e66425`, ADR 0006 §14; 10 mutations, all caught). The resolver's own `/heartbeat`, which
answered 500 in the official code, answers 200 (`6f28308`).

With the staging sections done, the owner asked for the code on `master`, made the default branch, and a release:
`master`, which still held the official `bf885fd`, was brought up to `gs1br/develop` (fast-forward), the continuous
integration runs on both branches, and the changelog's unreleased section became **3.1.0**, tagged `v3.1.0` with a
GitHub release: numbered after the official 3.0.0 it extends (same architecture and data, upgraded in place), so that
it does not read as older than the official release (2.0.0 was proposed first; 4.0 would announce a new generation,
as 3.0 did when it replaced the Node.js resolver). Development stays on `gs1br/develop`.

## Session 26 — the EPC's hexadecimal as the tag stores it

An independent encoder of label files, compared with this portal, found that the `epc-tds` library could not read the
hexadecimal of SGLN-195, GRAI-170 and GIAI-202 that the label block gave: it was padded to a whole digit, where a tag's
EPC bank is padded to a 16-bit word (TDS 2.3). The owner chose to correct `hex` in place, as nothing used the API yet:
it is padded to a multiple of 16 bits (an SGTIN-198 has 52 digits), while the NFC link `…/eh…` keeps the shorter form,
so tags already written stay the same (`68f2051`, ADR 0010 §9; 3 mutations, all caught). The comparisons with `epc-tds`
had not seen it: they ignore trailing zeros, because the library's own widths vary (50 digits for an SGTIN-198 and an
SGLN-195, 52 for a GIAI-202); the widths are now checked against the standard.
The owner confirmed the fix on staging, and it was released as **3.1.1** (tag `v3.1.1`, with a GitHub release), a
correction of 3.1.0. The branch `upstream`, the Expansion Pack offered to the official repository as a pull
request, was brought up to 3.1.1 and given one commit of its own (`d8cc51f`): without the conventions for Claude Code,
this diary and the links to it, with the official repository's addresses, and with `master` as its only branch; every
test passes on it. One branch without a version (first `upstream/3.1.0`, then `upstream/3.1.1`), updated by merging each release into it, keeps the same pull request up to date.

## Session 27 — a security assessment, phase 0: the threat model

The owner asked for a deep assessment of the resolver's security, with a view to validating it, in future, for the
codes on medicines and medical devices — leaflets, product information, safety and recall notices — against attacks
by people and by automated tools, one organisation against another, wrong data and wrong routing. Of three ways
offered, the owner chose to start with a threat model and review the code by area afterwards
([ADR 0020](adr/0020-security-assessment.md)). An AI reviewer read the code and the documents and wrote the model;
its claims were checked against the code, the most serious by running the portal and the resolver in process with the
real GS1 Barcode Syntax Engine. [`threat-model.md`](threat-model.md) describes the services and trust boundaries,
ranks the assets by their effect on patient safety, lists the entry points, the threats with the controls in place
(each with its place in the code), eighteen patient-safety hazards that are not attacks — among them the qualifier
walk-up of the standard, which answers a batch without a record of its own with the product's link of the same type —
and 31 gaps phrased as controls, with the plan of phase 1. The concrete findings (29 in the fork's code, 6 in code
that came from the official project) are kept in a private register outside the repository until they are fixed; the
open questions of the model's section 11 (intended use, the behaviour for a batch without a record, the official data
entry API on the internet, template records, approval, a second factor, availability) decide the order of the fixes.
Items 10.1 to 10.5 join the open backlog. No change to the software (`450d40e`). On 14 November the owner
chose the recommended answers to the first questions: the standard's walk-up is kept, with the level that answered
stated in the response and warnings in the portal (a strict mode per organisation optional for safety-critical link
types), and the official data entry API is closed to the internet by default, open only to listed addresses.

- A long review that can be stopped by a usage limit should write its results to disk as it goes: the first run
  stopped half-way with nothing written, the second finished from the same point.
- A public repository changes how a review is written up: a gap can be named as a missing control, but where and how
  a live weakness fails belongs in a private place until the fix is released.

## Session 28 — phase 1 of the security assessment: the data entry API closed

Phase 1 (item 10.1) began with the most severe finding in the fork's own set-up: the official data entry API, whose
one token changes every organisation's records outside the portal's rules and journal, was published by the proxy to
everyone. Following the owner's answer of 14 November, the proxy now closes `/api` and `/swaggerui` to every address
that `DATA_ENTRY_API_ALLOW` does not list ([ADR 0021](adr/0021-data-entry-api-closed.md), `8405225`). The address
must be the client's, not the host nginx's: nginx's `geo` module takes the last `X-Forwarded-For` address from a
trusted proxy only — the container's gateway when the port is bound to a loopback address, and any proxy listed in
`PROXY_TRUSTED_PROXIES` — so a forged first address changes nothing. A script run by the nginx image's entrypoint
writes the list when the container starts and leaves out entries nginx would refuse, so a typing error cannot stop
resolution. The home page lost its links to the API's documentation. With `FQDN` naming a real host, the data entry
API and the portal now refuse to start with `.env.example`'s token or the portal's example database password; MongoDB's
example password is only warned about, because the installer keeps it for a database created with it and refusing it
would have stopped an upgraded installation. 61 new checks (`home` 121, `deploy` 153; 12 mutations, all caught);
4,648 checks passed in 67 programs.

The second fix, U-001 in the private register, was in code from the official project: the resolver put the value of a
template record's batch or serial into the linkset's JSON text, so a value with quotes could replace the target
(`8c06f72`). It also covered the `{0}`/`{1}` templates of serialised keys, which had the same flaw. The fix was first
held for a private notice to GS1, as ADR 0020 said; the owner decided to fix and publish the official code's weaknesses
like the fork's own, since the notice of 29 October was never answered (ADR 0020 §2.3, amended).

- `geo` with `proxy` does what `real_ip` would, and is always built into nginx: the development build of nginx has
  no `real_ip` module, the image's has; choosing `geo` keeps the test and the image the same.
- A check that refuses to start must not stop installations that cannot avoid the value: the installer's own code
  showed which example secret it keeps.


## Session 29 — the level that answered a request

The owner postponed the staging test of the closed data entry API and asked to go on with F-003, the walk-up that
answers a batch-specific safety request with the product's link (hazard H-1 of the threat model). Four details were
decided, the recommended option each time: a strict mode answers 404 to apps and, in a browser, lists the product's
links with a notice; the safety-critical link types are the five of the threat model (`recallStatus`, `safetyInfo`,
`epil`, `smpc`, `eifu`); the strict mode stops the walk-up at the batch or serial the request names; and the
resolver's pages show a notice whenever their links come from a less specific level, in every organisation
([ADR 0022](adr/0022-answering-level.md)). The first step adds `Resolution-Anchor` and `Resolution-Match` to every
redirect and choice (`826a047`). Mock-ups of the notice, the strict mode's page and setting, and the editor's
warnings were drawn for the owner before any of them is built. 19 new checks (`resolver` 235; 6 mutations, all
caught); 4,676 checks passed in 67 programs.

The CI run of those commits failed in the home page's program, which neither changed: a wait written as a JavaScript
string is evaluated inside the page when its condition is not yet true, and the page's Content Security Policy refuses
it (`39ae563`). Step 2 followed, with the mock-ups taken as approved by the owner's standing instruction: the item's
page and the 300 page say, above the links, which level of the request has no record of its own and whose links are
shown (`1bbdb27`); the level headings now show values as printed. 11 new checks (`resolver` 246; 6 mutations, all caught); 3,778 checks passed in 49 programs and 908 in the browser ones (the documents check, run before the inventory was rebuilt, passed after it).

- A unit's record answers for its batch and variant (rule 2 of section 2.5.9), so "exact" cannot mean "names every
  qualifier of the request": a request with variant, batch and serial answered by the serial's record is exact.
- A mutation that survived is worth reading: removing the escaping of the notice's title changed nothing because the
  batch never reached the page as typed — the level labels printed the percent-encoded path (`%3Ci%3E`, `A%2FB`).


## Session 30 — the strict mode for safety-critical link types

Step 3 of [ADR 0022](adr/0022-answering-level.md), with the owner's standing instruction to take the recommended
option and carry on (the mock-ups of the strict mode's page and setting, drawn in session 29, taken as approved). An
organisation's administrators, and the server administrator for any organisation and for the codes no organisation
holds, switch on the strict mode on a new tab of the organisation's page, *Resolution* (`6879817`). With it on, a
request for `recallStatus`, `safetyInfo`, `epil`, `smpc` or `eifu` that names a batch or serial number is answered only
by a record naming it; otherwise 404 with `Resolution-Match: withheld`, and in a browser the page of a missing type
with its own title and the notice of step 2. The resolver reads the setting like the forwarding rules (at most once a
minute, the last value kept); the request log's new outcome `withheld` reaches the Requests screen and the overview.
The tenant API manages records, not an organisation's settings, so the setting stays on the portal (ADR 0022 §5
amended). 64 new checks in two new programs (`strict_resolver` 37, `strict_mode` 27) and 3 in `admin_nav_e2e`; 13
mutations, all caught.

- `HEAD` unpacked the GET's answer as two values, so a 404 carrying a header (the first one) failed with a 500: the
  three `head()` methods now pass the answer to `make_response()` whole.
- The safety-critical list lives in two images (resolver and portal) that share no code: a check of `strict_mode`
  reads the resolver's source and compares, so the two cannot drift apart unnoticed.

## Session 31 — warnings on safety-critical links and near-duplicate batches

Step 4 of [ADR 0022](adr/0022-answering-level.md), the last, with the owner's standing instruction (the mock-ups 4, 5
and 6 of session 29 taken as approved). `portal/safety.py` works out, for a record about to be saved and the other
records of its key, which safety-critical types a request for it would receive from a broader record (and whether the
strict mode withholds them), whether a product's safety links also answer for its batches, and which batch or serial
values are close to an existing one (`9114e49`). The editor asks while the record is edited and shows the boxes of the
mock-ups; the tenant API answers `warnings`; the import's preview marks the rows; the *Resolution* tab counts the
batch and serial records lacking such a link. 54 new checks in two new programs (`safety_warnings` 43,
`safety_warnings_e2e` 11); 13 mutations, all caught.

- The import's preview warns on the key's records as they will be after the import, so a file that adds a batch and
  the product's recall link together is warned about once, as the editor would have done.
- An identifier that already existed in the import dialog (`import-warnings`, the list of links that did not answer)
  made the first version of the count invisible; the end-to-end check caught it.

## Session 32 — deleting one record without rewriting the key

F-002 of the security assessment ([ADR 0020](adr/0020-security-assessment.md)), with the owner's standing
instruction (the recommended option: a record-level delete in the data entry API rather than journalling the key
before rewriting it). The official API deletes whole documents only, so deleting a batch meant deleting the product's
document and writing its other records back: a window in which every code of the product answered 404, and no record
at all if the second call failed. [ADR 0023](adr/0023-record-level-delete.md) gives the data entry API a
`DELETE` with `removeRecord` that removes one record in one conditional write of the document, and the portal uses it
for the editor's delete, the tenant API's and *Fix serial numbers*, which now writes each serial number alone before
removing the old record (`f5642c5`). 27 checks in a new program (`record_delete`), 19 in `data_entry_api` and 9 in
`mock_parity`; 12 mutations, all caught.

- The write is conditional on the records read, so a change made by another writer in between is not lost: the
  operation reads again. The general lost update of a key's document (a revision on every write) stays open.
- Nothing is written back any more, so the guard that refused a deletion when the key held a record the API now
  refuses had nothing left to guard; the check that proved it now proves the deletion goes through.

## Session 33 — the client's address behind proxies

F-004 of the security assessment, with the owner's standing instruction (the recommended option: the same trusted
proxies as [ADR 0021](adr/0021-data-entry-api-closed.md), rather than a number of proxies to skip). The portal took the
first `X-Forwarded-For` address, which the client writes, for its limits per address and its audit trail, and both
proxies appended to the header. The front-end proxy now resolves the client once with nginx's `real_ip` through its
trusted proxies, walking the header from its end, and sets that address alone for every service; the portal reads the
last address (`4d96de1`, ADR 0021 §3 amended). 13 checks in `home`, 3 in `session`; 4 mutations, all caught.

- The development nginx was built without `real_ip` while the image's and the CI's have it: a module the
  configuration starts to use must be added to the test build too, or the local test fails where production would not.
- "Set, not append" belongs to the proxy nearest the services: the host's nginx still appends, so a load balancer in
  front keeps its chain, and the trusted list decides how far back the header is believed.

## Session 34 — the name GS1 Digital Link Resolver Suite and an About page (the decision)

The owner asked for an About section like the one of their other tool, gs1-label-studio, and for a new name: the work
had outgrown an *Expansion Pack*. Owner's decisions: *GS1 Digital Link Resolver Suite* (it must keep *GS1*, *Digital
Link* and *Resolver* for search; *Studio* sounded like an editor only); the About in the portal's menu, its sign-in page
and the home page's footer, in twelve languages, naming the origin and every third-party component with its licence.
The details were taken as recommended under the standing instruction and recorded in
[ADR 0024](adr/0024-name-and-about.md) (`252c44b`); mock-ups of the menu, the page and both footers were shown first.

## Session 35 — the About page

ADR 0024's About page (`b4972fb`): `/portal/about` for anyone, drawn from `GET /portal/api/about`, with the version
written when the portal's image is built — a separate stage of `portal/Dockerfile` runs git on the checkout's `.git`,
which Compose hands over as the build context `git-dir`, and the final image receives `version.json` alone. 36 checks
in the new program `about`, 14 in `about_e2e`, 3 in `deploy`; 7 mutations, all caught. The rename itself is the next
step.

- The deploy test parsed every line of a Dockerfile with `shlex`, comments included: an apostrophe in a comment
  ("the checkout's .git") stopped it. Parse only the instructions a check reads.
- An address taken from a checkout's configuration can carry a token (a CI or a proxy writes one into `origin`):
  anything the software shows from it is rebuilt from its host and path, never passed on.

## Session 36 — the name GS1 Digital Link Resolver Suite

ADR 0024's rename (`71ef8d2`): the README, the documents, the upgrade script and the default privacy notice say
*GS1 Digital Link Resolver Suite*, and so do the pages' default titles (portal, home page, resolver); the resolver's
description file and the official services' OpenAPI titles keep *GS1 Resolver Community Edition*. Earlier entries of
this history and of the changelog keep the old names. 5 new checks in `appearance`; 2 mutations, both caught.

- Saving the appearance with an empty title stored the default of the time, so renaming the default would have left
  every such installation on the old name, now looking like the operator's choice. A stored former default is read as
  today's (`FORMER_TITLES`, in the portal and in the resolver), and saving again stores the new one.

## Session 37 — no sign-in lock by user name

The fifth finding of the security assessment's phase 1 (`5527110`): wrong passwords delay a user name from the address
they came from (three free, then 15 seconds doubling up to 15 minutes) and limit an address to 20 failures in 15
minutes; no user name is locked from every address, so nobody can keep its owner out. A successful sign-in no longer
clears its address's count, and the password change in *Options* counts only the signed-in user's own mistakes. The
security message at five failures says the account is not locked (`sign-in-failures`, twelve languages), and a new
message code `auth.wait` gives the wait in seconds. 18 new checks in `store`, `session` and `mail`; 8 mutations, all
caught.

## Session 38 — single sign-on: domains proved, the provider's subject

The sixth and seventh findings of the security assessment's phase 1, in one record
([ADR 0025](adr/0025-sso-domain-proof-and-subject.md)) and one code commit (`1699d51`): an e-mail domain of a single
sign-on configuration signs people in only once proved by a DNS TXT record (`gs1resolver-sso=<token>` at
`_gs1resolver.<domain>`) or a server administrator's approval, and in one configuration at most; the provider must say
the e-mail is verified, unless the configuration says it never does; the account is bound to the provider's issuer and
subject at its first sign-in, and an administrator forgets the binding on the *Users* screen. Configurations saved
earlier keep their domains, marked as accepted at the upgrade. 33 new checks in `sso` and `sso_e2e`; 15 mutations, all
caught after one check was added. The session also added F-005's staging steps to the test plan of sessions 32 to 37, and fixed finding F-017 (`8b6d643`):
the operator's provider test was open to any organisation's administrator.

## Session 39 — the journal written first and sealed

The eighth finding of the security assessment's phase 1, step 1 of its record
([ADR 0026](adr/0026-journal-integrity.md)), in one code commit (`ad116df`): a record change is journalled before the
data entry API is called and refused when the journal cannot be written, a failed one followed by `change-failed`;
every event is sealed in a hash chain per audit trail and retention category, with an HMAC whose key
(`PORTAL_JOURNAL_KEY`) stays outside the database; events of earlier versions are sealed at the upgrade;
administrators verify the chains on the Audit trail screen and keep their heads as receipts, and the worker verifies
them daily and logs the heads. A new test program (`journal`, 27 checks) and 32 new checks in `store`, which also runs
against a real MongoDB in the continuous integration; 25 mutations, all caught after one check was added. Insert-only
access to the journal and an alert by e-mail are the record's step 2.

## Session 40 — an alert when a chain of the journal breaks

The first half of step 2 of [ADR 0026](adr/0026-journal-integrity.md) (§2.5.1), in one code commit (`30c81d5`): the
daily verification of the journal's chains and every administrator's *Verify integrity* keep their result, and the
monitoring of [ADR 0008](adr/0008-monitoring-and-alerts.md) gains the check `journal`, an alert by e-mail to the
server administrators while a chain is broken, reminded daily and resolved when every chain is whole again; a wrong
receipt never alerts. Two messages and five screen texts in the twelve languages; 15 new checks in `monitor`; 7
mutations, all caught. Insert-only access to the journal, in a database of its own, is the rest of step 2.

## Session 41 — the journal insert-only, in a database of its own

The rest of step 2 of [ADR 0026](adr/0026-journal-integrity.md) (§2.5.2), in one code commit (`e51f0c1`): the journal
and its chain heads move to a database of their own, `<PORTAL_DB_NAME>_journal`, where the portal's MongoDB user holds
a role that reads and inserts events (and moves heads forward) but cannot change, delete or index them. `portal-db-init`
moves an existing journal there once — sealed events kept, nothing dropped unless every event is found again, a
collection that reappears afterwards reported and left —, makes the indexes, applies retention changes and seals only
the events it moved, with the root user; the portal's start-up leaves those steps to it when refused. Nine new
checks in `store` and two in `journal` on mongomock, sixteen more in `store_mongodb` against a real MongoDB in the
continuous integration (the role's exact privileges and every refusal); 11 mutations, all caught. Operators take a
backup before the update.

## Session 42 — no lost update on a key's document

Finding F-009 of the security assessment, in one code commit (`875db4b`; [ADR 0027](adr/0027-conditional-writes.md)):
every write of the data entry API goes through one path that writes the key's document only while it is still the
one read — `write_document_if_unchanged()`, whose filter names every field of the document, or `create_document()`
for a new key — and, when another writer changed it in between, reads it again and applies the change on top; after
three attempts it answers 409 with nothing written. The official unconditional replace (`update_document()`) is gone;
a list sent to `POST /new` stops at the item not written; the portal answers the 409 as `upstream.conflict` in twelve
languages, and the tenant API documents it. 10 new checks in `data_entry_api` and 11 in `record_delete`; 8 mutations,
all caught. Left for later: a revision carried from the editor's read to its save, so that a save from a record
opened earlier is refused rather than replacing another user's save of the same record.

| Area | 1.0.0 (session 1) | Now |
|---|---|---|
| Identification | GTIN + optional batch | 16 primary keys and 9 qualifiers, with the combinations of the standard |
| Labels | PNG/SVG, HRI on/off, optional branding | HRI full/key/none, QR version and correction, data attributes, no branding |
| Finding records | open one GTIN at a time | record list, text search, filters by key type, qualifier, author and link problems, code search, other records of a key |
| Bulk work | none | XLSX/CSV export and two-step import |
| Usage | nothing recorded | every resolution request logged without personal data, daily counts per key, a Requests screen per scope |
| Integration | the official data entry API and its single master token | a versioned API for each organisation's systems, with API keys (scopes, prefixes, expiry, a request limit) and an OpenAPI description |
| Quality of targets | none | link checker in the editor, for every record and on import |
| Accounts | users from the command line, all equal | roles, prefixes, organisations (tenants) with their own users and audit trail, a server administrator with support access, users screen, temporary passwords or invitations by e-mail, password recovery by e-mail, security notices, history, audit trail, in the portal's own database |
| Installation | manual, with a patch | git fork, layered configuration, Ubuntu installer, backup |
| Resolution | GTIN and batch, compressed links of Digital Link 1.1 | every key and qualifier, the rules of Resolver 1.2.1, EPC binary strings from NFC tags (`/eh…`, `/ex…`) |
| Tests | 69 checks | 2,133 checks in 28 test programs (one of them GS1's own test suite), plus the installer test (87); run through pytest and on GitHub Actions, the portal and its job workers also on a real MongoDB |
| Deployment | one container per service, Flask's built-in server, the proxy restarted by hand | any number of replicas of the four stateless services (set in `.env`), gunicorn in every web service, a proxy that follows replicas through Docker's DNS |
| Documentation | README of the package, handover | README, user guide, features, history, developer guide (in English; also in Portuguese until 14 October), extensions documentation, changelog |

## Decisions that stay unless deliberately revisited

1. Official variable names and behaviour are kept; deliberate changes are documented in the changelog.
2. No instance values in the code: domain from `FQDN`, operator from `RESOLVER_ORG_*` / `RESOLVER_CONTACT_*`.
3. The portal is the back end between the browser and the API; the token never reaches the browser.
4. Validation mirrors the GS1 Barcode Syntax Engine; deliberate limits are documented. Since session 11 the
   keys, qualifiers and formats are built from the dictionary of the one engine release written in
   `docker-compose.yml`, which every service uses ([ADR 0003](adr/0003-gs1-rules-from-the-dictionary.md)).
5. Resolver: an unknown `linkType` is a 404 (required by the standard); walk-up serial → batch → variant →
   key; query strings are passed on unchanged and never judged.
6. Roles reader < editor < admin are checked on every call; GS1 Company Prefixes limit every screen. A
   record belongs to the tenant whose prefix starts its key, or to the operator; every call is limited to the
   tenant of the request; the server administrator reaches a tenant's data only through recorded, read-only
   support access ([ADR 0002](adr/0002-tenants.md)).
7. The portal's data (users, record metadata, journal, sign-in failures, caches) lives in a database of
   its own in the installation's MongoDB, reached with a user limited to it, and is in the daily backup;
   the session key comes from `.env` ([ADR 0001](adr/0001-portal-state-in-mongodb.md); until session 9,
   files in the configuration volume).
8. Labels: X = 0.495 mm, 2.2 mm text, 4X quiet zone; error correction exactly as chosen; no GS1 branding.
9. Data attributes go only into the QR code and are validated by GS1's engine.
10. Imports and link checks are jobs in the portal's database, run by the `portal-worker` service; nothing in
    the portal depends on the memory of one process. The resolver, the data entry API, the portal and the
    worker run as `*_REPLICAS` containers set in `.env`, the web services under gunicorn with several
    processes; the proxy finds the replicas through Docker's DNS; the database and the proxy run once
    (ADR 0001, step 4).
11. Registration follows Resolver 2.5.9: with a serial number, the batch and variant are informative
    qualifiers of the record; every qualified record should have its key's own record above it.
12. EPC binary strings are decoded from GS1's TDT artefacts, shipped unchanged; key qualifiers from the tag
    go to the path, data attributes to the query string; a `++` hostname is ignored.
13. Linksets write `gs1:` link types in `https://ref.gs1.org/voc/` (Resolver 2.14); stored documents keep
    the official `https://gs1.org/voc/` keys.
14. E-mail goes through a relay the operator chooses, as jobs of the worker; without a relay nothing changes.
    Single-use links are stored as hashes and carried in the fragment of the address; password recovery answers
    the same for everyone; security notices cannot be switched off ([ADR 0004](adr/0004-e-mail.md)).
15. Organisations' systems use the portal's own versioned API (`/portal/api/v1`) with keys their administrators
    create; a key acts as a user of its organisation would, under every rule of the portal; only the hash of a key
    is kept ([ADR 0005](adr/0005-tenant-api.md)).
16. The resolver records each request it answers, in the background and without anything that identifies the person
    who scanned; raw events expire, daily counts per key last; whose events they are is decided at query time from the
    key ([ADR 0006](adr/0006-resolver-request-log.md)).
17. The documentation is written in British English only; the software's own texts (portal, resolver pages, home
    page, e-mail) stay in Brazilian Portuguese and British English.
18. Development happens in Claude Code cloud sessions that push to `gs1br/develop` directly; `CLAUDE.md` holds the
    conventions and a session start hook prepares the tests as the CI does.
19. The portal opens on the overview after sign-in; its figures are computed on request from what the request log
    and the journal keep, in the scope of the user ([ADR 0007](adr/0007-overview-indicators.md)).
20. The worker monitors the installation and e-mails the administrators on a change of state, never on every round
    ([ADR 0008](adr/0008-monitoring-and-alerts.md)).
21. An organisation's domain answers only for its own keys; a verified domain stays verified
    ([ADR 0009](adr/0009-tenant-domains.md)).
22. Labels keep their default exactly; sizes are magnifications of both targets; the PDF is written by the portal
    ([ADR 0010](adr/0010-label-studio.md)).

## Lessons learnt

- Comparing with an independent library proves agreement, not correctness: the EPC decoder and `epc-tds` agreed for
  months on a key one digit too long. Check the cases a library is likely to get wrong against the standard itself.
- An encoder written as the inverse of a decoder, from the same machine-readable definitions, can be tested by the
  round trip on every case; that round trip is what found the decoder's defect.
- A list of features is only as good as the proof behind it: tying each feature to named checks found three features
  nobody had tested.

- Test with data created by other tools; official example records exposed assumptions.
- nginx resolves upstream names at start-up: the proxy must restart when a service is recreated. Since
  session 9 it asks Docker's DNS again every 10 seconds (`resolve`, nginx 1.27.3 or later), which also finds
  replicas added after it started; a restart would not have.
- `docker compose restart` keeps the old environment; use `up -d` after editing `.env`.
- The syntax engine refuses some combinations the URI grammar allows (22 on ITIP): check with the engine.
- The GS1 §4.10 grammar has a typing error (`shipToaAdd…` for (4302)/(4303)).
- Check claims against the code before documenting them.
- Show layouts as images before building them.
- Read the standard's ranking rules as well as its sets: rule 4 of 2.5.9 also orders the records (a serial
  number before a batch), which the walk-up had not followed.
- A test double hides what the real component checks: the proxy test's mock upstream accepted any Host
  header, so the `resolver_web` upstream of item 1.5 (refused by Werkzeug) passed every test and broke
  every resolution on staging. Check resolutions through the proxy after each installation, not only
  `/portal/healthz`.
- Machine-readable artefacts and worked examples have errors too (a field name in a TDT draft, headers in
  annex E.3): decode every published vector and compare with an independent implementation.
- Read the processing model, not only the data: the SGCN-96 artefact needs the EXTRACT rules of its BINARY
  level, which a reading of the output level alone missed.
- Run a conformance suite in the sandbox before running it for real: its unchanged code against the real
  resolver code predicted the staging result and found the one divergence before the owner's run.
- A test suite encodes its authors' reading of the standard: check each failure against the text before
  changing the code (E12).
- When the real database cannot run where the tests are written, a compatible stand-in can still exercise
  what mongomock cannot (separate processes sharing one database), but its own gaps must be told apart from
  defects: FerretDB 1.24 has no TTL indexes and refuses nested arrays and keys containing a dot, which
  MongoDB accepts.
- A worker must say that it is alive: without announcements, a job queued with no worker running waits in
  silence, and nothing tells the user or the installer why.
- A file that other processes may read at the same moment must appear complete: write it under another name
  and link or rename it into place. To test such a race, make the slow part slower in the test rather than
  hoping concurrent starts will meet.
- Check a plan against the way it will be operated: restarting the proxy when a service is recreated works
  for one container per service, not for a container added beside the others.
- A tool from another packager behaves differently in small ways: Ubuntu's and nginx.org's nginx keep their
  temporary folders in different places. Reproduce the CI runner's conditions (the package's paths, a user who
  is not root) before blaming the code.
- Before adding a dimension to access control, find the one place every route already passes through
  (`allowed()`): changing it there limits every route at once, and the existing tests show nothing else moved.
- A new owner for everything unassigned (the operator) lets a model arrive without a migration: until the first
  tenant exists, every rule gives the old answer.
- A list of files kept by hand in a Dockerfile drifts from the code: a new module was missing from the image
  while every test passed, because the tests ran the source tree. Test what the image will hold.
- Before generating a table that replaces a hand-written one, compare the two: the differences are either the
  generator's mistakes or the old table's, and both need a decision.
- A test of a new feature reads what the old code writes: checking the installer's `.env` for the relay found
  settings written twice, the old value last, a defect older than the feature. Check the output, not only the
  values that were meant to change.
- A link that differs from the open page only after `#` does not load the page again: code that reads the
  fragment at load time must also listen for `hashchange`. The same holds for what a view leaves behind: a key shown
  once stayed in the page when the view changed, until leaving the view removed it.
- A message catalogue kept by hand can hold one key twice, and the second silently wins: a test now refuses it.
- A test double can do more than the real thing in a way that hides a defect: mongomock removes expired documents
  when they are read, so an expiry of zero days looked like a log switched off. Check the side effect itself (what
  was written), not only what a query returns.
- Hold a test double to the real component with a test that runs both: a stand-in corrected by hand drifts again, a
  comparison fails as soon as it does (item 9.1, bug B1).
- A test that uses a dated fixture against a limit counted from today changes its answer with the calendar: compute
  the limit from today in the test, so the fixture stays on the same side of it.
- A mutation that makes the code loop for ever is caught (the test cannot pass) but can stop a mutation loop that
  waits on it: give each run its own time limit and treat a timeout as caught.
- A rule about "requests without a key" is only as good as the place that decides what a key is: the route took any
  first segment for one. Name the set (the dictionary's primary keys) where the value is first read.
- A fix from elsewhere is a proposal: test it against the data as stored before taking it. The official pull request
  #128 reused a helper written for the v3 format on MongoDB's linkset objects, and only a check with a second
  language showed it.
- A comparison that ignores a difference to get past a library's quirk can hide a real defect: the tests compared the
  EPC with `epc-tds` without the trailing zeros (its own widths vary), and the short hexadecimal went unnoticed. What
  a tolerance leaves out needs a check of its own against the standard.

## Open items

- Security notice to the official maintainers about the public `GET /api/index`: sent on 29 October 2026; the pull
  request from `upstream` waits for their answer.
- Rotation of the development secrets of the staging installation, with `scripts/rotate-secrets.sh` (item 7.2).
- A fresh installation with `scripts/install.sh` on a clean machine (only the re-run path is proven).
- The off-server backup copy's destination and a restore rehearsal on the servers (`BACKUP_COPY_TO`,
  `scripts/restore-rehearsal.sh`, item 7.2); the load test's rehearsal on staging (item 7.4).
- The items delivered in session 14 (4.2 to 7.4 and the "later" list) are still to be confirmed on staging.
- Items 2.4, 2.5, 3.1, 3.2 and 4.1 were confirmed on staging and in CI on 14 October (session 13); a real e-mail
  relay for staging and production is still to be set up.
- The resolver's own `/heartbeat` answered 500 in the official code (a Flask-RESTX resource returned a `jsonify`
  response inside a tuple): fixed in session 25 (`6f28308`), to be offered upstream with the other fixes.

Next steps: the open backlog, in the agreed order, is in the README ([Open backlog](../README.md#open-backlog)).

## Session 43 — a language or market not served

Finding F-010 of the security assessment, in one code commit (`9f28dab`; [ADR 0028](adr/0028-language-fallback.md)):
the resolver keeps the standard's choice among links by language and context, and now says when the links it gives
do not serve them — the header `Resolution-Fallback` (`language`, `context`) on a 307 or 300, judged on the default
link's own languages for a plain scan, with links that declare no language or context serving everyone. For the five
safety-critical types a browser receives the page of a choice with every link of the type and a notice in its language
instead of the redirect; apps keep the redirect with the header, and GS1's suite is unaffected. The portal warns on
safety-critical links marked `und` and on languages a record has for other links but not for its safety-critical
ones, by the resolver's own rule. A new program, `language_resolver` (32 checks), 16 new checks in `safety_warnings`
and one in `resolver`; 16 mutations, all caught. Left for later: a field in the request log for answers not served,
and a list of an organisation's languages and markets.

## Session 44 — requests to addresses users choose

Finding F-011 of the security assessment, in one code commit (`0d23833`; [ADR 0029](adr/0029-outbound-requests.md)):
the link checker, single sign-on's discovery, keys and token exchange, and the check of a QR code domain checked a
name's addresses and then let the HTTP library resolve it again, so a name whose answer changed reached the server's
network. A new module, `portal/outbound.py`, resolves the name once, checks every address (IPv4 inside IPv6 forms
included) and connects to a checked one while keeping the name for the `Host` header, SNI and the certificate; no
redirects, no proxy from the environment, user information refused, three addresses tried at most. The link checker
contacts HTTPS addresses only (`linkcheck.insecureAddress`), sends at most two requests to one host at once, and an
organisation runs one check of many addresses at a time (`linkcheck.busy`). A new program, `outbound` (55 checks), 14
new checks in `linkcheck` and 2 in `jobs`; 17 mutations, all caught. Left for later: a daily budget of addresses per
organisation, and the operator's own monitoring probe still connects by name.

## Session 45 — the official services without MongoDB's root user

Finding F-012 of the security assessment, in one code commit (`3e92870`;
[ADR 0030](adr/0030-least-privilege-services.md)): the resolver, which parses every anonymous request, and the data
entry API connected to MongoDB as its root user and ran as root in their containers; a manual start without `.env`
published MongoDB and the proxy on every interface with the example credentials. `portal-db-init`, now the only service
given the root connection, also makes a user per official service in `admin`, each with a role of its own (the
resolver: `find` on the records and on five collections of the portal's database, writes to its request log; the data
entry API: the records only); both services connect through `service_db.py` and refuse the example passwords of their
users on a real domain; both images run as a system user; MongoDB and the proxy are published on loopback unless
`.env` says otherwise; the installer and the rotation script handle the two new passwords. A new program,
`least_privilege` (44 checks), 10 new checks in `deploy`, 4 in `install` and 22 against a real MongoDB in
`store_mongodb`; 28 mutations, all caught. The scan of the resolver's code found `forwarding_rules`, read through a
module constant, which a first version of the role had left out: a role written from a reading of the code needs a
check that reads the code too. No screen changed, so the portal's user guide is unchanged. Left for later: read-only
file systems, the proxy's master process as root, and MongoDB's example root password only warned about.

## Session 46 — request limits per address; anonymous events counted

Finding F-013 of the security assessment, in one code commit (`c89c362`;
[ADR 0031](adr/0031-request-limits.md)): nothing limited how many requests one address could send, and requests anyone
can make wrote to the database each time — a failed sign-in with a new user name a journal event, every call of the
tenant API an `api_requests` document, with or without a valid key. The installation's proxy now limits each client
address (an IPv6 address with its `/64`) for resolution, the portal and sign-in, and its connections, each a
`PROXY_LIMIT_*` setting with exempt addresses, answering 429 with `Retry-After` itself; calls without a valid key are
counted per minute in one document, and failed sign-ins naming no account per hour, written to the operator's trail
as one event an hour by the housekeeping. 46 new checks in `home`, 8 in `requestlog`, 10 in `session`, 2 in `sso`, 1 in
`special_chars`; 27 mutations, all caught. The defaults are generous on purpose (an office behind one address); an
attacker with many addresses still gets each address's share, and the cost of individual paths is left for the code
review.

## Session 47 — spreadsheet imports read one row at a time

Finding F-014 of the security assessment, in one code commit (`a5255c4`;
[ADR 0032](adr/0032-spreadsheet-reading-limits.md)): the import limited the file's size and its data rows, but read the
whole first sheet before counting them, every row padded to the widest. An Excel file is a ZIP archive, so its size
said little: a 4 KB file named a row a million rows down, a 69 KB file with a cell in column XFD took 1.1 GB of memory,
and a part of a few kilobytes could unpack into gigabytes. `sheet.read_table()` now reads rows one at a time and stops
at the first data row past the limit, reads the first 64 columns of a row, keeps blank rows as one shared list (the
row numbers stay right), reads no row after Excel's last one, and unpacks an XLSX file's parts before opening it,
refusing more than 32 MB (*import.unpackedTooBig*, twelve languages) or parts compressed otherwise than Excel does.
The worst file at the size limit now takes about a third of a second and 60 MB. The preview stays in the web request:
moving it to the worker would change the dialog for a cost the limits already bound. 15 new checks in `sheet`, 1 in
`jobs`; 16 mutations, all caught (the one that first survived, blank rows converted cell by cell, got its own check).

## Session 48 — the supply chain fixed by content

Finding F-015 of the security assessment, step 1, in one code commit (`9fa53ee`;
[ADR 0033](adr/0033-supply-chain.md)). The portal's Python dependencies were ranges and nothing carried a hash; every
base image and action was a mutable tag; the resolver's and the data entry API's images piped NodeSource's setup script
into `bash` and ran `npm init es6`, which fetches and runs the newest `create-es6`; nothing proposed updates and no
policy said how to report a weakness. Every Python service now installs a lock file with the SHA-256 of each package
file (`--require-hashes --no-deps`), written by `dev-tests/lock-dependencies.sh` with uv: the development tests'
environment first, each service's inside it, so that the CI, the cloud sessions and the images share one resolution.
Node.js comes from the official image by digest and `gs1encoder` from `package-lock.json`, checked against
`x-gs1-syntax-engine` at build; every image is named by tag and digest (looked up on Docker Hub and on its public
mirror, which agree), every action by commit; `.github/dependabot.yml` proposes the updates weekly and `SECURITY.md`
points to GitHub's private vulnerability reporting. Scanning for known vulnerabilities and an SBOM, which need the
images built in the CI, are step 2. A new program, `test_supply_chain.py` (164 checks); 34 mutations, all caught. The
images themselves could not be built in this sandbox: the staging test plan builds them.

## Session 49 — known vulnerabilities looked for; an SBOM per release

Finding F-015 of the security assessment, step 2 and last, in one code commit (`076c63c`;
[ADR 0033](adr/0033-supply-chain.md) §2.2). A new workflow, `.github/workflows/supply-chain.yml`, runs on every change
of a lock file, a Dockerfile or a workflow, every Monday, by hand and on a release: pip-audit and npm audit read the
lock files (`.github/supply-chain/audit.py` fails on a vulnerability with a correction, not accepted, and on a missing
report), the five images are built and scanned by Trivy (HIGH and CRITICAL with a correction fail), and Trivy writes a
CycloneDX SBOM of each image, kept as the run's artefact and attached to each release by the only job allowed to write.
pip-audit comes from a lock with hashes, Trivy by version and SHA-256 (not through its GitHub Action, whose tags were
replaced by a credential stealer in March 2026); accepted vulnerabilities need a reason and expire within 90 days.
Run in the sandbox before the workflow existed, the scan found 48 known vulnerabilities with corrections in the locks
of session 48: Pillow 12.3.0 and PyMongo 4.16.0, now 13.0.0 and 4.19.0 (also in the official services' pins).
The workflow's first run on GitHub built the five images (the first build since session 48) and failed on two: the
proxy's libxml2, corrected by `apk upgrade` in its Dockerfile, and files of the official MongoDB image (`gosu`, the
database tools, `js-yaml`), reviewed and accepted for those paths only until 19 February 2027 (`30f5879`).
`test_supply_chain.py` 164 → 222 checks; 31 mutations, all caught.

## Session 50 — signing out ends the session everywhere

Finding F-016 of the security assessment in one code commit (`9424d30`; [ADR 0034](adr/0034-session-records.md)).
The portal's session was a signed cookie and nothing more: signing out cleared it in one browser, and a copy kept
working until its limits; an account or organisation disabled and enabled again brought a copy back to life. Each
sign-in now opens a record in the new `sessions` collection (`portal/sessions.py`), named by a random id of 256 bits
in the cookie and stored as its SHA-256, renewed at most once a minute and removed by a TTL index. Signing out removes
it; `users.py` and `tenants.py` remove a user's records when the password is set or cleared and when the account is
disabled or removed or its organisation disabled, and a password change gives the browser a new id. Cookies signed
before the change carry no id: everyone signs in once more. `test_session.py` 53 → 78 checks, `test_store_mongodb.py`
282 → 284 (the records on a real MongoDB, TTL included); 17 mutations, all caught. No new screen or text.

## Session 51 — domain claims that expire, proofs that lapse

Finding F-018 of the security assessment, and the residual of F-006, in one code commit (`5405e90`;
[ADR 0035](adr/0035-domain-claims-and-lapsed-proofs.md)). A QR code domain was unique from the moment it was added:
an organisation could add another's domain, never prove it, and keep the rightful owner out; and a verified domain, or a
single sign-on DNS proof, stayed proved for ever, even after the domain changed hands. A domain not yet verified is now
a claim under the key `"<name> <tenant>"`, deleted by a TTL index after 7 days; several organisations may claim a name
and the first proved becomes the domain under its own name, which is all the resolver and the host script read. The
worker's daily look at each record (`app.recheck_domains()`) now acts on what it finds: missing for 7 days, a domain
lapses — still served, no longer offered for new labels, journalled and told to its administrators by a new alert in
twelve languages — and another organisation that proves it takes it over; a lapsed sign-on proof still signs people in
but no longer blocks another configuration. `test_domains.py` 71 → 104 checks, `test_sso.py` 95 → 112,
`test_domains_e2e.py` 41 → 44, `test_sso_e2e.py` 21 → 23, `test_store_mongodb.py` 284 → 285 (the TTL index on a real
MongoDB); 32 mutations, all caught.

## Session 52 — user names and e-mail addresses of other organisations

Finding F-019 of the security assessment, in one code commit (`0f432e2`;
[ADR 0036](adr/0036-names-and-addresses-across-organisations.md)). An organisation's administrator could learn from a
refusal that a user name or an e-mail address belonged to someone in another organisation, one guess at a time and
without limit. An address is now unique within an organisation (the operator's users are one scope), so its refusal
says nothing about other organisations; password recovery by an address sends a link to each account that has it, and
single sign-on looks for the account only in the configuration's organisation. User names stay the installation's
sign-in names: an organisation's administrator who meets five already taken within 15 minutes creates no user for
15 minutes (`users.nameLimit`, twelve languages), and each name of another organisation tried is journalled as
`user-create-refused` in the operator's trail. `test_tenants.py` 82 → 96 checks, `test_mail.py` 138 → 139,
`test_sso.py` 112 → 113; 15 mutations, all caught.

## Session 53 — target addresses

Finding F-020 of the security assessment, in one code commit (`806ff42`;
[ADR 0037](adr/0037-target-addresses.md)). The portal accepted any `https:` target without spaces or control
characters: a user name before the host (`https://brand@evil…`, which opens the second name), an IP address in any of
the forms a browser still reads as one (`2130706433`, `0x7f.1`, full-width digits), and names that reach devices on
the scanning person's own network (`localhost`, `.local`, `.internal`…). These forms are now refused for every
organisation, with a message of their own in twelve languages, wherever a target enters through the portal — the
editor, imports, the tenant API, a restored version — and in forwarding destinations. An organisation's
administrators (and the server administrators, also for the codes no organisation holds) may in addition list the
hosts its links may point to (organisation's page, *Targets*, `portal/targets.py`): empty accepts any public host, as
before; with hosts listed, each target must be one of them or a name under one, the item's page excepted.
`test_targets.py`, a new program, 94 checks, and the *Targets* tab in `test_admin_nav_e2e.py`; 29 mutations, 27
caught and 2 removed with the redundant code they mutated. A check of `test_mail_e2e.py` now accepts the sign-in page
with `?reason=expired` (`4a6d09b`). The guide's *Domains* screenshot, left from session 51, was taken again.

## Session 54 — the browser's rules

Finding F-021 of the security assessment, in one code commit (`7447750`;
[ADR 0038](adr/0038-browser-hardening.md)). Only the home page had a Content-Security-Policy. Now every answer has
one: the portal's pages may run only its own script files and style sheets (they hold no inline code, which a check
on the files keeps so), with `Cross-Origin-Opener-Policy`; the resolver's pages run and style only their own elements,
by a nonce drawn for each answer, and the item's page loads nothing from other sites; the Swagger UI of the data entry
API calls only the installation; every other answer may load nothing, and none may be framed. The installation's
proxy sends `Strict-Transport-Security` for a year on every answer to a request made over HTTPS. The portal keeps the
installation's name: a host name of its own was weighed and left as a residual. Every portal browser program now
imports `csp_guard.py`, which fails it on any policy message from Chromium, so the whole e2e group runs under the
policy; the resolver's pages and the Swagger UI are opened in Chromium too. 23 mutations, all caught.

## Session 55 — the installation's own names

Finding F-022 of the security assessment, in one code commit (`e8e7a23`;
[ADR 0039](adr/0039-known-public-names.md)). Since session 23 (ADR 0009 §8) the resolver wrote the name a request was
made on in its anchors, headers and description file, so that GS1's suite passes on a second name; it took any valid
host name, trusting the host's nginx to let only the installation's names through. The installer's site is the host's
default for every name, though, so a forged `Host` came back in the answers — harmless to the client that forged it,
harmful behind a shared cache that does not key on the host. The resolver now writes a name only when it is `FQDN`,
an organisation's verified domain, or one listed in a new setting, `FQDN_ALIASES`; any other gets `FQDN`. The option
ADR 0009 had weighed and set aside, a list in `.env`, is the one taken now. The redirects nginx writes itself carried
the client's `Host` too: the installation's proxy now writes them as paths, and the installer's certificate site
redirects plain HTTP to its own name. Refusing unknown names with 421 was weighed and not taken. 9 mutations, all
caught.

## Session 60 — only the resolver on an organisation's domain

Finding F-027 of the security assessment, in one code commit (`f6054b0`;
[ADR 0045](adr/0045-organisation-domains-resolver-only.md)). The host's site of an organisation's own domain was written
from the installer's template, which passes every path to the installation: the domain served the operator's portal —
a sign-in page under a name the organisation controls — and the official data entry API as well as its codes.
`custom-domains.sh` now writes a rule file that answers the portal's addresses with a redirect to the installation's
portal and the data entry API with 404, includes it in every organisation's site, and gives it to the sites written
before at its next run, nginx tested first and a refused site put back. While fixing it, stems such as `/portal` or
`/api…` turned out to be accepted although codes printed under them could never resolve: the portal refuses them now.
A list of the names allowed to reach the portal, in the installation's proxy, and a plain 404 for the portal's
addresses were weighed and not taken. `test_deploy.py` (with a real nginx) and `test_domains.py` gained the checks; 18
mutations, all caught. The message of a refused stem names the words now, in the twelve languages.

## Session 59 — encrypted backups and sealed secrets

Finding F-026 of the security assessment, in one code commit (`513b9a5`;
[ADR 0044](adr/0044-encrypted-backups-and-sealed-secrets.md)). The nightly backup wrote gzip archives of every
database — users with their password hashes and e-mail addresses, the organisations, the journal, the single sign-on
configurations — readable by whoever held a copy, the off-server one included; and each organisation's OpenID Connect
client secret, which the portal must send back to the provider and so cannot hash, was stored as text. Each archive is
now encrypted with age as it is written, to the public key of a backup key the installer (or the first run) creates
and to the public keys of `BACKUP_RECIPIENTS`, so that the server can even be left unable to read its own backups; age
missing fails the run instead of writing in clear; the restore rehearsal decrypts. The client secrets are sealed with
AES-256-GCM under `PORTAL_DATA_KEY` (or a key of the configuration volume), bound to their configuration; the portal
seals earlier ones when it starts, opens those of an earlier key (`PORTAL_DATA_KEY_PREVIOUS`, written by
`rotate-secrets.sh data`), and never sends one that no key opens — the screen asks for it again. A passphrase with
`openssl` (no integrity) or `gpg` (the passphrase on the server), and a key derived from the session key (rotating it
would lose every secret), were weighed and not taken. `test_deploy.py`, `test_install.sh` and `test_sso.py` gained the
checks; 23 mutations, all caught. Two new interface texts, in the twelve languages.

## Session 58 — access logs

Finding F-025 of the security assessment, in one code commit (`909b826`;
[ADR 0043](adr/0043-access-logs.md)). The request log was designed to keep no scanner's address, User-Agent or
serial number, and the default privacy notice says so; but the front-end proxy's access log kept all of them for every
request (nginx's `main` format: the client's address, the whole request line with its query string, the referrer and
the User-Agent), gunicorn in the three web services kept the request line, the referrer and the User-Agent, the host's
nginx kept its own `combined` log, and Docker kept the containers' output without a limit. The proxy's log is now
minimal by default — the time, the method, the path's first segment when it is a word or an application identifier
(else `/...`), the status, the size and the time taken — and `PROXY_ACCESS_LOG` chooses `full` (the former line) or
`off`; the request limits' refusals leave the error log except with `full`; gunicorn and the host's sites write no
access log; every service keeps at most `LOG_MAX_FILES` files of `LOG_MAX_SIZE`. Turning every log off, and a
truncated address, were weighed and not taken. `test_home.py`, `test_deploy.py` and `test_install.sh` gained the
checks; 17 mutations, all caught. No new interface text.

The same session fixed a test that failed only in the first five minutes after midnight in the tests' time zone
(`23be98d`): `test_requestlog.py` read the day's aggregates on the day of its clock, while its events were five minutes
earlier, on the day before (the MongoDB job of CI run 44978787931 started at 00:03 in São Paulo).

## Session 57 — a queued import and its account

Finding F-024 of the security assessment, in one code commit (`4bb4928`;
[ADR 0041](adr/0041-queued-import-account.md)). An import is applied in the browser and written later by the worker,
which set the scope once, when it took the job, from the account as it then was — or from an empty account when it had
been removed, which is the operator's scope with every prefix. An administrator who removed, disabled or demoted the
person, or disabled the organisation, after *Apply* did not stop the records being written in that person's name. The
worker now reads the account before each record, as every request does, and stops the import (`import.accountChanged`,
journalled as `import-refused` in the organisation's trail with the reason and the counts) when the account was
removed, made again under the same name (the job keeps the organisation and creation date of the account that prepared
it), disabled, its organisation disabled, or it is no longer an editor; prefixes taken meanwhile fail the next records.
Cancelling queued imports from every place that changes an account, and keeping the role of the moment of *Apply*,
were weighed and not taken. `test_jobs.py` 100 → 116 checks; 13 mutations, all caught. Two new texts in the twelve
languages.

The same session assessed nginx's security release of 18 November 2026, at the owner's request (a news article on
"serious flaws in nginx"): ten flaws fixed in nginx 1.30.7 and 1.31.9, the worst (CVE-2026-123007) in HTTP/2 with a
public proof of concept. The front-end proxy's image was already 1.30.7 and its configuration meets none of the
conditions; the host's nginx, Ubuntu's package that ends TLS, was installed by the installer only when missing and the
HTTPS site it wrote served HTTP/2. Commit `7c3bea5` ([ADR 0042](adr/0042-host-nginx.md)): the installer installs or
updates nginx on every run and compares the package with the fixed versions, the HTTPS site serves HTTP/1.1 only, a
kept site serving HTTP/2 is reported with the command that turns it off, and the tests run nginx 1.30.7.
`test_install.sh` 102 → 121 checks; 9 mutations, all caught.

## Session 56 — malformed request bodies

Findings F-023 and F-029 of the security assessment, in one code commit (`eda6315`;
[ADR 0040](adr/0040-request-bodies.md)). The portal's routes read their bodies trusting that the body was an object and
each field the kind the browser sends. A sweep of the 60 write routes with every kind of value — first blind, then
seeded with the valid bodies the other test programs send, every field and every field of their rows replaced — found
36 routes answering 500: an array as the body, a number for a list of prefixes, a list for a link type, a row of links
that was a text, a document nested past the parser. The same trust let an object such as `{"$ne": null}` reach code
that builds database filters from a token or a user name; nothing leaked, but only by each route's care. One check now
runs before every route: one JSON object (else 400 `request.jsonInvalid`), and the kinds of the fields a route would
misread, from one table for the whole portal (else 422 `request.fieldInvalid` with the field's path). Fields whose routes
already check every value keep their own messages. The seeded sweep, kept as a test program of 410 checks over every
write route of the application's own table of routes, then found one more fault: an XLSX export failing on a control
character in its column titles. A schema per route, a catch-all turning exceptions into 400, and refusing unknown
fields were weighed and not taken. 15 mutations, all caught.

## Session 61 — a forwarding rule told to the organisations it concerns

Finding F-028 of the security assessment, in one code commit (`8d27572`;
[ADR 0046](adr/0046-forwarding-tells-organisations.md)). A prefix rule answers every code of its prefix before this
resolver's records, so a rule over an organisation's prefixes bypasses the records — the leaflets — it keeps up to date;
the Forwarding screen named the organisations to the server administrator, but the event went to the operator's trail
only and the organisation was never told. Now each change that changes where an organisation's codes go is journalled
in its own trail, by the operator, and sent to its administrators as an alert (`forwarding-on`, `forwarding-off`, new
messages in the twelve languages); a note, or a rule that stays off, tells nobody. An approval by the organisation,
refusing overlapping rules and an always-sent message were weighed and not taken. `test_forwarding.py` gained 21
checks; 16 mutations, all caught. The Forwarding screen's hint says so, in the twelve languages. The guide's screenshot
tool, stopped by the portal's Content-Security-Policy since session 54, takes its pictures again (`5d261c8`); only the
Forwarding screen's image is renewed.


## Session 62 — compressed links decompressed within limits

Finding U-002 of the security assessment, in code that came from the official project, in one code commit
(`642839d`; [ADR 0047](adr/0047-toolkit-processes.md)). A path of one segment that is not an EPC binary string may be
a compressed GS1 Digital Link, which only the GS1 Digital Link Toolkit decompresses, in Node.js: the official code
started a process for every such path — robots' `/wp-login.php` included — and waited for it without a time limit.
Now a segment that is not URI-safe base64 is refused at once, at most two processes run at a time in each server
process, a process still running after 3 seconds is killed, and when none can answer in time the resolver says 503
with `Retry-After`, not 400, since the link may be valid; the answers for recent segments are remembered, and the
toolkit's error text no longer reaches the client. Decompressing in the resolver's own process (a port of the
toolkit), a long-running Node.js worker and settings for the limits were weighed and not taken. `test_resolver.py`
gained 22 checks, with the real toolkit; 14 mutations, all caught.

## Session 63 — targets sent to the data entry API follow the portal's rule

Finding U-003 of the security assessment, in code that came from the official project, in one code commit (`0067b4c`;
[ADR 0048](adr/0048-data-entry-target-rule.md)). The official data entry API stored any `href` — `javascript:`,
`data:`, `http:`, an address inside the operator's network — and its `_validate_data()` hook returned every document
unchanged; only the portal applied the target rule of ADR 0037. The API now applies the same rule, copied into
`data_entry_server/src/target_rule.py` and compared with the portal's address by address, to every target sent to
`POST /new` (a list checked whole, the v2 `targetUrl` too), `PUT` and `POST /validate`, answering 400 naming the link.
A target the key's document already holds is accepted as it is, so that older records keep working and the portal's
rewrites of them (explicit default links, the serial-number fix) are not refused for a target the person did not
choose. A switch to turn the rule off, refusing stored targets and the per-organisation host lists were weighed and not
taken. `test_data_entry_api.py` gained 33 checks; 14 mutations, all caught.

## Session 64 — anchors of one shape and one document id per anchor in the data entry API

Finding U-004 of the security assessment, in code that came from the official project, in one code commit
(`6527a49`; [ADR 0049](adr/0049-data-entry-anchors.md)). The official data entry API turned every `/` of an anchor
into `_` in the document id and every `_` back into `/`, so a key value with `_` came back under another anchor and
`/8004/A/B`, `/8004/A_B`, the path `/api/8004_A/B` and the resolver's `/8004/A%2FB` all named one document; anchors
without exactly two slashes skipped the registration and value checks. Every anchor is now `/AI/value` with one of the
sixteen primary keys (the portal's list, compared by the tests) and a printable-ASCII value, or 400; an id splits at
its first `_`, in the data entry API and in the resolver, so stored documents keep their ids and a value's `_` is
kept. A new id format, escaping `_`, removing the documents written before under other shapes and letting the portal
accept `_` in key values were weighed and not taken. `test_data_entry_api.py` gained 35 checks, `test_mock_parity.py`
4, `test_resolver.py` 3; 15 mutations, all caught.

## Session 65 — error answers without the exception's text; no editor in the images

Finding U-006 of the security assessment, in code and images that came from the official project, in one code commit
(`6653986`; [ADR 0050](adr/0050-error-answers.md)). Earlier findings had already fixed most of U-006 (non-root users,
Node.js without a piped script, ports on the loopback address); two things were left. The official resolver and data
entry API answered failures with the exception's text — PyMongo's messages name the database's host and port — and
repeated a body they could not use; every such answer now carries a fixed text pointing to the service's log, where the
exception goes with its traceback, and the statuses are unchanged. The two images no longer install `nano`. A debug
switch putting the exception back, an error identifier in every answer and one global error handler were weighed and
not taken. `test_data_entry_api.py` gained 16 checks, `test_resolver.py` 4, `test_least_privilege.py` 3; 16 mutations,
all caught.

## Session 66 — a failure of the records' database answered "try again", never "not registered"

Finding F-031 of the security assessment, seen in session 65 while fixing U-006, in one code commit (`98c083b`;
[ADR 0051](adr/0051-records-unavailable.md)). The resolver read a failure of its records' database like a missing
document, as the official code did: during an outage every scan was told that nothing was registered for the product,
the request log counted unknown codes and, with the resolver of last resort on, registered codes were sent to another
resolver. Such a scan is now answered 503 with `Retry-After` and the page that already asked to try again in twelve
languages, counted as an error, never sent to the last resort; the serialised keys' search and the item page's buttons
stop the same way. An outcome of its own in the request log, sending to the last resort during an outage and serving
cached answers were weighed and not taken. `test_resolver.py` gained 12 checks, `test_forwarding_resolver.py` 6;
12 mutations, all caught.

## Session 67 — an outage of the database answered within seconds

Finding F-032 of the security assessment, a residual of F-031 measured before it was fixed, in one code commit
(`990b469`; [ADR 0052](adr/0052-database-time-budget.md)). Run with the resolver's real PyMongo client and nothing
listening on the database's address, one scan waited 180 seconds before its 503: six reads in turn (domains,
forwarding, the record, the appearance twice, the request log's retention), each for PyMongo's 30-second server
selection timeout, where F-031 had counted one. All the reads of a request now share one time budget
(`RESOLVER_DB_TIMEOUT_MS`, 5 seconds by default, `pymongo.timeout()` around the whole application), and the 503's
`Retry-After` follows it. A shorter server selection timeout alone, a circuit breaker and the same budget for the data
entry API were weighed and not taken. `test_resolver.py` gained 10 checks; 10 mutations, all caught.

## Session 68 — settings the resolver cannot read again expire

Finding F-033 of the security assessment (the threat model's T-R6 and H-15, residual (2) of the order proposed in
session 66), in one code commit (`5df16ce`; [ADR 0053](adr/0053-settings-age.md)). Run first: a forwarding rule and the
resolver of last resort read once, then every read of the portal's database failing and the rule disabled there, were
still applied after thirty days. Each of the six caches of the portal's settings now notes its last good read
(`settings_age.py`); after `RESOLVER_SETTINGS_MAX_AGE_S` (15 minutes) of failed reads, forwarding, brands and
appearance stop and the domains, strict mode and retention are kept, with an error line in the log, `settings` in the
heartbeat and a new alert of the portal's monitor (two messages in twelve languages). Dropping every cache, only
alerting and answering 503 to every scan were weighed and not taken. New program `test_settings_age.py` (38 checks);
`test_monitor.py` gained 14; 20 mutations, 18 caught and 2 equivalent.

## Session 69 — an organisation given a prefix a forwarding rule covers is told

Residual (3) of the order proposed in session 66, the first residual of finding F-028 (session 61), in one code commit
(`3941d91`; [ADR 0054](adr/0054-forwarding-tells-new-prefixes.md), amending ADR 0046). Checked first in the code: the
routes that create an organisation or change its prefixes wrote only `tenant-create` / `tenant-update`, so an
organisation given a prefix that a rule switched on already covered was told nothing. Now each such rule is the event
`forwarding-covered` in its own trail, by the operator, and an alert to its administrators (one message in twelve
languages); the same prefixes saved again, prefixes taken away and rules switched off tell nobody. Refusing such a
prefix and a confirmation step on the *Organisations* screen were weighed and not taken. `test_forwarding.py` 75 → 90;
11 mutations, all caught.

The owner asked for a pull request to `master` at the end of the session; `master` was brought up to `gs1br/develop`
(`58ac50a`) by fast-forward on 23 November, and the changelog's unreleased section became **3.2.0** (tag `v3.2.0`, with
a GitHub release, by the owner), the security and resilience assessment's release. The `upstream` branch received the tag (`07bdd41`), the references
to this fork that 3.2.0 had added adapted there to `master`.

Then, at the owner's request (relayed by session 68 on 22 November), the public record of the assessment
([ADR 0055](adr/0055-public-assessment-record.md), amending ADR 0020 §2.3): `Documentation/security-assessment.md` (`d5c24e2`), with
the scope, the method, the 39 findings fixed (neutral titles, area, severity, ADR, commit, release), the resilience
work, the hardening in progress by category and advice for operators; never a weakness not yet fixed. Publishing the
private register, one page per finding and the changelog alone were weighed and not taken.

The record was released at once as **3.2.1** (23 November; tag `v3.2.1`, with a GitHub release, by the owner), a
documentation release of 3.2.0, so that `master` and the `upstream` branch carry it.

## Session 70 — records outside the rules: a report for the operator

Residual (4) of the order proposed in session 66: the first residuals of findings U-003 (session 63) and U-004
(session 64), in one code commit (`af12fac`; [ADR 0056](adr/0056-records-outside-the-rules.md)). Checked first in the
code: since ADR 0049 a document written under another anchor shape reads back with its qualifiers in the value
(`/01/…_10_LOT`) or under an AI that is not a primary key, and targets stored before ADR 0048 keep `http:`,
`javascript:` or private addresses; neither was reported anywhere but the data entry API's `/summary`. Now a section
*Records outside the rules* on the *Organisations* screen reads, on request, the summary with links of the whole
installation (`POST /portal/api/legacy-records`, server administrators, not during support access; `portal/legacy.py`)
and lists five problems — `anchorShape`, `keyValue`, `targetNotHttps`, `targetHost`, `targetForm` — with the
organisation that holds each prefix: the counts and the first 20 rows on the screen, every row in CSV or Excel, a
journal event for a file. The report's target rule is the data entry API's, compared address by address. Rewriting or
deleting such records, a monitoring check with alerts and a count on the *Overview* were weighed and not taken.
`test_legacy.py` (55 checks) and `test_legacy_e2e.py` (11) are new; 18 mutations, all caught.

## Session 71 — the portal on a host name of its own

Residual (5) of the order proposed in session 66: the first residual of finding F-021 (session 54), in one code
commit (`6933371`; [ADR 0057](adr/0057-portal-own-host-name.md), amending ADR 0038 §2.5). Checked first in the
code: the portal already had a setting for its address (`PORTAL_ORIGIN`, used by its `Origin` check, single sign-on
callback, e-mail messages and cookie), but the installation's proxy served `/portal/` on every name, so the portal
always shared the resolver's origin. Now, when `PORTAL_ORIGIN` names a host other than the resolver's,
`frontend_proxy_server/api-access.sh` writes a map that the proxy applies before any location: on the portal's name
only the portal, every other path redirected to the resolver's name; on every other name the portal's pages, sign-in,
API and files redirected to its name, but for the tenant API (keys, never cookies) and the public files the home page
reads. The installer adds the name to the host's site and to one certificate (`--expand`) and checks the portal on
it. One origin stays the default; a second name required of every installation, a name made up by the installer and
the tenant API moved with the portal were weighed and not taken. `test_home.py` and `test_install.sh` (scenario M)
gained the checks; 18 mutations, all caught.

## Session 72 — Debian's security updates in the Python images

The supply-chain workflow failed on `beb3d7b` from an outside cause: Trivy found linux-pam (CVE-2025-6020, HIGH) in
the resolver's, the data entry API's and the portal's images, built on `python:3.12-slim-bookworm`. Checked first:
no proposal from Dependabot; Debian's correction (`1.5.2-6+deb12u3`) reached its security archive on 26 November,
two days after the newest digest of the base image, so a new digest could not bring it. One code commit
(`a3fa9ae`; [ADR 0033](adr/0033-supply-chain.md) §2.10): the final stage of the three Dockerfiles runs
`apt-get upgrade` of the packages the base image holds, as the proxy and the database image already did; no new
package, so ADR 0050's rule stands. An accepted exception until the base image is rebuilt was weighed and not taken.
`test_supply_chain.py` gained 9 checks; 8 mutations, all caught.

## Session 73 — a save over someone else's change is refused

The first residual of finding F-009 (ADR 0027 §4), the first of the smaller residuals in the owner's order, in one code
commit (`b7e282c`; [ADR 0058](adr/0058-record-revision.md)). Checked first in the code: every write of the data entry
API was conditional on the key's document as that API read it, a few milliseconds before writing, but nothing linked
the editor's read of a record to its save minutes later, so the last save replaced the other user's. Now a record's
revision — a hash of its qualifiers, description, links and informative qualifiers, the same function in the portal
and in the data entry API, nothing stored — is given by the editor's read and as the tenant API's `ETag`; a save or
delete with `If-Match` (or `If-None-Match: *` to create only) is refused with 412 `record.changed` when the record
changed: checked on the portal's own read, then passed on to the data entry API, which checks it again inside its
conditional write, so a writer in between is refused too. The editor offers to open the record again. Without the
headers nothing changes. The header required, a revision number stored in each document and the check in the portal
only were weighed and not taken. `test_record_revision.py` and `test_record_revision_e2e.py` are new,
`test_data_entry_api.py` and `test_mock_parity.py` gained the checks; 16 mutations, all caught. The owner added two
items to the backlog for later: 11.1, export and import of an account's and an organisation's data, and 11.2, a user
deleting their account and the data related to it and to their organisation.


## Session 74 — a save that removes links, in one write

The second residual of finding F-009, in one code commit (`4e38aa4`; [ADR 0059](adr/0059-save-in-one-write.md)).
Checked first in the code: the portal saved a record whose user had removed targets in two calls, a `PUT` that merges
the targets sent and then a `DELETE` of the targets no longer there, so a failure or a conflict on the second left the
new targets saved beside the old ones (`upstream.partialUpdate`). Now the data entry API's `PUT` takes an optional
`removeLinks`: the links it names are removed in the same conditional write as the links sent are merged, one not found
ignored, a link both sent and named or a record left without links refused with 400; the answer counts them
(`removedLinks`). The portal sends one `PUT`; an answer without the count (a data entry API without this change) is
not taken for done. A `PUT` that replaces all the record's links and a transaction across the two calls were weighed
and not taken. `test_data_entry_api`, `test_mock_parity`, `test_record_revision` and `test_journal` gained or changed
checks; 9 mutations, all caught.

## Session 75 — the language or market not served, in the request log

The third residual of finding F-010, in one code commit (`70ec691`; [ADR 0028](adr/0028-language-fallback.md) §6).
Checked first in the code: since ADR 0028 a redirect or choice whose links do not serve the language or market asked
carries `Resolution-Fallback`, but the request log kept no trace of it, so an organisation could not see which codes
were scanned in a language its leaflets lack. The resolver now stores the same values in the event's `ns`, passed
where the header is set so the two cannot disagree; the portal's rows and CSV carry `notServed`, and the Requests
screen has the filter *Language or market not served* and a mark beside the outcome, in twelve languages. A count in
the daily aggregates and the Overview was weighed and left for later. `test_request_log`, `test_requestlog` and
`test_requests_e2e` gained checks; 9 mutations, all caught.

The same session went on with the first residual of finding F-011, in one code commit (`293c0f6`;
[ADR 0060](adr/0060-link-check-budget.md)): nothing bounded how many link checks an editor could ask for in a day.
Each organisation, and the operator, now has a day's budget of addresses (`PORTAL_LINKCHECK_DAILY_LIMIT`, 20,000 by
default), counted with one conditional write when a check is asked for, so that two checks started at once cannot
both pass; a check that does not fit is refused with what is left. `test_linkcheck`, `test_jobs` and `test_store`
gained checks; 10 mutations, all caught. The maintainer chose to finish every residual of the assessment before the
next release, and set the change of session at 65 % of the context.

Then the second residual of F-011 (`6660e13`; ADR 0060 §5): two link checks of one organisation started at the same
moment could both be queued, as the test for a check under way and the job's creation were two steps. Both now run
under one lock per organisation shared by every replica; `test_jobs` proves it with the gap between them widened.
3 mutations, all caught.

Then the second residual of F-012 (`6f2d2d8`; [ADR 0061](adr/0061-read-only-file-systems.md)): the five Python
services — resolver, data entry API, `portal-db-init`, portal and worker — now run with a read-only root file system
and `/tmp` in memory; the proxy and the database stay writable. `test_least_privilege` checks the composition; the
containers themselves are verified on staging. 3 mutations, all caught.

Then the third residual of F-012 (`3fb41cf`; [ADR 0062](adr/0062-example-secrets-watched.md)): the portal no longer creates
its first user with the example password of `.env.example` on a real host, and a new monitoring check alerts the server
administrators while MongoDB's root password (as `portal-db-init` finds it) or the first user's password is still
the example. `test_portal_config`, `test_monitor` and `test_least_privilege` gained checks; 6 mutations, all caught.

Then the fourth residual of F-013 (`af7558f`; [ADR 0063](adr/0063-host-nginx-limits.md)): the host's nginx, which ends
TLS in front of the installation's proxy, now limits each client address's connections and requests, and the time a
slow client may take, for every site it serves, from one file the installer writes into its `conf.d`. A real nginx
accepts it and answers 429 over the rate. 5 mutations, all caught. The session ended here at about 55 % of its context.

## Session 76 — the import's preview in turn, and fast whatever the file

The first and third residuals of F-014 (`d29c9ed`; [ADR 0064](adr/0064-import-preview-in-turn.md)). Measuring the rest of
the import's preview, which ADR 0032 had left unmeasured, showed it quadratic in the records of one identifier: the
warnings on safety-critical links compared every record with every other record of its identifier, so 5,000 batches
of one product took a minute and a half, and a file whose records all conflicted with the identifier's stored default
target produced an answer of millions of entries. Each identifier's records are now read once and looked up by
qualifier set (`safety.KeyRecords`), the conflict's message names ten records and how many more, and the Resolution
tab's count uses the same index: such previews take about a second. The preview, which stays in the request, now
takes its turn: one per organisation at a time, two in the installation (`PORTAL_IMPORT_PREVIEWS`), *Other imports
are being checked* after ten seconds. `test_safety_warnings` compares the new warnings with the earlier reading on
random keys; `test_jobs` covers the turns. 12 mutations, all caught.

Then the fourth residual of F-015 (`ddd67a4`; [ADR 0033](adr/0033-supply-chain.md) §2.11): the portal's build of the
GS1 Barcode Syntax Engine now checks the release's source files against a digest written per release before building,
the same check serving the tarball of the image and the CI and the clone of the cloud sessions; the tests' npm packages
come from lock files with their SHA-512, Docker Compose is checked against its SHA-256 and the cloud sessions' nginx
is built from its release's commit. `test_supply_chain` gained 22 checks; 11 mutations, all caught.

Then the sixth residual of F-015 (`1c937cf`; [ADR 0065](adr/0065-static-analysis.md)): static analysis. Bandit over the
Python code and ShellCheck over the shell scripts now run in a development test program, from the tests' lock, and
fail on any finding. Their first run found a SHA-1 used as a grouping key, four `assert`s, `A && B || C` in the
installer and a prefix used unquoted in a pattern, fixed, and a set of intended constructs and false alarms (the
refused example passwords among them), each accepted in the code with its reason. 7 mutations, all caught.

## Session 77 — the list of one's sessions

The residual of F-016 (`f6ad0b2`; [ADR 0066](adr/0066-list-of-sessions.md)): since ADR 0034 every session could be
ended on the server, but only by signing out, a password change or an administrator. Mock-ups of two layouts were
made on the real portal; with the owner away, the recommended one was taken: a section *Your sessions* in the Options
dialog listing the browsers where the account is signed in (browser and system read at sign-in from short fixed lists,
how, when and the last activity, this browser marked), with *Sign out* for another session and *Sign out of every other
session*. A session is named on the list by part of its record's digest, looked up among the user's own records only;
the journal records `sessions-end` with the count. `test_session` gained 32 checks, among them the dialog in Chromium;
14 mutations, 12 caught (the other two a guard the route repeats and an equivalent change). One check had first passed
for the wrong reason: mongomock deletes an expired document when it is read, so the list's own expiry filter was never
exercised; the check now asks the list an hour ahead.

Then F-018's residuals (`08d19b4`; [ADR 0035](adr/0035-domain-claims-and-lapsed-proofs.md) §2.6–2.7): a server
administrator's approval of a single sign-on domain, and a domain accepted at the upgrade to 3.2.0, rested on no record
and kept any other organisation out of the domain for ever. The daily look now looks for their record too: found, they
become DNS proofs; otherwise they lapse a year after they were given (`PORTAL_SSO_APPROVAL_DAYS`), with a message of
their own to the administrators, until approved again; the Single sign-on screen shows until when each lasts. The
periods of claims and lapses became settings (`PORTAL_DOMAIN_CLAIM_DAYS`, `PORTAL_DOMAIN_LAPSE_DAYS`). 10 mutations,
all caught.


## Session 78 — other organisations' user names, a daily limit

The residuals of F-019 (`a9f4bc3`; [ADR 0036](adr/0036-names-and-addresses-across-organisations.md) §2.5): user names
are the installation's sign-in names, so an organisation's administrator who is told a name already exists may learn
that someone elsewhere uses it. Five refusals every 15 minutes still allowed about 480 guesses a day, and the limit was
a constant. With the owner away, the recommended option was taken: the refusals for names of other organisations,
already journalled in the operator's trail, are now also counted over a day from that trail; with twenty, no user is
created, whatever the name, until the oldest is a day old, and the portal says how many hours to wait. Both limits
became settings (`PORTAL_NAME_REFUSALS`, `PORTAL_NAME_REFUSALS_DAY`), and a test now proves that an invitation by
e-mail is counted like any other creation and sends nothing when refused. 8 mutations, all caught (one first survived:
the test's refusals were all made within seconds, so the oldest and the newest could not be told apart; the first one
is now two hours older).

Then F-020's residuals (`d90fba4`; [ADR 0037](adr/0037-target-addresses.md) §2.4): an organisation's list of hosts
applied only to what was saved after it was set, and the private names and a list's size were constants. The report
*Records outside the rules* now also lists the targets outside the list of the organisation holding the key (the
operator's for codes no organisation holds); `TARGET_PRIVATE_NAMES` lets an operator add the names only its own
network answers, read alike by the portal and by the data entry API, and `PORTAL_TARGET_HOSTS_MAX` sets a list's size.
12 mutations, all caught (one first survived: the test listed an internationalised name in both its forms, so the
conversion to Punycode was never needed).

Then F-022's residual (`d90d3f5`; [ADR 0039](adr/0039-known-public-names.md) §2.4): installations made before ADR 0039
keep, on the host, a site that redirects to the name the client sent until the installer is run again, and nothing
told the operator. The monitoring now asks the installation's own address once an hour, over HTTP and HTTPS, under a
made-up host name, and alerts the server administrators when an answer repeats it. A default site refusing unknown
names was not taken (it needs a certificate or a feature missing from Ubuntu 22.04's nginx). 11 mutations, all caught
(two first survived: the test replaced the request itself, so its own settings were never exercised; a real request to
a local server that echoes the `Host` now checks them).

Then F-023's residual (`ae02b27`; [ADR 0067](adr/0067-data-entry-request-bodies.md)): the portal checks every request
body since ADR 0040, but the official data entry API and the resolver's web server had not been swept. A sweep of the
data entry API — every place of a valid body of each write route replaced by values of every kind, about two thousand
requests — found 148 answered 500: a link type without its prefix, a link or a language list of another kind,
qualifiers that were `null`. A module of the API now checks the kind of each field it reads before its logic and
answers 400 naming the field; the same sweep, kept as a development test, finds none. On the way it found a valid
Resolver CE v2 entry refused (two languages for one link: the converter read the other v2 format's field), now
accepted. The resolver's web server answers `GET` only and reads no body. 10 mutations, all caught.

Then F-024's residuals (`ce7a774`; [ADR 0041](adr/0041-queued-import-account.md) §2.4): a queued import kept writing
after the session it was applied in was ended by a new password, a reset or signing out elsewhere; an account made
again within the same second passed for the old one; and nobody was told when an import stopped. Each such end of
sessions now leaves a note on the account, the job keeps the session that applied it, and the worker stops the import
when that session was among those ended after it was applied (a normal sign-out does not stop it); each account gets a
random id; and the user receives *Your import was stopped*. The first run of the tests caught a fragile choice: the
time compared was the job's queue time, which the system itself moves; a field of its own, set at *Apply*, replaced
it. 9 mutations, all caught.

## Session 79 — the host's nginx sites without an access log

F-025's residual (2) (`6e7cc68`; [ADR 0043](adr/0043-access-logs.md) §2.5): since ADR 0043 the installer's site
templates say `access_log off;` in each server, but the sites written before kept nginx's access log, with each
visitor's address and query string, until the operator applied a command the installer printed — and nothing was
printed for the organisations' domain sites. Writing the change found a wider case: Certbot's `--redirect` adds to
every new site a server for the redirect to HTTPS without the line, so even new sites kept a log for plain HTTP
requests. With the owner away, the recommended option was taken: a small awk program gives `access_log off;` to each
server block that lacks it, leaving the others as they are; the installer applies it to a site it keeps and after
Certbot, `custom-domains.sh` to every organisation's site and again after a new certificate; nginx tests each change,
and a refused site is put back byte for byte. A first version, one `sed` that moved every such line after the
`server_name`, was dropped: it moved the installer's own lines and comments, and a site whose program could not run
would have been written back empty — both scripts now refuse to write an empty or unreadable result. 13
mutations, all caught.

Then F-026's residuals (1), (2) and (5) of ADR 0044 (`38272d5`; [ADR 0044](adr/0044-encrypted-backups-and-sealed-secrets.md)
§2.3): a backup written in clear (`BACKUP_ENCRYPTION=off`) showed only in the backup's log; replacing the backup key
was left to the operator by hand; and the upgrade from the official resolver wrote its one backup unencrypted. The
backup's record now says whether it was encrypted and the portal alerts on one written in clear, with the existing
backup alert and its reason rather than a new message to translate; `rotate-secrets.sh backup-key` writes a new key
and keeps the former in a `.previous` file that the restore rehearsal also reads (archives already written are not
re-encrypted: doing so after a suspected leak would decrypt them all on the server); and the upgrade script installs
age, makes the key when there is none and encrypts its backup, the way back decrypting it. 14 mutations, all caught
(one first survived: the script's umask already made the `.previous` file mode 600; a file copied back with
another mode is now tested).

## Session 80 — the portal on the installation's own name

F-027's residual (1) (`c489203`; [ADR 0045](adr/0045-organisation-domains-resolver-only.md) §2.6): the rule that keeps
the portal off an organisation's domain lives in the sites `custom-domains.sh` writes on the host, so any other name
reaching the server — a site written by hand, the host's default site, a name pointed at the server by someone else —
still served the portal's sign-in page. ADR 0057 had already closed this for a portal with a name of its own; with one
address for the portal and the resolver, the installation's proxy now does the same: the portal's pages answer on the
resolver's name and are redirected there from any other. With the owner away, the recommended option was taken. Kept
on every name: the tenant API, the public files the home page reads and the health check; kept on the server's own
addresses (`localhost`, IP addresses), which the installer's checks, the tests and an operator behind a firewall use;
and nothing changes when the resolver's name is itself `localhost` or an address, where a redirect would lead nowhere.
9 mutations, all caught.

Then F-027's residual (3) (`bd74c17`; ADR 0045 §2.7): since ADR 0045 the portal refuses a stem the installation's proxy
gives to something else, but a domain saved before kept it, and labels kept carrying it, though no code under it ever
reached the resolver. The worker's hourly housekeeping now removes such a stem and records it in the organisation's
history; the resolver already answered the domain's codes without a stem. Refusing labels until an administrator
changed the stem, and an e-mail in twelve languages, were weighed and not taken for what is most likely no domain at
all. A mutation of the guard against a stem changed meanwhile first survived; a check with a stale read now catches
it. 7 mutations, all caught.

Then U-002's residual (1) (`a416d35`; [ADR 0047](adr/0047-toolkit-processes.md) §2.7): a compressed GS1 Digital Link
was decompressed by a Node.js process started for that request, about 30 ms of CPU for each start-up, so a flood of
made-up segments, two processes at a time, kept real compressed links waiting. The toolkit now runs in processes kept
between requests, which load it once and answer one request at a time over their input and output: about 0.1 ms each
in the development environment. A Python port of the decompression, the other way to remove the start-up, was
weighed and not taken: the toolkit's 8,000 lines and tables would have had nothing to be checked against but the
toolkit itself. Writing it found that a process that has ended is best replaced before the request rather than
answered with 503, as the first version of a check expected. 10 mutations, all caught.

Last, U-006's residual (2) (`d41784e`; [ADR 0050](adr/0050-error-answers.md) §2.5): the tests' rule against answers
built from an exception's text read only the resolver and the data entry API, and only `except … as e` blocks using
`e` itself. Written once for the three programs that need it, it now follows a name taken from the exception, a
traceback and a `raise`, and reads the portal's route functions as well. Its first run found the session's own
`ToolkitBusy` texts and the portal's `_log_unavailable()` answers, all logged and never sent, and now marked so.
8 mutations, all caught.

The owner then chose (1 December) to do the residuals worth doing before the release and the rest after it. First,
F-025's residual (3) (`db78906`; [ADR 0043](adr/0043-access-logs.md) §2.6): Docker bounds each container's output by
size only, so a quiet installation kept nginx's error lines, which name the client, for months. A daily host task now
removes or empties every file of a container's output whose first line is older than `LOG_MAX_DAYS` days (14). Docker's
journal driver and a rotation of the proxy's own files were weighed and not taken: the first changes the whole host,
the second hides the proxy from `docker compose logs`. The first test found that the script read only Docker's own
spacing of the JSON line; it now reads either. 8 mutations, all caught.

Then U-002's residual (2) (`ad2b350`; [ADR 0047](adr/0047-toolkit-processes.md) §2.8): the toolkit's three limits
became settings with ranges, read when a server process starts, a wrong value kept at the default with a warning that
names the range. A mutation that left the value untrimmed first survived (Python's `int()` already ignores spaces);
a blank value now counts as unset, and a check says so. 7 mutations, all caught.

Last before the release, F-027's residual (2) (`9ea7b19`; ADR 0045 §2.8): the root of an organisation's domain still
showed the operator's home page, with its name and links, under a name the organisation controls. The rule file every
organisation's site includes now sends `/` and `/home/…` to the installation's own name, as it already did for the
portal. A page of the organisation's own at the root, or a setting for where the root leads, was left as a candidate
for later: a new screen in twelve languages for little use. 6 mutations, all caught.

## Session 81 — release 3.3.0

The changelog's unreleased section, sessions 70 to 80, became **3.3.0** (1 December), the residuals' release: a lead
paragraph says what an update asks of operators (rebuilding the images without the cache, running the installer again,
the report of records outside the rules) and what an integrator may notice. The assessment record's *Release* column
gives 3.3.0 for every residual it had marked unreleased, and its count of checks follows the inventory.

The owner authorised `master`: brought up to `gs1br/develop` (`02a4d997`) by fast-forward, its continuous integration
green in every job; the tag `v3.3.0` and its GitHub release by the owner, on that commit. The `upstream` branch
received the tag (`90d48f4`): the fork's own files kept deleted, the supply-chain and static-analysis tests no longer
reading the cloud sessions' hook, which that branch does not have, and the backlog's and the developer guide's
references to this fork's development branch adapted; every group but the database's passed on that tree.

## Session 82 — the remaining residuals

Backlog item 10.6 began: the residuals the private register still lists as not scheduled, one per delivery or
recorded as accepted. With the owner away, the recommended option was taken for each.

F-030's residual (3) (`d80947a`; [ADR 0042](adr/0042-host-nginx.md) §2.5): a Let's Encrypt site the installer keeps — written
before 3.2.0, or changed by hand — went on serving HTTP/2 until the operator applied the command the installer
printed. The installer now takes `http2` out of the site's `listen` lines and removes an `http2 on;` line itself, as it
already did for the access log in session 79: nginx tests the change, and a refused site is put back byte for byte.
Both changes now go through one function that never writes an empty site. 8 mutations, all caught.

The second half of gap G-21 (`ca62bc4`; [ADR 0068](adr/0068-support-access-tells-organisations.md)), a residual of finding
F-028: when a server administrator opens support access to an organisation, its administrators now receive an alert
with who opened it, the reason and the time; until now the opening was only an event in the organisation's trail. The
message comes in the twelve languages, and the support dialog says the reason is sent. A first draft passed the server
administrator's name as `user`, the name `notify.send()` already gives the recipient: the call would have failed at the
first message sent; a check through the real `notify.send()` now guards it. 8 mutations, all caught.

The other residuals were accepted ([ADR 0069](adr/0069-accepted-residuals.md)), each for a stated reason — by design,
inherent to the technology, a limit of the tests, ending by itself, a feature rather than a fix, or bounded during an
outage — listed one by one in the private register and, as what an operator should know and do, in the assessment
record's new section *Accepted limits*, which replaces *Hardening in progress*. A residual that would let an outsider
change what a scan answers, read an organisation's data or take an account is never accepted: the one of that kind
(guessing passwords from many addresses) stays with backlog item 10.3, a second factor. Backlog item 10.6 is closed.

## Session 83 — release 3.4.0

The changelog's unreleased section, session 82, became **3.4.0** (4 December), the end of the assessment's residuals:
a lead paragraph says what an update asks of operators (rebuilding, running the installer again, reading the record's
accepted limits once) and that nothing changes for integrators. It is a minor release rather than a patch because it
adds an e-mail message and changes a text of the portal. The assessment record's *Release* column gives 3.4.0 for the
two residuals it had marked unreleased. With the owner away, the recommended version was taken.

The owner authorised `master`, which was fast-forwarded to the release commit (`2024a92`); its continuous integration
was green in every job; the tag `v3.4.0` and its GitHub release by the owner, on that commit, with the images' SBOMs.
The `upstream` branch received the tag (`ba47541`): the fork's own files kept deleted, backlog item 10.6 removed while
the branch's own addresses and wording were kept, and the inventory rebuilt on that tree; every group but the
database's passed there.

Backlog item 13.1 began right after (`98ab67e`; [ADR 0070](adr/0070-name-suite-ce.md)): the project is now called
**GS1 Digital Link Resolver Suite CE**, *CE* as in the official project's name, spelt with no dash as the owner chose.
Every page's default title, the default privacy notice and the documents carry it; a stored former default title is
read as the new one, as was done for the name before; the user guide's images that show the title were regenerated,
the others restored. The owner also decided against a script on the staging server that would update it by itself
during the holidays: the sessions go on under the owner's eye, and the staging tests resume in January with the test
plan.

## Session 84 — phase 2 of the security assessment: the authorisation matrix

Backlog item 10.2 began with its record ([ADR 0071](adr/0071-adversarial-verification.md), `b98b284`), which amends
ADR 0020: phase 2 delivers in three parts, each its own delivery — an authorisation matrix, the fuzzing of the
resolver's paths (then the same generator fed to the portal's and the data entry API's validators), and a second pass
over every finding of the private register. With the owner away, the recommended option was taken at each point: the
matrix's expectations as the gates of each route, from which every actor's answer is derived, rather than some 1,800
cells written by hand or the decorators read back; the fuzzer driven by a seeded generator of the project's own, with no
new dependency.

The matrix came first (`4cebd20`): `dev-tests/portal/test_authz_matrix.py` reads the application's own table of
routes, 120 routes and methods with the tenant API, and fails on one without a row. Every actor — two organisations and
the operator with each role, a user limited to one prefix, a temporary password, a disabled account, a server
administrator outside and inside support access, API keys of each scope, nobody — calls every route; every route that
takes an organisation's object is called with another scope's object, and nothing of another scope may appear in an
answer or change. 284 checks run in about eleven seconds; 19 mutations — an owner check, a gate, a list's filter, a
scope query removed, a route without a row — were all caught. One of them first went unnoticed: removing the scope
from a domain's lookup changed nothing while the other organisation's domain was only claimed, since a claim is stored
under its organisation's own id; the sweep now proves its domains first. The matrix found nothing to fix.

The fuzzing of the resolver's paths followed (`6a94ce3`): `dev-tests/resolver/test_fuzz_paths.py` builds each request
from the grammar of GS1 Digital Link and then bends it, and sends it to the resolver in its own process with the real
syntax engine and records of five keys, each on a host of its own, so that an answer carrying another key's data is
seen. Its first run sent the public name as `Host` and saw a hostile `Host` repeated in answers; sent as the
installation's proxy sends them — the URI as received, `Host` the upstream's name, the public name in
`X-Forwarded-Host` — the name repeated was the internal one. The cause was Werkzeug's routing: a path with repeated
slashes in its key or at its end was redirected (308) to the same path built from the request's scheme and `Host`,
behind the proxy `http://resolver-web/api/01/<GTIN>`, which no phone can reach, decoding a `%2F` on the way; among the
qualifiers repeated slashes were already read as nothing. The finding, F-034, went into the private register first;
the resolver now reads repeated slashes as one before anything sees the path, and Werkzeug's merging of slashes is
off. The program has 11 checks in about seven seconds for 3,000 cases; 8 mutations of the resolver's code were caught.
One mutation first went unnoticed because the syntax engine refuses a value with bytes that are not UTF-8 before the
mutated code runs; the generator now also sends keys that are not ASCII, which reach it.

## Session 85 — the three validators compared

Phase 2 went on with the comparison its record had promised (`0b009c4`): the fuzzer's generator moved to a module of its
own, `dev-tests/resolver/fuzz_gs1.py`, its cases unchanged, and a new program, `test_validators_compared.py`, gives the
same values to the portal's checks, the data entry API's and the resolver's. Each difference between them must be one
listed in the program with its reason — the portal's reading of what people type, its narrower character sets, a
GTIN-13 that the resolver reads as GTIN-14, a slash that GS1's set 82 allows and the data entry API's anchors do not —
and every listed difference must still occur. Writing that list found four findings, each put in the private register
before it was fixed. A NUL in a qualifier's value made the data entry API answer 500 (F-035). The first draft of the
slash's difference would have hidden the second: the resolver checked a key's value without the slashes at its end and
looked it up with them, so an invalid code was treated as an unknown one (F-036); the rule now asks for the engine's own
verdict on the whole value, and the program's own path builder had the same mistake. Another seed showed that the
element string the data entry API builds gives a meaning to `\` and `|` at the end of a value, so the engine checked
another reading than the value stored (F-037); a sweep of every character found these two only. Looking for the same
pattern elsewhere found it in the portal's QR code attributes, where `99` ending in `\` swallowed the expiry date that
followed while the printed lines still showed it, and where an accented letter made the engine's binding fail on its
own error markup (F-038). Values outside GS1's sets are now refused before any element string is built. 11 mutations
of the three validators were tried; all were caught, one of them by `test_data_entry_api.py`, since a second defence
also covers it.

## Session 86 — the second pass over every finding

Phase 2 ended with its third part (`4722401`): every finding of the assessment, F-001 to F-038 and U-001 to U-006,
was attacked again by a path its own test does not take, area by area — the resolver through other spellings of what a
request names, each database read failing in turn, the real PyMongo with nothing listening, `HEAD` and `OPTIONS` and
every form of `X-Forwarded-Host`; data entry through the official API's other fields and routes, path variants on the
real nginx, other encodings of a body and the label's other symbol; sign-in, sessions and single sign-on through other
spellings of names and addresses; and the infrastructure through every kind of the resolver's answers. Thirty-eight
held, each recorded in the private register with how it was attacked. Six did not, and gave four findings, each put in
the register before it was fixed. The strict mode and the browser's choice compared the safety-critical link types
exactly while the resolver finds a link type in any case, so `gs1:recallstatus` escaped both (F-039). The label's GS1
DataMatrix was built with parentheses around the AIs, so a parenthesis inside a data attribute opened another AI in the
symbol, an expiry date nobody set (F-040); it is now built from the values themselves, with square brackets. Both
target rules accepted, inside a host name, characters that browsers drop from it — a variation selector after
`127.0.0.1` led there (F-041); Unicode's default-ignorable characters are now refused. And a NUL in a link type, a field
name of the stored document, made the data entry API answer 500 (F-042). Ten mutations of the four fixes were tried;
all were caught.
With the second pass the security assessment's phases 1 and 2 are done: items 10.1 (every finding of the code review fixed
with a test that fails without its fix, released in 3.2.0) and 10.2 left the README's open backlog.

## Session 87 — release 3.5.0

The changelog's unreleased section, sessions 83 to 86, became **3.5.0** (5 December), the release of phase 2 of the
security assessment: the authorisation matrix, the fuzzing of the resolver's paths, the comparison of the three
validators and the second pass, with the nine findings they gave (F-034 to F-042), and the name *GS1 Digital Link
Resolver Suite CE*. A lead paragraph says what an update asks of operators (rebuilding the images, a look at *Records
outside the rules*) and what integrators of the data entry API and apps may notice. It is a minor release rather than a
patch because it changes the default name and refuses values that were accepted before. The assessment record's
*Release* column gives 3.5.0 for the nine findings it had marked unreleased.

The owner authorised `master`, which was fast-forwarded to the release commit (`310b29f`); its continuous integration
was green in every job; the tag `v3.5.0` and its GitHub release by the owner, on that commit, with the images' SBOMs.
The `upstream` branch received the release (`e324efd`): the fork's own files kept deleted, the branch's own wording
kept in the features' lead, the upgrade script and its test, with the new name, and the inventory rebuilt on that tree
(7,958 checks in 92 programs); every group but the database's passed there.

The owner opened the pull request to the official repository from `upstream` (gs1/GS1_DigitalLink_Resolver_CE#134),
with the body updated for 3.5.0.

Backlog item 10.3 began right after, the owner choosing its controls: a second factor first (G-5), then the
safety-critical link types as a class (G-6), the rest of G-12 and G-7, and G-25 with G-26. The second factor
(`1fb3f5b`; [ADR 0072](adr/0072-second-factor.md)) is TOTP, the owner's choice over WebAuthn: codes from an authenticator
app, the algorithm written with the standard library and checked against RFC 6238's vectors, the secret sealed with the
data key for its account, each step used once, recovery codes kept as keyed digests. A right password no longer opens a
session for an account that has one: the browser holds a pending sign-in for five minutes and the code opens it. It is
mandatory for server administrators, as the owner decided, and an organisation chooses it for its editors and
administrators; a required account without it may only set it up. Mock-ups of the eight screens went to the owner first
and were approved. Making it mandatory for server administrators broke thirty test programs that sign in as one; they
now import a helper that lifts that rule alone in their process, and two new programs test the real one. A pending
sign-in was lost when the page asked for its configuration in between — found by the new program and fixed. Sixteen
mutations were tried; all were caught.

The second control of 10.3, safety-critical link types as a class (G-6;
[ADR 0073](adr/0073-safety-critical-links.md)), was split in two by the owner: first every change told and the
scheduled checks (`e167f5a`), then the approval by a second person. A change is found by comparing a record's
safety-critical links before and after each write, by the record's own link identity, so a title or the order of links
is not one; the organisation's administrators receive one message per record, and an import gathers its changes into
one summary per organisation. The checks reuse the link checker and the daily budget of link checks, and the monitor's
alerts, kept per organisation like the spikes of 404; a scope seen for the first time waits an hour, so that an
installation just started sends no requests at once. The owner chose the frequency to be each organisation's: daily,
weekly or off. The mock-up of the Resolution tab's section was approved before the code. Thirteen mutations were tried;
all were caught, one after a check was added for the first hour.

## Session 88 — the approval by a second person

The second part of G-6 ([ADR 0073](adr/0073-safety-critical-links.md) §4, code `be40158`) followed the design the owner had
approved with its mock-ups in session 87. An organisation may now require that a change of a safety-critical link wait
for another of its editors or administrators; it cannot be switched on with fewer than two people who could approve.
The check sits where every write passes — `store_record()` and `remove_record()` — so the editor, an import, the tenant
API and a version restored are held alike, before anything is written: the whole write is kept as a pending change, its
lines told to the approvers, and the request answered 202. While a record has one, another change of its
safety-critical links is refused; other changes are written as before. Approving writes the pending change by the same
path, with the record's revision as precondition, so a record changed since is refused rather than overwritten; a change
is claimed before it is written, so two approvers never write it twice. The editor's save that also creates the key's
own record waits whole, both records together. The tenant API answers 202 with the pending change's id and gives its
state for 30 days. The *Approvals* screen, the editor's notices, the setting on the Security tab and an import's row
follow the mock-ups. Five messages in twelve languages tell each step.

A new program checks the rules through the portal's own routes and another in the browser; the authorisation matrix
has a pending change of another organisation among its objects. Twenty-one mutations were tried; one escaped at first —
the claim's check, which the test reached only after the change was already taken — and was caught once the test made
another approver take it in the middle of the request.

The same session went on with the rest of G-12 and G-7, the owner choosing the recommended option on each point
([ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md)): the list of hosts per organisation may apply to the
safety-critical links only, and the operator may require a list before they are saved (`fb03188`); the alert on recall
walk-ups comes next. The list stays optional by default, as ADR 0037 had argued, so an update changes nothing until
someone chooses. Looking at the refusals showed that a save of another organisation's code was checked against that
organisation's list before the access check refused it, which told whether it kept a list; the lists are now checked
only for a code the request may write. The mock-ups of the Targets tab, the Organisations screen and the editor's
refusals were approved first; thirteen mutations were tried, one caught only after a browser check of the Targets tab's
warning was added. From this point the owner asked for the recommended option to be taken on every question.


## Session 90 — release 3.6.0

The changelog's unreleased section, sessions 87 to 90, became **3.6.0** (7 December), the release of backlog item
10.3: the controls for healthcare the owner chose from the threat model's gaps, from the second factor to the addresses
of API keys (ADR 0072 to ADR 0076). A lead paragraph says what an update asks of server administrators (two-step
verification at their next sign-in), of people whose password is in the list of breached passwords, and what
integrators of the tenant API may notice. It is a minor release: nothing to migrate and nothing to add to `.env`, but
new behaviour people meet.

## Session 90 — the addresses an API key may be used from

The second part of G-26 (ADR 0076 §3, code `6d6c116`) lets an organisation bind each API key to the servers of its
integration: a list of addresses and networks, kept in CIDR notation, given when the key is created or changed later,
and every call of the tenant API from another address refused before it counts against the key's limit. The address is
the one the portal already uses for the sign-in throttle and the audit trail, the last that the installation's proxy
wrote after resolving its trusted proxies, so a client cannot put a listed address first to pass. Keys without a list
keep working from anywhere. The mock-ups of the creation form, the list and the *Addresses* dialog were made, saved and
followed. With G-25 and G-26 done, backlog item 10.3, the controls for healthcare the owner chose from the threat
model, is complete and leaves the README's backlog.

## Session 90 — breached passwords refused

ADR 0076 (`6207bdb`) decided G-26 by the owner's standing decision: passwords found in public lists of breached
passwords refused, and the addresses each API key may be used from, in two deliveries. The first (`8a3df15`) keeps the
list with the portal rather than asking an online service: the most frequent breached passwords of SecLists' two
public lists, only those of 12 characters or more since shorter ones are refused already, about 46,800 in lower case,
built by a tool that pins its sources' SHA-256 so that anyone can rebuild and compare it. Nothing leaves the
installation, and an installation without the internet checks the same. Every place where a person chooses a password
refuses one from the list; a person who signs in with one is let in but asked for a new password first, as with a
temporary one, which also catches the passwords chosen before the check. The mock-ups of the refusal and of the note
after such a sign-in were made, saved and followed.

## Session 90 — the electronic signature

The second part of G-25 ([ADR 0075](adr/0075-reason-for-change-and-signature.md) §3, code `876fc0b`) lets an organisation
require that every change of a safety-critical link, and its approval, be signed: the person types their password again
and, with two-step verification, a code of their app, as 21 CFR Part 11 asks of a signing (two components entered
again) and EU GMP Annex 11 of a change to data that matters to a patient. The signature follows the reason's path: the
portal refuses an unsigned write with a code that says whether a code is asked, and the reason dialog shows the password
and the code; it checks them with the throttles of a password confirmation and of a code, so that a guessed password is
counted while others' mistakes never lock a person out. The journal event keeps a list of signatures with their meaning
— the author's, then the approver's when a signed change was held — sealed with the version; the audit trail, its CSV
and the record's history show them. What cannot sign was decided in the ADR and kept: an API key is refused unless
approval is on, when the approver signs; an account that signs in only through single sign-on has no password to sign
with. An import is signed once at its last step and keeps the signature, never the password. The owner's standing
decision applied: the mock-ups of the Security tab, the dialog with the password and the code, the approver's dialog and
the audit trail were made, saved in the maintainer's folder and followed. With it, G-25 is done.

## Session 89 — the alert on recall walk-ups

The last part of G-7 ([ADR 0074](adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §3, code `06ba664`) watches the
hazard ADR 0022 had made visible but left without an alarm: a recall registered for one batch while people scan another,
or the same batch typed differently, and receive the product's notice. The request log already kept, for each answer,
the link type asked for, the request's key qualifiers and the level that answered, so the check needed nothing new from
the resolver: once a day, per organisation and for the operator's codes, the monitor's job reads the last 24 hours for
requests of `gs1:recallStatus` answered by a less specific record — the rule the resolver uses for `Resolution-Match`,
in which a serial number's record covers its batch — and raises an alert to the administrators with the codes and
batches. It is reminded daily and resolved by a message when a day passes without any; a scope without a request log,
or a log the portal cannot read, says nothing either way. The owner's standing decision applied: the mock-ups of the
Resolution tab's section and of the two messages were made, saved in the maintainer's folder and followed.

Writing the overview's text showed that an active alert of the failing safety-critical links (session 87) appeared there
as a text key, and that the Alerts screen refused to filter by it; both are fixed with the new kind. A new program checks
the rule and the messages, the browser program of the safety warnings the tab, the overview and the Alerts screen;
eighteen mutations were tried, one escaped at first — a check due every round, which sent no second message only because
the reminder waited a day — and was caught once the test looked at when the scope was last checked.

The same session went on with G-25 ([ADR 0075](adr/0075-reason-for-change-and-signature.md), `c70c2fa`), the owner's
standing decision choosing each recommended option: a reason for change that an organisation may require for changes of
safety-critical links, first, and an electronic signature for the same changes and their approval next. The reason
(`cb9f6cb`) is asked where every write already passes, before a change is held for approval, so the editor, a delete,
an import and the tenant API behave alike; the editor learns that one is needed from the refusal itself and asks in a
dialog, so a save that needs none is never slowed. The reason goes into the journal event, sealed with the version, and
so into the audit trail, its search and CSV, and the record's history; a held change keeps its author's reason. The
mock-ups of the Security tab, the dialog, the History panel, the audit trail, the import and the Approvals screen were
made, saved and followed; twenty-five mutations were tried and all were caught.
