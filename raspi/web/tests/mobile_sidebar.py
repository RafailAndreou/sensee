"""Standalone mobile drawer regression. Requires Python Playwright and system Chromium."""
import mimetypes
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

WEB = Path(__file__).resolve().parents[1]


def run():
    paused = False
    configs = [{"id": str(i), "sound": "TV", "action": "Mute"} for i in (1, 2)]

    def serve(route):
        nonlocal paused, configs
        path = urlparse(route.request.url).path
        if path == "/gesture-control":
            if route.request.method == "POST":
                paused = route.request.post_data_json["paused"]
            route.fulfill(json={"mode": "paused" if paused else "listening"})
        elif path == "/configuration":
            if route.request.method == "POST":
                configs = route.request.post_data_json
            route.fulfill(json=configs, headers={"ETag": '"mock"'})
        elif path == "/ping":
            route.fulfill(json={})
        else:
            asset = WEB / (path.removeprefix("/web/").lstrip("/") or "index.html")
            if asset.is_file():
                route.fulfill(path=asset, content_type=mimetypes.guess_type(asset)[0])
            else:
                route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
        page.route("**/*", serve)
        page.goto("http://sensee.test/")
        cards = page.locator(".gesture-card")
        cards.first.locator('[data-direction="1"]').tap()
        expect(cards.first).to_have_attribute("data-id", "2")
        menu = page.locator("#sidebar-open-btn")
        backdrop = page.locator("#sidebar-backdrop")
        menu.tap()
        page.locator('[data-lang="el"]').tap()
        expect(menu).to_have_attribute("aria-label", "Άνοιγμα πλοήγησης")
        backdrop.tap(position={"x": 375, "y": 100})
        expect(backdrop).to_be_hidden()
        menu.tap()
        page.locator('[data-view="settings"]').tap()
        expect(backdrop).to_be_hidden()
        expect(page.locator("#dashboard-main")).to_be_focused()
        expect(page.locator('[data-view="settings"]')).to_have_class(re.compile("active"))
        toggle = page.locator("#gesture-control-toggle")
        toggle.tap()
        expect(page.locator("#gesture-control")).to_have_attribute("data-mode", "paused")
        toggle.tap()
        expect(page.locator("#gesture-control")).to_have_attribute("data-mode", "listening")
        page.set_viewport_size({"width": 1024, "height": 768})
        page.locator("#sidebar-toggle").click()
        menu.click()
        expect(page.locator("#app-sidebar")).to_be_visible()
        browser.close()


if __name__ == "__main__":
    run()
