#!/usr/bin/env python3
"""Prove a relative V1 slide without modifying center source or upper layers."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-slide-browser-") as workdir:
        home = Path(workdir)
        root = home / "project"
        project = Project(root,create=True)
        try:
            def fixture(name,colour):
                clip = home / (name + ".rgbv")
                payload = b"".join(bytes((colour+i,colour+20,colour+40))*(32*18) for i in range(12))
                clip.write_bytes(Video(32,18,1,24,12).header()+payload)
                return project.import_rgbv(clip)
            left,center,right = fixture("Outgoing",35),fixture("Selected",85),fixture("Incoming",150)
            project.command({"op":"append","asset":left,"in":1,"out":5},0,"left")
            project.command({"op":"append","asset":center,"in":3,"out":7},1,"center")
            project.command({"op":"append","asset":right,"in":4,"out":8},2,"right")
            project.command({"op":"place","asset":left,"in":0,"out":3,"track":1,"at":5},3,"upper")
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

                control = page.get_by_role("button",name="Slide V1 clip")
                clip = page.locator('button[data-track-focus="base-1"]')
                seek = page.locator("#seek_value")
                dialog = page.get_by_role("dialog",name="Slide V1 clip")
                delta = dialog.get_by_role("textbox",name="Shift by frames")
                apply = dialog.get_by_role("button",name="Apply slide")
                notice = page.locator("#notice")
                for key in ["base-0","base-2","layer-0"]:
                    await page.locator(f'button[data-track-focus="{key}"]').click()
                    await expect(control).to_be_disabled()
                await clip.click()
                await page.get_by_role("group",name="Program monitor").focus()
                await page.keyboard.press("ArrowRight")
                await expect(seek).to_have_value("5")
                await control.focus()
                await page.keyboard.press("Enter")
                await expect(delta).to_be_focused()
                await expect(dialog).to_contain_text("V1 timeline frames 4–7 inclusive")
                await expect(dialog).to_contain_text("Available shift: -3 to 3 frames")
                await delta.fill("4")
                await expect(apply).to_be_disabled()
                await delta.press("Enter")
                await expect(dialog).to_be_visible()
                await delta.fill("2")
                await expect(apply).to_be_enabled()
                await expect(dialog).to_contain_text("V1 frames 4–7 → 6–9 inclusive")
                screenshot = os.environ.get("STUDIO_SLIDE_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)
                await delta.press("Enter")
                await expect(notice).to_contain_text("Committed slide")
                await expect(seek).to_have_value("5")
                await expect(clip).to_have_attribute("aria-pressed","true")
                await expect(clip).to_have_attribute("aria-label",
                    "Selected.rgbv · V1 · timeline frames 6–9 · source frames 3–6 (inclusive)")
                await expect(page.locator("#duration")).to_have_text("12 frames")
                after = await (await page.request.get("/state")).json()
                assert after["graph"]["clips"] == [
                    {"asset":left,"in":1,"out":7},
                    {"asset":center,"in":3,"out":7},
                    {"asset":right,"in":6,"out":8},
                ], after
                assert after["graph"]["layers"] == before["graph"]["layers"], after
                await page.keyboard.press("Control+z")
                await expect(notice).to_contain_text("Committed undo")
                assert (await (await page.request.get("/state")).json())["graph"] == before["graph"]
                await page.keyboard.press("Control+Shift+z")
                await expect(notice).to_contain_text("Committed redo")
                assert (await (await page.request.get("/state")).json())["graph"] == after["graph"]
                # The compiled trim layout must also fit a narrow viewport;
                # workspace itself still uses the desktop canvas.
                await page.set_viewport_size({"width": 390, "height": 760})
                await clip.click()
                await control.click()
                await expect(delta).to_be_focused()
                body = await dialog.bounding_box()
                apply_rect = await apply.bounding_box()
                assert body["x"] >= 0 and body["x"] + body["width"] <= 390
                assert apply_rect["x"] + apply_rect["width"] <= body["x"] + body["width"]
                await page.keyboard.press("Escape")
                await expect(dialog).to_be_hidden()
                await expect(control).to_be_focused()
                assert not errors,errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: fixed-duration V1 slide, identical center source, compensated neighbors, unchanged layers and undo/redo.")


if __name__ == "__main__":
    asyncio.run(run())
