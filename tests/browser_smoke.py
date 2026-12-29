"""Optional UI checks. Run with python -m tests.browser_smoke and Playwright installed."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from counterrow import Case, check
from counterrow.output import render_html, replay_sql

from .test_search import EXAMPLES, example


def exercise(page):
    domains = json.loads((EXAMPLES / "billing/domains.json").read_text())
    report = check(example("billing"), domains=domains)
    page.set_content(render_html(report))
    assert page.get_by_role("heading", name="Queries disagree").is_visible()
    assert page.locator("td.mark").all_text_contents() == ["4900", "9800"]
    assert page.get_by_label("Include items row 1").is_checked()
    assert page.locator(".check svg").count() == 1
    for width in (320, 390, 768, 840, 1024, 1366):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.get_by_label("Include items row 1").uncheck()
        assert page.locator("h1").inner_text() == "Queries agree"
        assert page.locator(".side + .side tbody").inner_text().endswith("4900")
        page.get_by_label("Include payments row 1").uncheck()
        assert page.get_by_label("Include items row 1").is_checked()
        assert page.get_by_text("No rows").count() == 2
        page.get_by_role("button", name="Reset").click()
        assert page.locator("td.mark").all_text_contents() == ["4900", "9800"]
    page.get_by_role("button", name="After", exact=True).click()
    assert "JOIN items" in page.locator("pre").inner_text()
    page.get_by_role("button", name="Schema", exact=True).click()
    assert "CREATE TABLE" in page.locator("pre").inner_text()
    page.get_by_role("button", name="Replay", exact=True).click()
    assert "COMMIT" in page.locator("pre").inner_text()
    page.get_by_role("button", name="Copy SQL").click()
    assert page.get_by_text("Copied", exact=True).count() == 1
    page.get_by_role("button", name="Run details").click()
    assert page.get_by_role("dialog").is_visible()
    page.keyboard.press("Escape")
    with TemporaryDirectory() as root, page.expect_download() as download:
        page.get_by_role("button", name="Download reproduction SQL").click()
        dest = Path(root) / "repro.sql"
        download.value.save_as(dest)
        assert dest.read_text() == replay_sql(report)


def main():
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        page.set_default_timeout(3500)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on(
            "request",
            lambda req: errors.append(req.url) if not req.url.startswith("blob:") else None,
        )
        exercise(page)
        clean = check(example("billing", "fixed.sql"), trials=10)
        odd = check(Case("", "SELECT '</script>'", "SELECT 'x'"))
        for report, expected in [(clean, "No difference found"), (odd, "Queries disagree")]:
            page.goto("about:blank")
            page.set_content(render_html(report))
            assert page.locator("h1").inner_text() == expected
            assert page.locator("#save").is_visible() == report.different
        assert not errors, errors
        browser.close()
    print("Passed report interactions, six viewport sizes and offline checks.")


if __name__ == "__main__":
    main()
