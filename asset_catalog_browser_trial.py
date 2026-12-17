#!/usr/bin/env python3
"""Real Chromium Library navigation and paged search over 10,000 catalog rows."""
import asyncio
import contextlib
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project


def asset_id(index):
    return hashlib.sha256(f"asset-catalog-browser/{index}".encode()).hexdigest()


def fixture(root):
    Project(root, create=True).close()
    with contextlib.closing(sqlite3.connect(root / "project.sqlite3")) as db:
        db.executemany("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", (
            (asset_id(i), "Archive E\u0301dition " + str(i) if i % 20 == 0 else "Daily shot " + str(i),
             3840 if i % 3 == 0 else 1920, 2160 if i % 3 == 0 else 1080, 1, 24, 72)
            for i in range(10_000)
        ))
        db.commit()


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-catalog-trial-") as directory:
        home = Path(directory)
        large, small = home / "large-catalogue", home / "library-shell"
        fixture(large)
        Project(small, create=True).close()
        workspaces = [Workspace(large), Workspace(small)]
        collection = load_collection(goya=os.environ.get("GOYA_STUDIO_BIN"))
        servers = [make_server(work, collection, 0) for work in workspaces]
        workers = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
        for worker in workers:
            worker.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM") or shutil.which("chromium"),
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
                )
                catalog_url, shell_url = [f"http://127.0.0.1:{s.server_port}" for s in servers]
                page = await browser.new_page(base_url=catalog_url, viewport={"width": 390, "height": 844})
                fetches, errors = [], []
                page.on("request", lambda r: fetches.append(r.url))
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/asset-catalog")
                await expect(page.get_by_role("status")).to_have_text("Page 1 · 25 result(s)")
                await page.get_by_label("Label or asset ID").fill("ARCHIVE ÉDITION")
                await page.get_by_label("Width", exact=True).fill("3840")
                await page.get_by_label("Height", exact=True).fill("2160")
                await page.get_by_label("Label or asset ID").press("Enter")
                expected = sorted(asset_id(i) for i in range(0, 10_000, 20) if i % 3 == 0)
                await expect(page.locator("#results code").first).to_have_text(expected[0])
                assert await page.locator("#results code").all_text_contents() == expected[:25]
                screen = os.environ.get("STUDIO_CATALOG_SCREENSHOT")
                if screen:
                    await page.screenshot(path=screen)
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                await page.get_by_role("button", name="Next page").click()
                await expect(page.get_by_role("status")).to_have_text("Page 2 · 25 result(s)")
                assert await page.locator("#results code").all_text_contents() == expected[25:50]
                await page.get_by_role("button", name="Previous page").click()
                await expect(page.get_by_role("status")).to_have_text("Page 1 · 25 result(s)")
                assert await page.locator("#results code").all_text_contents() == expected[:25]
                await page.get_by_label("Label or asset ID").fill("No such asset 9276")
                await page.get_by_role("button", name="Search", exact=True).click()
                await expect(page.get_by_role("status")).to_have_text("No matching assets.")
                assert not any(url.endswith("/state") for url in fetches), fetches
                assert not errors, errors
                shell = await browser.new_page(base_url=shell_url, viewport={"width": 1440, "height": 900})
                await shell.goto("/")
                await shell.locator("body[data-ready=true]").wait_for()
                await shell.get_by_role("button", name="Search media").click()
                await expect(shell.get_by_role("heading", name="Media catalogue")).to_be_visible()
                await expect(shell.get_by_role("status")).to_have_text("No matching assets.")
                await browser.close()
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
            for worker in workers:
                worker.join()
            for workspace in workspaces:
                workspace.close()
    print("PASS: Goya Library entry, real Chromium 10,000 assets, combined filters, next/previous, empty and 390px no-overflow")


if __name__ == "__main__":
    asyncio.run(run())
