#!/usr/bin/env python3
"""Exercise roving timeline focus, clip metadata and selection in real Chromium."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-timeline-keys-") as workdir:
        home = Path(workdir)
        root = home / "project"
        clip = home / "timeline-fixture.rgbv"
        clip.write_bytes(Video(32, 18, 1, 24, 8).header() +
                         b"".join(bytes((40 + i * 18, 90, 160)) * (32 * 18) for i in range(8)))
        project = Project(root, create=True)
        try:
            asset = project.import_rgbv(clip)
            jobs = [
                {"op": "append", "in": 0, "out": 3},
                {"op": "append", "in": 3, "out": 5},
                {"op": "append", "in": 5, "out": 8},
                {"op": "place", "track": 1, "at": 1, "in": 0, "out": 2},
                {"op": "place", "track": 1, "at": 5, "in": 2, "out": 4},
                {"op": "place", "track": 2, "at": 4, "in": 4, "out": 5},
            ]
            for rev, edit in enumerate(jobs):
                project.command({**edit, "asset": asset}, rev, f"fixture-{rev}")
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
                url = f"http://127.0.0.1:{server.server_port}"
                page = await browser.new_page(base_url=url, viewport={"width": 1440, "height": 900})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/")
                await page.locator("body[data-ready=true]").wait_for()
                await page.locator("#nav_edit").click()

                host = page.get_by_role("group", name="Picture and linked audio timeline")
                clip_button = lambda key: host.locator(f'button[data-track-focus="{key}"]')
                base0, base1, base2 = (clip_button(f"base-{i}") for i in range(3))
                v2_first, v2_last, v3 = (clip_button(f"layer-{i}") for i in range(3))
                program = page.get_by_role("group", name="Program monitor")
                seek = page.locator("#seek_value")
                await expect(host.locator("button.clip[tabindex='0']")).to_have_count(1)
                await page.locator("#keyboard_help").focus()
                for _ in range(6):
                    await page.keyboard.press("Tab")
                    if await base0.evaluate("(b) => document.activeElement === b"):
                        break
                await expect(base0).to_be_focused()
                await page.keyboard.press("Shift+ArrowRight")
                await expect(seek).to_have_value("0")
                await expect(base0).to_be_focused()
                await page.keyboard.press("Enter")
                await expect(base0).to_have_attribute("aria-pressed", "true")
                await expect(base0).to_be_focused()
                await page.keyboard.press("ArrowRight")
                await expect(base1).to_be_focused()
                await page.keyboard.press("ArrowUp")
                await expect(v2_first).to_be_focused()
                await page.keyboard.press("ArrowDown")
                await expect(base0).to_be_focused()
                await page.keyboard.press("End")
                await expect(base2).to_be_focused()
                await page.keyboard.press("Home")
                await expect(base0).to_be_focused()
                await page.keyboard.press("End")
                await page.keyboard.press("ArrowUp")
                await expect(v2_last).to_be_focused()
                await expect(v2_last).to_have_attribute("aria-label",
                    "timeline-fixture.rgbv · V2 · timeline frames 5–6 · source frames 2–3 (inclusive)")
                await expect(v2_last).to_have_attribute("aria-describedby", "timeline_keyboard_hint")
                await page.keyboard.press("ArrowUp")
                await expect(v3).to_be_focused()
                await page.keyboard.press("ArrowUp")
                await expect(v3).to_be_focused()
                await page.keyboard.press("ArrowDown")
                await expect(v2_last).to_be_focused()
                await expect(base0).to_have_attribute("aria-pressed", "true")
                await expect(seek).to_have_value("0")
                await expect(host.locator("button.clip[tabindex='0']")).to_have_count(1)
                assert await v2_last.evaluate("(b) => getComputedStyle(b).outlineStyle") == "solid"
                evidence = os.environ.get("STUDIO_TIMELINE_KEYBOARD_SCREENSHOT")
                if evidence:
                    await page.screenshot(path=evidence)

                await page.keyboard.press("Space")
                await expect(v2_last).to_have_attribute("aria-pressed", "true")
                await expect(v2_last).to_be_focused()
                await expect(seek).to_have_value("5")
                await expect(page.get_by_role("status")).to_contain_text("V2 · timeline frames 5–6")
                await program.focus()
                await page.keyboard.press("ArrowRight")
                await expect(seek).to_have_value("6")
                await base1.click()
                await expect(base1).to_have_attribute("aria-pressed", "true")
                await expect(seek).to_have_value("3")
                after = await (await page.request.get("/state")).json()
                assert after["graph"] == before["graph"] and after["revision"] == before["revision"], after
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: one timeline clip Tab stop, 2D focus browsing, exact metadata, keyboard and mouse selection without edits.")


if __name__ == "__main__":
    asyncio.run(run())
