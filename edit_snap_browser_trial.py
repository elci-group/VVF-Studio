#!/usr/bin/env python3
"""Prove visible snapped drop coordinates are the exact committed edit points."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-edit-snap-") as workdir:
        home = Path(workdir)
        root = home / "project"
        project = Project(root,create=True)
        try:
            def fixture(name,colour,frames):
                path = home / (name + ".rgbv")
                path.write_bytes(Video(32,18,1,24,frames).header()+bytes(colour)*(32*18*frames))
                return project.import_rgbv(path)
            base = fixture("Base",(70,120,160),300)
            source = fixture("New source",(150,120,180),12)
            project.command({"op":"append","asset":base,"in":0,"out":100},0,"left")
            project.command({"op":"append","asset":base,"in":100,"out":300},1,"right")
            project.command({"op":"place","asset":source,"in":0,"out":3,"track":1,"at":120},2,"upper")
            project.command({"op":"place","asset":source,"in":3,"out":6,"track":1,"at":304},3,"late")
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

                async def state():
                    return await (await page.request.get("/state")).json()

                before = await state()
                ruler = page.locator("#timeline_surface .ruler .track-stage")
                guide = page.locator(".timeline-snap-guide")
                insert = page.get_by_role("button",name="Insert on V1",exact=True)
                overwrite = page.get_by_role("button",name="Overwrite on V1",exact=True)
                seek = page.locator("#seek_value")
                notice = page.locator("#notice")
                await page.locator("#asset_list").get_by_role("button",name="New source.rgbv",exact=False).click()
                await page.get_by_role("group",name="Source monitor").focus()
                for key in ["ArrowRight","i","ArrowRight","ArrowRight","o"]:
                    await page.keyboard.press(key)
                await expect(page.locator("#source_range")).to_have_text("In 1 · Out 3 · 3 frames")
                await expect(insert).to_contain_text("Click or drag to ruler")

                async def ruler_pos(tick):
                    box = await ruler.bounding_box()
                    assert box is not None
                    total = (await state())["frames"]
                    return (box["x"]+box["width"]*tick/total,box["y"]+box["height"]/2)

                async def drag(control,tick):
                    box = await control.bounding_box()
                    assert box is not None
                    await page.mouse.move(box["x"]+box["width"]/2,box["y"]+box["height"]/2)
                    await page.mouse.down()
                    await page.mouse.move(*(await ruler_pos(tick)),steps=5)

                await drag(insert,98.4)
                await expect(guide).to_have_attribute("data-edit-mode","insert")
                await expect(guide).to_have_attribute("data-valid","true")
                await expect(guide).to_have_attribute("data-frame","100")
                await expect(guide).to_contain_text("Insert · snap · frame 100")
                await expect(seek).to_have_value("0")
                await expect(page.locator("#destination_detail")).to_have_text("V1 destination · frames 100–102 inclusive")
                assert (await state())["revision"] == before["revision"]
                screenshot = os.environ.get("STUDIO_EDIT_SNAP_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)
                await page.mouse.up()
                await expect(notice).to_contain_text("Committed insert range")
                await expect(guide).to_have_count(0)
                await expect(seek).to_have_value("100")
                inserted = await state()
                assert inserted["revision"] == before["revision"]+1, inserted
                assert inserted["graph"]["clips"] == [
                    {"asset":base,"in":0,"out":100},
                    {"asset":source,"in":1,"out":4},
                    {"asset":base,"in":100,"out":300},
                ], inserted
                assert [l["at"] for l in inserted["graph"]["layers"]] == [123,307], inserted
                await page.keyboard.press("Control+z")
                await expect(notice).to_contain_text("Committed undo")
                assert (await state())["graph"] == before["graph"]

                await drag(overwrite,98.4)
                await expect(guide).to_contain_text("Overwrite · snap · frame 100")
                await page.mouse.up()
                await expect(notice).to_contain_text("Committed overwrite range")
                overwritten = await state()
                assert overwritten["graph"]["clips"] == [
                    {"asset":base,"in":0,"out":100},
                    {"asset":source,"in":1,"out":4},
                    {"asset":base,"in":103,"out":300},
                ], overwritten
                assert overwritten["graph"]["layers"] == before["graph"]["layers"], overwritten
                await page.keyboard.press("Control+z")
                await expect(notice).to_contain_text("Committed undo")

                await page.keyboard.down("Shift")
                await drag(overwrite,98.4)
                await expect(guide).to_have_attribute("data-snapped","false")
                await expect(guide).to_contain_text("Overwrite · frame 98")
                await page.mouse.up()
                await page.keyboard.up("Shift")
                await expect(seek).to_have_value("98")
                overridden = await state()
                assert overridden["graph"]["clips"] == [
                    {"asset":base,"in":0,"out":98},
                    {"asset":source,"in":1,"out":4},
                    {"asset":base,"in":101,"out":300},
                ], overridden
                await page.keyboard.press("Control+z")
                await expect(notice).to_contain_text("Committed undo")
                checkpoint = await state()

                await drag(insert,306.2)
                await expect(guide).to_have_attribute("data-valid","false")
                await expect(guide).to_contain_text("Outside V1")
                await page.mouse.up()
                assert (await state())["revision"] == checkpoint["revision"]
                await drag(insert,98.4)
                await expect(guide).to_have_attribute("data-frame","100")
                await page.keyboard.press("Escape")
                await page.mouse.up()
                await expect(guide).to_have_count(0)
                await expect(page.locator("#destination_detail")).to_have_text("V1 destination · frames 98–100 inclusive")
                assert (await state())["revision"] == checkpoint["revision"]

                await drag(overwrite,98.4)
                await expect(guide).to_have_attribute("data-frame","100")
                concurrent = Project(root)
                try:
                    rev = concurrent.state()["revision"]
                    concurrent.command({"op":"roll","right":1,"delta":1},rev,"concurrent")
                    latest = concurrent.state()
                finally:
                    concurrent.close()
                await page.mouse.up()
                await expect(notice).to_contain_text("stale revision")
                stale = await state()
                assert stale["revision"] == latest["revision"] and stale["graph"] == latest["graph"], stale

                # A normal click still edits exactly at the typed playhead, not at a nearby cut.
                await seek.fill("99")
                await seek.press("Enter")
                await overwrite.click()
                await expect(notice).to_contain_text("Committed overwrite range")
                clicked = await state()
                assert clicked["revision"] == latest["revision"]+1, clicked
                assert clicked["graph"]["clips"][0] == {"asset":base,"in":0,"out":99}, clicked
                assert clicked["graph"]["clips"][1] == {"asset":source,"in":1,"out":4}, clicked
                assert not errors,errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: snapped Insert/Overwrite committed exact guide frames, Shift bypass, invalid and stale refusal, ordinary click unchanged.")


if __name__ == "__main__":
    asyncio.run(run())
