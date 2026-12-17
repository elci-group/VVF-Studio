#!/usr/bin/env python3
"""Real browser opt-in manual bins, identity-preserving add/remove and stale page checks."""
import asyncio
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


def fingerprints(root):
    paths = [root / "project.sqlite3", root / "project.id", *(root / "assets").iterdir()]
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-manual-bins-") as directory:
        home = Path(directory)
        root = home / "working-studio"
        p = Project(root, create=True)
        try:
            id1 = None
            for n, label in enumerate(("Primary interview", "B-roll selects"), start=1):
                source = home / f"clip{n}.rgbv"
                source.write_bytes(Video(1, 1, 1, 24, 3).header() + bytes(range(n,n+9)))
                ident = p.import_rgbv(source, label)
                if n == 1:
                    id1 = ident
        finally:
            p.close()
        original = fingerprints(root)
        workspace = Workspace(root)
        server = make_server(workspace, load_collection(goya=os.environ.get("GOYA_STUDIO_BIN")), 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM") or shutil.which("chromium"),
                    args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"],
                )
                url = f"http://127.0.0.1:{server.server_port}"
                page = await browser.new_page(base_url=url, viewport={"width":390,"height":844})
                page.set_default_timeout(10000)
                requests, errors = [], []
                page.on("request", lambda r: requests.append(r.url))
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/asset-catalog")
                await expect(page.locator("#status")).to_have_text("Page 1 · 2 result(s)")
                assert not any("/asset-bins" in u or "/asset-bin-members" in u for u in requests), requests
                assert not (root / ".studio-catalog").exists()
                summary = page.locator("#manual-bins summary")
                await summary.focus()
                await page.keyboard.press("Enter")
                name = page.get_by_label("New bin name")
                await name.fill("Interview selects")
                await page.get_by_role("button", name="Create bin", exact=True).click()
                await expect(page.locator("#bin-status")).to_have_text("Manual bin created.")
                await expect(page.locator("#bin-member-status")).to_have_text("This bin has no assets.")
                choose = page.get_by_role("combobox", name="Asset from current search page")
                add = page.get_by_role("button", name="Add asset to bin")
                await expect(add).to_be_disabled()
                await choose.select_option(id1)
                await expect(add).to_be_enabled()
                # A changed query invalidates the previously selected asset.
                await page.get_by_label("Label or asset ID").fill("B-roll")
                await page.get_by_role("button", name="Search", exact=True).click()
                await expect(page.locator("#status")).to_have_text("Page 1 · 1 result(s)")
                await expect(page.locator("#results h3")).to_have_text("B-roll selects")
                await expect(choose).to_have_value("")
                await expect(add).to_be_disabled()
                await expect(page.locator("#bin-member-status")).to_have_text("This bin has no assets.")
                await page.get_by_role("button", name="Clear filters", exact=True).click()
                await expect(page.locator("#status")).to_have_text("Page 1 · 2 result(s)")
                await choose.select_option(id1)
                await add.focus()
                await page.keyboard.press("Enter")
                await expect(page.locator("#bin-status")).to_have_text("Verified asset added.")
                await expect(page.locator("#bin-members code")).to_have_text(id1)
                picker = page.get_by_role("combobox", name="Manual bin", exact=True)
                stable = await picker.input_value()
                assert len(stable) == 32
                await page.reload()
                await expect(page.locator("#manual-bins")).not_to_have_attribute("open", "")
                await page.locator("#manual-bins summary").click()
                await picker.select_option(stable)
                await expect(page.locator("#bin-members code")).to_have_text(id1)
                screenshot = os.environ.get("STUDIO_MANUAL_BINS_SCREENSHOT")
                if screenshot:
                    await page.locator("#manual-bins summary").scroll_into_view_if_needed()
                    await page.screenshot(path=screenshot)
                remove = page.get_by_role("button", name=re.compile("^Remove Primary interview from bin"))
                await remove.click()
                dialog = page.get_by_role("dialog", name="Remove from this bin?")
                await dialog.get_by_role("button", name="Cancel", exact=True).click()
                await expect(page.locator("#bin-members code")).to_have_text(id1)
                await remove.click()
                await dialog.get_by_role("button", name="Remove reference", exact=True).click()
                await expect(page.locator("#bin-status")).to_have_text("Reference removed. Source unchanged.")
                await expect(page.locator("#bin-member-status")).to_have_text("This bin has no assets.")
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join()
            workspace.close()
        assert fingerprints(root) == original
    print("PASS: opt-in manual bins, keyboard create/add, stale selection refusal, reopen/list, cancel/remove and 390px no-overflow; edit DB and AV identical")


if __name__ == "__main__":
    asyncio.run(run())
