# ADR 0074 — Safety-critical links: a list of hosts that may be required, and an alert on recall walk-ups

| | |
|---|---|
| Status | **Delivered** (7 December 2026): §2 and §3 decided; §2 delivered on 7 December with its approved mock-ups, §3 the same day with its mock-ups (the Resolution tab's section and the two messages) |
| Backlog item | 10.3, controls for healthcare chosen by the owner; the rest of gaps G-12 and G-7, threats T-D2 and hazards H-1, H-3 of the [threat model](../threat-model.md) |
| Decided by | the owner, 7 December 2026, each time the recommended option: (1) the list of hosts an organisation's targets may point to gets a **scope** chosen by each organisation — every link, as today, or only the five safety-critical types — and the operator may **require**, for the whole installation, that safety-critical links be saved only in organisations that have a list; both off by default, so nothing changes on the update; (2) an **alert on recall walk-ups**, checked **once a day** per organisation from the request log: requests for `gs1:recallStatus` answered by a less specific record than the one asked for raise an alert to the organisation's administrators with the codes and batches, reminded daily while it lasts and resolved with a message; (3) **one ADR, two deliveries**: the list first, the alert next, each with its mock-ups. Not taken: the scope alone without the operator's requirement; a list mandatory everywhere on the update (recall and leaflet links would stop saving until someone listed hosts: ADR 0037 §2.3); an hourly check (more messages for a hazard that a day still catches); an indicator without messages |
| Related | [ADR 0037](0037-target-addresses.md) (the list of hosts per organisation), [ADR 0022](0022-answering-level.md) (the level that answered, the strict mode), [ADR 0006](0006-resolver-request-log.md) (the request log, its level and qualifiers), [ADR 0008](0008-monitoring-and-alerts.md) (alerts), [ADR 0073](0073-safety-critical-links.md) (safety-critical links as a class) |

## 1. Context

Gap G-12 asked for a list of target domains per organisation, mandatory for safety-critical types. ADR 0037 delivered
the list, optional and for every link type, and set the mandatory part aside (§2.3): made mandatory on an update, it
would stop every installation saving recall and leaflet links until someone configured a list. An organisation whose
product pages live on many marketing sites cannot use the list today without listing them all, though the leaflets and
the recall notices it must protect sit on two or three hosts.

Gap G-7 asked to make the answering level visible and controllable. ADR 0022 made it visible (the `Resolution-Anchor`
and `Resolution-Match` headers, the notice on the resolver's pages), warned in the editor and gave each organisation a
strict mode; it left out (§4) an alert for walk-ups on `gs1:recallStatus`: a recall registered for one batch while
people scan another batch, or the same batch typed differently, and are answered by the product's notice. The request
log already keeps, for each answered request, the link type asked for (`lt`), the request's qualifiers (`q`, unit
qualifiers masked) and the level that answered (`lvl`).

## 2. A list of hosts for the safety-critical links (first delivery)

1. **The scope**: each organisation's list (and the operator's, for the keys no organisation holds) applies to
   **every link** (`all`, the default and today's behaviour) or **only to the safety-critical links** (`safety`: the
   five types of ADR 0022 §2.1, recognised in any case as ADR 0073 does). Stored beside the list (the tenant's
   `targetHostsScope`; `scope` in the setting `targets.hosts`), set on the Organisation page's *Targets* tab with the
   list (`PUT /portal/api/targets/hosts` `{tenant, hosts, scope}`; `targets.scopeInvalid` for another value),
   journalled with it (`target-hosts`, `scope=`). With the scope `safety`, a link of another type may point to any public
   host; the forms ADR 0037 §2.1 refuses stay refused for every link.
2. **The operator's requirement**: a setting of the installation, `targets.safetyRequired` (`{enabled, updated,
   updatedBy}`), set by the server administrators on the *Organisations* screen beside the most rows per export
   (`PUT /portal/api/targets/required` `{enabled}`; not in support access), journalled (`target-hosts-required`), off by
   default. When on, a record whose key's owner (the operator for the keys no organisation holds) has **no list** cannot
   be saved with a safety-critical link: `link.safetyListRequired` (with the link's position, an import's row), from
   every way in (`build_document()`: the editor, imports, the tenant API, a version restored). Records saved before keep
   their links until they are edited; removing a safety-critical link is always possible. The screen shows how many
   organisations (and whether the operator) have no list.
3. **What the tab shows**: the scope, and when the installation requires a list and the organisation has none, a
   warning that safety-critical links cannot be saved until one is set; the editor and an import refuse with the
   message, which says who sets the list (the organisation's administrators).
4. **The report of records outside the rules** (ADR 0056, ADR 0037 §2.4): `targetNotListed` follows the scope (a link
   of another type is not reported under the scope `safety`); with the requirement on, a safety-critical target of an
   owner without a list is reported as `safetyNoList`.
5. **The record's own page** (the item's page, `gs1:defaultLink`) is not a safety-critical type: neither the scope nor
   the requirement concerns it, as before.
6. **Only for a key the request may write** (settled in the delivery): the owner's list and the requirement are checked
   for a record the request may change (`allowed()`); for another organisation's key the access check refuses it
   (403), and the answer never says whether that organisation has a list or which hosts it holds. Under the scope `all`
   the refusal keeps its code `link.urlNotAllowed`; under `safety` it is `link.urlNotAllowedSafety`, which names the
   safety-critical types.

## 3. An alert on recall walk-ups (second delivery)

1. **The check**: a task of the monitor (ADR 0008), once a day per scope (each organisation, and the operator's keys),
   reads the request log of the last 24 hours (`requestlog.events()`): requests whose link type is `gs1:recallStatus`
   (in any case, with or without the prefix), answered by a redirect or a choice, whose answering level (`lvl`) names
   fewer key qualifiers than the request (`q`) — a walk-up as `Resolution-Match` defines it (a serial number's record
   covers its batch and variant). Grouped by key and request qualifiers (the batch kept, a serial masked as the log
   keeps it), counted, with the level that answered.
2. **The alert**: when there are some, the scope's alert `recallwalk:<scope>` is raised (the monitor's states,
   history and daily reminder; the overview and the Alerts screen show it): the message **`alert-recall-walkup`** to
   the scope's administrators lists the first 20 codes and batches, how many requests each, and the level that
   answered; **`alert-recall-walkup-ok`** tells when a day passes without any. Category *alerts* (each administrator
   may switch alerts off).
3. **Where it says so**: the Organisation page's *Resolution* tab, next to the strict mode, shows the last check and
   what it found, and says when the organisation keeps no request log (its retention 0, ADR 0006 §8), which leaves the
   check without data.
4. The strict mode (ADR 0022 §2.4) turns these walk-ups into 404 answers; the check counts only answers that walked up,
   so an organisation with the strict mode on sees none.
5. **Settled in the delivery**: the check is a task of the monitor's job (`app.MONITORING`, `recallwalk.run()`), so it
   stops when monitoring is off (`PORTAL_MONITOR_MINUTES` 0), runs under its own lock, and checks a scope for the first
   time at the next round; its state is the monitor's check `recallwalk:<tenant id>` (or `recallwalk:*`), whose detail
   keeps the requests, the number of codes and batches and the first 20 groups. A disabled organisation is not checked.
   A scope that keeps no request log (the retention 0 days), or a log the portal cannot read, is *unknown*: no message,
   and an alert under way is neither reminded nor resolved. A request whose event keeps no answering level (a resolver
   before ADR 0022) or no key qualifier is not counted. The message lists each group as
   `<code>  (<requests>) → <record that answered>`, a serial number shown as `*`, and `(+N)` for the groups left out.
   The Alerts screen's kinds now include the scoped checks (`safety` and `recallwalk`; the filter refused `safety` before),
   and the overview names a failing safety-critical link alert in words (it showed a text key).

## 4. Consequences

- An organisation can protect its leaflets and recall notices with a short list without listing every marketing site;
  an operator who hosts healthcare organisations can make that list a condition of saving safety-critical links.
- Turning the requirement on stops the organisations without a list from saving safety-critical links until their
  administrators set one: the Organisations screen shows how many first.
- An organisation learns within a day that people are being answered with the product's recall status for batches it
  never registered, without reading the request log.

## 5. Residuals

- The list and the requirement apply when a record is saved; links saved before stay until edited (the report lists
  them).
- The walk-up check sees only what the request log keeps: nothing for an organisation whose log is off, and the
  serial numbers masked; a recall answered by a plain scan (no link type, H-2) is not a walk-up of `gs1:recallStatus`.

## 6. Delivery

§2: `portal/targets.py` (the scope, the requirement, the check by link type), `portal/app.py` (`build_document()`,
the routes, the Organisation and Organisations pages), `portal/legacy.py` (the report), the *Targets* tab and the
*Organisations* screen, texts in the twelve languages. §3: `portal/recallwalk.py` (the daily check over
`requestlog.events()`), `portal/monitor.py` (the scoped kind `recallwalk`), `portal/app.py` (the monitoring task, the
Organisation page's `recallWalkups`), two messages in the twelve languages, the *Resolution* tab's section, the overview
and the Alerts screen; `dev-tests/portal/test_recall_walkups.py`.
