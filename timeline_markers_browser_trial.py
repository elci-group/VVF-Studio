#!/usr/bin/env python3
"""Verify opt-in marker editing in actual Goya scenes and Chromium."""
import asyncio
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project, Video
from studio_marker_metadata import marker_digest


async def run():
    scenes=load_collection(goya=os.environ["GOYA_STUDIO_BIN"])
    with tempfile.TemporaryDirectory(prefix="studio-marker-browser-") as workdir:
        home=Path(workdir)
        source=home/"original.rgbv"
        source.write_bytes(Video(32,18,1,24,12).header()+
                           b"".join(bytes((40+i,80+i,120+i))*(32*18) for i in range(12)))
        digest=hashlib.sha256(source.read_bytes()).hexdigest()
        roots=[home/"marker",home/"ordinary",home/"legacy"]
        for i,root in enumerate(roots[:2]):
            p=Project(root,create=True,marker_schema=(i==0))
            try:
                asset=p.import_rgbv(source)
                p.command({"op":"append","asset":asset,"in":0,"out":12},0,"cut")
                if i==0: initial=p.state()
            finally:p.close()
        roots[2].mkdir()
        (roots[2]/"assets").mkdir()
        with sqlite3.connect(roots[2]/"project.sqlite3") as db:
            db.executescript("""
                CREATE TABLE meta(schema_version INTEGER NOT NULL,revision INTEGER NOT NULL,cursor INTEGER NOT NULL);
                CREATE TABLE states(pos INTEGER PRIMARY KEY,graph TEXT NOT NULL);
                CREATE TABLE assets(id TEXT PRIMARY KEY,label TEXT NOT NULL,width INTEGER NOT NULL,
                    height INTEGER NOT NULL,num INTEGER NOT NULL,den INTEGER NOT NULL,count INTEGER NOT NULL);
                CREATE TABLE commands(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,request TEXT NOT NULL);
                INSERT INTO meta VALUES(1,0,0);
                INSERT INTO states VALUES(0,'{"clips":[]}');
            """)

        async with async_playwright() as pw:
            browser=await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM"),
                args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"])
            for index,root in enumerate(roots):
                work=Workspace(root,os.environ.get("VVF_STUDIO_TEST_VVF"))
                server=make_server(work,scenes,0)
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                page=await browser.new_page(base_url=f"http://127.0.0.1:{server.server_port}",
                                            viewport={"width":1440,"height":900})
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                async def state():
                    return await (await page.request.get("/state")).json()
                try:
                    await page.goto("/")
                    await page.locator("body[data-ready=true]").wait_for()
                    await page.locator("#nav_edit").click()
                    marker=page.locator("#timeline_markers")
                    dlg=page.get_by_role("dialog",name="Timeline markers")
                    if index:
                        await expect(marker).to_be_hidden()
                        old=await state()
                        assert old["timeline_markers"] is None
                        token=await page.locator('meta[name=studio-session]').get_attribute("content")
                        payload={"command":{"op":"set-markers","before_sha256":marker_digest([]),"markers":[]},
                                 "revision":old["revision"],"id":"wrong-profile"}
                        bad=await page.evaluate("""async ([p,t])=>(await fetch('/markers-edit',{method:'POST',
                              headers:{'X-Studio-Token':t,'Content-Type':'application/json'},body:JSON.stringify(p)})).status""",[payload,token])
                        assert bad==400,bad
                        assert (await state())["graph"]==old["graph"]
                        continue

                    async def go(frame):
                        field=page.locator("#seek_value")
                        await field.fill(str(frame))
                        await field.press("Enter")
                        await page.locator("#seek").focus()
                        await expect(field).to_have_value(str(frame))
                    await go(4)
                    before_png=work.frame(initial["revision"],4)
                    await marker.click()
                    await expect(dlg).to_be_visible()
                    await expect(page.get_by_role("button",name="Add at frame 4")).to_be_enabled()
                    await expect(page.get_by_label("New marker label")).to_be_focused()
                    await page.get_by_label("New marker label").fill("Interview <cue> 🎬")
                    await page.get_by_label("New marker label").press("Enter")
                    await expect(dlg).to_be_hidden()
                    await expect(marker).to_have_text("Markers (1)")
                    await expect(marker).to_be_focused()
                    marked=await state()
                    rows=marked["graph"]["markers"]
                    assert len(rows)==1 and rows[0]["label"]=="Interview <cue> 🎬" and rows[0]["frame"]==4,rows
                    assert marked["graph"]["clips"]==initial["graph"]["clips"]
                    assert work.frame(marked["revision"],4)==before_png
                    await go(12)
                    await marker.click()
                    await expect(page.locator("#marker_add")).to_be_disabled()
                    await page.get_by_role("button",name="Interview <cue> 🎬 · F4").click()
                    await expect(page.locator("#seek_value")).to_have_value("4")
                    assert (await state())["revision"]==marked["revision"]
                    await marker.click()
                    await expect(page.locator("#monitor_surface img")).to_be_visible(timeout=5000)
                    screenshot=os.environ.get("STUDIO_MARKER_SCREENSHOT")
                    if screenshot: await page.screenshot(path=screenshot)
                    p=Project(root)
                    try:
                        new={"id":"external","frame":7,"label":"Added from second editor","kind":"cue"}
                        p.command({"op":"set-markers","before_sha256":marker_digest(rows),"markers":[*rows,new]},
                                  marked["revision"],"external")
                    finally:p.close()
                    await page.get_by_role("button",name="Remove Interview <cue> 🎬 at frame 4").click()
                    await expect(page.locator("#marker_status")).to_contain_text("no marker edit was applied")
                    await expect(page.get_by_role("button",name="Added from second editor · F7")).to_be_visible()
                    both=await state()
                    assert both["graph"]["markers"]==[*rows,new]
                    await page.get_by_role("button",name="Remove Interview <cue> 🎬 at frame 4").click()
                    await expect(marker).to_have_text("Markers (1)")
                    removed=await state()
                    assert removed["graph"]["markers"]==[new]
                    await page.get_by_role("button",name="Undo",exact=True).click()
                    await expect(marker).to_have_text("Markers (2)")
                    assert (await state())["graph"]==both["graph"]
                    await page.get_by_role("button",name="Redo",exact=True).click()
                    await expect(marker).to_have_text("Markers (1)")
                    assert (await state())["graph"]==removed["graph"]
                    await marker.click()
                    await page.keyboard.press("Control+z")
                    assert (await state())["graph"]==removed["graph"]
                    await page.keyboard.press("Escape")
                    await expect(marker).to_be_focused()
                    await page.set_viewport_size({"width": 390, "height": 760})
                    await marker.click()
                    await expect(dlg).to_be_visible()
                    bounds = await dlg.bounding_box()
                    assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 390
                    await dlg.get_by_role("button", name="Close", exact=True).click()
                    await expect(dlg).to_be_hidden()
                    await expect(marker).to_be_focused()
                    latest=await state()
                    assert latest["revision"]==removed["revision"]+2
                    assert work.frame(latest["revision"],4)==before_png
                    assert hashlib.sha256(source.read_bytes()).hexdigest()==digest
                    assert not errors,errors
                finally:
                    await page.close()
                    server.shutdown();server.server_close();thread.join();work.close()
            await browser.close()
    print("Goya + Chromium: exact-frame marker add/seek/remove, editable history, stale refusal, legacy hidden, and matching picture")


if __name__=="__main__":
    asyncio.run(run())
