# ADR 0064 — The import's preview in turn, and a key's records read once

| | |
|---|---|
| Status | **Accepted** (30 November 2026) |
| Backlog item | 10.1, the security assessment ([ADR 0020](0020-security-assessment.md)); threat T-D6 of the [threat model](../threat-model.md); the first and third residuals of finding F-014 ([ADR 0032](0032-spreadsheet-reading-limits.md)) |
| Decided by | the owner's standing instruction for the assessment's residuals (every residual, one per delivery, in the proposed order), the owner away: the recommended option taken — the preview stays in the request, made linear in the records of a key and taking its turn: one preview at a time per organisation, two at once in the installation (`PORTAL_IMPORT_PREVIEWS`). Not taken: the preview as a background job (the browser would poll for the report, and previews would wait behind link checks and imports in the worker's queue; with the work bounded below, a turn is enough) |
| Amends | [ADR 0032](0032-spreadsheet-reading-limits.md) (§3 *the preview in the worker* and §4 *the preview still runs in the web process*) |

## 1. Context

ADR 0032 bounded how a spreadsheet is read, and left two things open: the preview still runs in the portal's web
process, so a burst of previews by several editors takes the processes' time from everyone else; and the rest of the
preview, the editor's rules for up to 5 000 records, had not been measured.

Measured on the development tests' set-up (mock data entry API, one process), the rest of the preview was quadratic
in the records of one key: each record's warnings (`safety.check()`, [ADR 0022](0022-answering-level.md) §2.5) went
through every other record of its key, the key's records after the import were rebuilt record by record, and the
stored record was looked up by going through the key's records. Every message of a default link that the key's
other records do not share (`default.sharedMismatch`) named every other record of the key.

| File | Before | After |
|---|---|---|
| 5 000 records of 5 000 keys | 0.7 s | 0.7 s |
| 5 000 new batch records of one key | 93 s | 0.6 s |
| 1 000 records of a key of 1 000 stored records, each with another default link | 17 s and 1.5 GB | — |
| 5 000 such records of a key of 5 000 | (out of memory: 25 million entries in the answer) | 1.3 s and about 220 MB |

A request of a minute and a half also outlives the proxy, which answers 504 after 60 seconds while the portal goes on
working. The Resolution tab's count of batch records lacking a safety link (`safety.lacking()`) had the same cost.

## 2. Decision

1. **A key's records read once.** `safety.KeyRecords` reads the records of one key once: their qualifiers in path
   order, indexed by qualifier set and by folded batch or serial value (`fold()`), with the records that name a batch,
   serial number or TPX. `check()` takes it in place of the list (a list still works: it builds one) and looks up the
   records a request walks up to (the subsets of the qualifiers the request carries), the near duplicates of a value
   and the qualified records. The warnings, and their order, are those of the earlier reading. The preview builds one
   per key, after the file's records are laid over the stored ones; `lacking()` one per key.
2. **Records looked up by their qualifier set.** The preview keeps the key's records before and after the import in
   dictionaries keyed by the qualifier set (`_qualifier_set()`, the comparison of `gs1.qualifiers_match()`), so the
   stored record of a file's record and the key's records after the import are found without going through the key.
3. **The other records a message names.** `default.sharedMismatch`, in the preview and in the editor's save, names the
   first ten other records (`SHOWN_ENTRIES`) and then *and N more* (`describe_entries()`, an entry of kind `more`; the
   text `entry.more` in every language, its number written with the locale's digit grouping).
4. **The preview in turn.** `import_preview()` runs in `preview_turn()`: the organisation's turn (one preview at a time
   per organisation, the operator's scope counting as one), then one of the installation's slots
   (`PORTAL_IMPORT_PREVIEWS`, 2 by default, every replica together; 0 for no limit; a value that is not a whole number,
   or negative, gives 2 with a warning). Both are locks of `store.lock()` shared by every replica; a preview waits up
   to 10 seconds (`PREVIEW_WAIT`) for them, then is answered **422 `import.busy`** (*other imports are being checked;
   try again in a few seconds*, in every language), with no job prepared. A turn older than two minutes
   (`PREVIEW_HOLD`) belongs to a process that died and is broken. The file is decoded before the turn is taken; the
   turn is given back when the preview ends, whatever its outcome.

## 3. Consequences

- A preview of the largest file takes about a second whatever the shape of its records, and the default allows two at
  once: the portal's two processes (the standard `PORTAL_SERVICE_PROCESSES`) are never both taken by previews, and one
  organisation never holds more than one of them.
- An editor who previews while another editor of the organisation (or two of other organisations) is previewing waits
  up to ten seconds and may be told to try again; at a second or so per preview, a wait is rare. An installation that
  runs more portal processes can raise `PORTAL_IMPORT_PREVIEWS`.
- The message of a default conflict names at most ten records; the editor's panel of the key's other records
  (*Other records of this identifier*) still lists them all.
- Not changed: the preview still holds the file and its report in the web process (bounded by ADR 0032); up to
  32 MB of text in one cell is still read before the header check (F-014's second residual).

## 4. Checks

`test_safety_warnings` (the warnings with a key's records indexed equal those of the earlier reading, in order, for
2 300 random records of 300 keys — every kind of walk-up, product-level and near-duplicate warning among them — and
`lacking()` the same; a preview of 1 500 batch records of one key, and the Resolution tab's count of as many, read each
record's qualifiers a few times rather than once per other record) and `test_jobs` (the setting's values; the
organisation's turn taken: `import.busy`, no job, the other's turn left alone; the two slots taken: `import.busy`, the
organisation's turn given back; no limit with 0; a third slot; one slot free; turns of a process that died broken;
a preview that fails gives back its turn; two previews of one organisation at once: one runs, one is told
`import.busy`; a default conflict on a key of 15 records names ten and *and 5 more*, without the record itself, in
the preview and in the editor's save). 12 mutations, all caught; a thirteenth, on a condition that could never
change the result, showed the condition redundant, and it was removed.
