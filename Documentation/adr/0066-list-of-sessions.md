# ADR 0066 — The list of one's sessions, and signing out everywhere else

| | |
|---|---|
| Status | **Accepted** (1 December 2026) |
| Backlog item | 10.1, the security assessment ([ADR 0020](0020-security-assessment.md)); gap G-14 and threat T-A3 of the [threat model](../threat-model.md); the residual of finding F-016 ([ADR 0034](0034-session-records.md)) |
| Decided by | the owner's standing instruction for the assessment's residuals (every residual, one per delivery, in the proposed order), the owner away: the recommended option of the mock-ups taken — a section *Your sessions* in the Options dialog, under the password and the e-mail preferences, listing the account's open sessions (browser and system, how and when each was opened, its last use, this browser marked), with a button to sign out of any other one and one to sign out of every other session. Not taken: a screen of its own in the menu (one more page for a list most people read once, away from the password it goes with); the address each session was opened from (personal data kept for as long as the session, and misleading behind proxies and mobile networks) |
| Amends | [ADR 0034](0034-session-records.md) (§2.6, *what is not done*: the list and the button) |

## 1. Context

Since ADR 0034 every sign-in opens a record in the portal's `sessions` collection, and ending the record ends the
session for every copy of its cookie. The records were ended by events the user does not choose for this (signing
out in that browser, a password change, an administrator's action). A user who suspected that a session had been left
open on another computer, or whose cookie had been copied, could only change the password: there was no way to see the
open sessions, nor to end one without choosing a new password (gap G-14).

## 2. Decision

### 2.1 What a record keeps

`sessions.open_record()` also stores the browser and the system the sign-in was made with, read from the request's
`User-Agent` by `sessions.agent()`: one name from a short fixed list each (`edge`, `opera`, `samsung`, `firefox`,
`chrome`, `safari`; `ios`, `android`, `chromeos`, `windows`, `macos`, `linux`), most specific first (Edge's and Opera's
User-Agents also name Chrome and Safari), or `other`. Neither the User-Agent itself nor the address is kept: the names
are enough to tell one's sessions apart, and say nothing a person did not already know. Records opened before this
version have neither field and are listed as an unknown browser.

### 2.2 Naming a session

A session is named on the list by the first 16 hexadecimal characters of its record's key (the SHA-256 of the
cookie's id, ADR 0034 §2.1): `sessions.ref()`. The cookie's id never leaves the cookie and the whole digest is not
shown. A name is accepted only as 16 lowercase hexadecimal characters (`sessions.REF_PATTERN`), so it cannot carry a
pattern into the query, and it is looked up among the signed-in user's own records only: another user's session cannot
be named, listed or ended, and a name that matches nothing is answered as unknown.

### 2.3 Routes

| Route | Does | Answer |
|---|---|---|
| `GET /portal/api/sessions` | the signed-in user's open sessions (`sessions.list_user()`), this browser's first, then the most recently used | `{"sessions": [{"id", "via", "browser", "system", "created", "seen", "current"}]}` |
| `DELETE /portal/api/sessions/<ref>` | ends one other session of the user (`sessions.end_ref()`) | `sessions.ended`; 404 `sessions.unknown`; 400 `sessions.isCurrent` for this browser's own session, which *Sign out* ends |
| `POST /portal/api/sessions/end-others` | ends every session of the user but this browser's (`sessions.end_user(keep=…)`) | `sessions.endedOthers` with `count` |

The routes need a session and, as every write, the portal's origin. They are not part of the organisations' API
(`/portal/api/v1`): an API key has no session. Ending a session writes `sessions-end` in the journal, with how many
sessions it ended, in the trail of the user's organisation and in the *session* retention category (with sign-ins and
sign-outs); the audit log says the same.

### 2.4 The page

The Options dialog (user menu → *Options*) gets a third section, *Your sessions*, loaded each time the dialog opens:
one line per session with an icon (a phone for iOS and Android), *Firefox on Windows*, how the user signed in
(password or the organisation's account), when and the last use (to the minute: a record is renewed at most once a
minute, ADR 0034 §2.4); this browser's line is marked *This browser* and has no button. *Sign out* on another line ends
it; *Sign out of every other session* ends them all and says how many. The texts are in the twelve languages.

### 2.5 What is not done

- No shorter limits for administrators (G-14 keeps that part).
- No list of another user's sessions for administrators: disabling the account or resetting its password already ends
  them all (ADR 0034 §2.3).
- No e-mail when a session is ended: the user did it.
- The records are still not bound to the address or the browser: a copied cookie works from anywhere until it is
  ended (now also from the list) or reaches its limits.

## 3. Consequences

- A user who sees a session they do not recognise ends it at once, or every other one, without changing the password.
- Two short fields more per record; one read of the user's records each time the Options dialog opens.
- Tests: `dev-tests/portal/test_session.py`, section *the list of one's sessions* (server) and the Options dialog in
  Chromium; `test_malformed.py` sends malformed requests to the new routes with the others.
