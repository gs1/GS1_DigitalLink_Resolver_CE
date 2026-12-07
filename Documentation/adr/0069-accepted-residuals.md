# ADR 0069 — The assessment's remaining residuals: accepted, with their reasons

| | |
|---|---|
| Status | **Accepted** (1 December 2026) |
| Backlog item | 10.6, the security assessment's remaining residuals ([ADR 0020](0020-security-assessment.md)) |
| Decided by | the owner's decision of 1 December 2026 (after release 3.3.0, the residuals the private register lists as not scheduled are done one per delivery or recorded as accepted in the public record), the owner away: the recommended option taken — the two whose fix is small and safe were done ([ADR 0042](0042-host-nginx.md) §2.5, [ADR 0068](0068-support-access-tells-organisations.md)); every other one is accepted for one of six reasons, recorded in the private register one by one and in the public record as limits an operator should know. Not taken: fixing each of them (a port of GS1's toolkit to Python, a key service off the server, new screens and messages in twelve languages for small reductions of risk, before the pull request to GS1); leaving them listed as work in progress with no end |
| Amends | [ADR 0055](0055-public-assessment-record.md) §2.1 and §2.3 (the record's last section: accepted limits instead of hardening in progress) |

## 1. Context

Every finding of the assessment was fixed in 3.2.0; the residuals worth doing that their fixes left were done and
released in 3.3.0. Each fix had recorded what it did not cover. The private register still listed some of those
residuals as not scheduled: by design, inherent to the technology, limited to development set-ups, ending by
themselves, or features rather than fixes. Backlog item 10.6 asked that each be done, or recorded as accepted, before
another release and the pull request to GS1's repository. ADR 0055 kept open residuals out of the public record except
as categories of *hardening in progress*; a list with no end tells a reader nothing about what an operator should know.

## 2. Decision

1. **Done in this item**: a site the installer keeps is turned to HTTP/1.1 (F-030, ADR 0042 §2.5); an organisation is
   told when support access to its data is opened (F-028 and gap G-21, ADR 0068).
2. **Accepted**, each for one of these reasons (the private register gives, for each residual, its finding and its
   reason):
   - **By design** — the behaviour is the one wanted, and changing it would cost a property the project keeps: for
     example, the operator's own logs keep the text of unexpected errors and nginx's error lines; the portal's sign-in
     throttle and audit trail keep the addresses the privacy notice names; a full access log is the operator's choice;
     the tenant API answers on the installation's name; a client that sends no version header keeps last-save-wins.
   - **Inherent** — no setting or code of this project removes it: a key that seals stored secrets must be readable by
     the server that uses them; rotating a key does not undo copies already made with the former one; a browser
     resolves a target's name when it follows the link; nginx's packages are kept up to date between installer runs by
     the operating system.
   - **Development and test scope** — limits of the proof, not of the software: two copies of a rule or list kept
     equal by a test that compares them; a static rule that reads one handler at a time; the checks on a real MongoDB
     run on the CI only.
   - **Transitional** — ends by itself: archives written before encryption leave with the retention; data stored
     before a rule is reported to the server administrators ([ADR 0056](0056-records-outside-the-rules.md)).
   - **Features rather than fixes** — wanted only if the owner asks, as backlog items: a second factor (item 10.3,
     already listed); a confirmation with the number of records concerned before a forwarding rule is saved; the
     underscore allowed in key values in the portal; an organisation's own root page on its domain.
   - **Bounded during an outage** — each already has a limit: a request that waits while another loads a cache may
     take up to twice its database budget; the request log may miss an outage's events while the resolver's output
     keeps them; the monitoring samples one resolver process per round.
3. **The public record** (`Documentation/security-assessment.md`): its section *Hardening in progress* becomes
   *Accepted limits*, a short list of what an operator should know and do — stated as what the design does, never as a
   way to use it, and never naming a place in the code (ADR 0055 §2.3 stays otherwise). A residual that would let an
   outsider — without the server or an administrator's role — change what a scan answers, read an organisation's data
   or take an account is never accepted: it is fixed, or carried by a backlog item until it is (guessing passwords
   from many addresses stays with item 10.3, a second factor).
4. **Later findings** (a new review, an advisory, the independent penetration test of ADR 0020's phase 4) start a new
   row of the record's table and, if their fixes leave residuals, the same choice: done, or accepted here.

## 3. Consequences

- The record's last section tells an operator what remains and what to do about it; the *Release* column shows when
  each fix reached `master`.
- The private register closes: each residual is fixed, carried by a backlog item, or accepted with its reason.
- A residual accepted here is reconsidered when what made it acceptable changes (a new attacker, a new deployment
  model, a request from a validation).

## 4. Delivery

This ADR; `Documentation/security-assessment.md` (lead, §5 *Accepted limits*); the amendment noted in ADR 0055; the
README's backlog without item 10.6; the private register's state lines.
