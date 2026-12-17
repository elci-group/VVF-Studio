#!/usr/bin/env python3
"""Real browser saved-search lifecycle using the local project host."""
import asyncio
import contextlib
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-saved-search-") as directory:
        root = Path(directory) / "programme"
        Project(root, create=True).close()
        project_db = root / "project.sqlite3"
        with contextlib.closing(sqlite3.connect(project_db)) as db:
            db.executemany("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", (
                (f"{i:064x}", f"Interview {i}" if i % 3 == 0 else f"B-roll {i}",
                 3840 if i % 2 == 0 else 1920, 2160 if i % 2 == 0 else 1080, 1, 24, 20)
                for i in range(1, 55)
            ))
            db.commit()
        original = project_db.read_bytes()
        workspace = Workspace(root)
        server = make_server(workspace, load_collection(goya=os.environ.get("GOYA_STUDIO_BIN")), 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM") or shutil.which("chromium"),
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
                )
                url = f"http://127.0.0.1:{server.server_port}"
                page = await browser.new_page(base_url=url, viewport={"width":390, "height":844})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/asset-catalog")
                await expect(page.locator("#status")).to_have_text("Page 1 · 25 result(s)")
                await page.get_by_label("Label or asset ID").fill("Interview")
                await page.get_by_label("Width", exact=True).fill("3840")
                await page.get_by_role("button", name="Search", exact=True).click()
                await expect(page.locator("#status")).to_have_text("Page 1 · 9 result(s)")
                name = page.get_by_label("Collection name", exact=True)
                picker = page.get_by_role("combobox", name="Saved collection", exact=True)
                await name.fill("Interview rushes")
                await page.get_by_role("button", name="Save current filters").click()
                await expect(page.locator("#collection-status")).to_have_text("Saved search added.")
                stable = await picker.input_value()
                assert len(stable) == 32, stable
                await page.reload()
                await picker.select_option(label="Interview rushes")
                await page.get_by_role("button", name="Open", exact=True).click()
                await expect(page.locator("#status")).to_have_text("Page 1 · 9 result(s)")
                await expect(page.get_by_label("Width", exact=True)).to_have_value("3840")
                await expect(page.get_by_label("Label or asset ID")).to_have_value("Interview")
                await expect(page.locator("#results code").first).to_have_text(f"{6:064x}")
                await name.fill("Rory's interviews")
                await page.get_by_role("button", name="Rename", exact=True).click()
                await expect(page.locator("#collection-status")).to_have_text("Saved search renamed.")
                await expect(picker.locator("option:checked")).to_have_text("Rory's interviews")
                assert await picker.input_value() == stable
                shot = os.environ.get("STUDIO_COLLECTIONS_SCREENSHOT")
                if shot:
                    await page.locator("#collection-title").scroll_into_view_if_needed()
                    await page.screenshot(path=shot)
                await page.get_by_role("button", name="Remove…", exact=True).click()
                dialog = page.get_by_role("dialog")
                await dialog.get_by_role("button", name="Cancel", exact=True).click()
                await expect(picker.locator("option:checked")).to_have_text("Rory's interviews")
                await page.get_by_role("button", name="Remove…", exact=True).click()
                await dialog.get_by_role("button", name="Remove saved search", exact=True).click()
                await expect(page.locator("#collection-status")).to_have_text("Saved search removed. Media unchanged.")
                await expect(picker).to_have_value("")
                await expect(page.locator("#status")).to_have_text("Page 1 · 9 result(s)")
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join()
            workspace.close()
        assert project_db.read_bytes() == original
    print("PASS: save/reload/open/rename/remove, stable ID, guarded Cancel, unchanged edit DB and 390px no-overflow")


if __name__ == "__main__":
    asyncio.run(run())
