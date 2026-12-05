#!/usr/bin/env python3
"""
Development test for the home page served at "/" (release 1.1.0).

Runs the real frontend_proxy_server/nginx.conf in a local nginx (Docker's DNS replaced by a small DNS
server of the test that answers the service names with mock upstreams on 127.0.0.x, the image path
replaced by frontend_proxy_server/home) and checks:
  * routing: "/" and its assets are served by nginx; every other path still reaches the resolver,
    the data entry API and the portal exactly as before;
  * the official data entry API (/api, /swaggerui; ADR 0021): closed to every address by default, open to the
    addresses and networks of DATA_ENTRY_API_ALLOW, the client read from X-Forwarded-For only when the peer is a
    trusted proxy (PROXY_TRUSTED_PROXIES, or the container's gateway behind a loopback PROXY_BIND_ADDRESS); entries
    that are not addresses are left out without stopping nginx (frontend_proxy_server/api-access.sh writes the file);
  * the portal on a host name of its own (ADR 0057): with PORTAL_ORIGIN naming another host, the portal only there
    and nothing else there; its addresses on the other names redirected, but for the tenant API and the public files;
  * HTTPS only (ADR 0038): Strict-Transport-Security on every answer to a request made over HTTPS (the 429s too),
    none over plain HTTP;
  * replicas (item 2.3, step 4): nginx starts while a service is missing and finds it later, shares
    the requests among every address a service name has, follows replicas added and removed without a
    restart, and skips a replica that has gone away;
  * the page in Chromium: menu links, language detection and switching (shared cookie/storage),
    resolver root taken from the address bar, operator name from /.well-known/gs1resolver,
    collapsible menu on a phone-sized screen, no Content Security Policy violations, and the
    English fallback without JavaScript.

Requirements: nginx 1.27.3 or later ("resolve" in upstream blocks; the proxy image runs 1.30) on the
PATH or in NGINX_BIN, `pip install playwright && playwright install chromium`.
Run from anywhere:  python dev-tests/home/test_home.py
Exits with status 1 on any failure.
"""
import http.server
import json
import struct
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

PACKAGE = Path(__file__).resolve().parents[2]
NGINX_CONF = PACKAGE / "frontend_proxy_server" / "nginx.conf"
API_ACCESS_SCRIPT = PACKAGE / "frontend_proxy_server" / "api-access.sh"
API_ACCESS_PATH = "/etc/nginx/api-access.conf"   # where the proxy image keeps the files the script writes
REAL_IP_PATH = "/etc/nginx/real-ip.conf"
ACCESS_LOG_PATH = "/etc/nginx/access-log.conf"   # the access log's choice, written by api-access.sh (ADR 0043)
PORTAL_HOST_PATH = "/etc/nginx/portal-host.conf"  # where the portal answers, written by api-access.sh (ADR 0057)
# the request limits' files api-access.sh writes there too (ADR 0031)
LIMIT_FILES = ("limits-http", "limit-exempt", "limit-server", "limit-resolve", "limit-portal", "limit-signin")
HOME_DIR = PACKAGE / "frontend_proxy_server" / "home"
MOUNT_PATH = "/usr/share/nginx/home"   # where the proxy image keeps the files

NGINX = os.environ.get("NGINX_BIN", "nginx")
RESOLVE_SINCE = (1, 27, 3)          # first open-source nginx with "resolve" in upstream blocks
PORTS = {"web-service": 4000, "data-entry-service": 3000, "portal-service": 8000}   # as in nginx.conf
UPSTREAM_NAMES = {"web-service": "resolver", "data-entry-service": "data-entry", "portal-service": "portal"}

DESCRIPTION = {"name": "Test resolver", "resolverRoot": "https://id.example.org",
               "contact": {"fn": "Example Org", "hasURL": "https://www.example.org/"}}

# The portal's answers about the installation's appearance (Documentation/adr/0019-appearance.md): the original until a
# check sets the operator's
ORIGINAL_APPEARANCE = {"original": True, "title": "GS1 Digital Link Resolver Suite CE", "customLogo": False, "logo": "logo.svg",
                       "customIcon": False, "icon": "favicon.png"}
APPEARANCE = dict(ORIGINAL_APPEARANCE)
APPEARANCE_CSS = ":root { --gs1-blue: #1A3D2B; --gs1-blue-dark: #11291D; --gs1-orange: #E8B100; --action: #8A1538; }\n"
# A PNG of 1×1 pixel
LOGO_PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8cf"
                         "c0f01f0005000201a1c5ab8a0000000049454e44ae426082")

results: list[tuple[bool, str]] = []
hits: list[tuple[str, str, str]] = []   # (upstream, method, path) of every request a replica received


def check(condition: bool, label: str) -> None:
    results.append((bool(condition), label))
    print(("PASS " if condition else "FAIL ") + label)


def host_accepted(host: str | None) -> bool:
    """Whether Werkzeug (the web servers behind the proxy) accepts this Host header."""
    if not host:
        return False
    try:
        from werkzeug.sansio.utils import get_host
    except ImportError:                                   # same rule: hostname characters and an optional port
        return re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", host) is not None
    try:
        get_host("http", host)
        return True
    except Exception:
        return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class StubDNS:
    """A DNS server for nginx's "resolver": A records for the service names, changed while nginx runs,
    as Docker's DNS changes when Compose adds or removes replicas. Other names: NXDOMAIN."""

    def __init__(self) -> None:
        self.records: dict[str, list[str]] = {}
        self.queries = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                data, peer = self.sock.recvfrom(512)
                self.sock.sendto(self.answer(data), peer)
            except OSError:
                return

    def answer(self, query: bytes) -> bytes:
        qid, _flags = struct.unpack("!HH", query[:4])
        labels, i = [], 12
        while query[i]:
            labels.append(query[i + 1:i + 1 + query[i]].decode("ascii", "replace"))
            i += 1 + query[i]
        question = query[12:i + 5]                       # name, type, class
        qtype = struct.unpack("!H", query[i + 1:i + 3])[0]
        name = ".".join(labels).lower()
        self.queries += 1
        addresses = list(self.records.get(name, [])) if qtype == 1 else []
        rcode = 0 if name in self.records else 3
        header = struct.pack("!HHHHHH", qid, 0x8180 | rcode, 1, len(addresses), 0, 0)
        answers = b"".join(struct.pack("!HHHIH", 0xC00C, 1, 1, 5, 4) + socket.inet_aton(a) for a in addresses)
        return header + question + answers


class Replica:
    """One replica of a service: an HTTP server on its own loopback address (127.0.0.x) and the service's
    port, answering every request with the service's name, its own address and the path it received."""

    def __init__(self, name: str, address: str, port: int) -> None:
        self.address = address

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append((name, self.command, self.path))
                kind, status, extra = "application/json", 200, {}
                if "slow-" in self.path:                  # a long answer, holding its connection (ADR 0031)
                    time.sleep(1.5)
                if self.path.endswith("/upstream-429"):   # the service's own 429 (the portal's sign-in throttle)
                    status, extra = 429, {"Retry-After": "99"}
                if name == "resolver" and self.path.startswith("/api/.well-known/gs1resolver"):
                    body = json.dumps(DESCRIPTION).encode()
                elif name == "portal" and self.path == "/portal/api/appearance":
                    body = json.dumps(APPEARANCE).encode()
                elif name == "portal" and self.path == "/portal/appearance.css":
                    body, kind = APPEARANCE_CSS.encode(), "text/css"
                elif name == "portal" and self.path.startswith(("/portal/appearance/logo", "/portal/appearance/icon")):
                    body, kind = LOGO_PNG, "image/png"
                else:
                    body = json.dumps({"upstream": name, "replica": address, "path": self.path,
                                       "host": self.headers.get("Host"),
                                       "realIp": self.headers.get("X-Real-IP"),
                                       "forwardedFor": self.headers.get("X-Forwarded-For")}).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                for header, value in extra.items():
                    self.send_header(header, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer((address, port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def nginx_version() -> tuple[int, ...]:
    run = subprocess.run([NGINX, "-v"], capture_output=True, text=True)
    found = re.search(r"nginx/(\d+)\.(\d+)\.(\d+)", run.stderr + run.stdout)
    return tuple(int(x) for x in found.groups()) if found else ()


def free_port_on(addresses: list[str]) -> int:
    """A port that is free on every one of these loopback addresses."""
    for _ in range(50):
        port = free_port()
        try:
            for address in addresses:
                with socket.socket() as s:
                    s.bind((address, port))
            return port
        except OSError:
            continue
    raise RuntimeError("no common free port")


def start_nginx(workdir: Path, dns: StubDNS, ports: dict[str, int]) -> tuple[subprocess.Popen, int]:
    """nginx with the real configuration; the service names keep their names (the stub DNS answers them)
    and get free ports; Docker's DNS becomes the stub, asked again after one second instead of ten."""
    listen = free_port()
    (workdir / "logs").mkdir(exist_ok=True)           # nginx's built-in error log, before it reads the file
    conf = NGINX_CONF.read_text()
    conf = re.sub(r"^user\s+\S+;\n", "", conf, flags=re.M)
    conf = conf.replace("/var/log/nginx/error.log", str(workdir / "error.log"))
    conf = conf.replace("/var/log/nginx/access.log", str(workdir / "access.log"))
    conf = conf.replace("/var/run/nginx.pid", str(workdir / "nginx.pid"))
    conf = conf.replace("listen 80;", f"listen 127.0.0.1:{listen};")
    conf = conf.replace(MOUNT_PATH, str(HOME_DIR))
    conf = conf.replace(API_ACCESS_PATH, str(workdir / "api-access.conf"))
    conf = conf.replace(REAL_IP_PATH, str(workdir / "real-ip.conf"))
    conf = conf.replace(ACCESS_LOG_PATH, str(workdir / "access-log.conf"))
    conf = conf.replace(PORTAL_HOST_PATH, str(workdir / "portal-host.conf"))
    for name in LIMIT_FILES:
        conf = conf.replace(f"/etc/nginx/{name}.conf", str(workdir / f"{name}.conf"))
    write_api_access(workdir, {})                      # as the container starts without the settings: closed
    for service, port in ports.items():
        conf = conf.replace(f"{service}:{PORTS[service]}", f"{service}:{port}")
    conf = conf.replace("resolver 127.0.0.11 valid=10s", f"resolver 127.0.0.1:{dns.port} valid=1s")
    # Every temporary folder in the work folder: a build's defaults (/var/lib/nginx on Ubuntu,
    # /var/cache/nginx in nginx.org's packages) cannot be created by a user who is not root.
    temp = "".join(f"    {kind}_temp_path {workdir}/{kind};\n"
                   for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    conf = conf.replace("http {", "http {\n" + temp, 1)
    (workdir / "nginx.conf").write_text(conf)
    test = subprocess.run([NGINX, "-t", "-q", "-c", str(workdir / "nginx.conf"), "-p", str(workdir)],
                          capture_output=True, text=True)
    if test.returncode:
        message = " / ".join(line for line in test.stderr.splitlines() if "[alert]" not in line)
        check(False, f"nginx accepts the configuration ({message})")
        raise SystemExit(1)
    proc = subprocess.Popen([NGINX, "-c", str(workdir / "nginx.conf"), "-p", str(workdir), "-g", "daemon off;"])
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", listen), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    return proc, listen


def write_api_access(workdir: Path, settings: dict[str, str]) -> str:
    """Runs api-access.sh as the container's entrypoint does, with these settings and a routing table whose default
    gateway is 127.0.0.1 (the address the test's requests come from); returns what it printed. Unless the settings
    name a request limit, the test's own address is exempt from them (ADR 0031): the other checks send requests in
    bursts; limits_checks() tests the limits themselves."""
    (workdir / "route").write_text("Iface\tDestination\tGateway\tFlags\neth0\t00000000\t0100007F\t0003\n"
                                   "eth0\t000011AC\t00000000\t0001\n")
    if not any(name.startswith("PROXY_LIMIT_") for name in settings):
        settings = {**settings, "PROXY_LIMIT_EXEMPT": "127.0.0.0/8"}
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "API_ACCESS_FILE": str(workdir / "api-access.conf"),
           "REAL_IP_FILE": str(workdir / "real-ip.conf"), "API_ACCESS_ROUTES": str(workdir / "route"),
           "LIMITS_DIR": str(workdir), "ACCESS_LOG_FILE": str(workdir / "access-log.conf"),
           "PORTAL_HOST_FILE": str(workdir / "portal-host.conf"), **settings}
    run = subprocess.run(["sh", str(API_ACCESS_SCRIPT)], env=env, capture_output=True, text=True)
    check(run.returncode == 0, f"api-access.sh runs with {settings or 'no settings'}" + (f" ({run.stderr.strip()})" if run.returncode else ""))
    return run.stderr


def reload_nginx(workdir: Path) -> None:
    """nginx reads its configuration again (a container restarted with other settings), and its new workers answer."""
    before = (workdir / "error.log").read_text() if (workdir / "error.log").exists() else ""
    run = subprocess.run([NGINX, "-c", str(workdir / "nginx.conf"), "-p", str(workdir), "-s", "reload"],
                         capture_output=True, text=True)
    check(run.returncode == 0, "nginx reloads with the file api-access.sh wrote" + (f" ({run.stderr.strip()})" if run.returncode else ""))
    time.sleep(0.6)                                    # the old workers finish, the new ones take the requests
    new = ((workdir / "error.log").read_text() if (workdir / "error.log").exists() else "")[len(before):]
    check("[emerg]" not in new, "…and accepts it" + (f" ({new.strip()[-300:]})" if "[emerg]" in new else ""))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url: str, accept: str = "*/*", headers: dict[str, str] | None = None, method: str = "GET",
          data: bytes | None = None):
    opener = urllib.request.build_opener(NoRedirect)
    request = urllib.request.Request(url, headers={"Accept": accept, **(headers or {})}, method=method, data=data)
    try:
        with opener.open(request) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read().decode("utf-8", "replace")


def routing_checks(base: str) -> None:
    status, headers, body = fetch(base + "/")
    check(status == 200 and "text/html" in headers.get("Content-Type", ""), "GET / → 200 text/html")
    check('id="site-nav"' in body, "GET / serves the home page, not the resolver")
    csp = headers.get("Content-Security-Policy", "")
    check("default-src 'self'" in csp and "frame-ancestors 'none'" in csp, "GET / carries the Content Security Policy")
    check(headers.get("X-Content-Type-Options") == "nosniff", "GET / carries X-Content-Type-Options")

    status, _, body = fetch(base + "/?utm_source=test")
    check(status == 200 and 'id="site-nav"' in body, "GET /?query → home page")

    status, _, body = fetch(base + "/", accept="application/json")
    check(status == 200 and 'id="site-nav"' in body, "GET / with Accept: application/json → home page (no resolver content at /)")

    check('<a href="/portal/privacy" data-i18n="footer.privacy">' in body,
          "the home page's footer links to the installation's privacy notice (ADR 0017)")
    check('<img src="/home/logo.svg"' in body and "gs1-logo.png" not in body,
          "the home page shows the project's logo, not GS1's (backlog item 7.3)")
    for asset, kind in [("home.css", "text/css"), ("home.js", "javascript"), ("logo.svg", "image/svg+xml"),
                        ("gs1-logo.png", "image/png"), ("favicon.png", "image/png")]:
        status, headers, _ = fetch(base + "/home/" + asset)
        check(status == 200 and kind in headers.get("Content-Type", ""), f"GET /home/{asset} → 200 {kind}")

    for path in ["/home", "/home/"]:
        status, headers, _ = fetch(base + path)
        check(status == 301 and headers.get("Location", "").endswith("/"), f"GET {path} → 301 to /")
    # the redirects nginx writes itself carry the path alone, whatever Host the client sent (ADR 0039, finding F-022)
    for path, target in (("/home", "/"), ("/home/", "/"), ("/portal", "/portal/")):
        status, headers, _ = fetch(base + path, headers={"Host": "evil.example"})
        check(status == 301 and headers.get("Location") == target,
              f"GET {path} with a forged Host → 301 to {target}, a path without the forged name ({headers.get('Location')})")

    status, _, _ = fetch(base + "/home/does-not-exist.txt")
    check(status == 404, "GET /home/<unknown> → 404 (no directory listing, no fall-through)")

    expectations = [
        ("/01/09506000134352", "resolver", "/api/01/09506000134352"),
        ("/01/09506000134352/10/ABC123?linkType=gs1:pip", "resolver", "/api/01/09506000134352/10/ABC123?linkType=gs1:pip"),
        ("/homepage", "resolver", "/api/homepage"),
        # a value with "/" (%2F) and the ';' delimiter reach the resolver exactly as sent (URI Syntax 4.2, 4.11)
        ("/01/09506000134352/10/A%2FB?17=261231;3103=000189", "resolver", "/api/01/09506000134352/10/A%2FB?17=261231;3103=000189"),
        ("/portal/", "portal", "/portal/"),
        # an EPC binary string (item 1.6) is a single segment for the resolver
        ("/eh30164596f40c0e5cbe991a83", "resolver", "/api/eh30164596f40c0e5cbe991a83"),
    ]
    for path, upstream, received in expectations:
        status, _, body = fetch(base + path)
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
        check(status == 200 and data.get("upstream") == upstream and data.get("path") == received,
              f"GET {path} → {upstream} ({received}), unchanged")
        # The Host header nginx sends must be one the upstream's Werkzeug accepts: with "proxy_pass
        # http://resolver_web/…" and no Host header, nginx sent "resolver_web", which Werkzeug 3.1 refuses
        # (an underscore is not a hostname character), so every resolution through the proxy was a 500.
        check(host_accepted(data.get("host")), f"GET {path}: Host header {data.get('host')!r} accepted by Werkzeug")

    status, _, body = fetch(base + "/.well-known/gs1resolver")
    check(status == 200 and json.loads(body).get("contact", {}).get("fn") == "Example Org",
          "GET /.well-known/gs1resolver → resolver description file, unchanged")


def api_reached(base: str, path: str = "/api/docs", forwarded: str | None = None, method: str = "GET") -> tuple[int, bool]:
    """The status of a request for the data entry API through the proxy and whether data-entry-service received it."""
    before = len(hits)
    status, _, _ = fetch(base + path, headers={"X-Forwarded-For": forwarded} if forwarded else None, method=method,
                         data=b"{}" if method == "POST" else None)
    return status, any(h[0] == "data-entry" for h in hits[before:])


def api_access_checks(base: str, workdir: Path) -> None:
    """The official data entry API through the proxy (ADR 0021). Starts with the file of a container started without
    the settings; ends open to 127.0.0.1, for the replica checks."""
    for path, method in (("/api/docs", "GET"), ("/api/new", "POST"), ("/api/01/09506000134352", "GET"),
                         ("/swaggerui/swagger-ui.css", "GET")):
        status, reached = api_reached(base, path, method=method)
        check(status == 403 and not reached, f"without DATA_ENTRY_API_ALLOW: {method} {path} → 403 from the proxy, "
              f"data-entry-service never reached ({status})")
    status, reached = api_reached(base, forwarded="127.0.0.1")
    check(status == 403 and not reached, "…and an X-Forwarded-For naming an address changes nothing")
    status, _, body = fetch(base + "/portal/")
    check(status == 200 and json.loads(body).get("upstream") == "portal", "…while the portal is still reached")
    status, _, body = fetch(base + "/01/09506000134352")
    check(status == 200 and json.loads(body).get("upstream") == "resolver", "…and the resolver too")

    printed = write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1"})
    reload_nginx(workdir)
    check("open to: 127.0.0.1" in printed, "api-access.sh says to whom /api is open")
    for path, received in (("/api/docs", "/api/docs"), ("/swaggerui/swagger-ui.css", "/swaggerui/swagger-ui.css")):
        status, _, body = fetch(base + path)
        data = json.loads(body) if status == 200 else {}
        check(status == 200 and data.get("upstream") == "data-entry" and data.get("path") == received
              and host_accepted(data.get("host")), f"DATA_ENTRY_API_ALLOW=127.0.0.1: GET {path} → data-entry ({received}), unchanged")
    status, reached = api_reached(base, "/api/new", method="POST")
    check(status == 200 and reached, "…POST /api/new too")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "10.0.0.0/8, 203.0.113.0/24"})
    reload_nginx(workdir)
    status, reached = api_reached(base)
    check(status == 403 and not reached, "allowed networks without the test's address: 403")
    status, reached = api_reached(base, forwarded="203.0.113.9")
    check(status == 403 and not reached, "…and X-Forwarded-For is not believed from a peer that is not a trusted proxy")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "203.0.113.0/24", "PROXY_TRUSTED_PROXIES": "127.0.0.1"})
    reload_nginx(workdir)
    status, reached = api_reached(base, forwarded="203.0.113.9")
    check(status == 200 and reached, "behind a trusted proxy (PROXY_TRUSTED_PROXIES): the client it names is allowed")
    status, reached = api_reached(base, forwarded="203.0.113.9, 198.51.100.7")
    check(status == 403 and not reached, "…the address the proxy appended counts, not one the client wrote before it")
    status, reached = api_reached(base)
    check(status == 403 and not reached, "…and the proxy's own address is not allowed by being trusted")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "203.0.113.0/24", "PROXY_BIND_ADDRESS": "127.0.0.1"})
    reload_nginx(workdir)
    status, reached = api_reached(base, forwarded="203.0.113.9")
    check(status == 200 and reached, "PROXY_BIND_ADDRESS=127.0.0.1: the host's proxy, at the container's gateway, is trusted")
    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "203.0.113.0/24", "PROXY_BIND_ADDRESS": "0.0.0.0"})
    reload_nginx(workdir)
    status, reached = api_reached(base, forwarded="203.0.113.9")
    check(status == 403 and not reached, "PROXY_BIND_ADDRESS=0.0.0.0: the gateway is not trusted (clients may arrive from it)")

    printed = write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "999.1.1.1 127.0.0.1/33 1::2::3 alll 127.0.0.1/",
                                         "PROXY_TRUSTED_PROXIES": "proxy.example"})
    reload_nginx(workdir)
    check(all(f"'{bad}' left out" in printed for bad in ("999.1.1.1", "127.0.0.1/33", "1::2::3", "alll", "127.0.0.1/",
                                                         "proxy.example")),
          "entries that are not addresses or networks are left out, each with a warning")
    status, reached = api_reached(base)
    check(status == 403 and not reached, "…nginx still starts, and they open nothing")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "all"})
    reload_nginx(workdir)
    status, reached = api_reached(base)
    check(status == 200 and reached, "DATA_ENTRY_API_ALLOW=all: open to every address")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1"})
    reload_nginx(workdir)


def seen_address(base: str, path: str, forwarded: str | None = None) -> tuple[str | None, str | None]:
    """X-Real-IP and X-Forwarded-For as the service behind the proxy received them."""
    status, _, body = fetch(base + path, headers={"X-Forwarded-For": forwarded} if forwarded else None)
    data = json.loads(body) if status == 200 else {}
    return data.get("realIp"), data.get("forwardedFor")


def client_address_checks(base: str, workdir: Path) -> None:
    """The client's address the services receive (finding F-004: the portal trusted the first X-Forwarded-For
    address, which the client writes). Ends with the file of a container started without trusted proxies."""
    write_api_access(workdir, {})
    reload_nginx(workdir)
    for path in ("/portal/", "/01/09506000134352", "/api/docs"):
        if path == "/api/docs":
            write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1"})
            reload_nginx(workdir)
        seen = seen_address(base, path, forwarded="198.51.100.66, 203.0.113.9")
        check(seen == ("127.0.0.1", "127.0.0.1"), f"no trusted proxy: {path} receives the connection's address alone in "
              f"X-Real-IP and X-Forwarded-For, whatever the client wrote ({seen})")
    seen = seen_address(base, "/portal/")
    check(seen == ("127.0.0.1", "127.0.0.1"), f"…and without X-Forwarded-For too ({seen})")

    write_api_access(workdir, {"PROXY_TRUSTED_PROXIES": "127.0.0.1"})
    reload_nginx(workdir)
    for path in ("/portal/", "/01/09506000134352"):
        seen = seen_address(base, path, forwarded="203.0.113.9")
        check(seen == ("203.0.113.9", "203.0.113.9"), f"behind a trusted proxy: {path} receives the client it named ({seen})")
    for first in ("198.51.100.1", "198.51.100.2", "10.0.0.1"):
        seen = seen_address(base, "/portal/", forwarded=f"{first}, 203.0.113.9")
        check(seen == ("203.0.113.9", "203.0.113.9"), f"…an address the client wrote before it ({first}) is dropped ({seen})")
    seen = seen_address(base, "/portal/", forwarded="garbage, 203.0.113.9")
    check(seen == ("203.0.113.9", "203.0.113.9"), f"…a malformed one too ({seen})")

    write_api_access(workdir, {"PROXY_TRUSTED_PROXIES": "127.0.0.1, 192.0.2.0/24"})
    reload_nginx(workdir)
    seen = seen_address(base, "/portal/", forwarded="198.51.100.1, 203.0.113.9, 192.0.2.10")
    check(seen == ("203.0.113.9", "203.0.113.9"), f"a chain of trusted proxies (a network included) is walked from its end ({seen})")

    write_api_access(workdir, {"PROXY_BIND_ADDRESS": "127.0.0.1"})
    reload_nginx(workdir)
    seen = seen_address(base, "/portal/", forwarded="198.51.100.1, 203.0.113.9")
    check(seen == ("203.0.113.9", "203.0.113.9"), f"PROXY_BIND_ADDRESS=127.0.0.1: the host's proxy names the client ({seen})")
    text = (workdir / "real-ip.conf").read_text()
    check("set_real_ip_from 127.0.0.1;" in text, "api-access.sh writes the gateway as a trusted proxy in real-ip.conf")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1"})
    reload_nginx(workdir)


def burst(base: str, path: str, count: int, forwarded: str | None = None, method: str = "GET",
          headers: dict[str, str] | None = None) -> list[tuple[int, dict, str]]:
    """count requests sent one after the other, as fast as possible."""
    sent = {**(headers or {}), **({"X-Forwarded-For": forwarded} if forwarded else {})}
    return [fetch(base + path, headers=sent, method=method, data=b"{}" if method == "POST" else None)
            for _ in range(count)]


def statuses(answers) -> list[int]:
    return [a[0] for a in answers]


HSTS = "max-age=31536000"


def hsts_checks(base: str) -> None:
    """HTTPS only, for browsers (ADR 0038, finding F-021): every answer to a request the host's proxy received over
    HTTPS (X-Forwarded-Proto: https) carries Strict-Transport-Security for a year, without includeSubDomains or
    preload; over plain HTTP, none. The home page and its files, the resolver, the portal, the closed data entry API
    and the description file: the locations with add_header of their own repeat it."""
    paths = ["/", "/home/home.css", "/01/09506000134352", "/portal/", "/api/docs", "/.well-known/gs1resolver"]
    for path in paths:
        _, headers, _ = fetch(base + path, headers={"X-Forwarded-Proto": "https"})
        check(headers.get("Strict-Transport-Security") == HSTS, f"HSTS: GET {path} over HTTPS → one year "
              f"({headers.get('Strict-Transport-Security')!r})")
    for proto in (None, "http"):
        seen = [path for path in paths if "Strict-Transport-Security" in
                fetch(base + path, headers={"X-Forwarded-Proto": proto} if proto else {})[1]]
        check(not seen, f"HSTS: none over plain HTTP (X-Forwarded-Proto {proto or 'absent'}) ({seen})")


def limits_checks(base: str, workdir: Path) -> None:
    """Request limits per client address (ADR 0031, finding F-013): what api-access.sh writes from PROXY_LIMIT_*, and
    the real nginx.conf refusing what goes beyond them, per address (an IPv6 address with its /64), before the
    service is reached. Ends with the test's address exempt again."""
    printed = write_api_access(workdir, {"PROXY_LIMIT_EXEMPT": ""})
    zones = (workdir / "limits-http.conf").read_text()
    check("limit_req_zone $limit_key zone=limit_resolve:10m rate=50r/s;" in zones
          and "limit_req_zone $limit_key zone=limit_portal:10m rate=30r/s;" in zones
          and "limit_req_zone $limit_key zone=limit_signin:10m rate=60r/m;" in zones
          and "limit_conn_zone $limit_key zone=limit_conn:10m;" in zones, "limits: the defaults' zones (50/s, 30/s, 60/min)")
    rules = {name: (workdir / f"{name}.conf").read_text() for name in LIMIT_FILES}
    check("limit_req zone=limit_resolve burst=100 nodelay;" in rules["limit-resolve"]
          and "limit_req zone=limit_portal burst=90 nodelay;" in rules["limit-portal"]
          and "limit_req zone=limit_signin burst=30 nodelay;" in rules["limit-signin"]
          and "limit_conn limit_conn 100;" in rules["limit-server"], "…and their bursts and connections, on by default")
    check("request limits per address: resolution 50/s, portal 30/s, sign-in 60/min, connections 100" in printed,
          "…api-access.sh says which limits apply")
    reload_nginx(workdir)
    answers = burst(base, "/01/09506000134352", 60)
    check(statuses(answers) == [200] * 60, "…a phone, or a burst within the default, is never refused")

    printed = write_api_access(workdir, {"PROXY_LIMIT_RESOLVE": "x", "PROXY_LIMIT_SIGNIN": "-1",
                                         "PROXY_LIMIT_EXEMPT": "nonsense 203.0.113.0/24"})
    check("PROXY_LIMIT_RESOLVE: 'x' is not a whole number; 50 kept" in printed and "PROXY_LIMIT_SIGNIN: '-1'" in printed
          and "rate=50r/s" in (workdir / "limits-http.conf").read_text() and "rate=60r/m" in (workdir / "limits-http.conf").read_text(),
          "…a value that is not a whole number keeps the default, with a warning")
    check("PROXY_LIMIT_EXEMPT: 'nonsense' left out" in printed and (workdir / "limit-exempt.conf").read_text().count(" 1;") == 1,
          "…an exempt entry that is not an address is left out")
    reload_nginx(workdir)

    # small limits, so a burst goes beyond them; the client named by a trusted proxy in front
    write_api_access(workdir, {"PROXY_LIMIT_RESOLVE": "1", "PROXY_LIMIT_PORTAL": "1", "PROXY_LIMIT_SIGNIN": "2",
                               "PROXY_LIMIT_CONNECTIONS": "1", "PROXY_LIMIT_EXEMPT": "198.51.100.0/24",
                               "PROXY_TRUSTED_PROXIES": "127.0.0.1", "DATA_ENTRY_API_ALLOW": "all"})
    reload_nginx(workdir)
    before = len(hits)
    answers = burst(base, "/01/09506000134352", 6, forwarded="203.0.113.50")
    reached = sum(1 for h in hits[before:] if h[0] == "resolver")
    # nginx serves the first request and a burst of two more at once (rate 1, burst 2), then refuses
    check(statuses(answers)[:3] == [200] * 3 and statuses(answers)[3:] == [429] * 3,
          f"resolution: beyond its rate and burst, 429 ({statuses(answers)})")
    refused = answers[-1]
    check(refused[1].get("Retry-After") == "1" and "text/plain" in refused[1].get("Content-Type", "")
          and "Too many requests" in refused[2], "…with Retry-After and a plain text, from the proxy itself")
    check(fetch(base + "/01/09506000134352", headers={"X-Forwarded-For": "203.0.113.50", "X-Forwarded-Proto": "https"})[1]
          .get("Strict-Transport-Security") == HSTS, "…and, over HTTPS, Strict-Transport-Security (ADR 0038)")
    check(reached == 3, f"…the refused requests never reach the resolver ({reached} reached it)")
    check(statuses(burst(base, "/", 1, forwarded="203.0.113.50")) == [429], "…the home page shares resolution's limit")
    check(statuses(burst(base, "/01/09506000134352", 3, forwarded="203.0.113.51")) == [200] * 3,
          "…another client address keeps its own share")
    check(statuses(burst(base, "/01/09506000134352", 8, forwarded="198.51.100.9")) == [200] * 8,
          "…an address of PROXY_LIMIT_EXEMPT is never limited")

    answers = burst(base, "/portal/api/records", 8, forwarded="203.0.113.60")
    check(statuses(answers)[:4] == [200] * 4 and 429 in statuses(answers),
          f"portal: beyond its rate and burst of three times as many, 429 ({statuses(answers)})")
    refused = answers[-1]
    check(refused[1].get("Retry-After") == "1" and "application/json" in refused[1].get("Content-Type", "")
          and json.loads(refused[2]).get("code") == "proxy.tooMany",
          "…as JSON with the message code the portal's pages show (proxy.tooMany)")
    check(fetch(base + "/portal/api/records", headers={"X-Forwarded-For": "203.0.113.60", "X-Forwarded-Proto": "https"})[1]
          .get("Strict-Transport-Security") == HSTS, "…and, over HTTPS, Strict-Transport-Security (ADR 0038)")
    check(statuses(burst(base, "/portal/api/v1/records", 1, forwarded="203.0.113.60")) == [429],
          "…the tenant API shares the portal's limit")

    answers = burst(base, "/portal/api/login", 4, forwarded="203.0.113.70", method="POST")
    check(statuses(answers) == [200, 200, 429, 429], f"sign-in: beyond its rate a minute, 429 ({statuses(answers)})")
    check(json.loads(answers[-1][2]).get("code") == "proxy.tooMany", "…as JSON with the message code")
    for path in ("/portal/api/password/forgot", "/portal/api/password/link", "/portal/api/password/link/check",
                 "/portal/api/sso/start"):
        check(statuses(burst(base, path, 1, forwarded="203.0.113.70", method="POST")) == [429],
              f"…{path} shares the sign-in limit")
    check(statuses(burst(base, "/portal/sso/callback?code=x&state=y", 1, forwarded="203.0.113.70")) == [429],
          "…so does the single sign-on callback")
    check(statuses(burst(base, "/portal/api/login/options", 1, forwarded="203.0.113.70")) == [200],
          "…the sign-in page's options are a portal request, not a sign-in")
    answers = burst(base, "/portal/upstream-429", 1, forwarded="203.0.113.71")
    check(statuses(answers) == [429] and answers[0][1].get("Retry-After") == "99"
          and json.loads(answers[0][2]).get("upstream") == "portal",
          "…a 429 of the portal itself passes through unchanged")

    answers = burst(base, "/01/09506000134352", 3, forwarded="2001:db8:5:6::1") + \
        burst(base, "/01/09506000134352", 1, forwarded="2001:db8:5:6:aaaa:bbbb:cccc:dddd")
    check(statuses(answers) == [200] * 3 + [429], f"IPv6: another address of the same /64 shares its limit ({statuses(answers)})")
    check(statuses(burst(base, "/01/09506000134352", 1, forwarded="2001:db8:5:7::1")) == [200],
          "…another /64 keeps its own")
    answers = burst(base, "/01/09506000134352", 3, forwarded="2001:db8::1") + \
        burst(base, "/01/09506000134352", 1, forwarded="2001:db8::2:3:4")
    check(statuses(answers) == [200] * 3 + [429], f"…a /64 written in short form too ({statuses(answers)})")

    answers = burst(base, "/api/docs", 8, forwarded="203.0.113.80")
    check(statuses(answers) == [200] * 8, f"the data entry API, for the addresses allowed, has no request rate ({statuses(answers)})")
    results_box = []
    slow = threading.Thread(target=lambda: results_box.append(fetch(base + "/api/slow-1", headers={"X-Forwarded-For": "203.0.113.90"})))
    slow.start()
    time.sleep(0.4)
    second = fetch(base + "/api/docs", headers={"X-Forwarded-For": "203.0.113.90"})
    other = fetch(base + "/api/docs", headers={"X-Forwarded-For": "203.0.113.91"})
    slow.join()
    check(second[0] == 429 and other[0] == 200 and results_box and results_box[0][0] == 200,
          f"connections: beyond PROXY_LIMIT_CONNECTIONS at once from one address, 429 ({second[0]}, {other[0]})")

    write_api_access(workdir, {"PROXY_LIMIT_RESOLVE": "0", "PROXY_LIMIT_PORTAL": "0", "PROXY_LIMIT_SIGNIN": "0",
                               "PROXY_LIMIT_CONNECTIONS": "0", "PROXY_TRUSTED_PROXIES": "127.0.0.1"})
    check(all("limit_" not in (workdir / f"{name}.conf").read_text() for name in LIMIT_FILES if name != "limits-http"),
          "0 turns each limit off (nothing written where it applies)")
    reload_nginx(workdir)
    check(statuses(burst(base, "/01/09506000134352", 20, forwarded="203.0.113.50")) == [200] * 20
          and statuses(burst(base, "/portal/api/login", 5, forwarded="203.0.113.70", method="POST")) == [200] * 5,
          "…and the same clients are served again")

    write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1"})
    reload_nginx(workdir)


def new_log_lines(workdir: Path, name: str, before: int) -> str:
    """What nginx wrote to a log of the work folder after the given size."""
    path = workdir / name
    return path.read_bytes()[before:].decode("utf-8", "replace") if path.exists() else ""


def log_size(workdir: Path, name: str) -> int:
    path = workdir / name
    return path.stat().st_size if path.exists() else 0


def access_log_checks(base: str, workdir: Path) -> None:
    """What the access log keeps (ADR 0043, finding F-025): by default the time, the method, the path's first segment,
    the status, the size and the time taken, never the client's address, the rest of the path, the query string, the
    User-Agent or the referrer; PROXY_ACCESS_LOG=full the whole line, =off nothing; the request limits' refusals
    reach the error log only with full. Runs after limits_checks(), whose refusals happened with the default."""
    errors = (workdir / "error.log").read_text() if (workdir / "error.log").exists() else ""
    check("limiting requests" not in errors and "limiting connections" not in errors,
          "by default, the request limits' refusals are not written to the error log (they name the client)")
    probe = {"X-Forwarded-For": "203.0.113.44", "User-Agent": "ProbeAgent/7", "Referer": "https://referrer.example/page"}
    serial = "/01/09506000134352/10/LOT7/21/SERIAL-4471?17=261231&linkType=gs1:pip"
    printed = write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1", "PROXY_TRUSTED_PROXIES": "127.0.0.1"})
    check("access log: minimal" in printed, "api-access.sh says the access log is minimal by default")
    check("$access_log_minimal { default 1; }" in (workdir / "access-log.conf").read_text()
          and "limit_req_log_level info;" in (workdir / "access-log.conf").read_text(),
          "…and writes the minimal log's choice, with the limits' refusals below the error log's level")
    dockerfile = (PACKAGE / "frontend_proxy_server" / "Dockerfile").read_text()
    baked = re.search(r"printf '%s\\n' ((?:'[^']*'\s*(?:\\\n\s*)?)+)> /etc/nginx/access-log\.conf", dockerfile)
    written = [line for line in (workdir / "access-log.conf").read_text().splitlines() if not line.startswith("#")]
    check(baked and re.findall(r"'([^']*)'", baked.group(1)) == written,
          "the image's baked access-log.conf is the minimal choice api-access.sh writes (if the script never runs)")
    reload_nginx(workdir)
    before = log_size(workdir, "access.log")
    paths = {serial: "/01", "/AbC9xQ0kLmN2pR4sT6uV8wY": "/...", "/portal/api/v1/records?gcp=950600": "/portal",
             "/.well-known/gs1resolver": "/.well-known", "/": "/", "/?utm_source=SERIAL": "/", "/favicon.ico": "/favicon.ico",
             "/8004/0950600013435CUSTOMER-NAME": "/8004"}
    for path in paths:
        fetch(base + path, headers=probe)
    time.sleep(0.3)
    lines = [line for line in new_log_lines(workdir, "access.log", before).splitlines() if line.strip()]
    check(len(lines) == len(paths), f"minimal: one line per request ({len(lines)} for {len(paths)})")
    areas = [line.split(" ")[2] if len(line.split(" ")) > 2 else "" for line in lines]
    check(areas == list(paths.values()), f"minimal: the path's first segment when it is a word or an AI, else /... ({areas})")
    joined = "\n".join(lines)
    for secret, what in (("203.0.113.44", "the client's address"), ("127.0.0.1", "the connection's address"),
                         ("SERIAL", "a serial number"), ("LOT7", "the rest of the path"), ("261231", "the query string"),
                         ("linkType", "the query string's names"), ("ProbeAgent", "the User-Agent"),
                         ("referrer.example", "the referrer"), ("CUSTOMER", "an identifier's value"),
                         ("AbC9xQ0", "a compressed link")):
        check(secret not in joined, f"minimal: no {what} in the access log")
    check(all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d (GET|HEAD) \S+ \d{3} \d+ \d+\.\d{3}", line)
              for line in lines), "minimal: time, method, area, status, size and time taken, nothing else")

    printed = write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1", "PROXY_TRUSTED_PROXIES": "127.0.0.1",
                                         "PROXY_ACCESS_LOG": " Full ", "PROXY_LIMIT_RESOLVE": "1",
                                         "PROXY_LIMIT_EXEMPT": ""})
    check("access log: full" in printed and "personal data" in printed, "full: api-access.sh says the log holds personal data")
    reload_nginx(workdir)
    before, errors_before = log_size(workdir, "access.log"), log_size(workdir, "error.log")
    answers = [fetch(base + serial, headers={**probe, "X-Forwarded-For": "203.0.113.45"}) for _ in range(4)]
    time.sleep(0.3)
    full = new_log_lines(workdir, "access.log", before)
    check("203.0.113.45" in full and "SERIAL-4471" in full and "17=261231" in full and "ProbeAgent/7" in full,
          "full: the client's address, the whole request line and the User-Agent")
    check(429 in statuses(answers) and "limiting requests" in new_log_lines(workdir, "error.log", errors_before),
          "full: a request limit's refusal is written to the error log, as before (warn)")

    printed = write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1", "PROXY_TRUSTED_PROXIES": "127.0.0.1",
                                         "PROXY_ACCESS_LOG": "off"})
    check("access log: off" in printed, "off: api-access.sh says so")
    reload_nginx(workdir)
    before = log_size(workdir, "access.log")
    fetch(base + serial, headers=probe)
    time.sleep(0.3)
    check(new_log_lines(workdir, "access.log", before).strip() == "", "off: no line in the access log")

    printed = write_api_access(workdir, {"DATA_ENTRY_API_ALLOW": "127.0.0.1", "PROXY_ACCESS_LOG": "verbose"})
    check("PROXY_ACCESS_LOG: 'verbose' is not minimal, full or off; minimal kept" in printed
          and "$access_log_minimal { default 1; }" in (workdir / "access-log.conf").read_text(),
          "another value: the minimal log, with a warning")
    reload_nginx(workdir)


PORTAL_NAME, RESOLVER_NAME = "portal.example.org", "id.example.org"


def answered_by(base: str, path: str, host: str, method: str = "GET",
                headers: dict[str, str] | None = None) -> tuple[int, str | None, list[str], dict]:
    """(status, Location, the upstreams that received the request, the headers) of a request made on a host name."""
    before = len(hits)
    status, answer, _ = fetch(base + path, headers={"Host": host, **(headers or {})}, method=method,
                              data=b"{}" if method == "POST" else None)
    return status, answer.get("Location"), [h[0] for h in hits[before:]], answer


def portal_host_checks(base: str, workdir: Path) -> None:
    """The portal on a host name of its own (ADR 0057, residual of finding F-021): with PORTAL_ORIGIN naming a host
    other than the resolver's, the portal answers on that name only and nothing else does there; on every other name
    the tenant API and the public files the home page reads stay and the portal's other paths are redirected to its
    name. The same host, a value that is not an address, or no resolver's name: one origin, as before."""
    printed = write_api_access(workdir, {})
    check("portal: on every name" in printed and "$host_redirect { default" in (workdir / "portal-host.conf").read_text(),
          "portal's name: without PORTAL_ORIGIN, one origin (the portal on every name)")
    status, location, seen, _ = answered_by(base, "/portal/", RESOLVER_NAME)
    check(status == 200 and seen == ["portal"], f"…the portal answers on the resolver's name ({status}, {seen})")

    printed = write_api_access(workdir, {"PORTAL_ORIGIN": " https://Portal.Example.org/ ", "FQDN": RESOLVER_NAME})
    reload_nginx(workdir)
    check(f"portal: on {PORTAL_NAME} only (https://{PORTAL_NAME})" in printed,
          f"portal's name: PORTAL_ORIGIN another host → the script says so ({printed.strip().splitlines()[-1]!r})")
    # on the portal's name: the portal, nothing else
    for path, method in (("/portal/", "GET"), ("/portal/login?next=1", "GET"), ("/portal/api/me", "GET"),
                         ("/portal/api/login", "POST"), ("/portal/api/v1/records", "GET"), ("/portal/appearance.css", "GET")):
        status, location, seen, _ = answered_by(base, path, PORTAL_NAME, method)
        check(status == 200 and seen == ["portal"], f"on the portal's name: {method} {path} → the portal ({status}, {seen})")
    status, location, seen, _ = answered_by(base, "/portal/", "Portal.Example.org:443")
    check(status == 200 and seen == ["portal"], f"…the name in capitals and with a port is the portal's ({status}, {seen})")
    status, location, seen, _ = answered_by(base, "/portal", PORTAL_NAME)
    check(status == 301 and location == "/portal/" and not seen, f"…/portal → 301 /portal/ ({status}, {location})")
    for path in ("/", "/01/09506000134352?linkType=all", "/01/09506000134352/10/A%2FB", "/.well-known/gs1resolver",
                 "/api/docs", "/swaggerui/", "/home/home.css", "/portalx", "/heartbeat"):
        status, location, seen, _ = answered_by(base, path, PORTAL_NAME)
        check(status == 302 and location == f"https://{RESOLVER_NAME}{path}" and not seen,
              f"on the portal's name: GET {path} → 302 to the resolver's name, same path, nothing reached "
              f"({status}, {location}, {seen})")
    status, location, seen, _ = answered_by(base, "/api/new", PORTAL_NAME, "POST")
    check(status == 302 and location == f"https://{RESOLVER_NAME}/api/new" and not seen,
          f"…POST /api/new too: the data entry API is not on the portal's name ({status}, {seen})")
    # on the resolver's name (and any other): the portal's addresses go to its name
    for host in (RESOLVER_NAME, "evil.example"):
        for path in ("/portal/", "/portal", "/portal/login?next=%2Fportal%2F", "/portal/api/me", "/portal/app.js",
                     "/portal/privacy", "/portal/about", "/portal/sso/callback?code=x&state=y", "/portal/api/about",
                     "/portal/api/appearance/x", "/portal/locales/en-GB.json"):
            status, location, seen, _ = answered_by(base, path, host)
            check(status == 302 and location == f"https://{PORTAL_NAME}{path}" and not seen,
                  f"on {host}: GET {path} → 302 to the portal's name, same path and query ({status}, {location}, {seen})")
    status, location, seen, _ = answered_by(base, "/portal/api/login", RESOLVER_NAME, "POST")
    check(status == 302 and location == f"https://{PORTAL_NAME}/portal/api/login" and not seen,
          f"…POST /portal/api/login (the sign-in's own location) too, the portal never reached ({status}, {seen})")
    status, location, seen, _ = answered_by(base, "/%70ortal/api/me", RESOLVER_NAME)
    check(status == 302 and location == f"https://{PORTAL_NAME}/%70ortal/api/me" and not seen,
          f"…a path written another way (/%70ortal/) is matched as nginx routes it ({status}, {location}, {seen})")
    for path, method in (("/portal/api/v1", "GET"), ("/portal/api/v1/records?page=2", "GET"),
                         ("/portal/api/v1/records", "POST"), ("/portal/api/appearance", "GET"),
                         ("/portal/appearance.css", "GET"), ("/portal/appearance/logo?v=1", "GET"),
                         ("/portal/appearance/icon", "GET"), ("/portal/logo.svg", "GET"), ("/portal/favicon.png", "GET")):
        status, location, seen, _ = answered_by(base, path, RESOLVER_NAME, method)
        check(status == 200 and seen == ["portal"],
              f"on the resolver's name: {method} {path} stays (tenant API, public files) ({status}, {seen})")
    for path, upstream in (("/01/09506000134352", "resolver"), ("/.well-known/gs1resolver", "resolver")):
        status, location, seen, _ = answered_by(base, path, RESOLVER_NAME)
        check(status == 200 and seen == [upstream], f"on the resolver's name: GET {path} → {upstream}, as before ({seen})")
    status, _, _, answer = answered_by(base, "/", RESOLVER_NAME)
    check(status == 200 and "Content-Security-Policy" in answer, "on the resolver's name: GET / → the home page")
    for host, path in ((PORTAL_NAME, "/"), (RESOLVER_NAME, "/portal/")):
        _, _, _, answer = answered_by(base, path, host, headers={"X-Forwarded-Proto": "https"})
        check(answer.get("Strict-Transport-Security") == HSTS, f"the redirect of {path} on {host} carries HSTS over HTTPS")

    # RESOLVER_PUBLIC_URL names the resolver before FQDN
    write_api_access(workdir, {"PORTAL_ORIGIN": "https://portal.example.org", "RESOLVER_PUBLIC_URL": "https://r.example.net/",
                               "FQDN": RESOLVER_NAME})
    reload_nginx(workdir)
    status, location, _, _ = answered_by(base, "/01/1", PORTAL_NAME)
    check(status == 302 and location == "https://r.example.net/01/1",
          f"portal's name: RESOLVER_PUBLIC_URL is the resolver's address before FQDN ({location})")
    # every name: a value that is not an address, no resolver's name
    for settings, said, label in (
            ({"PORTAL_ORIGIN": "https://x.example/; return 302 https://evil", "FQDN": RESOLVER_NAME},
             "is not an address like https://portal.example.org", "a value that is not an address"),
            ({"PORTAL_ORIGIN": "javascript:alert(1)", "FQDN": RESOLVER_NAME}, "is not an address", "another scheme"),
            ({"PORTAL_ORIGIN": "https://portal.example.org"}, "neither RESOLVER_PUBLIC_URL nor FQDN", "no resolver's name")):
        printed = write_api_access(workdir, settings)
        reload_nginx(workdir)
        written = (workdir / "portal-host.conf").read_text()
        status, location, seen, _ = answered_by(base, "/portal/", RESOLVER_NAME)
        check(said in printed and "evil" not in written and "javascript" not in written and status == 200
              and seen == ["portal"], f"portal's name: {label} → one origin, said ({status}, {seen})")
    one_origin_checks(base, workdir)
    write_api_access(workdir, {})                       # back to the start's settings for the checks that follow
    reload_nginx(workdir)


def one_origin_checks(base: str, workdir: Path) -> None:
    """One origin whose host is a name (ADR 0045 §2.6, F-027's residual (1)): the portal's pages answer on the
    resolver's name and on this machine's own addresses only; on any other name they are redirected there, while the
    tenant API, the public files the home page reads and the health check stay. localhost or an address as the
    resolver's host, or no resolver's name at all: the portal on every name, as before."""
    for settings, origin, label in (({"FQDN": RESOLVER_NAME}, f"https://{RESOLVER_NAME}", "FQDN alone"),
                                    ({"PORTAL_ORIGIN": "https://ID.example.org", "FQDN": RESOLVER_NAME},
                                     f"https://{RESOLVER_NAME}", "PORTAL_ORIGIN on the resolver's own host"),
                                    ({"RESOLVER_PUBLIC_URL": "http://R.example.net:8080/", "FQDN": RESOLVER_NAME},
                                     "http://r.example.net:8080", "RESOLVER_PUBLIC_URL before FQDN, its port kept")):
        printed = write_api_access(workdir, settings)
        reload_nginx(workdir)
        host = origin.split("//")[1].split(":")[0]
        check(f"portal: on {host} (one origin with the resolver, {origin})" in printed,
              f"one origin ({label}): the script names the portal's one name ({printed.strip().splitlines()[-1]!r})")
        for name in (host, host.upper() + ":443", "localhost", "127.0.0.1", "10.1.2.3", "[::1]"):
            status, location, seen, _ = answered_by(base, "/portal/login?next=1", name)
            check(status == 200 and seen == ["portal"],
                  f"one origin ({label}): the portal answers on {name} ({status}, {location}, {seen})")
    # the last settings above stay: the resolver on r.example.net:8080
    origin = "http://r.example.net:8080"
    for host in (RESOLVER_NAME, "evil.example", "org-domain.example.com"):
        for path in ("/portal/", "/portal", "/portal/login?next=%2Fportal%2F", "/portal/api/me", "/portal/app.js",
                     "/portal/sso/callback?code=x&state=y", "/portal/locales/en-GB.json", "/portal/api/about"):
            status, location, seen, _ = answered_by(base, path, host)
            check(status == 302 and location == origin + path and not seen,
                  f"one origin: on {host}, GET {path} → 302 to the resolver's name, same path and query, the portal "
                  f"never reached ({status}, {location}, {seen})")
    status, location, seen, _ = answered_by(base, "/portal/api/login", "evil.example", "POST")
    check(status == 302 and location == origin + "/portal/api/login" and not seen,
          f"one origin: POST /portal/api/login on another name → 302, the sign-in never reached ({status}, {seen})")
    status, location, seen, _ = answered_by(base, "/%70ortal/login", "evil.example")
    check(status == 302 and location == origin + "/%70ortal/login" and not seen,
          f"one origin: a path written another way (/%70ortal/) is matched as nginx routes it ({status}, {location})")
    for path, method in (("/portal/api/v1", "GET"), ("/portal/api/v1/records?page=2", "GET"),
                         ("/portal/api/v1/records", "POST"), ("/portal/api/appearance", "GET"),
                         ("/portal/appearance.css", "GET"), ("/portal/appearance/logo?v=1", "GET"),
                         ("/portal/appearance/icon", "GET"), ("/portal/logo.svg", "GET"), ("/portal/favicon.png", "GET"),
                         ("/portal/healthz", "GET")):
        status, location, seen, _ = answered_by(base, path, "evil.example", method)
        check(status == 200 and seen == ["portal"],
              f"one origin: on another name, {method} {path} stays (tenant API, public files, health) ({status}, {seen})")
    for path, upstream in (("/01/09506000134352", "resolver"), ("/.well-known/gs1resolver", "resolver"),
                           ("/portalx", "resolver")):
        status, location, seen, _ = answered_by(base, path, "evil.example")
        check(status == 200 and seen == [upstream],
              f"one origin: on another name, GET {path} → {upstream}, as before ({status}, {seen})")
    _, _, _, answer = answered_by(base, "/portal/", "evil.example", headers={"X-Forwarded-Proto": "https"})
    check(answer.get("Strict-Transport-Security") == HSTS, "one origin: the redirect carries HSTS over HTTPS")
    # localhost or an address as the resolver's host (a development set-up), or none: the portal on every name
    for settings, label in (({"FQDN": "localhost"}, "FQDN=localhost"),
                            ({"RESOLVER_PUBLIC_URL": "http://localhost:8080"}, "RESOLVER_PUBLIC_URL on localhost"),
                            ({"FQDN": "192.0.2.10"}, "an address as FQDN"),
                            ({"RESOLVER_PUBLIC_URL": "http://[2001:db8::1]:8080", "FQDN": "dev.localhost"},
                             "a .localhost name"),
                            ({}, "no resolver's name")):
        printed = write_api_access(workdir, settings)
        reload_nginx(workdir)
        status, location, seen, _ = answered_by(base, "/portal/", "evil.example")
        check("portal: on every name" in printed and status == 200 and seen == ["portal"],
              f"one origin ({label}): the portal on every name, said ({status}, {location}, {seen})")


class Cluster:
    """The replicas behind the proxy and the stub DNS that names them."""

    def __init__(self, dns: StubDNS, ports: dict[str, int]) -> None:
        self.dns, self.ports, self.replicas = dns, ports, {}

    def add(self, service: str, address: str) -> None:
        self.replicas[(service, address)] = Replica(UPSTREAM_NAMES[service], address, self.ports[service])
        self.dns.records[service] = self.dns.records.get(service, []) + [address]

    def forget(self, service: str, address: str) -> None:
        """Takes the address out of the DNS answer (Compose removed the container's name)."""
        self.dns.records[service] = [a for a in self.dns.records[service] if a != address]

    def stop(self, service: str, address: str) -> None:
        self.replicas.pop((service, address)).stop()


def replicas_seen(base: str, path: str, count: int) -> tuple[list[str], list[int]]:
    """The replica that answered each of `count` requests, and the statuses of those that failed."""
    seen, errors = [], []
    for _ in range(count):
        status, _, body = fetch(base + path)
        if status != 200:
            errors.append(status)
            continue
        seen.append(json.loads(body).get("replica"))
    return seen, errors


def wait_for(predicate, seconds: float = 8.0) -> float | None:
    """Seconds until predicate() held, or None."""
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        if predicate():
            return time.monotonic() - started
        time.sleep(0.2)
    return None


def startup_checks(base: str, cluster: Cluster) -> None:
    """nginx was started while portal-service had no address (a service still starting, or stopped)."""
    status, _, body = fetch(base + "/")
    check(status == 200 and 'id="site-nav"' in body, "nginx starts while a service name has no address yet")
    status, _, _ = fetch(base + "/portal/")
    check(status in (502, 503), f"…and answers that service's paths with an error meanwhile ({status})")
    # nginx asks the DNS in the background as it starts: the other services answer within moments.
    took = wait_for(lambda: fetch(base + "/01/09506000134352")[0] == 200, 3)
    check(took is not None, "…while the other services answer")
    cluster.add("portal-service", "127.0.0.4")
    took = wait_for(lambda: fetch(base + "/portal/")[0] == 200)
    check(took is not None, "the service is found once its name has an address, without restarting nginx"
          + (f" ({took:.1f} s)" if took is not None else ""))


def replica_checks(base: str, cluster: Cluster) -> None:
    resolve = "/01/09506000134352"
    seen, errors = replicas_seen(base, resolve, 6)
    check(not errors and set(seen) == {"127.0.0.2"}, "one replica of web-service: every request reaches it")

    cluster.add("web-service", "127.0.0.5")
    took = wait_for(lambda: "127.0.0.5" in replicas_seen(base, resolve, 4)[0])
    check(took is not None, "a second replica of web-service is found without restarting nginx")
    seen, errors = replicas_seen(base, resolve, 20)
    check(not errors and seen.count("127.0.0.2") >= 8 and seen.count("127.0.0.5") >= 8,
          f"two replicas share the requests ({seen.count('127.0.0.2')} / {seen.count('127.0.0.5')} of 20)")

    cluster.add("web-service", "127.0.0.6")
    took = wait_for(lambda: "127.0.0.6" in replicas_seen(base, resolve, 6)[0])
    check(took is not None, "a third replica is added the same way (scale up)")

    # Scale down: the containers stop before nginx has asked the DNS again; the requests that meet a
    # stopped replica go on to another one (proxy_next_upstream), so none of them fails.
    cluster.stop("web-service", "127.0.0.5")
    cluster.stop("web-service", "127.0.0.6")
    seen, errors = replicas_seen(base, resolve, 20)
    check(not errors and set(seen) == {"127.0.0.2"},
          "replicas stopped before the DNS changes: requests go to the remaining one, none fails"
          + (f" (errors {errors})" if errors else ""))
    cluster.forget("web-service", "127.0.0.5")
    cluster.forget("web-service", "127.0.0.6")
    time.sleep(2.5)                                       # longer than "valid" in the test configuration
    seen, errors = replicas_seen(base, resolve, 10)
    check(not errors and set(seen) == {"127.0.0.2"}, "after the DNS changes, the remaining replica answers alone")

    for service, first, second, path in (("portal-service", "127.0.0.4", "127.0.0.7", "/portal/"),
                                         ("data-entry-service", "127.0.0.3", "127.0.0.8", "/api/docs")):
        cluster.add(service, second)
        took = wait_for(lambda: second in replicas_seen(base, path, 4)[0])
        seen, errors = replicas_seen(base, path, 10)
        check(took is not None and not errors and set(seen) == {first, second},
              f"two replicas of {service} share {path}")
    check(cluster.dns.queries > 0, "nginx asked the DNS for the service names")


def browser_checks(base: str, port: int, shots: Path) -> None:
    expected_links = {
        "/portal/",
        "https://ref.gs1.org/standards/digital-link/",
        "https://www.gs1.org/",
        "https://github.com/gs1/GS1_DigitalLink_Resolver_CE",
    }
    with sync_playwright() as p:
        browser = p.chromium.launch()

        # Portuguese system, desktop
        context = browser.new_context(locale="pt-BR", viewport={"width": 1280, "height": 900})
        page = context.new_page()
        csp_errors = []
        page.on("console", lambda m: csp_errors.append(m.text) if "Content Security Policy" in m.text else None)
        # Google Fonts are not reachable from the test machine: answer them empty instead of waiting.
        page.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"),
                   lambda route: route.fulfill(status=200, body="", content_type="text/css"))
        page.goto(base + "/")
        page.locator("#operator").wait_for(state="visible")    # no wait_for_function: the page's CSP forbids eval

        hrefs = page.eval_on_selector_all("#site-nav a", "els => els.map(a => a.getAttribute('href'))")
        check(set(hrefs) == expected_links and len(hrefs) == 4, "menu has exactly the four requested links (the data entry API, closed by default, is not offered: ADR 0021)")
        internal = [h for h in hrefs if not h.startswith("https://")]
        check(all(h.startswith("/") and "//" not in h for h in internal),
              "links to this installation are root-relative (no domain in the page)")
        check(page.locator("html").get_attribute("lang") == "pt-BR", "Portuguese system → pt-BR")
        check(page.locator("h1").inner_text() == "Resolver GS1 Digital Link", "hero title in Portuguese")
        check(page.locator("#site-nav a[href='/portal/']").inner_text() == "Cadastro de links", "menu text in Portuguese")
        check(page.locator(".syntax, #resolver-root").count() == 0 and page.locator("main aside").count() == 0,
              "no GS1 Digital Link syntax box on the home page")
        check("não pela GS1 nem por qualquer Organização-Membro GS1" in page.locator("#notice").inner_text()
              and "responsável pelo seu uso" in page.locator("#notice").inner_text(),
              "footer notice in Portuguese: community software, operator responsible")
        check(page.locator(".site-footer a[href='/portal/privacy']").inner_text() == "Aviso de privacidade",
              "footer link to the privacy notice, in Portuguese")
        operator_link = page.locator("#operator-name a")
        check(operator_link.count() == 1 and operator_link.get_attribute("href") == "https://www.example.org/"
              and operator_link.evaluate("a => a.firstChild.textContent") == "Example Org"
              and operator_link.locator(".visually-hidden").inner_text() == "(site externo)",
              "operator from the description file, linked to contact.hasURL as an external link")
        check(page.locator("#nav-toggle").is_hidden() and page.locator("#site-nav").is_visible(),
              "desktop: menu visible, no menu button")
        check(page.locator("a.ext").count() == 7 and
              page.locator("a.ext .visually-hidden").first.inner_text() == "(site externo)",
              "external links are marked (icon and accessible text)")
        page.screenshot(path=str(shots / "home-desktop-pt.png"), full_page=True)

        # Without hasURL, or with an address that is not a web address, the name is plain text
        for url, label in ((None, "no hasURL"), ("javascript:alert(1)", "javascript: address"),
                           ("ftp://example.org/", "ftp address")):
            if url is None:
                DESCRIPTION["contact"].pop("hasURL", None)
            else:
                DESCRIPTION["contact"]["hasURL"] = url
            page.goto(base + "/")
            page.locator("#operator").wait_for(state="visible")    # no wait_for_function: the page's CSP forbids eval
            check(page.locator("#operator-name a").count() == 0 and page.locator("#operator-name").inner_text() == "Example Org",
                  f"operator as plain text ({label})")
        DESCRIPTION["contact"]["hasURL"] = "https://www.example.org/"

        page.select_option("#locale", "en-GB")
        check(page.locator("h1").inner_text() == "GS1 Digital Link resolver", "language menu switches to English live")
        cookies = {c["name"]: c["value"] for c in context.cookies()}
        stored = page.evaluate("localStorage.getItem('gs1resolver.portal.locale')")
        check(cookies.get("gs1resolver_lang") == "en-GB" and stored == "en-GB",
              "choice written to the shared cookie and the portal's storage key")
        check(page.title() == "GS1 Digital Link Resolver Suite CE", "page title")
        page.screenshot(path=str(shots / "home-desktop-en.png"), full_page=True)

        page.locator(".card-main h3 a").click()
        page.wait_for_load_state()
        check(page.url == base + "/portal/", "portal card opens /portal/ on the same host")
        check(not csp_errors, "no Content Security Policy violations" + (f": {csp_errors}" if csp_errors else ""))
        context.close()

        # Same page reached through another host name: the root follows the address bar
        context = browser.new_context(locale="en-GB")
        page = context.new_page()
        page.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"),
                   lambda route: route.fulfill(status=200, body="", content_type="text/css"))
        page.goto(f"http://localhost:{port}/")
        check("not by GS1 or any GS1 Member Organisation" in page.locator("#notice").inner_text()
              and page.locator("h1").inner_text() == "GS1 Digital Link resolver",
              "another host name → same page, footer notice in English")
        context.close()

        # English system but Portuguese chosen earlier on the resolver pages (cookie only)
        context = browser.new_context(locale="en-GB")
        context.add_cookies([{"name": "gs1resolver_lang", "value": "pt-BR", "url": base + "/"}])
        page = context.new_page()
        page.goto(base + "/")
        check(page.locator("html").get_attribute("lang") == "pt-BR", "gs1resolver_lang cookie honoured")
        context.close()

        # The interface languages (Documentation/adr/0014-interface-languages.md): Arabic right to left, Japanese
        for locale, expected, direction in (("ar-EG", "ar", "rtl"), ("ja-JP", "ja", "ltr")):
            context = browser.new_context(locale=locale)
            page = context.new_page()
            page.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"),
                       lambda route: route.fulfill(status=200, body="", content_type="text/css"))
            page.goto(base + "/")
            names = page.eval_on_selector_all("#locale option", "os => os.map(o => o.textContent)")
            check(page.locator("html").get_attribute("lang") == expected
                  and page.locator("html").get_attribute("dir") == direction
                  and page.locator("h1").inner_text() not in ("GS1 Digital Link resolver", "Resolver GS1 Digital Link")
                  and names == ["Deutsch", "English (UK)", "Español", "Français", "Italiano", "Português (Brasil)",
                                "Türkçe", "العربية", "हिन्दी", "中文（简体）", "日本語", "한국어"],
                  f"a {locale} browser → the home page in {expected}, {direction}, the menu naming every language in itself, "
                  "the Latin alphabet's first")
            context.close()

        # The installation's appearance set in the portal (ADR 0019): its title, logo and colours
        context = browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 900})
        page = context.new_page()
        csp_errors = []
        page.on("console", lambda m: csp_errors.append(m.text) if "Content Security Policy" in m.text else None)
        page.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"),
                   lambda route: route.fulfill(status=200, body="", content_type="text/css"))
        page.goto(base + "/")
        page.locator("#operator").wait_for(state="visible")
        check(page.locator(".site-header .product").inner_text() == "GS1 Digital Link Resolver Suite CE"
              and page.locator(".site-header .brand img").get_attribute("src") == "/home/logo.svg"
              and page.locator("link[href='/portal/appearance.css']").count() == 0
              and page.locator("link[rel='icon']").get_attribute("href") == "/home/favicon.png",
              "the original appearance: the project's title, logo and icon, no style sheet of the portal's")
        APPEARANCE.update(original=False, title="Acme Resolver", customLogo=True, logo="appearance/logo?v=abc",
                          customIcon=True, icon="appearance/icon?v=ic")
        page.goto(base + "/")
        page.locator("link[href='/portal/appearance.css']").wait_for(state="attached")
        page.wait_for_timeout(300)
        blue = page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--gs1-blue').trim()")
        check(page.locator(".site-header .product").inner_text() == "Acme Resolver"
              and page.locator(".site-footer .product").inner_text() == "Acme Resolver"
              and page.title() == "Acme Resolver" and blue == "#1A3D2B"
              and page.locator(".site-header .brand img").get_attribute("src") == "/portal/appearance/logo?v=abc"
              and page.evaluate("document.querySelector('.site-header .brand img').naturalWidth") == 1,
              f"the operator's appearance from the portal: title (header, footer, tab), logo and colours ({blue})")
        check(page.locator("link[rel='icon']").get_attribute("href") == "/portal/appearance/icon?v=ic"
              and page.locator("link[rel='icon']").count() == 1, "…and the operator's icon in the tab (favicon)")
        page.select_option("#locale", "pt-BR")
        check(page.locator(".site-header .product").inner_text() == "Acme Resolver" and page.title() == "Acme Resolver",
              "…kept when the language changes")
        check(not csp_errors, "…within the page's Content Security Policy" + (f": {csp_errors}" if csp_errors else ""))
        page.screenshot(path=str(shots / "home-appearance.png"), full_page=True)
        APPEARANCE.clear(); APPEARANCE.update(ORIGINAL_APPEARANCE)
        context.close()

        # Phone
        context = browser.new_context(locale="pt-BR", viewport={"width": 390, "height": 844},
                                      device_scale_factor=2, is_mobile=True, has_touch=True)
        page = context.new_page()
        page.route(re.compile(r"https://fonts\.(googleapis|gstatic)\.com/.*"),
                   lambda route: route.fulfill(status=200, body="", content_type="text/css"))
        page.goto(base + "/")
        toggle = page.locator("#nav-toggle")
        check(toggle.is_visible() and page.locator("#site-nav").is_hidden(), "phone: menu collapsed behind the button")
        page.screenshot(path=str(shots / "home-phone.png"), full_page=True)
        toggle.click()
        check(page.locator("#site-nav").is_visible() and toggle.get_attribute("aria-expanded") == "true",
              "phone: button opens the menu")
        page.screenshot(path=str(shots / "home-phone-menu.png"))
        page.keyboard.press("Escape")
        check(page.locator("#site-nav").is_hidden() and toggle.get_attribute("aria-expanded") == "false",
              "phone: Escape closes the menu")
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        check(scroll_width <= 390, "phone: no horizontal scrolling")
        context.close()

        # Without JavaScript: English fallback, menu visible, links still work
        context = browser.new_context(java_script_enabled=False, viewport={"width": 390, "height": 844})
        page = context.new_page()
        page.goto(base + "/")
        check(page.locator("h1").inner_text() == "GS1 Digital Link resolver" and
              page.locator("#site-nav").is_visible() and page.locator("#nav-toggle").is_hidden(),
              "without JavaScript: English text, menu visible")
        context.close()

        browser.close()


def main() -> int:
    if not shutil.which(NGINX):
        print(f"FAIL nginx not found ({NGINX})")
        return 1
    version = nginx_version()
    if version < RESOLVE_SINCE:
        print(f"FAIL nginx {'.'.join(map(str, version)) or '?'} is too old: \"resolve\" in upstream blocks needs "
              f"{'.'.join(map(str, RESOLVE_SINCE))} or later (set NGINX_BIN or install nginx from nginx.org)")
        return 1
    workdir = Path(tempfile.mkdtemp(prefix="home-test-"))
    shots = Path(os.environ.get("HOME_TEST_SCREENSHOTS", workdir / "screenshots"))
    shots.mkdir(parents=True, exist_ok=True)
    dns = StubDNS()
    ports = {service: free_port_on([f"127.0.0.{n}" for n in range(2, 10)]) for service in PORTS}
    cluster = Cluster(dns, ports)
    cluster.add("web-service", "127.0.0.2")
    cluster.add("data-entry-service", "127.0.0.3")
    proc, port = start_nginx(workdir, dns, ports)          # portal-service has no address yet
    try:
        base = f"http://127.0.0.1:{port}"
        startup_checks(base, cluster)
        routing_checks(base)
        hsts_checks(base)
        portal_host_checks(base, workdir)
        api_access_checks(base, workdir)
        client_address_checks(base, workdir)
        limits_checks(base, workdir)
        access_log_checks(base, workdir)
        replica_checks(base, cluster)
        browser_checks(base, port, shots)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed; screenshots in {shots}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
