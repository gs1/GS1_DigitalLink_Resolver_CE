# ADR 0072 — A second factor at sign-in: codes from an authenticator app (TOTP)

| | |
|---|---|
| Status | **Accepted** (5 December 2026) |
| Backlog item | 10.3, controls for healthcare chosen by the owner; gap G-5 and threats T-A1, T-A2 of the [threat model](../threat-model.md); the residual of [ADR 0069](0069-accepted-residuals.md) §2 kept for this item (guessing passwords from many addresses) |
| Decided by | the owner, 5 December 2026 (the threat model's question 6): **TOTP** in the portal, codes from an authenticator app, with recovery codes; **mandatory for server administrators**, and each organisation chooses whether its editors and administrators must use it; anyone else may turn it on. Not taken: WebAuthn or passkeys (stronger against phishing, but it needs a browser and a device that support it, and more code to review; it can be added later as a second method without changing what is stored here); a second factor by e-mail or SMS (an e-mail code is as strong as the mailbox that also receives password recovery links; SMS needs a paid provider and can be redirected); mandatory for every editor and administrator of every organisation (the owner left it to each organisation) |
| Amends | [ADR 0034](0034-session-records.md) (a session is opened only after the second step); [ADR 0012](0012-single-sign-on.md) (single sign-on keeps the provider's own factors) |

## 1. Context

A password is the only thing that signs a person in to the portal by password. The installation's proxy limits sign-ins
per address and the portal delays them per user name (gap G-3, finding F-005), but a guesser with many addresses, or a
password reused from another site's leak, still opens the account. An editor's account changes where a medicine's
leaflet or recall notice leads (threat T-D2); a server administrator's changes forwarding for every organisation and
opens support access. ADR 0069 accepted every other residual of the assessment and kept this one for item 10.3.

## 2. Decision

### 2.1 The method

1. **TOTP** (RFC 6238): HMAC-SHA1, 6 digits, 30-second steps, the secret 20 random bytes (160 bits, RFC 4226's
   recommendation), shown as base32 and in an `otpauth://totp/` QR code, which every common authenticator app reads.
   A code of the current step, the one before or the one after is accepted (a phone's clock may be 30 seconds off).
   **Each step is used once**: the account keeps the last step accepted and refuses it and any earlier one, so a code
   seen over a shoulder or in a proxy's log cannot be replayed.
2. The algorithm is written with Python's standard library (`hmac`, `hashlib`, `base64`, `secrets`): about thirty
   lines, checked against RFC 6238's test vectors. No new dependency. The QR code is drawn by `segno`, already used
   for labels.
3. **The secret is sealed** before it is stored (`sealed.py`, [ADR 0044](0044-encrypted-backups-and-sealed-secrets.md)):
   AES-256-GCM under the portal's data key, its place `totp:<account uid>` as associated data, so a copy of the
   database or of a backup gives no secret, and a sealed value copied to another account does not open.
4. **Recovery codes**: ten, each of 10 base32 characters (50 bits) written as two groups of five, shown once when the
   second factor is turned on or the codes are made again, stored as HMAC-SHA256 digests keyed by the account's uid.
   Each works once, in place of a code. The page warns when two or fewer remain.

### 2.2 Turning it on and off

1. **Options → Two-step verification** (any signed-in user who signs in by password): *Turn on* shows the QR code and
   the secret; the user types a code from the app to confirm. Until confirmed nothing changes; an unconfirmed secret
   is forgotten after 15 minutes. On confirmation the account's second factor is set, the recovery codes are shown,
   the user's other sessions end (as after a password change), the journal records `second-factor-on`, and the user
   receives the security message `second-factor-on`.
2. **Set up again** (a new phone): the same steps; the new secret replaces the old one only when confirmed.
3. **New recovery codes**: with the current password; the old codes stop working.
4. **Turn off**: with the current password and a code (or a recovery code); refused while the second factor is
   required for the account (§2.4). Journal `second-factor-off`; message `second-factor-off`.
5. **An administrator resets it** for someone who lost the phone and the codes: an organisation's administrator for
   its users, a server administrator for anyone (never in support access, which is read only). The account's second
   factor is removed and its sessions end; at the next sign-in by password the user sets it up again if it is
   required. Journal `second-factor-reset` (the administrator, in the user's organisation's trail); message
   `second-factor-off` to the user, saying who reset it. The last server administrator who lost everything uses the
   command line: `create_user.py <name> --reset-second-factor`.

### 2.3 Signing in

1. A correct password for an account with a second factor **does not open a session**: the browser receives a
   pending sign-in in its signed cookie (the user name, the account's password fingerprint, the time), valid for
   5 minutes, and the page asks for the code. `POST /portal/api/login/code` with `code` (6 digits) or a recovery code
   opens the session (`open_session`, ADR 0034) and records `login` as today, with `second factor` or
   `recovery code` in its detail.
2. **Failures**: a wrong code counts against the user name (`code-user:<name>`) and the address, as wrong passwords
   do; after 5 wrong codes the pending sign-in ends and the password must be typed again, and the account's owner
   receives the existing message `sign-in-failures` (someone knows the password). A pending sign-in older than
   5 minutes, or whose password fingerprint no longer matches (the password was changed meanwhile), is refused as
   expired. Journal `login-failed` with `second factor` in its detail.
3. A **recovery code used** is recorded (`login` with `recovery code`) and told to the user (message
   `recovery-code-used`, with how many remain).
4. A password set through a recovery or invitation link does not sign in (as today), so it never skips the second
   step.

### 2.4 When it is required

1. **Server administrators** (administrators of the operator): always.
2. **An organisation's editors and administrators** when its administrators switch on *Two-step verification
   required* (Organisation → Security; the operator's scope too, for the operator's editors and administrators).
   Readers are never required; they may turn it on. The setting is journalled (`second-factor-required`).
3. A required account without a second factor that signs in by password is signed in **only to set it up**: like a
   temporary password ([ADR 0034](0034-session-records.md)), every API answers 403 `secondFactor.setupRequired`
   except the configuration, the session, the set-up itself and signing out, and the page opens the set-up at once.
   The requirement takes effect on the next request of an open session too.
4. **Single sign-on** sign-ins (ADR 0012) do not ask the portal's code: the organisation's provider applies its own
   factors, and an organisation that requires a second factor and uses single sign-on should require it there too
   (the Security section says so).

### 2.5 What administrators see

The users list shows each account's state: *on*, *off*, or *required — not set up*. The Organisation page's
Security section shows the setting and how many editors and administrators have not set it up yet.

### 2.6 Stored data

`users`: optional `totp` = `{"secret": <sealed>, "since": <date>, "step": <last step accepted>,
"recovery": [<digest>, ...]}` and `totpPending` = `{"secret": <sealed>, "at": <date>}`; `tenants`:
`secondFactorRequired` (+ `…Updated`, `…By`); the operator's in the setting `second-factor-required`. Removing the
fields is the reset; nothing to migrate.

## 3. Consequences

- A stolen or guessed password alone no longer signs in to an account with a second factor; server administrators
  always have one.
- Losing the phone and the recovery codes needs an administrator, or the command line for the last server
  administrator.
- Readers and organisations that do not require it stay as they are; API keys (the tenant API) are not affected.

## 4. Residuals

- TOTP does not resist a phishing page that relays the code within its 30 seconds; WebAuthn would. Recorded for a later
  item.
- Single sign-on relies on the provider's factors (§2.4.4).
- A server with the data key in `.env` can open the sealed secrets; the key stays off backups (ADR 0044).

## 5. Delivery

`portal/totp.py` (the algorithm and the recovery codes, standard library only) and `portal/secondfactor.py` (the
account's second factor under the users lock, the requirement); `portal/users.py` (`totp`, `totpPending` among the
account's fields, `secondFactor` in the users list); `portal/app.py` (`POST /login` answers `secondStep`, the pending
sign-in in the signed cookie, kept when the page asks for its configuration meanwhile, `POST /login/code`, the routes
`/second-factor`, `/second-factor/setup`, `/confirm`, `/recovery`, `DELETE /second-factor`,
`DELETE /users/<name>/second-factor`, `PUT /second-factor/required`, the requirement in `require_login`, the
organisation's page and the users list); `portal/create_user.py` (`--reset-second-factor`); the messages
`second-factor-on`, `second-factor-off` and `recovery-code-used` in *security* (`portal/notify.py`) in the twelve
languages (`portal/mailtexts.py`, `portal/mail_languages.json`); the page: the code step (`login.html`, `login.js`),
the Options' section, the set-up dialog with the QR code and the recovery codes, the Organisation page's *Security* tab
and the users list's state and reset (`index.html`, `app.js`, `app.css`), its texts in the twelve languages
(`i18n.js`, `locales/`). The routes are the portal's own, not the tenant API's: nothing in `openapi.json`.

Tests: `dev-tests/portal/test_second_factor.py` (59 checks) and `test_second_factor_e2e.py` (18, in Chromium);
`test_authz_matrix.py` gives the eight routes their rows. The other programs import
`dev-tests/portal/second_factor_off.py`, which lifts only the requirement for server administrators in their process.
16 mutations (the window, each step once, the step remembered, a recovery code used up, the pending set-up's age, the
rule for server administrators, the sealed place, the second step skipped, the fingerprint, the limit of wrong codes,
the requirement's gate, turning off while required, the reset's organisation check, the other sessions ended, Escape
on a required set-up, the code step of the page), all caught.
