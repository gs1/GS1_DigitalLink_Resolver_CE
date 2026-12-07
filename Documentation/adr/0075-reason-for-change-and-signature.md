# ADR 0075 — Safety-critical changes: a reason for change, and an electronic signature

| | |
|---|---|
| Status | **Accepted** (7 December 2026): §2 and §3 decided; §2 delivered on 7 December with its mock-ups (the Security tab, the editor's dialog, the History panel, the audit trail, the import, the Approvals screen); §3 delivered on 7 December with its mock-ups (the Security tab, the editor's dialog with the password and the code, the approver's dialog, the audit trail) |
| Backlog item | 10.3, controls for healthcare chosen by the owner; gap G-25 of the [threat model](../threat-model.md) (threat T-D7, hazard H-3; open question 8 of its section 11) |
| Decided by | the owner's standing decision of 7 December 2026 (the recommended option on every question): (1) a **reason for change** that each organisation may **require** for changes of safety-critical links, off by default, accepted with every record write and kept in the audit trail; (2) an **electronic signature** — the person's password, and their code when they use two-step verification — that each organisation may require for the same changes and for their approval, off by default; (3) **one ADR, two deliveries**: the reason first, the signature next, each with its mock-ups. Not taken: a reason required for every change of every link (most changes are routine; the audit trail already says who and when); a reason chosen from a fixed list (an organisation's own reasons differ; a list may come later); a signature on every save (the same cost for every change, for a hazard that only the five types carry); signatures through the tenant API (a key is not a person) |
| Related | [ADR 0026](0026-journal-integrity.md) (the journal and its hash chains), [ADR 0073](0073-safety-critical-links.md) (safety-critical links as a class; approval by a second person), [ADR 0072](0072-second-factor.md) (two-step verification), [ADR 0005](0005-tenant-api.md) (the tenant API) |

## 1. Context

The journal records every change of a record with who made it, when and the whole new version, sealed in hash chains
(ADR 0026). It does not say **why**: a regulated user (EU GMP Annex 11 §9, 21 CFR Part 11 §11.10(e)) is asked for the
reason of a change to data that matters to a patient, and for a signature that binds a named person to it with its
meaning (§11.50, §11.200: two components, such as a user name and a password, entered again for a signing). For this
software the data that matters is the five safety-critical link types (ADR 0022 §2.1, ADR 0073): recall status, safety
information, patient leaflet, summary of product characteristics, instructions for use. ADR 0073 already finds a change
of one of them wherever a record is written (`store_record()`, `remove_record()`) and can hold it for a second person.

## 2. A reason for change (first delivery)

1. **The setting**: each organisation (and the operator, for the keys no organisation holds) may **require a reason for
   changes of safety-critical links** (the tenant's `reasonRequired`, with `…Updated` and `…By`; the setting
   `safety.reason` for the operator), set on the Organisation page's *Security* tab beside the approval by a second
   person (`PUT /portal/api/reason/required` `{tenant, required}`, by its administrators and the server
   administrators; not in support access), journalled (`reason-required`), **off by default**.
2. **Accepted with every write**: the editor's save (`POST /portal/api/record` `reason`), a record deleted
   (`DELETE /portal/api/record?reason=`), an import (`POST /portal/api/import/apply` `reason`, one for the whole import),
   the tenant API (`PUT …/records/…` `reason` in the body, `DELETE …?reason=`). A version restored is an editor's save.
   The text is trimmed, control characters removed, at most **500** characters (422 `change.reasonTooLong`). Given
   without the setting, or for a change of other links, it is kept all the same.
3. **Required**: with the setting on, a write that adds, changes or removes a safety-critical link
   (`safetylinks.changes()`, as ADR 0073 finds it) without a reason is refused with **422 `change.reasonRequired`**,
   before anything is written or held for approval; a change of other links needs none. In an import, each record that
   needs one and has none fails with that code, the others are written.
4. **Kept**: in the journal event of the change (a new field `reason` of `create`, `update` and `delete`; the import's
   own event when one was given), sealed with it; in a change held for approval, which keeps its author's reason and is
   written with it when approved. Shown in the audit trail (the *Detail* column, its text search and its CSV, a new last
   column `reason`), in the editor's *History* panel under its version, and on the *Approvals* screen.
5. **Where it is asked**: the editor asks only when the portal answers `change.reasonRequired`: a dialog *Reason for
   change* names the record, takes the text and sends the save (or the delete) again with it, so a save that needs none
   is never slowed down. The import's last step has an optional *Reason for change* field, required when the
   organisation asks for one and the import changes safety-critical links.

6. **Settled in the delivery**: the editor learns that a reason is needed from the refusal itself and sends the write
   again with the reason typed, so it needs no copy of the rule; a second refusal is shown as an error. The import's
   field is always offered and optional; a reason given is kept even when none is required. The audit trail's text
   filter also searches the reasons. The reason is asked before a change is held for approval, so a held change always
   carries it, and the approver's own action is recorded by the approval's events, not by a second reason.

## 3. An electronic signature (second delivery)

1. **The setting**: each organisation (and the operator) may **require an electronic signature for changes of
   safety-critical links** (`signatureRequired`, setting `safety.signature`), set on the *Security* tab, journalled,
   off by default; it implies the reason of §2 for the same changes.
2. **Signing**: the dialog of §2.5 also asks for the person's **password**, and their **code** when they use two-step
   verification (ADR 0072); the portal checks both (the sign-in's throttle counts a wrong password) and records the
   signature in the journal event: who, the **meaning** (`authorship`, or `approval` when a second person approves a
   held change, ADR 0073 §4), the time and the method (`password`, `password+totp`). An approval of a held change is
   signed the same way. A wrong password or code refuses the write (422 `signature.invalid`), nothing written.
3. **What cannot sign**: an API key is not a person: with the signature required, a safety-critical change through the
   tenant API is refused (403 `signature.required`) unless the organisation also requires approval, in which case it is
   held and the person who approves signs it. An import is signed once at its last step, for every record it writes.
   An account that signs in only through single sign-on has no password in the portal and cannot sign (422
   `signature.unavailable`); signing through the provider (asking it to authenticate again) is left for later.
4. **Shown**: the audit trail and the *History* panel say *Signed by … (authorship)*; the journal's CSV adds the
   signature's columns.

5. **Settled in the delivery**: the signature is asked as the reason is, from the refusal (422
   `change.signatureRequired`, saying whether a code is asked); the reason dialog then shows the password and, with
   two-step verification, the code, and a wrong one (`signature.invalid`, which never says which was wrong) asks again
   with the reason kept. A code is one of the app, never a recovery code, and each step signs once (the step is used up
   as at sign-in). The throttles are those of a password confirmation (`password-user:`) and of a code (`code-user:`),
   so that others' wrong passwords never lock a person out of signing. A delete sends the signature in its JSON body,
   never in the address. The journal event keeps a list `signatures` (`{by, meaning, method, at}`): the author's, then
   the approver's when a signed change was held; a change by an API key, held, has only the approver's. An import into an
   organisation that requires a signature is always signed at its last step (whether a record changes its
   safety-critical links is known only when it is written); the job keeps the signature, never the password. The audit
   CSV's four columns are `signed_by`, `signature_meaning`, `signature_method` and `signed_at`, two signatures joined by
   ", ". The *Approvals* screen asks for the approver's signature after the confirmation; the author's reason is on the
   screen, not asked again.

## 4. Consequences

- An organisation that must say why a recall status or a leaflet changed can require it, and the reason stays with the
  version in the sealed journal; every other organisation sees no change.
- The signature makes each safety-critical change an act of a named person who entered their password for it, which a
  validation can rely on; it costs an organisation that requires it the tenant API's direct writes of those links.

## 5. Residuals

- The reason is free text: nothing checks that it is a real reason.
- The messages of ADR 0073 (a change told, an approval asked) do not carry the reason; the audit trail and the
  *Approvals* screen do.
- Changes made through the official data entry API, which the portal does not see, carry neither (T-D7).

## 6. Delivery

§2: `portal/reasons.py` (the setting, the cleaning, the check), `portal/app.py` (the routes, `store_record()`,
`remove_record()`, the import, the approvals), `portal/api_v1.py`, `portal/journal.py` (the field), the editor's dialog,
the *Security* tab, the audit trail, the *History* panel, the *Approvals* screen and the import, texts in the twelve
languages. §3: `portal/signatures.py` (the setting, signing), `portal/app.py` (`take_signature()`, `require_reason()`,
the approval, the import, the route, the CSV), `portal/approvals.py` (the author's signature kept), `portal/journal.py`
(the field), the reason dialog's password and code, the *Security* tab, the audit trail and the *History* panel, texts
in the twelve languages.
