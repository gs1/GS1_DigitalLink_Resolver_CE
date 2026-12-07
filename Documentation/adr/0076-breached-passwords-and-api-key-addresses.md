# ADR 0076 — Passwords found in breaches refused, and the addresses an API key may be used from

| | |
|---|---|
| Status | **Accepted** (7 December 2026): §2 and §3 decided; §2 delivered on 7 December with its mock-ups (the password refused in *Options*, the note after a sign-in with a breached password); §3 delivered on 7 December with its mock-ups (the creation form, the list, the *Addresses* dialog) |
| Backlog item | 10.3, controls for healthcare chosen by the owner; gap G-26 of the [threat model](../threat-model.md) (threats T-A1 and T-A7) |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) **passwords found in public lists of breached passwords refused** wherever a person chooses one, checked against a **list kept with the portal** (no network, no third party), and a password found there at sign-in **must be changed**; (2) **addresses an API key may be used from**, optional per key, set when it is created and changed later; (3) **one ADR, two deliveries**: the passwords first, the addresses next, each with its mock-ups. Not taken: asking an online service whether a password was breached (Have I Been Pwned's range query sends five characters of the password's SHA-1 to a third party and needs the network; it may come later as an option); a check of the temporary passwords the portal makes (random, 16 characters); a list of shorter passwords (refused already by the length); a list of addresses for every key of an organisation (each integration differs; it may come later); a list required for every key (most installations call from one server, and an empty list keeps today's behaviour) |
| Related | [ADR 0005](0005-tenant-api.md) (the tenant API and its keys), [ADR 0021](0021-data-entry-api-closed.md) §3 (the client's address behind the trusted proxies), [ADR 0072](0072-second-factor.md) (two-step verification), [ADR 0004](0004-e-mail.md) (the invitation and recovery links that set a password) |

## 1. Context

A password of at least 12 characters (`users.MIN_PASSWORD_LENGTH`) may still be one that attackers try first:
`password1234`, `qwertyuiop12`, a phrase that appeared in a breach. NIST SP 800-63B §5.1.1.2 asks that a password
chosen by a person be compared with a list of values known to be commonly used, expected or compromised, and refused
when it is found. The portal compares only the length.

An API key of the tenant API (ADR 0005) is a bearer secret: whoever holds it acts within its scopes from anywhere. A
key used by one integration server is usually called from one or a few addresses; limiting it to them makes a key
leaked from a log, a repository or a backup useless elsewhere.

## 2. Breached passwords (first delivery)

1. **The list**: `portal/breached_passwords.txt.gz`, the passwords of at least 12 characters of two public lists —
   the 1,000,000 most frequent of the xato.net collection and the 100,000 most frequent of Have I Been Pwned published
   by the UK's National Cyber Security Centre, both as SecLists keeps them (MIT licence) — in lower case, without
   unprintable or hexadecimal-coded entries, sorted, one per line (about 47,000). `portal/tools/build_breached_list.py`
   builds it from the two files, whose SHA-256 it pins, so that the list can be checked and rebuilt; nothing is fetched
   at run time.
2. **Checked whenever a person chooses a password**: a password change (*Options*), a link that sets a password
   (invitation, recovery; ADR 0004), `create_user.py` and the first administrator from `.env`. The comparison ignores
   letter case. A password found is refused with **422 `password.breached`** (`create_user.py` and the first
   administrator: a message, nothing created), before anything is written.
3. **At sign-in**: a correct password found in the list (a password chosen before this check, or one added to the list
   later) signs the person in but marks the account to **change its password** (`mustChange`, with the reason
   `breached`): the portal opens *Options* as for a temporary password, saying why, and the sign-in is journalled
   (`password-breached`). The account's owner is not told by e-mail: the portal says it at once.
4. **Not stored**: the list is read once per process into a set; nothing records which password matched.
5. **Settled in the delivery**: the check comes after the length (a short password keeps its own message); a link
   with a breached password is not used up, so the person can try another; the reason `breached` is kept beside
   `mustChange` (`mustChangeReason`) and cleared by any new password; a sign-in marks the account once (a second sign-in
   before the change journals nothing more); a sign-in through single sign-on is not concerned (no password).

## 3. Addresses an API key may be used from (second delivery)

1. **The list**: each key may name **allowed addresses** — IPv4 or IPv6 addresses, or networks in CIDR notation, at
   most **20** — kept on the key (`addresses`). An empty list (the default, and every existing key) allows any address.
   A network that allows every address (`0.0.0.0/0`, `::/0`) is refused as meaningless (`apikeys.addressInvalid`).
2. **Set and changed**: on the *API keys* screen, **Allowed addresses** (one per line) when a key is created, and
   **Addresses** on an active key to change them (`PUT /portal/api/keys/<id>/addresses` `{addresses}`), by whoever
   may create keys in that scope; journalled (`apikey-addresses`, the old and the new count).
3. **Checked on every call**: after the key is authenticated and before its rate is counted, a call from an address
   outside the list is refused with **403 `api.addressNotAllowed`**, nothing done; the call log keeps it (key, route,
   status) like any other refusal.
4. **The address**: the client's as the trusted proxies give it (`client_address()`, ADR 0021 §3), the same the sign-in
   throttle and the audit trail use.
5. **Settled in the delivery**: the networks are kept in CIDR notation (an address as `/32` or `/128`), each once, in
   the order given; a text of addresses is split on white space, and the screen also accepts commas; an IPv4 address
   written as IPv6 (`::ffff:203.0.113.10`) is read as IPv4; an address that cannot be read is in no network. The key's
   creation event says how many addresses it names, and `apikey-addresses` the counts before and after. A revoked or
   expired key's addresses cannot be changed (`apikeys.notActive`). The route is `/portal/api/keys/<id>/addresses`, beside
   the keys' other routes.

## 4. Consequences

- A person can no longer choose, and is asked to replace, a password that attackers try first; an installation with no
  access to the internet checks the same.
- An organisation can bind each key to its integration servers; a leaked key fails elsewhere.

## 5. Residuals

- The list holds the most frequent breached passwords, not every one: a rarer breached password passes.
- An address list is only as good as the proxies' configuration that gives the client's address (ADR 0021 §3).
- Keys without a list, the default, are usable from anywhere, as before.

## 6. Delivery

§2: `portal/breached.py` (the list, the check), `portal/breached_passwords.txt.gz` and its tool, `portal/app.py` (the
password change, the links, the sign-in, the first administrator), `portal/create_user.py`, the *Options* dialog's
note, texts in the twelve languages, `Documentation/third-party.md`. §3: `portal/apikeys.py` (the list, the check),
`portal/api_v1.py` (`require_key()`), the route, the *API keys* screen, `portal/openapi.json`, texts in the twelve
languages.
