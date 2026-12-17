#!/usr/bin/env python3
"""Verify upper picture source patch selection, boundaries and undo in Studio."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-track-patch-") as workdir:
        home = Path(workdir)
        root = home / "project"
        project = Project(root,create=True)
        try:
            def fixture(name,colour):
                clip = home/(name+".rgbv")
                payload = b"".join(bytes((colour+i,colour+18,colour+33))*(32*18) for i in range(12))
                clip.write_bytes(Video(32,18,1,24,12).header()+payload)
                return project.import_rgbv(clip)
            base,old,new = fixture("Base",35),fixture("Old upper",85),fixture("Patch source",150)
            project.command({"op":"append","asset":base,"in":0,"out":12},0,"base")
            project.command({"op":"place","asset":old,"in":0,"out":10,"track":2,"at":1},1,"v3")
            project.command({"op":"place","asset":old,"in":3,"out":6,"track":1,"at":5},2,"v2")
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

                await expect(page.get_by_role("button",name="Overwrite V2",exact=True)).to_be_disabled()
                await page.get_by_role("button",name="V3",exact=True).click()
                control = page.get_by_role("button",name="Overwrite V3",exact=True)
                scope = page.locator("#patch_scope")
                seek = page.locator("#seek_value")
                await expect(control).to_be_disabled()

                await page.locator("#asset_list").get_by_role("button",name="Patch source.rgbv",exact=False).click()
                await page.get_by_role("group",name="Source monitor").focus()
                for key in ["ArrowRight","i","ArrowRight","ArrowRight","ArrowRight","o"]:
                    await page.keyboard.press(key)
                await expect(page.locator("#source_range")).to_have_text("In 1 · Out 4 · 4 frames")
                await seek.fill("10")
                await seek.press("Enter")
                await expect(control).to_be_disabled()
                await expect(scope).to_contain_text("range must fit V1")
                await seek.fill("4")
                await seek.press("Enter")
                await expect(control).to_be_enabled()
                await expect(control).to_have_attribute("aria-describedby","patch_scope")
                await expect(scope).to_contain_text("V3 · frames 4–7")
                await expect(scope).to_contain_text("1 affected · A1 unchanged")
                screenshot = os.environ.get("STUDIO_TRACK_PATCH_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)
                await control.focus()
                await page.keyboard.press("Enter")
                notice=page.locator("#notice")
                await expect(notice).to_contain_text("Committed overwrite layer range")
                after = await (await page.request.get("/state")).json()
                assert after["graph"]["clips"] == before["graph"]["clips"], after
                assert after["graph"]["layers"] == [
                    {"asset":old,"track":2,"at":1,"in":0,"out":3},
                    {"asset":old,"track":2,"at":8,"in":7,"out":10},
                    before["graph"]["layers"][1],
                    {"asset":new,"track":2,"at":4,"in":1,"out":5},
                ], after
                await expect(page.locator("#duration")).to_have_text("12 frames")
                await expect(seek).to_have_value("4")
                await page.keyboard.press("Control+z")
                await expect(notice).to_contain_text("Committed undo")
                assert (await (await page.request.get("/state")).json())["graph"] == before["graph"]
                await page.keyboard.press("Control+Shift+z")
                await expect(notice).to_contain_text("Committed redo")
                assert (await (await page.request.get("/state")).json())["graph"] == after["graph"]

                await page.get_by_role("button",name="V2",exact=True).click()
                await expect(page.get_by_role("button",name="Overwrite V2",exact=True)).to_be_enabled()
                await expect(scope).to_contain_text("V2 · frames 4–7")
                assert not errors,errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: explicit V3 overwrite splits its old clip, leaves V1 and V2 alone, restores on undo, and refuses invalid targets.")


if __name__ == "__main__":
    asyncio.run(run())
