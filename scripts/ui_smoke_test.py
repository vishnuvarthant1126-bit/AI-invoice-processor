import re, sys, time
from playwright.sync_api import sync_playwright, expect
"""Browser smoke test of the running app (optional; needs `pip install playwright` + a Chromium).

    streamlit run app.py            # in one terminal, on an empty database
    python scripts/ui_smoke_test.py # in another; writes docs/screenshots/*.png
"""
import pathlib, tempfile
ROOT = str(pathlib.Path(__file__).resolve().parent.parent)
SHOTS=ROOT+"/docs/screenshots"
URL="http://localhost:8501"
def wait_idle(page, t=1.5):
    time.sleep(0.5)
    page.wait_for_function("() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=60000)
    time.sleep(t)
def nav(page, name):
    page.locator('[data-testid="stSidebar"]').get_by_text(name, exact=True).click(); wait_idle(page)
def upload(page, path):
    page.locator('input[type="file"]').set_input_files(path); wait_idle(page, 2)
with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width":1500,"height":1100})
    page.goto(URL); wait_idle(page, 3)
    # broken file
    upload(page, ROOT+"/data/samples/bad/truncated_invoice.pdf")
    expect(page.get_by_text("can't be processed")).to_be_visible()
    page.screenshot(path=SHOTS+"/01_upload_rejected.png")
    print("broken file rejected OK")
    # digital pdf
    upload(page, ROOT+"/data/samples/inv_001.pdf")
    page.get_by_role("button", name="Process invoice").click()
    expect(page.get_by_role("button", name=re.compile("Review this invoice"))).to_be_visible(timeout=60000)
    page.screenshot(path=SHOTS+"/02_upload_processed.png")
    page.get_by_role("button", name=re.compile("Review this invoice")).click(); wait_idle(page, 2)
    page.screenshot(path=SHOTS+"/03_review_digital.png", full_page=True)
    page.get_by_role("checkbox", name=re.compile("I compared every value")).check(force=True)
    page.get_by_role("button", name=re.compile("Approve")).click(); wait_idle(page, 2)
    expect(page.get_by_text(re.compile("Approved \\(revision"))).to_be_visible()
    print("digital approved OK")
    # scanned jpg: deliberately wrong total
    nav(page, "Upload")
    upload(page, ROOT+"/data/samples/inv_008.jpg")
    page.get_by_role("button", name="Process invoice").click()
    expect(page.get_by_role("button", name=re.compile("Review this invoice"))).to_be_visible(timeout=90000)
    page.get_by_role("button", name=re.compile("Review this invoice")).click(); wait_idle(page, 2)
    tb = page.get_by_role("textbox", name=re.compile("^Total"))
    print("scan total extracted:", tb.input_value())
    tb.fill("1162.13"); tb.press("Tab")
    page.get_by_role("button", name=re.compile("Save correction")).click(); wait_idle(page, 2)
    expect(page.get_by_text(re.compile("Must be fixed before approval"))).to_be_visible()
    page.screenshot(path=SHOTS+"/04_review_scan_mismatch.png", full_page=True)
    # try approving anyway -> blocked
    page.get_by_role("checkbox", name=re.compile("I compared every value")).check(force=True)
    page.get_by_role("checkbox", name=re.compile("I have checked the warnings")).check(force=True)
    page.get_by_role("button", name=re.compile("Approve")).click(); wait_idle(page, 2)
    expect(page.get_by_text(re.compile("Approval blocked"))).to_be_visible()
    print("mismatch blocked OK")
    tb = page.get_by_role("textbox", name=re.compile("^Total"))
    tb.fill("1126.13"); tb.press("Tab")
    page.get_by_role("checkbox", name=re.compile("I compared every value")).check(force=True)
    page.get_by_role("button", name=re.compile("Approve")).click(); wait_idle(page, 2)
    expect(page.get_by_text(re.compile("Approved \\(revision"))).to_be_visible()
    page.get_by_text(re.compile("^History")).click(); wait_idle(page,1)
    page.screenshot(path=SHOTS+"/05_approved_locked_history.png", full_page=True)
    print("scan corrected + approved OK")
    # reopen
    page.get_by_role("textbox", name="Reason for reopening").fill("Checking PO reference")
    page.get_by_role("button", name=re.compile("Reopen")).click(); wait_idle(page, 2)
    expect(page.get_by_text(re.compile("Reopened"))).to_be_visible()
    page.get_by_role("checkbox", name=re.compile("I compared every value")).check(force=True)
    page.get_by_role("button", name=re.compile("Approve")).click(); wait_idle(page, 2)
    expect(page.get_by_text(re.compile("Approved \\(revision"))).to_be_visible()
    print("reopen + re-approve OK")
    # records + csv
    nav(page, "Records & export")
    with page.expect_download() as dl:
        page.get_by_role("button", name=re.compile("Download approved")).click()
    dl.value.save_as(tempfile.gettempdir() + "/approved_invoices.csv")
    page.screenshot(path=SHOTS+"/06_records_export.png", full_page=True)
    print(open(tempfile.gettempdir() + "/approved_invoices.csv").read())
    nav(page, "Evaluation")
    page.get_by_role("button", name="Run evaluation").click(); wait_idle(page, 3)
    page.wait_for_timeout(8000); wait_idle(page, 2)
    page.screenshot(path=SHOTS+"/07_evaluation.png", full_page=True)
    b.close()
