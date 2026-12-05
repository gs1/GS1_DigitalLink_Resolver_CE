# ADR 0068 — An organisation is told when support access to its data is opened

| | |
|---|---|
| Status | **Accepted** (1 December 2026) |
| Backlog item | 10.6, the security assessment's remaining residuals ([ADR 0020](0020-security-assessment.md)); threat T-T4 and gap G-21 of the [threat model](../threat-model.md); finding F-028 (a residual of [ADR 0046](0046-forwarding-tells-organisations.md) §4 and [ADR 0054](0054-forwarding-tells-new-prefixes.md) §4) |
| Decided by | the owner's standing instruction for the assessment's residuals, the owner away: the recommended option taken — each opening of support access is an alert to the organisation's administrators, with who opened it, the reason and the time, beside the event its trail already held. Not taken: a message at the end too (the end is in the trail; two messages for each access add noise and no decision); the *security* category, always sent (it is kept for an account's own credentials, as ADR 0046 decided for forwarding); asking the organisation's consent before access (support access is how the operator looks into a problem an organisation reports, often urgent; consent belongs to the contract between them, not the software) |
| Amends | [ADR 0002](0002-tenants.md) §3.4 (support access) |

## 1. Context

A server administrator sees an organisation's data only through support access ([ADR 0002](0002-tenants.md) §3.4):
read only, with a reason of 5 to 200 characters, opened and closed as events in the organisation's own audit trail.
The trail made the access attributable, but the organisation learnt of it only by reading the trail. Threat T-T4 kept
"the organisation is not notified" as a residual, gap G-21 asked for it ("notify organisations of forwarding rules that
cover their prefixes and of support access to their data"), and ADR 0046 and ADR 0054 did the forwarding half. The LGPD
asks that the controller can show who accessed personal data and why; an organisation that is told can object at once
instead of at its next look at the trail.

## 2. Decision

1. **When**: a server administrator opens support access to an organisation (`POST /portal/api/support`), the reason
   accepted — also when it replaces support access to another organisation, and when it is opened again for the same
   one (each opening is an event, each is told).
2. **What** (`app.tell_support(tenant, reason)`, after the `support-open` event): the message **`support-open`** to the
   organisation's administrators (`monitor.recipients(tenant)`), in the *alerts* category (on by default;
   Options → E-mail): the server administrator's user name (placeholder `{admin}`; `{user}` is the recipient's, which
   `notify.send()` fills), the installation's name, the organisation, the reason as recorded, the time (UTC), that
   support access is read only (the data seen as a reader sees it, exports allowed, nothing changed), that it ends
   when the administrator closes it or signs out, whom to ask, and that the access is in the trail.
3. **Not told**: a reason refused (nothing opened), closing support access, signing out. Editors and readers of the
   organisation are not told (they do not read its trail either).
4. The support dialog's text says that the reason is also sent to the organisation's administrators by e-mail.

## 3. Consequences

- Both halves of G-21 are done: an organisation learns when the operator sends its codes elsewhere (ADRs 0046, 0054)
  and when the operator looks at its data.
- Messages follow `notify.send()`: none without mail configured, none to disabled accounts or organisations, none to an
  administrator who switched alerts off. The reason is written by a server administrator, a trusted role: the message
  shows it as plain text (the HTML alternative escapes it).
- A server administrator who opens support access often to the same organisation sends a message each time.

## 4. Residuals

- An administrator who switched alerts off, or an installation without e-mail, learns of support access from the trail
  only (as for forwarding, ADR 0046 §4).
- The reason is free text: the software cannot judge whether it is true.

## 5. Delivery

`portal/app.py` (`tell_support()`, called by `open_support()`); `portal/notify.py` (`support-open` in *alerts*); the
message in the twelve languages (`portal/mailtexts.py`, `portal/mail_languages.json`); `support.intro` in the twelve
languages (`portal/static/i18n.js`, `portal/static/locales/`).
Tests: `test_tenants.py` 104 → 113 (the administrators told with who, the organisation, the reason and the time; editors,
readers and other organisations not; nothing for a refused reason, a close or a sign-out, or an organisation without an
administrator; the message queued through the real `notify.send()` for the administrator's address; the message in
every language, its reason escaped in the HTML part; its category); 8 mutations, all caught.
