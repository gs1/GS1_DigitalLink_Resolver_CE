# ADR 0035 — Domain claims that expire, and proofs that lapse

| | |
|---|---|
| Status | **Accepted** (21 November 2026); §2.6 and §2.7 added on 1 December 2026 (the residuals of F-018: the periods as settings, approvals and proofs of the upgrade that lapse) |
| Backlog item | 10.1, phase 1 of the security assessment ([ADR 0020](0020-security-assessment.md)); threats T-T2, T-A6 and hazard H-12, gap G-20 of the [threat model](../threat-model.md); findings F-018 and F-006 (its residual) |
| Decided by | the owner of the branch's standing instruction (take the recommended option and carry on): unverified domains become claims that several organisations may hold and that expire after 7 days, the first proved wins; the TXT record of every verified domain and of every DNS proof of single sign-on is looked at again daily, and missing for 7 days the domain or proof has *lapsed*: still served, no longer offered for new labels, its administrators told, and another organisation that proves it takes it over |
| Amends | [ADR 0009](0009-tenant-domains.md) §§ 2–3 (one document per name, never un-verified) and [ADR 0025](0025-sso-domain-proof-and-subject.md) § 2.1 (proofs that never expire) |

## 1. Context

A domain of an organisation's QR codes ([ADR 0009](0009-tenant-domains.md)) is a document keyed by its name in the
`domains` collection. It was unique in the installation from the moment it was added, before any proof: an
administrator of one organisation could add another organisation's domain and never verify it, and the rightful
organisation was refused (`domains.exists`) for as long as the entry stayed. In the other direction, a verified domain
stayed verified for ever: the daily look at its TXT record only recorded when the record was last seen. A domain whose
registration lapsed, or that changed hands, stayed the default domain of its prefixes on new labels and nobody was told.

Single sign-on's domain proofs ([ADR 0025](0025-sso-domain-proof-and-subject.md)) had the second half of the same
weakness: a proof by DNS never expired, and kept any other configuration from proving the domain.

## 2. Decision

### 2.1 Claims

- Adding a domain makes a **claim**: a document under the key `"<name> <tenant>"` (`"<name> -"` for the operator;
  `domains.pending_id()`), with the field `name` and `expiresAt` = the time it was made + 7 days (`domains.PENDING`).
  A TTL index on `expiresAt` (`store.INDEXES["domains"]`) deletes it; until MongoDB's monitor does (about once a
  minute) the portal ignores a claim whose time is up (`_live()`).
- Several organisations (and the operator) may claim the same name; each scope only once, and not a name another scope
  has verified and that has not lapsed (`domains.exists`). A claim counts towards the 10 domains of its scope.
- **The first claim proved becomes the domain**: `verify()` writes it under the key `"<name>"` (what the resolver,
  `scripts/custom-domains.sh` and `domain_hosts` already read), without `expiresAt`, and deletes the other claims of the
  name. The card of a claim shows when it will be deleted.
- At the first start of this version (`domains.upgrade()`, idempotent) every document gets its `name`; an unverified one
  becomes a claim deleted 7 days after the upgrade.

### 2.2 Lapsed domains

- The worker's hourly housekeeping (`app.recheck_domains()`) looks at each verified domain's TXT record once a day
  (`domains.recheck_all()`, as before). Found, the domain is seen now. Missing for 7 days (`domains.LAPSE`) since it was
  last seen (or verified), the domain **lapses** (`lapsedAt`):
  - the resolver keeps serving it (labels already printed keep working while the name still points here);
  - it is no longer the default domain of its prefixes nor a domain to choose for new labels (`usable()`,
    `default_for()`, `label_base()`, the label panel's list): labels carry the installation's address instead;
  - the event `domain-lapsed` (by `-`) goes into the scope's audit trail and the message `alert-domain-lapsed`
    (category *alerts*) to the scope's administrators (server administrators for the operator's domains), once;
  - a claim of another scope may be made, and when proved it **takes the domain over**: the lapsed domain and the
    host's report of it are deleted and `domain-released` goes into the first scope's trail.
- Seen again, by the daily look or by *Verify* on its card, the domain is no longer lapsed (*Verify* journals
  `domain-verify` again).

### 2.3 Single sign-on

- A DNS proof records `seenAt`. `sso.recheck_proofs()` (in the same housekeeping) looks at each DNS proof's record
  (`gs1resolver-sso=<token>`) once a day; missing for 7 days the proof lapses (`lapsedAt`), with the same journal event
  (`sso <domain> …`) and message.
- A lapsed proof **still signs people in**: ending it would lock out the organisation's users, who may have no
  password. It no longer keeps another configuration from listing and proving the domain (`proved_elsewhere()`); that
  proof, by DNS or by a server administrator's approval (still refused while accounts of another organisation use the
  domain), removes the lapsed one (`domain-released` in its trail). *Verify* with the record back makes a fresh proof.
- Approvals and proofs of the upgrade: see §2.7 (until 1 December 2026 they had no record to look at and did not lapse).

### 2.6 The periods are settings (1 December 2026)

The two periods are read from the environment at the portal's start (`domains.days_setting()`): `PORTAL_DOMAIN_CLAIM_DAYS`
(how long a claim waits for its record, 1 to 90 days, 7 when empty) and `PORTAL_DOMAIN_LAPSE_DAYS` (how long a verified
domain's record, or a single sign-on domain's DNS proof, may be missing before it lapses, 2 to 90 days, 7 when empty).
A value outside its bounds, or not a whole number, is logged and the default applies. A claim keeps the end it was given
when it was made (its TTL date); a change of `PORTAL_DOMAIN_LAPSE_DAYS` applies at the next daily look.

### 2.7 Approvals and proofs of the upgrade lapse too (1 December 2026)

A server administrator's approval (`how: "admin"`) and a proof recorded at the upgrade of ADR 0025 (`how: "upgrade"`)
rested on no record, so they kept another organisation out of the domain for ever. Now:

- The daily look (`sso.recheck_proofs()`) also looks for the configuration's TXT record behind them, once a day
  (`checkedAt`). Found, the proof **becomes a DNS proof** (`how: "dns"`, `seenAt` now, `was` keeping what it was), which
  then lasts as long as the record, as in §2.3.
- Not found, it **lapses** `PORTAL_SSO_APPROVAL_DAYS` after it was given (`at`; 30 to 3650 days, 365 when empty): the
  same state as a lapsed DNS proof (it still signs people in; another configuration that proves the domain takes it
  over). The event `domain-lapsed` says `sso <domain> approval of <date> lapsed after <days> days`, and the scope's
  administrators receive the message `alert-approval-lapsed` (twelve languages, *alerts* category), which asks them to
  publish the record or to have a server administrator approve the domain again.
- A new approval starts another period. The Single sign-on screen shows, under an approval or a proof of the upgrade,
  until when it lasts (`lapsesAt`) and the record that would make it lasting; once lapsed, a message of its own
  (`sso.approvalLapsed`).

Proofs of the upgrade made at 3.2.0 lapse a year after that upgrade unless their record is published, which the
upgrade's own log line already asked for.

### 2.4 Alternatives not taken

- *Un-verify a lapsed domain*: the resolver would stop answering on it at once, breaking printed labels after a DNS
  outage of a few days; lapsing keeps them working and only stops new labels from carrying the domain.
- *Only expire unverified entries, keeping one per name*: a claimant could add the name again as soon as it expired.
- *Lapse after a shorter time*: a week rides out a DNS provider's outage or a mistaken edit noticed late.

## 3. Consequences

- Finding F-018 fixed; F-006's residual (proofs never expire) fixed for DNS proofs.
- Residuals: a lapsed domain is still served (by design); no "record found again" message (the card shows it); the
  claims of a name are not shown to the other claimants (each sees its own); a DNS outage longer than the lapse period
  lapses domains (reversible). *Approvals and upgrade proofs that never lapsed, and the periods as constants, are
  resolved by §2.6 and §2.7 (1 December 2026).*
- Tests: `test_domains.py` (claims, expiry, lapse, take-over, upgrade), `test_sso.py` (proofs looked at again, lapse,
  take-over; approvals and proofs of the upgrade made DNS proofs or lapsed, the periods from the environment), `test_store_mongodb.py` (the TTL index deletes a claim, keeps a verified domain); 32 mutations, all
  caught.
