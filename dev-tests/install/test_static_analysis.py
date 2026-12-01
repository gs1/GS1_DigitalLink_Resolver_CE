#!/usr/bin/env python3
"""
Development test: static analysis of the code (gap G-18 of the threat model; finding F-015's sixth residual;
Documentation/adr/0065-static-analysis.md).

Checks, from the repository's files:
  * Bandit (Python): every Python file of the services, the portal, their tools and the supply-chain scripts (the test
    programs left out) analysed, with no finding of any severity; Bandit reads every file;
  * ShellCheck (shell): every shell script the repository tracks (*.sh and files whose first line names bash or sh),
    with no finding down to the "info" level;
  * every finding accepted in the code says which check it silences and why: "# nosec B<nnn>  # <reason>" and
    "# shellcheck disable=SC<nnnn>  # <reason>"; a bare "# nosec" or a directive without a reason fails;
  * the tools work: a made-up file with a shell command built from text, and a script with an unquoted argument,
    are reported (so a silent tool cannot pass as a clean code base); the tools are the versions of the tests' lock.

Requirements: the packages of dev-tests/requirements.txt (bandit, shellcheck-py), git.
Run from anywhere:  python dev-tests/install/test_static_analysis.py
Exits with status 1 on any failure.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LOCK = "dev-tests/requirements.txt"
# Test programs are not analysed: they assert, start processes and hold made-up passwords by design
EXCLUDED = re.compile(r"^(dev-tests/|tests/|.*/tests/)")
NOSEC = re.compile(r"#\s*nosec\b(.*)$")
NOSEC_OK = re.compile(r"#\s*nosec (B\d{3})( B\d{3})*  # \S")
DIRECTIVE = re.compile(r"#\s*shellcheck\s+disable=(.*)$")
DIRECTIVE_OK = re.compile(r"#\s*shellcheck disable=SC\d{4}(,SC\d{4})*  # \S")
results: list[tuple[bool, str]] = []


def check(condition, label: str, detail=None) -> None:
    results.append((bool(condition), label))
    print(("PASS " if condition else "FAIL ") + label + ("" if condition or detail is None else f"  → {detail}"))


def tracked() -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()


def python_files() -> list[str]:
    return sorted(p for p in tracked() if p.endswith(".py") and not EXCLUDED.match(p))


def shell_files() -> list[str]:
    found = []
    for path in tracked():
        if path.endswith(".sh"):
            found.append(path)
            continue
        try:
            with open(REPO / path, "rb") as handle:
                first = handle.readline(80)
        except OSError:
            continue
        if re.match(rb"#!\s*/(usr/)?(bin/)?(env\s+)?(ba)?sh\b", first):
            found.append(path)
    return sorted(set(found))


def bandit(paths: list[str], cwd: Path = REPO) -> dict:
    run = subprocess.run([sys.executable, "-m", "bandit", "-q", "-f", "json", *paths], cwd=cwd,
                         capture_output=True, text=True, timeout=600)
    return json.loads(run.stdout or "{}")


def shellcheck(paths: list[str], cwd: Path = REPO) -> list[dict]:
    run = subprocess.run([shutil.which("shellcheck") or "shellcheck", "-S", "info", "-f", "json", *paths], cwd=cwd,
                         capture_output=True, text=True, timeout=600)
    return json.loads(run.stdout or "[]")


def unexplained(paths: list[str], marker: re.Pattern, good: re.Pattern) -> list[str]:
    """The lines of paths that silence a check without naming it and saying why."""
    bad = []
    for path in paths:
        for number, line in enumerate((REPO / path).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if marker.search(line) and not good.search(line):
                bad.append(f"{path}:{number}: {line.strip()[:100]}")
    return bad


def locked_version(name: str) -> str:
    m = re.search(rf"^{re.escape(name)}==([^\s\\]+)", (REPO / LOCK).read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


MADE_UP_ANSWERS = """\
import sys
import traceback
from flask import abort

app = None


def named(x):
    try:
        x()
    except ValueError as e:
        return {"error": str(e)}                              # 1: the name the handler binds


def derived(x):
    try:
        x()
    except ValueError as e:
        detail = "failed: " + str(e)
        text = detail.upper()
        return {"error": text}                                # 2: a name taken from it, twice over


def unnamed(x):
    try:
        x()
    except Exception:
        return traceback.format_exc()                         # 3: a traceback in a handler without a name


def info(x):
    try:
        x()
    except Exception:
        abort(500, str(sys.exc_info()[1]))                    # 4: sys.exc_info() through abort()


def raised(x):
    try:
        x()
    except KeyError as e:
        raise RuntimeError(f"missing {e}")                    # 5: a new exception carrying its text


def fine(x):
    try:
        x()
    except ValueError as e:
        return {"error": type(e).__name__, "code": e.code}    # the class and the code: not its text
    except KeyError:
        raise                                                 # raised again as it is
    except TypeError as e:
        raise e
    except OSError as e:
        return {"error": str(e)}  # own message
    except IndexError as e:
        # log only: the caller logs it
        return report(e)


@app.get("/a")
def route(x):
    try:
        x()
    except ValueError as e:
        return {"error": str(e)}                              # 6: in a route, the only kind read with routes_only
"""


def exception_rule_checks() -> None:
    """The rule against answers built from an exception's text (finding U-006, ADR 0050 §2.5): dev-tests/
    exception_answers.py over the resolver, the data entry API and the portal's routes, and a made-up file showing
    what it finds and what it leaves."""
    sys.path.insert(0, str(REPO / "dev-tests"))
    import exception_answers
    found = {folder: exception_answers.findings(str(REPO / folder), folder == "portal")
             for folder in ("web_server/src", "data_entry_server/src", "portal")}
    check(not any(found.values()), "no answer built from an exception's text in the resolver, the data entry API or "
          "the portal's routes (a return, abort() or raise using it, a name taken from it, a traceback)", found)
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "made_up.py").write_text(MADE_UP_ANSWERS)
        lines = MADE_UP_ANSWERS.splitlines()
        marked = {f"made_up.py:{n}": lines[n - 1].split("# ")[1][0] for n in range(1, len(lines) + 1)
                  if re.search(r"# \d:", lines[n - 1])}
        every = exception_answers.findings(tmp)
        check(len(marked) == 6 and sorted(every) == sorted(marked),
              "the rule can fail: in a made-up file it finds the exception's name, a name taken from it, a traceback in "
              "a handler without a name, sys.exc_info() through abort(), a new exception carrying its text and a "
              "route's answer, and leaves the class name, the code, a bare raise, '# own message' and '# log only'",
              (every, marked))
        routes = exception_answers.findings(tmp, routes_only=True)
        check(routes == [k for k, v in marked.items() if v == "6"],
              "…and with routes only (the portal) it reads the routes' handlers alone", routes)


def main() -> int:
    py, sh = python_files(), shell_files()
    check(len(py) >= 80 and {"portal/app.py", "web_server/src/web_logic.py", "data_entry_server/src/data_entry_logic.py",
                             ".github/supply-chain/audit.py", "portal/tools/gen_api_reference.py"} <= set(py)
          and not any(p.startswith("dev-tests/") for p in py),
          f"Bandit's scope: the services', the portal's, its tools' and the supply chain's Python files ({len(py)}), "
          "not the test programs", len(py))
    check({"scripts/install.sh", ".claude/hooks/session-start.sh", "portal/tools/build-syntax-engine.sh",
           "frontend_proxy_server/api-access.sh", "dev-tests/install/test_install.sh"} <= set(sh),
          f"ShellCheck's scope: every shell script the repository tracks ({len(sh)})", sh)

    version = subprocess.run([sys.executable, "-m", "bandit", "--version"], capture_output=True, text=True).stdout
    check(locked_version("bandit") and re.search(rf"\b{re.escape(locked_version('bandit'))}\b", version),
          f"Bandit is the release of the tests' lock ({locked_version('bandit')})", version.splitlines()[:1])
    sc = subprocess.run([shutil.which("shellcheck") or "shellcheck", "--version"], capture_output=True, text=True).stdout
    wheel = locked_version("shellcheck-py")
    check(wheel and f"version: {'.'.join(wheel.split('.')[:3])}" in sc,
          f"ShellCheck is the release of the tests' lock (shellcheck-py {wheel})", sc.splitlines()[1:2])

    report = bandit(py)
    findings = [f'{r["filename"]}:{r["line_number"]} {r["test_id"]} {r["issue_severity"]} {r["issue_text"]}'
                for r in report.get("results", [])]
    check(report.get("results") == [] and not report.get("errors"),
          "Bandit: no finding of any severity in the Python code, and every file read", findings or report.get("errors"))
    scanned = report.get("metrics", {}).get("_totals", {}).get("loc", 0)
    check(scanned > 15000, f"…Bandit read the code ({scanned} lines)", scanned)
    found = [f'{f["file"]}:{f["line"]} SC{f["code"]} {f["level"]} {f["message"]}' for f in shellcheck(sh)]
    check(found == [], "ShellCheck: no finding down to the 'info' level in the shell scripts", found)

    check(not unexplained(py, NOSEC, NOSEC_OK), "every '# nosec' names the checks it silences and says why "
          "('# nosec B<nnn>  # <reason>')", unexplained(py, NOSEC, NOSEC_OK))
    check(not unexplained(sh, DIRECTIVE, DIRECTIVE_OK), "every '# shellcheck disable=' names the checks and says why "
          "('# shellcheck disable=SC<nnnn>  # <reason>')", unexplained(sh, DIRECTIVE, DIRECTIVE_OK))
    accepted = sum(1 for p in py for line in (REPO / p).read_text(encoding="utf-8").splitlines() if NOSEC.search(line))
    check(accepted <= 30, f"…accepted Bandit findings few and reviewed ({accepted} lines, at most 30)", accepted)

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "bad.py").write_text("import subprocess\n\ndef run(name):\n"
                                     "    return subprocess.call('ls ' + name, shell=True)\n")
        (base / "silenced.py").write_text("password = 'x'  # nosec\n")
        (base / "bad.sh").write_text("#!/bin/bash\nrm $1\n")
        made_up = bandit(["bad.py"], cwd=base).get("results", [])
        check(any(r["test_id"] == "B602" and r["issue_severity"] == "HIGH" for r in made_up),
              "the check can fail: Bandit reports a shell command built from text (B602, high)",
              [r["test_id"] for r in made_up])
        check(any(f["code"] == 2086 for f in shellcheck(["bad.sh"], cwd=base)),
              "…and ShellCheck an unquoted argument (SC2086)")
        bare = NOSEC.search("password = 'x'  # nosec") and not NOSEC_OK.search("password = 'x'  # nosec")
        check(bare and not DIRECTIVE_OK.search("# shellcheck disable=SC2086")
              and NOSEC_OK.search("x = 1  # nosec B105  # a reason")
              and DIRECTIVE_OK.search("# shellcheck disable=SC2086,SC2016  # a reason"),
              "…and a bare '# nosec' or a directive without a reason is told apart from an explained one")

    exception_rule_checks()

    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
