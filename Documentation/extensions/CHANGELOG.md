# Changelog

## 3.6.0 — 7 December 2026

The controls for healthcare the owner chose from the threat model (backlog item 10.3, sessions 87 to 90,
[ADR 0072](../adr/0072-second-factor.md) to [ADR 0076](../adr/0076-breached-passwords-and-api-key-addresses.md)): a
second factor at sign-in, required of server administrators; safety-critical links (recall status, safety information,
patient leaflet, summary of product characteristics, instructions for use) told to the organisation's administrators
when they change, checked on a schedule, approved by a second person, limited to a list of hosts and watched for recall
walk-ups; a reason for change and an electronic signature on them; passwords found in breaches refused; and the
addresses an API key may be used from. Every control an organisation chooses is off by default. A minor release of v3:
the same architecture and services, an installation of 3.5.0 upgraded in place, no stored data to migrate and nothing
to add to `.env`. It is minor rather than a patch because it adds behaviour people meet.

To update an installation: `git pull`; `docker compose up -d --build`. **Server administrators** must set up two-step
verification at their next sign-in (an authenticator app). **People whose password is in the list of breached
passwords** are asked to change it at their next sign-in; a first administrator in `.env` with such a password is not
created. **Integrators** of the tenant API: a change of a safety-critical link may be answered 202 (held for approval)
or 403 `signature.required` when the organisation asks for them; a key limited to addresses answers 403
`api.addressNotAllowed` from any other; the audit trail's CSV has five more columns at its end. **Translators:** the new
texts are drafts in the ten languages other than Portuguese and English.

### The addresses an API key may be used from (session 90)
- **Added: allowed addresses per API key** (backlog item 10.3, gap G-26 completed;
  [ADR 0076](../adr/0076-breached-passwords-and-api-key-addresses.md) §3; code `6d6c116`): on the **API keys** screen, a
  key may name the IPv4 or IPv6 addresses or networks (up to 20) it may be used from, when it is created or later with
  **Addresses**; a call of the tenant API from any other address is refused (403 `api.addressNotAllowed`) before it
  counts against the key's limit. Keys without addresses, as every existing key, work from anywhere as before.
- **Operators:** `git pull`, then `docker compose up -d --build`; nothing to add to `.env`. The address is the one the
  proxy in front of the portal resolves through its trusted proxies (`PROXY_TRUSTED_PROXIES`). **Integrators:** a key
  limited to addresses answers 403 `api.addressNotAllowed` from any other. **Translators:** the new texts are drafts in
  the ten languages other than Portuguese and English.

### Passwords found in breaches refused (session 90)
- **Added: passwords from public lists of breached passwords are refused** (backlog item 10.3, gap G-26;
  [ADR 0076](../adr/0076-breached-passwords-and-api-key-addresses.md) §2; code `8a3df15`): a new password — in
  **Options**, through an invitation or recovery link, with `create_user.py`, or the first administrator's in `.env` —
  is compared with a list of about 46,800 breached passwords of 12 characters or more (from SecLists: the xato.net
  collection's most frequent million and the NCSC's 100,000 from Have I Been Pwned), kept with the portal: nothing is
  sent anywhere. A password found is refused (*This password appears in public lists of breached passwords…*).
- **Added: a breached password must be replaced**: whoever signs in with a password found in the list is signed in
  but asked for a new one before going on, as with a temporary password, and the sign-in is recorded in the audit trail
  (*Signed in with a password found in lists of breached passwords*).
- **Operators:** `git pull`, then `docker compose up -d --build`; nothing to add to `.env`. A first administrator in
  `.env` whose password is in the list is not created (a warning in the portal's log). People whose password is in the
  list are asked to change it at their next sign-in. **Translators:** the new texts are drafts in the ten languages
  other than Portuguese and English.

### An electronic signature on safety-critical links (session 90)
- **Added: an electronic signature that an organisation may require** (backlog item 10.3, gap G-25 completed;
  [ADR 0075](../adr/0075-reason-for-change-and-signature.md) §3; code `876fc0b`): on the Organisation page's
  **Security** tab, **Require an electronic signature for changes of safety-critical links** (off by default; it
  includes the reason for change). With it on, whoever creates, changes or removes a recall status, safety information,
  patient leaflet, summary of product characteristics or instructions for use signs the change with their password —
  and the code of their app when they use two-step verification —, and whoever approves such a change signs the
  approval. The editor asks in the reason dialog; an import is signed once at its last step; a wrong password or code
  refuses the write and counts towards the sign-in's lock.
- **Added: the signature in the audit trail**: who signed, with its meaning (authorship or approval), the method and
  the time, sealed in the journal with the version, shown in the audit trail's *Detail* column, in four new columns at
  the end of its CSV (`signed_by`, `signature_meaning`, `signature_method`, `signed_at`) and in the editor's **History**
  panel; a change held for approval keeps its author's signature and is written with the approver's after it.
- **Limits:** API keys cannot sign: with the signature on, their changes of safety-critical links are refused (403
  `signature.required`) unless approval by a second person is also on, when the change waits and its approver signs.
  Accounts that sign in only through single sign-on have no password in the portal and cannot sign.
- **Operators:** `git pull`, then `docker compose up -d --build`; nothing to add to `.env`; nothing changes until an
  organisation switches it on. **Integrators:** a record's `PUT` or `DELETE` that changes a safety-critical link of an
  organisation requiring a signature is answered 403 `signature.required` (or 202, held, when approval is on); the audit
  trail's CSV has four more columns at its end. **Translators:** the new texts are drafts in the ten languages other
  than Portuguese and English.

### A reason for changes of safety-critical links (session 89)
- **Added: a reason for change that an organisation may require** (backlog item 10.3, gap G-25;
  [ADR 0075](../adr/0075-reason-for-change-and-signature.md) §2; code `cb9f6cb`): on the Organisation page's
  **Security** tab, **Require a reason for changes of safety-critical links** (off by default). With it on, creating,
  changing or removing a recall status, safety information, patient leaflet, summary of product characteristics or
  instructions for use needs a reason: the editor asks for it in a dialog when it saves or deletes such a change, an
  import takes one for all its records, and the tenant API a `reason` in the body (or `?reason=` on a delete).
- **Added: the reason in the audit trail**: kept with the version in the sealed journal, shown in the audit trail's
  *Detail* column (searchable, and in a new last column `reason` of its CSV), in the editor's **History** panel and on
  the **Approvals** screen; a change held for approval keeps its author's reason and is written with it.
- **Operators:** `git pull`, then `docker compose up -d --build`; nothing to add to `.env`; nothing changes until an
  organisation switches it on. **Integrators:** the record's `PUT` takes `reason` (at most 500 characters); a refusal
  for a missing reason is 422 `change.reasonRequired`; the audit trail's CSV has one more column at its end.
  **Translators:** the new texts are drafts in the ten languages other than Portuguese and English.

### An alert when recall status requests are answered by a less specific record (session 89)
- **Added: a daily check of recall walk-ups** (backlog item 10.3, gap G-7;
  [ADR 0074](../adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §3; code `06ba664`): once a day, the portal reads
  each organisation's request log of the last 24 hours for requests of the recall status (`gs1:recallStatus`) answered by
  a less specific record than the one asked for — a batch without a record of its own answered by the product's recall
  link, for example. When there are some, the organisation's administrators (the server administrators for the codes no
  organisation holds) receive the alert **alert-recall-walkup** with the first 20 codes and batches, how many requests
  each and the record that answered; it is reminded daily while it lasts, and **alert-recall-walkup-ok** says when a day
  passes without any. Both are *alerts*, which each administrator may switch off.
- **Added: the Organisation page's Resolution tab** shows the last check and what it found, says when the organisation
  keeps no request log (the check then has no data) and, with the strict mode on, that such requests are answered 404
  instead. The overview and the **Alerts** screen show the new alert.
- **Fixed: the Alerts screen** can filter by the failing safety-critical links (ADR 0073), and the overview names that
  alert in words instead of a text key.
- **Operators:** `git pull`, then `docker compose up -d --build`; nothing to add to `.env`. The check runs with the
  monitoring (`PORTAL_MONITOR_MINUTES`, not 0) and needs the request log (`RESOLVER_LOG_DAYS`, not 0). **Translators:**
  the two messages and the tab's texts are drafts in the ten languages other than Portuguese and English.

### Safety-critical links: a list of hosts for them, and the operator's requirement (session 88)
- **Added: the list of hosts can apply to the safety-critical links only** (backlog item 10.3, gap G-12;
  [ADR 0074](../adr/0074-safety-critical-hosts-and-recall-walk-ups.md) §2; code `fb03188`): on the Organisation page's
  **Targets** tab, *The list applies to* **Every link** (as before) or **Only the safety-critical links** — recall status,
  safety information, patient leaflet, summary of product characteristics, instructions for use —, so an organisation
  can keep those on two or three hosts while its product pages point anywhere.
- **Added: the operator can require a list before safety-critical links are saved** (**Organisations →
  Safety-critical links**, server administrators, off by default): an organisation (or the operator's own codes)
  without a list then cannot save a recall status or a leaflet until its administrators list the hosts; the section
  names who has no list. The report *Records outside the rules* lists their earlier safety-critical links.
- **Changed: a save of another organisation's code** is refused by the access check before any list is looked at, so
  the answer no longer tells whether that organisation keeps a list of hosts.
- **Operators:** `git pull`, then `docker compose up -d --build`; nothing to add to `.env`; nothing changes until a list
  is scoped or the requirement switched on. **Integrators:** a refusal under the scope *safety* has the code
  `link.urlNotAllowedSafety`; with the requirement on, `link.safetyListRequired`. **Translators:** the new texts are
  drafts in the ten languages other than Portuguese and English.

### Approval by a second person of changes to safety-critical links (session 88)
- **Added: approval by a second person** (backlog item 10.3, gap G-6; [ADR 0073](../adr/0073-safety-critical-links.md)
  §4; code `be40158`): an organisation may require that a change of a recall status, safety information, patient leaflet,
  summary of product characteristics or instructions for use — from the editor, an import, the tenant API, a deleted
  record or a version restored — waits until another of its editors or administrators approves it (**Organisation
  management → Security**, off by default; it needs at least two people who can approve). Nothing of the change is
  written until then; the editor says *Sent for approval* and shows a record's change waiting to whoever opens it, and
  another change of that record's safety-critical links is refused meanwhile.
- **Added: the Approvals screen** (menu **Approvals**, for the organisation's editors and administrators): each change
  waiting, with its lines, author and expiry; **Approve**, **Reject** (with a reason told to the author), **Open
  record**, and **Withdraw** for one's own. A change is written as it was sent; if the record changed since, the approval
  is refused and its author asked to make it again. A change not approved in 7 days expires. Each step is told by e-mail
  (five new messages) and recorded in the audit trail.
- **Operators:** `git pull`, then `docker compose up -d --build` (the portal's and the worker's image change); nothing to
  add to `.env`; nothing changes until an organisation switches the approval on. **Integrators:** with the approval on,
  `PUT` and `DELETE /portal/api/v1/records/…` may answer **202** `approval.pending` with the pending change's id and
  `GET /portal/api/v1/pending/{pending_id}` gives its state; 409 `approval.pendingExists` while one waits (see the API
  reference). **Translators:** the new texts and the five new e-mail messages are drafts in the ten languages other than
  Portuguese and English.

### Safety-critical links: every change told, scheduled checks (session 87)
- **Added: every change of a safety-critical link is told to the organisation's administrators** (backlog item 10.3,
  gap G-6; [ADR 0073](../adr/0073-safety-critical-links.md); code `e167f5a`): when a recall status, safety information,
  patient leaflet, summary of product characteristics or instructions for use is added, removed or given another
  address — in the editor, by deleting a record, through the tenant API or by an import — the organisation's
  administrators (the server administrators for the codes no organisation holds) receive an e-mail with the record,
  who saved it, when and each change (`+`, `−`, `~` before → after). An import sends one summary when it ends. The
  messages are alerts: each administrator may switch them off in Options.
- **Added: scheduled checks of the safety-critical links**: the portal checks by itself whether their addresses answer,
  daily by default, or weekly, or never, as each organisation chooses on the Organisation page's **Resolution** tab,
  which also shows the last check and the addresses failing. An address that fails in two checks in a row raises an
  alert to the organisation's administrators (repeated daily while it lasts, shown on the overview and the Alerts
  screen), and a message tells when every address answers again. The checks count against the organisation's daily
  budget of link checks; the first one runs an hour or more after the update.
- **Operators:** `git pull`, then `docker compose up -d --build` (the portal's and the worker's image change); nothing
  to add to `.env`. Expect the first scheduled checks within the next hours. **Integrators:** nothing changes.
  **Translators:** the new texts of the portal and the four new e-mail messages are drafts in the ten languages other
  than Portuguese and English.

### A second factor at sign-in (session 87)
- **Added: two-step verification** (backlog item 10.3, gap G-5 of the [threat model](../threat-model.md);
  [ADR 0072](../adr/0072-second-factor.md); code `1fb3f5b`): besides the password, signing in asks for a 6-digit code from
  an authenticator app on the phone (Google Authenticator, Microsoft Authenticator, 1Password and others). **Options →
  Two-step verification** turns it on with a QR code (or a key to type) and a code to confirm, and shows ten recovery
  codes once, each signing in once in place of the app's code; it can be set up again for a new phone, the recovery
  codes made again, or turned off with the password and a code. The secret is sealed in the database, each code works
  once, five wrong codes ask for the password again and tell the account's owner; turning it on or off and using a
  recovery code are told by e-mail (security messages) and recorded in the audit trail.
- **Changed, deliberately: every server administrator must use it.** A server administrator without it is signed in
  only to set it up (the portal allows nothing else but signing out) — at the next sign-in, or at the next action of a
  session already open.
- **Added: an organisation can require it** of its editors and administrators (**Organisation management →
  Security**, set by its administrators; the operator's page for the operator's own editors); the tab lists who has
  not set it up yet. Readers may turn it on. Sign-ins through the organisation's single sign-on keep its provider's
  factors.
- **Added: an administrator resets it** for a user who lost the phone and the recovery codes (**Users → Reset
  two-step**; an organisation's administrator for its users, a server administrator for anyone): the user's sessions
  end and the user sets it up again at the next sign-in when it is required. The last server administrator uses the
  command line: `docker compose exec portal-service python create_user.py <name> --reset-second-factor`.
- **Operators:** `git pull`, then `docker compose up -d --build` (the portal's image changes); nothing to add to `.env`.
  Every server administrator sets up two-step verification at the next sign-in: have a phone with an authenticator app
  at hand and keep the recovery codes away from it. **Integrators:** nothing changes; API keys of the tenant API are
  not affected. **Translators:** the new texts of the portal and the three new e-mail messages are drafts in the ten
  languages other than Portuguese and English.

## 3.5.0 — 5 December 2026

Phase 2 of the security assessment, the adversarial verification ([ADR 0071](../adr/0071-adversarial-verification.md),
sessions 84 to 86): an authorisation matrix, fuzzing of the resolver's paths and a comparison of the portal's, the data
entry API's and the resolver's validators now run on every push, and a second pass attacked every earlier finding
again by another path. They found nine more findings, F-034 to F-042, all fixed here and listed in the
[assessment record](../security-assessment.md); and the project is now called *GS1 Digital Link Resolver Suite CE*.
A minor release of v3: the same architecture and services, an installation of 3.4.0 upgraded in place, no stored data
to migrate and nothing to add to `.env`. It is minor rather than a patch because it changes the name shown by default
and refuses values that were accepted before.

To update an installation: `git pull`; `docker compose up -d --build` (the portal's, the resolver's and the data entry
API's images change). *Records outside the rules* may then list a target stored with an invisible character; correct
it. **Integrators** of the data entry API: a value with a character outside GS1's character sets or a control
character, a link type that is not printable ASCII, or a target with an invisible character is refused with 400;
nothing valid changes. **Apps**: a scan of an address with a doubled slash is answered as the address with single
slashes, and a safety-critical link type written in another case follows the organisation's strict mode.

### The second pass over every finding; four more fixed (session 86)
- **Fixed: the strict mode and the browser's choice depended on how a link type was spelt** (finding F-039, found by
  the second pass; [ADR 0071](../adr/0071-adversarial-verification.md) §6; code `4722401`): the resolver finds a link
  type without regard to case, but its safety controls compared the five safety-critical types exactly, so
  `linkType=gs1:recallstatus` for a batch without a record of its own was answered by the product's recall status
  although the organisation had switched the strict mode on, and a browser asking `gs1:EPIL` in a language no leaflet
  serves was redirected instead of offered the choice. The types are now recognised in any case.
- **Fixed: a parenthesis in a data attribute changed the label's GS1 DataMatrix** (finding F-040): the symbol was
  built with parentheses around the AIs, so an attribute such as `99` = `x(17)261231` — one value for the QR code and
  the syntax engine — carried an expiry date in the GS1 DataMatrix, and `(10)` a second batch. The symbol is now built
  from the attributes themselves, a parenthesis inside a value kept as data.
- **Fixed: an invisible character could hide an address in a target** (finding F-041): characters that show nothing
  and that browsers drop from a host name (variation selectors, joiners, a soft hyphen) let a target such as
  `https://127.0.0.1` followed by one of them pass the rule that refuses IP addresses and private names, in the portal
  and in the data entry API, while a browser — and the resolver's redirect — went to `127.0.0.1`. Such characters are
  refused anywhere in a target (`link.urlChars`), and in a forwarding destination; *Records outside the rules* reports
  any target stored with one.
- **Fixed: a NUL in a link type answered an error 500** (finding F-042): the data entry API now refuses a link type
  that is not printable ASCII without spaces (400, naming it). The portal never sent one.
- **Added: the second pass of the security assessment's phase 2** (backlog item 10.2): every earlier finding, F-001 to
  F-038 and U-001 to U-006, was attacked again by a path its own test does not cover; thirty-eight held, six gave the
  four findings above.
- **Operators:** `git pull`, then `docker compose up -d --build` (the portal's, the resolver's and the data entry API's
  images change); nothing to add to `.env`, no stored data changes; *Records outside the rules* may list a target
  stored with an invisible character. **Integrators** of the data entry API: a link type with a character outside
  printable ASCII, or a target with an invisible character, is refused with 400; nothing valid changes. **Apps**: a
  safety-critical link type in another case now follows the organisation's strict mode.

### The three validators compared; four values that were read wrongly (session 85)
- **Fixed: a QR code's data attributes could differ from the lines printed with them** (finding F-038, found by the
  comparison below; [ADR 0071](../adr/0071-adversarial-verification.md) §6; code `0b009c4`): an attribute whose value ended
  in `\` or `|`, followed by another attribute, was read by the GS1 Barcode Syntax Engine as something else — `99`
  ending in `\` swallowed the expiry date `17` that followed, so the code carried no expiry while the label's
  human-readable lines showed it — and a character that is not ASCII (`é`, `€`) answered an error 500. Such a value is
  now refused with the engine's own message, the character marked, as any character outside GS1's sets.
- **Fixed: a key ending in an encoded slash was answered as unknown instead of invalid** (finding F-036): the resolver
  checked `/01/<GTIN>%2F` without its last slash and then looked it up with it, so an invalid code went to the
  forwarding rules and the resolver of last resort instead of being answered 400. The whole value is checked now.
- **Fixed: the data entry API stored values its check had read otherwise** (findings F-035 and F-037): a value ending
  in `\` or `|` was checked as another element string and stored as sent, so no request could ever resolve it; a value
  holding a NUL character answered an error 500. Values with characters outside GS1's character sets 82 and 39, or
  with control characters, are refused (400, naming the AI) before the engine is asked. The portal never sent them.
- **Added: the portal's, the data entry API's and the resolver's validators compared, on every push** (backlog item
  10.2, phase 2 of the security assessment): a development test gives the same generated values — keys of the sixteen
  kinds, valid or bent, qualifiers allowed or not, values in and outside GS1's sets — to the three, and fails when
  what the portal accepts is not stored and resolved, when what the data entry API stores is not resolved, when the
  resolver and the syntax engine disagree, or when the validators differ in a way not listed in the test with its
  reason.
- **Operators:** `git pull`, then `docker compose up -d --build` (the portal's, the resolver's and the data entry API's
  images change); nothing to add to `.env`, no stored data changes. **Integrators** of the data entry API: a value with
  a character outside GS1's sets is refused with 400 before the syntax engine; nothing valid changes.

### Repeated slashes in a scanned address; the fuzzing of the resolver's paths (session 84)
- **Fixed: an address with a doubled slash led nowhere** (finding F-034, found by the fuzzing below;
  [ADR 0071](../adr/0071-adversarial-verification.md) §6; code `6a94ce3`): a scan of `https://<your resolver>//01/<GTIN>`,
  `/01//<GTIN>` or `/01/<GTIN>//` — a slash doubled by a label generator or a typing mistake — was answered with a
  redirect to the resolver's internal service name (`http://resolver-web/api/…`), which no phone can reach, and a `%2F`
  inside a batch number was lost on the way. Repeated slashes are now read as one, as they already were among the
  qualifiers: the scan is answered as the address with single slashes, on an organisation's own domain too.
- **Added: fuzzing of the resolver's paths, on every push** (backlog item 10.2, phase 2 of the security assessment): a
  development test sends thousands of requests built from the grammar of GS1 Digital Link and then bent — keys and
  qualifiers in every order, values encoded in every way, too long, empty or outside GS1's character sets, compressed
  and EPC forms, odd query strings and headers — to the resolver with the real GS1 Barcode Syntax Engine, as the
  installation's proxy passes them on. It fails on an error 500, a redirect to anything but a target registered for the
  key asked for, an answer from another level than the one that applies, another key's data, a host name the
  installation does not know or its internal one, two different answers to the same request, or a request that takes
  too long. `FUZZ_SEED` and `FUZZ_CASES` choose a longer run.
- **Operators:** `git pull`, then `docker compose up -d --build` (the resolver's image changes); nothing to add to
  `.env`, no stored data changes.

### The authorisation matrix (session 84)
- **Added: who may call each route, checked on every push** ([ADR 0071](../adr/0071-adversarial-verification.md),
  backlog item 10.2, phase 2 of the security assessment; code `4cebd20`): a development test calls every route of the
  portal and of the organisations' API as every kind of user and API key — readers, editors and administrators of two
  organisations and of the operator, a user limited to one prefix, an account with a temporary password, a disabled
  account, a server administrator with and without support access, API keys of each scope with and without prefixes,
  and nobody — with their own objects and with another organisation's records, users, keys, domains, brands, single
  sign-on, link checks, imports, sessions and audit receipts. It fails when a route lets in someone it should refuse,
  answers with anything of another organisation or changes it, and when a new route has no row saying who may call
  it. It found nothing to fix.
- **Operators, integrators and translators:** nothing changes.

### The name GS1 Digital Link Resolver Suite CE (session 83)
- **Changed, deliberately: the project is called GS1 Digital Link Resolver Suite CE**
  ([ADR 0070](../adr/0070-name-suite-ce.md), backlog item 13.1; code `98ab67e`): *CE* for *Community Edition*, as in
  the official GS1 Digital Link Resolver CE's name — the suite is free, open source and maintained by its community,
  not by GS1. The pages' default title (the portal, the home page, the resolver's pages and the item's page), the
  default privacy notice, the About page, the scripts' messages and the documents carry the new name; the user guide's
  images are regenerated. The resolver's description file and the official services' API descriptions keep the
  official name, as before.
- **Operators:** nothing to do. An appearance saved with the title left empty shows the new name; a title of your own
  is kept as it is.
- **Translators:** nothing to translate: the name is not translated.

## 3.4.0 — 4 December 2026

The end of the assessment's residuals: the three entries below (session 82). Of what the fixes of 3.3.0 had left, two
are done here — an e-mail to an organisation's administrators when a server administrator opens support access to its
data, and a site the installer keeps served over HTTP/1.1 — and the others are accepted as limits an operator should
know, listed with what to do about each in the [assessment record](../security-assessment.md)'s section 5. A minor
release of v3: the same architecture and services, an installation of 3.3.x upgraded in place, no stored data to
migrate and nothing to add to `.env`. It is minor rather than a patch because it adds an e-mail message and changes a
text of the portal.

To update an installation: `git pull`; `docker compose up -d --build`; then `sudo scripts/install.sh` again, which
keeps your settings and site and turns HTTP/2 off in a Let's Encrypt site it keeps. Read the assessment record's
section 5 *Accepted limits* once. Nothing changes for integrators: the APIs, the resolver's answers and the stored
records are as in 3.3.0.

### The assessment's remaining residuals: done or accepted (session 82)
- **Documentation: the [security assessment record](../security-assessment.md) ends with the limits an operator should
  know** ([ADR 0069](../adr/0069-accepted-residuals.md), backlog item 10.6): of the residuals the fixes had left, two
  are done in this release (the two entries below) and the others are accepted for a stated reason — by design,
  inherent to the technology, a limit of the tests, ending by itself, or a feature rather than a fix. The record's last
  section, which listed hardening in progress by category, now lists those limits with what to do about each: logs
  that keep addresses, keys that open what they protect, the host's nginx between installer runs, integrations on the
  installation's own name, the toolkit's processes, e-mail for organisations' alerts, outages of the database.
- **Operators:** read the record's section 5 *Accepted limits* once; nothing to change.

### Organisations told when support access to their data is opened (session 82)
- **New: an e-mail to the organisation's administrators each time a server administrator opens support access**
  ([ADR 0068](../adr/0068-support-access-tells-organisations.md), gap G-21, residual of finding F-028; code `ca62bc4`):
  who opened it, the reason as written, when, and that the access is read only and ends when it is closed or at sign
  out. Until now the opening was only an event in the organisation's audit trail, which its administrators had to read
  to learn of it. The message is an alert: on by default, an administrator may switch alerts off in
  *Options → E-mail*; closing support access sends nothing (it stays in the trail). The support dialog now says that
  the reason is sent to the organisation's administrators.
- **Translators:** one new e-mail message (`support-open`) and one changed text (`support.intro`), in the twelve
  languages; the ten other than pt-BR and en-GB are drafts.
- **Operators:** nothing to do; with e-mail configured, the organisations' administrators receive the message.

### A kept site over HTTP/1.1 only (session 82)
- **Changed: the installer turns HTTP/2 off in a Let's Encrypt site it keeps**
  ([ADR 0042](../adr/0042-host-nginx.md) §2.5, residual of finding F-030; code `d80947a`): a site written before 3.2.0,
  or changed by hand, went on serving HTTP/2 — where nginx's most serious flaws of November 2026 lie — until the
  operator applied the `sed` command the installer printed. Now the installer takes `http2` out of the site's `listen`
  lines and removes an `http2 on;` line itself; comments and every other line stay as they are. nginx tests the change,
  and a site it refuses is put back as it was, with a warning.
- **Operators:** `git pull`, then `sudo scripts/install.sh`. Browsers and apps then reach the resolver over HTTP/1.1
  with keep-alive, as on the installations made since 3.2.0.

## 3.3.0 — 1 December 2026

The residuals' release: everything below down to 3.2.1, from the operator's report of records outside the rules
(session 70) to the home page off an organisation's own domain (session 80). The findings of the security and
resilience assessment were fixed in 3.2.0; this release carries the hardening their fixes had left as residuals (the
*Release* column of the [assessment record](../security-assessment.md)). A minor release of v3, like 3.2.0: the same
architecture and services, an installation of 3.2.x upgraded in place, no stored data to migrate and no setting that
must be added to `.env` (the new ones are optional; `.env.example` shows them). Each entry below says what operators
must do.

To update an installation: `git pull`; `docker compose build --pull --no-cache` and `docker compose up -d` (the
images take Debian's security updates, session 72); then `sudo scripts/install.sh` again, which keeps your settings
and site and writes the host nginx's request limits (session 75), turns off the access log of its sites (session 79)
and installs the daily trimming of the containers' output (session 80). Keep a copy of `/etc/resolver-backup.key` off
the server (session 79). Then run *Records outside the rules* once on the *Organisations* screen and hand each
organisation its rows (session 70).

Changes an integrator may notice, all compatible with requests sent before: the tenant API gives a record's version as
an `ETag` and honours `If-Match` and `If-None-Match: *` (412 `record.changed`); the official data entry API accepts
the same headers and a `removeLinks` list in `PUT`, and answers a malformed body with 400 naming the field instead of
500. The portal's pages now answer on the installation's own name only (another name of the server is redirected to
it; the tenant API answers on every name), and the root of an organisation's domain leads to the installation's home
page.

### The home page off an organisation's own domain (session 80)
- **Changed: the root of an organisation's domain leads to the installation's home page**
  ([ADR 0045](../adr/0045-organisation-domains-resolver-only.md) §2.8, residual of finding F-027; code `9ea7b19`): the
  home page, with the operator's name, links and notices, was shown at `https://<organisation's domain>/`. Now `/` and
  `/home/…` on that domain are redirected (302) to the same page on the installation's own name, as the portal's
  addresses already were. Codes and the description file answer on the domain as before.
- **Operators:** `git pull`. The next run of `custom-domains.sh` (every 5 minutes) rewrites the rule every
  organisation's site includes and reloads nginx; or run `sudo scripts/custom-domains.sh apply` at once.

### The toolkit's limits in `.env` (session 80)
- **Added: `RESOLVER_TOOLKIT_PROCESSES`, `RESOLVER_TOOLKIT_WAIT_MS` and `RESOLVER_TOOLKIT_TIMEOUT_MS`**
  ([ADR 0047](../adr/0047-toolkit-processes.md) §2.8, residual of finding U-002; code `ad2b350`): the limits of the GS1
  Digital Link Toolkit's processes (2 per server process, a request waiting up to 1 second for one, a process
  replaced when it has not answered in 3 seconds) can be changed in `.env`. A value outside its range keeps the
  default, with a warning in the resolver's log; the limits in force are written there at start.
- **Operators:** nothing to do. To raise the processes where labels carry compressed links:
  `grep -q '^RESOLVER_TOOLKIT_PROCESSES=' .env || printf 'RESOLVER_TOOLKIT_PROCESSES=4\n' >> .env`, then
  `docker compose up -d web-service`.

### The containers' output kept no longer than 14 days (session 80)
- **Added: `scripts/resolver-log-trim.sh`, daily at 03:40** ([ADR 0043](../adr/0043-access-logs.md) §2.6, residual
  of finding F-025; code `db78906`): Docker keeps each container's output up to a size (`LOG_MAX_SIZE` ×
  `LOG_MAX_FILES`) but for any time, so a quiet installation kept for months nginx's error lines, which name the
  client, and the full access log's lines while it was on. Now a file of a container's output whose first line is
  older than `LOG_MAX_DAYS` days (14 by default, as the backups; `0` keeps the size limit only) is removed, or emptied
  when Docker is writing it. Each change is written to `/var/log/resolver-log-trim.log`.
- **Operators:** `git pull`, then `sudo scripts/install.sh` (it installs `/etc/cron.d/resolver-logs`). To change the
  limit, `grep -q '^LOG_MAX_DAYS=' .env || printf 'LOG_MAX_DAYS=30\n' >> .env`; no restart is needed.

### Error answers: one rule in the tests, for the portal's routes too (session 80)
- **Changed (development tests): the rule against answers built from an exception's text is wider**
  ([ADR 0050](../adr/0050-error-answers.md) §2.5, residual of finding U-006; code `d41784e`): one rule, in
  `dev-tests/exception_answers.py`, now reads the resolver, the official data entry API and the portal's routes, and
  also finds a name taken from the exception, a traceback and a `raise` carrying its text. Applied, it found no
  answer that sends an exception's text; ten places that only log it are now marked as such. Nothing changes for
  users or operators.

### Compressed GS1 Digital Links without a Node.js start-up per scan (session 80)
- **Changed: the resolver keeps its GS1 Digital Link Toolkit processes running**
  ([ADR 0047](../adr/0047-toolkit-processes.md) §2.7, residual of finding U-002; code `a416d35`): a compressed GS1
  Digital Link (one path segment such as `/ARFKk4XBoA`) and `?compress=true` were each answered by a new Node.js
  process, about 30 to 40 ms of CPU for its start-up. Up to two processes per server process now start once and
  answer every request, in about a tenth of a millisecond each. The answers are the same; the limits too (a request
  waits at most 1 second for a free process, a process that does not answer in 3 seconds is replaced, *503 try again*
  meanwhile). A flood of made-up compressed links can no longer keep real ones waiting except at thousands of requests
  a second.
- **Operators:** `git pull` and `docker compose up -d --build` (the resolver). `ps` in a resolver container now shows
  up to two `node … toolkit-server.js` processes per server process, all the time.

### A domain's stem that could never resolve is removed (session 80)
- **Changed: the portal removes a domain's path stem saved before 3.2.0 refused it**
  ([ADR 0045](../adr/0045-organisation-domains-resolver-only.md) §2.7, residual of finding F-027; code `bd74c17`): a stem
  whose first part the installation's proxy gives to something other than the resolver (`/portal`, `/api…`,
  `/swaggerui…`, `/home`, `/.well-known`) sent every code printed under it to the portal or the home page, never to
  its links. Within an hour of the update the portal's worker removes such a stem, records it in the organisation's
  history (*Domain changed*, naming the stem) and in the portal's log; labels made from then on carry the domain
  alone, which resolves. Any other stem is kept.
- **Operators:** `git pull` and `docker compose up -d --build` (the portal). Nothing to do; a warning
  `Domains: the stem … was removed` in `docker compose logs portal-worker` names any domain changed.

### The portal answers on the installation's own name only (session 80)
- **Changed: the installation's proxy keeps the portal's pages on the resolver's name**
  ([ADR 0045](../adr/0045-organisation-domains-resolver-only.md) §2.6, residual of finding F-027; code `c489203`): with one
  address for the portal and the resolver, a portal page opened under any other name that reaches the server — a site
  written by hand, the server's default site, a name someone else points at it — is now redirected (302) to the same
  page on the resolver's name (`RESOLVER_PUBLIC_URL`, else `FQDN`) instead of being served there. The tenant API
  (`/portal/api/v1`), the logo and colours the home page reads and `/portal/healthz` still answer on every name, and
  so does the portal on the server's own addresses (`localhost`, an IP address). Nothing changes when the resolver's
  name is `localhost` or an address (a development set-up), or when the portal has a name of its own (ADR 0057, which
  already did this).
- **Operators:** `git pull` and `docker compose up -d --build` (the proxy). The proxy's log says
  `portal: on <name> (one origin with the resolver, …)`. If people reach the portal under another name of the server,
  they are now sent to the installation's name: make sure that name works for them.

### Backups: written in clear alerted, the key rotated, the pre-upgrade backup encrypted (session 79)
- **Added: the monitoring alerts on a backup written unencrypted** ([ADR 0044](../adr/0044-encrypted-backups-and-sealed-secrets.md)
  §2.3, residuals of finding F-026; code `38272d5`): with `BACKUP_ENCRYPTION=off`, the server administrators receive
  the backup alert (*the daily backup did not succeed*, the problem naming `BACKUP_ENCRYPTION=off`), reminded daily,
  resolved when an encrypted backup follows. Until now only the backup's log said so.
- **Added: `sudo scripts/rotate-secrets.sh backup-key`** replaces the backup key: a new key in the same file, the
  former one kept in `/etc/resolver-backup.key.previous`, which the restore rehearsal also uses, so the archives
  written before still restore. No service is restarted. Copy the new key off the server at once.
- **Changed: `scripts/upgrade-from-official.sh` encrypts its backup** (`pre-upgrade-<date>.archive.gz.age`) to the
  backup key, which it creates when there is none (and installs age when missing); the installer and the daily
  backups then use the same key. The way back it prints decrypts the backup.
- **Operators:** `git pull` and `docker compose up -d --build` (the portal's monitoring). Keep a copy of
  `/etc/resolver-backup.key` off the server; after a rotation, copy the new key too and keep the `.previous` file
  while older archives exist.

### The server's nginx sites turn their access log off themselves (session 79)
- **Changed: the installer and `custom-domains.sh` give `access_log off;` to every server of the host's sites that
  lacks it** ([ADR 0043](../adr/0043-access-logs.md) §2.5, residual of finding F-025; code `6e7cc68`): a kept Let's
  Encrypt site and the server Certbot adds for the redirect to HTTPS (the installer), and every organisation's domain
  site (each `apply`, and again after a new certificate). Until now the installer only printed a command for its own
  site, and the organisations' sites and Certbot's redirect servers kept nginx's access log, with each visitor's
  address and query string. Servers that already had the line are left as they are; nginx tests each change, and a
  site it refuses is put back as it was, with a warning. `custom-domains.sh list` names a site that still keeps the log.
- **Operators:** `git pull`, then `sudo scripts/install.sh` (or wait for the next run of `custom-domains.sh`, every
  5 minutes, for the organisations' sites). The old access log files stay in `/var/log/nginx` until logrotate drops
  them (14 days on Ubuntu).

### A queued import stops when its session is ended, and says so (session 78)
- **Changed: ending sessions stops the imports applied in them** ([ADR 0041](../adr/0041-queued-import-account.md) §2.4,
  residuals of finding F-024; code `ce7a774`). A new password, an administrator's reset, *Sign out of every other
  session* or *Sign out* of one session on the list now also stops a spreadsheet import still running that was applied
  in an ended session (the records written stay). Signing out the usual way does not.
- **Changed:** an account removed and made again under the same name is always another account for a queued import,
  even within the same second.
- **Added: the e-mail *Your import was stopped*** to the user whose import stops for any of these reasons (and the
  earlier ones: account removed, disabled, demoted, organisation disabled), with what was written and what was left;
  always sent.
- **Translators:** new message `import-stopped`, drafts in ten languages.
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build`). Accounts made before keep working;
  imports applied before the update are not stopped by ending sessions.

### The data entry API's request bodies checked (session 78)
- **Changed: the official data entry API answers a malformed body with 400 naming the field, no longer 500**
  ([ADR 0067](../adr/0067-data-entry-request-bodies.md), residual of finding F-023; code `ae02b27`): a link that is not
  an object, a link type without its prefix (`pip` for `gs1:pip`), `hreflang` that is not a list of texts, qualifiers
  that are not a list of objects of texts, a list entry that is not an object… on `POST /new`, `POST /validate`, `PUT`
  and `DELETE`. The answer says which field to correct (`links[2].hreflang must be a list of texts`). Nothing such a
  request sent was ever stored; fields the API does not read are still ignored.
- **Fixed: a Resolver CE v2 entry with two languages for the same link is accepted** (the official converter read the
  other v2 format's `language` field and refused it with *Missing key during conversion*).
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build`). A system that sends bodies to the data
  entry API and relied on a 500 for these mistakes now gets 400.

### The server's nginx watched for a repeated host name (session 78)
- **Added: a monitoring check, *Host name at the server's nginx*** ([ADR 0039](../adr/0039-known-public-names.md) §2.4,
  residual of finding F-022; code `d90d3f5`). Once an hour the portal asks the installation's own address, over HTTP and
  HTTPS, under a made-up host name; if an answer sends visitors to that name, the server administrators receive the new
  alert *the server's nginx repeats a made-up host name*, reminded weekly, and a message when it is resolved. It shows
  among the checks of *Operation* on the Overview and in the alert history.
- **Translators:** new messages `alert-hostname` and `alert-hostname-ok`, texts `alerts.kind.hostname` and
  `overview.check.hostname`, drafts in ten languages.
- **Operators:** `git pull` and `docker compose up -d --build`. Installations made before 21 November 2026 whose host
  site still redirects to the client's name will be alerted: run `sudo scripts/install.sh` again.

### Targets outside a list in the report, and the target settings (session 78)
- **Added: *Records outside the rules* also lists targets outside an organisation's list of hosts**
  ([ADR 0037](../adr/0037-target-addresses.md) §2.4, residuals of finding F-020; code `d90fba4`): a link saved before
  the organisation listed its hosts, whose host is not on the list, is shown as *Target outside the organisation's list
  of hosts* (the operator's list for codes no organisation holds), in the screen and in both files.
- **Added: two settings** — `TARGET_PRIVATE_NAMES`, names only the installation's own network answers (an intranet
  under a public domain), refused as targets by the portal and by the data entry API with every name under them; and
  `PORTAL_TARGET_HOSTS_MAX`, how many hosts an organisation's list may hold (50).
- **Translators:** new text `legacy.problem.targetNotListed` and a sentence added to `legacy.intro`, drafts in ten
  languages.
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build`); the two settings are optional
  (`.env.example` shows them). After setting `TARGET_PRIVATE_NAMES`, links already saved to those names stay until
  edited.

### User names of other organisations: a daily limit, and the limits as settings (session 78)
- **Changed: an organisation's administrator can no longer try other organisations' user names slowly**
  ([ADR 0036](../adr/0036-names-and-addresses-across-organisations.md) §2.5, residuals of finding F-019; code `a9f4bc3`).
  Besides the five names already taken every 15 minutes, an administrator who meets twenty names of other
  organisations within a day creates no user, whatever the name, until the oldest of them is a day old; the portal says
  how many hours to wait. Names of the organisation's own users do not count towards the day. Server administrators
  are not limited.
- **Added: two settings** — `PORTAL_NAME_REFUSALS` (names already taken in 15 minutes, 5) and
  `PORTAL_NAME_REFUSALS_DAY` (names of other organisations in a day, 20), each within bounds; empty keeps the defaults.
- **Translators:** new text `users.nameLimitDay`, drafts in ten languages.
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build`); the two settings are optional
  (`.env.example` shows them).

### Single sign-on approvals that lapse, and the domains' periods as settings (session 77)
- **Changed: a server administrator's approval of a single sign-on domain no longer lasts for ever**
  ([ADR 0035](../adr/0035-domain-claims-and-lapsed-proofs.md) §2.7, residuals of finding F-018; code `08d19b4`). The
  daily look at the domains' DNS records now also looks behind approvals and behind domains accepted at the upgrade to
  3.2.0: once their record is published they become DNS proofs; otherwise they lapse a year after they were given. A
  lapsed approval still signs people in, but another organisation that proves the domain takes it over; its
  administrators receive the new alert *the approval of … has lapsed*, and a server administrator can approve it again.
  The Single sign-on screen shows until when each approval lasts.
- **Added: three settings for the domains' periods** (§2.6): `PORTAL_DOMAIN_CLAIM_DAYS` (a claim's wait for its record,
  7), `PORTAL_DOMAIN_LAPSE_DAYS` (a missing record before a domain or proof lapses, 7) and `PORTAL_SSO_APPROVAL_DAYS`
  (365), each within bounds; empty keeps the defaults.
- **Translators:** new texts `sso.approvalLapsed`, `sso.approvalUntil` and the message `alert-approval-lapsed`, drafts in
  ten languages.
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build`); the three settings are optional
  (`.env.example` shows them). Domains accepted at the upgrade lapse a year after that upgrade unless their DNS record
  is published.

### Your sessions, and signing out of every other one (session 77)
- **Added: the Options dialog lists the browsers where your account is signed in** ([ADR 0066](../adr/0066-list-of-sessions.md),
  the residual of finding F-016; code `f6ad0b2`): browser and system (*Safari on iOS*), how you signed in, when and the
  last activity, this browser marked. **Sign out** ends another session at once, every copy of its cookie included;
  **Sign out of every other session** ends all but this one and says how many. Both are in the activity log
  (*Other sessions ended*, with the count).
- **Changed:** a sign-in keeps the browser's and system's names (from short fixed lists), never the browser's full
  identification or the address. Sessions opened before the update are listed as an unknown browser.
- **Translators:** new texts `sessions.*` and `audit.action.sessions-end`, drafts in ten languages.
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build` as usual). Nothing for `.env`.

### Static analysis of the code (session 76)
- **Added: the development tests analyse the Python code with Bandit and the shell scripts with ShellCheck**
  ([ADR 0065](../adr/0065-static-analysis.md), the sixth residual of finding F-015; code `1c937cf`), on every push and
  before it; any finding fails them, and a finding accepted in the code says which check it silences and why.
- **Fixed on the way:** an installer check (`A && B || C`) and the domain script's site names (a prefix used as a
  pattern) written as intended; four internal checks of the portal that `python -O` would have removed are explicit
  errors. Nothing changes in what the software does.
- **Operators:** nothing to do (`git pull` and `docker compose up -d --build` as usual). Nothing for `.env`.

### The engine's source and the development tests' tools checked by hash (session 76)
- **Changed: the portal's image checks the GS1 Barcode Syntax Engine's source before building it**
  ([ADR 0033](../adr/0033-supply-chain.md) §2.11, the fourth residual of finding F-015; code `ddd67a4`). The release's
  tarball, fetched from GitHub by its tag, must hold exactly the files whose digest is written in
  `portal/tools/build-syntax-engine.sh` for that release; otherwise the build stops and says so. A future engine
  release needs its digest added there (the build prints the value).
- **Changed (development and CI only):** the tests' npm packages (`gs1encoder`, `epc-tds`, `ajv-dist`) are installed from
  lock files with their SHA-512 (`dev-tests/node/`, `npm ci`), Docker Compose is checked against its SHA-256, and the
  cloud sessions' nginx is built only from its release's commit. Nothing reaches an installation.
- **Operators:** nothing to do beyond the usual `git pull` and `docker compose up -d --build`; the portal's build now
  checks the engine's source on the way. Nothing for `.env`.

### Spreadsheet import previews: fast whatever the file, and one at a time per organisation (session 76)
- **Fixed: the preview of a spreadsheet with many records of one identifier took minutes** ([ADR 0064](../adr/0064-import-preview-in-turn.md),
  the first and third residuals of finding F-014; code `d29c9ed`). The warnings on safety-critical links compared
  every record with every other record of its identifier: 5,000 batches of one product took a minute and a half (the
  browser was told the server did not answer after one minute), and a file whose records all had another default
  target than the identifier's stored records could exhaust the portal's memory. Each identifier's records are now read
  once; such a preview takes about a second. The Resolution tab's count of batch records lacking a safety link is
  computed the same way.
- **Changed: the message *This identifier has other records (…)* names the first ten** and then *and N more* (new
  text in twelve languages; drafts except pt-BR and en-GB). The editor's panel of the identifier's other records still
  lists them all.
- **Added: previews take their turn.** One preview at a time per organisation, and two at once in the installation;
  a preview that waits more than ten seconds is told *Other imports are being checked at the moment. Try again in a
  few seconds.* (new text in twelve languages). Nothing changes for one editor importing.
- **New setting `PORTAL_IMPORT_PREVIEWS`**: previews at once in the installation, **2** when empty or absent; 0 for no
  limit. Raise it only if the portal runs more processes (`PORTAL_SERVICE_PROCESSES`).
- **Operators:** `git pull`, then `docker compose up -d --build`. Nothing needs to be added to `.env`
  (`grep -q '^PORTAL_IMPORT_PREVIEWS=' .env || printf 'PORTAL_IMPORT_PREVIEWS=4\n' >> .env` for another number);
  no stored data changes.

### Limits of the host's nginx (session 75)
- **Added: the host's nginx limits each client address for every site it serves** ([ADR 0063](../adr/0063-host-nginx-limits.md),
  the fourth residual of finding F-013; code `af7558f`): 200 connections at once and 200 requests a second (bursts of 400),
  429 beyond them, and the time a slow client may take (10 s for the headers, 15 s between reads of the body, 30 s
  between writes of the answer). The installation's proxy keeps its finer limits behind it. Only in the modes
  `letsencrypt` and `certificate` (nothing changes with `TLS_MODE=external`).
- **New settings `HOST_NGINX_LIMIT_CONNECTIONS` and `HOST_NGINX_LIMIT_RATE`** (200 each by default; 0 turns one off),
  read by the installer. Addresses exempt at the proxy (`PROXY_LIMIT_EXEMPT`) are not exempt at the host: for an
  integrator resolving in bulk, raise the rate.
- **Operators:** `git pull`, then **run the installer again** (`sudo scripts/install.sh`; it keeps your settings and
  site) so that it writes `/etc/nginx/conf.d/gs1resolver-limits.conf`, tests nginx and reloads it; then
  `docker compose up -d --build`. Nothing needs to be added to `.env` unless other numbers are wanted
  (`grep -q '^HOST_NGINX_LIMIT_RATE=' .env || printf 'HOST_NGINX_LIMIT_RATE=400\n' >> .env`, then the installer again).

### Example passwords: the first user never created with one, an alert while one is in use (session 75)
- **Changed: the portal no longer creates its first user with the example password of `.env.example`**
  (`PORTAL_ADMIN_PASSWORD=change-me-please`) on an installation reached by others ([ADR 0062](../adr/0062-example-secrets-watched.md),
  the third residual of finding F-012; code `3fb41cf`); it logs that a password of your own is needed. The installer
  always wrote one.
- **Added: a monitoring check, *Example passwords*.** While MongoDB's root password, or the first administrator's
  password, is still the public example, the server administrators receive an alert by e-mail (reminded weekly) and
  see it on the Overview; *Resolved* when both are changed (new messages and texts in twelve languages; drafts except
  pt-BR and en-GB). Until now `portal-db-init` only printed a warning in its log.
- **Operators:** `git pull`, then `docker compose up -d --build`. Nothing for `.env`. If the alert arrives: on the
  server, `sudo scripts/rotate-secrets.sh mongo` for MongoDB's root password; for the first administrator, sign in
  and change the password in *Options*.

### Read-only file systems for the Python services (session 75)
- **Changed: the resolver, the data entry API, `portal-db-init`, the portal and its worker run with a read-only root
  file system** ([ADR 0061](../adr/0061-read-only-file-systems.md), the second residual of finding F-012; code
  `6f2d2d8`). They can write only to `/tmp`, now a memory file system emptied at every start (64 MB; 256 MB for the
  portal and the worker, whose spreadsheet exports use temporary files), and the portal to its configuration volume.
  The proxy and the database are unchanged.
- **Operators:** `git pull`, then `docker compose up -d --build`. Nothing for `.env`; no stored data changes. Editing
  a file inside one of these containers (`docker compose exec … sh`) no longer works, as intended. After the update,
  try a label, an export, an import and a link check in the portal (the test plan lists them).

### One link check per organisation, also when two start at once (session 75)
- **Fixed: two link checks of one organisation started at the same moment could both be queued**
  ([ADR 0060](../adr/0060-link-check-budget.md) §5, the second residual of finding F-011; code `6660e13`). The test for a
  check under way and the creation of the new one now run under one lock per organisation shared by every portal
  replica, so the second start sees the first and says *Another link check of your organisation is already under
  way*. Nothing changes for one start at a time.
- **Operators:** `git pull`, then `docker compose up -d --build`. Nothing for `.env`; no stored data changes.

### A daily budget of link checks per organisation (session 75)
- **Added: each organisation may have a set number of addresses checked a day** ([ADR 0060](../adr/0060-link-check-budget.md),
  the first residual of finding F-011; code `293c0f6`). Until now an editor could start one check after another without
  end, each sending up to 5,000 requests to other sites. Every check now counts its addresses — every record, the
  import preview and the editor's check of one record — and one that does not fit in what is left of the day is not
  started: *Your organisation's daily limit of link checks has been reached* (new text in twelve languages; drafts
  except pt-BR and en-GB). The operator's codes have a budget of their own.
- **New setting `PORTAL_LINKCHECK_DAILY_LIMIT`**: the addresses a day, **20,000** when it is empty or absent (four checks
  of every record at the largest size); 0 switches the budget off.
- **Operators:** `git pull`, then `docker compose up -d --build`. Nothing needs to be added to `.env` unless another
  number is wanted (`grep -q '^PORTAL_LINKCHECK_DAILY_LIMIT=' .env || printf 'PORTAL_LINKCHECK_DAILY_LIMIT=50000\n' >> .env`);
  one new small collection in the portal's database, created by itself.

### Scans answered in another language or for another market, on the Requests screen (session 75)
- **Added: the request log records when the link given did not serve the language or market asked**
  ([ADR 0028](../adr/0028-language-fallback.md) §6, the third residual of finding F-010; code `70ec691`). Since 3.2.0 such
  an answer carries `Resolution-Fallback`; now the resolver also stores it in the request's event (field `ns`). The
  Requests screen's *Outcome* filter has *Language or market not served*, and such a row is marked *not served:
  language* or *market* beside its outcome; the CSV export has a column `notServed`. An organisation can see which
  codes are scanned in a language its leaflets do not have (new texts in twelve languages; drafts except pt-BR and
  en-GB). Requests recorded before this change have no such mark.
- **Operators:** `git pull`, then `docker compose up -d --build` (the resolver and the portal change together).
  Nothing for `.env`; no stored data changes.

### A save that removes links, in one write (session 74)
- **Changed: a save that adds some targets and removes others is applied whole or not at all**
  ([ADR 0059](../adr/0059-save-in-one-write.md), the second residual of finding F-009; code `4e38aa4`). Until now the
  portal saved such a record in two calls to the data entry API, and when the second failed the new targets were saved
  beside the old ones (*The new targets were saved, but … old target(s) could not be removed*). The editor, the tenant
  API and the spreadsheet import now send one call; refused, the record stays as it was.
- **Added to the official data entry API:** `PUT` accepts an optional `removeLinks` list, the links removed in the same
  write as the links sent are merged (one not found is ignored; `removedLinks` in the answer counts those removed; 400
  for a link both sent and named, or a record that would keep no link). Requests without it behave as before.
- **Operators:** `git pull`, then `docker compose up -d --build` (the portal and the data entry API change together).
  Nothing for `.env`; no stored data changes.

### A save over someone else's change is refused (session 73)
- **Added: the editor no longer saves over a change it has not seen** ([ADR 0058](../adr/0058-record-revision.md),
  the first residual of finding F-009; code `b7e282c`). Until now, when two people had the same record open, the one
  who saved last silently replaced the other's save (the links the first person added were removed). The editor now
  remembers the version of the record it opened and sends it with the save and the delete; if someone else saved or
  deleted the record in between, nothing is saved and the editor says so, with a button that opens the record again
  (new texts in twelve languages; drafts except pt-BR and en-GB). A new record that someone else created while it was
  being filled in is refused the same way.
- **Added to the tenant API:** the read of a record gives its version as an `ETag` header; a `PUT` or `DELETE` that
  sends it back as `If-Match` (or `If-None-Match: *` to create only) answers **412 `record.changed`** instead of
  replacing a change made in between, and a save answers the new `ETag`. Without the headers nothing changes
  (`portal/openapi.json`, [API reference](../api-reference.md)).
- **Added to the official data entry API:** `PUT`, `POST /new` and both `DELETE`s accept the same optional headers,
  checked inside the conditional write of ADR 0027 (412 with nothing written), and their answers carry the record's
  new `revision`; requests without them behave as before.
- **Operators:** `git pull`, then `docker compose up -d --build`. Nothing for `.env`; no stored data changes.

### Debian's security updates in the Python images (session 72)
- **Changed: the resolver's, the data entry API's and the portal's images take Debian's security updates when they are
  built** ([ADR 0033](../adr/0033-supply-chain.md) §2.10; code `a3fa9ae`). The supply-chain scan found a HIGH
  vulnerability in linux-pam (CVE-2025-6020) in the three images. Debian published its correction after the newest
  `python:3.12-slim-bookworm` digest, so a new digest could not bring it. Each image now runs `apt-get upgrade` of
  the packages its base already holds, as the proxy (`apk upgrade`) and the database image (`dist-upgrade`) already
  did; no new package is installed, and no exception was added to the accepted list.
- **Operators:** after `git pull`: `docker compose build --pull --no-cache`, then `docker compose up -d`. Nothing for
  `.env`. A later plain `docker compose up -d --build` reuses the update's cached layer until the base image's digest
  changes; `--pull --no-cache` takes the day's updates.

### The portal on a host name of its own (session 71)
- **Added: the portal can have a host name of its own, apart from the resolver's**
  ([ADR 0057](../adr/0057-portal-own-host-name.md), amending ADR 0038 §2.5; code `6933371`). Until now the portal, the
  resolver's pages, the home page and the data entry API's Swagger UI always shared the installation's name, so a
  script on any of those pages would have run with the portal's origin. An operator who sets
  `PORTAL_ORIGIN=https://portal.example.org` in `.env` now gets the portal on that name only: the installation's
  proxy serves nothing else there (any other path goes to the resolver's name) and sends the portal's pages, sign-in
  and API on the resolver's name to the new one. The tenant API (`/portal/api/v1`) and the files the home page reads
  (the appearance, logo and icon) keep answering on the resolver's name too, so integrations need no change. The
  installer adds the name to the host's nginx site, asks Let's Encrypt for one certificate covering both names and
  checks the portal on its name; a value that is not `https://` and a host name stops it with the reason.
  **Nothing changes without the setting**: one name, as before. Choosing a name needs a DNS record for it, the
  single sign-on providers' callback changed to `https://<name>/portal/sso/callback`, and users signing in once more
  on the new name (old addresses are redirected).

### Records outside the rules: a report for the operator (session 70)
- **Added: records written before today's rules are reported to server administrators**
  ([ADR 0056](../adr/0056-records-outside-the-rules.md), completing sessions 63 and 64). Since 3.2.0 the official data
  entry API refuses anchors that are not `/AI/value` with a GS1 primary key and targets that are not public `https:`
  addresses, but what it had stored before stayed as it was, still resolved, and some of it never appeared in
  *Registered records*. A new section *Records outside the rules* on the *Organisations* screen reads, on request,
  every record of the installation and lists each identifier the portal's rules refuse (another shape, an AI that is
  not a primary key, a qualifier written into the value, a wrong check digit, a `_`) and each target that is not
  HTTPS, points inside a network or is badly written — the counts and the first 20 rows, with the organisation that
  holds each prefix, and every row in Excel or CSV (journal event *Export of records outside the rules*). Nothing is
  changed: corrections stay with the operator, through the data entry API or in the portal.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`. Run the check once after
  updating and hand each organisation its rows. Commit `af12fac`.
- **Translators:** the section's texts (`legacy.*`), the message `legacy.format` and `audit.action.legacy-export`,
  drafts in ten languages.

## 3.2.1 — 23 November 2026

A documentation release of 3.2.0: the public record of the security and resilience assessment, so that `master`
carries it. No change to the software; a development test uses a name reserved for examples instead of a real
organisation's domain. Nothing to do when updating beyond `git pull`.

### A public record of the security and resilience assessment (session 69)
- **Added: `Documentation/security-assessment.md`** ([ADR 0055](../adr/0055-public-assessment-record.md), amending
  ADR 0020). What the assessment covered and how — the threat model, the review by area, the proof of each finding by
  a development test that fails before its fix, mutation checks, the continuous integration, the test plans on
  staging, and what it is not (an independent penetration test) —; a table of every finding fixed (F-001 to F-033 in
  the code this project added, U-001 to U-006 in the official project's), each with a neutral title, its area, its
  severity before the fix, its ADR, the commit that completed it and its release (all in 3.2.0); the resilience and
  performance work; the hardening still in progress, by category; and advice for operators (commit `d5c24e2`). Linked from the README,
  the documentation index, the threat model and `SECURITY.md`. No change to the software.

## 3.2.0 — 23 November 2026

The security and resilience assessment's release: everything below down to 3.1.1, from the threat model (session 27)
to the last finding fixed (session 69). A minor release of v3, like 3.1.0: the same architecture, services, routes and
stored data, an installation of 3.1.x upgraded in place. Each entry below says what operators must do; read the
paragraphs that follow before updating.

Change of behaviour an integrator may notice: the official data entry API (`/api`, `/swaggerui`) is closed to every
address that `DATA_ENTRY_API_ALLOW` does not list; organisations' systems use the tenant API. Its writes answer 409
when a key keeps changing under other writers, and a list sent to `POST /new` answers the error of the first item not
written instead of 201. Every target it is sent must be an `https:` address with a public host name (400 otherwise; a
target the key already holds is accepted). Every anchor it is sent must be `/AI/value` with a GS1 primary key (400
otherwise; qualifiers go in `qualifiers`).

Before updating an existing installation with `git pull`, add `RESOLVER_DB_PASSWORD` and `DATA_ENTRY_DB_PASSWORD` to
`.env` (or run the installer again): without them the resolver and the data entry API refuse to start on a real domain
(session 45, below).

### An organisation given a prefix a forwarding rule covers is told (session 69)
- **Changed: an organisation learns that a prefix it has just been given is already forwarded**
  ([ADR 0054](../adr/0054-forwarding-tells-new-prefixes.md), completing session 61's change). Since session 61 an
  organisation is told when a forwarding rule starts or stops sending its codes elsewhere; it was not told when a
  server administrator gave it, in *Organisations*, a prefix that a rule switched on already covers, so its
  administrators could keep records no scan would reach. Now, when an organisation is created or its prefixes change,
  each such rule is an event *Prefix covered by a forwarding rule* in its own audit trail (by the operator) and an
  e-mail alert to its administrators, *A forwarding rule sends codes of prefix … to another resolver* (the prefixes
  given, the destination, when). The same prefixes saved again, prefixes taken away, or a rule that is off tell
  nobody.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`; the message needs e-mail set up.
  Commit `3941d91`.
- **Translators:** one new e-mail message (`forwarding-covered`) and one text (`audit.action.forwarding-covered`),
  drafts in ten languages.

### Settings the resolver cannot read again expire after 15 minutes (session 68)
- **Fixed: settings the resolver cannot read again no longer apply for ever**
  ([ADR 0053](../adr/0053-settings-age.md); a deliberate change to the official resolver's heartbeat, which gains a
  field). The resolver keeps what the portal sets (forwarding, the organisations' domains and brands, the strict mode,
  the appearance, the request log's retention) and reads it again every 30 to 60 seconds; when it could not read it,
  it went on with the last values for as long as it ran, telling nobody, so that a forwarding rule or the resolver of
  last resort switched off in the portal could keep sending scans to another resolver. Now, after 15 minutes without
  reading them, it applies no forwarding rule and no resolver of last resort (the scan is answered by this resolver's
  records) and shows the item's pages without the organisations' brands and with the original appearance, until it
  reads them again; it keeps the domains, the strict mode and the retention, whose absence would loosen what it
  answers. Its log has an error line, `GET /heartbeat` answers `"settings": "stale"` (else `"current"`), and the
  portal's server administrators receive the alert *Resolver's settings* by e-mail (new check in the overview's
  Operation and in *Alerts*), with a message when it reads them again.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`: the optional setting
  `RESOLVER_SETTINGS_MAX_AGE_S` (seconds, 60 to 86400, default 900) changes the limit; the resolver's log says it at
  start. Commit `5df16ce`.
- **Translators:** two new e-mail messages (`alert-settings-stale`, `alert-settings-current`) and three texts
  (`alerts.kind.settings`, `overview.alert.settings`, `overview.check.settings`), drafts in ten languages.

### An outage of the database answered within seconds (session 67)
- **Fixed: while the resolver cannot reach MongoDB, each scan is answered within 5 seconds**
  ([ADR 0052](../adr/0052-database-time-budget.md); a deliberate change to the official resolver's connection). A
  request reads the database up to six times (the organisations' domains, forwarding, the strict mode, the request
  log's retention, the brands, the appearance and the record), and each read waited 30 seconds for an unreachable
  database: one scan could wait three minutes before the *Please try again in a moment* of session 66, holding one of
  the resolver's threads, so that other scans queued and timed out. All the reads of a request now share one time
  budget: during an outage the scan is answered 503 within it, with `Retry-After` of the same number of seconds (5
  instead of 30); a working database answers well within it.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`: the optional setting
  `RESOLVER_DB_TIMEOUT_MS` (milliseconds, 500 to 60000, default 5000) raises the budget for a slow but working database;
  the resolver's log says the budget at start. Commit `990b469`.

### A failure of the records' database answered "try again", never "not registered" (session 66)
- **Fixed: while the resolver cannot read its records' database, a scan is answered 503 with `Retry-After`**
  ([ADR 0051](../adr/0051-records-unavailable.md); a deliberate change to the official code). The official code read
  the database's failure like a missing document: during an outage of MongoDB every scan, of registered codes too, was
  answered 404 with the page *No information registered for this product*, counted in *Requests* as *Code not
  registered* and, with the resolver of last resort switched on, sent to that other resolver. It is now answered 503
  with `Retry-After: 30` (5 since session 67) — the page *The request could not be completed — Please try again in a moment* for a browser,
  `The resolver cannot read its records at the moment: try again later` for an app — counted under *Error* when the
  request log can still be written (it uses the same database), and never
  sent to the resolver of last resort; a button of the item's page answers the same. Prefix rules still forward, an
  invalid code is still 400.
- **Integrators:** an app can tell an outage (503, try again after `Retry-After`) from a code nobody registered (404).
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`. Commit `98c083b`.

### Error answers without the exception's text; no editor in the images (session 65)
- **Changed: error answers of the resolver and the data entry API carry a fixed text**
  ([ADR 0050](../adr/0050-error-answers.md); a deliberate change to the official code). The official code answered a
  failure with the exception's text — `Database error: ` followed by PyMongo's message, which names the database's
  host and port, `Internal Server Error - …`, `Duplicate key error: …`, `Unexpected error occurred. Details: …` — and a
  body that was neither an object nor a list with the body itself. These answers now say `Database error: see the data
  entry service's log`, `Internal server error: see the resolver's log` and the like, with the same status; the
  exception and its traceback go to the service's log (`docker compose logs resolver-service` or `dataentry-service`).
  A document written by another request between the check and the insert answers 409 naming the document. The code's
  own refusals (registration rules, targets, anchors, values, EPC binary strings) keep their texts.
- **Changed: the resolver's and the data entry API's images install no editor.** The official images installed
  `nano`; the final stage of both now installs no package from Debian's repository (`docker compose cp` copies a file
  in or out of a container).
- **Integrators:** a system that read the cause of a 500 out of the answer finds it in the service's log; statuses
  are unchanged.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`. Commit `6653986`.

### Anchors of one shape and one document id per anchor in the data entry API (session 64)
- **Changed: the official data entry API accepts anchors of one shape only**
  ([ADR 0049](../adr/0049-data-entry-anchors.md); a deliberate change to the official code). Every anchor sent to
  `POST /new` (one entry, a list, or the legacy v2 key type and key), `PUT` and `POST /validate` must be `/AI/value`:
  one of the sixteen GS1 Digital Link primary keys and its value, in printable ASCII, with no other slash and no
  spaces. Anything else — an anchor carrying qualifiers (`/01/…/10/LOT`), another AI, a value with spaces or accents —
  is answered **400** naming the anchor, with nothing written (a list is refused whole). The official API stored such
  anchors without checking their qualifiers or values, under ids the resolver never reads.
- **Fixed: a key value with `_` keeps its anchor.** The official API turned every `/` of an anchor into `_` in the
  document's id and every `_` back into `/`: `/8004/9506000AB_12` was listed and answered as `/8004/9506000AB/12`, and
  `/8004/A/B` and `/8004/A_B` were one document. An id now splits at its first `_` (the AI is digits only), in the data
  entry API and in the resolver: a value's own `_` is kept, a `%2F` in a request never reads another key's record.
  `GET`, `PUT` and `DELETE /api/{AI}/{value}` answer 400 when the AI part holds `_`, and `GET /api/{AI}/{value}/…`
  (more segments) answers 400. Stored documents keep their ids; a document written before from an anchor of another
  shape is listed in `/summary` under the anchor its id now gives (`/01/X_10_Y`) and can be removed with `DELETE`.
  The portal's behaviour does not change.
- **Integrators:** a system that writes through `/api` must send the key as `/AI/value` and its qualifiers in
  `qualifiers`.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`. Commit `6527a49`.

### Targets sent to the data entry API follow the portal's rule (session 63)
- **Changed: the official data entry API refuses the targets the portal refuses**
  ([ADR 0048](../adr/0048-data-entry-target-rule.md); a deliberate change to the official code). The official API
  stored any `href` — `javascript:`, `data:`, `http:`, an IP address or a name inside the operator's network — and the
  resolver then redirected whoever scanned the code to it. Every target sent to `POST /new` (one entry, a list, or
  the legacy v2 `targetUrl`), `PUT` and `POST /validate` must now be an `https:` address with a public host name, as
  in the portal ([ADR 0037](../adr/0037-target-addresses.md)): no user name or password before the host, no IP
  address however written, no name such as `localhost`, `.local` or `.internal`, no spaces or control characters.
  Anything else is answered **400** naming the link and the reason, with nothing written (a list is refused whole). A
  target the key already holds is accepted as it is, so records saved before keep resolving and can still be
  rewritten. The portal's own behaviour does not change: it already refused these targets.
- **Integrators:** a system that writes through `/api` with `http:` targets, or targets on internal names, must send
  `https:` addresses on public names after the update.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`. Commit `0067b4c`.

### Compressed links decompressed within limits (session 62)
- **Changed: a one-segment path starts the GS1 Digital Link Toolkit only when it can be a compressed GS1 Digital
  Link** ([ADR 0047](../adr/0047-toolkit-processes.md); a deliberate change to the official code). The official
  resolver started a Node.js process for every path of one segment — `/wp-login.php` as well as a compressed link —
  and waited for it without a time limit. Now a segment that is not 4 to 1,024 letters, digits, `-` or `_` is
  answered 400 at once; at most two toolkit processes run at a time in each server process, a process still running
  after 3 seconds is stopped, and when none can answer in time the resolver answers **503 with `Retry-After: 1`**
  (*Please try again in a moment*; JSON for applications), counted as an error in the request log. The answer for a
  compressed link is remembered, so scanning the same code again starts nothing; the 400 for a segment that does not
  decompress no longer carries the toolkit's own error text. Uncompressed links and EPC binary strings are not
  affected.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`. Commit `642839d`.

### A forwarding rule told to the organisations it concerns (session 61)
- **Changed: an organisation learns when a forwarding rule sends its codes elsewhere**
  ([ADR 0046](../adr/0046-forwarding-tells-organisations.md)). A prefix rule of the server administrators
  ([ADR 0018](../adr/0018-forwarding.md)) answers every code of its prefix before this resolver's records, an
  organisation's records included; before, only the operator's audit trail recorded it. Now each change that changes
  where an organisation's codes go — a rule added or removed while on, switched on or off, given another destination
  or way of sending — is also an event in that organisation's own audit trail (by the operator) and an e-mail alert to
  its administrators: *Codes of prefix … are now sent to another resolver* (the destination, the organisation's
  prefixes covered, when) or *… are no longer sent to another resolver* (to check the records that answer again).
  Changing only a rule's note, or a rule that stays off, tells nobody. The messages are alerts (Options → E-mail, on
  by default), in the twelve languages; the *Forwarding* screen says so beside the rules.
- **Operators:** after `git pull`: `docker compose up -d --build`. Nothing for `.env`; the messages need e-mail set up.
  Commit `8d27572`.

### Only the resolver on an organisation's own domain (session 60)
- **Changed: an organisation's own domain serves its codes and nothing else**
  ([ADR 0045](../adr/0045-organisation-domains-resolver-only.md)). The host's sites that `scripts/custom-domains.sh`
  writes for organisations' domains include a rule it writes too (`/etc/nginx/snippets/gs1resolver-domain-paths.conf`):
  the portal's addresses (`/portal`, `/portal/…`) answer **302** to the same address on the installation's own name
  (`PORTAL_ORIGIN`, else `RESOLVER_PUBLIC_URL`, else `https://FQDN`), and the official data entry API (`/api…`,
  `/swaggerui…`) answers **404**. Before, the domain also showed the operator's portal — a sign-in page under a name
  the organisation controls — and offered the data entry API to the addresses allowed. Codes (with or without the
  domain's stem), `/.well-known/gs1resolver` and the home page answer as before.
- **Changed: sites written before are changed by the next run** of `custom-domains.sh` (the installer's cron: within
  5 minutes of the update): the include put before each `location /`, nginx tested first, a site nginx refuses put back
  as it was (`ERROR`, shown on the domain cards). `list` names a site without the rule; a site without `location /` is
  reported and left alone.
- **Changed: path stems that could never resolve are refused** (`domains.stemInvalid`): a first segment the
  installation's proxy gives to something other than the resolver — `api…`, `swaggerui…`, `portal`, `home` — or
  `.well-known`, in any case; the message says so, in the twelve languages. A domain saved before with such a stem
  keeps it.
- **Integrators:** the tenant API and the data entry API are called on the installation's name, not on an
  organisation's domain.
- **Operators:** after `git pull`: `docker compose up -d --build` (the portal's stem rule); the sites of organisations'
  domains change by themselves within 5 minutes, or at once with `sudo scripts/custom-domains.sh apply`; check with
  `sudo scripts/custom-domains.sh list`. Nothing for `.env`. Commit `f6054b0`.

### Encrypted backups; single sign-on secrets sealed in the database (session 59)
- **Changed: every backup archive is encrypted** with [age](https://age-encryption.org)
  ([ADR 0044](../adr/0044-encrypted-backups-and-sealed-secrets.md)): `resolver-<time>.archive.gz.age` and
  `portal-config-<time>.tar.gz.age`, encrypted as they are written, so neither the local archives nor the off-server
  copy can be read — or changed unnoticed — without the **backup key**. The installer installs age and creates the key,
  `/etc/resolver-backup.key`; on an installation upgraded without it, the first backup run does (`NOTICE` in its log).
  **Keep a copy of that key off the server: without it no backup can be restored.** Without age the backup fails
  (`ERROR`, an alert from the monitoring) rather than writing an unencrypted archive.
- **Added: `BACKUP_RECIPIENTS`** (age public keys: the backups need only those, so the key can be kept off the server),
  `BACKUP_KEY_FILE` (another place for the key) and `BACKUP_ENCRYPTION=off` (the former unencrypted archives, with a
  warning, for a destination that encrypts by itself).
- **Changed: the restore rehearsal decrypts** the newest archive with the backup key (`BACKUP_KEY_FILE` for a key kept
  elsewhere); archives from before are restored as they are. The operator README gives the manual restore with
  `age -d`.
- **Changed: each organisation's single sign-on client secret is sealed in the database** (AES-256-GCM under the new
  `PORTAL_DATA_KEY`, which the installer generates; without it a key of the portal's configuration volume): the
  database or a dump of it no longer gives the secrets. Secrets stored before are sealed when the portal starts. A
  secret that no longer opens (the key lost) is never sent: the sign-in stops and the *Organisation sign-in* screen says
  *secret unreadable*, until an administrator enters it again.
- **Added: `scripts/rotate-secrets.sh data`** (only when named): a new `PORTAL_DATA_KEY`, the former one kept as
  `PORTAL_DATA_KEY_PREVIOUS` until the portal has sealed the secrets again.
- **Operators:** after `git pull`: `sudo apt-get install age`; `grep -q '^PORTAL_DATA_KEY=' .env || printf
  "PORTAL_DATA_KEY='%s'\n" "$(openssl rand -hex 32)" >> .env`; `docker compose up -d --build`; `sudo
  scripts/resolver-backup.sh` (it creates `/etc/resolver-backup.key`); copy that key off the server; `sudo
  scripts/restore-rehearsal.sh`. Archives written before stay unencrypted until the 14 days remove them; the off-server
  destination keeps its own. Commit `513b9a5`.

### Access logs without the client's address or the query string (session 58)
- **Changed: the front-end proxy's access log keeps no personal data by default**
  ([ADR 0043](../adr/0043-access-logs.md)). Each line holds the time, the method, the path's first segment (`/01`,
  `/portal`; `/...` for anything else, such as a compressed link), the status, the size and the time taken: no longer
  the client's address, the rest of the path, the query string, the User-Agent or the referrer, which the request log
  never kept either. The request limits' refusals no longer write the client's address to the error log; they show in
  the access log as status 429.
- **Added: `PROXY_ACCESS_LOG`** in `.env`: `minimal` (the default), `full` (the former line, with the time taken: for
  a diagnosis; personal data, to be stated in the privacy notice while it lasts) or `off`.
- **Changed: the resolver, the data entry API and the portal write no access log** (gunicorn without
  `--access-logfile`), and **the installer's nginx sites keep none** (`access_log off;`, for the organisations' domains
  too). When the installer keeps a Let's Encrypt site that still logs, it prints the command that turns it off.
- **Added: each container's output is bounded**: at most `LOG_MAX_FILES` (5) files of `LOG_MAX_SIZE` (10m), the
  oldest dropped first (Docker kept it whole until the container was removed).
- **Operators:** after `git pull`, `docker compose up -d --build`; then, for a site the installer kept,
  `grep -c 'access_log off' /etc/nginx/sites-enabled/*` and the installer's command for any file that shows fewer
  than its servers. A tool that read the proxy's former lines reads the new ones, or sets `PROXY_ACCESS_LOG=full`.
  Commit `909b826`.

### The host's nginx kept up to date, over HTTP/1.1 (session 57)
- **Security: nginx's release of 18 November 2026** (CVE-2026-123007 and nine more, fixed in nginx 1.30.7 and 1.31.9;
  the most serious needs HTTP/2 and has a public proof of concept). The front-end proxy already runs nginx 1.30.7 (its
  image's digest of 21 November) and meets none of the flaws' conditions; the host's nginx, which ends TLS, is
  Ubuntu's package ([ADR 0042](../adr/0042-host-nginx.md)).
- **Changed: the installer installs or updates the host's nginx on every run** (and Certbot), instead of installing it
  only when missing, and checks its version: a package older than the fixed ones (Ubuntu 24.04 1.24.0-2ubuntu7.20,
  22.04 1.18.0-6ubuntu14.24, nginx.org 1.30.7 or 1.31.9) is reported with the command that updates it.
- **Changed: the HTTPS site written for an existing certificate serves HTTP/1.1 only** (`listen 443 ssl;`). When the
  installer keeps a Let's Encrypt site that serves HTTP/2, it says so and prints the command that turns it off.
- **Operators:** update the host's nginx now — `sudo apt-get update && sudo apt-get install --only-upgrade nginx` —
  or run the installer again. Commit `7c3bea5`.

### A queued import stops when its account may no longer write (session 57)
- **Changed: a queued import writes only while its account may.** The worker reads the account again before each
  record, as every request does: when an administrator removes or disables the account, disables its organisation or
  makes it a reader after *Apply*, the import stops before the next record (*The import stopped: the account that
  applied it was removed or disabled…*, `import.accountChanged`); the records written before stay. An account removed
  and made again under the same name is another account. A prefix taken from the user while the import runs fails the
  next records one by one, instead of only the next import ([ADR 0041](../adr/0041-queued-import-account.md)).
- **New in the audit trail: *Import stopped: the account could no longer write*** (`import-refused`), in the trail of
  the organisation the import was for, with the reason and how many records were written and left.
- **Fixed:** a removed account's queued import ran as an empty account, in the operator's scope.
- Corrects finding F-024 of the security assessment. Commit `4bb4928`.

### Malformed request bodies refused before the route (session 56)
- **Changed: a malformed body is answered with what is wrong, never with an error 500.** Every write to the portal's
  API, the organisations' API included, must send one JSON object; anything else — an array, a text, a number, `null`,
  broken or deeply nested JSON — is answered **400 `request.jsonInvalid`**. A field holding a value of another kind
  than the portal reads (a number for a text, an object for a user name or token, a row of `links` that is not an
  object) is answered **422 `request.fieldInvalid`** with the field's path, such as `links.2.url`
  ([ADR 0040](../adr/0040-request-bodies.md)). Before, 36 of the 60 write routes answered 500 to some such body.
- **Change an integrator may notice:** the organisations' API (`PUT /portal/api/v1/records/…`) answers a body that is
  not an object with 400 `request.jsonInvalid` (it was 422 `request.jsonRequired`, still given for an empty body), and
  a row of `links` that is not an object or a language that is not a text with 422 `request.fieldInvalid` (they were
  dropped silently). `openapi.json` describes both.
- **Fixed:** an XLSX export (records or overview) failed when a translated column title carried a control character;
  such characters are now left out of the workbook.
- Corrects findings F-023 and F-029 of the security assessment. Commit `eda6315`.

### The installation's own names only (session 55)
- **Changed: the resolver writes only names the installation knows.** The linkset's anchors, its JSON-LD `@id`, the
  `Link` and `Resolution-Anchor` headers and the description file's `resolverRoot` are on the name a request was made
  on only when that name is `FQDN`, an organisation's verified domain, or one listed in the new setting
  **`FQDN_ALIASES`** (other names of the installation, separated by commas); any other name a request gives — a forged
  `Host`, a domain not verified yet — gets `FQDN` ([ADR 0039](../adr/0039-known-public-names.md), amending ADR 0009 §8).
  A cache in front of the resolver can no longer keep an answer that points to a name an attacker chose.
- **Changed: redirects without the client's host.** The installation's proxy writes its own redirects (`/portal` →
  `/portal/`, `/home` → `/`) as a path, and the installer's site for an existing certificate redirects plain HTTP to
  `https://FQDN`, never to the `Host` the client sent.
- **Action for operators** whose installation answers on a second name of its own (a server block and certificate
  on the host besides `FQDN`): list it, `printf 'FQDN_ALIASES=second.example.org\n' >> .env`, then
  `docker compose up -d`; until then the linksets on that name carry `FQDN` and GS1's conformance suite fails there.
  Organisations' verified domains need nothing. Installations using the installer's certificate template
  (`nginx-site-https.conf`) get the new HTTP redirect when the installer is run again.
- Corrects finding F-022 of the security assessment. Commit `e8e7a23`.

### The browser's rules: Content-Security-Policy everywhere, HTTPS only (session 54)
- **New: every answer of the portal, the resolver and the data entry API carries a Content-Security-Policy**
  ([ADR 0038](../adr/0038-browser-hardening.md)). The portal's pages may run only the portal's own script files and
  style sheets, load fonts from Google Fonts and images from the installation, call only the installation and never be
  framed; the resolver's pages (a linkset or a choice in a browser, the error pages, the item's page) may run and style
  only their own elements, by a code drawn for each answer, and the item's page loads nothing from other sites;
  redirects, JSON answers and the description file may load nothing; the Swagger UI of the data entry API calls only
  the installation. A script slipped into a record or a page by a flaw would be refused by the browser. The resolver's
  answers also stop browsers guessing a type (`nosniff`) and state the referrer policy that keeps a scanned item's
  address from the sites its links lead to; the portal adds `Cross-Origin-Opener-Policy: same-origin`.
- **New: HTTPS only, for browsers.** Every answer to a request that came over HTTPS carries
  `Strict-Transport-Security: max-age=31536000`, from the installation's proxy: a browser that has seen it uses only
  HTTPS for that name (the installation's and each organisation's domain) for a year, even when someone types
  `http://`. Not for other names under it and not preloaded; nothing over plain HTTP. It relies on the host's proxy
  sending `X-Forwarded-Proto`, as the installer's and Certbot's configurations do.
- The portal stays on the installation's name: a host name of its own was weighed and not taken (ADR 0038 §2.5).
- Corrects finding F-021 of the security assessment. Nothing to add to `.env`; rebuild the services
  (`docker compose up -d --build`). Commit `7447750`.

### Target addresses (session 53)
- **Changed: a target with a user name or password before the host, an IP address, or a name that only exists inside
  a network is refused** ([ADR 0037](../adr/0037-target-addresses.md)). `https://www.brand.example@other.example/`
  opens `other.example`; `https://10.0.0.5/`, `https://2130706433/` (an IPv4 address written as one number) and
  `https://printer.local/` send the person who scans to a device on their own network. The editor, imports (with the
  row), the tenant API (422) and a restored version refuse them with their own message (`link.urlUserInfo`,
  `link.urlAddress`, `link.urlHost`; twelve languages), and forwarding destinations refuse them too. Ports, names
  outside ASCII and a trailing dot are still accepted; records saved before keep their targets until edited.
- **New: the hosts an organisation's links may point to.** On the organisation's page, tab *Targets*, its
  administrators (and the server administrators, also for the codes no organisation holds) list host names, one per
  line; with hosts listed, a record is saved only when each target is one of them or a name under one
  (`link.urlNotAllowed`), the item's page excepted. Empty, as it starts, accepts any public host. Journalled as
  *Link hosts changed* (`target-hosts`); `PUT /portal/api/targets/hosts`.
- Corrects finding F-020 of the security assessment. Nothing to add to `.env`; rebuild the portal
  (`docker compose up -d --build`). Commit `806ff42`.

### User names and e-mail addresses of other organisations (session 52)
- **Changed: an e-mail address is unique within an organisation, not in the whole installation**
  ([ADR 0036](../adr/0036-names-and-addresses-across-organisations.md)). An organisation's administrator could learn
  from the refusal *Another user already has this e-mail address* that a person had an account in another
  organisation; now the same address may be given once in each organisation (the operator's users count as one).
  Password recovery by an address sends a link to each account that has it; organisation sign-in looks for the account
  only in the organisation of the provider's configuration.
- **Changed: an organisation's administrator who tries user names already taken is slowed down.** User names stay
  unique in the installation (they are what people type to sign in), so *The user … already exists* may still concern
  another organisation; after five such answers within 15 minutes the administrator gets *Too many user names already
  in use were tried* (twelve languages) and creates no user until 15 minutes have passed, and every name of another
  organisation tried is journalled as `user-create-refused` in the operator's audit trail. Server administrators are
  not limited.
- Corrects finding F-019 of the security assessment. Nothing to add to `.env`; rebuild the portal
  (`docker compose up -d --build`). Commit `0f432e2`.

### Domain claims that expire, proofs that lapse (session 51)
- **Changed: adding a QR code domain no longer reserves it** ([ADR 0035](../adr/0035-domain-claims-and-lapsed-proofs.md)).
  Until it is verified a domain is a claim, deleted after 7 days; several organisations may claim the same name, and
  the first to verify it keeps it (the other claims go). Before, an organisation could add another's domain without
  ever proving it and keep the rightful owner out.
- **Changed: a verified domain whose DNS record disappears lapses.** The worker looks at the record daily, as before;
  missing for 7 days the domain is shown as *Lapsed*: still served, so printed codes keep working, but no longer the
  default nor a choice for new labels, its administrators receive the new alert *the DNS record that proves the domain
  is missing* (twelve languages), the event `domain-lapsed` goes into the audit trail, and another organisation that
  proves the domain takes it over (`domain-released` in the first one's trail). *Verify* with the record back ends the
  lapse.
- **Changed: single sign-on's DNS proofs lapse the same way**: a lapsed proof still signs people in, but no longer keeps
  another configuration from proving the domain. Approvals by a server administrator do not lapse.
- At the first start after the update, domains added but never verified become claims, deleted 7 days later unless
  verified. Corrects finding F-018 of the security assessment and F-006's residual. Nothing to add to `.env`; rebuild
  the portal (`docker compose up -d --build`). Commit `5405e90`.

### Signing out ends the session everywhere (session 50)
- **Changed: the portal keeps a record of each open session** ([ADR 0034](../adr/0034-session-records.md)). The
  session cookie now carries a random session id, and the portal's database keeps its SHA-256 (new collection
  `sessions`, emptied by MongoDB as sessions end). Signing out removes the record, so a copy of the cookie (from a
  shared computer, a browser profile or a log) stops working at once instead of living until the idle or absolute
  limit. A password change ends every other session of the account and gives this browser a new id; a password set
  through a link or reset by an administrator, and an account disabled or removed or its organisation disabled, end
  them all, and they stay ended when the account or organisation is enabled again (before, enabling it brought a
  copied cookie back to life).
- **Everyone signs in once more after the update**: cookies signed before it carry no session id and are refused,
  with the usual *session ended* message.
- Corrects finding F-016 of the security assessment. Nothing to add to `.env`; rebuild the portal
  (`docker compose up -d --build`).

### Known vulnerabilities looked for; an SBOM per release (session 49)
- **New: the *Supply chain* workflow** ([ADR 0033](../adr/0033-supply-chain.md), step 2) looks for known
  vulnerabilities on every change of a lock file, a Dockerfile or a workflow, and every Monday: pip-audit and npm audit
  read the four Python and two npm lock files, and Trivy scans the five images it builds (which also proves that the
  locks install in them). A vulnerability with a correction available fails it (in the images, HIGH and CRITICAL);
  exceptions, each with its reason, review date and an expiry within 90 days, are listed in
  `.github/supply-chain/accepted.yaml` (at present only files of the official MongoDB image: its `gosu`, database tools
  and `js-yaml`, reviewed as out of reach until the image is rebuilt). The proxy image now takes Alpine's security
  updates at each build (`apk upgrade`), which brought the corrected libxml2 the first scan asked for. The tools are fetched by version and hash, not through third-party
  actions.
- **New: a CycloneDX SBOM of each image** is attached to each GitHub release (`resolver-<tag>-<service>.cdx.json`), and
  kept as an artefact of every run of the workflow.
- **Changed: Pillow 13.0.0 and PyMongo 4.19.0.** The first scan found known vulnerabilities with corrections in the
  locked Pillow 12.3.0 (the portal's labels and logos; 43, five of them critical) and PyMongo 4.16.0 (every Python
  service; 5). The portal now allows Pillow 13 (`>=13.0,<14`), and the resolver's and the data entry API's pins move
  from PyMongo 4.16.0 to 4.19.0, a deliberate change of the official services' versions; behaviour unchanged.
- Corrects finding F-015 of the security assessment, second and last step. Nothing to add to `.env`; rebuild the
  images (`docker compose up -d --build`) to install the new Pillow and PyMongo.

### The supply chain fixed by content (session 48)
- **Changed: every Python package is installed from a lock file with its hashes**
  ([ADR 0033](../adr/0033-supply-chain.md)). The resolver, the data entry API and the portal install `requirements.txt`
  files that list every package, direct or not, at one version with the SHA-256 of its files (`pip install
  --require-hashes`); their direct dependencies moved to `requirements.in`. The portal's packages no longer move to the
  newest release within their ranges at each build. `dev-tests/lock-dependencies.sh` writes the lock files (the
  development tests' first, each service's inside it), so the tests run the images' versions.
- **Changed: base images by digest, actions by commit.** Every `FROM`, the test relay `axllent/mailpit` and the CI's
  MongoDB are named `name:tag@sha256:…`; every GitHub Action by commit. `docker compose build --pull` no longer brings a
  newer image of the same tag: a line's security release arrives as a new digest in the repository, then `git pull` and
  `docker compose up -d --build`.
- **Changed: Node.js in the resolver and the data entry API** comes from the official Node.js image and `gs1encoder`
  from `package-lock.json` (`npm ci --ignore-scripts`); the images no longer pipe NodeSource's setup script into
  `bash` nor run `npm init es6` (which fetched and ran the newest `create-es6`), and no longer contain npm or curl. The
  build refuses a lock whose `gs1encoder` is not the release `docker-compose.yml` names.
- **New: Dependabot** proposes the updates of the lock files, image digests and actions every Monday, against the
  development branch (from the release that carries `.github/dependabot.yml` to the default branch);
  **`SECURITY.md`** says how to report a vulnerability privately.
- Corrects finding F-015 of the security assessment, first step: scanning for known vulnerabilities and an SBOM per
  release follow (ADR 0033, step 2). Nothing to add to `.env`.

### Spreadsheet imports read one row at a time (session 47)
- **Changed: what an imported spreadsheet holds is bounded, not only its size**
  ([ADR 0032](../adr/0032-spreadsheet-reading-limits.md)). Reading stops at the first data row past the format's limit
  (5,000) instead of reading the whole sheet first; only the first 64 columns of a row are read (further columns are
  ignored); blank rows no longer take memory. An Excel file whose contents unpack into more than 32 MB is refused with
  *Once unpacked, the file holds more than 32 MB, the limit for an import. Split the spreadsheet into smaller parts.*
  (twelve languages), as is one compressed otherwise than Excel does. A spreadsheet of the import's layout reaches
  none of these limits; a crafted file of a few kilobytes could before take gigabytes of the portal's memory.

### Request limits per address; anonymous requests counted (session 46)
- **New: the proxy limits how many requests one address may send** ([ADR 0031](../adr/0031-request-limits.md)).
  Resolution and the home page 50 a second (bursts of 100), the portal, its API and the tenant API 30 a second
  (bursts of 90), sign-in, password recovery and single sign-on 60 a minute (bursts of 30), and 100 connections at
  once, counted on the client's address found through the trusted proxies (an IPv6 address with the rest of its
  `/64`). Beyond them the proxy answers 429 with `Retry-After` before any service is reached; the portal shows *Too
  many requests from your address. Wait a moment and try again.* (twelve languages). New settings
  `PROXY_LIMIT_RESOLVE`, `PROXY_LIMIT_PORTAL`, `PROXY_LIMIT_SIGNIN`, `PROXY_LIMIT_CONNECTIONS` (`0` turns one off)
  and `PROXY_LIMIT_EXEMPT` (addresses or networks never limited: list your monitoring and any integrator that
  resolves in bulk). The official data entry API keeps no request rate, only the connection limit.
- **Changed: tenant API calls without a valid key are counted, not stored one by one.** One row per minute,
  operation and status in *Requests → Tenant API* (*no valid key — N calls in this minute*), with the average time;
  the overview adds them up.
- **Changed: failed sign-ins with a user name of no account are counted, not journalled one by one.** Once an hour
  the operator's audit trail gets one event with the count and the first ten addresses (up to two hours after the
  attempts); the overview counts each failure. A wrong password for an existing account is still journalled at once
  in its organisation's trail. The same for a single sign-on answer that reaches the portal without a sign-in in
  progress. Commit `c89c362`.

### The resolver and the data entry API without MongoDB's root user (session 45)
- **Changed: every service connects to MongoDB as a user of its own, with the least privileges it needs**
  ([ADR 0030](../adr/0030-least-privilege-services.md)). The resolver, which reads every anonymous request, and the
  data entry API no longer receive MongoDB's root user: `portal-db-init`, the only service given it, creates at every
  start a user for the resolver (it reads the records and the portal settings it serves from, and writes the request
  log) and one for the data entry API (the records only), as it already did for the portal. A flaw in either can no
  longer reach the portal's users, sessions, API keys or journal, nor create database users. New settings
  `RESOLVER_DB_USERNAME`/`RESOLVER_DB_PASSWORD` and `DATA_ENTRY_DB_USERNAME`/`DATA_ENTRY_DB_PASSWORD` (optionally
  `*_DB_HOST` or a complete `*_DB_URI`); the installer generates the passwords, `scripts/rotate-secrets.sh` rotates
  them (`resolver-db`, `data-entry-db`). With `FQDN` naming a real host, each service refuses to start with the
  example password of `.env.example`, naming the setting.
- **Changed: the resolver's and the data entry API's containers no longer run as root** (a system user, as the
  portal's already did).
- **Changed: without `.env`, MongoDB (27017) and the proxy (8080) are published on the host's loopback address only.**
  An installation made by the installer is unchanged (it writes both addresses); to reach a manual installation from
  another machine set `PROXY_BIND_ADDRESS=0.0.0.0` in `.env`. Commit `3e92870`.

### Requests to addresses users choose: the address checked is the one contacted (session 44)
- **Fixed: the link checker, single sign-on and the check of a QR code domain contact the address they checked**
  ([ADR 0029](../adr/0029-outbound-requests.md)). The portal already refused names that resolve to an internal
  address; it now resolves the name once and connects to the address it checked, keeping the name for the site and
  its certificate, so a name whose answer changes between the check and the request cannot lead the portal into the
  server's own network. Proxies set in the portal's environment (`HTTPS_PROXY`) are no longer used for these
  requests; neither the installer nor the composition sets one.
- **Changed: the link checker contacts HTTPS addresses only.** A target starting with `http://` (the portal saves
  HTTPS targets only; records written through the official API may hold others) is reported as *the address does not
  use HTTPS and was not checked* (twelve languages), without a request.
- **Changed: one link check of many addresses at a time per organisation**, and at most two requests to one site at
  once. A second **Check links** (or import preview check) while one is queued or running answers *Another link check
  of your organisation is already under way. Wait for it to finish or stop it.* (twelve languages). Commit
  `0d23833`.

### A leaflet in another language or for another market is no longer given silently (session 43)
- **Changed: a safety-critical link in a language the person did not ask for now comes with a choice**
  ([ADR 0028](../adr/0028-language-fallback.md)). When a browser asks for a recall status, safety information, patient
  leaflet, summary of product characteristics or instructions for use — or scans a code whose default target is one of
  them — and none of the links is in a language the browser accepts, or marked for the market asked (`?context=`),
  the resolver no longer redirects straight to the other one: it shows the page of a choice with every version of
  that information and its language, under a notice in the visitor's language (*No "Patient information leaflet" in
  your language…*; twelve languages). One tap opens a version. A browser that also accepts the language of the link
  (most send English as a second choice) is redirected as before.
- **Added: the header `Resolution-Fallback`** (`language`, `context` or both) on every redirect or choice whose links
  do not serve the language or the context the request asked for, for every link type, exposed to web apps on other
  origins. Apps (`Accept: */*`) keep receiving the redirect, now with the header. Links that declare no language or no
  context serve everyone, as before. GS1's conformance suite is unaffected.
- **Added: two warnings in the portal** (editor, tenant API `warnings`, import preview), which never refuse a save:
  *Safety-critical links without a language* (marked `und`, undetermined: the resolver cannot tell anyone they are in
  another language) and *Safety-critical links missing in the record's languages* (for example a product page in
  Portuguese and English with a leaflet in English only: a request in Portuguese receives the English leaflet). Commit
  `9f28dab`.

### No lost update when two people change one key (session 42)
- **Fixed: two changes to the same identifier at the same moment no longer overwrite each other**
  ([ADR 0027](../adr/0027-conditional-writes.md)). Every write of the data entry API (`POST /new`, `PUT`, a `DELETE`
  of links or of a record) now writes the key's document only while it is still the one it read; when another user,
  import or system changed it in between, the API reads it again and applies the change on top, so both are kept. If
  the key keeps changing, nothing is written and the answer is 409: the portal shows *The records of this key were
  being changed by someone else at the same moment…* (twelve languages) and the tenant API answers 409
  `upstream.conflict`. A list sent to `POST /new` stops at the first item not written and says which; `POST /new` on
  an existing key no longer answers 200 when the write failed. Commit `875db4b`.

### The journal: insert-only, in a database of its own (session 41)
- **Changed: the portal can no longer change or delete journal events** ([ADR 0026](../adr/0026-journal-integrity.md)
  §2.5.2). The journal (`journal`, `journal_heads`) moves to a database of its own, `<PORTAL_DB_NAME>_journal`
  (`resolver_portal_journal` by default), where the portal's MongoDB user may read and add events but not change,
  delete or index them; `portal-db-init` makes the indexes, applies retention changes and seals the events of earlier
  versions with the root user. A tampered event was already detected by the chains; now the portal's database user
  cannot make one at all.
- **Operators:** take a backup before this update (`sudo scripts/resolver-backup.sh` in the repository, or your own): at the first
  `docker compose up -d --build`, `portal-db-init` moves the journal once and prints `journal moved to
  <name>_journal (N event(s))`; nothing else to do, and the daily dump already covers every database. A line
  `WARNING: … reappeared after the journal moved` means a portal of the earlier version wrote during the update; those
  few events stay in the old place, neither moved nor sealed. Commit `e51f0c1`.

### The journal: an alert when a chain breaks (session 40)
- **Added: an alert by e-mail when the audit trail's integrity check finds a broken chain**
  ([ADR 0026](../adr/0026-journal-integrity.md) §2.5, [ADR 0008](../adr/0008-monitoring-and-alerts.md)). The daily
  verification of the journal's chains, and any administrator's *Verify integrity*, now keep their result; the
  monitoring raises *Alert: … broken chain(s) in the audit trail* to the server administrators, naming each chain, the
  problem and the event, reminds them every day while it lasts and sends *Resolved* once every chain is whole again.
  A receipt typed wrongly is shown to whoever typed it and never alerts. The overview's Operation group shows when the
  chains were last verified, and the *Alerts* screen lists the new kind. Twelve languages. Commit `30c81d5`.

### The journal: written first, sealed, verified (session 39)
- **Changed: a record change is journalled before it is made** ([ADR 0026](../adr/0026-journal-integrity.md)). The
  journal entry of a save or a deletion (the editor, imports, the tenant API, *Fix serial numbers*) used to be written
  after the data entry API had changed the record, and a failure to write it was only logged, so a record could change
  without trace. Now the entry comes first; when the portal's database cannot take it, the change is refused with
  *The audit journal could not be written* (503) and nothing is changed. A change the data entry API then refuses
  adds an entry *Change not completed* naming the attempt; the record's history leaves such attempts out. The changes
  the portal makes to a key's other records when it turns them to explicit default links are now journalled too.
- **Added: every journal entry is sealed in a hash chain**, one per audit trail (each organisation's, the operator's)
  and kind of entry (sign-ins, records, administration), with a key that stays outside the database
  (`PORTAL_JOURNAL_KEY`). Changing, removing or inserting an entry, even directly in MongoDB or in a backup, breaks the
  chain. Entries written before this version are sealed at the first start (marked so). **Operators:** the installer
  adds `PORTAL_JOURNAL_KEY` to `.env` (an installation updated with `git pull` adds it by hand, see the release notes);
  keep it with the other secrets, apart from the backups; `scripts/rotate-secrets.sh journal` replaces it. Without
  it the portal starts and warns that the chains have no key.
- **Added: *Verify integrity* on the Audit trail screen** (administrators): one line per chain with its result and its
  head, a short text to copy and keep outside the server as a receipt; a receipt pasted later is looked for in its
  chain. The worker verifies every chain once a day and writes each head to the portal's log. Twelve languages.
  Commit `ad116df`.

### Single sign-on: domains proved, verified e-mail, the provider's subject (session 38)
- **Changed: an e-mail domain of a single sign-on configuration signs people in only once proved**
  ([ADR 0025](../adr/0025-sso-domain-proof-and-subject.md)). Typing a domain used to claim it: any organisation's
  administrator could list another organisation's domain, or a public mailbox domain, and so keep the rightful
  organisation from using it and send people who typed such an address to their own provider. Now each listed domain
  waits for a DNS TXT record at `_gs1resolver.<domain>` holding `gs1resolver-sso=<token>` (shown on the screen;
  **Verify**), or for a server administrator's **Approve without DNS** (refused when accounts of another organisation
  use the domain). A domain is proved in one configuration at most; a domain only listed elsewhere blocks nobody.
  Password sign-in off applies only to users whose domain is proved. **Operators: configurations saved before this
  version keep working — their domains are recorded as *accepted at the upgrade, without proof* — and should be
  verified or corrected on the *Organisation sign-in* screen**; the portal's log says so at start.
- **Changed: the provider must say the e-mail is verified** (`email_verified: true`); only an explicit `false` was
  refused before. A configuration can say its provider never sends the claim (**The provider does not send
  email_verified**; Microsoft Entra ID by default): **configurations using Entra ID must tick it**, or their users are
  refused.
- **Added: the account is bound to the provider's identity** at its first sign-in through the provider (issuer and
  subject); a later sign-in presenting the same e-mail with another identity is refused, as is an identity already
  bound to another account. The *Users* screen shows the binding and **Forget organisation account**, for a person
  whose account at the provider was recreated; a new e-mail address forgets it too. The journal records the subject
  of each sign-in, each domain proved or approved, and each binding forgotten. Twelve languages. Commit `1699d51`.
- **Fixed: an organisation's administrator could run the operator's provider test** (*Test the provider* of the
  operator's configuration), which reads the operator's provider and shows the result; it is now reserved to server
  administrators, support access still testing the organisation in support. Commit `8b6d643`.

- **Changed: wrong passwords no longer lock an account.** Five wrong passwords for a user name, typed by anyone from
  anywhere, locked it for 15 minutes even for its owner, so anyone who knew a user name could keep an editor or an
  administrator out, repeatedly. Wrong passwords now delay that user name **from the address they came from** only:
  three are free, then 15 seconds, doubling with each further failure up to 15 minutes; the sign-in page says how long
  (*Wait N seconds*, or minutes) and the answer carries `Retry-After`. An address that collects 20 wrong passwords in
  15 minutes, whatever the user names (it was 5), waits 15 minutes. A successful sign-in no longer resets its
  address's count, so an account of one's own cannot be used to keep guessing at others. A user's own wrong current
  password in *Options* still locks the password change after five, and others' wrong sign-ins no longer count there.
  The security message sent at five failures now says the account is **not** locked and counts failures from every
  address (template `sign-in-failures`, in place of `account-locked`; twelve languages). Commit `5527110`.

### The name GS1 Digital Link Resolver Suite (session 36)
- **Changed, deliberately: the project is called GS1 Digital Link Resolver Suite**
  ([ADR 0024](../adr/0024-name-and-about.md)), in place of *GS1 Digital Link Resolver CE — Expansion Pack*, in the
  README, the documents, the upgrade script's messages and the default privacy notice of the twelve languages. **The
  pages' default title changes** from the official project's *GS1 Resolver Community Edition* to the new name: the
  portal (its screens, sign-in page, privacy notice and About page), the home page and the resolver's pages and item's
  page (`RESOLVER_PRODUCT_NAME`'s default). An operator's own title (*Appearance*, ADR 0019) still replaces it; an
  appearance saved earlier with the title left empty stored *GS1 Resolver Community Edition* and now shows the new
  name, its colours, logo and icon kept. What the official project's integrations read keeps the official name: the
  resolver's description file (`/.well-known/gs1resolver`) and the titles of the resolver's and the data entry API's
  OpenAPI descriptions. Commit `71ef8d2`.

### An About page (session 35)
- **Added: an About page** ([ADR 0024](../adr/0024-name-and-about.md)), `/portal/about`, open to anyone and linked
  from the portal's user menu and side menu, the sign-in page and the home page: what the software is, the version
  running (`git describe --tags`, the commit linked and its date), the source code and the Apache License 2.0, the
  manuals linked at that commit, the origin (the official GS1 Digital Link Resolver CE), every third-party component
  and data source with its licence, and the trademark and responsibility notices; twelve languages. The version is
  written when the portal's image is built: `docker-compose.yml` now gives the portal's builds the checkout's `.git`
  (`git pull && docker compose up -d --build` keeps it current; a copy without `.git` shows *version unknown*). The
  repository's address comes from the checkout's `origin`, with any user name or token removed. Commit `b4972fb`.

### The client's address behind proxies (session 33)
- **Fixed: the portal's limits per address and its audit trail now use the client's real address.** The portal took
  the first address of `X-Forwarded-For`, which the client writes: changing it at every attempt escaped the sign-in,
  recovery and link limits per address, and writing someone else's address first had failures counted, and recorded in
  the audit trail, against them. The proxy now finds the client with nginx's `real_ip` through the proxies it trusts
  (the host's nginx behind a loopback `PROXY_BIND_ADDRESS`, and `PROXY_TRUSTED_PROXIES`, which now also takes networks
  and follows a chain of proxies) and sets that address alone in `X-Real-IP` and `X-Forwarded-For` for the resolver,
  the data entry API and the portal. **Operators with a load balancer or CDN in front** must list it in
  `PROXY_TRUSTED_PROXIES`; otherwise every client shares its address (and its limits). Commit `4d96de1`.

### Deleting one record without rewriting the key (session 32)
- **Changed: deleting one record no longer rewrites the identifier's other records**
  ([ADR 0023](../adr/0023-record-level-delete.md)). The data entry API gains a record-level delete: `DELETE
  /api/{ai}/{value}` with `{"removeRecord": true, "qualifiers": [...]}` removes the record with those qualifiers and
  keeps the others, in one conditional write of the key's document (read again when another writer changed it in
  between; 409 after three attempts; the document goes with its last record). A body without `removeRecord`, or no
  body, behaves as before. The portal uses it for *Delete this record*, the tenant API's `DELETE /records/…` and *Fix
  serial numbers* (each serial number written alone first, then the old record removed). Before, the portal deleted
  the identifier's whole document and wrote the other records back, so its codes answered 404 between the two calls,
  and for good when the second one failed; a failed delete now leaves every record in place. An identifier holding a
  record the data entry API would now refuse no longer blocks the deletion of another record. The message *The
  deletion failed and the original record was restored* is gone. Commit `f5642c5`.

### Warnings on safety-critical links and near-duplicate batches (session 31)
- **Added: the portal warns where a scan could receive a link not meant for it** ([ADR 0022](../adr/0022-answering-level.md)
  §2.5), for the five safety-critical link types. In the editor, an orange box under the targets of a batch or serial
  record that lacks a type a broader record holds (*This record lacks safety-critical links that a broader record
  holds*: the types, whose link the request receives, and what the strict mode would do), updated as the form changes;
  under the targets of a product holding such links while the identifier has batch or serial records (*Batches without
  a record of their own receive these links*); and under the qualifiers when a batch or serial value differs from an
  existing one only in capitals, spaces, hyphens, dots, slashes, or O/0 and I/1 (*Batch LOTA already exists for this
  key*). A warning never stops a save.
- The **tenant API** answers each saved record with `warnings` (`warning.walkUp`, `warning.productLevel`,
  `warning.nearDuplicate`, with their parameters; described in `openapi.json`). The **import's preview** marks each
  record with a warning (⚠ and the reason) and counts them; they are imported all the same. The organisation's
  **Resolution** tab counts the batch and serial records lacking such a link and lists the first ten. Texts in the
  twelve languages. Commit `9114e49`.

### The strict mode for safety-critical link types (session 30)
- **Added: a strict mode per organisation for five safety-critical link types** (`gs1:recallStatus`,
  `gs1:safetyInfo`, `gs1:epil`, `gs1:smpc`, `gs1:eifu`; [ADR 0022](../adr/0022-answering-level.md) §2.4). Off by
  default, so nothing changes until an organisation chooses it. With it on, a request for one of these types that names
  a batch or serial number is answered only by a record naming that batch or serial number (a serial within a batch may
  use the batch's record); a link held only by the product, or by a variant, is withheld: **404 with
  `Resolution-Match: withheld`**, so that an app can tell "nothing for this batch" from "nothing at all", and in a
  browser a page saying that the information is not available for that batch, with the product's links under the
  notice that they may not apply to it. A batch nobody registered, or registered with its value typed in another letter
  case, no longer receives the product's *not recalled* page as if it were its own. Other link types, a plain scan, the
  linkset and requests without a batch or serial are not affected.
- The organisation's administrators switch it on in the portal (organisation's page, new tab **Resolution**, with the
  five types and an example of what changes); the server administrator for any organisation and, on the operator's
  page, for the codes no organisation holds. Journalled (*Strict mode changed*); the resolver applies it within a
  minute. Requests kept back appear on the Requests screen as *Withheld by the strict mode* (also under *Not found
  (404)*), in the request log as the outcome `withheld` and in the overview's resolution quality. Texts in the twelve
  languages. Commit `6879817`.

### The level that answered a request (session 29)
- **Added: `Resolution-Anchor` and `Resolution-Match` on every redirect (307) and choice (300)**
  ([ADR 0022](../adr/0022-answering-level.md)): the GS1 Digital Link URI of the record whose links answered, and
  `exact` or `walk-up`. A request for a batch with no record of its own is answered, as the standard requires, by the
  product's record (*walk-up*); an app can now tell, for example, that a `gs1:recallStatus` answer came from the
  product and not from the batch it asked about. Both headers are readable by web apps on other origins
  (`Access-Control-Expose-Headers`). They are not part of the GS1 standards and change no answer the standard defines.
  The notice on the resolver's pages, an optional strict mode per organisation for five safety-critical link types
  (session 30, above) and warnings in the portal follow (ADR 0022 §5). Commit `826a047`.
- **Added: a notice on the item's page and the choice page when their links come from a less specific level** — for
  example *Batch/lot L2 has no information of its own. The links below belong to this level: Product (every unit)…* —
  in the visitor's language (ADR 0022 §2.3). A person who scans a batch nobody registered no longer takes the
  product's recall notice or leaflet for the batch's without being told. The level headings of these pages now show
  batch and serial values as printed (`A/B`, not `A%2FB`). Commit `1bbdb27`.

### The official data entry API closed to the internet by default (session 28)
- **Changed: `/api` and `/swaggerui` answer 403 unless `.env` lists the client in `DATA_ENTRY_API_ALLOW`** (addresses
  or networks, or `all`; [ADR 0021](../adr/0021-data-entry-api-closed.md)). Its one token changes the records of every
  organisation outside the portal's rules and journal, and the proxy published it to everyone; organisations' systems
  use the tenant API (`/portal/api/v1`) with keys of their own. The portal is not affected. Behind the host's nginx
  (`PROXY_BIND_ADDRESS=127.0.0.1`, as the installer sets it) the client is the address the host's nginx names; behind
  another proxy, list it in `PROXY_TRUSTED_PROXIES`. A deliberate change to the official project, where `/api` is
  public. **Before upgrading**: a system that calls `/api` from outside the server needs its address in
  `DATA_ENTRY_API_ALLOW`, or a move to the tenant API.
- **Changed: the home page no longer links to the data entry API's documentation** (menu and card).
- **Changed: example secrets refused outside development.** With `FQDN` naming a real host, the data entry API and the
  portal refuse to start with `.env.example`'s `SESSION_TOKEN`, and the portal with its example `PORTAL_DB_PASSWORD`,
  naming the setting; MongoDB's example password is logged as a warning. The installer already replaces the first two.
- The installer's summary says whether the data entry API is open, and to whom. Commit `8405225`.

### Template values can no longer change a target (session 28)
- **Fixed (security; code from the official project): a request could redirect a template record to a host of its
  choice.** For a record whose qualifier is a template (`{lotnumber}`, which the official data entry API accepts and
  the portal does not create) and for the `{0}`/`{1}` of a serialised key (GIAI, GRAI, SSCC), the resolver put the
  request's value into the stored links as JSON text and parsed it again; GS1's character set 82 allows quotes and
  commas in a batch or serial value, so a crafted link on the resolver's own domain could add or replace a link's
  members, its address among them. The value now goes into a copy of the stored links string by string,
  percent-encoded inside an address. Installations without template records were not affected. Commit `8c06f72`.

### A security assessment, phase 0: the threat model (session 27)
- **Added: [`Documentation/threat-model.md`](../threat-model.md)**, the first step of a security assessment with a view
  to medicines and medical devices ([ADR 0020](../adr/0020-security-assessment.md)): the services and their trust
  boundaries, the assets ranked by their effect on patient safety, the actors, every entry point, the threats with
  the controls that answer them (each with the code that implements it), the hazards that are not attacks, the gaps
  phrased as controls with a priority, and the plan of the review of the code. Weaknesses not yet fixed are kept out
  of the public documents until they are. No change to the software. Commit `450d40e`.

## 3.1.1 — 29 October 2026

A correction of 3.1.0: the EPC's hexadecimal for RFID tags as the tag stores it. Change of behaviour an integrator may
notice: the `hex` of `GET /portal/api/epc` is longer for the schemes whose length is not a multiple of 16 bits; the
NFC links (`…/eh…`, `…/ex…`) do not change.

### The EPC's hexadecimal as the tag stores it (session 26)
- **Fixed: the EPC in hexadecimal was a few digits short for the longer schemes.** A tag's EPC bank is written in
  16-bit words (TDS 2.3: the PC bits count words, the EPC is padded with zeros to the next word), but the label block's
  *EPC (hexadecimal)* — the `hex` of `GET /portal/api/epc`, which goes to an RFID encoder — was padded to a whole digit
  only: an SGTIN-198 had 50 digits instead of 52, an SGLN-195 49, a GRAI-170 43, a GIAI-202 51, an ITIP-212 53, and a
  CPI-var fell short whenever its length is not a multiple of 16. `hex` is now padded with zeros to a multiple of 16
  bits; the 96-bit schemes do not change. The NFC link (`compressedHex`, `…/eh…`) and base 64 (`…/ex…`) do not change,
  so NFC tags already written stay valid; the resolver reads the EPC with or without the extra zeros, so the record
  search by an RFID reader's EPC finds the record either way. ADR 0010 §9. Commit `68f2051`.

## 3.1.0 — 23 October 2026

The first release on `master`, the default branch from now on: everything below down to 1.1.0. Conformant to the
GS1-Conformant Resolver standard 1.2.1 and GS1 Digital Link URI Syntax 1.7.0; GS1's test suite for Resolver 1.2.1
passes 31 of 31. Based on the official GS1 Resolver CE 3.0.0 at `bf885fd`, and numbered after it: the same
architecture, services, routes and stored data, an official v3 installation upgraded in place, with additions and
fixes — a minor release of v3, not a new generation. The fork's checkpoints 1.0.0 and 1.1.0 below came before this
numbering. Changes of behaviour an integrator may notice: `GET /api/index` requires the token; bodies the data entry
API cannot use, and a `DELETE` body that names no link, answer 400.

### Branches (session 25)
- `master` holds the releases and is the default branch; development stays on `gs1br/develop`. The continuous
  integration runs on both.

### People's figures count GS1 codes only (session 25)
- **Changed: robots no longer count as people in the whole installation's overview.** Robots that probe the server
  with a browser's User-Agent were counted among the **Scans**, in *How codes are scanned* and in the resolution
  quality. The whole installation's scans, item page views and clicks, shares, scans per day and quality now count
  requests with a GS1 primary key only, as an organisation's always did; the automated requests and the answer times
  still count every request. **New: Requests without a GS1 code**, a tile of the whole installation's overview (with
  the previous period, in the Excel and CSV exports), counts the requests whose address starts with no GS1 key; its
  title says what they are. The monitoring's spikes of codes nobody registered count primary keys only. ADR 0006 §14.
  Commit `3e66425`.
- **Documented: probes answer 400.** A robot's path such as `/wp-admin/setup-config.php` is answered 400 (the syntax
  check refuses it before the database is read), not 404 as ADR 0006 §12 said: the development test's stand-in for the
  check accepted every path; the test now asks the GS1 Barcode Syntax Engine. Commit `3e66425`.

### The resolver's heartbeat (session 25)
- **Fixed: `GET /heartbeat` of the resolver answered 500** (official code: a `jsonify()` response inside a tuple). It
  answers 200 with its message. Commit `6f28308`.

### Robots out of the list of requests (session 24)
- **Fixed: robots probing random paths still filled the Requests screen**: a path of two or more segments, such as
  `/wp-admin/setup-config.php`, was recorded with its first segment as the GS1 key, so it was stored and listed
  although requests without a key are only counted (ADR 0006 §11). The resolver now records a key only when the path
  starts with a GS1 Digital Link primary key (GTIN `01`, SSCC `00`, GLN `414` …); anything else is counted with the
  requests without a key. A GS1 code read wrong (`/01/` followed by something that is not a GTIN) is still listed.
  Such events already stored leave the list, its export and the map at once, and the worker's housekeeping deletes
  them once their day is counted (journal `requestlog-folded`). ADR 0006 §12. Commit `a4a4f26`.

### The map of requests on the overview (session 24)
- **New: the overview shows the map of where the period's requests come from**, under *Most scanned codes* and beside
  *How codes are scanned*: the Requests screen's map for the overview's 7, 30 or 90 days, a click on a country listing
  its regions and cities under the map; it follows a server administrator's choice of organisation. On a phone it
  comes between the two lists. ADR 0006 §13. Commit `93236e7`.

### Addresses on the name requested (session 23)
- **Fixed: GS1's resolver test suite failed with *No default link found* on a second name of the installation**
  (deliberate change to official code): the resolver wrote the linkset's anchors, the `Link` header's pointer to the
  linkset and the JSON-LD `@id` on `FQDN` whatever name the request came on, and the suite looks for an anchor equal
  to the URI it asked for. They are now on the name requested: an organisation's verified domain with its stem, or
  another name the proxy passes on in `X-Forwarded-Host` (a valid host name); `FQDN` otherwise. The description
  file's `resolverRoot` follows the same rule. Nothing to configure; stored records unchanged. The item's page as the
  default target was not the cause (the suite passes for it). ADR 0009 §8. Commit `69063b0`.

### A DELETE that names no link (session 23)
- **Changed: a data entry API `DELETE` whose body names no link answers 400** (deliberate change to official code):
  `{}`, a body with the qualifiers alone or with `"links": []` deleted the whole document, every record of the key;
  `"links"` as a string answered 500. A body must now list the links to remove; without a body the whole document is
  deleted, as before. The portal is not affected (it sends a body only with the links it removes). Resolution is
  untouched, so conformance to the GS1-Conformant Resolver standard is unchanged. Commit `56b905d`.

### Browser tests that wait for the sign-in (session 23)
- **Development: the portal and mail browser programs wait for the sign-in's outcome instead of a fixed pause**: six
  sign-ins paused 800–1,200 ms before checking, which a loaded machine can outlast (*wrong password message* failed
  once that way in session 22). Each now waits, for up to 10 s, for the message, the overview or the new-password
  dialog it expects; a timeout is reported by the check that follows. Check names unchanged. Commit `76fa572`.

### Cloud sessions with a newer Chromium (session 22)
- **Development: the session start hook links a newer Chromium under the build the pinned Playwright wants**: the
  cloud image moved from Chromium 1194 to 1243 and the browser programs no longer started; the hook now reads the
  wanted builds from Playwright's `browsers.json` and, when the image has newer ones, links them under the wanted
  names in `~/.cache/dev-tests/pw-browsers`. The CI is not affected. Commit `c4c5192`.

### A body that cannot be used (session 22)
- **Fixed: the data entry API answered 500 to a body that was not JSON, and a `DELETE` whose body was a list deleted
  the whole document** (deliberate change to official code): `POST /new`, `POST /validate`, `PUT` and a `DELETE` with
  a body now answer 400 *Request body is not valid JSON*, and `PUT` and a `DELETE` with a body that is not an object
  400 *Request body must be a JSON object*; nothing is written.
- **Fixed: `POST /new` of a record without a link of its default link type answered a broken status** (the status
  line read `0 error`): it now answers 400 *No link of the default link type …*. The portal was not affected by
  either. Commit `dc3e97e`.

### A list of a key's records (session 22)
- **Fixed: `POST /new` with a list kept only the first record of a key that exists** (data entry API, deliberate
  change to official code): a list holding several records of one key (the key's own record and a batch, say)
  answered 201 but, when the key was already registered, stored only the first record and dropped the others; and a
  list naming a record twice for a new key stored it twice, with the same qualifiers. Every record of the list is now
  written, merged into a stored record with the same qualifiers (or one before it in the list) as `PUT` merges links,
  and the key's document is written once. The portal sends such a list when it rewrites a key's document, after
  deleting it, and when it restores a key's records after a failed rewrite: that restore lost records if the failed
  write had created the document. A system calling the data entry API directly was affected. Commit `9e0c266`.

### A record the key does not have (session 21)
- **Fixed: `PUT` and a `DELETE` of links for a record the key does not have changed the key's first record** (data
  entry API, deliberate change to official code): a `PUT /api/<key>` whose qualifiers matched none of the key's
  records answered 200 and merged its links into the key's first record, and a `DELETE` with links removed them from
  it. Both now answer 404 *Record not found* and change nothing. The portal was not affected (it only sends them for
  records it has just read); a system calling the data entry API directly was. Commit `8dbe297`.

### The official project's pull request #128 (session 20)
- **Fixed: `POST /new` of a record that exists duplicated its links** (data entry API, deliberate change to official
  code): sending again a record the key already had (the same qualifiers) added a second linkset object to it, so each
  link appeared twice. The links are now merged as `PUT` merges them — by link type, languages and context, a matching
  link replaced, any other added — and the item description sent replaces the stored one. The portal sends such a
  request when two people create the same record at once and when it restores a key's records after a failed rewrite.
  From the official project's pull request #128, whose fix compared the linkset objects themselves: a link in another
  language would have replaced the type's links. The pull request's two other fixes (the query string added to an
  address that has one, `read_document()`'s answers) were already in the fork. Commit `5d04806`.

### Two follow-ups (session 19)
- **Stopping a running import or link check** ([ADR 0001, section 3.3.1](../adr/0001-portal-state-in-mongodb.md)):
  *Stop import* in the import dialog, *Stop* beside the progress of *Check links* and of the import preview's address
  check. A job waiting in the queue is cancelled at once; a running import stops after the record being written, a
  link check within a second. The records already imported stay and are listed with the number not imported (journal
  `import` with `cancelled=<n>`); a stopped link check keeps no result. New state `cancelled`;
  `POST /portal/api/import/cancel` and `POST /portal/api/links/jobs/<token>/cancel`. Commit `2bdae36`.
- **An alert when GS1's GCP length table in use is old** ([ADR 0008, section 3.1](../adr/0008-monitoring-and-alerts.md)):
  the monitoring's new check *GCP length table* is an alert when the date GS1 gave the list is
  `PORTAL_MONITOR_GCP_DAYS` (90) days old or more, by e-mail to the server administrators with a weekly reminder and a
  message when a newer list is uploaded; unknown without a list. The overview's *Operation* shows the list's date and
  age, the *Organisations* panel says the age under the list, `GET /portal/api/gcp` adds `age`. Commit `83b266d`.
- **Werkzeug 3.1.9**, from the official project's pull request #129 (Dependabot, the resolver): the data entry API
  moves with it, since the services' requirements are installed together in the tests. Commit `949ab50`.

### The staging tests of 21 October (session 18)
- **Fixed: the request log's space limit could not be saved on a fresh page**: on *Requests → Retention*, *Save*
  beside *Most space on disk (MB)* reloaded the page unless the days had been saved first in the same page, and each
  save of the days added another copy of its handler. Commit `4797247`.
- **The linear barcode's own size** ([ADR 0010, section 7.7](../adr/0010-label-studio.md)): with an EAN/UPC beside the
  2D symbol, the label panel offers *Size of the linear barcode* — *As the 2D symbol* (the default: the same
  percentage, or the nearest the environment's EAN/UPC range allows) or a size of its own; each symbol keeps to its own
  range, so in general distribution (table 2) or healthcare and general distribution (table 8) the 2D symbol can now go
  to 200 % beside an EAN-13 at 100 %. The portal and the tenant API take `linearsize` (refused outside the range with
  `label.linearSizeOutOfRange`); without it a label is drawn as before. The zip's README gives the EAN/UPC's percentage
  of its target and its magnification. Commit `83b06a3`.
- **New organisation's button next to *Add GCP***: on a wide screen *Create organisation* no longer stands at the far
  right of the form. Commit `890c383`.
- **Automated requests and requests without a key counted, not listed** ([ADR 0006, section 11](../adr/0006-resolver-request-log.md)):
  on staging 96 % of the request log came from automated clients (command-line tools, scripts, crawlers) and probes
  without a GS1 code, hiding people's scans and filling the space limit. The resolver now counts such requests per
  quarter of an hour (`resolver_log.request_counts`) instead of storing each one; the daily aggregates, the overview,
  the requests per day and the monitoring's 404 spikes count them, so their figures keep their meaning. *Requests*
  lists people's requests with a GS1 code, an invalid one included; the *Include automated requests* box and the
  *Automated* device filter go, and a line says what is counted but not listed. The hourly housekeeping deletes the
  automated events and probes recorded before, once their day is counted (journal `requestlog-folded`). Commit
  `e05420a`.
- **The backlog's item 7.3 dropped** (the review of the Portuguese AI names), by the owner's decision of 21 October.

### The staging tests of 20 October and the owner's notes (session 17)
- **A limit on the space the request log may use** (finding F1; [ADR 0006, section 9](../adr/0006-resolver-request-log.md)):
  server administrators set the most space on disk on *Requests → Retention* (megabytes; empty: no limit). Beyond it,
  the hourly housekeeping deletes the oldest requests down to 95 % of the limit (journal event `requestlog-trimmed`);
  the monitoring's new check *Request log space* is an alert from 80 % of the limit, with a message at each further
  5 % (85, 90, 95, 100) and one when it falls below 80 % again; the overview's *Operation* shows the share. What
  counts is the collection's used pages and its indexes. Commit `2425487`.
- **Testing a failed certificate without a second domain** (finding F2): the operator's guide gives the procedure used
  on staging. Commit `5421bd3`.
- **Upgrading an installation of the official GS1 Resolver CE v3** in place: `scripts/upgrade-from-official.sh` checks
  it, backs up the database, stops the official containers (the volume kept), checks out this branch beside the
  official one, keeps the database's credentials and the data entry token, runs the installer and compares the
  records before and after; `--check` only checks. Commit `0c76bf0`.
- **Turkish** as a twelfth language of the portal, its e-mails, the resolver's pages, the item's page and the home page
  (a draft, as the other languages but Portuguese and English; [ADR 0014, section 7](../adr/0014-interface-languages.md)).
  Commit `984f2ce`.
- **Language menus with the Latin alphabet first**: Deutsch, English, Español, Français, Italiano, Português, Türkçe,
  then العربية, हिन्दी, 中文, 日本語, 한국어 — in the portal, on the home page and on the resolver's pages. Commit `984f2ce`.
- **Every language of a target listed**: the *Language* field of a target opens a list of the 200-odd languages the
  browser names, scrolled, with a count and *type to filter*, in the same order, filtered by what is typed. Commit
  `984f2ce`.
- **A map of where requests come from** on the *Requests* screen ([ADR 0006, section 10](../adr/0006-resolver-request-log.md)):
  a world map of the requests the filters select, each country shaded by its requests, each city a circle; zoom with
  the wheel, a drag or buttons; a click on a country zooms to it and lists its regions and cities. The resolver now
  records the city's position from the GeoIP database, rounded to a tenth of a degree (`ll`); the CSV gains `latitude`
  and `longitude`; the list shows the region beside the city. d3, topojson-client and Natural Earth's countries are
  served by the portal (no map service). New route `GET /portal/api/requests/places`. Commit `a287a64`.
- **The label's scanning environments checked against the GS1 General Specifications, release 26.0**
  ([ADR 0010, section 7.6](../adr/0010-label-studio.md)): one environment per symbol specification table of the
  decision tree — retail point of sale (1), retail and general distribution (3), general distribution only (2),
  retail pharmacy (10), healthcare and general distribution (8), non-retail healthcare (6), other trade items (4),
  logistic units (5), GDTI/GRAI/GIAI/GLN (9), GSRN (11) and direct part marking (7). *Healthcare* now follows table 6
  (Data Matrix up to 0.990 mm, EAN/UPC from 0.170 mm; it had table 11's 0.495 mm); direct part marking also takes the
  QR code. Only a key's environments are offered, its usual one first: **an SSCC, GDTI, GRAI, GIAI, GLN or GSRN label
  asked without `env` follows its own table** (an SSCC's QR code at 0.743 mm), and `env=retail` for them is refused
  (`label.environmentNotForKey`). Commit `6350211`.
- **The project's own logo** (backlog item 7.3): a QR code whose corner branches into links, in GS1 blue, in the
  headers of the portal, the sign-in page, the home page and the resolver's pages, instead of the GS1 logo the official
  project shipped (`gs1-logo.png` stays in the repository, unused). Its files, with a wordmark, are in
  `Documentation/images/logo` (Apache 2.0). Commit `3a17b40`.
- **Layout** (the owner's notes of 20 October): the sign-in page no longer keeps the sidebar's room (it looked pushed
  to the right); the screens use up to 1,536 pixels of a wide monitor instead of 1,216; the list of requests fits a
  1,280-pixel screen with the side menu, without scrolling sideways; *New organisation* puts the name level with the
  first prefix and *Add GCP* beside the prefixes; the side menu says *Organisation management*. Commit `3a17b40`.
- **The installation's privacy notice** ([ADR 0017](../adr/0017-privacy-notice.md)): a *Privacy notice* link in the
  footer of every page (portal, sign-in page, home page, resolver's pages, item's page) opens `/portal/privacy`, for
  anyone, signed in or not. Server administrators write the notice in the portal (*Privacy notice*: plain text with
  headings, lists and links, a preview); each publication is a new numbered version, never changed, the earlier ones
  readable from the page. Until one is published the page shows a default notice in the reader's language: what is
  recorded, the days requests are kept, and that the installation is the sole responsibility of whoever operates it,
  neither GS1 nor the software's contributors answering for it, the software provided "as is". New collection
  `privacy_notice`; routes `GET /portal/privacy`, `GET` and `PUT /portal/api/privacy`. Commit `37b14e8`.
- **Forwarding to other resolvers** ([ADR 0018](../adr/0018-forwarding.md)), set by server administrators on the
  portal's new *Forwarding* screen: a **resolver of last resort** (off after installation; `https://id.gs1.org` unless
  another address is set) answers 307 with the request's path and query string for a key this resolver does not know,
  instead of 404; **prefix rules** (3 to 12 digits) send every key of a prefix to a destination — another resolver,
  the path kept, or a fixed address — before this resolver's own records, the longest prefix first. Both switch on and
  off in the portal and reach the resolver within 30 seconds. The request log records the outcomes *forwarded* and
  *fallback*; the overview counts both and gives server administrators a *Forwarding* group (the last resort, its
  requests and codes, the rules and the requests of each), in the exports too. The side menu's long names wrap.
  Commit `8673873`.
- **The installation's appearance** ([ADR 0019](../adr/0019-appearance.md)), set by server administrators on the
  portal's new *Appearance* screen: a **title** in place of *GS1 Resolver Community Edition* (in the headers and the
  browsers' tab titles), a **logo** (PNG, JPEG or WebP, up to 200 KB) and three **colours** — main, action and highlight
  — with a live preview; a colour on which white text would be hard to read (below 4.5:1) is refused. The portal (its
  sign-in page and privacy notice too) and the home page show it at once, the resolver's pages and the item's page
  within 30 seconds; **Restore the original** brings back the original title, logo and colours. Each change is in the
  journal (`appearance-save`, `appearance-reset`). The resolver's description file keeps the software's name.
  Commit `fbb44ff`.
- **The appearance's tab icon and the title in the pages themselves** ([ADR 0019, section 6](../adr/0019-appearance.md)):
  an **icon for the browsers' tabs** (favicon), set apart from the logo, with *Use the original icon*, shown on every
  page — the portal, the home page, the resolver's pages (the item's page keeps its brand's logo) and the resolver's
  `/favicon.ico`; the preview shows the browser's tab with the icon and the title. The portal now serves its pages with
  the title, the logo and the icon already in their HTML, so the original no longer shows before the scripts run.
  Commit `d23f518`.
- **Third-party software, data and licences** (`Documentation/third-party.md`): every component, data source and
  service with its licence; what an operator must do (the notices, the DB-IP attribution, GS1's terms for the GCP
  table, trademarks); why nothing restricts commercial use (MongoDB's SSPL included). The README's licence section
  points to it and names DB-IP.
- **The load test written up** (item 7.4, operator's guide): what the rehearsal of 15 October measured and what it did
  not, and the more exhaustive tests recommended before production.
- **The backlog after the owner's decisions of 20 October**: 7.2 later; 7.3 the logo done, the Portuguese AI names left
  open; 7.4 more exhaustive load tests before production; 8.1 the material to send prepared, the owner sends it.

### Owner's additions of 17 October: the project's documentation (backlog item 9.11)
- **An inventory of every feature drawn from the development tests** ([ADR 0016](../adr/0016-documentation-and-feature-inventory.md)):
  `Documentation/test-inventory.md` lists every check of every test program by area (4,061 checks in 61 programs),
  with a section gathering every search and filter; `features.md` cites, for each feature, the checks that prove it;
  `dev-tests/docs/test_docs.py` keeps both, the developer guide's counts, the index and the links in step. The pytest
  layer keeps each program's `PASS` lines with `DEV_TESTS_INVENTORY`. Commit `6b8737e`.
- **The documents by reader**: `Documentation/README.md` as the index (people who register records, organisations'
  administrators, operators, integrators, developers), the tenant API reference (`api-reference.md`, generated from
  `portal/openapi.json` by `portal/tools/gen_api_reference.py`), the user guide's tables of every search and filter and
  of every administration task, the operator's guide with a table of contents and its missing Data Matrix and EPC
  sections. Commit `6b8737e`.
- Checks added where a feature had none: the order of data attributes, an import that never deletes, a CSV cell above
  128 KB. Commit `6b8737e`.

### Owner's additions of 17 October: an EPC for every key that has one (backlog item 9.10)
- **The label studio's RFID and NFC block for every key the EPC Tag Data Standard encodes** — SSCC, GLN (with or
  without its extension), GRAI, GIAI, GSRN, GSRNP, GDTI, GCN, CPID and ITIP besides the GTIN — as soon as the record
  holds what the EPC needs ([ADR 0010, section 8](../adr/0010-label-studio.md)): the EPC in hexadecimal, its tag URI and
  the links for NFC; the 96-bit scheme for numeric values, the longer one otherwise; filter 0 by default for keys that
  are not trade items. The encoder follows the EPC Tag Data Translation artefacts the resolver decodes with
  (`portal/epc_schemes.json`, generated by `portal/tools/gen_epc_schemes.py`). Commit `6c7c755`.
- **Resolver fix**: an EPC of an SGLN, GRAI, GDTI or SGCN with a 12-digit company prefix was decoded into a key one
  digit too long (the empty reference written as "0"); it now gives the right key. Commit `6c7c755`.

### Owner's additions of 17 October: the GS1 Company Prefix's length from GS1's table (backlog item 9.9)
- **GS1's GCP length table uploaded in the portal** ([ADR 0015](../adr/0015-gcp-length-table.md)): server
  administrators upload `GCPPrefixFormatList.xml` on *Organisations* (and each later version); the page compresses it,
  the portal checks it (root, date, every entry; a refusal names the problem) and swaps it in at once; an older list is
  asked about first. The table is GS1's and restricted, so it is not in the repository and is never downloaded
  automatically; `python gcp.py load` in the portal's container loads it too. New collection `gcp_table`.
  Commit `5dd6bfe`.
- **Uses**: the EPC's partition (the person's choice, then the table, then the organisation's prefixes), the GS1 Company
  Prefix shown under the key in the editor, and a warning beside an organisation's prefix that disagrees with GS1's
  list (on its page and on the organisations' list). A range the list marks as not a GS1 Company Prefix is said so, and
  has no EPC unless a length is chosen. Commit `5dd6bfe`.

### Owner's additions of 17 October: export limits in the portal (backlog item 9.8)
- **Export limits are set in the portal** instead of `.env`
  ([ADR 0012, section 8](../adr/0012-single-sign-on.md#8-amendment-of-17-october-2026--export-limits-set-in-the-portal-item-98)):
  server administrators set the most rows one export may hold in every organisation (*Organisations*, empty by
  default: no limit), and each organisation's administrators set limits for readers, editors and API keys on the
  organisation's page (new *Exports* tab), never above that maximum. An organisation's administrators are now capped
  by the maximum; server administrators have no limit. Changes are journalled (`export-limits`, `export-maximum`).
  Commit `f0c1d4f`.
- **The tenant API's record listing** reaches at most the organisation's limit for API keys (the first that many
  records, `exportLimit` in the answer; `total` still counts all) and is refused when that limit is 0. Commit `f0c1d4f`.
- **`PORTAL_EXPORT_LIMITS` is obsolete**: read once at the first start of this version as the starting limits of the
  operator and of every existing organisation, then ignored with a warning; remove it from `.env` afterwards.
  Commit `f0c1d4f`.
- The *New organisation* form's prefixes label used the label studio's card style by mistake (item 9.2): it is a plain
  label again. Commit `f0c1d4f`.

### Staging feedback of 16 October: interface languages (backlog item 9.7)
- **Nine more languages**: Español, Français, Deutsch, Italiano, 中文（简体）, 日本語, 한국어, हिन्दी and العربية (right to
  left), besides Português (Brasil) and English (UK), in the portal, its e-mails, the resolver's pages, the item's page
  and the home page; each named in itself in the menus; the browser's language picks one, the choice is shared as
  before ([ADR 0014](../adr/0014-interface-languages.md)). The translations were drafted by Claude and are to be
  reviewed by native speakers before production ([translation guide](../translation-glossary.md)). Commit `3d66bdd`.
- The portal loads a language's catalogue only when it is used (`portal/static/locales/<tag>.json`); Arabic pages are
  laid out right to left (the styles now use logical properties); every text in every language is checked by
  `dev-tests/portal/test_i18n.py`, and `CLAUDE.md` asks every delivery to end with its texts in every language.
  Commit `3d66bdd`.

### Staging feedback of 16 October: domains without the terminal (backlog item 9.6)
- **A domain verified in the portal is served within about 5 minutes, certificate included**: the installer schedules
  `scripts/custom-domains.sh apply --quiet` every 5 minutes as root when it set up Let's Encrypt
  (`/etc/cron.d/resolver-domains`); the portal itself still never touches the host
  ([ADR 0009, section 7](../adr/0009-tenant-domains.md#7-amendment-of-17-october-2026--domains-without-the-terminal-item-96)).
  Commit `0bfe208`.
- **The domain's card shows the certificate's state**: *pending*, *served over HTTPS* until a date, or *failed* with the
  reason and the next attempt; the script reports each domain into the portal's database (`domain_hosts`) and each run
  (`domains.hostRun`), which server administrators see above the list, with a warning when it has not run for 15
  minutes. After a failed certificate the next attempt waits longer each time (5 minutes doubling up to 6 hours), below
  Let's Encrypt's limits; a run holds a lock. Commit `0bfe208`.

### Staging feedback of 16 October: the request log's browser, location and retention (backlog item 9.5)
- **The browser and the approximate location of each scan** — country, region and city — are worked out when the
  request arrives and kept; the visitor's address is used for the lookup and forgotten, never stored
  ([ADR 0006, section 8](../adr/0006-resolver-request-log.md#8-amendment-of-17-october-2026--browser-approximate-location-retention-set-in-the-portal-item-95)).
  The *Requests* screen shows them, filters by browser and country, and opens a city in Google Maps; the overview and its
  exports count browsers, countries and cities. The location comes from DB-IP's free *IP to City Lite* database
  (Creative Commons Attribution 4.0, credited on the screen), downloaded monthly by the new `scripts/geoip-update.sh`,
  which the installer schedules and runs once; `GEOIP_URL` takes another source of the same format. New settings
  `RESOLVER_LOG_ADDRESS_HEADER`, `RESOLVER_GEOIP_DB`, `GEOIP_URL`; the resolver mounts the repository's `geoip/` folder
  read only; a new dependency of the resolver's image, `maxminddb`. Commit `b768463`.
- **How long requests are kept is set in the portal** (*Requests → Retention*): the installation's days by server
  administrators, each organisation's the same or fewer by its administrators; the space the log uses is shown.
  `RESOLVER_LOG_DAYS` becomes the default until then (and still switches the log off). A shortened period is applied
  within the hour by the worker, for which the portal's database user may now delete events of the log (a new role,
  `requestLogPrune`, made by `portal-db-init`). Commit `b768463`.

### Staging feedback of 16 October: every link type and language (backlog item 9.4)
- **Every link type of the GS1 Web Vocabulary** in the editor (57 in version 1.16, against 29 before), each named and
  explained in both languages, in groups ordered by the key type (places first for a GLN, business to business for an
  SSCC, the organisation for a GSRN…); the menu follows a change of key type. `portal/gs1_link_types.json` is written by
  `portal/tools/gen_link_types.py` from the vocabulary and the development tests check it. Commit `1e40f8c`.
- **Every language for a target**: a searched list of every ISO 639-1 language and the usual regional tags, named in the
  user's language; several separated by commas; a malformed one is pointed out before saving. Commit `1e40f8c`.

### Staging feedback of 16 October: labels (backlog item 9.3)
- **GS1 DataMatrix** (the record's element string with FNC1) and **Data Matrix with the GS1 Digital Link URI** on the
  label, besides the QR code, in every format and the zip; made with libzint (`zint-bindings`, a new dependency of the
  portal's image) ([ADR 0010, section 7](../adr/0010-label-studio.md#7-amendment-of-17-october-2026--data-matrix-hri-as-text-sizes-by-scanning-environment-item-93)). Commit `7f9892e`.
- **Scanning environment** on the label (retail point of sale, healthcare, direct part marking): the module size range
  of the GS1 General Specifications, the symbols each takes, the sizes within the range. Commit `7f9892e`.
- **The SVG's human readable text as text**, an option (outlines remain the default). Commit `7f9892e`.
- The tenant API's label takes `symbol`, `env` and `hritext`. Commit `7f9892e`.

### Staging feedback of 16 October: administration and navigation (backlog item 9.2)
- **Architecture decision record** [ADR 0013](../adr/0013-administration-and-navigation.md).
- **A left sidebar** on wide screens with every screen of the user menu, foldable to its icons; the current screen
  marked; every screen fits a phone's width. Commit `a3b3cea`.
- **An organisation's page**: its prefixes, users, domains, item page brands, single sign-on, API keys and alerts in
  one place (*Organisation* in the menu; *Open* on the organisations' list). Commit `a3b3cea`.
- **Prefixes one per row** with *Add GCP* and a remove button, checked as typed; **users' prefixes picked** from their
  organisation's own. Commit `a3b3cea`.
- **The portal's own confirmation dialog** instead of the browser's. Commit `a3b3cea`.
- **The overview by organisation** for server administrators; *Operation* for them only, its lines that matter to
  everyone under *Record quality*. Commit `a3b3cea`.
- **Alert history**: each alert raised and ended is kept (collection `alert_history`, 400 days) and listed on a new
  *Alerts* screen with filters. Commit `a3b3cea`.

### Staging feedback of 16 October: the item's page per record (backlog item 9.1)
- **Each record chooses its default target** — its item's page, or its own first target: the product can open its page
  while a batch or serial number goes to its own target. A scan of the GTIN alone, or of a batch without a record,
  follows the product's record. A key whose records use the page has **explicit default links**: its default link type
  is `gs1:defaultLink` and every record has its own (its page, or copies of its default targets), written and hidden by
  the portal; taking the page turns the key's other records, each keeping its target (checked with `POST
  /api/validate` first). Keys without the page are unchanged; stored records need no conversion
  ([ADR 0011, amendment](../adr/0011-item-page.md#8-amendment-of-17-october-2026--the-items-page-per-record-item-91)).
  Commit `cb67cf5`.
- **The editor shows how the key's other records use the page**, above the targets; a new batch starts with the
  product's choice. Commit `cb67cf5`.
- **Fixed (B1): the option was lost when a record was reopened**, and saving it then failed: the data entry API left
  links of type `gs1:defaultLink` out of what it returns. It now returns them (a change to the official data entry
  API), which also lets a link be removed from such a record. A new test compares the portal's stand-in with the real
  API. Commit `cb67cf5`.
- **Fixed (B2): a brand stayed with its old owner** when its prefix moved to an organisation; brands now belong to
  whoever holds their prefix, and an organisation's domains are the default only for prefixes it still holds.
  Commit `cb67cf5`.
- **The item's page shows each link type once**, in the visitor's best language, the language marked when it is not
  the page's; the other translations under *Other languages*. **The brand's logo is the page's favicon.** Commit `cb67cf5`.

### The resolver's syntax check in its own process (load test of item 7.4)
- **The resolver checks each request path with the GS1 Barcode Syntax Engine in its own process**
  (`web_server/src/gs1_syntax.py`), the engine's C library at the compose file's release built into its image; the
  official code started a Node.js process per request, which made the resolver CPU-bound at about 26 resolutions a
  second on staging. The answers are the same; Node.js is kept as the fallback when the library is missing.
  Commit `653ffc6`.

### The backlog's "later" list
- **Exports follow the filters**: with filters on, the record list's exports hold only the records it shows; the
  filters and the search text are kept in the address (`#records?key=01&qualifier=10…`). Commit `3df0c50`.
- **Data entry API checks values** with the GS1 Barcode Syntax Engine of its image (check digits, lengths, character
  sets, associations), templates such as `{lotnumber}` left out; conformance review F11 fixed. Commit `a1131bb`.
- **The record search reads scanners and RFID readers**: raw scan data with a symbology identifier (`]d2`, `]Q3`,
  `]C1`…), element strings without brackets, EPCs in hexadecimal or `eh…`/`ex…`. Commit `576b48a`.
- **Serial numbers registered with their batch or variant** (before rule 2 of §2.5.9) fixed from the record list.
  Commit `8dbc85d`.
- **`POST /api/validate`** in the data entry API, and the portal asking it before rewriting a key's document, so that
  a deletion never removes what could not be written back. Commit `8dbc85d`.
- **RFID and NFC on the label**: the EPC of a serial number (SGTIN-96 or SGTIN-198) and its compressed link for NFC
  tags. Commit `e1b6917`.
- Development tests: failed checks become annotations of the GitHub job (`bd6e0d9`); `test_exports.py` empties the
  shared request log on a real MongoDB (`45fe9d7`); `test_store_mongodb.py` compares the portal user's roles as a set
  (`0855a82`).

### Single sign-on per organisation and per-role limits on exports (backlog item 7.1)
- **Architecture decision record** [ADR 0012](../adr/0012-single-sign-on.md).
- **Organisation sign-in** (user menu, administrators): each organisation's OpenID Connect provider — issuer, client
  ID, a write-only secret, e-mail domains — tested from the screen; a server administrator sees every one and sets the
  operator's. Collection `sso`; journal `sso-save`, `sso-remove`. Commit `732b5c0`.
- **Sign in with your organisation's account** on the sign-in page: the e-mail's domain chooses the provider; the code
  flow with PKCE, state and nonce; the ID token verified with the provider's keys; the account with that e-mail in that
  organisation signed in, nobody created; refusals explained on the sign-in page and journalled. Commit `732b5c0`.
- **Password sign-in off** per organisation (never for server administrators); password recovery then sends nothing
  to those users. Commit `732b5c0`.
- **`PORTAL_EXPORT_LIMITS`**: the most rows one export of a role may hold (records, requests), 0 for none; the page
  hides the export buttons of a role that may not export. Commit `732b5c0`.
- The audit trail names every journal action (the domains', the overview export and the item page's brands showed
  their codes). Commit `732b5c0`.
- New dependency `pyjwt[crypto]`. Commit `732b5c0`.

### Default link titles in the link's language (backlog item 7.3, conformance review F21)
- A link saved without a title gets its type's title in Portuguese when the link is in Portuguese, in English
  otherwise (was: English always); the editor shows a title the portal gave as empty, so that it follows a change of
  language. Commit `266dcf3`.

### Load test script (backlog item 7.4)
- `dev-tests/load/load_test.py`: scans at a steady rate with a mix of phones' scans, apps' linksets and item pages;
  answers, errors and response times with pass/fail thresholds; the procedure of a scale-out rehearsal in the
  extensions documentation. Commit `37c5664`.

### Production readiness (backlog item 7.2)
- **Off-server copy** of each daily backup to `BACKUP_COPY_TO` (rsync); a failed copy fails the run and is recorded for
  the monitoring. Commit `449edef`.
- **`scripts/restore-rehearsal.sh`**: restores an archive into a throw-away container of the database's image and
  compares the counts with the live database. Commit `449edef`.
- **`scripts/rotate-secrets.sh`**: new values for the API token, the portal's session key, the portal's database
  password and MongoDB's root password (changed in the database first), never printed. Commit `449edef`.
- **Installer**: the final checks also request a scan through the proxy and the portal over the public address.
  Commit `449edef`.
- A production checklist in the extensions documentation. Commit `449edef`.

### The item's page and Verified by GS1 (backlog items 6.1 and 6.2)
- **Architecture decision record** [ADR 0011](../adr/0011-item-page.md).
- **The item's page** (resolver; deliberate change to the official linkset page for browsers): the item's description
  as title, the brand of the record's prefix, a large button per link with an icon for its type, the visitor's language
  first, the levels, JSON-LD as before; no web fonts or other external content on it. Commit `3d59bc2`.
- **Default target: the item's page** in the editor, `landingPage` in the tenant API and the portal API, a row of type
  `gs1:defaultLink` in spreadsheets: a `gs1:defaultLink` to `?linkType=linkset&view=page`, redirected to like any
  default; shared by the records of a key like the default type; the key's own record gets its own page. Commit `3d59bc2`.
- **Clicks** through `/_click` (the link found again in the record: no open redirect) and **page views** in the request
  log (form `landing`, outcomes `page` and `click`; an automated client's logged as plain answers); the overview counts
  them apart from scans (`pageViews`, `clicks`, also in `/v1/stats`); the Requests screen filters them. Commit `3d59bc2`.
- **Item page** screen (administrators): brands per GS1 Company Prefix with an uploaded logo (PNG, JPEG, WebP up to
  200 KB; SVG refused) and two colours; the operator's and the installation's default (`*`) for server administrators;
  collection `branding`, read by the resolver every minute; logos served at `/_brand/<prefix>`; journal
  `branding-save`, `branding-remove`. Commit `3d59bc2`.
- **Verified by GS1** on the page for GTINs and GLNs when `RESOLVER_VERIFIED_BY_GS1_URL` is set (empty by default) and
  the brand has not switched it off; never in the linkset. Commit `3d59bc2`.
- The check of every record's links leaves the items' pages out. Commit `3d59bc2`.

### The label studio (backlog items 5.2, 5.3 and 5.4)
- **Architecture decision record** [ADR 0010](../adr/0010-label-studio.md).
- **Size** of the label: 80, 90, 100, 120, 150 or 200 % of the target X-dimension (QR code 0.396 to 0.990 mm), the
  human readable text staying 2.2 mm. Commit `d60421f`.
- **PDF** download: one vector page the size of the label, no font embedded, the URI as its title. Commit `d60421f`.
- **EAN-13, UPC-A, EAN-8 or UPC-E beside the QR code** for GTINs of consumer units (the transition to 2D), at 0.330 mm
  times the same size, with quiet zones, bar heights, guard bars and digits as the General Specifications place them;
  header `X-Linear-Symbol`. Commit `d60421f`.
- **Download all (ZIP)**: SVG, PNG and PDF with a `README.txt` of the sizes. Commit `d60421f`.
- The default label (100 %, no linear symbol) is exactly as before. Commit `d60421f`.

### The organisation's own domain in the QR code (backlog item 5.1)
- **Architecture decision record** [ADR 0009](../adr/0009-tenant-domains.md).
- **Domains** (user menu, administrators): an organisation's own domains, with an optional path stem, proved by a DNS
  TXT record `_gs1resolver.<domain>`, kept verified, looked at again daily; default per GS1 Company Prefix; *Test*
  through the domain; at most 10 per organisation; journal `domain-create`, `domain-verify`, `domain-update`,
  `domain-remove`. Commit `0a6e42a`.
- **Labels**: *Domain in the QR code* (default of the prefix, the installation's, a verified domain); the preview, the
  record's `digitalLink`, the tenant API's records and labels (`domain=`) follow it. Commit `0a6e42a`.
- **Resolver** (deliberate change to the official component, only for registered domains): a middleware recognises a
  verified direct domain from `X-Forwarded-Host` (which the proxy now passes), removes its stem, answers only for its
  organisation's prefixes (404 for others) and names it as `resolverRoot`; every other host is served as before.
  Commit `0a6e42a`.
- **`scripts/custom-domains.sh`** `list` / `apply`: nginx sites and Let's Encrypt certificates for verified direct
  domains on the host. Commit `0a6e42a`.
- The portal's requirements name `dnspython` (already installed with `pymongo`). Commit `0a6e42a`.

### Monitoring and alerts by e-mail (backlog item 4.3)
- **Architecture decision record** [ADR 0008](../adr/0008-monitoring-and-alerts.md) (committed with the docs of
  item 4.2, `b06ff53`, before its code).
- **Monitoring by the job worker** every `PORTAL_MONITOR_MINUTES` (5), one replica at a time: the resolver through the
  proxy (`PORTAL_MONITOR_URL`, an optional `PORTAL_MONITOR_PROBE`; an alert after two failed rounds), the daily
  backup's record (failed, or no good run for `PORTAL_MONITOR_BACKUP_HOURS`, 26), the certificate of `FQDN`
  (`PORTAL_MONITOR_TLS_HOST`; expiring within `PORTAL_MONITOR_CERT_DAYS`, 21, or invalid), and spikes of "code not
  registered" per scope (`PORTAL_ALERT_404_MIN`, 20, and `PORTAL_ALERT_404_FACTOR`, 3, times the usual hour). States in
  the collection `alerts`. Commit `57a5420`.
- **Alerts by e-mail** in the new category *alerts* (optional, on by default; Options → E-mail for administrators):
  seven messages in both languages — resolver down and up, backup failed and good again, certificate expiring and
  valid again, spike of 404 with the codes scanned most; a reminder every 24 hours while an alert lasts. Server
  administrators receive the installation's, an organisation's administrators its spikes. Commit `57a5420`.
- **The overview** lists the active alerts of the scope and, for server administrators, the state of each check.
  Commit `57a5420`.
- **The daily backup records its result** in the portal's database (`backup.last`, with `mongosh` inside the database
  container); a record that cannot be written is a warning in its log, never a failed backup. Commit `57a5420`.
- **Fix**: e-mail preferences kept only the categories switched on, so a category on by default could not be switched
  off; both values are kept now. Commit `57a5420`.

### Overview after sign-in (backlog item 4.2)
- **Architecture decision record** [ADR 0007](../adr/0007-overview-indicators.md): a new view opened after sign-in,
  five groups of indicators per scope for 7, 30 or 90 days against the period before, computed on request, exports,
  `/v1/stats`.
- **The overview** (`#overview`, *Visão geral*): usage (scans by people, automated requests apart, per day, the most
  scanned codes, shares by device, form, language and link type), resolution quality (requests answered, **scanned
  codes nobody registered** with *Register* opening the editor, codes without the link asked, invalid requests,
  errors, average time; the slowest day's 95th percentile for the whole installation), record quality (records and
  keys by type, no key-level record, serial with batch or variant, no description, keys nobody scanned, link
  problems), operation and, for administrators, governance (record changes by kind and user, sign-ins and refusals,
  exports, users by role, API keys active and expiring, the tenant API's calls). **Sign-in now opens the overview**;
  the editor keeps the portal's address and gains *Link editor* in the menu. Commit `16ceb9f`.
- **Exports** of the overview to Excel (a sheet of indicators with the previous period, sheets per day, codes and
  users) and CSV, journalled as `overview-export`. Commit `16ceb9f`.
- **Tenant API**: `GET /portal/api/v1/stats?days=` (usage, quality, records of the key's reach) with the new scope
  `stats:read` (*Read statistics*). Existing keys are unchanged. Commit `16ceb9f`.

### Development in Claude Code cloud sessions
- `CLAUDE.md`: the repository's conventions (language, commits, documents kept in step, tests) for Claude Code.
- `.claude/hooks/session-start.sh`, registered in `.claude/settings.json`: a cloud session installs the development
  tests' pieces at the versions pinned in `.github/actions/dev-tests-setup/action.yml` into `~/.cache/dev-tests` and
  exports the variables the programs read. The portal's GS1 Barcode Syntax Engine is built from a git clone of the
  release, because the session's proxy refuses the release tarball; nginx 1.30 is built from source. Commits are
  now pushed from the session itself, without bundles. **The software is unchanged.** Commit `b9bd4ed`.

### Documentation in English only
- The Brazilian Portuguese documentation is removed: `Documentation/pt-BR/` (overview, user guide, features, history,
  developer guide, conformance review, ADRs 0001–0006) and the Portuguese screenshots
  (`Documentation/images/guide/pt-BR/`). Readers of other languages can use their browser's translation. The links to
  them are gone from the README, the documentation index, the English documents and the ADRs;
  `dev-tests/docs/screenshots.py` makes the English images only. **The software is unchanged**: the portal, the
  resolver's pages, the home page and the e-mail messages stay in Brazilian Portuguese and British English.

### Backlog
- Item 4.4, a weekly summary by e-mail per organisation, removed from the open backlog in the README (both
  languages) at the owner's request, 14 October. No other item depended on it.

### Log of resolver requests (backlog item 4.1)
- **Architecture decision record** [ADR 0006](../adr/0006-resolver-request-log.md) (English and Portuguese): the
  resolver records each resolution request itself, asynchronously and without personal data; raw events with an
  expiry in a database of their own, daily aggregates per key by the worker, ownership derived at query time.
  Commit `e519771`.
- **The resolver's log** (step 2): each request for a GS1 Digital Link URI, a compressed one, an EPC binary string or
  `?compress` becomes one event in `resolver_log.requests` — key and company part, qualifiers (only the AI of a serial
  number or TPX), the AIs of data attributes (never their values), link type asked, outcome (`unknown` code and
  `noLink` told apart) with the level that answered, target host, time taken, language, device class, referrer host,
  optional country. Never the client's address, the User-Agent or the full referrer. A queue and a writer thread per
  process: a scan never waits for the database; lost events are counted. **Deliberate change to the official
  resolver**: two hooks and private keys in `web_logic`'s results, removed before answering, so answers are unchanged.
  `RESOLVER_LOG_DAYS` (90; 0 switches it off), `RESOLVER_LOG_COUNTRY_HEADER`. Commit `d633fcb`.
- **The log in the portal**: the portal's database user may read `resolver_log` (never write it); `/portal/api/requests`,
  `requests.csv` (journalled as `requests-export`), `requests/daily`; each user sees the requests of the records in his
  reach, a server administrator the whole installation. The worker counts each day per key into `request_daily`
  (`PORTAL_TIME_ZONE`, which the installer writes from the server; `PORTAL_STATS_DAYS`, 800). The tenant API's calls
  are recorded in `api_requests` (key, organisation, route template, status, time) and listed for administrators
  (`/portal/api/requests/api`). The portal's image gains `tzdata`. Commit `d633fcb`.
- **Fix: the daily backup** (found on staging, 14 October): `d633fcb` left `resolver_log` out with `--nsExclude`, which
  `mongodump` does not have, so the backup failed without a message of its own and left a partial file. The backup
  now keeps every database, the log included; a failed dump says `ERROR`, removes the partial file and exits with
  status 1; `test_deploy.py` checks the dump's options and runs the script with a stand-in `docker` (62). Commit
  `c1b3f78`.
- **Requests screen** (step 3, every user): the last 30 days as bars, the latest requests with filters, pages and a CSV
  export, the tenant API's calls for administrators; user guides (new section 16) in both languages. Commit `7b8967a`.
- **Tests**: `test_request_log.py` (73 checks), `test_requestlog.py` (74), `test_requests_e2e.py` (28); 26 mutations,
  all caught; the installer test checks the time zone (87), the deployment test the backup (62); `test_store_mongodb.py` checks the read-only role on the
  log. Commits `d633fcb`, `7b8967a`.

### Tenant API and API keys (backlog item 3.2)
- **Architecture decision record** [ADR 0005](../adr/0005-tenant-api.md) (English and Portuguese): a versioned API
  of the portal for organisations' own systems, keys owned by organisations and created by their administrators,
  a request limit per key, an OpenAPI description. Commit `326566d`.
- **The tenant API** (step 2), `/portal/api/v1`: who am I, records listed in pages, read, created or replaced
  (`PUT`), deleted; labels in SVG or PNG; `GET /portal/api/v1/openapi.json` (OpenAPI 3.1, public). Every call gets
  the scope of its key (organisation, role from the scopes, prefixes) and goes through the same functions as the
  portal's endpoints, so every rule applies; changes are journalled with the user `api:<key id>`. No CORS: the
  portal's Origin check refuses browser requests from other sites. Commit `bb0b496`.
- **API keys**: `rk_<id>.<secret>`, shown once, only the secret's SHA-256 stored (`api_keys` collection); scopes
  `records:read`, `records:write`, `labels:read`; optional prefixes inside the organisation's; a required validity
  (90 days by default, `PORTAL_API_KEY_MAX_DAYS` at most); 20 active keys per organisation; revocation;
  `api-key-create` / `api-key-revoke` in the organisation's trail. A server administrator's keys reach the
  operator's records only. Commits `bb0b496`, `c469f29`.
- **Request limit**: `PORTAL_API_RATE_PER_MINUTE` (120) per key and minute, counted in MongoDB for every replica
  (`api_rate`, TTL); 429 with `Retry-After`. The first request of a minute records the key's last use. Commit `bb0b496`.
- **E-mail**: the creator of a key is told when it is created and a week before it expires; the worker runs an
  hourly housekeeping (`app.HOUSEKEEPING`, `Worker.housekeep()`) for the second. Commit `bb0b496`.
- **API keys screen** (step 3, administrators): create (name, scopes, validity, prefixes), the key and an example
  shown once and removed from the page when the screen is left, the list with last use and state, revoke; user
  guides in both languages. **Fix:** choosing an item of the user menu with the mouse now closes the menu; it used to
  stay open while the pointer was over it, covering the chosen page (found when the menu grew by one item).
  Commit `c469f29`.
- **Tests**: `test_api.py` (92 checks, 16 protections mutation-checked, the OpenAPI document against the routes
  and the answers, no message key written twice in a language) and `test_api_e2e.py` (21). Commits `bb0b496`, `c469f29`.
- **Authorship**: on the owner's decision of 14 October, the commits of items 2.4, 2.5 and 3.1 (not yet pushed)
  were rewritten with Claude as author and the owner as co-author; their hashes changed and every document
  citing them was updated in the same rewrite.

### E-mail (backlog item 3.1)
- **Architecture decision record** [ADR 0004](../adr/0004-e-mail.md) (English and Portuguese): outgoing mail through
  an authenticated SMTP relay, messages as jobs of the worker, single-use links for invitations and password
  recovery, a notification framework with per-user preferences. Commit `a0ccc6a`.
- **Outgoing e-mail** (step 2), off unless `PORTAL_MAIL_HOST` is set: `portal/mail.py` sends through the relay with
  STARTTLS on 587 (default) or TLS on 465, the certificate always verified and no credential ever sent without
  encryption; `python mail.py test <address>` checks the settings. Settings `PORTAL_MAIL_*`, `PORTAL_INVITE_HOURS`,
  `PORTAL_RESET_MINUTES` in `.env.example`; the installer asks for the relay (optional). Commit `03c924b`.
- **Invitations**: a user created with an address gets a link (72 hours) to choose a password instead of a
  temporary one shown to the administrator; a reset by an administrator sends a link (60 minutes) and the old
  password stops working at once. Without an address, or with e-mail off, temporary passwords as before.
  Commits `03c924b`, `fbe86f0`.
- **Password recovery** on the sign-in page (*Forgotten your password?*): by user name or address, the same answer
  and timing for every entry, limits per entry and per browser address. Links carry a random token in the
  fragment of the address (never in a server log), stored only as a hash, valid once; choosing a password through
  one ends every session and link of the account. Commits `03c924b`, `fbe86f0`.
- **Notifications** in the user's language: security notices always (password changed, e-mail address changed —
  to the old and the new address —, account locked); finished imports and full link checks when the user asks
  (Options → E-mail). Messages are jobs of the worker (`type: "mail"`), retried after 1, 5, 15, 60 and 120 minutes,
  `mail-failed` in the audit trail without the address; the text leaves the job once sent. Jobs gain `notBefore`;
  a `tokens` collection; users gain `invited`, `language`, `languageChosen`, `notify`; journal actions
  `password-recovery`, `password-reset`, `invite-accepted`, `preferences`, `mail-failed`; `"mail"` in
  `/portal/healthz`. Commit `03c924b`.
- **Mailpit for trying it** (`docker compose --profile mail-test up -d mailpit`): a test relay that keeps every
  message, on `127.0.0.1:8025` only; never started by default. Commit `03c924b`.
- **Fix: the installer wrote some settings twice in `.env`** on a re-run (`FQDN`, `RESOLVER_CONTACT_REGION`,
  `PORTAL_ADMIN_USERNAME`, `TLS_MODE`, `DATA_ENTRY_SERVICE_REPLICAS`: the names at the end of a line of its list
  of managed keys), the old value last, so a value changed through the installer did not take effect. Found while
  writing the relay's test. Commit `f3d127d`.
- **Tests**: `test_mail.py` (138 checks, against an SMTP relay of the tests' own, `fake_smtp.py`; 16 protections
  mutation-checked) and `test_mail_e2e.py` (37, the screens in Chromium); the installer test covers the relay and
  duplicate keys (84). Commits `f3d127d`, `03c924b`, `fbe86f0`.

### One source for the GS1 rules (backlog item 2.5)
- **Architecture decision record** [ADR 0003](../adr/0003-gs1-rules-from-the-dictionary.md) (English and
  Portuguese): the portal's GS1 rules generated from the GS1 Barcode Syntax Dictionary of one pinned engine
  release; that release used by every service; every engine message translated; a weekly job proposing updates.
  Commit `8d50280`.
- **One GS1 Barcode Syntax Engine release** (step 2), written once in `docker-compose.yml`
  (`x-gs1-syntax-engine`, `1.4.1`) and passed to the five services that check GS1 data as the build argument
  `GS1_SYNTAX_ENGINE_RELEASE`. **Deliberate change to the official images**: `web_server/Dockerfile` and
  `data_entry_server/Dockerfile` installed whatever `gs1encoder` release was newest at build time; they now install
  the pinned one and refuse to build without it (build them through Docker Compose). The portal's build script
  and the CI set-up action read the same value. Commit `8e3d9c7`.
- **Rules from the dictionary** (step 3): `portal/gs1_dictionary.json`, generated from the pinned release's
  dictionary (`portal/tools/gen_dictionary.py`, `portal/gs1dict.py`); `gs1.py` builds the keys, qualifiers, their
  order, lengths and formats from it, with the portal's few deliberate exceptions (ITIP without (22), the
  character sets of values in a URI); a format the portal cannot check stops the build. The browser receives the
  same rules (`rules` in `/config`) instead of repeating them; a Pay-to GLN (415) now has a live check. The
  portal image copies every `*.json` of `portal/`. Same records accepted as before. Commit `6f6ce19`.
- **Weekly update check** `.github/workflows/engine-update.yml` (Mondays, and on demand): when a newer engine
  release exists it builds it in the runner's copy, regenerates the dictionary and the message table, runs the
  portal's tests and opens one issue per release with the differences, the messages that need a translation and
  the test results; it never pushes. Permissions `contents: read`, `issues: write`. Commits `6f6ce19`, `e7c5a6d`.
- **The engine's messages in the user's language** (step 4): the 94 messages and 117 linters' messages of 1.4.1
  are translated (`engine.*` in `i18n.js`; the English text is the engine's own), recognised from a table
  generated from the engine's sources (`portal/engine_messages.json`, `portal/tools/gen_engine_messages.py`,
  `portal/engine_messages.py`); `attr.invalid` keeps its English `detail` and adds `message`. The build script
  also copies the engine's message sources. AIs (7041) and (8040)–(8043) named in Portuguese. Commit `e7c5a6d`.
- **Tests**: `test_dictionary.py` (30 checks) and `test_engine_messages.py` (26), both mutation-checked;
  `test_deploy.py` checks the one release everywhere (59); `test_keys.py` checks the engine it compares with
  (138); the portal in Chromium reads an engine message in Portuguese (211 checks, 166 without the engine).
  Commits `8e3d9c7`, `6f6ce19`, `e7c5a6d`.

### Tenants (backlog item 2.4)
- **Fix: `tenants.py` in the portal image.** `portal/Dockerfile` copied the portal's modules by name and left
  out `tenants.py`, so the portal of `1590b7e` would not have started in a container. The image now copies every
  module at the top of `portal/`, and `test_deploy.py` starts the portal from the files the image would hold.
  Found before the update reached staging. Commit `7c10048`.
- **Architecture decision record** [ADR 0002](../adr/0002-tenants.md) (English and Portuguese): organisations
  (tenants) that own GS1 Company Prefixes; the operator owns whatever no tenant holds; the operator's
  administrators are the server administrators; read-only support access with a reason; an audit trail per
  tenant; an e-mail address per user. Documentation only (step 1 of 3). Commit `4bb39cd`.
- **Tenants on the server** (step 2 of 3): a `tenants` collection; a record belongs to the tenant whose prefix
  starts its key, worked out on every request (nothing changes in the resolver's database); overlapping
  prefixes between tenants, redundant prefixes within one and changes that would strand a user refused.
  **Every call is limited to the scope of the request** (the user's tenant, an open support access, or the
  operator), including the import worker before each record. **An installation without tenants behaves as
  before**: existing users become the operator's, nothing is migrated. Commit `1590b7e`.
- **Users per tenant**: a user belongs to one tenant (fixed at creation) or to the operator; a tenant
  administrator manages his tenant's users only, inside its prefixes; an operator user cannot be limited to a
  tenant's prefix; only server administrators count for the last-administrator rule. Optional, unique
  **e-mail address** per user (not used before item 3.1, never in the journal). `create_user.py --tenant
  --email`. Commit `1590b7e`.
- **New API** `/portal/api/tenants` (GET, POST, PUT, DELETE) and `/portal/api/support` (POST, DELETE), server
  administrators only; `/config` adds `accountRole`, `serverAdmin`, `tenant`, `support`; `/users` adds `tenant`,
  `tenantName`, `email`. Commit `1590b7e`.
- **Audit trail per tenant**: journal events carry `tenant` and `byOperator`; new actions `tenant-create`,
  `tenant-update`, `tenant-remove`, `support-open`, `support-close`, `login-refused` (a user of a disabled
  tenant). The History panel, the "changed by" columns and the last full link check are kept per scope. The
  audit CSV adds `organisation` and `by_operator` at the end. Commit `1590b7e`.
- **Screens** (step 3 of 3): **Organisations** (server administrators), support access with a banner, the
  organisation column, selector and filter and an e-mail column in **Users**, the organisation in the account
  menu, the organisation column and *operator* tag in the **Audit trail**. Commit `675b6ca`.
- **Messages**: `access.prefix` and `access.prefixRow` now say the identifier is outside the user's reach
  (organisation or prefixes); `users.lastAdmin` speaks of server administrators. Commit `675b6ca`.
- **Tests**: `test_tenants.py` (82 checks, every protection mutation-checked; also the translations of both
  languages); the portal in Chromium with organisations and support access (208 checks, 164 without the
  engine). Commits `1590b7e`, `675b6ca`.

### Architecture for scale (backlog item 2.3)
- **Architecture decision record** [ADR 0001](../adr/0001-portal-state-in-mongodb.md) (English and
  Portuguese): the portal's users, record metadata, journal, sign-in failures, jobs and caches move to a
  database of its own in the existing MongoDB, reached with a least-privilege user created by a one-shot
  `portal-db-init` service; imports and link checks run in a `portal-worker` container; the session key in
  `.env`; journal retention by age per category; automatic migration of the files at start-up; replicas in
  step 4. Documentation only (step 1 of 4). Commit `076f19a`.
- **The portal's data in MongoDB** (step 2 of 4): users, record metadata, the journal, sign-in failures, the
  link checker's cache and the last full link check move from the configuration volume and the worker's
  memory to the database `PORTAL_DB_NAME` (default `resolver_portal`) of the installation's MongoDB
  (`portal/store.py`). The public functions of `users.py`, `meta.py` and `journal.py` and every API answer
  are unchanged. Commit `d783f3d`.
- **Portal database user**: the one-shot Compose service `portal-db-init` (`portal/db_init.py`, the portal's
  image) creates the user `PORTAL_DB_USERNAME` with `readWrite` on the portal's database only, or brings its
  password and roles up to date, at every start; `portal-service` starts after it. The portal still gets no
  root `MONGO_URI`. New settings `PORTAL_DB_NAME`, `PORTAL_DB_USERNAME`, `PORTAL_DB_PASSWORD`,
  `PORTAL_DB_HOST`, `PORTAL_DB_URI`. Commit `d783f3d`.
- **Migration**: at the first start the portal imports `users.json`, `records-meta.json` and `journal.jsonl`
  into empty collections, renames them `*.migrated` and logs the counts; an interrupted import finishes at
  the next start without duplicates. Commit `d783f3d`.
- **Sign-in lockout** shared by every replica and kept across restarts (`login_failures`, TTL 15 minutes).
  **Changes of users** run under a lock shared by every process, so the last enabled administrator cannot
  be removed by two administrators at once. Commit `d783f3d`.
- **Journal retention** by age per category, from the end of the event's day: `PORTAL_JOURNAL_SESSION_DAYS`
  (180), `PORTAL_JOURNAL_RECORD_DAYS` (0, for ever), `PORTAL_JOURNAL_ADMIN_DAYS` (0); a changed value is
  applied to older events at the next start. Commit `d783f3d`.
- **Session key**: the installer writes `PORTAL_SECRET_KEY` (and `PORTAL_DB_PASSWORD`) to `.env` and keeps
  them on re-runs; without it the portal logs a warning and uses `secret.key` in the volume, enough for a
  single replica. Commit `d783f3d`.
- **Tests**: the portal programs run on `mongomock` (`PORTAL_DB_URI=mongomock://`) or on a real MongoDB
  when `PORTAL_DB_URI` is set; `test_store.py` (58 checks); `test_store_mongodb.py` (the user's privileges,
  `test_store.py` as that user, the TTL monitor); a sixth CI job, informative at first, with a `mongo:7`
  service container; the installer test checks the new secrets (57 checks). Commit `d783f3d`.
- **Background jobs in a worker** (step 3 of 4): spreadsheet imports and checks of many links are documents
  of a `jobs` collection, run by a new Compose service, `portal-worker` (the portal's image, `python
  worker.py`), instead of threads of the portal: a restart of the portal no longer loses them, and nothing in
  the portal depends on the memory of one process. The web process only creates jobs and reads their state;
  the browser API keeps its calls and answers, with a `failed` state, `stalled` and `error` added.
  Commit `a072e9d`.
- **Interrupted jobs**: a worker stopped by `docker compose stop` or an update finishes the record in hand and
  hands its job back to the queue at once; a job of a worker that died goes back to the queue after two
  minutes without a heartbeat. An import continues from the first record not written; a link check starts
  again, the checker's cache answering what was done; after three interrupted attempts the job fails
  (`job.interrupted`), keeping what was written. Commit `a072e9d`.
- **Is the job worker running?** Workers announce themselves (`workers` collection); the browser says *In the
  queue…* while a job waits, warns when it has waited 15 seconds with no worker running, and says when a job
  failed; `GET /portal/healthz` adds `"worker": "ok" | "unavailable"`; the installer waits for the worker to
  report and warns when it does not. Commit `a072e9d`.
- **`PORTAL_WORKER`**: `external` (default, the `portal-worker` service) or `embedded` (a worker thread inside
  the portal, for development tests and a set-up without that service). Commit `a072e9d`.
- **Tests**: `test_jobs.py` (70 checks: queue, claims, ownership of writes, silent workers, the worker loop,
  imports and link checks through the API); `test_worker_processes.py` (13 checks: worker processes sharing a
  queue, SIGTERM and SIGKILL, on a real MongoDB, relayed by `test_store_mongodb.py`, now 161 checks); the
  portal in Chromium with the worker stopped and a failing job (190 checks, 146 without the engine); the
  installer with a worker that does not start (61 checks). Commit `a072e9d`.
- **Replicas** (step 4 of 4): `web-service`, `data-entry-service`, `portal-service` and `portal-worker` run as
  `WEB_SERVICE_REPLICAS`, `DATA_ENTRY_SERVICE_REPLICAS`, `PORTAL_SERVICE_REPLICAS` and `PORTAL_WORKER_REPLICAS`
  containers (`.env`, default 1; Compose's `deploy.replicas`). **Deliberate change to official code**: the
  fixed `container_name` of `web-service`, `data-entry-service` and `portal-service` is removed (Compose cannot
  replicate a service with one; containers are now `<project>-<service>-<n>`); the database and the proxy
  keep theirs. Commit `20f3304`.
- **gunicorn in the resolver and the data entry API** (**deliberate change to the official images**): both
  leave Flask's built-in server for gunicorn 26.2 (`__init__:create_app()`, so `main.py`'s SIGTERM handler
  does not replace gunicorn's; `python -m main` still starts the built-in server for development), with
  `WEB_CONCURRENCY` processes of eight threads (default 2, from `WEB_SERVICE_PROCESSES` and
  `DATA_ENTRY_SERVICE_PROCESSES`), requests finishing within Docker's stop period, request lines in the log.
  The portal moves from one gunicorn process to `WEB_CONCURRENCY` (`PORTAL_SERVICE_PROCESSES`, default 2).
  Commit `20f3304`.
- **The proxy follows replicas by itself**: each service is an upstream block with `resolve` in a shared zone,
  and nginx asks Docker's DNS again every 10 seconds; requests are shared among the replicas, a replica that
  refuses the connection is skipped, nginx starts while a service is down, and it is no longer restarted when
  a service is recreated (the `depends_on … restart: true` lines are removed). **Deliberate change to the
  official image**: `nginx:1.25.1-alpine` → `nginx:1.30-alpine` (`resolve` needs 1.27.3 or later; the 1.30
  stable branch also carries the security releases since 2023). The raw request URI to the resolver is
  unchanged. Commit `20f3304`.
- **Fix: the portal's fallback session key under concurrent starts.** Without `PORTAL_SECRET_KEY`, two
  processes starting at once could read `secret.key` before it was written and sign sessions with an empty
  key; the key is now written under another name and linked into place, and an empty file stops the portal
  with a message. Commit `20f3304`.
- **Installer**: writes the four replica counts to `.env` (not asked: 1, the environment or the existing
  `.env`; 1 to 20, anything else refused) and shows them in the summary. Commit `20f3304`.
- **CI**: the jobs *Portal in Chromium* and *Installer and deployment* are required (no longer
  `continue-on-error`); the proxy test runs on nginx 1.30.5 from nginx.org. Commit `20f3304`.
- **Tests**: `test_home.py` with a stub DNS server and replica upstreams on `127.0.0.x` (68 checks: start
  without a service's address, two replicas sharing requests, scale up and down without a restart, no failed
  request while replicas stop); `test_install.sh` with the replica counts (68); a new `test_deploy.py` (51:
  `docker compose config`, the proxy configuration, each image's gunicorn command started locally, the
  session key under concurrent starts). Commit `20f3304`.

### Continuous integration (backlog item 2.2)
- **Development tests through pytest**: `dev-tests/test_programs.py` runs each of the fifteen programs and the
  installer test as one pytest test (a subprocess; exit status and `PASS`/`FAIL`/`SKIP` lines); the
  programs are unchanged and still run by hand. Markers `resolver`, `portal`, `e2e`, `home`, `install`;
  each program's check count at the end and in the GitHub Actions run summary. **Strict mode**
  (`DEV_TESTS_STRICT=1`): a missing variable, path or command, or a `SKIP` line, fails. Commit `d68a883`.
- **GitHub Actions workflow** `.github/workflows/dev-tests.yml`: five jobs in parallel on every push and pull
  request to `gs1br/develop` (not for documentation-only changes), in strict mode; the portal in Chromium
  and the installer are informative at first. The composite action `.github/actions/dev-tests-setup` pins
  Python 3.12, Node.js 24, `gs1encoder` 1.4.1, `epc-tds` 1.4.1, `ajv-dist` 8.17.1, GS1's resolver test suite
  at `32597c1` and Docker Compose v2.29.7, and caches the engines, npm packages and Chromium. The empty
  `.github/workflows/main.yml` is removed. Status badge in the README (both languages). Commit `d68a883`.

### Quick wins (backlog item 2.1)
- **Portal session limits** (owner's decision of 13 October): the session ends after 30 minutes without
  use (`PORTAL_SESSION_IDLE_MINUTES`) and 12 hours after the sign-in whatever the use
  (`PORTAL_SESSION_MAX_HOURS`). The idle limit is the cookie's signed time, renewed by every request; the
  absolute limit is the sign-in time kept in the session (`since`; older sessions count from their next
  request). The page mirrors both (`SessionClock` in `app.js`): key presses, clicks, scrolling and touches
  count as use and renew the session quietly through the new `GET /portal/api/session`; tabs share the
  last call through `localStorage`; two minutes before the end a dialog counts down and offers *Stay signed
  in* (idle) or explains that a new sign-in is needed (absolute). `GET /portal/api/config` carries
  `session`. **`PORTAL_SESSION_HOURS` (8-hour sliding limit) is no longer read**; the portal logs a warning
  when it is set. A page request that finds the session over now shows the "session ended" reason too.
  Commit `1a1ca59`.
- **Home page**: the box showing the shape of a GS1 Digital Link is removed; one column. Commit `1a1ca59`.
- **Community notice** in the README (both languages), the documentation index and the footers of the home
  page, the sign-in page and the portal: the software and the official project are maintained by their
  communities, not by GS1 or any GS1 Member Organisation; whoever operates an installation is responsible
  for its use. Commit `1a1ca59`.
- Tests: new `dev-tests/portal/test_session.py` (30 checks); `test_portal_config.py` 13; `test_home.py` 55.
- Backlog reordered in the README (both languages) from the owner's notes of 13 October. Commit `bc1c86b`.

### GS1's resolver test suite (backlog item 1.4)
- **Staging passes every test** of GS1's own suite (https://ref.gs1.org/test-suites/resolver/, Resolver
  1.2.1): 31 of 31 on a GTIN whose default link has a Portuguese and an English version, 2 October 2026,
  before and after `bc573c4`.
- **New development test** `dev-tests/resolver/test_gs1_suite.py` (215 checks): the suite's JavaScript,
  unchanged, in Chromium against the resolver code, with a Python version of its PHP helper; seven
  scenarios. One known divergence, under a batch (erratum E12 below). Commit `cc95d77`.
- **Link types published in `https://ref.gs1.org/voc/`** (finding F22, owner's decision; **deliberate
  change to official code**): linksets (200 and 300, JSON and JSON-LD) and the JSON-LD context write the
  `gs1:` namespace as Resolver 1.2.1, section 2.14 defines it, and as the description file already
  declared it; the official code wrote `https://gs1.org/voc/`. Stored documents and the data entry API keep
  `https://gs1.org/voc/` keys; `?linkType=` still accepts every form. `test_resolver.py` 194 checks. Commit
  `bc573c4`.
- Candidate erratum E12 (conformance review, section 6): the standard does not say whether
  `gs1:defaultLinkMulti` links of a higher level apply under a level that has its own default link.

### Fixed: every resolution through the proxy answered 500 (since item 1.5)
The `upstream` block added in item 1.5 was named `resolver_web`; nginx sends the upstream's name as the
`Host` header, and Werkzeug 3.1 refuses a host name with an underscore before any resolver code runs, so
every `/…` request through the proxy answered 500 (`/portal/healthz` does not go through it and stayed
`ok`). The upstream is now `resolver-web`. `test_home.py` checks that every upstream receives a Host header
Werkzeug accepts (54 checks). Commit `b9a7631`.

### EPC binary strings: `/eh…` and `/ex…` (backlog item 1.6)
Conformance review finding F6 and the rest of F7. GS1-Conformant Resolver 1.2.1, section 2.3; GS1 Digital
Link URI: Compression Technical Standard for EPC binary strings (EPCB) 1.0.0.

- **Decompression**: a request whose only path segment is `eh` + lower-case hexadecimal or `ex` + base 64
  URL (RE3 of URI Syntax 1.7, 6.1.2) is decoded as an EPC binary string and resolved as the equivalent fully
  uncompressed GS1 Digital Link URI on the resolver's own stem; the linkset is that URI's (it was 500 before
  item 1.5, then 400).
- **Every EPC scheme with a GS1 Digital Link**: the schemes before TDS 2.0 (SGTIN-96, SGTIN-198, SSCC-96,
  SGLN-96/195, GRAI-96/170, GIAI-96/202, GSRN-96, GSRNP-96, GDTI-96/113/174, SGCN-96, ITIP-110/212, CPI-96,
  CPI-var) entirely from the artefacts of EPC Tag Data Translation 2.2, now shipped in
  `web_server/src/tdt/`; the twelve `+` schemes of TDS 2.0 with Table F and the methods of TDS 14.5,
  including the **+AIDC data** that may follow the EPC (TDS 15.3); the twelve `++` schemes of TDS 2.3 (no
  TDT artefacts yet) as their `+` scheme followed by a custom hostname (TDS 14.5.16).
- **Owner's decisions**: key qualifiers carried by the tag (a batch, variant or serial in +AIDC data) go to
  the path in the order of the key; data attributes (the date of a DSGTIN+, other +AIDC data) go to the
  query string and are passed on to the target before the request's own query string (2.12); the hostname
  inside a `++` EPC is decoded but **ignored** — the resolver keeps its own stem (EPCB 4.2, step 3).
- **Checks**: data attributes are checked with the path by the GS1 Barcode Syntax Engine's Digital Link
  parser (mandatory associations, plausible dates…). A string that matches RE3 but does not decode answers
  **400** with the reason: unknown or reserved header, scheme without a Digital Link (GID-96, USDOD-96,
  ADI-var), data after the end, value cut short, reserved encoding, repeated AI. The filter value has no
  counterpart in a Digital Link and is dropped; the +AIDC data toggle bit is not relied on (TDS 14.5.1).
- **Description file**: `"supportedPrimaryKeys": ["all"]` is now true for EPC binary strings as well.
- Tests: `dev-tests/resolver/test_epc_binary.py` (163 checks: the EPCB worked examples, every vector of TDS
  2.3 annex E.3 in both forms, +AIDC data and hostnames, refusals, 800 random EPCs compared with the
  independent library `epc-tds` when `EPC_TDS` is set); `test_resolver.py` 189 checks.
- Candidate errata found (conformance review, section 6): E8 in EPCB 4.2.2; E9 in TDS 2.3 annex E.3
  (headers of SSCC++ and ITIP++, hostname of SGTIN++ and DSGTIN++); E10 in TDS 2.3 Table 14-14 and 14-15;
  E11 in the TDT 2.2 artefact of CPI-var.

### Resolution fixes of the conformance review (backlog item 1.5)
Conformance review findings F7, F9, F10, F12-F19. Deliberate changes to official code are marked.

- **Default response** (Resolver 2.6.1, 2.6.3 steps 3-4): without `linkType`, the default link, unless
  the request decides a language variant; a record with its default target in two languages answered 300
  with a JSON list when the browser's language matched neither, or sent none (examples 5 and 7). Several
  links of the key's default type are published and used as `gs1:defaultLinkMulti` (2.5.8). The data entry
  API keeps the *first* link of the default type as `gs1:defaultLink` (official code kept the last).
- **Choosing a link** (official code replaced): `choose_links()` — media type, then language, then context,
  as 2.6.3 suggests (examples 8-13) — replaces the `_match_*()` helpers, which ignored q-values, matched
  language tags literally (`pt-BR` did not find `pt`) and failed with a 400 on links without a media type.
  The 300 Multiple Choices answers a valid linkset of the links of that level (with its anchor), or an HTML
  page for browsers.
- **Request paths** (2.4.1; URI Syntax 4.9, 4.10): checked by the GS1 Barcode Syntax Engine's own Digital
  Link parser (`callGS1encoder.js` accepts a URI): qualifiers out of order, data attributes or unknown AIs
  in the path and qualifiers without a value answer 400 instead of being redirected.
- **Values with `/`** (URI Syntax 4.2): the proxy passes the raw request URI (`$request_uri`, with an
  `upstream` block) and the resolver reads the raw URI, so `%2F` stays inside its value (was 400).
- **Query string** (2.12): passed on exactly as sent (the `;` delimiter became `%3B`, a key without a
  value gained `=`), and always: the per-target option is gone from the portal and the spreadsheets (owner's
  decision; release 1.2.0 of the standard removed it), `"fwqs": false` in older records is ignored and no
  longer published. Spreadsheets with the old Forward column are still read; the column is ignored.
- **Errors**: a single path segment that is not a compressed Digital Link answers 400 (was 500).
- **HTML** (2.10): the linkset page embeds the linkset as JSON-LD; a request without an `Accept` header
  gets HTML.
- **Description file** (3): no internal `_id`; `termsOfUse` only from the new optional `RESOLVER_TERMS_URL`
  (it pointed to a GS1 page for every installation).
- Tests: `test_resolver.py` 170 checks, including examples 5 to 13 of the standard and the real engine's
  400s; `test_home.py` checks `%2F` and `;` through nginx; `test_sheet.py` and the e2e test follow the
  removal of the option.

### Registration model of GS1-Conformant Resolver 2.5.9 (backlog items 1.2 and 1.3)
Conformance review findings F1, F2, F4 and F11; design chosen by the owner from mock-ups (approach C).

- **Serial numbers and their batch (rule 2).** With a serial number (AI 21), the variant (22) and batch
  (10) of a GTIN or ITIP are no longer part of the registration: the record is the serial number's, and the
  variant and batch are kept with it as `informativeQualifiers` — stored in the resolver's document,
  returned by the data entry API, searchable, filterable, exported and printed in the QR code, but never
  used by the resolver to choose a record and never in the public linkset. The editor keeps the fields
  where they were, marks them *informative* when a serial number is typed and says in plain words what the
  record applies to (*This record applies to*). Opening a serial number without its batch fills in the
  stored one; a different batch typed is pointed out and replaces it on saving. Spreadsheets keep writing
  `(22)V1(10)B42(21)S1`; an import that changes a serial number's batch shows the previous one.
- **Data entry API (deliberate change to official code).** `POST /new` and `PUT` refuse qualifiers a key
  does not take (URI Syntax 1.7, 4.9), AI 415 without AI 8020, AI 235 with other qualifiers (rule 1) and
  AI 22 or AI 10 with AI 21 (rule 2), with a 400 naming the problem (and the item, for a list). Values are
  not checked, so templates such as `{lotnumber}` keep working. New optional field `informativeQualifiers`
  in the Swagger model.
- **Resolver.** When a serial-number record and a batch or variant record both apply, the serial number's
  answers (rule 4 lists 01+21 before 01+22+10); before, the record with more qualifiers won, so a batch
  record could answer a request for a registered serial number.
- **A default link above every record.** Saving a batch, serial number or extension of a key that has no
  record of its own (except AI 415, which cannot exist without AI 8020) asks whether to create that record
  too: with the same targets (recommended, preselected), with another target, or not. The record list has
  a *Status* filter (no record of the key; serial numbers registered with their batch before rule 2), an
  alert with *Show only these* and a badge on each record concerned. The import preview lists the keys it
  would leave without a record of their own and, ticked by default, creates them with the targets of each
  key's first row.
- **Editor.** *Copy targets from…* adds the targets of any record to the form or replaces them; *Open
  record* asks before discarding unsaved changes, also after the key or qualifiers were changed.
- Records that break rule 2 and were made before it are only flagged, not changed: on staging there were
  none (checked on 1 October 2026).
- Tests: `dev-tests/portal/test_registration.py` (new); `test_data_entry_api.py`, `test_resolver.py` and
  the portal end-to-end test extended; the mock data entry API keeps informative qualifiers and enforces
  rule 2.

### Conformance review
- `Documentation/conformance-review.md` and `Documentation/pt-BR/revisao-de-conformidade.md`: clause-by-clause
  review of the branch against GS1 Digital Link URI Syntax 1.7 and GS1-Conformant Resolver 1.2.1, with the
  findings, the evidence behind each, the backlog items that address them and candidate errata. No code change.

### Home page and record list: texts cover every GS1 key
- The portal card of the home page and the lede of *Registered records* no longer speak of GTINs and
  batches only: the portal registers every primary key and key qualifier.

### Documentation in Brazilian Portuguese
- `Documentation/pt-BR/`: overview with installation, configuration and operation (`README.md`), portal
  user guide (`guia-do-portal.md`), features (`funcionalidades.md`), history (`historico.md`) and
  developer guide (`guia-do-desenvolvedor.md`), with screenshots of the portal and the home page in
  Portuguese (`Documentation/images/guide/pt-BR/`). The English documents and the README link to them.
- `dev-tests/docs/screenshots.py` produces the user guide images in both languages from one function.
- The guides now say that the targets are checked after each save, as the editor does.

### Documentation
- New documents: a portal user guide with screenshots (`Documentation/portal-user-guide.md`), the list of
  every feature with the commit that introduced it (`features.md`), the history of the project across its
  working sessions (`history.md`), a developer guide to the source code, the portal API and data files
  (`developer-guide.md`), and an index (`Documentation/README.md`). The README links to all of them.
- Docstrings for every function written for the fork and a map of `app.js`'s sections; no behaviour change.
- `dev-tests/docs/screenshots.py` also produces the user guide's images (`Documentation/images/guide/`);
  the example data gained the product and batch records of the infusion pump, so the README screenshots of
  the editor, the attributes panel and the record list show the list of other records.

### Portal: one other record in the singular
- "This identifier has one other record, listed below." instead of "1 other records".

### Portal: record list filters by key type and key qualifier; code search
- Two filters on *Registered records*: primary key type (GTIN, SSCC, GLN…) and key qualifier (variant,
  batch/lot, serial…, "None" for the whole key, "Others" for qualifier sets made elsewhere). They list only
  what the records contain, with counts, follow the language and keep the choice when the list reloads; the
  qualifier filter follows the key type. A button clears the search and every filter.
- A GS1 Digital Link URI or an element string with brackets in the search box finds the exact record of
  that code (marked "Exact"), the more general records that apply to it and the more specific ones, and
  says which AIs it ignored (data attributes are never stored). GTIN-8/12/13 are completed to 14 digits.
- "No record matches the search and filters." replaces "No record matches the search.".
- Everything happens in the browser on the list already sent by `GET /portal/api/records`; no API change.
- Tests: filters, counts, language, clearing, Digital Link and element string searches.

### Portal: attribute list fixes
- The list of data attributes showed the GS1 data titles only, in any language; it now shows the same
  names as the field once chosen: "(17) Data de validade (USE BY or EXPIRY)" in Portuguese.
- Searching the list by name ("validade") no longer drops the attribute already chosen: leaving the field
  (Escape or a click elsewhere) without picking another brings it back. A number typed still chooses, and
  emptying the field clears the choice.

### Portal: other records of the same key; data attribute fixes; names in Portuguese
- Under *Open record*, a list of the other records of the key (product, batches, serials, variants): what
  each applies to, description, links, last change; search, filter by key qualifier, five rows in view with
  scrolling, and *Open*, which asks for confirmation when the record being edited has unsaved changes.
  `GET /portal/api/record` returns description, links and last change in `otherEntries`.
- Fix: a decimal family chosen without a value (e.g. (392n)) was refused as "not a data attribute"; it now
  asks for the value.
- The engine's association refusals get messages of their own in both languages, naming the AIs as chosen:
  "(392n) also needs one of: (30) …; (31nn) …" (a price needs a quantity or measure), and invalid pairs.
- The line showing how a converted attribute went into the URI says how many decimal places were used,
  and stands out from the format hint.
- Data attributes named in Portuguese, with the GS1 data title in brackets: "(392n) Preço de item de medida
  variável (PRICE)" (216 names); English keeps the data titles.
- Tests: the list of other records (five rows, search, filter, confirmation), the fixes and the names.

### Portal: decimal families of data attributes, no limit of 10 attributes
- Measures and amounts whose fourth digit is the number of decimal places are offered as families — (310n)
  NET WEIGHT (kg), (392n) PRICE, 59 in all — and take the number as people write it, with a comma or a point:
  `123,45` becomes `3102=012345`. A member typed by number keeps its decimals (`3103` with `1,5` →
  `3103=001500`), and digits without a separator keep the GS1 meaning. New messages for two separators, too
  many decimals, too many digits, not a number. The editor shows how each converted attribute went into the
  URI. The list of attributes goes from 525 to 216 entries.
- No limit of 10 attributes: with the QR version and level configurable, the label itself says when the
  content does not fit. A ceiling of 100 per request remains, against misuse.
- New wording of the note in the attributes editor.

### Portal: label block under the form
- The label block (QR code, options, data attributes, link) sits under the form at every width, with the
  code and its buttons on the left, kept in view, and the options on the right; one column on phones. The
  side panel had become too narrow for the options and attributes (mock-ups A and B compared). The full HRI
  option is labelled "Full (every element)".
- Tests: layout at 1024, 1360 and 1920 px and on a phone.

### Portal: label options, attribute editor, show password
- Sign-in and password change: an eye button shows or hides the password being typed.
- QR code label options: human readable text in full, for the key only, or none (was on/off); QR version
  (*Automatic*, the default, or 1 to 40) and error correction level (L, **M** by default, Q, H). **Change:**
  the level is now exactly the one chosen; before, the QR library raised M to Q or H when the version had
  room to spare, so some labels drawn with the defaults now have the same size but a lower level than before. The version, size and level used are shown
  under the image (headers `X-QR-Version`, `X-QR-Modules`, `X-QR-Level`).
- When the content does not fit a chosen version, an explanation (version needed, level that would fit,
  shorter content) replaces the image and nothing can be downloaded (`qr.tooSmall`, `qr.tooLong`).
- Data attributes: a combo box replaces the browser's suggestion list, which could not be reopened without
  erasing the text and did not work on phones; most used attributes first; the record's own key and
  qualifiers left out; ↑ ↓ to order the attributes; day 00 in dates refused, with the first and last day of
  the month suggested (`attr.dayZero`); larger, darker helper text.
- Documentation: which AIs the grammar of §4.10 allows (530, 525 known to the engine) and why the list
  includes primary keys.
- Tests: label options, forced versions and day 00 in `test_data_attributes.py` (59 checks); password
  button, combo box (mouse, keyboard and touch on a 390 px phone), order, day 00, QR options and layout at
  1024 and 1360 px in the portal end-to-end test, which now prints JavaScript errors of the page.

### Portal: GS1 Digital Link data attributes
- QR codes can carry data attributes (URI Syntax 1.7, §4.10) — expiry date, net weight, price and every
  other AI the standard allows — in the query string of the Digital Link. *Include data attributes*
  below the QR code opens an editor of up to 10 attributes (AI by number or name with its GS1 data title,
  value with its format explained); the link preview, QR image, test and copy buttons and downloads use
  them once they are valid. They are not stored and are cleared when another record is opened.
- Validation by the GS1 Barcode Syntax Engine itself (formats, check digits, dates, code lists, invalid
  pairs and mandatory associations of the General Specifications §4.13), release 1.4.1 as used by the
  resolver: `portal/tools/build-syntax-engine.sh` builds its native library, GS1's Python binding and the
  Syntax Dictionary in a separate stage of the portal image (`GS1_SYNTAX_ENGINE_DIR`); `portal/syntax.py`
  runs it in the portal process. Without the engine the option is not offered.
- A qualifier of the record's key (e.g. batch/lot of a GTIN) is refused as an attribute: it would go in the
  path and the code would point at another record.
- API: `POST /portal/api/digital-link`; `GET /portal/api/qrcode` accepts `attr=AI:value`; `GET
  /portal/api/config` lists the attributes (`dataAttributes`). The label's HRI adds one line per attribute.
- Tests: `dev-tests/portal/test_data_attributes.py` (42 checks); data attribute steps in the portal
  end-to-end test; the resolver passes attributes on unchanged (`dev-tests/resolver/test_resolver.py`).
  Documentation: section "GS1 Digital Link data attributes"; README screenshot `portal-attributes.png`.

### Home page: operator linked
- The operator's name in the home page footer links to the operator's website, as on the resolver's
  pages. The home page reads it from the resolver description file, which now publishes
  `RESOLVER_ORG_URL` as `contact.hasURL` (a vCard property; the file still validates against the
  official schema). Only `http`/`https` addresses become links; the link is marked as external like the
  other external links of the page.
- Tests: link, plain text without `hasURL` and with `javascript:` or `ftp:` addresses in
  `dev-tests/home/test_home.py`; `hasURL` in `dev-tests/resolver/test_resolver.py`.

### Resolver: description file schema, credits
- The resolver description file is tested against a copy of the official schema
  (`dev-tests/resolver/description-file-schema.json`, version 1.2.0), and the footer of the resolver's
  pages against the operator configured in `RESOLVER_ORG_NAME` (no organisation is named in the code).
- README: "Extensions in this fork" line removed from the credits; the link checker's "soft 404" example
  no longer names an organisation.

### Documentation: every key and qualifier
- `Documentation/extensions/README.md` no longer describes the portal as GTIN-only: the API behaviours
  the portal works around, the record list (search by key name and qualifier value, link problems filter,
  which records are not opened), the spreadsheet layout (Key, Identifier and Qualifiers columns, with an
  example checked through the import preview), what each action does on the API (`/api/{AI}/{value}`,
  records, export and import), the QR code HRI (one line per element string) and the linkset page levels.

### Resolver: linkset page
- The HTML linkset page named every level "(domain) 01" instead of "Product (every unit)", "Batch/lot …":
  linkset anchors are absolute URIs and the level name read the whole URI as a path. Test added in
  `dev-tests/resolver/test_resolver.py`.
- Only `http` and `https` targets are links on the HTML linkset and 404 pages; a `javascript:` or
  `data:` href stored through the data entry API (which accepts any href) is listed without a link, so it
  cannot run in the resolver's origin when clicked. Tests added in `dev-tests/resolver/test_resolver.py`.

### Installer: passwords with special characters
- A first-user password with a single quote is refused (it ended the single-quoted value in `.env`); any
  other character, `$`, `\`, `"` and spaces included, is kept literally. Passwords typed interactively
  keep leading and trailing spaces (`IFS= read`).
- Tests: single-quoted password refused interactively and non-interactively in `test_install.sh`.

### Portal: special characters
- Keys, qualifiers, language tags and user prefixes accept ASCII digits only: full-width, Arabic-Indic and
  other scripts' digits were accepted and stored, and a superscript `²` in a numeric key failed with an
  internal error (HTTP 500).
- Invisible characters from copied text (zero-width space and joiners, word joiner, BOM, soft hyphen,
  direction marks) are removed from keys and qualifiers, in the editor and on the server.
- Descriptions and titles stored in Unicode normal form C, with line breaks, tabs and control characters
  as one space.
- Target addresses with spaces, line breaks, tabs, invisible characters or a backslash are refused with
  their own message (`link.urlChars`); a line break made the resolver answer 500 for that link type.
- XLSX exports write every text as text: a description starting with `=` was written as a formula and
  came back empty on import. CSV exports (records and audit trail) prefix cells starting with `=`, `+`,
  `-`, `@`, tab or carriage return with an apostrophe; imports remove it.
- CSV and text imports read UTF-16 with BOM (Excel's "Unicode text").
- User names typed at failed sign-ins: unprintable characters written as `?` and cut at 64 characters in
  the log and the audit trail.
- Documentation: section "Special characters" in `Documentation/extensions/README.md`.
- Tests: `dev-tests/portal/test_special_chars.py` (57 checks); invisible and full-width digits in the
  portal end-to-end test.

### Portal: import limits per format
- Limits per accepted format in `sheet.FORMATS` (`xlsx`: `.xlsx`; `csv`: `.csv`, `.txt`): 5 000 data rows
  and 700 KB each, sent to the browser in `GET /portal/api/config` (`importLimits`), listed in the import
  dialog in the user's language and checked by the browser for the file's format before sending. Error
  messages name the limit of the format. The file picker also offers `.txt`, which the server already read.
- A CSV cell above 128 KB (the `csv` module's field limit) is reported as an unreadable file instead of
  failing with an internal error.
- README: title "GS1 Digital Link Resolver CE — Expansion Pack"; table of import limits with measured
  sizes (5 000 rows: 200–290 KB in XLSX, 900–1 800 KB in CSV).
- Tests: limits per format in `test_sheet.py`; limits in the dialog (both languages) and a refused file
  in the portal end-to-end test.

### Portal: adjustments
- GS1® branding of the QR code label removed (option, artwork files and `brand` parameter); labels keep
  the dimensions of the *QR Codes powered by GS1* guidelines and the optional HRI. Label files are named
  after the key and qualifiers.
- Identifier type menu: name of AI 415 ("Invoicing party (GLN)") and its hints; qualifier 235 labelled
  TPX (its GS1 data title), UPUI remaining the name of the GTIN + 235 path.
- README screenshots without the GS1 logo; README wording of the portal's purpose.

### Portal: governance
- Roles administrator, editor and reader, checked on every call; interface adapted to the role (readers
  see records read-only).
- GS1 Company Prefixes per user: records, lists, exports, imports, labels, history and link checks limited
  to the user's prefixes.
- User administration screen: create users with a temporary password (changed at the first sign-in),
  change role and prefixes, reset passwords, disable, enable, remove; last administrator and self-lockout
  protected. `create_user.py` accepts `--role` and `--prefixes`.
- History of every record with the content of each version and *Restore this version*.
- Audit trail (`journal.jsonl`) with filters by user, period and identifier, and CSV export.
- Existing users (file without roles) become administrators.
- Tests: `dev-tests/portal/test_governance.py` (35 checks); history, user administration, reader,
  temporary password and audit trail in the portal end-to-end test.

### Documentation
- New top-level README for the fork: the original project, what the fork adds, architecture (Mermaid),
  the portal with screenshots, GS1 Digital Link coverage, API reference (resolver, data entry, portal),
  system requirements, installation with the Ubuntu script and by hand, configuration, operation,
  tests, repository layout, licence and credits. The official README is kept unchanged in
  `Documentation/upstream-README.md`; screenshots in `Documentation/images/` come from
  `dev-tests/docs/screenshots.py`.

### Portal: key qualifiers (URI Syntax 1.7, sections 4.4, 4.6, 4.9)
- Every key qualifier: 22, 10, 21 (GTIN; 10 and 21 for ITIP), 235 (UPUI), 8011 (CPID), 254 and 7040
  (GLN 414: FID), 8020 (required for 415, now supported), 7040 (417: EOID; 8004: MID), 8019 (GSRN).
  `gs1.KEY_SHAPES` describes which qualifiers go together, in path order, and which are required;
  formats of section 4.6. ITIP is offered without 22: the GS1 Syntax Engine refuses 22 without 01.
- Editor: one field per qualifier of the chosen key (optional/required, format note), live checks of
  formats and combinations; preview, QR code and HRI with every qualifier.
- Records carry a qualifier set instead of a batch: API `qualifiers` ({"10": "L1"} or "/10/L1/21/S1";
  `lot` still accepted); record metadata keys unchanged for batches; list, search, link checker and
  deletion work with any qualifier set.
- Spreadsheets: *Qualifiers* column ("(22)V1(10)L1(21)S1" or "/10/L1"); the older *Batch/lot* column
  still imports.
- Resolver: canonical qualifier order includes 8011, 8020 and 8019; HTML pages label records of any key.
- Tests: qualifier cases compared with the GS1 Syntax Engine (`test_keys.py`); walk-up through
  variant + batch and resolution of qualified records of every key (`test_resolver.py`); qualifiers in
  the portal end-to-end test (order, UPUI exclusion, 415 + 8020, CPID serial format) and the spreadsheet
  test.

### Portal: every primary identification key (URI Syntax 1.7, section 4.3)
- Editor, record list, spreadsheets, labels and link checker work with GTIN, ITIP, GMN, CPID, GLN (414,
  417), GSRN (8017, 8018), GCN, SSCC, GDTI, GINC, GSIN, GRAI and GIAI; step 1 has an identifier type
  selector with the label, hint, keyboard and live checks of each key. AI 415 waits for its required
  key qualifier 8020.
- `portal/gs1.py`: registry of primary keys with the Syntax Engine's rules (check digits, GMN
  check-character pair, GS1 Company Prefix, ITIP piece/total, GRAI filler zero); records addressed by
  anchor (`/AI/value`); API accepts `key` + `value` (and `gtin` from older clients).
- Record metadata keys unchanged for GTINs (`<GTIN-14>`, `<GTIN-14>/10/<lot>`); `<AI>/<value>` for the
  others.
- Spreadsheets: *Key (AI)* and *Identifier* columns plus a *Keys* reference sheet; older files with a
  *GTIN* column import unchanged.
- Wording made key-neutral where it is shown for every key (description, previews, messages).
- Tests: `dev-tests/portal/test_keys.py` (every key, compared with the GS1 Barcode Syntax Engine when
  `GS1_SYNTAX_ENGINE` is set); the resolver test authors and resolves one record per key (with the real
  engine when available); SSCC and GLN in the portal end-to-end test; key columns in the spreadsheet test.

### Portal: link checker
- Editor: targets checked after each save and on demand (*Check targets*); a note under each target.
- Record list: *Check links* checks every target in the background with progress, marks records with
  problems, filter *Only with problems*; the latest result is shown when the list opens.
- Import preview: optional check of the addresses of the records to be written (warnings only).
- `portal/linkcheck.py`: HEAD (GET fallback), redirects followed one by one to detect HTTPS → HTTP,
  401/403/429 reported as "blocked", 8 s timeout, 10-minute cache, 8 parallel checks; private, loopback,
  link-local and other non-global addresses refused at every hop (no probing of the internal network).
- Tests: `dev-tests/portal/test_linkcheck.py` (local HTTP server); editor, list and import checks in the
  portal end-to-end test (network replaced by a stand-in).

### Fixes from the first real import (records created by other tools)
- Link languages: any well-formed BCP 47 tag is accepted and normalised (`en-us` → `en-US`), in the
  editor and in imports; before, only the eight languages of the editor's menu were, so records created
  through the API (e.g. `vi`, `en-US`, `en-GB`) could be exported but neither re-imported nor saved.
- Batch/lot values the portal cannot manage (templates such as `{lotnumber}`, characters outside its
  subset) make a record "other": listed, not opened, not exported; an import that contains one explains
  it instead of reporting an invalid lot.
- The import preview reports every wrong row of a record (link type, URL, language) at once, instead of
  the first problem only.

### Portal: spreadsheet import and export
- Export of every editable record as XLSX (links sheet with the headers in the user's language, GTIN as
  text, plus link type and language reference sheets) or CSV (`;`, UTF-8 with BOM).
- Import of XLSX or CSV in two steps: a preview that validates every record with the editor's rules and
  classifies it as new, changed, unchanged or with errors (row numbers and reasons), then, after
  confirmation, a background import with progress. Records not in the file are never deleted.
- Data entry API: `GET /api/summary?links=true` includes each record's links (one request for exports
  and previews).
- `portal/sheet.py` (openpyxl); portal request limit 1 MB (proxy `client_max_body_size 1m` on `/portal/`).
- Tests: `dev-tests/portal/test_sheet.py` (parsing, Excel quirks, round trips); export → edit → import in
  the portal end-to-end test.

### Data entry API: consistent token protection
- `GET /api/index` now requires the bearer token like every other data entry operation (401 without
  it, 403 with a wrong one). It was public and listed every registered identifier, so anyone could
  enumerate the catalogue. Clients that call it must send `Authorization: Bearer <SESSION_TOKEN>`.
- The Swagger description declares the `BearerAuth` scheme on every protected operation. Before, only
  `POST /new` did, so the "Authorize" button of `/api/docs` sent the token with that operation alone
  and "Try it out" on GET/PUT/DELETE returned 401. `/api/heartbeat` stays public.
- `dev-tests/resolver/test_data_entry_api.py`: token checks on every operation and the Swagger
  declarations (fails on the official code on exactly these points).

### Portal: record list
- New view "Registered records" (`/portal/#records`, from the user menu or the link under the title):
  every product and batch on the resolver with description, GTIN, scope, number of links and last
  change (date and user); search by GTIN (with or without leading zeros), description or batch,
  ignoring case and accents; filter by who changed it; most recent first; opens a record in the editor;
  cards on narrow screens; browser back/forward move between list and editor.
- Data entry API: new `GET /api/summary` (bearer token) returning one line per record, so the list
  needs one request instead of one per GTIN.
- Portal metadata `records-meta.json` (in the portal's configuration volume, included in the daily
  backup): who created and last changed each record through the portal, and when. Records created or
  changed elsewhere show "no history".

### Navigation
- The GS1 logo on the portal (sign-in and main page) and on the resolver's HTML pages now links to the
  home page `/`, with a translated tooltip; the portal's user menu has a "Home page" item. Links are
  root-relative, so they work on any domain.

### Fixes found on the first real run of the installer
- The front-end proxy answered 502 after Compose recreated the services behind it (nginx resolves
  `web-service`, `data-entry-service` and `portal-service` once, at start-up, and the recreated
  containers came back with new addresses). `docker-compose.yml` now declares those dependencies with
  `restart: true`, so Compose restarts the proxy whenever it updates one of them; the installer also
  restarts the proxy once if the health check still fails after 30 s. The same problem affects the
  official repository whenever `web-service` or `data-entry-service` is recreated alone.
- The installer's `.env.bak-<date>` now keeps the owner of `.env` (it was root-only).

### Installer
- `scripts/install.sh`: interactive (or `--non-interactive`) installation and update on Ubuntu Server
  22.04 / 24.04 — Docker Engine + Compose from Docker's repository, generated secrets in `.env` (600),
  host nginx with Let's Encrypt, an existing certificate or an external proxy, health wait, first portal
  user with its password removed from `.env` afterwards, daily backup cron, final checks. Idempotent:
  secrets, users, data and a certified nginx site are kept on re-runs; unmanaged `.env` settings are
  carried over.
- `scripts/templates/`: host nginx site templates (HTTP for Certbot, HTTPS with own certificate).
- `dev-tests/install/test_install.sh`: 50 checks in eight scenarios with stand-ins for system commands,
  real `docker compose config` and real `nginx -t`.


Work moved from a patch + package into commits on a fork of the official repository, in preparation
for contributing upstream.

### Configuration
- Layered configuration: every service reads `.env.example` (committed development defaults, token
  `secret` as upstream) and then `.env` (installation values, never committed). Fixes upstream's mix of
  `.env.example` (database, data entry) and `.env` interpolation (web server).
- New variables: `FQDN` documented, `RESOLVER_ORG_NAME`, `RESOLVER_ORG_URL`, `RESOLVER_CONTACT_*`,
  `RESOLVER_PUBLIC_URL`, `PORTAL_ADMIN_USERNAME`, `PORTAL_ADMIN_PASSWORD`, and the Compose-level
  `PROXY_BIND_ADDRESS` / `DATABASE_BIND_ADDRESS` (replace `docker-compose.override.yml`).
- `tests/setup_test.py` reads the token from `SESSION_TOKEN`.

### Resolver
- `/.well-known/gs1resolver` built at request time: `resolverRoot` from `FQDN`, `contact` from
  `RESOLVER_*`; `gs1resolver.json` keeps neutral placeholders.
- HTML page footer from `RESOLVER_ORG_NAME` / `RESOLVER_ORG_URL`, omitted when unset (no built-in operator).

### Portal
- Service defined in `docker-compose.yml`; no instance values in the code (public address from
  `RESOLVER_PUBLIC_URL` or `https://FQDN`; Secure cookie follows its scheme).
- First user created from `PORTAL_ADMIN_*` while the user store is empty.
- User store and session key in the named volume `resolver-portal-config` (no host chown).

### Home page
- Files copied into the proxy image instead of a bind mount; neutral path `/usr/share/nginx/home`.

### Backup
- Also archives the portal configuration volume; locates the repository from its own path; settings
  overridable from the environment.

### Development tests
- Moved into the repository; new `portal/test_portal_config.py`; description-file checks.


## 1.1.0 — 23 September 2026

### Home page
- New home page at `/` in the portal's look and feel, with a menu to the link management portal
  (`/portal/`), the Resolver API documentation (`/api/docs`, the Swagger UI previously shown at `/`),
  the GS1 Digital Link standard on ref.gs1.org, gs1.org and the Resolver CE repository on GitHub.
- Domain independent: root-relative links, resolver root read from the address bar, operator name read
  from `/.well-known/gs1resolver` (`contact.fn`).
- pt-BR / en-GB with the portal's detection rules and shared choice (cookie `gs1resolver_lang` and the
  portal's storage key); collapsible menu on small screens; English fallback without JavaScript.
- Served statically by the front-end proxy (`location = /`, `location ^~ /home/`) from
  `frontend_proxy_server/home`, mounted read-only by `docker-compose.override.yml`; strict Content
  Security Policy, `nosniff`, `Referrer-Policy`.

### Development tests
- `dev-tests/home/test_home.py`: the real nginx.conf against mock upstreams (routing of `/`, assets and
  every existing path) and the page in Chromium (links, languages, domain independence, phone menu,
  CSP, no-JavaScript fallback). 41 checks.


## 1.0.0 — 23 September 2026 (checkpoint)

Installed on the staging resolver and reported working by the operator.

### Portal
- Back-end-for-front-end (Flask) holding the resolver token; safe orchestration of Resolver CE calls
  (POST /new for new entries, PUT + partial DELETE for edits, rebuild for batch deletion).
- Three-step form: product (GTIN with live check-digit feedback, optional batch/lot), name, targets.
- First target is the default link (`gs1:defaultLink`); "Make default"; link-type menu shows the code first.
- Per-target "pass query parameters on" option (`fwqs`).
- Label preview = exported label: PNG and SVG, 4X quiet zone, optional HRI, optional GS1® branding (pilot)
  per the QR Codes powered by GS1 design guidelines; SVG at 100 % target size in millimetres.
- Brazilian Portuguese and British English: detected from the system, switchable live, message codes
  translated in the browser, choice shared with the resolver pages through a cookie.
- Sign-in page with session cookie, lockout after five failures, user menu (Options → change password,
  Sign out); password change signs out other sessions; audit trail.
- gs1.org look and feel; product name "GS1 Resolver Community Edition".

### Resolver CE patch (against bf885fd)
- Hierarchy walk-up for qualifiers (unknown batch → GTIN; serial → batch); trailing slash accepted.
- linkType accepted as `x`, `gs1:x`, full vocabulary URIs, case-insensitive; `defaultLink` redirect fixed.
- 404 instead of 200-with-error for a missing linkType at batch level; 500 on unknown batch fixed.
- Linkset: plain RFC 9264 that validates against the GS1 schema; JSON-LD on request; correct context
  Link header, exposed through CORS.
- `fwqs` stored and honoured; query string joined with `&` when the target already has one.
- HTML pages for browsers (not found, information not available with the available links, invalid code,
  linkset list) in the gs1.org style, with logo and pt-BR/en-GB language menu.

### Deployment
- `docker-compose.override.yml`: portal service; ports 8080 and 27017 bound to 127.0.0.1.
- `gs1resolver.json` with the real resolver root, the operator's contact, JSON-LD context location.
- Daily MongoDB backup script and cron entry.
