#!/usr/bin/env python3
"""Exercise the V1 roll controls through the actual editor and project history."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-roll-browser-") as workdir:
        home = Path(workdir)
        root = home / "project"
        project = Project(root, create=True)
        try:
            def fixture(name, colour):
                clip = home / (name + ".rgbv")
                payload = b"".join(bytes((colour+i, colour+20, colour+40)) * (32*18) for i in range(12))
                clip.write_bytes(Video(32,18,1,24,12).header()+payload)
                return project.import_rgbv(clip)
            left, right = fixture("Outgoing", 35), fixture("Incoming", 150)
            project.command({"op":"append","asset":left,"in":2,"out":6},0,"left")
            project.command({"op":"append","asset":right,"in":3,"out":9},1,"right")
            project.command({"op":"place","asset":left,"in":0,"out":3,"track":1,"at":4},2,"upper")
            before = project.state()
        finally:
            project.close()

        workspace = Workspace(root)
        server = make_server(workspace, load_collection(goya=os.environ.get("GOYA_STUDIO_BIN")), 0)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM"),
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
                )
                page = await browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}",
                                              viewport={"width":1440,"height":900})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/")
                await page.locator("body[data-ready=true]").wait_for()
                await page.locator("#nav_edit").click()

                forward = page.get_by_role("button", name="Roll later")
                backward = page.get_by_role("button", name="Roll earlier")
                detail = page.locator("#roll_detail")
                clip = page.locator('button[data-track-focus="base-1"]')
                seek = page.locator("#seek_value")
                await expect(forward).to_be_disabled()
                await expect(backward).to_be_disabled()
                await clip.click()
                await expect(detail).to_have_text("V1 cut 4 · Earlier 3 / Later 5 frames")
                await expect(seek).to_have_value("4")
                await seek.fill("5")
                await seek.press("Enter")
                await expect(forward).to_be_disabled()
                await clip.click()
                await expect(forward).to_be_enabled()
                await expect(backward).to_be_enabled()
                await forward.focus()
                await page.keyboard.press("Enter")
                await expect(page.locator("#notice")).to_contain_text("Committed roll")
                await expect(detail).to_have_text("V1 cut 5 · Earlier 4 / Later 4 frames")
                await expect(seek).to_have_value("5")
                await expect(forward).to_be_focused()
                await expect(clip).to_have_attribute("aria-pressed","true")
                await expect(page.locator("#duration")).to_have_text("10 frames")
                rolled = await (await page.request.get("/state")).json()
                assert rolled["revision"] == 4, rolled
                assert rolled["graph"]["clips"] == [
                    {"asset":left,"in":2,"out":7},{"asset":right,"in":4,"out":9}], rolled
                assert rolled["graph"]["layers"] == before["graph"]["layers"], rolled
                screenshot = os.environ.get("STUDIO_ROLL_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)
                await page.keyboard.press("Control+z")
                await expect(page.locator("#notice")).to_contain_text("Committed undo")
                undone = await (await page.request.get("/state")).json()
                assert undone["graph"] == before["graph"], undone
                await page.keyboard.press("Control+Shift+z")
                await expect(page.locator("#notice")).to_contain_text("Committed redo")
                redone = await (await page.request.get("/state")).json()
                assert redone["graph"] == rolled["graph"], redone
                await clip.click()
                await backward.click()
                await expect(detail).to_have_text("V1 cut 4 · Earlier 3 / Later 5 frames")
                reversed_edit = await (await page.request.get("/state")).json()
                assert reversed_edit["graph"] == before["graph"], reversed_edit
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: bounded keyboard V1 roll, fixed duration and upper layer, exact history and reverse step.")


if __name__ == "__main__":
    asyncio.run(run())
