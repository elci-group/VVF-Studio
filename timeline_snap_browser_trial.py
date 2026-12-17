#!/usr/bin/env python3
"""Prove visible, deterministic timeline snap previews with real pointer input."""
import asyncio
import os
from pathlib import Path
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-snap-browser-") as workdir:
        home = Path(workdir)
        root = home / "project"
        clip = home / "snap-fixture.rgbv"
        clip.write_bytes(Video(32,18,1,24,300).header()+bytes((76,128,180))*(32*18*300))
        project = Project(root,create=True)
        try:
            asset = project.import_rgbv(clip)
            project.command({"op":"append","asset":asset,"in":0,"out":100},0,"left")
            project.command({"op":"append","asset":asset,"in":100,"out":300},1,"right")
            project.command({"op":"place","asset":asset,"in":0,"out":1,"track":1,"at":120},2,"upper")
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

                state_url = "/state"
                before = await (await page.request.get(state_url)).json()
                assert await page.evaluate("nearestBoundary([100, 102], 101, 4)") == 100
                assert await page.evaluate("nearestBoundary([100, 102], 101.05, 4)") == 102
                assert await page.evaluate("nearestBoundary([100], 104, 4)") is None

                ruler = page.locator("#timeline_surface .ruler .track-stage")
                guide = page.locator(".timeline-snap-guide")
                snap = page.get_by_role("button",name="Snap to edit points")
                seek = page.locator("#seek_value")
                await expect(snap).to_have_attribute("aria-pressed","true")

                async def point(tick):
                    box = await ruler.bounding_box()
                    assert box is not None
                    return (box["x"]+box["width"]*tick/300,box["y"]+box["height"]/2)

                async def drag_to(tick):
                    await page.mouse.move(*(await point(90)))
                    await page.mouse.down()
                    await page.mouse.move(*(await point(tick)),steps=4)

                await drag_to(98.4)
                await expect(guide).to_have_attribute("data-frame","100")
                await expect(guide).to_have_attribute("data-snapped","true")
                await expect(guide).to_contain_text("Snap · frame 100")
                await expect(seek).to_have_value("0")
                during = await (await page.request.get(state_url)).json()
                assert during["revision"] == before["revision"] and during["undo"] == before["undo"]
                screenshot = os.environ.get("STUDIO_SNAP_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)
                await page.keyboard.down("Shift")
                await expect(guide).to_have_attribute("data-snapped","false")
                await expect(guide).to_have_attribute("data-frame","98")
                await page.keyboard.up("Shift")
                await expect(guide).to_have_attribute("data-frame","100")
                await page.mouse.up()
                await expect(guide).to_have_count(0)
                await expect(seek).to_have_value("100")
                await expect(page.get_by_role("status")).to_contain_text("snapped to edit point")

                # Shift held through release retains the raw frame.
                await page.keyboard.down("Shift")
                await drag_to(98.4)
                await expect(guide).to_have_attribute("data-frame","98")
                await page.mouse.up()
                await page.keyboard.up("Shift")
                await expect(seek).to_have_value("98")

                await snap.click()
                await expect(snap).to_have_attribute("aria-pressed","false")
                await drag_to(98.4)
                await expect(guide).to_have_attribute("data-snapped","false")
                await expect(guide).to_have_attribute("data-frame","98")
                await page.mouse.up()
                await expect(seek).to_have_value("98")

                await snap.click()
                await drag_to(118.4)
                await expect(guide).to_have_attribute("data-frame","120")  # upper layer edge
                await page.mouse.up()
                await expect(seek).to_have_value("120")

                await drag_to(91)
                await expect(guide).to_have_attribute("data-snapped","false")
                await page.evaluate("window.dispatchEvent(new Event('blur'))")
                await page.mouse.up()
                await expect(guide).to_have_count(0)
                await expect(seek).to_have_value("120")

                # Visual guide uses ruler geometry at a non-1x viewport scale.
                await page.set_viewport_size({"width":1160,"height":900})
                await drag_to(98.4)
                await expect(guide).to_have_attribute("data-frame","100")
                guide_box = await guide.bounding_box()
                target_x, _ = await point(100)
                assert abs(guide_box["x"]-target_x) < 1.5, (guide_box,target_x)
                await page.mouse.up()
                await expect(seek).to_have_value("100")

                # Exact monitor commands and direct clip activation bypass the scrub magnet.
                await seek.fill("98")
                await seek.press("Enter")
                await expect(seek).to_have_value("98")
                await page.get_by_role("group",name="Program monitor").focus()
                await page.keyboard.press("ArrowRight")
                await expect(seek).to_have_value("99")
                await page.locator('button[data-track-focus="base-1"]').click()
                await expect(seek).to_have_value("100")
                after = await (await page.request.get(state_url)).json()
                for key in ["revision","graph","undo","redo"]:
                    assert after[key] == before[key], after
                assert not errors,errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: live nearest-boundary guide, deterministic tie, Shift override, off toggle, safe cancel, unchanged project history.")


if __name__ == "__main__":
    asyncio.run(run())
