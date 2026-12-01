# ADR 0065 — Static analysis of the Python code and the shell scripts

| | |
|---|---|
| Status | **Accepted** (30 November 2026) |
| Backlog item | 10.1, the security assessment ([ADR 0020](0020-security-assessment.md)); gap G-18 and threat T-I5 of the [threat model](../threat-model.md); the sixth residual of finding F-015 ([ADR 0033](0033-supply-chain.md)) |
| Decided by | the owner's standing instruction for the assessment's residuals (every residual, one per delivery, in the proposed order), the owner away: the recommended option taken — Bandit for the Python code and ShellCheck for the shell scripts, from the tests' lock by hash, run by a development test program in the `install` group (so on every push in the CI and before every push in the sandbox), failing on any finding; the findings fixed or accepted in the code, each with the check it silences and a reason. Not taken: GitHub's CodeQL (a third-party action with write access to the repository's security events, results outside the tests and not runnable in the sandbox); Semgrep (a larger rule set to triage for the same Python, and its registry rules fetched at run time) |
| Amends | [ADR 0033](0033-supply-chain.md) (its residual *no static analysis*) |

## 1. Context

The assessment reviewed the code by hand (ADR 0020). Nothing kept looking for the classes of mistake a tool finds
mechanically — a shell command built from text, a weak hash used for protection, an XML parser open to entity
attacks, an `assert` that disappears under `python -O`, an unquoted variable in an installer that runs as root — and
nothing would find them in code written after the review.

A first run of Bandit 1.9.4 over the services' and the portal's Python code found 35 items: one SHA-1 (a grouping key
of the request log, not a protection), four `assert`s that guard internal arguments, one XML parse (GS1's list of
company prefixes, uploaded by a server administrator), two development servers bound to every address inside their
containers, the subprocess calls of the toolkit and of `git` (argument lists, no shell), and seventeen *hard-coded
passwords* that are the public example values the services refuse, or words of the GS1 syntax. ShellCheck 0.11.0 over
the thirteen shell scripts found eighteen: `A && B || C` used as *if both, else*, a prefix used unquoted inside a
pattern, one variable never used, one array taken for a string across two functions, and intended constructs
(a list split on purpose, literal `$1` in single quotes, `ls` to sort by time).

## 2. Decision

1. **Two tools, by hash.** Bandit (`bandit==1.9.4`) and ShellCheck (`shellcheck-py==0.11.0.1`, a wheel that carries the
   ShellCheck 0.11.0 binary) in `dev-tests/requirements.in`, locked with their hashes in `dev-tests/requirements.txt`
   like every test tool (ADR 0033): the CI's runners and the cloud sessions install the same files.
2. **A test program.** `dev-tests/install/test_static_analysis.py` (group `install`) runs Bandit over every tracked
   Python file but the test programs (90 files today: the resolver, the data entry API, the portal and its tools, the
   supply-chain scripts, the official project's helper scripts) and ShellCheck, down to the `info` level, over every
   tracked shell script (`*.sh` and files whose first line names bash or sh). Any finding fails it, whatever its
   severity: a new finding is fixed or accepted in the same delivery.
3. **Accepted in the code, with a reason.** A finding accepted stays beside the code it concerns:
   `# nosec B<nnn>  # <reason>` and `# shellcheck disable=SC<nnnn>  # <reason>`. The program fails on a bare `# nosec`
   or a directive without a reason, and on more than 30 accepted Bandit lines.
4. **What was fixed.** The SHA-1 of the request log's grouping key says `usedforsecurity=False`; the four `assert`s
   are explicit `ValueError`s; `A && B || C` is `{ A && B; } || C`; the prefix inside `${site##*/"$SITE_PREFIX"}` is
   quoted; the unused variable is gone; the installer's check of the portal's address names its array `host_header`.
   What was accepted, each with its reason: the example values (refused, never used), the syntax words, the XML parse
   (an administrator's upload, size-limited; ElementTree resolves no external entity and expat refuses entity
   expansion attacks), the subprocess calls, the development servers, closing a reader being replaced, and the
   intended shell constructs.

## 3. Consequences

- A pattern of the kinds above in new or changed code fails the development tests, on the push and before it.
- An accepted finding is visible where it is, with its reason; a reviewer sees it in the diff.
- The rules are Bandit's and ShellCheck's defaults: this is not a review of the logic, and JavaScript (the portal's
  front end, the toolkit) is not analysed.
- Updating either tool is a change of the lock (`dev-tests/lock-dependencies.sh`), after which new rules may need the
  same treatment.

## 4. Checks

`test_static_analysis` (13 checks): the scopes; the tools are the lock's versions; no Bandit finding and every file
read; no ShellCheck finding; every accepted finding named and explained; at most 30 accepted lines; the tools can fail
(a shell command built from text reported as B602, an unquoted argument as SC2086; a bare `# nosec` told apart from an
explained one). 7 mutations, all caught.
