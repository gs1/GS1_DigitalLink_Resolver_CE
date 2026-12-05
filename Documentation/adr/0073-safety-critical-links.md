# ADR 0073 — Safety-critical links as a class: every change told, scheduled checks, approval by a second person

| | |
|---|---|
| Status | **Accepted** (5 December 2026): §2 and §3 delivered first; §4 (approval) decided here, delivered next |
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

## 4. Approval by a second person (the next delivery)

Decided by the owner; its screens are shown as mock-ups before the code, and this section is completed with them.

1. Switched on per organisation (off by default) by its administrators; refused while the organisation has fewer than
   two enabled editors or administrators who sign in to the portal.
2. With it on, a write that changes a safety-critical link (§2.1) does not reach the data entry API: it is kept as a
   **pending change** (the whole record as the author saved it, the record's revision when it was read, the author,
   the way it came), told to the organisation's other editors and administrators, and shown to them for approval.
3. **Approval** by another editor or administrator of the same organisation (never the author, never a server
   administrator in support access) writes it with the record's revision as precondition (ADR 0058): a record changed
   since is refused and the pending change stays for its author to make again. **Rejection** discards it. Either is
   journalled and told to the author.
4. A pending change not approved within **7 days** expires and is discarded; its author is told.
5. Every way a record changes is held the same way: the editor (*waiting for approval*), imports (each such record a
   pending change; the import's report says so), the tenant API (**202** with the pending change's id and a URL to read
   its state) and a version restored from the history.
6. A change that does not touch a safety-critical link is written at once, as now.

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
- Until §4 is delivered, a change takes effect at once and is only told.

## 7. Delivery

§2 and §3: `portal/safetylinks.py` (the class, the changes and their lines, the messages, the setting, the checks);
`portal/app.py` (`tell_safety_changes()` after `store_record()` and `remove_record()`, `g.safety_batch` during
`run_import_job()`, `PUT /portal/api/safety/checks`, `safetyChecks` on the organisation's page, the housekeeping task
`safety_checks()`); `portal/monitor.py` (`SCOPED`: `safety:<scope>` kept per scope like the spikes of 404); the
messages `safety-link-changed`, `safety-links-imported`, `alert-safety-links` and `alert-safety-links-ok` in *alerts*
(`portal/notify.py`) in the twelve languages; the Resolution tab's section (`app.js` `orgSafetyChecks()`) and its texts
in the twelve languages. Tests: `dev-tests/portal/test_safety_links.py` (40 checks), two checks in
`test_safety_warnings_e2e.py`, a row in `test_authz_matrix.py`; 13 mutations, all caught.
