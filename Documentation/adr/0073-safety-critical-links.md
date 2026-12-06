# ADR 0073 — Safety-critical links as a class: every change told, scheduled checks, approval by a second person

| | |
|---|---|
| Status | **Accepted** (5 December 2026): §2 and §3 delivered (`e167f5a`); §4 (approval) designed with its approved mock-ups (6 December) and delivered on 6 December |
| Backlog item | 10.3, controls for healthcare chosen by the owner; gap G-6, threat T-D2 and hazards H-3, H-4 of the [threat model](../threat-model.md) |
| Decided by | the owner, 5 December 2026: (1) every creation, change or removal of a safety-critical link is told to the organisation's administrators, always, as an alert (one message per record saved; an import summarised in one message); (2) scheduled checks of the safety-critical links, chosen by each organisation: daily (the default), weekly or off, an alert after two failures in a row and a message when the link answers again; (3) approval by a second person, switched on by each organisation, off by default: the approver is another editor or administrator of the same organisation, an organisation with a single such person cannot switch it on, a pending change expires after 7 days, and it applies to every way a record changes (the editor, imports, the tenant API — which answers 202 with the pending change's id — and a version restored); (4) in that order: the messages and the checks first, the approval next, one ADR for both. Not taken: a daily digest of the changes (a recall changed by mistake must be seen at once); messages only when approval is off (the approval says *someone* agreed, the message says *what* changed); a fixed weekly check; approval for the portal only (a leaked API key would change a recall notice without anyone's agreement); 30 days for a pending change (a week keeps the queue short and the change current) |
| Related | [ADR 0022](0022-answering-level.md) (the five safety-critical link types and the strict mode), [ADR 0008](0008-monitoring-and-alerts.md) (alerts), [ADR 0060](0060-link-check-budget.md) (the daily budget of link checks), [ADR 0068](0068-support-access-tells-organisations.md) (messages to an organisation's administrators) |

## 1. Context

Five link types carry what a patient must not get wrong (ADR 0022 §2.4): the recall status (`gs1:recallStatus`), safety
information (`gs1:safetyInfo`), the patient leaflet (`gs1:epil`), the summary of product characteristics
(`gs1:smpc`) and the electronic instructions for use (`gs1:eifu`). Until now the portal treated them like any other
link: one editor's save changed where a recall notice leads without anyone else knowing (threat T-D2), a target that
stopped answering was found only when someone ran a link check (hazard H-4), and a wrong address saved by mistake
stayed until someone looked (H-3). Gap G-6 asked for three controls: every change told, scheduled checks, and approval
by a second person before a change takes effect.

## 2. Every change told

1. **What is a change**: in one record, a safety-critical link added, removed, or kept with another address (the same
   link type, languages and context: the record's own link identity, `gs1.link_key()`), compared before and after the
   write; a record deleted removes its safety-critical links. A link type is recognised in any case (as the resolver
   does, finding F-039). Titles and the order of links are not changes. A record whose serial number is moved by
   *Fix serial numbers* keeps its links: not a change.
2. **When**: after the record is written by the data entry API, from every way the portal writes one — the editor
   (and the key-level record it may create), a record deleted, an import, the tenant API. Nothing is told for a write
   that failed.
3. **To whom**: the administrators of the organisation that owns the key (the server administrators for the codes no
   organisation holds), as `monitor.recipients()` names them, through `notify.send()`, in the *alerts* category (on by
   default; each administrator may switch alerts off in Options).
4. **What**: the message **`safety-link-changed`** — the record (its key and qualifiers), who saved it (a user, or
   `api:<key id>` for the tenant API), when (UTC), and one line per change: `+` added, `−` removed, `~` changed, each
   with the link type, its languages and the address (before → after for a change). An import sends one message
   **`safety-links-imported`** when it ends: who, when, how many records changed safety-critical links, and their lines
   (the first 50, then how many more).
5. The audit trail already holds every version of the record; the message adds nothing to it.

## 3. Scheduled checks

1. **The setting**: per organisation (`safetyChecks` in the tenant, with `…Updated` and `…By`; the setting
   `safety.checks` for the operator's codes): `daily` (the default when nothing was chosen), `weekly` or `off`, set by
   the organisation's administrators and the server administrators on the Organisation page's *Resolution* tab, next
   to the strict mode; journalled (`safety-checks`); read only in support access.
2. **The run**: a housekeeping task of the worker (`safetylinks.scheduled_checks()`, hourly, one replica at a time)
   takes each scope whose last run is older than a day (daily) or 7 days (weekly) — a scope never checked waits an hour
   after the task first sees it, so that an installation just started or an organisation just created sends nothing
   at once —, reads its records'
   safety-critical links (`/summary?links=true`, the keys the scope owns), counts their distinct addresses against
   the scope's daily budget of link checks (ADR 0060; when the budget is spent, the run waits until the next day and
   says so), and checks them as the link checker does (`linkcheck.check_many()`: HTTPS only, public addresses, at most
   two requests to a host at once).
3. **The alert**: an address that fails in two runs in a row raises the scope's alert `safety:<scope>` (the monitor's
   states and history, ADR 0008): the message **`alert-safety-links`** to the scope's administrators lists each failing
   address, its problem and the records that use it; it is repeated once a day while it lasts (the monitor's
   reminder); **`alert-safety-links-ok`** tells when every address answers again. The overview's alerts and the
   Alerts screen show it like the other alerts.
4. **What the tab shows**: the frequency, the last run (when, how many addresses, how many failing) and the failing
   addresses.

## 4. Approval by a second person

Decided by the owner (5 and 6 December 2026); the mock-ups of its screens — the *Approvals* screen, the editor after a
save and on a record with a change waiting, the setting on the Organisation page's *Security* tab and an import's
result — were approved on 6 December. Delivered as designed here, with the details of §4.11.

1. **The setting**: per organisation (`approvalRequired`, with `…Updated` and `…By`; the setting `safety.approval` for
   the operator's codes), off by default, on the Organisation page's *Security* tab, by its administrators and the
   server administrators, read only in support access, journalled (`approval-setting`). It cannot be switched on
   (422 `approval.tooFew`) while the organisation has fewer than two enabled editors or administrators; the tab shows
   how many can approve.
2. **What is held**: with the setting on for the key's owner, a write that changes a safety-critical link (§2.1) is not
   sent to the data entry API. The whole write — the record as its author saved it — is kept as a **pending change**
   (collection `pending_changes`: id, `tenant`, `anchor`, `qualifiers`, `kind` `save` or `delete`, `doc`, the record's
   `revision` when it was read (none for a new record), `author`, `via` — `editor`, `import`, `api:<key id>` —,
   `changes` (§2.4's lines), `created`, `expiresAt` 7 days later). Nothing of the record changes until it is approved.
   A write that changes no safety-critical link is written at once, as before.
3. **One at a time** (the owner, 6 December): while a record has a pending change, another write that changes its
   safety-critical links is refused (409 `approval.pendingExists`, naming the author and the date); writes that change
   only its other links or its description are written at once, compared with the record as stored.
4. **Told**: the organisation's other editors and administrators receive `approval-requested` (alerts): the record,
   the author, the lines, the expiry, the link to the *Approvals* screen. The journal records `approval-requested`.
5. **Approve**: another editor or administrator of the same organisation (for the operator's codes, another of the
   operator's editors or a server administrator), never the author, never in support access. The pending change is
   written by the normal path (`store_record()` / `remove_record()`, so every rule applies again) with its `revision`
   as precondition (ADR 0058): the journal's record event is the approver's, with the pending change's id and its
   author in its detail; `approval-approved` is journalled, the author receives `approval-approved`, and §2's message
   tells the administrators of the change as it now takes effect. A record changed since it was read: the approval is
   refused (409 `approval.recordChanged`), the pending change discarded, the author told (`approval-conflict`) to make
   it again.
6. **Reject** (another editor or administrator, with an optional reason) and **withdraw** (its author) discard it;
   journalled (`approval-rejected`, `approval-withdrawn`); a rejection is told to the author (`approval-rejected`).
7. **Expiry**: a housekeeping task discards the pending changes past `expiresAt` and tells their authors
   (`approval-expired`); journalled. (A TTL index a day later removes any the task missed.)
8. **The ways in**: the editor answers 202 `approval.pending` with the pending change's id and expiry (the page shows
   *Sent for approval*); opening a record with a pending change shows it (author, date, lines) — `GET /record` carries
   `pendingApproval`. An import's record becomes a pending change (result `pending`, counted in the import's summary;
   §2's summary lists only what was written). The tenant API answers **202** with `{code, pending, expiresAt, url}`
   and `GET /portal/api/v1/pending/<id>` (`records:read`) gives its state (`pending`, `approved`, `rejected`,
   `withdrawn`, `expired`, `conflict`) for 30 days. A version restored from the history goes through the editor's save.
9. **The *Approvals* screen** (sidebar, for editors and administrators of an organisation with the setting on, or with
   pending changes; server administrators: the operator's): the pending changes of the organisation, newest first,
   with the record, the lines, the author and the way in, the expiry, and **Approve**, **Reject** and **Open record** —
   or, for one's own, *Waiting for another person* and **Withdraw**. Routes: `GET /portal/api/approvals`,
   `POST /portal/api/approvals/<id>/approve`, `POST /portal/api/approvals/<id>/reject` (`{reason}`),
   `DELETE /portal/api/approvals/<id>` (withdraw).
10. **Messages** (twelve languages): `approval-requested` (alerts, to the approvers), and to the author, in *security*:
    `approval-approved`, `approval-rejected`, `approval-expired`, `approval-conflict`.
11. **Details settled in the delivery**: the editor's save that also creates the key's own record (GS1-Conformant
    Resolver, section 2.5.9) is held whole when either record changes a safety-critical link, the key record's lines
    marked as such, and both are written when approved; a change approved is claimed first (state `approving`), so
    that two approvers never write it twice — a refusal of the data entry API for another reason than the record gives
    it back as pending; `approval-requested` goes only to the approvers whose prefixes cover the record, and an
    approver whose prefixes do not cover it cannot approve it (403 `access.prefix`); a pending change past its expiry
    no longer blocks the record nor can be approved, even before the hourly task closes it; the *Approvals* screen and
    its routes are for the scope's editors and administrators (not in support access, where the role is a reader's);
    a change made through the tenant API has no author to tell by e-mail (`api:<key id>`): its state is read with
    `GET /portal/api/v1/pending/<id>`; the import's journal entry and summary count the records sent for approval
    (`pending=`); the message `import-finished` is unchanged.

## 5. Consequences

- An organisation's administrators learn of every change to a recall notice or a leaflet as it happens, and of a
  target that stopped answering within a day (or a week) without anyone running a check.
- More messages: one per record saved with such a change; administrators who switch alerts off rely on the audit trail.
- The scheduled checks spend part of the daily budget of link checks; an organisation with many safety-critical
  addresses may choose weekly checks.

## 6. Residuals

- The scheduled check sees what a server answers to the portal, not what a phone in another country receives (a site
  that answers by region or language).
- An administrator who switched alerts off is not told of the changes or of a failing address; the audit trail and the
  Alerts screen still show them.
- The approval is off by default and needs at least two people who can approve; two people acting together, or one
  person holding two accounts, still pass it.
- The approver sees the addresses and their kinds of change, not the documents behind them: approving does not prove
  someone opened the new leaflet.
- A change of another link or of the description written while a safety-critical change waits makes that pending
  change's approval refused (the record's revision changed): its author makes it again.

## 7. Delivery

§2 and §3: `portal/safetylinks.py` (the class, the changes and their lines, the messages, the setting, the checks);
`portal/app.py` (`tell_safety_changes()` after `store_record()` and `remove_record()`, `g.safety_batch` during
`run_import_job()`, `PUT /portal/api/safety/checks`, `safetyChecks` on the organisation's page, the housekeeping task
`safety_checks()`); `portal/monitor.py` (`SCOPED`: `safety:<scope>` kept per scope like the spikes of 404); the
messages `safety-link-changed`, `safety-links-imported`, `alert-safety-links` and `alert-safety-links-ok` in *alerts*
(`portal/notify.py`) in the twelve languages; the Resolution tab's section (`app.js` `orgSafetyChecks()`) and its texts
in the twelve languages. Tests: `dev-tests/portal/test_safety_links.py` (40 checks), two checks in
`test_safety_warnings_e2e.py`, a row in `test_authz_matrix.py`; 13 mutations, all caught.

§4: `portal/approvals.py` (the setting, the approvers, the pending changes and their states); `portal/app.py`
(`hold_for_approval()` in `store_record()`, `remove_record()` and the editor's save with the key's record, the 202
answer `approval.pending`, `pendingApproval` in `GET /portal/api/record`, the import's result `pending`,
`PUT /portal/api/approval/required`, `GET /portal/api/approvals`, `POST /portal/api/approvals/<id>/approve` and
`/reject`, `DELETE /portal/api/approvals/<id>`, the housekeeping task `expire_approvals()`, `approval` on the
organisation's page, `approvals` in the configuration); `portal/api_v1.py` (`GET /portal/api/v1/pending/<id>`) and
`portal/openapi.json`; the collection `pending_changes` (`portal/store.py`); the five messages in the twelve languages;
the *Approvals* screen, the editor's notice, the Security tab's section and the import's row (`app.js`, `index.html`)
with their texts in the twelve languages. Tests: `dev-tests/portal/test_approvals.py`, `test_approvals_e2e.py`, rows in
`test_authz_matrix.py` and seeds in `test_malformed.py`; mutations, all caught.
