#!/usr/bin/env python3
"""Exercise focus-sensitive keyboard editing through the real local host."""
import asyncio
import os
from pathlib import Path
import shutil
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
        collection = load_collection(goya=os.environ.get("GOYA_STUDIO_BIN"))
        server = make_server(workspace, collection, 0)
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
                await program.focus()
                await page.keyboard.press("Control+z")
                await expect(page.locator("#notice")).to_contain_text("Committed undo")
                await page.keyboard.press("Control+Shift+z")
                await expect(page.locator("#notice")).to_contain_text("Committed redo")
                history = await (await page.request.get("/state")).json()
                assert history["revision"] == 4 and history["graph"]["clips"] == edited["graph"]["clips"]
                assert not errors, errors

                # Change only the authored keyboard scene: K steps Source and J trims Program.
                isolated = home / "scene-variant"
                source_dir = Path(__file__).resolve().parent
                isolated.mkdir()
                shutil.copy(source_dir / "collection.ggm.json", isolated)
                shutil.copytree(source_dir / "scenes", isolated / "scenes")
                scene = isolated / "scenes/keyboard-dialog.gscene"
                original = scene.read_text()
                old = 'text: "Step forward one source frame"; text-size: 13; @iden { label: "ArrowRight"; }'
                assert original.count(old) == 1
                trim = 'text: "Trim the selected clip from the playhead"; text-size: 13; @iden { label: "I"; }'
                assert original.count(trim) == 1
                scene.write_text(original.replace(old, old.replace('ArrowRight', 'K'))
                                 .replace(trim, trim.replace('"I"', '"J"')))
                collection.update(load_collection(root=isolated, goya=os.environ["GOYA_STUDIO_BIN"]))
                remapped = await browser.new_page(base_url=url, viewport={"width": 390, "height": 700})
                remapped.on("pageerror", lambda e: errors.append(str(e)))
                await remapped.goto("/")
                await remapped.locator("body[data-ready=true]").wait_for()
                await remapped.locator("#nav_edit").click()
                await remapped.locator("#keyboard_help").click()
                new_dialog = remapped.get_by_role("dialog", name="Edit keyboard shortcuts")
                await expect(new_dialog.locator("#title_source + dl")).to_contain_text("K")
                await expect(new_dialog.locator("#title_source + dl")).not_to_contain_text("ArrowRight")
                assert (await new_dialog.bounding_box())["width"] <= 390
                await new_dialog.get_by_role("button", name="Close").click()
                await expect(new_dialog).to_be_hidden()
                await expect(remapped.locator("#keyboard_help")).to_be_focused()
                alt_source = remapped.get_by_role("group", name="Source monitor")
                await expect(alt_source).to_have_attribute("aria-keyshortcuts", "ArrowLeft K I O")
                await alt_source.focus()
                await remapped.keyboard.press("ArrowRight")
                await expect(remapped.locator("#source_seek_value")).to_have_value("0")
                await expect(remapped.locator("#seek_value")).to_have_value("0")
                await remapped.keyboard.press("k")
                await expect(remapped.locator("#source_seek_value")).to_have_value("1")
                await remapped.get_by_role("group", name="Program monitor").focus()
                await remapped.keyboard.press("ArrowRight")
                await expect(remapped.locator("#seek_value")).to_have_value("1")
                await remapped.keyboard.press("i")
                assert (await (await remapped.request.get("/state")).json())["revision"] == 4
                await remapped.keyboard.press("j")
                await expect(remapped.locator("#notice")).to_contain_text("Committed trim")
                after_remap = await (await remapped.request.get("/state")).json()
                assert after_remap["revision"] == 5
                assert after_remap["graph"]["clips"] == [{"asset": asset, "in": 2, "out": 8}]
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            workspace.close()
    print("PASS: real-host fixture, source and program keyboard isolation, disk edit, dialog Escape/focus, scene-only remap at 390 px.")


if __name__ == "__main__":
    asyncio.run(run())
