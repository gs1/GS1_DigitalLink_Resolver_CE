#!/usr/bin/env python3
"""
Development test for the deployment of several replicas (item 2.3, step 4 of ADR 0001).

Checks, without Docker:
  * docker-compose.yml through "docker compose config": the four stateless services (web-service,
    data-entry-service, portal-service, portal-worker) have no fixed container_name and take their number
    of replicas (*_REPLICAS) and of server processes (*_PROCESSES → WEB_CONCURRENCY) from .env, with the
    defaults 1 and 2; the database and the proxy stay single and keep their names; a bad value is refused;
  * the proxy: an nginx image that supports "resolve" in upstream blocks, and every proxy_pass of
    nginx.conf going to an upstream whose servers are looked up again in Docker's DNS;
  * the servers: each Dockerfile's CMD (gunicorn) started here as the image would start it, with the bind
    address changed to a free local port: it runs WEB_CONCURRENCY processes, answers, logs the request,
    and stops cleanly on SIGTERM within Docker's stop period;
  * the portal's fallback session key (secret.key, when PORTAL_SECRET_KEY is not set): processes starting
    at the same moment all end up with the same, complete key;
  * the example secrets of .env.example (ADR 0021): the data entry API and the portal refuse to start with the example
    token or the portal's example database password while FQDN names a real host, naming the setting; the data entry
    API and the resolver warn about MongoDB's example password and start; they start with the examples on localhost
    and with values of their own; the three copies of example_secrets.py are the same file; the resolver and the data
    entry API connect as their own database users (ADR 0030), refuse the example passwords of those users on a real
    domain and never log a password;
  * one GS1 Barcode Syntax Engine release (ADR 0003): written once in docker-compose.yml, given to every image
    that checks GS1 data as a build argument, used by their Dockerfiles, the portal's build script and the
    CI set-up action without a release of their own, and the one portal/gs1_dictionary.json was made from;
  * the daily backup (scripts/resolver-backup.sh) with a stand-in "docker": mongodump is given only options
    mongodump has (--nsExclude is mongorestore's: the backup failed on a server with it), a failed dump says
    ERROR, exits with status 1 and leaves no partial file, a good one writes the archive and says OK; every archive
    encrypted with age as it is written (ADR 0044), the key made at the first run, BACKUP_RECIPIENTS, age missing,
    BACKUP_ENCRYPTION=off; the restore rehearsal decrypting with BACKUP_KEY_FILE; rotate-secrets.sh data;
  * the GeoIP database's monthly update (scripts/geoip-update.sh) with a stand-in "curl": the month's DB-IP file, or the
    previous month's, or GEOIP_URL from .env (never printed with its query string), gzip-compressed or not, checked
    and put in place in one step; a download that is not an MMDB keeps the old file, says ERROR and exits 1; and the
    resolver's container mounts the folder read only;
  * the upgrade of an official installation (scripts/upgrade-from-official.sh) with a stand-in "docker" and local
    repositories: a backup before anything changes, the branch switched in place, the credentials kept, the records
    compared, and refusals that change nothing;
  * only the resolver on an organisation's domain (ADR 0045): custom-domains.sh's rule file and its include in every
    organisation's site, sites written before given it, a site nginx refuses put back; through a real nginx, the
    portal's addresses redirected to the installation's name, the data entry API refused, codes passed on;
  * the portal image's files: the portal server is started from a folder assembled by the COPY instructions
    of portal/Dockerfile (not from the source folder), and every module and data file of portal/ is in it,
    so a file left out of the image fails here rather than on a server.

Requirements: COMPOSE_BIN (a Docker Compose v2 binary), the Python packages of the three services
(gunicorn among them), mongomock. The resolver's servers run without MongoDB here: only answers that need
no database are requested.
Run from anywhere:  python dev-tests/install/test_deploy.py
Exits with status 1 on any failure.
"""
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMPOSE = os.environ.get("COMPOSE_BIN") or shutil.which("docker-compose") or ""
SCALABLE = ("web-service", "data-entry-service", "portal-service", "portal-worker")
REPLICA_KEYS = {"web-service": "WEB_SERVICE_REPLICAS", "data-entry-service": "DATA_ENTRY_SERVICE_REPLICAS",
                "portal-service": "PORTAL_SERVICE_REPLICAS", "portal-worker": "PORTAL_WORKER_REPLICAS"}
PROCESS_KEYS = {"web-service": "WEB_SERVICE_PROCESSES", "data-entry-service": "DATA_ENTRY_SERVICE_PROCESSES",
                "portal-service": "PORTAL_SERVICE_PROCESSES"}
STOP_PERIOD = 10                     # seconds Docker waits after SIGTERM before SIGKILL (Compose default)

results: list[tuple[bool, str]] = []


def check(condition, label: str, detail=None) -> None:
    results.append((bool(condition), label))
    print(("PASS " if condition else "FAIL ") + label + ("" if condition or detail is None else f" — {detail}"))


# --------------------------------------------------------------------------- the daily backup
# Options of mongodump (MongoDB Database Tools 100.x, "mongodump --help"); --nsInclude/--nsExclude/--nsFrom/--nsTo are
# mongorestore's only.
MONGODUMP_OPTIONS = {"-h", "--host", "--port", "--uri", "-u", "--username", "-p", "--password",
                     "--authenticationDatabase", "--authenticationMechanism", "--awsSessionToken", "--gssapiServiceName",
                     "--gssapiHostName", "--ssl", "--tls", "--sslCAFile", "--tlsCAFile", "--sslPEMKeyFile",
                     "--tlsCertificateKeyFile", "-d", "--db", "-c", "--collection", "-q", "--query", "--queryFile",
                     "--readPreference", "--forceTableScan", "--gzip", "-o", "--out", "--archive", "--oplog",
                     "--dumpDbUsersAndRoles", "--excludeCollection", "--excludeCollectionsWithPrefix", "-j",
                     "--numParallelCollections", "--viewsAsCollections", "-v", "--verbose", "--quiet", "--config",
                     "--compressors"}


def backup_checks() -> None:
    script = REPO / "scripts" / "resolver-backup.sh"
    text = script.read_text()
    found = re.search(r"'(mongodump [^']*)'", text)
    command = found.group(1) if found else ""
    options = {word.split("=", 1)[0] for word in shlex.split(command.replace('"$', '"X'))[1:] if word.startswith("-")}
    check(command and options <= MONGODUMP_OPTIONS,
          "backup: mongodump is given only options mongodump has", sorted(options - MONGODUMP_OPTIONS))
    # the JavaScript the result's record gives mongosh is valid (node checks its syntax; db is mongosh's)
    found = re.search(r'--eval "(.*?)"\'', text, re.S)
    script_js = found.group(1).replace('\\"', '"') if found else ""
    node = shutil.which("node")
    if node and script_js:
        js = Path(tempfile.mkdtemp()) / "record.js"
        js.write_text("const db = {settings: {findOne() {}, replaceOne() {}}};\n" + script_js)
        syntax = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        check(syntax.returncode == 0 and "backup.last" in script_js, "backup: the record's mongosh script is valid JavaScript",
              syntax.stderr[-300:])
        # run with a stand-in db: the field "encrypted" from BACKUP_ENCRYPTED (ADR 0044 §2.3)
        seen = {}
        for given in ("1", "0", ""):
            runner = js.parent / "record-run.js"
            runner.write_text("let written = null;\nconst db = {settings: {findOne() { return null; }, "
                              "replaceOne(q, doc) { written = doc; }}};\n" + script_js
                              + "\nconsole.log(JSON.stringify(written.value.encrypted));\n")
            out = subprocess.run([node, str(runner)], capture_output=True, text=True,
                                 env={**os.environ, "BACKUP_OK": "1", "BACKUP_ENCRYPTED": given})
            seen[given] = out.stdout.strip()
        check(seen == {"1": "true", "0": "false", "": "null"},
              "backup: the record's field encrypted is true, false, or null when the script gives none", seen)
    else:
        check(bool(script_js), "backup: the record's mongosh script is found", text[-300:])
    for outcome, docker in (("fails", 'echo "error parsing command line options" >&2; exit 2'),
                            ("works", 'printf "ARCHIVE-BYTES"')):
        work = Path(tempfile.mkdtemp(prefix="backup-test-"))
        bin_dir, backups = work / "bin", work / "backups"
        bin_dir.mkdir()
        stand_in = bin_dir / "docker"
        # "docker compose exec …" dumps (or fails); "docker compose ps" lists no running portal
        # "docker compose exec … mongosh" records the result: its arguments are kept in a file (the result's record
        # fails in the first run, which must not change the backup's outcome)
        recorded = work / "recorded"
        record = f'echo "$*" >> {recorded}; ' + ("exit 1" if outcome == "fails" else "exit 0")
        stand_in.write_text("#!/bin/sh\ncase \"$*\" in *mongosh*) " + record + " ;; *mongodump*) " + docker
                            + " ;; *) exit 0 ;; esac\n")
        stand_in.chmod(0o755)
        run = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                                  "RESOLVER_DIR": str(work), "BACKUP_DIR": str(backups),
                                  "BACKUP_KEY_FILE": str(work / "backup.key")})
        left = sorted(p.name for p in backups.iterdir()) if backups.exists() else []
        if outcome == "fails":
            check(run.returncode == 1 and "ERROR: database backup failed" in run.stdout and not left,
                  "backup: a failed dump says ERROR, exits 1 and leaves no partial file",
                  (run.returncode, run.stdout[-200:], left))
            noted = recorded.read_text() if recorded.exists() else ""
            check("BACKUP_OK=0" in noted and "BACKUP_ERROR=the database dump failed" in noted
                  and "BACKUP_DB=resolver_portal" in noted and "database-service" in noted,
                  "backup: a failure is recorded for the portal's monitoring (ADR 0008)", noted[:300])
            check("WARNING: the result was not recorded" in run.stdout and run.returncode == 1,
                  "backup: a record that cannot be written is only a warning", run.stdout[-200:])
        else:
            archives = [n for n in left if n.endswith(".archive.gz.age")]
            check(run.returncode == 0 and " OK " in run.stdout and len(archives) == 1
                  and decrypt(backups / archives[0], work / "backup.key") == b"ARCHIVE-BYTES"
                  and not any(n.endswith(".tmp") for n in left),
                  "backup: a good dump writes the archive and says OK", (run.returncode, run.stdout[-200:], left))
            noted = recorded.read_text() if recorded.exists() else ""
            check("BACKUP_OK=1" in noted and f"BACKUP_FILE={backups / archives[0]}" in noted if archives else False,
                  "backup: a good run is recorded with its file", noted[:300])
            check("BACKUP_ENCRYPTED=1" in noted and "BACKUP_ERROR= " in noted + " ",
                  "backup: a good run's record says its archives are encrypted (ADR 0044 §2.5)", noted[:400])
        shutil.rmtree(work, ignore_errors=True)


def decrypt(archive: Path, key: Path) -> bytes | None:
    """An age archive decrypted with the identity in key; None when it does not decrypt (ADR 0044)."""
    run = subprocess.run(["age", "-d", "-i", str(key), str(archive)], capture_output=True)
    return run.stdout if run.returncode == 0 else None


def backup_stand_ins(work: Path, dump: str = 'printf "ARCHIVE-BYTES"', portal: bool = True) -> Path:
    """A bin folder with a stand-in docker: mongodump prints the archive's bytes (or fails), the portal is running
    (or not) and its configuration archive is CONFIG-BYTES, mongosh's record is kept in work/recorded."""
    bin_dir = work / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(
        "#!/bin/sh\ncase \"$*\" in *mongosh*) echo \"$*\" >> " + str(work / "recorded") + " ;; *mongodump*) " + dump
        + " ;; *\"ps --status running\"*) " + ("echo portal-service" if portal else "exit 0")
        + " ;; *\"tar -czf\"*) printf CONFIG-BYTES ;; *) exit 0 ;; esac\n")
    (bin_dir / "docker").chmod(0o755)
    return bin_dir


def backup_encryption_checks() -> None:
    """Every archive encrypted with age as it is written (Documentation/adr/0044-encrypted-backups-and-sealed-
    secrets.md): the key file made at the first run, BACKUP_RECIPIENTS, age missing, a recipient age refuses,
    BACKUP_ENCRYPTION=off, the retention of the encrypted names."""
    script = REPO / "scripts" / "resolver-backup.sh"
    if not shutil.which("age") or not shutil.which("age-keygen"):
        check(False, "backup encryption: age and age-keygen are installed (sudo apt-get install age)")
        return

    def run_backup(work: Path, bin_dir: Path, path: str | None = None, **extra) -> subprocess.CompletedProcess:
        env = {**os.environ, "PATH": path or f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work),
               "BACKUP_DIR": str(work / "backups"), "BACKUP_KEY_FILE": str(work / "keys" / "backup.key"), **extra}
        for name in ("BACKUP_COPY_TO", "BACKUP_RECIPIENTS", "BACKUP_ENCRYPTION"):
            if name not in extra:
                env.pop(name, None)
        return subprocess.run([shutil.which("bash"), str(script)], capture_output=True, text=True, timeout=60, env=env)

    def files(work: Path) -> list[str]:
        backups = work / "backups"
        return sorted(p.name for p in backups.iterdir()) if backups.exists() else []

    # the first run: a key made, both archives encrypted to it, nothing in clear on the disk
    work = Path(tempfile.mkdtemp(prefix="backup-age-test-"))
    bin_dir, key = backup_stand_ins(work), work / "keys" / "backup.key"
    first = run_backup(work, bin_dir)
    left = files(work)
    db = [n for n in left if n.startswith("resolver-") and n.endswith(".archive.gz.age")]
    config = [n for n in left if n.startswith("portal-config-") and n.endswith(".tar.gz.age")]
    check(first.returncode == 0 and key.exists() and (key.stat().st_mode & 0o777) == 0o600
          and f"NOTICE: a backup key was created in {key}" in first.stdout and "off this server" in first.stdout,
          "backup encryption: the first run creates the key (mode 600) and says to keep a copy off the server",
          (first.returncode, first.stdout[-300:]))
    check(len(db) == 1 and len(config) == 1 and len(left) == 2,
          "backup encryption: the database's and the configuration's archives are written encrypted (.age), nothing else",
          left)
    raw = b"".join((work / "backups" / n).read_bytes() for n in left)
    check(left and b"ARCHIVE-BYTES" not in raw and b"CONFIG-BYTES" not in raw
          and raw.startswith(b"age-encryption.org/v1"),
          "backup encryption: no archive holds its bytes in clear", raw[:60])
    check(db and decrypt(work / "backups" / db[0], key) == b"ARCHIVE-BYTES"
          and config and decrypt(work / "backups" / config[0], key) == b"CONFIG-BYTES",
          "backup encryption: the key decrypts both archives to what was dumped")
    # a second run keeps the key; a key that is not the file's does not decrypt
    made = key.read_bytes()
    shutil.rmtree(work / "backups")
    second = run_backup(work, bin_dir)
    other = work / "other.key"
    subprocess.run(["age-keygen", "-o", str(other)], capture_output=True)
    left = files(work)
    check(second.returncode == 0 and "NOTICE" not in second.stdout and key.read_bytes() == made
          and left and decrypt(work / "backups" / left[0], key) is not None
          and decrypt(work / "backups" / left[0], other) is None,
          "backup encryption: a later run keeps the key; another key does not decrypt", (second.stdout[-200:], left))
    # BACKUP_RECIPIENTS alone (from .env): no key file made, the archive opens with the recipient's own identity
    shutil.rmtree(work / "backups")
    key.unlink()
    public = subprocess.run(["age-keygen", "-y", str(other)], capture_output=True, text=True).stdout.strip()
    (work / ".env").write_text(f"BACKUP_RECIPIENTS='{public}'\n")
    third = run_backup(work, bin_dir)
    left = files(work)
    check(third.returncode == 0 and not key.exists() and "NOTICE" not in third.stdout
          and left and all(decrypt(work / "backups" / n, other) is not None for n in left),
          "backup encryption: BACKUP_RECIPIENTS in .env encrypts to its keys, with no key file on the server",
          (third.returncode, third.stdout[-200:], left))
    # a recipient age refuses: ERROR, status 1, no file left, the failure recorded
    shutil.rmtree(work / "backups")
    (work / "recorded").unlink(missing_ok=True)
    (work / ".env").write_text("BACKUP_RECIPIENTS='age1notakey'\n")
    bad = run_backup(work, bin_dir)
    noted = (work / "recorded").read_text() if (work / "recorded").exists() else ""
    check(bad.returncode == 1 and "ERROR" in bad.stdout and not files(work) and "BACKUP_OK=0" in noted,
          "backup encryption: an encryption that fails fails the run, leaves no file and is recorded",
          (bad.returncode, bad.stdout[-200:], files(work)))
    (work / ".env").unlink()
    # BACKUP_ENCRYPTION=off: the former archives, with a warning
    shutil.rmtree(work / "backups")
    (work / "recorded").unlink(missing_ok=True)
    off = run_backup(work, bin_dir, BACKUP_ENCRYPTION="off")
    left = files(work)
    check(off.returncode == 0 and "WARNING: BACKUP_ENCRYPTION=off" in off.stdout and not key.exists()
          and any(n.endswith(".archive.gz") for n in left) and not any(n.endswith(".age") for n in left)
          and (work / "backups" / [n for n in left if n.endswith(".archive.gz")][0]).read_text() == "ARCHIVE-BYTES",
          "backup encryption: BACKUP_ENCRYPTION=off writes them unencrypted and warns", (off.stdout[-200:], left))
    noted = (work / "recorded").read_text() if (work / "recorded").exists() else ""
    check("BACKUP_OK=1" in noted and "BACKUP_ENCRYPTED=0" in noted
          and "BACKUP_ERROR=the archives are written unencrypted (BACKUP_ENCRYPTION=off)" in noted,
          "backup encryption: a run with BACKUP_ENCRYPTION=off is recorded as unencrypted, for the portal's alert "
          "(ADR 0044 §2.5)", noted[:400])
    wrong = run_backup(work, bin_dir, BACKUP_ENCRYPTION="gpg")
    check(wrong.returncode == 1 and "BACKUP_ENCRYPTION must be age or off" in wrong.stdout,
          "backup encryption: another BACKUP_ENCRYPTION is refused", wrong.stdout[-200:])
    # age missing: ERROR, status 1, nothing written, recorded (a PATH with only what the script needs before age)
    shutil.rmtree(work / "backups")
    (work / "recorded").unlink(missing_ok=True)
    lean = work / "lean"
    lean.mkdir()
    for tool in ("readlink", "dirname", "mkdir", "chmod", "date", "sed", "tail", "sh", "cat"):
        (lean / tool).symlink_to(shutil.which(tool))
    (lean / "docker").symlink_to(bin_dir / "docker")
    missing = run_backup(work, bin_dir, path=str(lean))
    noted = (work / "recorded").read_text() if (work / "recorded").exists() else ""
    check(missing.returncode == 1 and "ERROR: age is not installed (sudo apt-get install age)" in missing.stdout
          and not files(work) and "BACKUP_OK=0" in noted and "age is not installed" in noted,
          "backup encryption: without age the run fails, writes nothing and is recorded", (missing.stdout[-300:], noted))
    # retention: encrypted archives older than RETENTION_DAYS go, the newer stay
    (work / "backups").mkdir(exist_ok=True)
    old = work / "backups" / "resolver-2026-01-01_0230.archive.gz.age"
    old_config = work / "backups" / "portal-config-2026-01-01_0230.tar.gz.age"
    for f in (old, old_config):
        f.write_text("x")
        os.utime(f, (1, 1))
    kept = run_backup(work, bin_dir)
    check(kept.returncode == 0 and not old.exists() and not old_config.exists() and len(files(work)) == 2,
          "backup encryption: the retention removes encrypted archives too", files(work))
    shutil.rmtree(work, ignore_errors=True)


def backup_copy_checks() -> None:
    """The off-server copy of each run (BACKUP_COPY_TO, item 7.2) with stand-in docker and rsync."""
    script = REPO / "scripts" / "resolver-backup.sh"
    for outcome in ("copied", "copy fails", "from .env", "off"):
        work = Path(tempfile.mkdtemp(prefix="backup-copy-test-"))
        bin_dir, backups, recorded, copied = work / "bin", work / "backups", work / "recorded", work / "rsync"
        bin_dir.mkdir()
        (bin_dir / "docker").write_text("#!/bin/sh\ncase \"$*\" in *mongosh*) echo \"$*\" >> " + str(recorded)
                                        + " ;; *mongodump*) printf ARCHIVE ;; *) exit 0 ;; esac\n")
        (bin_dir / "rsync").write_text(f'#!/bin/sh\necho "$*" >> {copied}\n'
                                       + ("exit 23\n" if outcome == "copy fails" else "exit 0\n"))
        for f in bin_dir.iterdir():
            f.chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work),
               "BACKUP_DIR": str(backups), "BACKUP_KEY_FILE": str(work / "backup.key")}
        env.pop("BACKUP_COPY_TO", None)
        if outcome in ("copied", "copy fails"):
            env["BACKUP_COPY_TO"] = "backup@vault.example.org:/srv/resolver/"
        elif outcome == "from .env":
            (work / ".env").write_text("BACKUP_COPY_TO='/mnt/offsite/resolver'\n")
        run = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60, env=env)
        calls = copied.read_text() if copied.exists() else ""
        noted = recorded.read_text() if recorded.exists() else ""
        archives = sorted(backups.glob("resolver-*.archive.gz.age"))
        if outcome == "copied":
            check(run.returncode == 0 and " OK " in run.stdout and archives and str(archives[0]) in calls
                  and calls.strip().endswith("backup@vault.example.org:/srv/resolver/") and "--chmod=F600" in calls,
                  "backup copy: each run's archive copied to BACKUP_COPY_TO (one slash, files private)",
                  (run.returncode, calls, run.stdout[-200:]))
        elif outcome == "copy fails":
            check(run.returncode == 1 and "ERROR: the off-server copy" in run.stdout and archives
                  and "BACKUP_OK=0" in noted and "BACKUP_ERROR=the off-server copy failed" in noted,
                  "backup copy: a failed copy fails the run, keeps the local archive and is recorded",
                  (run.returncode, run.stdout[-200:], noted[-200:]))
        elif outcome == "from .env":
            check(run.returncode == 0 and calls.strip().endswith("/mnt/offsite/resolver/"),
                  "backup copy: the destination read from .env (cron runs without it in the environment)", calls)
        else:
            check(run.returncode == 0 and not calls, "backup copy: nothing copied without BACKUP_COPY_TO", calls)
        shutil.rmtree(work, ignore_errors=True)


def geoip_checks() -> None:
    """scripts/geoip-update.sh (ADR 0006, section 8) with a stand-in curl that serves an MMDB-like file."""
    script = REPO / "scripts" / "geoip-update.sh"
    marker = b"\xab\xcd\xefMaxMind.com"
    database = b"\0" * 2000 + marker + b"metadata"
    import gzip
    month = time.strftime("%Y-%m", time.gmtime())
    for case in ("this month", "previous month", "GEOIP_URL", "not a database", "nothing"):
        work = Path(tempfile.mkdtemp(prefix="geoip-test-"))
        bin_dir, served, calls = work / "bin", work / "served", work / "calls"
        bin_dir.mkdir()
        served.mkdir()
        (served / "good.gz").write_bytes(gzip.compress(database))
        (served / "plain").write_bytes(database)
        (served / "html").write_bytes(b"<html>" + b"x" * 3000 + b"</html>")
        # curl -fsSL --retry 2 --max-time 900 -o FILE URL: the last argument is the address, the one after -o the file
        rules = {"this month": f'*{month}*) cp {served}/good.gz "$out" ;;',
                 "previous month": f'*{month}*) exit 22 ;; *dbip-city-lite-*) cp {served}/good.gz "$out" ;;',
                 "GEOIP_URL": f'*geolite.example.org*) cp {served}/plain "$out" ;;',
                 "not a database": f'*) cp {served}/html "$out" ;;',
                 "nothing": ''}[case]
        (bin_dir / "curl").write_text('#!/bin/bash\nout=""; prev=""\nfor a in "$@"; do [[ $prev == -o ]] && out=$a; '
                                      f'prev=$a; done\necho "${{@: -1}}" >> {calls}\ncase "${{@: -1}}" in {rules} '
                                      '*) exit 22 ;; esac\n')
        (bin_dir / "curl").chmod(0o755)
        target = work / "geoip" / "dbip-city-lite.mmdb"
        target.parent.mkdir()
        target.write_bytes(b"OLD")
        if case == "GEOIP_URL":
            (work / ".env").write_text("GEOIP_URL='https://geolite.example.org/City.mmdb?license_key=SECRET42'\n")
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work),
               "GEOIP_MIN_BYTES": "1000"}
        env.pop("GEOIP_URL", None)
        run = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60, env=env)
        asked = calls.read_text().split() if calls.exists() else []
        leftovers = [p.name for p in target.parent.iterdir() if p.name != target.name]
        if case in ("this month", "previous month", "GEOIP_URL"):
            check(run.returncode == 0 and " OK: " in run.stdout and target.read_bytes() == database and not leftovers
                  and oct(target.stat().st_mode & 0o777) == "0o644",
                  f"GeoIP update ({case}): the file checked, put in place readable by the resolver, nothing left behind",
                  (run.returncode, run.stdout[-300:], leftovers))
        if case == "this month":
            check(asked == [f"https://download.db-ip.com/free/dbip-city-lite-{month}.mmdb.gz"],
                  "GeoIP update: DB-IP's City Lite of the month by default", asked)
        elif case == "previous month":
            check(len(asked) == 2 and month in asked[0] and month not in asked[1] and "dbip-city-lite-" in asked[1],
                  "GeoIP update: the previous month's while the month's is not out", asked)
        elif case == "GEOIP_URL":
            check(asked == ["https://geolite.example.org/City.mmdb?license_key=SECRET42"]
                  and "SECRET42" not in run.stdout + run.stderr,
                  "GeoIP update: GEOIP_URL from .env (a file not compressed), its query string never printed",
                  (asked, run.stdout[-200:]))
        else:
            check(run.returncode == 1 and "ERROR" in run.stdout and target.read_bytes() == b"OLD" and not leftovers,
                  f"GeoIP update ({case}): ERROR, status 1, the old file kept, nothing left behind",
                  (run.returncode, run.stdout[-300:], leftovers))
        shutil.rmtree(work, ignore_errors=True)
    cron = (REPO / "scripts" / "geoip-update.cron").read_text()
    check(re.search(r"^\d+ \d+ \d+ \* \* root REPOSITORY/scripts/geoip-update\.sh ", cron, re.M),
          "GeoIP update: scheduled monthly as root by its cron file", cron[-200:])
    compose = (REPO / "docker-compose.yml").read_text()
    web = compose.split("  web-service:", 1)[1].split("\n  portal-db-init:", 1)[0]
    check("- ./geoip:/geoip:ro" in web, "GeoIP update: the resolver mounts the folder read only", web[-400:])
    env_example = (REPO / ".env.example").read_text()
    check("RESOLVER_GEOIP_DB=/geoip/dbip-city-lite.mmdb" in env_example and "RESOLVER_LOG_ADDRESS_HEADER=X-Real-IP"
          in env_example, "GeoIP update: .env.example names the file the resolver reads and the address header")


def rehearsal_checks() -> None:
    """scripts/restore-rehearsal.sh (item 7.2) with a stand-in docker: a throw-away container without network, the
    archive given to mongorestore, the counts compared, the container removed; refusals."""
    script = REPO / "scripts" / "restore-rehearsal.sh"
    text = script.read_text()
    found = re.search(r"COUNT_JS='(.*?)'\n", text, re.S)
    node = shutil.which("node")
    if node and found:
        js = Path(tempfile.mkdtemp()) / "count.js"
        js.write_text("const db = {adminCommand() { return {databases: []}; }, getSiblingDB() {}};\n"
                      "const print = console.log;\n" + found.group(1))
        syntax = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        check(syntax.returncode == 0, "rehearsal: the counting script is valid JavaScript", syntax.stderr[-300:])
    else:
        check(bool(found), "rehearsal: the counting script is found")
    restored_ok = "resolver_ce.gs1resolver 120\nresolver_portal.users 4\nresolver_portal.journal 900"
    live = "resolver_ce.gs1resolver 125\nresolver_portal.users 4\nresolver_portal.journal 950\nresolver_log.requests 10"
    key, other = Path(tempfile.mkdtemp()) / "backup.key", Path(tempfile.mkdtemp()) / "other.key"
    for k in (key, other):
        subprocess.run(["age-keygen", "-o", str(k)], capture_output=True)
    public = subprocess.run(["age-keygen", "-y", str(key)], capture_output=True, text=True).stdout.strip()
    for case, restored, restore_exit in (("good", restored_ok, 0), ("no users", "resolver_ce.gs1resolver 120", 0),
                                         ("restore fails", restored_ok, 1), ("no archive", restored_ok, 0),
                                         ("encrypted", restored_ok, 0), ("encrypted, no key", restored_ok, 0),
                                         ("encrypted, another key", restored_ok, 0),
                                         ("encrypted, former key", restored_ok, 0)):
        work = Path(tempfile.mkdtemp(prefix="rehearsal-test-"))
        bin_dir, backups, calls, given = work / "bin", work / "backups", work / "calls", work / "stdin"
        bin_dir.mkdir()
        backups.mkdir()
        (bin_dir / "docker").write_text(f"""#!/bin/bash
echo "$*" >> {calls}
case "$*" in
  "compose images -q database-service") echo sha256:dbimage ;;
  *mongorestore*) cat > {given}; exit {restore_exit} ;;
  "exec resolver-restore-rehearsal mongosh --quiet --eval db.runCommand"*) exit 0 ;;
  "exec resolver-restore-rehearsal mongosh"*) cat {work / "restored"} ;;
  "compose exec -T"*) cat {work / "live"} ;;
  *) exit 0 ;;
esac
""")
        (bin_dir / "docker").chmod(0o755)
        (work / "restored").write_text(restored + "\n")
        (work / "live").write_text(live + "\n")
        if case != "no archive":
            (backups / "resolver-2026-10-13_0230.archive.gz").write_text("OLDER")
            os.utime(backups / "resolver-2026-10-13_0230.archive.gz", (1, 1))
            if case.startswith("encrypted"):     # the newest is encrypted (ADR 0044), the older one from before
                subprocess.run(["age", "-r", public, "-o", str(backups / "resolver-2026-10-14_0230.archive.gz.age")],
                               input=b"NEWEST-ENCRYPTED", capture_output=True)
            else:
                (backups / "resolver-2026-10-14_0230.archive.gz").write_text("NEWEST-ARCHIVE")
        if case == "encrypted, former key":     # rotated since (ADR 0044 §2.5): the archive's key in <file>.previous
            shutil.copy(other, work / "current.key")
            (work / "current.key.previous").write_text("# former backup key\n" + key.read_text())
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work),
               "BACKUP_DIR": str(backups), "REHEARSAL_WAIT_SECONDS": "4",
               "BACKUP_KEY_FILE": str({"encrypted, no key": work / "absent.key",
                                       "encrypted, another key": other,
                                       "encrypted, former key": work / "current.key"}.get(case, key))}
        run = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=60, env=env)
        log = calls.read_text() if calls.exists() else ""
        if case == "good":
            check(run.returncode == 0 and "OK: the archive restores" in run.stdout,
                  "rehearsal: a good archive restores (OK, status 0)", (run.returncode, run.stdout[-400:]))
            check(given.exists() and given.read_text() == "NEWEST-ARCHIVE", "rehearsal: the newest archive by default")
            check("run -d --name resolver-restore-rehearsal --network none sha256:dbimage" in log,
                  "rehearsal: a throw-away container of the database's image, without network", log[:300])
            check(log.strip().splitlines()[-1] == "rm -f resolver-restore-rehearsal",
                  "rehearsal: the container is removed at the end", log[-200:])
            check(re.search(r"resolver_ce\.gs1resolver\s+120\s+125", run.stdout)
                  and re.search(r"resolver_log\.requests\s+-\s+10", run.stdout),
                  "rehearsal: restored and live counts side by side", run.stdout[-500:])
        elif case == "no users":
            check(run.returncode == 1 and "MISSING: resolver_portal.users" in run.stdout,
                  "rehearsal: an archive without the portal's users fails", (run.returncode, run.stdout[-300:]))
        elif case == "restore fails":
            check(run.returncode == 1 and "ERROR: the archive could not be restored" in run.stdout
                  and "rm -f resolver-restore-rehearsal" in log.strip().splitlines()[-1],
                  "rehearsal: a failed restore fails, the container still removed", (run.returncode, run.stdout[-300:]))
        elif case == "no archive":
            check(run.returncode == 1 and "ERROR: no archive" in run.stdout and "run -d" not in log,
                  "rehearsal: no archive, no container", (run.returncode, run.stdout[-300:]))
        elif case == "encrypted":
            check(run.returncode == 0 and "OK: the archive restores" in run.stdout and ", encrypted)" in run.stdout
                  and given.exists() and given.read_bytes() == b"NEWEST-ENCRYPTED",
                  "rehearsal: the newest archive, encrypted, decrypted with BACKUP_KEY_FILE on its way to mongorestore",
                  (run.returncode, run.stdout[-300:]))
        elif case == "encrypted, former key":
            check(run.returncode == 0 and given.exists() and given.read_bytes() == b"NEWEST-ENCRYPTED",
                  "rehearsal: an archive encrypted to a key rotated since decrypts with BACKUP_KEY_FILE.previous",
                  (run.returncode, run.stdout[-300:]))
        elif case == "encrypted, no key":
            check(run.returncode == 1 and f"the backup key {work / 'absent.key'} is not here" in run.stdout
                  and "BACKUP_KEY_FILE" in run.stdout and "run -d" not in log,
                  "rehearsal: an encrypted archive without its key: an error naming BACKUP_KEY_FILE, no container",
                  (run.returncode, run.stdout[-300:]))
        else:
            check(run.returncode == 1 and "ERROR: the archive could not be restored" in run.stdout
                  and "rm -f resolver-restore-rehearsal" in log.strip().splitlines()[-1],
                  "rehearsal: another key does not decrypt: the rehearsal fails, the container removed",
                  (run.returncode, run.stdout[-300:]))
        shutil.rmtree(work, ignore_errors=True)


def upgrade_checks() -> None:
    """scripts/upgrade-from-official.sh with a stand-in docker, an official clone and the GS1 Digital Link Resolver Suite CE's branch in a
    local repository: checks first, the backup before anything changes, the containers stopped, the branch switched in
    the same folder (the official one kept), the credentials and token kept in .env for the installer, the records
    counted before and after; refusals that change nothing."""
    script = REPO / "scripts" / "upgrade-from-official.sh"
    found = re.search(r"COUNT_JS='(.*?)'\n", script.read_text(), re.S)
    node = shutil.which("node")
    if node and found:
        js = Path(tempfile.mkdtemp()) / "count.js"
        js.write_text("const db = {getSiblingDB() { return {getCollectionNames() { return []; }}; }};\n"
                      "const print = console.log;\n" + found.group(1).replace("'\"$RECORDS_DB\"'", "resolver_ce"))
        syntax = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        check(syntax.returncode == 0, "upgrade: the counting script is valid JavaScript", syntax.stderr[-300:])
    official_compose = ("services:\n  database-service:\n    volumes:\n      - resolver-database-volume:/data/db\n"
                        "  web-service: {}\nvolumes:\n  resolver-database-volume: {}\n")
    git_env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.org"}

    def git(cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=git_env)

    def upgrade(case, args=("--yes",)):
        work = Path(tempfile.mkdtemp(prefix="upgrade-test-"))
        official, expansion, bin_dir = work / "official", work / "expansion", work / "bin"
        calls, backups = work / "calls", work / "backups"
        for folder in (official, expansion, bin_dir):
            folder.mkdir()
        # the GS1 Digital Link Resolver Suite CE's branch, with a stand-in installer that records its call
        (expansion / "docker-compose.yml").write_text(official_compose + "  portal-service: {}\n")
        (expansion / "scripts").mkdir()
        (expansion / "scripts" / "install.sh").write_text(f"echo \"install $*\" >> {calls}; touch {work / 'installed'}\n")
        git(expansion, "init", "-q", "-b", "gs1br/develop")
        git(expansion, "add", "-A")
        git(expansion, "commit", "-q", "-m", "expansion")
        # the official installation
        (official / "docker-compose.yml").write_text(official_compose + ("  portal-service: {}\n" if case == "already" else ""))
        (official / ".env.example").write_text("MONGO_INITDB_ROOT_USERNAME=gs1resolver\nMONGO_INITDB_ROOT_PASSWORD=gs1resolver\n"
                                               "MONGO_URI=mongodb://gs1resolver:gs1resolver@database-service:27017\n"
                                               "SESSION_TOKEN=secret\n")
        if case == "own env":
            (official / ".env").write_text("MONGO_INITDB_ROOT_USERNAME=admin\nMONGO_INITDB_ROOT_PASSWORD='S3cret-pass'\n"
                                           "MONGO_URI='mongodb://admin:S3cret-pass@database-service:27017'\n"
                                           "SESSION_TOKEN='tok-123'\n")
        git(official, "init", "-q", "-b", "main")
        git(official, "add", "docker-compose.yml", ".env.example")
        git(official, "commit", "-q", "-m", "official")
        if case == "changed":
            (official / "docker-compose.yml").write_text(official_compose + "# a local change\n")
        password = "S3cret-pass" if case == "own env" else "gs1resolver"
        after = "gs1resolver 120\nlinktypes 3" if case == "fewer" else "gs1resolver 125\nlinktypes 3"
        (bin_dir / "docker").write_text(f"""#!/bin/bash
echo "$*" >> {calls}
case "$*" in
  "compose ps --status running --services") {"exit 0" if case == "stopped" else "echo database-service"} ;;
  *mongodump*) {"exit 1" if case == "dump fails" else "echo DUMP-ARCHIVE"} ;;
  *"compose exec -T -e U="*) input=$(cat)
     [[ "$*" == *"P={password}"* && "{case}" != "refused" ]] || exit 1
     if [[ $input == *ping* ]]; then echo 1
     elif [[ -e {work / 'installed'} ]]; then printf '{after}\\n'
     else printf 'gs1resolver 125\\nlinktypes 3\\n'; fi ;;
  *) exit 0 ;;
esac
""")
        (bin_dir / "docker").chmod(0o755)
        key = work / "keys" / "resolver-backup.key"
        path = f"{bin_dir}:{os.environ['PATH']}"
        if case == "key kept":
            key.parent.mkdir()
            subprocess.run(["age-keygen", "-o", str(key)], capture_output=True)
        if case == "no age":
            # every tool but age and age-keygen; apt-get cannot install it
            lean = work / "lean"
            lean.mkdir()
            for folder in os.environ["PATH"].split(":"):
                for tool in Path(folder).glob("*") if Path(folder).is_dir() else []:
                    if tool.name not in ("age", "age-keygen") and not (lean / tool.name).exists():
                        (lean / tool.name).symlink_to(tool)
            (bin_dir / "apt-get").write_text(f"#!/bin/bash\necho \"apt-get $*\" >> {calls}\nexit 100\n")
            (bin_dir / "apt-get").chmod(0o755)
            path = f"{bin_dir}:{lean}"
        run = subprocess.run(["bash", str(script), *args], cwd=official, capture_output=True, text=True, timeout=120,
                             env={**git_env, "PATH": path, "BACKUP_DIR": str(backups), "BACKUP_KEY_FILE": str(key),
                                  "UPGRADE_REPOSITORY": str(expansion), "UPGRADE_LOG": str(work / "upgrade.log")})
        branch = git(official, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        return run, work, official, branch, (calls.read_text() if calls.exists() else ""), backups

    run, work, official, branch, calls, backups = upgrade("good")
    archives = list(backups.glob("pre-upgrade-*.archive.gz.age")) if backups.exists() else []
    key = work / "keys" / "resolver-backup.key"
    check(run.returncode == 0 and "Upgrade done" in run.stdout, "upgrade: an official installation is upgraded",
          (run.returncode, run.stdout[-600:]))
    check(len(archives) == 1 and archives[0].stat().st_mode & 0o777 == 0o600 and key.exists()
          and decrypt(archives[0], key) == b"DUMP-ARCHIVE\n" and b"DUMP-ARCHIVE" not in archives[0].read_bytes()
          and not list(backups.glob("*.archive.gz")),
          "upgrade: a full backup first (mongodump, gzip), encrypted with age to the backup key (ADR 0044 §2.5), readable "
          "by its owner only", archives)
    check(key.stat().st_mode & 0o777 == 0o600 and f"NOTICE: a backup key was created in {key}" in run.stdout
          and "off this server" in run.stdout,
          "upgrade: the backup key made (mode 600) when there is none, with the advice to keep a copy off the server",
          run.stdout[-800:])
    check(f"age -d -i {key} {archives[0]} | docker compose exec -T database-service" in run.stdout if archives else False,
          "upgrade: the way back decrypts the backup with the key on its way to mongorestore", run.stdout[-800:])
    lines = calls.splitlines()
    order = [next((i for i, l in enumerate(lines) if key in l), -1) for key in ("mongodump", "compose down", "install")]
    check(order[0] >= 0 and order == sorted(order) and "compose down --remove-orphans" in calls and " -v" not in calls,
          "upgrade: backup, then the official containers stopped (volume kept), then the installer", lines)
    check(branch == "gs1br/develop" and "main" in git(official, "branch").stdout,
          "upgrade: the GS1 Digital Link Resolver Suite CE's branch in the same folder, the official branch kept", branch)
    env = (official / ".env").read_text()
    check("MONGO_INITDB_ROOT_PASSWORD='gs1resolver'" in env and "SESSION_TOKEN='secret'" in env
          and "MONGO_URI='mongodb://gs1resolver:gs1resolver@database-service:27017'" in env
          and (official / ".env").stat().st_mode & 0o777 == 0o600,
          "upgrade: the database's credentials and the API token written to .env for the installer to keep", env)
    check(re.search(r"gs1resolver: 125 before, 125 now", run.stdout) and "rotate-secrets.sh" in run.stdout
          and "git switch main" in run.stdout and str(archives[0]) in run.stdout if archives else False,
          "upgrade: the records compared; the default password's rotation and the way back told", run.stdout[-800:])
    shutil.rmtree(work, ignore_errors=True)

    run, work, official, branch, calls, backups = upgrade("good", ("--check",))
    check(run.returncode == 0 and "Nothing was changed" in run.stdout and branch == "main" and not backups.exists()
          and "compose down" not in calls and not (official / ".env").exists() and "gs1resolver 125" in run.stdout,
          "upgrade: --check only checks and counts", (run.returncode, run.stdout[-300:], calls))
    shutil.rmtree(work, ignore_errors=True)

    run, work, official, branch, calls, backups = upgrade("key kept")
    key = work / "keys" / "resolver-backup.key"
    archives = list(backups.glob("pre-upgrade-*.archive.gz.age")) if backups.exists() else []
    check(run.returncode == 0 and "NOTICE" not in run.stdout and len(archives) == 1
          and decrypt(archives[0], key) == b"DUMP-ARCHIVE\n",
          "upgrade: a backup key already there is used and kept (the installer and the daily backups share it)",
          run.stdout[-300:])
    shutil.rmtree(work, ignore_errors=True)

    run, work, official, branch, calls, backups = upgrade("no age")
    check(run.returncode == 1 and "age could not be installed" in run.stdout and "apt-get install -y age" in calls
          and branch == "main" and "compose down" not in calls and "mongodump" not in calls
          and not (backups.exists() and list(backups.iterdir())),
          "upgrade: age missing and not installable: refused before the backup, nothing changed",
          (run.returncode, run.stdout[-300:], calls[-300:]))
    shutil.rmtree(work, ignore_errors=True)

    run, work, official, branch, calls, backups = upgrade("own env")
    env = (official / ".env").read_text()
    check(run.returncode == 0 and env.count("MONGO_INITDB_ROOT_PASSWORD=") == 1 and "S3cret-pass" in env
          and "rotate-secrets.sh" not in run.stdout and list(official.glob(".env.bak-*")),
          "upgrade: an .env of its own kept as it is (a copy aside), no rotation advised", (env, run.stdout[-300:]))
    shutil.rmtree(work, ignore_errors=True)

    for case, message in (("already", "already runs the GS1 Digital Link Resolver Suite CE"), ("changed", "commit or put them aside"),
                          ("stopped", "database service is not running"), ("refused", "did not accept the credentials"),
                          ("dump fails", "mongodump or age failed")):
        run, work, official, branch, calls, backups = upgrade(case)
        check(run.returncode == 1 and message in run.stdout and branch == "main" and "compose down" not in calls
              and not list(backups.glob("*.gz*") if backups.exists() else []),
              f"upgrade: {case}: refused, nothing changed", (run.returncode, run.stdout[-300:], calls))
        shutil.rmtree(work, ignore_errors=True)

    run, work, official, branch, calls, backups = upgrade("fewer")
    check(run.returncode == 1 and "fewer records" in run.stdout and "gs1resolver: 125 before, 120 now" in run.stdout
          and "mongorestore" in run.stdout, "upgrade: fewer records afterwards: status 1 and the way back",
          (run.returncode, run.stdout[-500:]))
    shutil.rmtree(work, ignore_errors=True)


def rotation_checks() -> None:
    """scripts/rotate-secrets.sh (item 7.2) with a stand-in docker: new values in .env, the old ones kept aside, the
    MongoDB root password changed in the database first and given on standard input, nothing secret printed."""
    script = REPO / "scripts" / "rotate-secrets.sh"
    old = {"SESSION_TOKEN": "a" * 64, "PORTAL_SECRET_KEY": "b" * 64, "PORTAL_DB_PASSWORD": "c" * 48,
           "RESOLVER_DB_PASSWORD": "d" * 48, "DATA_ENTRY_DB_PASSWORD": "e" * 48,
           "MONGO_INITDB_ROOT_PASSWORD": "p@ss:w0rd!xyz"}
    env_text = ("MONGO_INITDB_ROOT_USERNAME=resolveradmin\n"
                f"MONGO_INITDB_ROOT_PASSWORD='{old['MONGO_INITDB_ROOT_PASSWORD']}'\n"
                "MONGO_URI='mongodb://resolveradmin:p%40ss%3Aw0rd%21xyz@database-service:27017'\n"
                f"SESSION_TOKEN='{old['SESSION_TOKEN']}'\nPORTAL_SECRET_KEY='{old['PORTAL_SECRET_KEY']}'\n"
                f"PORTAL_DB_PASSWORD='{old['PORTAL_DB_PASSWORD']}'\nFQDN='id.example.org'\n"
                f"RESOLVER_DB_PASSWORD='{old['RESOLVER_DB_PASSWORD']}'\nDATA_ENTRY_DB_PASSWORD='{old['DATA_ENTRY_DB_PASSWORD']}'\n")

    def rotate(args, database_accepts=True, key_file=None):
        work = Path(tempfile.mkdtemp(prefix="rotate-test-"))
        bin_dir, calls, stdin = work / "bin", work / "calls", work / "stdin"
        bin_dir.mkdir()
        (bin_dir / "docker").write_text(f"""#!/bin/bash
echo "$*" >> {calls}
case "$*" in
  *changeUserPassword*) cat > {stdin}; exit {0 if database_accepts else 1} ;;
  *) exit 0 ;;
esac
""")
        (bin_dir / "docker").chmod(0o755)
        (work / ".env").write_text(env_text)
        (work / ".env").chmod(0o600)
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work)}
        env.pop("BACKUP_KEY_FILE", None)
        if key_file:
            env["BACKUP_KEY_FILE"] = str(key_file)
        run = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, timeout=60, env=env)
        new = dict(line.split("=", 1) for line in (work / ".env").read_text().splitlines() if "=" in line)
        new = {k: v.strip("'") for k, v in new.items()}
        backups = list(work.glob(".env.bak-*"))
        result = (run, new, backups, calls.read_text() if calls.exists() else "",
                  stdin.read_text() if stdin.exists() else "", work)
        return result

    run, new, backups, calls, given, work = rotate([])
    check(run.returncode == 0 and all(new[k] != v for k, v in old.items()),
          "rotation: every secret gets a new value", (run.returncode, run.stdout[-300:]))
    check(re.fullmatch(r"[0-9a-f]{64}", new["SESSION_TOKEN"]) and re.fullmatch(r"[0-9a-f]{64}", new["PORTAL_SECRET_KEY"])
          and re.fullmatch(r"[0-9a-f]{48}", new["PORTAL_DB_PASSWORD"])
          and re.fullmatch(r"[0-9a-f]{48}", new["RESOLVER_DB_PASSWORD"])
          and re.fullmatch(r"[0-9a-f]{48}", new["DATA_ENTRY_DB_PASSWORD"])
          and re.fullmatch(r"[0-9a-f]{48}", new["MONGO_INITDB_ROOT_PASSWORD"]),
          "rotation: the installer's lengths (64 and 48 hexadecimal digits)")
    check(new["MONGO_URI"] == f"mongodb://resolveradmin:{new['MONGO_INITDB_ROOT_PASSWORD']}@database-service:27017",
          "rotation: MONGO_URI follows the new root password (an old percent-encoded one replaced)", new["MONGO_URI"])
    check(given.strip() == new["MONGO_INITDB_ROOT_PASSWORD"] and new["MONGO_INITDB_ROOT_PASSWORD"] not in calls,
          "rotation: the database's password changed first, given on standard input, never on a command line")
    check(calls.strip().splitlines()[-1] == "compose up -d", "rotation: the services recreated at the end", calls[-200:])
    check(len(backups) == 1 and oct(backups[0].stat().st_mode & 0o777) == "0o600"
          and backups[0].read_text() == env_text and oct((work / ".env").stat().st_mode & 0o777) == "0o600",
          "rotation: the previous .env kept (mode 600), the new one still 600")
    printed = run.stdout + run.stderr
    check(not any(v in printed for v in list(old.values()) + [new[k] for k in old]),
          "rotation: no secret printed, old or new", printed[-300:])
    check(new["FQDN"] == "id.example.org" and new["MONGO_INITDB_ROOT_USERNAME"] == "resolveradmin"
          and sum(1 for line in (work / ".env").read_text().splitlines() if line.startswith("SESSION_TOKEN=")) == 1,
          "rotation: other settings kept, each secret on one line")
    shutil.rmtree(work, ignore_errors=True)
    run, new, backups, calls, given, work = rotate(["token", "session"])
    check(run.returncode == 0 and new["SESSION_TOKEN"] != old["SESSION_TOKEN"]
          and new["PORTAL_DB_PASSWORD"] == old["PORTAL_DB_PASSWORD"]
          and new["RESOLVER_DB_PASSWORD"] == old["RESOLVER_DB_PASSWORD"]
          and new["MONGO_INITDB_ROOT_PASSWORD"] == old["MONGO_INITDB_ROOT_PASSWORD"] and "changeUserPassword" not in calls,
          "rotation: only the secrets named", run.stdout[-300:])
    shutil.rmtree(work, ignore_errors=True)
    run, new, backups, calls, given, work = rotate(["mongo"], database_accepts=False)
    check(run.returncode == 1 and new["MONGO_INITDB_ROOT_PASSWORD"] == old["MONGO_INITDB_ROOT_PASSWORD"]
          and "p%40ss" in new["MONGO_URI"] and "compose up -d" not in calls and "SKIPPED mongo" in run.stdout,
          "rotation: the database refusing the change leaves .env's password alone (status 1)",
          (run.returncode, run.stdout[-300:]))
    shutil.rmtree(work, ignore_errors=True)
    # the data key (ADR 0044): only when named, the former one kept as PORTAL_DATA_KEY_PREVIOUS
    env_text_all = env_text
    env_text = env_text_all + "PORTAL_DATA_KEY='" + "f" * 64 + "'\n"
    run, new, backups, calls, given, work = rotate([])
    check(run.returncode == 0 and new["PORTAL_DATA_KEY"] == "f" * 64 and "PORTAL_DATA_KEY_PREVIOUS" not in new,
          "rotation: the data key is not rotated unless named", run.stdout[-200:])
    shutil.rmtree(work, ignore_errors=True)
    run, new, backups, calls, given, work = rotate(["data"])
    check(run.returncode == 0 and re.fullmatch(r"[0-9a-f]{64}", new["PORTAL_DATA_KEY"]) and new["PORTAL_DATA_KEY"] != "f" * 64
          and new.get("PORTAL_DATA_KEY_PREVIOUS") == "f" * 64 and new["SESSION_TOKEN"] == old["SESSION_TOKEN"]
          and "f" * 64 not in run.stdout + run.stderr and new["PORTAL_DATA_KEY"] not in run.stdout + run.stderr
          and calls.strip().splitlines()[-1] == "compose up -d",
          "rotation: data gives a new data key, keeps the former as PORTAL_DATA_KEY_PREVIOUS, prints neither",
          run.stdout[-300:])
    shutil.rmtree(work, ignore_errors=True)
    env_text = env_text_all
    # the backup key (ADR 0044 §2.5): only when named, a new identity, the former one kept in <file>.previous
    keys = Path(tempfile.mkdtemp(prefix="rotate-key-test-"))
    key = keys / "resolver-backup.key"
    subprocess.run(["age-keygen", "-o", str(key)], capture_output=True)
    key.chmod(0o600)
    former = key.read_text()
    former_public = subprocess.run(["age-keygen", "-y", str(key)], capture_output=True, text=True).stdout.strip()
    sealed = keys / "older.archive.gz.age"
    subprocess.run(["age", "-r", former_public, "-o", str(sealed)], input=b"OLDER-ARCHIVE", capture_output=True)
    run, new, backups, calls, given, work = rotate([], key_file=key)
    check(run.returncode == 0 and key.read_text() == former and not Path(f"{key}.previous").exists(),
          "rotation: the backup key is not rotated unless named", run.stdout[-200:])
    shutil.rmtree(work, ignore_errors=True)
    run, new, backups, calls, given, work = rotate(["backup-key"], key_file=key)
    previous = Path(f"{key}.previous")
    public = subprocess.run(["age-keygen", "-y", str(key)], capture_output=True, text=True).stdout.strip()
    printed = run.stdout + run.stderr
    check(run.returncode == 0 and key.read_text() != former and public.startswith("age1") and public != former_public
          and oct(key.stat().st_mode & 0o777) == "0o600" and previous.exists()
          and oct(previous.stat().st_mode & 0o777) == "0o600" and former in previous.read_text()
          and new["SESSION_TOKEN"] == old["SESSION_TOKEN"],
          "rotation: backup-key gives a new key in the same file (mode 600) and appends the former to <file>.previous "
          "(mode 600), nothing else rotated", (run.returncode, run.stdout[-300:]))
    check("compose up -d" not in calls and "No service needed recreating" in run.stdout
          and f"copy the new backup key {key} off this server now" in run.stdout and public in run.stdout
          and "AGE-SECRET-KEY" not in printed,
          "rotation: backup-key recreates no service, says to copy the new key off the server, prints the public key "
          "only", printed[-500:])
    reopened = subprocess.run(["age", "-d", "-i", str(key), "-i", str(previous), str(sealed)], capture_output=True)
    check(reopened.stdout == b"OLDER-ARCHIVE"
          and subprocess.run(["age", "-d", "-i", str(key), str(sealed)], capture_output=True).returncode != 0,
          "rotation: an archive encrypted before opens with the key file and <file>.previous, not with the new key alone")
    shutil.rmtree(work, ignore_errors=True)
    previous.chmod(0o644)     # copied back by hand with another mode
    run, new, backups, calls, given, work = rotate(["backup-key"], key_file=key)
    check(run.returncode == 0 and previous.read_text().count("AGE-SECRET-KEY") == 2
          and oct(previous.stat().st_mode & 0o777) == "0o600",
          "rotation: a second rotation keeps both former keys in <file>.previous, made mode 600 again",
          (previous.read_text().count("AGE"), oct(previous.stat().st_mode)))
    shutil.rmtree(work, ignore_errors=True)
    run, new, backups, calls, given, work = rotate(["backup-key"], key_file=keys / "absent.key")
    check(run.returncode == 1 and "SKIPPED backup-key: no backup key in" in run.stdout
          and not (keys / "absent.key").exists() and "compose up -d" not in calls,
          "rotation: backup-key without a key file (BACKUP_RECIPIENTS only) skipped, status 1", run.stdout[-300:])
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(keys, ignore_errors=True)
    run, new, backups, calls, given, work = rotate(["everything"])
    check(run.returncode == 2 and not backups and new["SESSION_TOKEN"] == old["SESSION_TOKEN"],
          "rotation: an unknown name refused before anything changes", run.stdout[-200:])
    shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- the organisations' own domains
def domains_script_checks() -> None:
    """scripts/custom-domains.sh (Documentation/adr/0009-tenant-domains.md) with stand-in docker, nginx, systemctl and
    certbot: the verified direct domains read from the portal's database, a site written from the installer's template
    for each new one and Certbot asked for its certificate, names that are not host names refused before any file or
    command, sites of domains no longer verified reported, and CERTBOT_EMAIL required. Since section 7 of the ADR (item
    9.6): each domain's state reported to the portal (served with the certificate's end, failed with the next attempt),
    waits growing after failures, a domain waiting left alone, the run recorded, --quiet, the lock, the cron file."""
    import fcntl
    script = REPO / "scripts" / "custom-domains.sh"
    work = Path(tempfile.mkdtemp(prefix="domains-test-"))
    bin_dir, available, enabled, calls = work / "bin", work / "available", work / "enabled", work / "calls"
    listing = work / "domains.tsv"
    bin_dir.mkdir()
    (work / "scripts" / "templates").mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "templates" / "nginx-site-http.conf", work / "scripts" / "templates")
    shutil.copy(REPO / "scripts" / "access-log-off.awk", work / "scripts")
    cert = work / "fullchain.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(work / "key.pem"),
                    "-out", str(cert), "-days", "30", "-subj", "/CN=id.acme.example"], capture_output=True, check=True)
    end = subprocess.run(["openssl", "x509", "-enddate", "-noout", "-in", str(cert)], capture_output=True,
                         text=True).stdout.strip().split("=", 1)[1]
    until = int(subprocess.run(["date", "-d", end, "+%s"], capture_output=True, text=True).stdout)
    now = int(time.time())
    # name, failed attempts, next attempt, state, the certificate's end — as the portal's database gives them
    listing.write_text("id.acme.example\t0\t0\t\t0\nbad;rm -rf x\t0\t0\t\t0\nshop.beta.example\t0\t0\t\t0\n"
                       f"late.example\t2\t{now + 3600}\tfailed\t0\nretry.example\t3\t{now - 60}\tfailed\t0\n"
                       f"cap.example\t9\t{now - 60}\tfailed\t0\n")
    stand_ins = {
        # "docker compose exec … mongosh": the domains for the script's query, every call kept (the values travel as
        # -e NAME=value, one per line in the file)
        "docker": f'printf "docker" >> {calls}; for a in "$@"; do printf " %s" "$a" >> {calls}; done; echo >> {calls}\n'
                  f'case "$*" in *"db.domains.find("*) cat {listing} ;; esac',
        "nginx": f'echo "nginx $*" >> {calls}',
        "systemctl": f'echo "systemctl $*" >> {calls}',
        # certbot adds the HTTPS server to the site, as the real one does, and a server for the redirect to HTTPS
        # without "access_log off;"; it fails for the domains not pointing here
        "certbot": f'echo "certbot $*" >> {calls}; d=$(echo "$*" | sed -n "s/.*-d \\([^ ]*\\).*/\\1/p"); '
                   f'case $d in id.acme.example) ;; *) exit 1 ;; esac; '
                   f'echo "    ssl_certificate {cert};" >> {available}/gs1resolver-domain-$d; '
                   f'printf "server {{\\n    listen 80;\\n    server_name %s;\\n    return 404; # managed by Certbot\\n}}\\n" '
                   f'"$d" >> {available}/gs1resolver-domain-$d',
    }
    for name, body in stand_ins.items():
        (bin_dir / name).write_text("#!/bin/bash\n" + body + "\n")
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work),
           "NGINX_AVAILABLE": str(available), "NGINX_ENABLED": str(enabled), "LOCK_FILE": str(work / "lock")}
    env.pop("CERTBOT_EMAIL", None)

    def run(*args):
        if calls.exists():
            calls.unlink()
        done = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, timeout=60, env=env)
        return done, calls.read_text() if calls.exists() else ""

    def recorded(log, domain):
        """The values of the state recorded for a domain ({} when none)."""
        for line in log.splitlines():
            if f"D_NAME={domain} " in line + " ":
                return dict(re.findall(r"(D_[A-Z]+)=(\S*)", line))
        return {}

    result, log = run("apply")
    check(result.returncode == 1 and "CERTBOT_EMAIL is not set" in result.stdout and "D_OK=0" in log,
          "custom domains: apply needs CERTBOT_EMAIL (a failed run recorded)", result.stdout[-200:])
    (work / ".env").write_text("CERTBOT_EMAIL='ops@example.org'\nPORTAL_DB_NAME=resolver_portal\n")
    result, log = run("list")
    check(result.returncode == 0 and "id.acme.example: no site yet" in result.stdout
          and "bad;rm -rf x: refused" in result.stdout,
          "custom domains: list shows each verified direct domain and refuses a name that is not a host name",
          result.stdout)
    result, log = run("apply")
    site = available / "gs1resolver-domain-id.acme.example"
    text = site.read_text() if site.exists() else ""
    check("server_name id.acme.example;" in text and "proxy_pass http://127.0.0.1:8080;" in text
          and "proxy_set_header Host $host;" in text and (enabled / "gs1resolver-domain-id.acme.example").is_symlink(),
          "custom domains: apply writes a site from the installer's template and enables it", (result.stdout, text[:300]))
    check(re.search(r"server_name id\.acme\.example;\n(?:\s*#[^\n]*\n)*\s*access_log off;", text),
          "custom domains: the site keeps no access log (ADR 0043)", text[:400])
    after_certbot = log[log.find("certbot --nginx -d id.acme.example"):]
    check(text.count("server_name id.acme.example;") == 2 and text.count("access_log off;") == 2
          and "    server_name id.acme.example;\n    access_log off;\n    return 404; # managed by Certbot" in text
          and "id.acme.example: the site keeps no access log now (ADR 0043)" in result.stdout
          and "nginx -t" in after_certbot and "systemctl reload nginx" in after_certbot,
          "custom domains: the server Certbot adds for the redirect to HTTPS gets access_log off after the run's "
          "certificates, nginx tested and reloaded (ADR 0043)", (text[-300:], result.stdout[-400:], after_certbot[-300:]))
    check("certbot --nginx -d id.acme.example --non-interactive --agree-tos -m ops@example.org" in log
          and "certbot --nginx -d shop.beta.example" in log and "nginx -t" in log and "systemctl reload nginx" in log,
          "custom domains: nginx checked and reloaded, Certbot asked for each certificate", log[-600:])
    check("rm -rf" not in log.replace("bad;rm -rf x", "") and not any("bad" in p.name for p in available.iterdir())
          and "PORTAL_DB=resolver_portal" in log and "D_NAME=bad" not in log,
          "custom domains: a name that is not a host name reaches no file or command", log[-600:])
    served = recorded(log, "id.acme.example")
    check(served.get("D_STATE") == "served" and served.get("D_UNTIL") == str(until) and served.get("D_ATTEMPTS") == "0",
          "custom domains: a domain served reported to the portal with its certificate's end", served)
    failed = recorded(log, "shop.beta.example")
    check(failed.get("D_STATE") == "failed" and failed.get("D_ERROR") == "certificate" and failed.get("D_ATTEMPTS") == "1"
          and abs(int(failed.get("D_NEXT", 0)) - now - 5 * 60) < 30 and result.returncode == 1
          and "ERROR: Certbot could not obtain the certificate of shop.beta.example" in result.stdout,
          "custom domains: a failed certificate reported, the next attempt in 5 minutes, the run failing",
          (failed, result.stdout[-300:]))
    later = recorded(log, "retry.example")
    capped = recorded(log, "cap.example")
    check(later.get("D_ATTEMPTS") == "4" and abs(int(later.get("D_NEXT", 0)) - now - 40 * 60) < 30
          and capped.get("D_ATTEMPTS") == "10" and abs(int(capped.get("D_NEXT", 0)) - now - 360 * 60) < 30,
          "custom domains: each failure waits twice as long, at most 6 hours", (later, capped))
    check("certbot --nginx -d late.example" not in log and not recorded(log, "late.example")
          and "late.example: waiting after 2 failed attempt(s)" in result.stdout,
          "custom domains: a domain still waiting is left alone", result.stdout[-400:])
    check("D_OK=0" in log and "domains.hostRun" in log, "custom domains: the run recorded for the portal (failed)", log[-300:])
    check("--eval \"$JS\"" in log and "MONGO_INITDB_ROOT_PASSWORD\" --authenticationDatabase" in log
          and "ops@example.org" not in "".join(l for l in log.splitlines() if "mongosh" in l),
          "custom domains: the JavaScript goes to mongosh as a variable inside the container", log[:300])

    listing.write_text(f"id.acme.example\t0\t0\tserved\t{until}\nlate.example\t2\t{now + 3600}\tfailed\t0\n")
    result, log = run("apply", "--quiet")
    check(result.returncode == 0 and result.stdout == "" and log.count("certbot") == 0
          and not recorded(log, "id.acme.example") and "D_OK=1" in log,
          "custom domains: --quiet with nothing to do prints nothing, reports nothing new, records the run",
          (result.stdout, log[-300:]))
    listing.write_text(f"id.acme.example\t0\t0\tserved\t{until - 86400}\n")
    result, log = run("apply", "--quiet")
    check(recorded(log, "id.acme.example").get("D_UNTIL") == str(until) and result.stdout == "",
          "custom domains: a renewed certificate reported again", log[-300:])
    with open(work / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result, log = run("apply")
    check(result.returncode == 0 and "Another run is in progress" in result.stdout and log == "",
          "custom domains: a run while another holds the lock does nothing", (result.stdout, log[:200]))
    (available / "gs1resolver-domain-old.example").write_text("server {}\n")
    listing.write_text("id.acme.example\t0\t0\tserved\t0\n")
    result, log = run("list")
    check("old.example: site of a domain no longer verified" in result.stdout and "id.acme.example: site and certificate"
          in result.stdout, "custom domains: list reports sites of domains no longer verified", result.stdout)
    node = shutil.which("node")
    scripts_js = dict(re.findall(r"^(\w+_JS)='(.*?)'$", script.read_text(), re.M | re.S))
    if node:
        bad = []
        for name, js in scripts_js.items():
            path = work / f"{name}.js"
            path.write_text("const db = {};\n" + js)
            if subprocess.run([node, "--check", str(path)], capture_output=True).returncode:
                bad.append(name)
        check(sorted(scripts_js) == ["DOMAINS_JS", "RECORD_JS", "RUN_JS"] and not bad,
              "custom domains: the mongosh scripts are valid JavaScript", (sorted(scripts_js), bad))
    cron = (REPO / "scripts" / "custom-domains.cron").read_text()
    check(re.search(r"^\*/5 \* \* \* \* root REPOSITORY/scripts/custom-domains\.sh apply --quiet ", cron, re.M),
          "custom domains: scheduled every 5 minutes as root by its cron file, quiet", cron[-200:])
    shutil.rmtree(work, ignore_errors=True)



def domain_rule_checks() -> None:
    """Only the resolver on an organisation's domain (finding F-027, ADR 0045): scripts/custom-domains.sh writes a rule
    file that redirects the portal's addresses to the installation's own name (PORTAL_ORIGIN, else RESOLVER_PUBLIC_URL,
    else https://FQDN) and refuses the official data entry API, includes it in every organisation's site (new ones,
    and those written before at the next run, once, before each "location /"), puts a site back when nginx refuses
    it, reports a site it cannot change; and, through a real nginx, the paths each kind of request reaches."""
    import http.server
    import threading
    script = REPO / "scripts" / "custom-domains.sh"
    work = Path(tempfile.mkdtemp(prefix="domain-rule-test-"))
    bin_dir, available, enabled, snippets = work / "bin", work / "available", work / "enabled", work / "snippets"
    calls, listing, nginx_fails = work / "calls", work / "domains.tsv", work / "nginx-fails"
    rule = snippets / "gs1resolver-domain-paths.conf"
    include = f"include {rule};"
    for folder in (bin_dir, available, enabled, work / "scripts" / "templates"):
        folder.mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "templates" / "nginx-site-http.conf", work / "scripts" / "templates")
    shutil.copy(REPO / "scripts" / "access-log-off.awk", work / "scripts")
    stand_ins = {
        "docker": f'case "$*" in *"db.domains.find("*) cat {listing} ;; esac',
        "nginx": f'echo "nginx $*" >> {calls}; [ ! -e {nginx_fails} ]',
        "systemctl": f'echo "systemctl $*" >> {calls}',
        # the certificate's line Certbot adds, so that a domain is served after its first run
        "certbot": f'echo "certbot $*" >> {calls}; d=$(echo "$*" | sed -n "s/.*-d \\([^ ]*\\).*/\\1/p"); '
                   f'echo "    ssl_certificate {work}/none.pem;" >> {available}/gs1resolver-domain-$d',
    }
    for name, body in stand_ins.items():
        (bin_dir / name).write_text("#!/bin/bash\n" + body + "\n")
        (bin_dir / name).chmod(0o755)
    stub = socket.socket()
    stub.bind(("127.0.0.1", 0))
    stub_port = stub.getsockname()[1]
    stub.close()
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "RESOLVER_DIR": str(work),
           "NGINX_AVAILABLE": str(available), "NGINX_ENABLED": str(enabled), "NGINX_SNIPPETS": str(snippets),
           "LOCK_FILE": str(work / "lock"), "PROXY_PORT": str(stub_port)}
    for name in ("CERTBOT_EMAIL", "PORTAL_ORIGIN", "RESOLVER_PUBLIC_URL", "FQDN"):
        env.pop(name, None)
    dotenv = work / ".env"
    dotenv.write_text("CERTBOT_EMAIL=ops@example.org\nFQDN=Resolver.Example.ORG\n")

    def run(*args):
        if calls.exists():
            calls.unlink()
        done = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, timeout=60, env=env)
        return done, calls.read_text() if calls.exists() else ""

    def site(name: str) -> Path:
        return available / f"gs1resolver-domain-{name}"

    def rule_text() -> str:
        return rule.read_text() if rule.exists() else ""

    def before_each_location(text: str) -> bool:
        """The include once, right before every "location / {" (a blank line between)."""
        return (text.count(include) == text.count("location / {") > 0
                and all(re.search(r"\n(\s*)" + re.escape(include) + r"\n\n\1location / \{", "\n" + part + "location / {")
                        for part in text.split("location / {")[:-1]))

    # a new domain: the rule written, the site including it before its location
    listing.write_text("id.acme.example\t0\t0\t\t0\n")
    result, log = run("apply")
    text_rule = rule_text()
    check(text_rule.count("location ") == 7
          and "location = /portal { return 302 https://resolver.example.org/portal/; }" in text_rule
          and "location ^~ /portal/ { return 302 https://resolver.example.org$request_uri; }" in text_rule
          and "location ^~ /api { return 404; }" in text_rule and "location ^~ /swaggerui { return 404; }" in text_rule
          and "adr/0045" in text_rule,
          "domain rule: the portal's addresses redirected to https://FQDN (lower case), /api and /swaggerui refused, the "
          "prefixes of the installation's proxy", text_rule)
    check("location = / { return 302 https://resolver.example.org/; }" in text_rule
          and "location = /home { return 302 https://resolver.example.org/home/; }" in text_rule
          and "location ^~ /home/ { return 302 https://resolver.example.org$request_uri; }" in text_rule,
          "domain rule: the home page (the root, /home and /home/...) redirected to https://FQDN (ADR 0045 §2.8)",
          text_rule)
    new = site("id.acme.example").read_text() if site("id.acme.example").exists() else ""
    check(before_each_location(new) and "server_name id.acme.example;" in new,
          "domain rule: a new organisation's site includes the rule before its location", new[-500:])
    check(result.returncode == 0 and "systemctl reload nginx" in log and log.index("nginx -t") < log.index("reload"),
          "domain rule: the first rule tested by nginx and loaded", (result.stdout[-300:], log))
    installer = (REPO / "scripts" / "templates" / "nginx-site-http.conf").read_text() \
        + (REPO / "scripts" / "templates" / "nginx-site-https.conf").read_text()
    unchanged = [name for name in ("nginx-site-http.conf", "nginx-site-https.conf")
                 if subprocess.run(["awk", "-f", str(REPO / "scripts" / "access-log-off.awk"),
                                    str(REPO / "scripts" / "templates" / name)], capture_output=True,
                                   text=True).stdout != (REPO / "scripts" / "templates" / name).read_text()]
    check(not unchanged, "access log: the installer's templates already carry access_log off in every server (the awk "
          "program leaves them as they are)", unchanged)
    check("gs1resolver-domain-paths" not in installer and "/portal" not in installer,
          "domain rule: the installation's own name keeps the portal (the installer's templates do not include the rule)")

    # sites written before: given the include once, before each location (the template's server and an HTTPS one with
    # Certbot's certificate)
    old_template = (REPO / "scripts" / "templates" / "nginx-site-http.conf").read_text()
    old = old_template.replace("@FQDN@", "old.example").replace("@PROXY_PORT@", str(stub_port)) \
        + "server {\n    listen 8443 ssl;\n    server_name old.example;\n" \
          f"    ssl_certificate {work}/none.pem; # managed by Certbot\n    location / {{\n" \
          f"        proxy_pass http://127.0.0.1:{stub_port};\n    }}\n}}\n"
    site("old.example").write_text(old)
    site("handmade.example").write_text("server {\n    listen 80;\n    server_name handmade.example;\n"
                                        "    return 404;\n}\n")
    listing.write_text(f"id.acme.example\t0\t0\tserved\t0\nold.example\t0\t0\tserved\t0\n")
    result, _ = run("list")
    check("old.example: the site still serves the portal and the data entry API (run apply)" in result.stdout
          and "id.acme.example: the site still serves" not in result.stdout,
          "domain rule: list names a site written before the rule", result.stdout)
    check("old.example: the site still keeps an access log with each client's address (run apply)" in result.stdout
          and "id.acme.example: the site still keeps" not in result.stdout,
          "access log: list names a site with a server that keeps nginx's access log (ADR 0043)", result.stdout)
    result, log = run("apply")
    migrated = site("old.example").read_text()
    without_log = old.replace("    server_name old.example;\n    ssl_certificate",
                              "    server_name old.example;\n    access_log off;\n    ssl_certificate")
    check(before_each_location(migrated) and migrated.count(include) == 2
          and migrated.replace(include + "\n\n    ", "") == without_log,
          "domain rule: a site written before gets the include before each of its locations, nothing else changed",
          migrated)
    check(migrated.count("access_log off;") == 2 and without_log != old
          and migrated.count("access_log off;") == migrated.count("server_name old.example;"),
          "access log: the server without 'access_log off;' gets it right after its server_name, the other server's "
          "line left where it was (ADR 0043)", migrated)
    check("old.example: only the resolver answers on this domain now" in result.stdout
          and "old.example: the site keeps no access log now (ADR 0043)" in result.stdout
          and "systemctl reload nginx" in log and "nginx -t" in log,
          "domain rule: the change said, nginx tested and reloaded", (result.stdout, log))
    handmade = site("handmade.example").read_text()
    check("WARNING: the site of handmade.example has no 'location /'" in result.stdout
          and handmade.count("include") == 0,
          "domain rule: a site without 'location /' reported and left alone", result.stdout)
    check(handmade == "server {\n    listen 80;\n    server_name handmade.example;\n    access_log off;\n"
                      "    return 404;\n}\n"
          and "handmade.example: the site keeps no access log now" in result.stdout,
          "access log: a site written by hand, without the rule, still gets access_log off (ADR 0043)", handmade)
    result, log = run("apply")
    check(site("old.example").read_text() == migrated and "reload" not in log and "only the resolver" not in result.stdout
          and "no access log now" not in result.stdout,
          "domain rule: a second run adds nothing and reloads nothing", (result.stdout, log))
    result, _ = run("list")
    check("still keeps an access log" not in result.stdout,
          "access log: list names no site once every server has access_log off", result.stdout)

    # nginx refusing the migrated sites: each put back byte for byte, the run failing
    refused = old.replace("old.example", "refused.example")
    site("refused.example").write_text(refused)
    nginx_fails.touch()
    result, log = run("apply")
    nginx_fails.unlink()
    check(site("refused.example").read_text() == refused and result.returncode == 1
          and "ERROR: nginx rejected the sites changed for the resolver-only rule or without an access log; put back "
              "as they were: refused.example" in result.stdout and "reload" not in log,
          "domain rule: a site nginx refuses with the rule is put back as it was, the run fails", (result.stdout, log))
    site("refused.example").unlink()

    # a site changed for its access log alone, which nginx refuses: put back byte for byte, the run failing
    quiet = (f"server {{\n    listen 80;\n    server_name quiet.example;\n\n    {include}\n\n    location / {{\n"
             f"        proxy_pass http://127.0.0.1:{stub_port};\n    }}\n}}\n")
    site("quiet.example").write_text(quiet)
    nginx_fails.touch()
    result, log = run("apply")
    nginx_fails.unlink()
    check(site("quiet.example").read_text() == quiet and result.returncode == 1
          and "put back as they were: quiet.example" in result.stdout and "reload" not in log
          and "no access log now" not in result.stdout,
          "access log: a site nginx refuses with access_log off is put back as it was, the run fails (ADR 0043)",
          (result.stdout, log))
    # the program that adds the line missing: no site emptied or changed, a warning
    awk_file = work / "scripts" / "access-log-off.awk"
    awk_file.rename(work / "scripts" / "away.awk")
    result, log = run("apply")
    (work / "scripts" / "away.awk").rename(awk_file)
    check(site("quiet.example").read_text() == quiet
          and f"WARNING: could not read the site {site('quiet.example')} for its access log" in result.stdout
          and "reload" not in log,
          "access log: a site the awk program cannot read is never replaced (no empty site), with a warning",
          (result.stdout, log))
    site("quiet.example").unlink()

    # the portal's address: PORTAL_ORIGIN, then RESOLVER_PUBLIC_URL; a value that is not an origin never reaches nginx
    dotenv.write_text("CERTBOT_EMAIL=ops@example.org\nFQDN=resolver.example.org\n"
                      "RESOLVER_PUBLIC_URL=http://localhost:8080/\n")
    result, log = run("apply")
    check("return 302 http://localhost:8080/portal/;" in rule_text() and "systemctl reload nginx" in log,
          "domain rule: RESOLVER_PUBLIC_URL before FQDN; a changed rule loaded again", rule_text())
    dotenv.write_text(dotenv.read_text() + "PORTAL_ORIGIN='https://Portal.Example.org'\n")
    run("apply")
    check("return 302 https://portal.example.org$request_uri;" in rule_text(),
          "domain rule: PORTAL_ORIGIN first, as the portal reads it", rule_text())
    check("location = / { return 302 http://localhost:8080/; }" in rule_text(),
          "domain rule: the home page goes to the resolver's address (RESOLVER_PUBLIC_URL), never PORTAL_ORIGIN",
          rule_text())
    dotenv.write_text("CERTBOT_EMAIL=ops@example.org\nPORTAL_ORIGIN=https://x.example/; return 302 https://evil\n"
                      "RESOLVER_PUBLIC_URL=https://y.example/; return 302 https://evil2\n")
    result, _ = run("apply")
    check("evil" not in rule_text() and "location ^~ /portal/ { return 404; }" in rule_text()
          and "WARNING" in result.stderr,
          "domain rule: an address that is not an origin refuses the portal instead, with a warning",
          (rule_text(), result.stderr))
    check("location = /" not in rule_text().replace("location = /portal", "") and "/home" not in rule_text(),
          "domain rule: without the installation's address (RESOLVER_PUBLIC_URL not an origin, no FQDN) the home page "
          "is passed on as before", rule_text())

    # through a real nginx: what each path of an organisation's domain reaches
    dotenv.write_text("CERTBOT_EMAIL=ops@example.org\nFQDN=resolver.example.org\n")
    run("apply")
    nginx = shutil.which("nginx") or ("/usr/sbin/nginx" if Path("/usr/sbin/nginx").exists() else "")
    if not nginx:
        check(False, "domain rule: nginx is needed for the real nginx's checks")
        shutil.rmtree(work, ignore_errors=True)
        return
    seen: list[str] = []

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the name http.server calls
            seen.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"installation")

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", stub_port), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = free_port()
    served = site("id.acme.example").read_text().replace("listen 80;", f"listen 127.0.0.1:{port};") \
        .replace("listen [::]:80;", "")
    served = "\n".join(line for line in served.splitlines() if "ssl_certificate" not in line)
    (work / "site.conf").write_text(served)
    (work / "logs").mkdir()
    (work / "nginx.conf").write_text(f"pid {work}/nginx.pid;\nerror_log {work}/error.log;\nevents {{}}\nhttp {{\n"
                                     f"  client_body_temp_path {work}/body;\n  proxy_temp_path {work}/proxy;\n"
                                     f"  fastcgi_temp_path {work}/fastcgi;\n  uwsgi_temp_path {work}/uwsgi;\n"
                                     f"  scgi_temp_path {work}/scgi;\n  include {work}/site.conf;\n}}\n")
    proc = subprocess.Popen([nginx, "-e", str(work / "error.log"), "-c", str(work / "nginx.conf"), "-p", str(work),
                             "-g", "daemon off;"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = urllib.request.build_opener(NoRedirect)

    def ask(path: str) -> tuple[int, str]:
        seen.clear()
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"Host": "id.acme.example"})
        for _ in range(50):
            try:
                with opener.open(request, timeout=5) as response:
                    return response.status, ""
            except urllib.error.HTTPError as error:
                return error.code, error.headers.get("Location") or ""
            except OSError:
                time.sleep(0.1)
        return 0, ""

    try:
        portal = {path: ask(path) for path in ("/portal", "/portal/", "/portal/api/login?next=%2Fportal%2F",
                                                "/portal/api/v1/records")}
        check(portal == {"/portal": (302, "https://resolver.example.org/portal/"),
                         "/portal/": (302, "https://resolver.example.org/portal/"),
                         "/portal/api/login?next=%2Fportal%2F":
                             (302, "https://resolver.example.org/portal/api/login?next=%2Fportal%2F"),
                         "/portal/api/v1/records": (302, "https://resolver.example.org/portal/api/v1/records")}
              and not seen,
              "domain rule (real nginx): the portal's pages and API sent to the installation's name, never passed on",
              portal)
        refused_paths = {path: ask(path)[0] for path in ("/api", "/api/new", "/api/index", "/apidocs", "/swaggerui",
                                                         "/swaggerui/index.html")}
        check(set(refused_paths.values()) == {404} and not seen,
              "domain rule (real nginx): the data entry API and its Swagger UI refused with 404, never passed on",
              refused_paths)
        home = {path: ask(path) for path in ("/", "/?x=1", "/home", "/home/home.js")}
        check(home == {"/": (302, "https://resolver.example.org/"), "/?x=1": (302, "https://resolver.example.org/"),
                       "/home": (302, "https://resolver.example.org/home/"),
                       "/home/home.js": (302, "https://resolver.example.org/home/home.js")} and not seen,
              "domain rule (real nginx): the home page sent to the installation's name, never passed on (ADR 0045 §2.8)",
              home)
        passed = {}
        for path in ("/01/09506000134352", "/gs1/01/09506000134352/10/ABC%2F1?linkType=all", "/.well-known/gs1resolver",
                     "/homes/01/09506000134352", "/portalx/01/09506000134352"):
            status, _ = ask(path)
            passed[path] = (status, list(seen))
        check(all(status == 200 and seen_paths == [path] for path, (status, seen_paths) in passed.items()),
              "domain rule (real nginx): codes (with a stem and %2F) and the description file passed on unchanged",
              passed)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        server.shutdown()
    shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- docker-compose.yml
def compose_config(env_lines: list[str]) -> tuple[dict | None, str]:
    """The configuration as Compose resolves it, with these lines as the installation's .env (and
    nothing from the caller's environment or from a .env in the repository)."""
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp, "interpolation.env")
        env_file.write_text("".join(line + "\n" for line in env_lines))
        run = subprocess.run([COMPOSE, "--project-directory", str(REPO), "-f", str(REPO / "docker-compose.yml"),
                              "--env-file", str(env_file), "config", "--format", "json"],
                             env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp},
                             capture_output=True, text=True)
    if run.returncode:
        return None, run.stderr
    return json.loads(run.stdout), run.stderr


def logging_checks() -> None:
    """Each container's output kept in a bounded number of files of a bounded size (ADR 0043, finding F-025), from
    .env; and the proxy given PROXY_ACCESS_LOG."""
    for lines, size, files in (([], "10m", "5"), (["LOG_MAX_SIZE=50m", "LOG_MAX_FILES=2", "PROXY_ACCESS_LOG=off"], "50m", "2")):
        config, err = compose_config(lines)
        services = (config or {}).get("services", {})
        logging = {name: service.get("logging") for name, service in services.items()}
        check(len(services) >= 7 and all(entry == {"driver": "json-file", "options": {"max-size": size, "max-file": files}}
                                         for entry in logging.values()),
              f"every service keeps at most {files} log files of {size} ({'.env' if lines else 'the defaults'})",
              logging or err)
        proxy = services.get("frontend-proxy-service", {}).get("environment", {})
        if not lines:
            text = (REPO / "docker-compose.yml").read_text().split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
            names = re.findall(r"^  ([a-z][a-z-]*):\n", text, re.M)
            blocks = re.split(r"^  [a-z][a-z-]*:\n", text, flags=re.M)[1:]
            check(names and all("    logging: *logging\n" in block for block in blocks),
                  f"…those of an optional profile too ({len(names)} services in the file)", names)
        check(proxy.get("PROXY_ACCESS_LOG", None) == ("off" if lines else ""),
              f"the proxy is given PROXY_ACCESS_LOG ({proxy.get('PROXY_ACCESS_LOG')!r})")


def log_trim_checks() -> None:
    """The containers' output kept no longer than LOG_MAX_DAYS days (ADR 0043 §2.6, finding F-025's residual (3)):
    scripts/resolver-log-trim.sh with a stand-in "docker" naming two containers and their json-file logs. A file whose
    first line is older than the limit is removed (rotated) or emptied (current); younger files, another driver's
    container and an empty file are left; LOG_MAX_DAYS from .env, 0 off, a wrong value 14 with a warning."""
    script = REPO / "scripts" / "resolver-log-trim.sh"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        repo, logs, bin_dir = work / "repo", work / "logs", work / "bin"
        for folder in (repo, logs, bin_dir):
            folder.mkdir()
        (bin_dir / "docker").write_text(f"""#!/bin/sh
case "$1 $2" in
  "compose ps") printf 'aaa\\nbbb\\nccc\\n' ;;
  "inspect --format")
    case "$4" in
      aaa) echo "/resolver-web-1 {logs}/aaa.log" ;;
      bbb) echo "/portal-service-1 {logs}/bbb.log" ;;
      ccc) echo "/database-server " ;;
    esac ;;
esac
""")
        (bin_dir / "docker").chmod(0o755)

        def line(days_ago: float) -> str:
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - days_ago * 86400))
            return json.dumps({"log": "x\n", "stream": "stdout", "time": stamp + ".123456789Z"},
                              separators=(",", ":")) + "\n"      # as Docker writes it

        def lay_out() -> None:
            for f in logs.iterdir():
                f.unlink()
            (logs / "aaa.log").write_text(line(20) + line(1))      # current, its first line 20 days old
            (logs / "aaa.log.1").write_text(line(30) + line(25))   # rotated, old
            (logs / "aaa.log.2").write_text(line(40))              # rotated, older
            (logs / "bbb.log").write_text(line(3) + line(0))       # current, young
            (logs / "bbb.log.1").write_text(line(10) + line(5))    # rotated, young enough
            (logs / "bbb.log.notes").write_text(line(90))          # not one of Docker's files

        def run(env_file: str | None = None, **extra) -> subprocess.CompletedProcess:
            if env_file is None:
                (repo / ".env").unlink(missing_ok=True)
            else:
                (repo / ".env").write_text(env_file)
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "RESOLVER_DIR": str(repo), **extra}
            return subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=30)

        def left() -> list[str]:
            return sorted(f.name for f in logs.iterdir())

        lay_out()
        done = run()
        check(done.returncode == 0 and left() == ["aaa.log", "bbb.log", "bbb.log.1", "bbb.log.notes"]
              and (logs / "aaa.log").stat().st_size == 0,
              "log trim (default 14 days): files whose first line is older are removed (rotated) or emptied "
              "(current); younger ones, another driver's container and files that are not Docker's left",
              (done.returncode, left(), done.stdout, done.stderr[-300:]))
        check("resolver-web-1: aaa.log.1 removed (lines older than 14 days)" in done.stdout
              and "resolver-web-1: aaa.log.2 removed" in done.stdout
              and "resolver-web-1: current output emptied" in done.stdout and "portal-service-1" not in done.stdout,
              "…one line per file changed, naming the container", done.stdout)
        again = run()
        check(again.returncode == 0 and again.stdout == "" and left() == ["aaa.log", "bbb.log", "bbb.log.1", "bbb.log.notes"],
              "…a second run changes nothing and says nothing (an empty file is left)", again.stdout)
        lay_out()
        done = run("LOG_MAX_DAYS='7'\n")
        check(left() == ["aaa.log", "bbb.log", "bbb.log.notes"] and (logs / "bbb.log").stat().st_size > 0,
              "…LOG_MAX_DAYS=7 in .env: a rotated file whose first line is 10 days old goes too, a current one of 3 days "
              "stays", (left(), done.stdout))
        lay_out()
        done = run(None, LOG_MAX_DAYS="4")
        check(left() == ["aaa.log", "bbb.log", "bbb.log.notes"] and (logs / "bbb.log").stat().st_size > 0,
              "…LOG_MAX_DAYS from the environment when .env does not set it", (left(), done.stdout))
        lay_out()
        done = run("LOG_MAX_DAYS=0\n")
        check(done.returncode == 0 and done.stdout == "" and len(left()) == 6 and (logs / "aaa.log").stat().st_size > 0,
              "…LOG_MAX_DAYS=0: off, nothing removed (bounded by size only)", (left(), done.stdout))
        lay_out()
        done = run("LOG_MAX_DAYS=two weeks\n")
        check("LOG_MAX_DAYS: 'twoweeks' is not a number of days; 14 used" in done.stdout
              and left() == ["aaa.log", "bbb.log", "bbb.log.1", "bbb.log.notes"],
              "…a value that is not a number of days: a warning, and 14 days", (left(), done.stdout))
        cron = (REPO / "scripts" / "resolver-log-trim.cron").read_text()
        check(re.search(r"^40 3 \* \* \* root REPOSITORY/scripts/resolver-log-trim\.sh >> /var/log/resolver-log-trim\.log 2>&1$",
                        cron, re.M) and os.access(script, os.X_OK),
              "…run daily at 03:40 by its cron file, which the installer installs (the script executable)")


ENGINE_SERVICES = ("web-service", "data-entry-service", "portal-service", "portal-worker", "portal-db-init")


def release_checks() -> None:
    """One release of the GS1 Barcode Syntax Engine for every service, written once (ADR 0003)."""
    sys.path.insert(0, str(REPO / "dev-tests"))
    from engine_release import engine_release  # noqa: PLC0415
    release = engine_release()
    config, err = compose_config([])
    args = {name: ((config or {}).get("services", {}).get(name, {}).get("build") or {}).get("args", {})
            for name in ENGINE_SERVICES}
    check(all(a.get("GS1_SYNTAX_ENGINE_RELEASE") == release for a in args.values()),
          f"engine release {release}: the build argument of every service that checks GS1 data", args or err)
    for folder in ("web_server", "data_entry_server"):
        text = (REPO / folder / "Dockerfile").read_text()
        check("ARG GS1_SYNTAX_ENGINE_RELEASE\n" in text and '"$locked" != "$GS1_SYNTAX_ENGINE_RELEASE"' in text
              and "npm ci " in text and not re.search(r"npm install[^\n]*gs1encoder(\s|$)", text),
              f"engine release: {folder}/Dockerfile installs gs1encoder from a lock of the build argument's release")
    portal = (REPO / "portal" / "Dockerfile").read_text()
    check("ARG GS1_SYNTAX_ENGINE_RELEASE" in portal and 'build-syntax-engine.sh /opt/gs1-syntax-engine "$GS1_SYNTAX_ENGINE_RELEASE"' in portal,
          "engine release: portal/Dockerfile builds the engine at the build argument's release")
    # the resolver checks each GS1 Digital Link with the engine in its own process (web_server/src/gs1_syntax.py),
    # built in the image with the portal's script, which Compose hands over as the build context "engine-tools"
    web = (REPO / "web_server" / "Dockerfile").read_text()
    contexts = (((config or {}).get("services", {}).get("web-service", {}).get("build") or {})
                .get("additional_contexts") or {})
    check('build-syntax-engine.sh /opt/gs1-syntax-engine "$GS1_SYNTAX_ENGINE_RELEASE"' in web
          and "COPY --from=engine-tools build-syntax-engine.sh" in web
          and "COPY --from=syntax-engine /opt/gs1-syntax-engine /opt/gs1-syntax-engine" in web
          and "ENV GS1_SYNTAX_ENGINE_DIR=/opt/gs1-syntax-engine" in web
          and Path(contexts.get("engine-tools", "/nonexistent")).resolve() == (REPO / "portal" / "tools").resolve(),
          "engine release: web_server/Dockerfile builds the engine for the resolver's process with the portal's script",
          contexts)
    # the About page's version (ADR 0024, section 2.4): every build of the portal's image receives the checkout's .git
    # as the context git-dir, a separate stage writes version.json from it, the final image takes that file alone
    git_dirs = {name: (((config or {}).get("services", {}).get(name, {}).get("build") or {})
                       .get("additional_contexts") or {}).get("git-dir")
                for name in ("portal-db-init", "portal-service", "portal-worker")}
    check(all(d and Path(d).resolve() == (REPO / ".git").resolve() for d in git_dirs.values()),
          "version: the portal's three builds receive the checkout's .git as the context git-dir", git_dirs)
    stage = re.split(r"FROM python:3\.12-slim-bookworm(?:@sha256:[0-9a-f]{64})? AS version", portal, maxsplit=1)[-1].split("\nFROM ", 1)[0]
    final = portal.rsplit("\nFROM ", 1)[-1]
    check("COPY --from=git-dir . /src/.git" in stage and "about.py write /version.json" in stage
          and "COPY --from=version /version.json ./version.json" in final
          and "git-dir" not in final and not re.search(r"apt-get install[^\n]* git\b", final),
          "version: a separate stage runs git and writes version.json; the final image copies that file alone")
    script = (REPO / "portal" / "tools" / "build-syntax-engine.sh").read_text()
    action = (REPO / ".github" / "actions" / "dev-tests-setup" / "action.yml").read_text()
    pinned = re.compile(r"(RELEASE=\$\{2:-\d|GS1ENCODER_VERSION=\d)")
    check(not pinned.search(script) and not pinned.search(action) and "x-gs1-syntax-engine" in action,
          "engine release: neither the build script nor the CI set-up action holds a release of its own")
    dictionary = REPO / "portal" / "gs1_dictionary.json"
    if dictionary.exists():
        made_from = json.loads(dictionary.read_text()).get("release")
        check(made_from == release, f"engine release: portal/gs1_dictionary.json made from {release}", made_from)


def compose_checks() -> None:
    config, err = compose_config([])
    check(config is not None, "docker compose config accepts the file without .env", err)
    if config is None:
        return
    services = config["services"]
    for name in SCALABLE:
        check("container_name" not in services[name], f"{name}: no fixed container_name (Compose can replicate it)")
        check(services[name].get("deploy", {}).get("replicas") == 1, f"{name}: one replica by default")
    for name, fixed in (("database-service", "database-server"), ("frontend-proxy-service", "frontend-proxy-server")):
        check(services[name].get("container_name") == fixed and "replicas" not in services[name].get("deploy", {}),
              f"{name}: stays single, keeps the official name {fixed}")
    for name in PROCESS_KEYS:
        check(services[name].get("environment", {}).get("WEB_CONCURRENCY") == "2",
              f"{name}: two server processes by default (WEB_CONCURRENCY)")
    proxy_deps = services["frontend-proxy-service"].get("depends_on", {})
    check(set(proxy_deps) == {"web-service", "data-entry-service", "portal-service"}
          and not any(dep.get("restart") for dep in proxy_deps.values()),
          "the proxy starts after the three services and is no longer restarted when they change")

    lines = [f"{key}={n}" for n, key in enumerate(REPLICA_KEYS.values(), start=2)]
    lines += ["WEB_SERVICE_PROCESSES=4", "PORTAL_SERVICE_PROCESSES=3"]
    config, err = compose_config(lines)
    check(config is not None, "docker compose config accepts replica and process counts from .env", err)
    if config is not None:
        services = config["services"]
        got = {name: services[name]["deploy"]["replicas"] for name in SCALABLE}
        check(got == {name: n for n, name in enumerate(REPLICA_KEYS, start=2)},
              "each service takes its own number of replicas from .env", got)
        got = {name: services[name]["environment"]["WEB_CONCURRENCY"] for name in PROCESS_KEYS}
        check(got == {"web-service": "4", "data-entry-service": "2", "portal-service": "3"},
              "each service takes its own number of processes from .env", got)
        check("WEB_CONCURRENCY" not in services["portal-worker"].get("environment", {}),
              "the job worker is not a web server (one job at a time per replica)")

    config, err = compose_config(["WEB_SERVICE_REPLICAS=two"])
    check(config is None and "replicas" in err, "a replica count that is not a number is refused", err.strip()[-120:])


# --------------------------------------------------------------------------- proxy
def proxy_checks() -> None:
    dockerfile = (REPO / "frontend_proxy_server" / "Dockerfile").read_text()
    found = re.search(r"^FROM nginx:(\d+)\.(\d+)(?:\.(\d+))?", dockerfile, re.M)
    version = tuple(int(x or 0) for x in found.groups()) if found else ()
    check(version >= (1, 27, 3),
          f"proxy image nginx {'.'.join(map(str, version))} supports \"resolve\" in upstream blocks (1.27.3 or later)")

    conf = (REPO / "frontend_proxy_server" / "nginx.conf").read_text()
    conf = re.sub(r"#.*", "", conf)
    upstreams = dict(re.findall(r"upstream\s+([\w-]+)\s*\{([^}]*)\}", conf))
    check(re.search(r"^\s*resolver\s+127\.0\.0\.11\s+valid=\d+s\b", conf, re.M) is not None,
          "nginx asks Docker's DNS (127.0.0.11) with a short validity")
    targets = re.findall(r"proxy_pass\s+http://([\w-]+)", conf)
    check(targets and all(t in upstreams for t in targets),
          f"every proxy_pass goes to an upstream block ({', '.join(sorted(set(targets)))})")
    expected = {"web-service:4000", "data-entry-service:3000", "portal-service:8000"}
    servers = {}
    for name, body in upstreams.items():
        for address, params in re.findall(r"server\s+(\S+)([^;]*);", body):
            servers[address] = ("resolve" in params.split(), "zone" in body)
    check(set(servers) == expected and all(r and z for r, z in servers.values()),
          "each service's upstream is resolved at run time (\"resolve\", shared zone)", servers)


# --------------------------------------------------------------------------- servers
def image_tree(dockerfile: Path, context: Path) -> Path:
    """A folder with the files the COPY instructions of a Dockerfile put in its working directory (copies
    from another build stage left out), to start a server as the image would."""
    text = re.sub(r"\\\n\s*", " ", dockerfile.read_text())
    tree = Path(tempfile.mkdtemp(prefix="deploy-image-"))
    for line in text.splitlines():
        if not line.strip().startswith("COPY "):
            continue
        parts = shlex.split(line.strip())
        if not parts or parts[0] != "COPY" or any(p.startswith("--from") for p in parts):
            continue
        *sources, target = [p for p in parts[1:] if not p.startswith("--")]
        destination = tree / target.removeprefix("/app/").removeprefix("./").lstrip("/")
        for source in sources:
            for path in sorted(context.glob(source)):
                if path.is_dir():
                    shutil.copytree(path, destination if not target.endswith("/") or len(sources) == 1
                                    else destination / path.name, dirs_exist_ok=True)
                else:
                    destination.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, destination / path.name)
    return tree


def image_files_checks(tree: Path) -> None:
    """Every Python module and JSON data file at the top of portal/ is in the image."""
    wanted = sorted(p.name for p in (REPO / "portal").iterdir() if p.suffix in (".py", ".json"))
    missing = [name for name in wanted if not (tree / name).exists()]
    check(not missing, f"portal image: every module and data file of portal/ is copied ({len(wanted)})", missing)
    check((tree / "static" / "app.js").exists() and (tree / "assets").is_dir(),
          "portal image: static files and assets are copied")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def image_command(dockerfile: Path) -> tuple[list[str], dict[str, str]]:
    """The CMD (exec form) and the ENV values of a Dockerfile."""
    text = dockerfile.read_text()
    cmd = json.loads(re.findall(r"^CMD\s+(\[.*\])\s*$", text, re.M)[-1])
    env = {}
    for line in re.findall(r"^ENV\s+(.+)$", text, re.M):
        parts = shlex.split(line)
        if len(parts) == 2 and "=" not in parts[0]:
            env[parts[0]] = parts[1]
        else:
            env.update(p.split("=", 1) for p in parts if "=" in p)
    return cmd, env


def get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except OSError as error:
        return 0, str(error)


def children(pid: int) -> list[int]:
    run = subprocess.run(["ps", "-o", "pid=", "--ppid", str(pid)], capture_output=True, text=True)
    return [int(x) for x in run.stdout.split()]


def server_checks(label: str, dockerfile: Path, workdir: Path, path: str, expect, env_extra: dict[str, str],
                  more: tuple = ()) -> None:
    """more: (path, expect, label) of further GET requests checked while the server runs."""
    cmd, image_env = image_command(dockerfile)
    check(cmd[:1] == ["gunicorn"] and "--threads" in cmd and "--workers" not in cmd,
          f"{label}: the image runs gunicorn, with the process count left to WEB_CONCURRENCY")
    check(image_env.get("WEB_CONCURRENCY") == "2", f"{label}: the image's default is two processes")
    port = free_port()
    cmd = list(cmd)
    cmd[cmd.index("--bind") + 1] = f"127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PORTAL_", "MONGO_", "WEB_CONCURRENCY"))}
    env.update(image_env)
    env.update(env_extra)
    env["WEB_CONCURRENCY"] = "3"
    log = tempfile.TemporaryFile()
    started = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=workdir, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        status, body = 0, ""
        while time.monotonic() - started < 30 and proc.poll() is None:
            status, body = get(f"http://127.0.0.1:{port}{path}")
            if status:
                break
            time.sleep(0.3)
        check(status == 200 and expect(body), f"{label}: answers GET {path} under gunicorn", (status, body[:200]))
        for other, expect_other, what in more:
            status, body = get(f"http://127.0.0.1:{port}{other}")
            try:
                ok = status == 200 and expect_other(body)
            except (ValueError, KeyError, TypeError):
                ok = False
            check(ok, f"{label}: {what}", (status, body[:200]))
        time.sleep(0.5)
        workers = children(proc.pid)
        check(len(workers) == 3, f"{label}: WEB_CONCURRENCY=3 → three server processes", workers)
        proc.send_signal(signal.SIGTERM)
        try:
            code = proc.wait(timeout=STOP_PERIOD)
        except subprocess.TimeoutExpired:
            code = None
        check(code == 0, f"{label}: stops cleanly on SIGTERM within Docker's {STOP_PERIOD}-second stop period", code)
        log.seek(0)
        output = log.read().decode("utf-8", "replace")
        check("--access-logfile" not in cmd and f"GET {path}" not in output,
              f"{label}: no access log (ADR 0043: the proxy logs each request, without the address or query string)",
              output[-300:])
        check("Control socket listening" not in output, f"{label}: no gunicorn control socket", output[-300:])
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        log.close()


def secret_key_checks() -> None:
    """Six portal processes start at once on an empty volume without PORTAL_SECRET_KEY."""
    portal = REPO / "portal"
    probe = "import app; print('KEY=' + app.app.secret_key.decode())"
    for attempt in range(2):
        config = tempfile.mkdtemp(prefix="deploy-secret-")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PORTAL_", "RESOLVER_"))}
        env.update(SESSION_TOKEN="tok", FQDN="id.example.org", PORTAL_CONFIG_DIR=config,
                   PORTAL_DB_URI=os.environ.get("PORTAL_DB_URI") or "mongomock://",
                   PORTAL_DB_NAME=f"devtest_deploy_{os.getpid()}_{attempt}")
        procs = [subprocess.Popen([sys.executable, "-c", probe], cwd=portal, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(6)]
        keys = []
        for proc in procs:
            out, _ = proc.communicate(timeout=120)
            keys += [line[4:] for line in out.splitlines() if line.startswith("KEY=")]
        on_disk = Path(config, "secret.key").read_text().strip() if Path(config, "secret.key").exists() else ""
        leftovers = [p.name for p in Path(config).iterdir() if p.name.startswith("secret.key.")]
        check(len(keys) == 6 and len(set(keys)) == 1 and re.fullmatch(r"[0-9a-f]{64}", keys[0] or "")
              and keys[0] == on_disk,
              f"secret.key (run {attempt + 1}): six processes starting together share one complete key", set(keys))
        check(not leftovers, f"secret.key (run {attempt + 1}): no draft files left", leftovers)
        shutil.rmtree(config, ignore_errors=True)

    # The same race made certain: eight threads ask for the key at once while writing it is slow. A key file
    # that becomes visible before its content (the earlier code) gives some of them an empty key.
    config = tempfile.mkdtemp(prefix="deploy-secret-")
    race = ("import os, secrets, threading, time, app\n"
            f"app.CONFIG_DIR = {config!r}; os.environ.pop('PORTAL_SECRET_KEY', None)\n"
            "real = secrets.token_hex\n"
            "secrets.token_hex = lambda n=32: (time.sleep(0.3), real(n))[1]\n"
            "gate, keys = threading.Barrier(8), []\n"
            "def ask():\n"
            "    gate.wait()\n"
            "    try: keys.append(app._secret_key().decode())\n"
            "    except Exception as exc: keys.append(f'error: {exc}')\n"
            "threads = [threading.Thread(target=ask) for _ in range(8)]\n"
            "[t.start() for t in threads]; [t.join() for t in threads]\n"
            "print('KEYS=' + '|'.join(keys))\n")
    env.update(PORTAL_CONFIG_DIR=tempfile.mkdtemp(prefix="deploy-secret-"), PORTAL_SECRET_KEY="import-only")
    run = subprocess.run([sys.executable, "-c", race], cwd=portal, env=env, capture_output=True, text=True)
    keys = next((line[5:].split("|") for line in run.stdout.splitlines() if line.startswith("KEYS=")), [])
    check(len(keys) == 8 and len(set(keys)) == 1 and re.fullmatch(r"[0-9a-f]{64}", keys[0]),
          "secret.key: eight threads at once while the key is slow to write all get the same complete key",
          set(keys) or run.stderr[-300:])
    shutil.rmtree(config, ignore_errors=True)

    config = tempfile.mkdtemp(prefix="deploy-secret-")
    env.pop("PORTAL_SECRET_KEY", None)
    Path(config, "secret.key").write_text("")
    env.update(PORTAL_CONFIG_DIR=config)
    run = subprocess.run([sys.executable, "-c", probe], cwd=portal, env=env, capture_output=True, text=True)
    check(run.returncode != 0 and "secret.key is empty" in run.stderr,
          "an empty secret.key stops the portal instead of signing sessions with an empty key")
    shutil.rmtree(config, ignore_errors=True)


def example_secrets_checks() -> None:
    """The example secrets of .env.example refused outside development (ADR 0021)."""
    copies = {path: path.read_bytes() for path in (REPO / "portal" / "example_secrets.py",
                                                   REPO / "web_server" / "src" / "example_secrets.py",
                                                   REPO / "data_entry_server" / "src" / "example_secrets.py")}
    check(len(set(copies.values())) == 1, "example_secrets.py: the same file in the portal, the resolver and the data entry API")
    example_uri = "mongodb://gs1resolver:gs1resolver@127.0.0.1:9/?serverSelectionTimeoutMS=300"
    own_uri = "mongodb://resolveradmin:9f8e7d6c5b4a@127.0.0.1:9/?serverSelectionTimeoutMS=300"
    factory = "from __init__ import create_app; create_app(); print('STARTED')"
    portal_env = {"PORTAL_CONFIG_DIR": tempfile.mkdtemp(prefix="deploy-examples-"), "PORTAL_SECRET_KEY": "k",
                  "PORTAL_DB_NAME": f"devtest_examples_{os.getpid()}", "DATA_ENTRY_URL": "http://127.0.0.1:9/api",
                  "RESOLVER_PUBLIC_URL": "https://id.example.org"}
    entry_own = {"DATA_ENTRY_DB_USERNAME": "resolver_data_entry", "DATA_ENTRY_DB_PASSWORD": "pw-of-its-own",
                 "DATA_ENTRY_DB_HOST": "127.0.0.1:9"}
    resolver_own = {"RESOLVER_DB_USERNAME": "resolver_web", "RESOLVER_DB_PASSWORD": "pw-of-its-own",
                    "RESOLVER_DB_HOST": "127.0.0.1:9"}
    services = {
        "data entry API": (REPO / "data_entry_server" / "src", factory,
                           {"SESSION_TOKEN": "tok-of-its-own", "MONGO_URI": own_uri},
                           [("SESSION_TOKEN", "secret")]),
        # its own MongoDB user (ADR 0030), no MONGO_URI at all
        "data entry API (its own database user)": (REPO / "data_entry_server" / "src", factory,
                           {"SESSION_TOKEN": "tok-of-its-own", **entry_own},
                           [("DATA_ENTRY_DB_PASSWORD", "resolver_data_entry")]),
        "resolver (its own database user)": (REPO / "web_server" / "src", factory, resolver_own,
                           [("RESOLVER_DB_PASSWORD", "resolver_web")]),
        "portal": (REPO / "portal", "import app; print('STARTED')",
                   {**portal_env, "SESSION_TOKEN": "tok-of-its-own", "PORTAL_DB_URI": "mongomock://"},
                   [("SESSION_TOKEN", "secret")]),
        # no database answers: the portal stops at its connection, after the check (PASSED_CHECK below)
        "portal (its database by password)": (REPO / "portal", "import app; print('STARTED')",
                   {**portal_env, "SESSION_TOKEN": "tok-of-its-own", "PORTAL_DB_PASSWORD": "pw-of-its-own",
                    "PORTAL_DB_HOST": "127.0.0.1:9", "PORTAL_DB_TIMEOUT_MS": "300"},
                   [("PORTAL_DB_PASSWORD", "resolver_portal")]),
    }

    def passed_check(label: str, run: subprocess.CompletedProcess) -> bool:
        if "STARTED" in run.stdout:
            return True
        return label.endswith("by password)") and "Refusing to start" not in run.stderr and "127.0.0.1:9" in run.stderr

    def start(folder: Path, code: str, settings: dict[str, str]) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PORTAL_", "RESOLVER_", "DATA_ENTRY_", "MONGO_", "SESSION_TOKEN", "FQDN"))}
        env.update(settings)
        return subprocess.run([sys.executable, "-c", code], cwd=folder, env=env, capture_output=True, text=True,
                              timeout=120)

    for label, (folder, code, own, examples) in services.items():
        run = start(folder, code, {**own, "FQDN": "id.example.org"})
        check(passed_check(label, run), f"{label}: starts with values of its own on id.example.org", run.stderr[-300:])
        for name, value in examples:
            run = start(folder, code, {**own, name: value, "FQDN": "id.example.org"})
            check(run.returncode != 0 and "STARTED" not in run.stdout and "Refusing to start" in run.stderr
                  and name in run.stderr and "id.example.org" in run.stderr,
                  f"{label}: refuses to start with the example {name} on id.example.org, naming it", run.stderr[-300:])
            for host in ("localhost", ""):
                run = start(folder, code, {**own, name: value, "FQDN": host})
                check(passed_check(label, run), f"{label}: starts with the example {name} when FQDN is "
                      f"{host or 'not set'} (development)", run.stderr[-300:])
    # MongoDB's example root password: the installer keeps it for a database created with it, so it is warned about
    for label, folder in (("data entry API", REPO / "data_entry_server" / "src"), ("resolver", REPO / "web_server" / "src")):
        own = {"SESSION_TOKEN": "tok-of-its-own"} if label == "data entry API" else {}
        run = start(folder, factory, {**own, "MONGO_URI": example_uri, "FQDN": "id.example.org"})
        check("STARTED" in run.stdout and "MONGO_URI holds the example password" in run.stderr
              and "gs1resolver:gs1resolver" not in run.stderr,
              f"{label}: starts with MongoDB's example password on id.example.org, with a warning that names the setting "
              "and not the password", run.stderr[-300:])
        for settings in ({"MONGO_URI": example_uri, "FQDN": "localhost"}, {"MONGO_URI": own_uri, "FQDN": "id.example.org"}):
            run = start(folder, factory, {**own, **settings})
            check("STARTED" in run.stdout and "example password" not in run.stderr,
                  f"{label}: no warning with {'its own password' if settings['MONGO_URI'] == own_uri else 'the example on localhost'}",
                  run.stderr[-300:])
    # the connection logged by host, never with the service's password (ADR 0030)
    for label, folder, own in (("resolver", REPO / "web_server" / "src", resolver_own),
                               ("data entry API", REPO / "data_entry_server" / "src",
                                {"SESSION_TOKEN": "tok-of-its-own", **entry_own})):
        user = own.get("RESOLVER_DB_USERNAME") or own.get("DATA_ENTRY_DB_USERNAME")
        code = ("import logging; logging.basicConfig(level=logging.INFO); from __init__ import create_app; "
                "print('STARTED', create_app().config['MONGO_URI'])")
        run = start(folder, code, {**own, "FQDN": "id.example.org"})
        check(f"STARTED mongodb://{user}:pw-of-its-own@127.0.0.1:9/?authSource=admin" in run.stdout
              and "127.0.0.1:9/?authSource=admin" in run.stderr and "pw-of-its-own" not in run.stderr
              and "root user" not in run.stderr,
              f"{label}: connects as its own user, logging the host and never the password", run.stderr[-300:])
    shutil.rmtree(portal_env["PORTAL_CONFIG_DIR"], ignore_errors=True)


def host_limits_checks() -> None:
    """scripts/templates/nginx-limits.conf (Documentation/adr/0063-host-nginx-limits.md) through a real nginx: accepted in
    an http block like Debian's and Ubuntu's (which set keepalive_timeout) with the installer's site, and a client over
    the rate answered 429."""
    nginx = shutil.which("nginx") or ("/usr/sbin/nginx" if Path("/usr/sbin/nginx").exists() else "")
    if not nginx:
        check(False, "host limits: nginx is needed for the real nginx's checks")
        return
    template = (REPO / "scripts" / "templates" / "nginx-limits.conf").read_text()
    work = Path(tempfile.mkdtemp(prefix="host-limits-"))
    port = free_port()

    def conf(rate: int, burst: int, site: str) -> Path:
        limits = template.replace("@DATE@", "now").replace("@CONNECTIONS@", "200").replace("@RATE@", str(rate)) \
            .replace("@BURST@", str(burst))
        (work / "limits.conf").write_text(limits)
        (work / "site.conf").write_text(site)
        main_conf = work / "nginx.conf"
        main_conf.write_text(f"pid {work}/nginx.pid;\nerror_log {work}/error.log;\nevents {{}}\nhttp {{\n"
                             f"    access_log off;\n    keepalive_timeout 65;\n    include {work}/limits.conf;\n"
                             f"    include {work}/site.conf;\n}}\n")
        return main_conf

    site = (REPO / "scripts" / "templates" / "nginx-site-http.conf").read_text() \
        .replace("@FQDN@", "id.example.org").replace("@PROXY_PORT@", "9").replace("@DATE@", "now") \
        .replace("listen 80;", f"listen 127.0.0.1:{port};").replace("listen [::]:80;", "")
    tested = subprocess.run([nginx, "-t", "-p", str(work), "-c", str(conf(200, 400, site))], capture_output=True, text=True)
    check(tested.returncode == 0, "host limits: nginx accepts them beside the installer's site, in an http block that "
          "sets keepalive_timeout as Debian's and Ubuntu's does (ADR 0063)", tested.stderr[-400:])
    # a file, not "return": return answers before the phase where nginx applies limits (proxy_pass, as on the host,
    # comes after it)
    (work / "ok.txt").write_text("ok")
    os.chmod(work, 0o755)                              # nginx's workers may run as another user (as root: nobody)
    os.chmod(work / "ok.txt", 0o644)
    quiet = f"server {{\n    listen 127.0.0.1:{port};\n    root {work};\n}}\n"
    started = subprocess.run([nginx, "-p", str(work), "-c", str(conf(1, 2, quiet))], capture_output=True, text=True)
    statuses = []
    try:
        if started.returncode == 0:
            time.sleep(0.3)
            for _ in range(8):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/ok.txt", timeout=5) as answer:
                        statuses.append(answer.status)
                except urllib.error.HTTPError as exc:
                    statuses.append(exc.code)
    finally:
        subprocess.run([nginx, "-p", str(work), "-c", str(work / "nginx.conf"), "-s", "stop"], capture_output=True)
        time.sleep(0.2)
        shutil.rmtree(work, ignore_errors=True)
    check(statuses[:3] == [200, 200, 200] and 429 in statuses[3:],
          "host limits: one address over the rate (here 1 a second, a burst of 2) answered 429 by the host's nginx",
          (started.stderr[-300:], statuses))


def main() -> int:
    if not COMPOSE or not Path(COMPOSE).exists():
        print("FAIL COMPOSE_BIN is not set to a Docker Compose v2 binary")
        return 1
    compose_checks()
    backup_checks()
    backup_encryption_checks()
    backup_copy_checks()
    geoip_checks()
    rehearsal_checks()
    upgrade_checks()
    rotation_checks()
    domains_script_checks()
    domain_rule_checks()
    release_checks()
    logging_checks()
    log_trim_checks()
    proxy_checks()
    no_db = "mongodb://127.0.0.1:9/?serverSelectionTimeoutMS=300"
    server_checks("web-service", REPO / "web_server" / "Dockerfile", REPO / "web_server" / "src",
                  "/api/.well-known/gs1resolver",
                  lambda body: json.loads(body).get("resolverRoot") == "https://id.example.org",
                  {"MONGO_URI": no_db, "FQDN": "id.example.org"})
    server_checks("data-entry-service", REPO / "data_entry_server" / "Dockerfile", REPO / "data_entry_server" / "src",
                  "/api/swagger.json", lambda body: "paths" in json.loads(body),
                  {"MONGO_URI": no_db, "SESSION_TOKEN": "tok"})
    config = tempfile.mkdtemp(prefix="deploy-portal-")
    portal_tree = image_tree(REPO / "portal" / "Dockerfile", REPO / "portal")
    image_files_checks(portal_tree)
    server_checks("portal-service", REPO / "portal" / "Dockerfile", portal_tree, "/portal/healthz",
                  lambda body: json.loads(body).get("portal") == "ok",
                  {"SESSION_TOKEN": "tok", "FQDN": "id.example.org", "PORTAL_CONFIG_DIR": config,
                   "PORTAL_DB_URI": os.environ.get("PORTAL_DB_URI") or "mongomock://",
                   "PORTAL_DB_NAME": f"devtest_deploy_portal_{os.getpid()}",
                   "PORTAL_SECRET_KEY": "deploy-test-key", "DATA_ENTRY_URL": "http://127.0.0.1:9/api"},
                  more=(("/portal/api/about", lambda body: json.loads(body)["commit"] is None
                         and json.loads(body)["version"] is None
                         and json.loads(body)["repository"] == "https://github.com/gs1/GS1_DigitalLink_Resolver_CE"
                         and len(json.loads(body)["components"]) > 30,
                         "starts without version.json or Git data: the About page's version is unknown, the "
                         "official repository is linked (ADR 0024)"),))
    shutil.rmtree(config, ignore_errors=True)
    shutil.rmtree(portal_tree, ignore_errors=True)
    secret_key_checks()
    example_secrets_checks()
    host_limits_checks()
    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
