"""
Approval by a second person in a real browser (Playwright/Chromium; Documentation/adr/0073-safety-critical-links.md,
section 4): the setting on the Organisation page's Security tab (how many people can approve, saved), the Approvals
item in the menu for the organisation's editors and administrators only, the editor's notice after a save held for
approval and on reopening the record, the Approvals screen (the lines, Waiting for another person and Withdraw for
one's own, Approve and Reject for another's, the reason asked), the record written once approved, in English and
Portuguese; a reason for change and an electronic signature (Documentation/adr/0075-reason-for-change-and-signature.md):
the Security tab, the editor's dialog (a wrong password asked again), the approver's signature, the History panel and
the audit trail.

  pip install -r portal/requirements.txt playwright mongomock && playwright install chromium
  python dev-tests/portal/test_approvals_e2e.py          # SCREENSHOTS=<folder> keeps a picture of each step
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
PORT, DATA_ENTRY_PORT = 8298, 3298
SHOTS = os.environ.get("SCREENSHOTS")
os.environ.update(DATA_ENTRY_URL=f"http://127.0.0.1:{DATA_ENTRY_PORT}/api", SESSION_TOKEN="tok",
                  PORTAL_CONFIG_DIR=CONFIG, PORTAL_DB_NAME=f"devtest_approvals_e2e_{os.getpid()}",
                  PORTAL_ORIGIN=f"http://127.0.0.1:{PORT}", PORTAL_COOKIE_SECURE="false",
                  RESOLVER_PUBLIC_URL="https://id.example.org", PORTAL_MONITOR_MINUTES="0")
os.environ.setdefault("PORTAL_DB_URI", "mongomock://")
os.environ["PORTAL_WORKER"] = "embedded"
sys.path[:0] = [HERE, PORTAL]

import csp_guard  # noqa: E402,F401  (fails the program on a Content-Security-Policy violation: ADR 0038)
import mock_data_entry  # noqa: E402
import users  # noqa: E402
import tenants  # noqa: E402
import app as portal  # noqa: E402
import second_factor_off  # noqa: E402,F401 — server administrators without a second factor (ADR 0072)
import approvals  # noqa: E402

users.create("root", "root-password-long", "admin", must_change=False)
acme = tenants.create("Acme Pharma", ["7891234"], "root")
for name, role in (("ana", "admin"), ("eva", "editor"), ("rui", "reader")):
    users.create(name, f"{name}-password-long", role, tenant=acme["id"], must_change=False)
for application, port in [(mock_data_entry.app, DATA_ENTRY_PORT), (portal.app, PORT)]:
    threading.Thread(target=make_server("127.0.0.1", port, application, threaded=True).serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{PORT}/portal/"
ORIGIN = {"Origin": f"http://127.0.0.1:{PORT}"}
G = "07891234000187"
failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"  → {str(detail)[:600]}"))
    if not condition:
        failures.append(name)


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.screenshot(path=os.path.join(SHOTS, name + ".png"), full_page=True)


def sign_in(browser, user, locale="en-GB"):
    page = browser.new_context(locale=locale, viewport={"width": 1280, "height": 900}).new_page()
    page.goto(BASE + "login")
    page.fill("#username", user); page.fill("#password", f"{user}-password-long"); page.click("#login-submit")
    page.wait_for_url(BASE + "#overview", timeout=5000)
    page.wait_for_timeout(500)
    return page


def open_record(page):
    page.goto(BASE + "#editor"); page.reload(); page.wait_for_timeout(800)       # a fresh editor, nothing unsaved
    page.fill("#key-value", G); page.wait_for_timeout(200)
    page.click("#open"); page.wait_for_timeout(1000)


def add_leaflet(page, url):
    page.click("#add"); page.wait_for_timeout(200)
    row = page.locator("#links .link-row").last
    row.locator(".link-type").select_option("gs1:epil")
    row.locator(".url").fill(url)
    page.wait_for_timeout(300)


def visible_text(page, selector):
    return page.inner_text(selector) if page.is_visible(selector) else ""


with sync_playwright() as p:
    browser = p.chromium.launch()
    ana = sign_in(browser, "ana")
    r = ana.request.post(BASE + "api/record", headers=ORIGIN, data={
        "key": "01", "value": G, "description": "Amoxicillin", "defaultLinkType": "gs1:pip",
        "links": [{"linkType": "gs1:pip", "url": "https://farma.example/pip", "title": "", "hreflang": ["en"]}]})
    assert r.status in (200, 201), r.text()
    check("before the setting, the menu has no Approvals item", not ana.is_visible(".sidebar-item[href='#approvals']"))

    # ------------------------------------------------------------ the setting on the Security tab
    ana.goto(BASE + "#organisation"); ana.wait_for_timeout(800)
    ana.click("#org-tab-security"); ana.wait_for_timeout(400)
    section = visible_text(ana, "#org-approval")
    check("the Security tab: the section, its explanation, off, and how many people can approve",
          "Approval by a second person" in section and "Whoever sent it cannot approve it" in section
          and "Off" in section and "2 people can approve" in section, section)
    ana.check("#org-approval-required"); ana.click("#org-save-approval"); ana.wait_for_timeout(800)
    check("…switched on and saved; the state says who and when",
          "switched on" in visible_text(ana, "#org-status")
          and "On · changed on" in visible_text(ana, "#org-approval-state")
          and "by ana" in visible_text(ana, "#org-approval-state"),
          (visible_text(ana, "#org-status"), visible_text(ana, "#org-approval-state")))
    shot(ana, "security-tab")

    # ------------------------------------------------------------ the editor
    eva = sign_in(browser, "eva")
    check("the Approvals item is in the menu of the organisation's editors", eva.is_visible(".sidebar-item[href='#approvals']"))
    rui = sign_in(browser, "rui")
    check("…not of its readers", not rui.is_visible(".sidebar-item[href='#approvals']"))
    open_record(eva)
    check("a record without a pending change shows no notice", not eva.is_visible("#approval-notice"))
    add_leaflet(eva, "https://farma.example/leaflet-v1.pdf")
    eva.click("#save"); eva.wait_for_timeout(1200)
    status = visible_text(eva, "#status")
    check("saving a patient leaflet: Sent for approval, the change named, the date, nothing written",
          status.startswith("Sent for approval.") and "+ gs1:epil" in status and "Until then nothing" in status
          and eva.is_visible("#status-approvals"), status)
    check("…the record's notice says the change is one's own", "a change you sent" in visible_text(eva, "#approval-notice"),
          visible_text(eva, "#approval-notice"))
    shot(eva, "editor-sent")
    check("…leaving the page does not warn of unsaved changes (the change waits)",
          eva.evaluate("() => hasUnsavedChanges()") is False)
    open_record(ana)
    notice = visible_text(ana, "#approval-notice")
    check("another editor opening the record: the notice names the author and the change, and links to the Approvals "
          "screen", "sent by eva" in notice and "+ gs1:epil" in notice and "See approvals" in notice, notice)
    shot(ana, "editor-pending")
    add_leaflet(ana, "https://farma.example/other.pdf")
    ana.click("#save"); ana.wait_for_timeout(1000)
    check("…another change of its safety-critical links is refused, naming the author",
          "already waits for approval, sent by eva" in visible_text(ana, "#status"), visible_text(ana, "#status"))

    # ------------------------------------------------------------ the Approvals screen
    eva.goto(BASE + "#approvals"); eva.wait_for_timeout(1000)
    row = visible_text(eva, "#approvals-body")
    check("the author's view: the record, the line in full, Waiting for another person and Withdraw, no Approve",
          "Waiting for (1)" not in row and "+ gs1:epil [en] https://farma.example/leaflet-v1.pdf" in row
          and "Waiting for another person" in row and "Withdraw" in row and "Approve" not in row
          and "Waiting for approval (1)" in visible_text(eva, "#approvals-heading"), row)
    ana.goto(BASE + "#approvals"); ana.wait_for_timeout(1000)
    row = visible_text(ana, "#approvals-body")
    check("another editor's view: the author, the way in, Approve, Reject and Open record",
          "eva" in row and "editor" in row and "Approve" in row and "Reject" in row and "Open record" in row, row)
    shot(ana, "approvals")
    ana.click("#approvals-body button:has-text('Approve')"); ana.wait_for_timeout(300)
    check("…approving asks first, naming the record and the change", "+ gs1:epil" in visible_text(ana, "#ask-text"),
          visible_text(ana, "#ask-text"))
    ana.click("#ask-ok"); ana.wait_for_timeout(1200)
    check("…approved: written, the list empty", "approved and written" in visible_text(ana, "#approvals-status")
          and ana.is_visible("#approvals-empty"), visible_text(ana, "#approvals-status"))
    open_record(ana)
    urls = ana.eval_on_selector_all("#links .url", "els => els.map(e => e.value)")
    check("…the record now has the leaflet; no notice", "https://farma.example/leaflet-v1.pdf" in urls
          and not ana.is_visible("#approval-notice"), urls)

    # ------------------------------------------------------------ reject with a reason
    open_record(eva)
    eva.locator("#links .link-row").last.locator(".url").fill("https://farma.example/leaflet-v2.pdf")
    eva.wait_for_timeout(300)
    eva.click("#save"); eva.wait_for_timeout(1200)
    ana.goto(BASE + "#approvals"); ana.wait_for_timeout(1000)
    check("a changed address: one line before → after",
          "~ gs1:epil [en] https://farma.example/leaflet-v1.pdf → https://farma.example/leaflet-v2.pdf"
          in visible_text(ana, "#approvals-body"), visible_text(ana, "#approvals-body"))
    ana.click("#approvals-body button:has-text('Reject')"); ana.wait_for_timeout(300)
    check("rejecting asks for an optional reason", ana.is_visible("#reject-reason")
          and "sent by eva" in visible_text(ana, "#reject-text"), visible_text(ana, "#reject-text"))
    ana.fill("#reject-reason", "Version 2 is not approved yet."); ana.click("#reject-ok"); ana.wait_for_timeout(1200)
    rejected = [d for d in approvals._col().find({"state": "rejected"})]
    check("…rejected, the reason kept", "rejected" in visible_text(ana, "#approvals-status") and len(rejected) == 1
          and rejected[0]["reason"] == "Version 2 is not approved yet.", visible_text(ana, "#approvals-status"))

    # ------------------------------------------------------------ an import's result
    badge = eva.evaluate("""() => importRow([4], "(01) 07891234000194", "Every unit", "Insulin", "pending", [],
        [{change: "added", linktype: "gs1:recallStatus"}, {change: "changed", linktype: "gs1:epil"}]).textContent""")
    check("an import's record sent for approval: its row says so, with the changes",
          "Sent for approval (+ gs1:recallStatus, ~ gs1:epil)" in badge, badge)

    # ------------------------------------------------------------ withdraw, in Portuguese
    open_record(eva)
    eva.locator("#links .link-row").last.locator(".url").fill("https://farma.example/leaflet-v3.pdf")
    eva.wait_for_timeout(300)
    eva.click("#save"); eva.wait_for_timeout(1200)
    eva_pt = sign_in(browser, "eva", "pt-BR")
    eva_pt.goto(BASE + "#approvals"); eva_pt.wait_for_timeout(1000)
    check("in Portuguese: Aprovações, Aguardando aprovação (1), Aguardando outra pessoa, Retirar",
          "Aguardando aprovação (1)" in visible_text(eva_pt, "#approvals-heading")
          and "Aguardando outra pessoa" in visible_text(eva_pt, "#approvals-body")
          and "Retirar" in visible_text(eva_pt, "#approvals-body")
          and eva_pt.inner_text(".sidebar-item[href='#approvals']").strip() == "Aprovações",
          visible_text(eva_pt, "#approvals-body"))
    shot(eva_pt, "approvals-pt")
    eva_pt.click("#approvals-body button:has-text('Retirar')"); eva_pt.wait_for_timeout(300)
    eva_pt.click("#ask-ok"); eva_pt.wait_for_timeout(1200)
    check("…withdrawn by its author", "retirada" in visible_text(eva_pt, "#approvals-status")
          and eva_pt.is_visible("#approvals-empty"), visible_text(eva_pt, "#approvals-status"))

    # ------------------------------------------------------------ a reason for change (ADR 0075 §2)
    portal.store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"approvalRequired": False}})
    ana.goto(BASE + "#organisation"); ana.reload(); ana.wait_for_timeout(900)
    ana.click("#org-tab-security"); ana.wait_for_timeout(400)
    check("the Security tab: the reason for change, its explanation, off",
          "Reason for changes of safety-critical links" in visible_text(ana, "#org-reason")
          and not ana.is_checked("#org-reason-required") and "Off" in visible_text(ana, "#org-reason-state"),
          visible_text(ana, "#org-reason"))
    ana.check("#org-reason-required"); ana.click("#org-save-reason"); ana.wait_for_timeout(800)
    check("…switched on and saved; the state says who", "now required" in visible_text(ana, "#org-status")
          and "On · changed on" in visible_text(ana, "#org-reason-state")
          and "by ana" in visible_text(ana, "#org-reason-state"), visible_text(ana, "#org-status"))
    open_record(eva)
    eva.locator("#links .link-row").last.locator(".url").fill("https://farma.example/leaflet-v4.pdf")
    eva.wait_for_timeout(300)
    eva.click("#save"); eva.wait_for_timeout(1000)
    check("saving a changed leaflet asks for the reason: the record, the change, the button waiting for a text",
          eva.is_visible("#reason-dialog") and f"/01/{G}" in visible_text(eva, "#reason-text")
          and "~ gs1:epil" in visible_text(eva, "#reason-changes") and eva.is_disabled("#reason-ok")
          and visible_text(eva, "#reason-ok") == "Save with this reason", visible_text(eva, "#reason-dialog"))
    shot(eva, "reason-dialog")
    eva.click("#reason-cancel"); eva.wait_for_timeout(500)
    stored = portal.read_entries(f"/01/{G}")[0]
    check("…cancelled: nothing saved, no error shown", not eva.is_visible("#reason-dialog")
          and not any("leaflet-v4" in l.get("href", "") for e in stored for l in e.get("links") or [])
          and not eva.is_visible("#status.is-error"))
    eva.click("#save"); eva.wait_for_timeout(1000)
    eva.fill("#reason-input", "Leaflet version 4 approved"); eva.click("#reason-ok"); eva.wait_for_timeout(1200)
    stored = portal.read_entries(f"/01/{G}")[0]
    check("…with the reason given: saved", any("leaflet-v4" in l.get("href", "") for e in stored
                                               for l in e.get("links") or [])
          and "saved" in visible_text(eva, "#status").lower(), visible_text(eva, "#status"))
    eva.click("#history-toggle"); eva.wait_for_timeout(800)
    check("…the History panel shows the reason under the version", "Reason: Leaflet version 4 approved"
          in visible_text(eva, "#history-list"), visible_text(eva, "#history-list"))
    ana.goto(BASE + "#audit"); ana.wait_for_timeout(1200)
    check("…and the audit trail in its Detail column", "Reason: Leaflet version 4 approved"
          in visible_text(ana, "#audit-body"), visible_text(ana, "#audit-body")[:300])
    eva.goto(BASE + "#records"); eva.wait_for_timeout(900)
    eva.click("#records-import"); eva.wait_for_timeout(400)
    check("the import dialog has an optional reason for change for every record", eva.is_visible("#import-reason")
          and "Reason for change (optional)" in eva.inner_text("label[for=import-reason]"))

    # ------------------------------------------------------------ an electronic signature (ADR 0075 §3)
    ana.goto(BASE + "#organisation"); ana.reload(); ana.wait_for_timeout(900)
    ana.click("#org-tab-security"); ana.wait_for_timeout(400)
    check("the Security tab: the electronic signature, its explanation and limits, off",
          "Electronic signature on safety-critical links" in visible_text(ana, "#org-signature")
          and "API keys cannot sign" in visible_text(ana, "#org-signature")
          and not ana.is_checked("#org-signature-required") and "Off" in visible_text(ana, "#org-signature-state"),
          visible_text(ana, "#org-signature"))
    ana.check("#org-signature-required"); ana.click("#org-save-signature"); ana.wait_for_timeout(800)
    check("…switched on and saved; the state says who", "Electronic signature required" in visible_text(ana, "#org-status")
          and "by ana" in visible_text(ana, "#org-signature-state"), visible_text(ana, "#org-status"))
    open_record(eva)
    eva.locator("#links .link-row").last.locator(".url").fill("https://farma.example/leaflet-v5.pdf")
    eva.wait_for_timeout(300)
    eva.click("#save"); eva.wait_for_timeout(1000)
    check("saving a changed leaflet asks to sign: the reason and the password, no code without two-step verification, "
          "the button waiting", eva.is_visible("#reason-dialog") and visible_text(eva, "#reason-title") == "Sign the change"
          and eva.is_visible("#reason-input") and eva.is_visible("#sign-password") and not eva.is_visible("#sign-code")
          and "Electronic signature of eva, meaning authorship" in visible_text(eva, "#sign-note")
          and eva.is_disabled("#reason-ok") and visible_text(eva, "#reason-ok") == "Sign and save",
          visible_text(eva, "#reason-dialog"))
    shot(eva, "signature-dialog")
    eva.fill("#reason-input", "Leaflet version 5"); eva.fill("#sign-password", "not-her-password")
    eva.click("#reason-ok"); eva.wait_for_timeout(1000)
    stored = portal.read_entries(f"/01/{G}")[0]
    check("…a wrong password: asked again with the error, the reason kept, the password cleared, nothing saved",
          eva.is_visible("#reason-dialog") and "not right" in visible_text(eva, "#sign-error")
          and eva.input_value("#reason-input") == "Leaflet version 5" and eva.input_value("#sign-password") == ""
          and not any("leaflet-v5" in l.get("href", "") for e in stored for l in e.get("links") or []),
          visible_text(eva, "#reason-dialog"))
    eva.fill("#sign-password", "eva-password-long"); eva.click("#reason-ok"); eva.wait_for_timeout(1200)
    stored = portal.read_entries(f"/01/{G}")[0]
    check("…the right password: saved", not eva.is_visible("#reason-dialog")
          and any("leaflet-v5" in l.get("href", "") for e in stored for l in e.get("links") or []),
          visible_text(eva, "#status"))
    open_record(eva)
    eva.click("#history-toggle"); eva.wait_for_timeout(800)
    check("…the History panel says who signed, with the meaning and the method",
          "Signed by eva (authorship, password)" in visible_text(eva, "#history-list"),
          visible_text(eva, "#history-list"))
    portal.store.col("tenants").update_one({"_id": acme["id"]}, {"$set": {"approvalRequired": True}})
    open_record(eva)
    eva.locator("#links .link-row").last.locator(".url").fill("https://farma.example/leaflet-v6.pdf")
    eva.wait_for_timeout(300)
    eva.click("#save"); eva.wait_for_timeout(1000)
    eva.fill("#reason-input", "Leaflet version 6"); eva.fill("#sign-password", "eva-password-long")
    eva.click("#reason-ok"); eva.wait_for_timeout(1200)
    ana.goto(BASE + "#approvals"); ana.reload(); ana.wait_for_timeout(1000)
    ana.click("#approvals-body button:has-text('Approve')"); ana.wait_for_timeout(300)
    ana.click("#ask-ok"); ana.wait_for_timeout(1000)
    check("approving a signed change asks the approver to sign: no reason asked, the meaning approval",
          ana.is_visible("#reason-dialog") and visible_text(ana, "#reason-title") == "Approve with a signature"
          and not ana.is_visible("#reason-input") and "meaning approval" in visible_text(ana, "#sign-note")
          and visible_text(ana, "#reason-ok") == "Sign and approve", visible_text(ana, "#reason-dialog"))
    shot(ana, "approval-signature-dialog")
    ana.fill("#sign-password", "ana-password-long"); ana.click("#reason-ok"); ana.wait_for_timeout(1200)
    event = portal.store.col("journal").find_one({"action": "update", "anchor": f"/01/{G}"},
                                                 sort=[("at", -1), ("_id", -1)]) or {}
    check("…signed: approved and written, the author's signature then the approver's",
          "approved and written" in visible_text(ana, "#approvals-status")
          and [(x["by"], x["meaning"]) for x in event.get("signatures") or []] == [("eva", "authorship"), ("ana", "approval")],
          (visible_text(ana, "#approvals-status"), event.get("signatures")))
    ana.goto(BASE + "#audit"); ana.wait_for_timeout(1200)
    check("…the audit trail shows both signatures in its Detail column",
          "Signed by eva (authorship, password)" in visible_text(ana, "#audit-body")
          and "Signed by ana (approval, password)" in visible_text(ana, "#audit-body"),
          visible_text(ana, "#audit-body")[:400])
    browser.close()

print(f"\n{len(failures)} failure(s)")
sys.exit(1 if failures else 0)
