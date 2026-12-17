#!/usr/bin/env python3
"""Prove bounded source slip, unchanged playhead, history, and stale refusal."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-slip-browser-") as workdir:
        home = Path(workdir)
        root = home / "project"
        project = Project(root, create=True)
        try:
            def fixture(name, colour):
                clip = home / (name + ".rgbv")
                payload = b"".join(bytes((colour+i, colour+20, colour+40)) * (32*18) for i in range(12))
                clip.write_bytes(Video(32,18,1,24,12).header()+payload)
                return project.import_rgbv(clip)
            left,right = fixture("Outgoing",35),fixture("Incoming",150)
            project.command({"op":"append","asset":left,"in":2,"out":6},0,"left")
            project.command({"op":"append","asset":right,"in":3,"out":9},1,"right")
            project.command({"op":"place","asset":left,"in":0,"out":3,"track":1,"at":4},2,"upper")
            before = project.state()
        finally:
            project.close()

        workspace = Workspace(root)
        server = make_server(workspace,load_collection(goya=os.environ.get("GOYA_STUDIO_BIN")),0)
        server_thread = threading.Thread(target=server.serve_forever,daemon=True)
        server_thread.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM"),
                    args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"],
                )
                page = await browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}",
                                              viewport={"width":1440,"height":900})
                errors = []
                page.on("pageerror",lambda e: errors.append(str(e)))
                await page.goto("/")
                await page.locator("body[data-ready=true]").wait_for()
                await page.locator("#nav_edit").click()

                control = page.get_by_role("button",name="Slip V1 clip")
                clip = page.locator('button[data-track-focus="base-1"]')
                seek = page.locator("#seek_value")
                dialog = page.get_by_role("dialog",name="Slip V1 source frames")
                delta = dialog.get_by_role("textbox",name="Shift by frames")
                apply = dialog.get_by_role("button",name="Apply slip")
                notice = page.locator("#notice")
                await expect(control).to_be_disabled()
                await page.locator('button[data-track-focus="layer-0"]').click()
                await expect(control).to_be_disabled()
                await clip.click()
                await page.get_by_role("group",name="Program monitor").focus()
                await page.keyboard.press("ArrowRight")
                await expect(seek).to_have_value("5")
                await control.focus()
                await page.keyboard.press("Enter")
                await expect(delta).to_be_focused()
                await expect(dialog).to_contain_text("V1 timeline frames 4–9 inclusive")
                await expect(dialog).to_contain_text("Available shift: -3 to 3 frames")
                await delta.fill("0")
                await expect(apply).to_be_disabled()
                await delta.fill("4")
                await expect(apply).to_be_disabled()
                await delta.press("Enter")
                await expect(dialog).to_be_visible()
                await delta.fill("-2")
                await expect(apply).to_be_enabled()
                await expect(dialog).to_contain_text("Source 3–8 → 1–6 inclusive · 6 frames")
                screenshot = os.environ.get("STUDIO_SLIP_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)
                await page.keyboard.press("Escape")
                await expect(dialog).to_be_hidden()
                await expect(control).to_be_focused()
                assert (await (await page.request.get("/state")).json())["revision"] == before["revision"]
                await page.keyboard.press("Enter")
                await delta.fill("-2")
                await delta.press("Enter")
                await expect(notice).to_contain_text("Committed slip")
                await expect(seek).to_have_value("5")
                await expect(clip).to_have_attribute("aria-pressed","true")
                await expect(page.locator("#duration")).to_have_text("10 frames")
                after = await (await page.request.get("/state")).json()
                assert after["graph"]["clips"] == [
                    {"asset":left,"in":2,"out":6},{"asset":right,"in":1,"out":7}], after
                assert after["graph"]["layers"] == before["graph"]["layers"], after
                await page.keyboard.press("Control+z")
                await expect(notice).to_contain_text("Committed undo")
                assert (await (await page.request.get("/state")).json())["graph"] == before["graph"]
                await page.keyboard.press("Control+Shift+z")
                await expect(notice).to_contain_text("Committed redo")
                assert (await (await page.request.get("/state")).json())["graph"] == after["graph"]

                await clip.click()
                await control.click()
                await delta.fill("1")
                rival = Project(root)
                try:
                    rev = rival.state()["revision"]
                    rival.command({"op":"roll","right":1,"delta":1},rev,"concurrent")
                    concurrent = rival.state()
                finally:
                    rival.close()
                await apply.click()
                await expect(notice).to_contain_text("stale revision")
                stale = await (await page.request.get("/state")).json()
                assert stale["revision"] == concurrent["revision"] and stale["graph"] == concurrent["graph"], stale
                assert not errors,errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: fixed-duration V1 source slip, unchanged playhead/layers, cancel, undo/redo and stale refusal.")


if __name__ == "__main__":
    asyncio.run(run())
