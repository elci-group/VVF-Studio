#!/usr/bin/env python3
"""Compare the source edit impact preview to committed Studio project graphs."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-edit-impact-") as workdir:
        home = Path(workdir)
        root = home / "project"
        clip = home / "edit-impact-fixture.rgbv"
        clip.write_bytes(Video(32, 18, 1, 24, 8).header() +
                         b"".join(bytes((40 + i * 18, 90, 160)) * (32 * 18) for i in range(8)))
        project = Project(root, create=True)
        try:
            asset = project.import_rgbv(clip)
            project.command({"op": "append", "asset": asset, "in": 0, "out": 8}, 0, "base")
            project.command({"op": "place", "track": 1, "at": 6, "asset": asset, "in": 0, "out": 2}, 1, "split")
            project.command({"op": "place", "track": 2, "at": 7, "asset": asset, "in": 2, "out": 5}, 2, "move")
            base = project.state()["graph"]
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
                url = f"http://127.0.0.1:{server.server_port}"
                page = await browser.new_page(base_url=url, viewport={"width": 1440, "height": 900})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/")
                await page.locator("body[data-ready=true]").wait_for()
                await page.locator("#nav_edit").click()

                impact = page.locator("#destination_detail")
                insert = page.locator("#insert_range")
                overwrite = page.locator("#overwrite_range")
                await expect(impact).to_contain_text("Mark Source In and Out")
                await expect(insert).to_be_disabled()
                await expect(overwrite).to_be_disabled()

                await page.get_by_role("group", name="Source monitor").focus()
                for key in ["ArrowRight", "i", "ArrowRight", "ArrowRight", "o"]:
                    await page.keyboard.press(key)
                await expect(page.locator("#source_range")).to_have_text("In 1 · Out 3 · 3 frames")
                seek = page.locator("#seek_value")
                await seek.fill("9")
                await seek.press("Enter")
                await expect(impact).to_contain_text("Outside V1")
                await expect(insert).to_be_disabled()
                await expect(overwrite).to_be_disabled()
                await seek.fill("7")
                await seek.press("Enter")
                await expect(impact).to_have_text("V1 destination · frames 7–9 inclusive")
                await expect(insert).to_be_enabled()
                await expect(overwrite).to_be_enabled()
                await expect(insert).to_have_attribute("aria-describedby", "destination_detail insert_effect edit_drag_hint")
                await expect(page.locator("#insert_effect")).to_have_text(
                    "Adds 3 frames · V1 8 → 11 · Upper clips: 1 shift · 1 split")
                await expect(page.locator("#overwrite_effect")).to_have_text(
                    "Replaces 1 frame + extends 2 frames · Upper clips unchanged")
                evidence = os.environ.get("STUDIO_PREFLIGHT_SCREENSHOT")
                if evidence:
                    await page.screenshot(path=evidence)

                program = page.get_by_role("group", name="Program monitor")
                await program.focus()
                await page.keyboard.press(".")
                await expect(page.locator("#notice")).to_contain_text("Committed overwrite range")
                result = await (await page.request.get("/state")).json()
                assert result["revision"] == 4
                assert result["graph"]["clips"] == [
                    {"asset": asset, "in": 0, "out": 7},
                    {"asset": asset, "in": 1, "out": 4},
                ], result
                assert result["graph"]["layers"] == base["layers"], result
                await page.keyboard.press("Control+z")
                await expect(page.locator("#notice")).to_contain_text("Committed undo")
                await expect(page.locator("#insert_effect")).to_contain_text("V1 8 → 11")
                await page.keyboard.press(",")
                await expect(page.locator("#notice")).to_contain_text("Committed insert range")
                result = await (await page.request.get("/state")).json()
                assert result["revision"] == 6
                assert result["graph"]["clips"] == [
                    {"asset": asset, "in": 0, "out": 7},
                    {"asset": asset, "in": 1, "out": 4},
                    {"asset": asset, "in": 7, "out": 8},
                ], result
                assert result["graph"]["layers"] == [
                    {"asset": asset, "track": 1, "at": 6, "in": 0, "out": 1},
                    {"asset": asset, "track": 1, "at": 10, "in": 1, "out": 2},
                    {"asset": asset, "track": 2, "at": 10, "in": 2, "out": 5},
                ], result
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: missing range and invalid destination disabled; insert/overwrite previews matched committed V1 and upper-layer graphs.")


if __name__ == "__main__":
    asyncio.run(run())
