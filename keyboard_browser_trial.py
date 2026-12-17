#!/usr/bin/env python3
"""Exercise focus-sensitive keyboard editing through the real local host."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-keyboard-") as workdir:
        home = Path(workdir)
        root = home / "project"
        clip = home / "keyboard-fixture.rgbv"
        clip.write_bytes(Video(32, 18, 1, 24, 8).header() +
                         b"".join(bytes((40 + i * 18, 90, 160)) * (32 * 18) for i in range(8)))
        project = Project(root, create=True)
        try:
            asset = project.import_rgbv(clip)
            project.command({"op": "append", "asset": asset, "in": 0, "out": 8}, 0, "fixture")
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

                await page.locator("#keyboard_help").focus()
                await page.keyboard.press("Enter")
                dialog = page.get_by_role("dialog", name="Edit keyboard shortcuts")
                await expect(dialog).to_be_visible()
                await expect(dialog).to_contain_text("Across Edit")
                evidence = os.environ.get("STUDIO_KEYBOARD_SCREENSHOT")
                if evidence:
                    await page.screenshot(path=evidence)
                await page.keyboard.press("Escape")
                await expect(dialog).to_be_hidden()
                await expect(page.locator("#keyboard_help")).to_be_focused()

                source = page.get_by_role("group", name="Source monitor")
                program = page.get_by_role("group", name="Program monitor")
                await source.focus()
                await page.keyboard.press("ArrowRight")
                await page.keyboard.press("i")
                await page.keyboard.press("ArrowRight")
                await page.keyboard.press("o")
                await expect(page.locator("#source_range")).to_contain_text("2 frames")
                await expect(page.locator("#source_seek_value")).to_have_value("2")
                await expect(page.locator("#seek_value")).to_have_value("0")
                await expect(source).to_be_focused()

                await program.focus()
                await page.keyboard.press("ArrowRight")
                await expect(page.locator("#source_seek_value")).to_have_value("2")
                await expect(page.locator("#seek_value")).to_have_value("1")
                await page.keyboard.press("i")
                await expect(page.locator("#notice")).to_contain_text("Committed trim")
                edited = await (await page.request.get("/state")).json()
                assert edited["graph"]["clips"] == [{"asset": asset, "in": 1, "out": 8}], edited
                assert edited["revision"] == 2, edited

                seek = page.locator("#seek_value")
                await seek.focus()
                playhead = await page.locator("#playhead").inner_text()
                await page.keyboard.press("ArrowRight")
                await expect(page.locator("#playhead")).to_have_text(playhead)
                assert (await (await page.request.get("/state")).json())["revision"] == 2
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: real-host fixture, source and program keyboard isolation, disk edit, dialog Escape/focus.")


if __name__ == "__main__":
    asyncio.run(run())
