#!/usr/bin/env python3
"""Real Catalogue keyboard, focus and read-only restoration qualification."""
import asyncio
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video
from studio_catalog_bins import change_bin
from studio_catalog_collections import change_collection


def fingerprint(root):
    paths = [root / "project.sqlite3", root / "project.id", *(root / "assets").iterdir()]
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


def fixture(home, root):
    p = Project(root, create=True)
    media_ids = []
    try:
        for index in range(1, 27):
            source = home / f"manual-{index}.rgbv"
            source.write_bytes(Video(1, 1, 1, 24, 2).header() + bytes(range(index,index+6)))
            media_ids.append(p.import_rgbv(source, "Manual media " + str(index)))
        p.command({"op":"append", "asset":media_ids[0], "in":0, "out":2}, 0, "keep-original-edit")
    finally:
        p.close()
    with contextlib.closing(sqlite3.connect(root / "project.sqlite3")) as db:
        db.executemany("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", (
            (f"{i:064x}", f"Interview {i}" if i % 2 == 0 else f"B-roll {i}",
             3840 if i % 2 == 0 else 1920, 2160 if i % 2 == 0 else 1080, 1, 24, 72)
            for i in range(1, 61)
        ))
        db.commit()
    saved = change_collection(root, {"op":"save","name":"Interview UHD",
                                    "filters":{"query":"Interview","width":3840}})["id"]
    bin_id = change_bin(root, {"op":"create","name":"Manual selects"})["id"]
    for asset_id in media_ids:
        change_bin(root, {"op":"add","id":bin_id,"asset_id":asset_id})
    return saved, bin_id, sorted(media_ids), sorted([*media_ids, *(f"{i:064x}" for i in range(1,61))])


async def activate(page, locator):
    await locator.focus()
    await page.keyboard.press("Enter")


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-catalogue-keyboard-") as workdir:
        home = Path(workdir)
        root = home / "working-project"
        saved_id, bin_id, members, catalogue = fixture(home, root)
        before = fingerprint(root)
        workspace = Workspace(root)
        server = make_server(workspace, load_collection(goya=os.environ.get("GOYA_STUDIO_BIN")), 0)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM") or shutil.which("chromium"),
                    args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"],
                )
                url = f"http://127.0.0.1:{server.server_port}"
                page = await browser.new_page(base_url=url, viewport={"width":390,"height":844})
                page.set_default_timeout(10000)
                events, errors = [], []
                page.on("request", lambda r: events.append((r.method,r.url)))
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto("/asset-catalog")
                pager = page.locator("#status")
                query = page.get_by_label("Label or asset ID")
                heading = page.get_by_role("heading", name="Matching assets")
                next_result = page.get_by_role("button", name="Next page", exact=True)
                previous_result = page.get_by_role("button", name="Previous page", exact=True)
                await expect(pager).to_have_text("Page 1 · 25 result(s)")
                assert await page.locator("#results code").all_text_contents() == catalogue[:25]
                await activate(page, page.get_by_role("link", name="Jump to results"))
                await expect(heading).to_be_focused()
                await activate(page, page.get_by_role("link", name="Back to filters"))
                await expect(query).to_be_focused()

                # Artificially hold exactly page 2 to prove the completion cannot steal focus.
                entered, released = asyncio.Event(), asyncio.Event()

                async def hold_second_route(route):
                    params = parse_qs(urlsplit(route.request.url).query)
                    if params.get("after", [None])[0] == catalogue[24]:
                        entered.set()
                        await released.wait()
                    await route.continue_()

                await page.route("**/asset-search?*", hold_second_route)
                await activate(page, next_result)
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    await query.focus()
                finally:
                    released.set()
                await expect(pager).to_have_text("Page 2 · 25 result(s)")
                await expect(query).to_be_focused()
                assert await page.locator("#results code").all_text_contents() == catalogue[25:50]
                await page.unroute("**/asset-search?*", hold_second_route)

                await activate(page, next_result)
                await expect(pager).to_have_text("Page 3 · 25 result(s)")
                await expect(next_result).to_be_focused()
                assert await page.locator("#results code").all_text_contents() == catalogue[50:75]
                await activate(page, next_result)
                await expect(pager).to_have_text("Page 4 · 11 result(s)")
                await expect(next_result).to_be_disabled()
                await expect(heading).to_be_focused()
                assert await page.locator("#results code").all_text_contents() == catalogue[75:]
                await activate(page, previous_result)
                await expect(pager).to_have_text("Page 3 · 25 result(s)")
                await expect(previous_result).to_be_focused()
                await query.fill("Interview")
                await query.press("Enter")
                await expect(pager).to_have_text("Page 1 · 25 result(s)")
                await expect(query).to_be_focused()
                expected_interviews = [f"{i:064x}" for i in range(2,61,2)]
                assert await page.locator("#results code").all_text_contents() == expected_interviews[:25]

                name = page.get_by_label("Collection name", exact=True)
                await name.fill("Never save with Enter")
                await name.press("Enter")
                assert not any(method == "POST" for method,_ in events), events
                collection = page.get_by_role("combobox", name="Saved collection", exact=True)
                await collection.select_option(saved_id)
                await activate(page, page.get_by_role("button", name="Open", exact=True))
                await expect(page.locator("#collection-status")).to_have_text("Opened Interview UHD.")
                await expect(page.get_by_role("button", name="Open", exact=True)).to_be_focused()
                await expect(page.get_by_label("Width", exact=True)).to_have_value("3840")
                await activate(page, next_result)
                await expect(pager).to_have_text("Page 2 · 5 result(s)")
                assert await page.locator("#results code").all_text_contents() == expected_interviews[25:]

                events.clear()
                await page.reload()
                await expect(page.locator("#collection-status")).to_have_text("Restored Interview UHD.")
                await expect(pager).to_have_text("Page 1 · 25 result(s)")
                await expect(query).to_have_value("Interview")
                await expect(page.get_by_label("Width", exact=True)).to_have_value("3840")
                assert await page.locator("#results code").all_text_contents() == expected_interviews[:25]
                assert not any("/asset-bins" in u or "/asset-bin-members" in u for _,u in events), events
                summary = page.locator("#manual-bins summary")
                await activate(page, summary)
                picker = page.get_by_role("combobox", name="Manual bin", exact=True)
                await picker.select_option(bin_id)
                member_pager = page.locator("#bin-member-status")
                await expect(member_pager).to_have_text("Page 1 · 25 member(s)")
                assert await page.locator("#bin-members code").all_text_contents() == members[:25]
                member_heading = page.get_by_role("heading", name="Bin members")
                member_next = page.get_by_role("button", name="Next members")
                member_previous = page.get_by_role("button", name="Previous members")
                await activate(page, member_next)
                await expect(member_pager).to_have_text("Page 2 · 1 member(s)")
                await expect(member_heading).to_be_focused()
                assert await page.locator("#bin-members code").all_text_contents() == members[25:]
                await activate(page, member_previous)
                await expect(member_pager).to_have_text("Page 1 · 25 member(s)")
                await expect(member_heading).to_be_focused()

                events.clear()
                await page.reload()
                await expect(page.locator("#collection-status")).to_have_text("Restored Interview UHD.")
                assert not any("/asset-bins" in u or "/asset-bin-members" in u for _,u in events), events
                await activate(page, page.locator("#manual-bins summary"))
                await expect(picker).to_have_value(bin_id)
                await expect(member_pager).to_have_text("Page 1 · 25 member(s)")
                assert await page.locator("#bin-members code").all_text_contents() == members[:25]
                state = await page.evaluate("""() => Object.entries(sessionStorage)
                    .filter(([name]) => name.startsWith("studio-catalogue-view:"))""")
                assert {value for _, value in state} == {saved_id,bin_id}, state
                assert all(re.fullmatch(r"studio-catalogue-view:[a-f0-9]{64}:(saved-search|manual-bin)", k)
                           for k,_ in state), state
                token = await page.locator('meta[name="studio-session"]').get_attribute("content")
                assert token not in json.dumps(state)
                bin_name = page.get_by_label("New bin name")
                await bin_name.fill("Do not create with Enter")
                await bin_name.press("Enter")

                remove = page.locator("#bin-members li").first.get_by_role("button")
                await activate(page, remove)
                dialog = page.get_by_role("dialog", name="Remove from this bin?")
                await expect(dialog.get_by_role("button", name="Cancel", exact=True)).to_be_focused()
                await page.keyboard.press("Escape")
                await expect(dialog).to_be_hidden()
                await expect(remove).to_be_focused()
                await activate(page, remove)
                await page.keyboard.press("Enter")  # Default focus is Cancel.
                await expect(dialog).to_be_hidden()
                await expect(remove).to_be_focused()
                assert await page.locator("#bin-members code").all_text_contents() == members[:25]
                assert not any(method == "POST" for method,_ in events), events

                await activate(page, remove)
                await activate(page, dialog.get_by_role("button", name="Remove reference"))
                await expect(page.locator("#bin-status")).to_have_text("Reference removed. Source unchanged.")
                await expect(member_heading).to_be_focused()
                assert await page.locator("#bin-members code").all_text_contents() == members[1:]
                assert [u for method,u in events if method == "POST"] == [url + "/asset-bins"], events
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not errors, errors
                screenshot = os.environ.get("STUDIO_CATALOGUE_KEYBOARD_SCREENSHOT")
                if screenshot:
                    await page.screenshot(path=screenshot)

                # Validly shaped, vanished IDs do not invent or select an unrelated item.
                await page.evaluate("""() => {
                    for (const key of Object.keys(sessionStorage)) {
                        if (key.endsWith(":saved-search")) sessionStorage.setItem(key, "e".repeat(32));
                        if (key.endsWith(":manual-bin")) sessionStorage.setItem(key, "f".repeat(32));
                    }
                }""")
                events.clear()
                await page.reload()
                await expect(collection).to_be_enabled()
                await expect(collection).to_have_value("")
                await expect(query).to_have_value("")
                await expect(pager).to_have_text("Page 1 · 25 result(s)")
                assert not any("/asset-bins" in u or "/asset-bin-members" in u for _,u in events)
                await activate(page, page.locator("#manual-bins summary"))
                await expect(picker).to_be_enabled()
                await expect(picker).to_have_value("")
                await expect(member_pager).to_have_text("Choose a bin to see its assets.")
                assert not any(method == "POST" for method,_ in events)

                # A remembered view must not overwrite an editor already typing a new query.
                await collection.select_option(saved_id)
                await activate(page, page.get_by_role("button", name="Open", exact=True))
                await expect(page.locator("#collection-status")).to_have_text("Opened Interview UHD.")
                awaiting_collection, resume_collection = asyncio.Event(), asyncio.Event()

                async def hold_collection(route):
                    awaiting_collection.set()
                    await resume_collection.wait()
                    await route.continue_()

                await page.route("**/asset-collections", hold_collection)
                await page.reload()
                try:
                    await asyncio.wait_for(awaiting_collection.wait(), 5)
                    await query.fill("B-roll")
                    await query.press("Enter")
                    await expect(page.locator("#results h3").first).to_have_text("B-roll 1")
                finally:
                    resume_collection.set()
                await expect(collection).to_be_enabled()
                await expect(query).to_be_focused()
                await expect(query).to_have_value("B-roll")
                await expect(collection).to_have_value("")
                assert await page.locator("#results code").all_text_contents() == [
                    f"{i:064x}" for i in range(1, 51, 2)
                ]
                await page.unroute("**/asset-collections", hold_collection)
                assert not any(method == "POST" for method,_ in events)
                assert not errors, errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            worker.join()
            workspace.close()
        assert fingerprint(root) == before
    print("PASS: Catalogue/bin keyboard paging, focus return/no theft, exact read-only restoration, intentional removal only, 390px no-overflow")


if __name__ == "__main__":
    asyncio.run(run())
