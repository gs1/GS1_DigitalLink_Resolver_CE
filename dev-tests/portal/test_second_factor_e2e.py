#!/usr/bin/env python3
"""
The second factor in the browser (Documentation/adr/0072-second-factor.md): a server administrator without one is
taken to the set-up and cannot leave it but by signing out; the QR code, the key, a wrong and a right code, the
recovery codes shown once; the Options; the sign-in's second step with the app's code and with a recovery code; the
Organisation page's Security tab; the users list's state and reset; an organisation's editor asked to set it up after
the requirement is switched on.

Chromium (Playwright) against the portal and the in-memory stand-in for the data entry API, on mongomock. This
program does not import second_factor_off: the requirement for server administrators is the real one.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_second_factor_e2e.py
"""
import os
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.environ.get("PORTAL_DIR", os.path.join(HERE, "..", "..", "portal"))
CONFIG = tempfile.mkdtemp()
PORT, DATA_ENTRY_PORT = 8296, 3296
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_second_factor_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "embedded"
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import users  # noqa: E402
users.set_password("maria", "a-long-test-password")                 # a server administrator
import app as portal  # noqa: E402
import secondfactor  # noqa: E402
import tenants  # noqa: E402
import totp  # noqa: E402

for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
acme = tenants.create("Acme Foods", ["7891234"], "maria")
users.create("ana", "ana-password-long", "admin", tenant=acme["id"], must_change=False)
users.create("edu", "edu-password-long", "editor", tenant=acme["id"], must_change=False)
failures, errors = [], []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {detail}"))
    if not condition:
        failures.append(name)


def password_step(page, user, password):
    page.goto(BASE + "login")
    page.fill("#username", user)
    page.fill("#password", password)
    page.click("#login-submit")
    page.wait_for_timeout(900)


with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 900})
    page = context.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))

    # ------------------------------------------------------------------ the required set-up
    password_step(page, "maria", "a-long-test-password")
    page.wait_for_function("document.querySelector('#tf-secret').textContent.length > 30", timeout=5000)
    check("a server administrator without a second factor is taken to the set-up, told it is required",
          page.is_visible("#tf-dialog") and page.is_visible("#tf-setup-required") and page.is_visible("#tf-qr"))
    check("…the required set-up cannot be cancelled or closed, only confirmed or left by signing out",
          not page.is_visible("#tf-setup-cancel") and not page.is_visible("#tf-close")
          and page.is_visible("#tf-setup-logout"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    check("…Escape does not close it", page.is_visible("#tf-dialog"))
    secret = page.inner_text("#tf-secret").replace(" ", "")
    check("…the key is shown in groups of four, the QR code as an image", len(secret) == 32
          and page.get_attribute("#tf-qr", "src").startswith("data:image/svg+xml;base64,"))
    page.fill("#tf-setup-code", "000000" if totp.code_at(secret, totp.step_now()) != "000000" else "111111")
    page.click("#tf-setup-confirm")
    page.wait_for_timeout(600)
    check("…a wrong code is refused in the dialog", page.inner_text("#tf-setup-status").startswith("Wrong or already used"),
          page.inner_text("#tf-setup-status"))
    page.fill("#tf-setup-code", totp.code_at(secret, totp.step_now() - 1))
    page.click("#tf-setup-confirm")
    page.wait_for_timeout(800)
    codes = page.locator("#tf-codes-list li").all_inner_texts()
    check("…the right code turns it on and shows the ten recovery codes once", len(codes) == 10
          and page.inner_text("#tf-dialog-title") == "Two-step verification is on"
          and secondfactor.enabled(users.get("maria")), codes)
    page.click("#tf-codes-done")
    page.wait_for_timeout(800)
    check("the Options show it on, since when and how many recovery codes remain; turning off is disabled (required)",
          page.inner_text("#tf-badge") == "On" and "10 recovery codes left" in page.inner_text("#tf-since")
          and page.is_disabled("#tf-turn-off") and page.is_visible("#tf-required-note"))
    page.click("#options-close")
    page.evaluate("signOut()")
    page.wait_for_timeout(800)

    # ------------------------------------------------------------------ the second step
    password_step(page, "maria", "a-long-test-password")
    check("sign-in: after the password the page asks for the app's code, naming the user",
          page.is_visible("#code-form") and not page.is_visible("#login-form") and "maria" in page.inner_text("#code-lede"))
    page.fill("#code", "000001")
    page.click("#code-submit")
    page.wait_for_timeout(1000)
    check("sign-in: a wrong code is refused on the page", "login" in page.url and page.is_visible("#code-status"),
          page.url)
    page.click("#code-mode")
    check("sign-in: the page offers a recovery code instead", page.inner_text("#code-label") == "Recovery code"
          and page.get_attribute("#code", "maxlength") == "13")
    page.fill("#code", codes[0].lower())
    page.click("#code-submit")
    page.wait_for_timeout(1500)
    check("sign-in: a recovery code signs in, and the portal says how many remain",
          "#overview" in page.url and page.is_visible("#ask-dialog") and "9 left" in page.inner_text("#ask-text"),
          page.url)
    page.click("#ask-ok")

    # ------------------------------------------------------------------ the organisation's requirement
    page.goto(BASE + "#organisation?id=" + acme["id"])
    page.wait_for_timeout(1200)
    page.click("#org-tab-security")
    page.wait_for_timeout(400)
    check("the Organisation page has a Security tab with the requirement off", page.is_visible("#org-tf-required")
          and not page.is_checked("#org-tf-required"))
    page.check("#org-tf-required")
    page.click("#org-save-tf")
    page.wait_for_timeout(900)
    check("switching it on lists who has not set it up yet", "ana, edu" in page.inner_text("#org-tf-missing")
          and secondfactor.required_setting(acme["id"])["required"], page.inner_text("#org-panel"))
    page.goto(BASE + "#users")
    page.wait_for_timeout(1200)
    rows = {r.locator("td").first.inner_text().split(" ")[0]: r for r in page.locator("#users-body tr").all()}
    check("the users list shows each account's second factor",
          "Required — not set up" in rows["edu"].inner_text() and "On" in rows["maria"].inner_text())

    other = browser.new_context(locale="en-GB", viewport={"width": 1280, "height": 900}).new_page()
    other.on("pageerror", lambda e: errors.append(str(e)))
    password_step(other, "edu", "edu-password-long")
    other.wait_for_function("document.querySelector('#tf-secret').textContent.length > 30", timeout=5000)
    check("an organisation's editor is asked to set it up once the requirement is on",
          other.is_visible("#tf-setup-required"))
    edu_secret = other.inner_text("#tf-secret").replace(" ", "")
    other.fill("#tf-setup-code", totp.code_at(edu_secret, totp.step_now()))
    other.click("#tf-setup-confirm")
    other.wait_for_timeout(800)
    other.click("#tf-codes-done")
    other.wait_for_timeout(500)
    check("…and works once it is on", secondfactor.enabled(users.get("edu")) and other.is_visible("#options-dialog"))

    page.reload()                                    # the list again, with edu's second factor
    page.wait_for_timeout(1500)
    row = next(r for r in page.locator("#users-body tr").all() if r.locator("td").first.inner_text().startswith("edu"))
    row.get_by_role("button", name="Reset two-step").click()
    page.wait_for_timeout(300)
    page.click("#ask-ok")
    page.wait_for_timeout(1000)
    check("an administrator resets a user's second factor from the users list",
          not secondfactor.enabled(users.get("edu")) and "reset" in page.inner_text("#users-status"),
          page.inner_text("#users-status"))
    browser.close()

check("no script error in the pages", not errors, errors)
print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
