"""Verify dashboard setup from the extracted executable on a fresh Windows runner."""
import sys
import time

import psutil
import requests
from playwright.sync_api import expect, sync_playwright


def main(pid):
    process = psutil.Process(pid)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and process.is_running():
        listeners = process.net_connections(kind="tcp")
        for listener in listeners:
            if listener.status != psutil.CONN_LISTEN or listener.laddr.port not in range(8000, 8005):
                continue
            url = f"http://127.0.0.1:{listener.laddr.port}"
            try:
                response = requests.get(url + "/ping", timeout=1)
                if response.ok and response.json().get("service") == "sensee":
                    verify_page(url)
                    return
            except (requests.RequestException, ValueError):
                continue
        time.sleep(1)
    raise RuntimeError("Extracted executable did not serve its dashboard")


def verify_page(url):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        page = browser.new_page()
        page.goto(url)
        page.get_by_role("button", name="Connect Android / Google TV").click()
        expect(page.get_by_role("button", name="Request TV code")).to_be_visible()
        expect(page.locator("input[name=host]")).to_be_editable()
        browser.close()


if __name__ == "__main__":
    main(int(sys.argv[1]))
