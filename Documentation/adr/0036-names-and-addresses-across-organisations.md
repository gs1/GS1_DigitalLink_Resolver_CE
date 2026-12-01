# ADR 0036 — User names and e-mail addresses across organisations

| | |
|---|---|
| Status | **Accepted** (21 November 2026); §2.5 added on 1 December 2026 (F-019's residuals (1), (3) and (4)) |
| Backlog item | 10.1, phase 1 of the security assessment ([ADR 0020](0020-security-assessment.md)); threat T-T3, gap G-30 of the [threat model](../threat-model.md); finding F-019 |
| Decided by | the owner of the branch's standing instruction (take the recommended option and carry on): e-mail addresses unique per organisation instead of per installation; user names kept as the installation's sign-in names, with the refusals an organisation's administrator meets counted (5 in 15 minutes) and those naming another organisation's account journalled in the operator's trail. Sign-in names qualified by organisation were not taken. On 1 December 2026, the owner being away, the recommended option for the residuals: a daily limit of names of other organisations, counted from the audit trail, and both limits as settings (§2.5) |
| Amends | [ADR 0002](0002-tenants.md) (one user collection, unique names and addresses) and [ADR 0004](0004-e-mail.md) decision 6 (recovery by address finds one account) |

## 1. Context

Every account of the installation is a document of the `users` collection keyed by its user name, the name typed at
sign-in. Its e-mail address was unique in the installation. An organisation's administrator who creates a user, or
changes a user's address, could therefore learn from the refusal that a name (`users.exists`) or an address
(`users.emailExists`) belonged to someone in another organisation, one guess at a time and without limit. Both are
personal data (asset A10 of the threat model); the address also says that a person works with the installation's
other customers.

The screens themselves were already scoped: an organisation's administrator lists only its own users, and acting on
another organisation's user answers "unknown user" (`managed_account()`).

## 2. Decision

### 2.1 Addresses unique per organisation

- `users._check_email()` refuses an address only when another account **of the same organisation** has it (the
  operator's users are one scope, `tenant` absent). The same address may be given once in each organisation: a
  refusal now tells an administrator only about the organisation's own users, which the administrator can list anyway.
- Password recovery by address (`users.find_logins()`, which replaces `find_login()`) finds every account with the
  address; `forgot_password()` sends a link to each that may sign in, all to the same mailbox (the address's owner
  controls them all). The answer and its time stay the same whether or not anything matched.
- Single sign-on (`sso.finish()`) looks for the account with the token's address **in the configuration's
  organisation**, so another organisation's account with the same address neither blocks nor takes the sign-in.
- No migration: addresses stored before are already unique in the installation.

### 2.2 User names: counted and journalled refusals

User names stay unique in the installation: they are what people type at sign-in, and qualifying them by organisation
would change every sign-in, every link and every integration's account. Instead (`app.name_refusals_counted()`):

- each `users.exists` refusal an **organisation's administrator** meets when creating a user is counted under
  `name-taken:<administrator>` in `login_failures` (the sign-in throttle's collection, kept 15 minutes);
- with 5 refusals in the window (`NAME_REFUSALS`) no user is created, whatever the name, until the oldest leaves it:
  `users.nameLimit` (429, the wait in minutes). Names can no longer be tried in bulk, and because every create is
  refused once the limit is reached, the limit tells nothing either;
- a refusal for a name held **outside** the administrator's organisation is journalled as `user-create-refused` in the
  **operator's** audit trail (who tried, the name, from which organisation), so that a server administrator sees a
  probe; refusals for the organisation's own names are not journalled;
- server administrators, who see every user, are neither counted nor journalled.

### 2.3 Single sign-on's "no provider"

`/portal/api/sso/start` still answers `sso.noProvider` for an e-mail domain without single sign-on: the portal must
either send the browser to a provider or not. It tells whether a **domain** uses single sign-on here, not whether a
person has an account, and it is limited per address at the proxy ([ADR 0031](0031-request-limits.md)).

### 2.4 Alternatives not taken

- *Sign-in names qualified by organisation* (`name@organisation`): removes the name oracle entirely, but changes every
  account's sign-in, the invitation and recovery links and API integrations; out of proportion for a finding of low
  severity, and still possible later.
- *A neutral refusal text only*: any refusal of a taken name tells the same thing, whatever its words.
- *Unique addresses kept, refusal hidden*: an address could then not be saved without telling the administrator why.

### 2.5 A daily limit, and the limits as settings (1 December 2026)

Five names every 15 minutes still allowed about 480 guesses a day per administrator, and the limit was a constant
(F-019's residuals (1) and (3)). Now:

- `app.name_refusals_today()` counts the administrator's `user-create-refused` events of the last 24 hours in the
  operator's audit trail (`journal.refusals_since()`; the trail keeps them longer than a day whatever the retention).
  With 20 (`NAME_REFUSALS_DAY`) no user is created, whatever the name, until the oldest of them is a day old:
  `users.nameLimitDay` (429, the hours to wait; twelve languages). The refusal at the limit is written to the audit
  log (`reason=day-limit`) but not journalled, so it does not lengthen the wait. Names of the organisation's own users
  are not counted over the day: the administrator sees them anyway.
- Both limits are settings: `PORTAL_NAME_REFUSALS` (1 to 50, 5 when empty) and `PORTAL_NAME_REFUSALS_DAY` (1 to 500,
  20 when empty); outside the bounds, or not a whole number, the default with a warning (`domains.whole_setting()`,
  which `days_setting()` of ADR 0035 §2.6 now uses).
- The invitation path of `create_user()` (mail on, an address, "invite") is inside the same count; `test_mail.py` now
  proves that a refused or limited invitation sends nothing and issues no link (residual (4)).

A probe now learns at most 20 names of other organisations a day per administrator, each in the operator's trail.

## 3. Consequences

- Finding F-019 fixed for addresses; for user names the oracle remains, limited to 5 guesses per administrator every
  15 minutes and visible to the operator.
- One person may now have accounts in several organisations with one address (a consultant, a shared mailbox), which
  previously needed an address per account.
- Residuals: a name can still be tested slowly (about 480 a day per administrator, each one journalled when it is
  another organisation's) — since §2.5 at most 20 a day; `sso.noProvider` tells which e-mail domains use single
  sign-on (by design, §2.3); the limit is a constant, not a setting — settings since §2.5; the server administrator
  creating a tenant's first administrator is not counted (it sees every user). Still open: an operator with many
  organisation administrators multiplies the daily limit by their number (each journalled).
- Tests: `test_tenants.py` (addresses per organisation, the operator's scope, recovery's accounts, the limit, the
  journal, the window, server administrators; since §2.5 the daily limit, its wait in hours, its window and the
  settings), `test_mail.py` (a recovery link to each account of an address; since §2.5 invitations counted),
  `test_sso.py` (the configuration's organisation's account signs in).
