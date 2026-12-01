# ADR 0043 — Access logs without the client's address or the query string

| | |
|---|---|
| Status | **Accepted** (22 November 2026); §2.5 added on 1 December 2026 (F-025's residual (2)) |
| Backlog item | 10.1, the security assessment ([ADR 0020](0020-security-assessment.md)); threat T-I4 of the [threat model](../threat-model.md) |
| Decided by | the owner's standing instruction for the assessment's findings, the owner away: the recommended option taken. Not taken: turning every access log off (an operator loses the status and timing of each request); a truncated address (still personal data when joined with the time, and of no use against one client); keeping the full lines and only stating a retention (the privacy notice says the address is not kept) |

## 1. Context

The request log ([ADR 0006](0006-resolver-request-log.md)) was designed so that a scan leaves no personal data: never
the client's address, the User-Agent, the full referrer, the values of serial numbers or of data attributes. The
default privacy notice ([ADR 0017](0017-privacy-notice.md)) says so: "The address itself is not kept, nor the
browser's full identification".

Three other logs kept exactly that, for every request:

- **The installation's proxy** (`frontend_proxy_server/nginx.conf`), nginx's `main` format: the client's address
  (the real one since ADR 0030's `real_ip`), the whole request line with the path and the query string (serial
  numbers, data attribute values, the portal's query parameters), the referrer, the User-Agent and the
  `X-Forwarded-For` header. Its request limits' refusals (ADR 0031) wrote the address and the request line again to
  the error log.
- **gunicorn** in the resolver, the data entry API and the portal (`--access-logfile -`): the request line, the
  referrer and the User-Agent (the address there is the proxy's).
- **The host's nginx** (the sites `scripts/install.sh` and `custom-domains.sh` write): its default `combined` format,
  with the client's address, in `/var/log/nginx/access.log`.

The containers' output went to Docker's `json-file` driver, which keeps it, without a size limit, until the
container is removed.

## 2. Decision

1. **The proxy's access log is minimal by default.** `PROXY_ACCESS_LOG` (`.env`; `api-access.sh` writes
   `/etc/nginx/access-log.conf` when the container starts) chooses it:
   - `minimal` (the default, and the file baked into the image): the time, the method, the **area** of the path, the
     status, the size and the time taken. The area is the path's first segment when it is a word (lower-case letters
     and hyphens, with an optional extension: `/portal`, `/favicon.ico`), `.well-known` or an application identifier
     of 2 to 4 digits (`/01`, `/8004`); anything else — a compressed link, an encoded name — is `/...`; `/` alone is
     `/`. It is read from the path as the client sent it (`$request_uri`, up to the first `/` or `?`), never past it.
     Nothing else: no address, no User-Agent, no referrer, no query string, no identifier's value.
   - `full`: the former line, the time taken added. Personal data: for a diagnosis, for as long as it lasts; the
     privacy notice must then say so.
   - `off`: no line at all.
   - another value: `minimal`, with a warning when the proxy starts.

   In `minimal` and `off`, the request limits' refusals are written at `info` (below the error log's `warn`), so the
   error log does not name the client either; the access log shows them as status 429. In `full` they are written at
   `warn`, as before.
2. **No access log in gunicorn.** The three images start gunicorn without `--access-logfile`: the proxy writes one line
   for each request they receive. Errors are still written.
3. **No access log in the host's sites.** The installer's templates (`nginx-site-http.conf`, used by
   `custom-domains.sh` too, and `nginx-site-https.conf`) say `access_log off;` in each server. Sites written before,
   and the server Certbot adds, get it too (§2.5).
4. **A bounded output.** Every service of `docker-compose.yml` uses the `json-file` driver with `max-size`
   `LOG_MAX_SIZE` (10m by default) and `max-file` `LOG_MAX_FILES` (5): at most 50 MB of output per container, the
   oldest dropped first.

5. **Sites written before, and Certbot's server, changed (1 December 2026).** Certbot's `--redirect` adds to each site
   a server for the redirect to HTTPS without `access_log off;`, and sites written before this ADR (the installer's,
   the organisations' domain sites, or a site written by hand) have servers without it: each kept the host's access
   log, with the client's address, the query string, the User-Agent and the referrer, until the operator applied the
   `sed` command the installer printed — and nothing was printed for the organisations' sites. Now
   `scripts/access-log-off.awk` gives `access_log off;` to each server block that lacks it at its own level: right
   after the server's first `server_name` line, with its indentation, else after the opening line, and before the
   closing brace of a server written on one line; a server that has it is left as it is (so the installer's own lines
   do not move), and nothing outside server blocks changes.
   - `install.sh` applies it to a kept Let's Encrypt site (instead of the warning and the `sed` command) and to its
     site after Certbot; nginx tests the result, and a refused site is put back byte for byte, with a warning that
     names `sudo nginx -t` (the run goes on).
   - `custom-domains.sh apply` applies it to every organisation's site with the resolver-only rule of
     [ADR 0045](0045-organisation-domains-resolver-only.md): one `nginx -t` for every changed site, each put back as
     it was when nginx refuses; again after the run's new certificates, for Certbot's server. `list` names a site with
     a server that keeps the log.
   - A site the program cannot read (the file missing) is never replaced: both scripts leave it and warn.

   Not taken: only warning, as before (the organisations' sites were never covered, and a warning left the log in
   place on servers nobody revisits); moving every `access_log off;` line after the `server_name` with one `sed`
   (it moves the installer's own lines and comments in servers that already had one); a global `access_log off;` in
   nginx's `http` block (it would change other sites of the host, not only the resolver's).

6. **The output bounded by age too (1 December 2026, residual (3) of finding F-025; the owner away, the recommended
   option taken).** Docker's `json-file` driver has no age limit, so a quiet installation kept its containers' output,
   nginx's error lines among it (which name the client) and the full access log's while it was on, for months.
   `scripts/resolver-log-trim.sh`, run daily at 03:40 by `scripts/resolver-log-trim.cron` (the installer installs it
   as `/etc/cron.d/resolver-logs` on every installation), asks Docker for the installation's containers
   (`docker compose ps -a -q`) and the file of each one's output (`docker inspect`, `.LogPath`); a file whose first
   line is older than `LOG_MAX_DAYS` days (`.env`, else the environment; 14 by default, as the backups' retention; 0
   turns it off) is removed when it is one Docker has rotated (`<name>.log.<n>`) and emptied when it is the one
   Docker is writing (`truncate`, which the driver tolerates). No line outlives the limit by more than a day; the
   younger lines of such a file go with it. A container of another logging driver, a file that is not Docker's and an
   empty file are left. One line per file changed goes to `/var/log/resolver-log-trim.log`; a file that cannot be
   changed says ERROR and the run exits with status 1. Not taken: Docker's `journald` driver with the host's
   journal retention (a setting of the whole host, and `docker compose logs` would read the journal instead); writing
   the proxy's logs to files of its own with a daily rotation (only the proxy's lines, and `docker compose logs` would
   no longer show them); cutting each file line by line (rewriting a file Docker is writing loses lines in between).

## 3. Consequences

- The privacy notice's statement holds for the logs too, in the default configuration: no log of an installation
  keeps a scanner's address, User-Agent or the values of a request.
- An operator still sees each request's status and time per area (errors, 429, slow answers), and turns `full` on
  (`PROXY_ACCESS_LOG=full`, `docker compose up -d frontend-proxy-service`) to follow one client; the request log and
  the portal's audit trail keep what each is for.
- An integrator or tool that parsed the proxy's former lines reads the new format, or sets `full`.
- Residuals: nginx's error lines (an upstream that does not answer, a malformed request) still name the client and
  the request, and nginx has no setting to leave them out; a site of the host that neither script manages (another
  name, written by hand) keeps whatever access log it has, and a site nginx refuses keeps its log until the operator
  corrects it (§2.5); the output is bounded by size and, since §2.6, by age
  (`LOG_MAX_DAYS`), which an installation set up before it gets when the installer runs again; the portal's own warnings and the audit trail keep the address where ADR 0006 and
  the threat model already say so (sign-in, the audit trail).
