"""Controlled ordinary Program preview races using actual native VVF, Goya and Chromium."""
import argparse
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
from urllib.parse import parse_qs, urlsplit
import zlib

try:
    from playwright.async_api import async_playwright, expect
except ModuleNotFoundError:
    raise SystemExit("Install Playwright and set CHROMIUM to a working Chromium executable")

from professional import Workspace, load_collection, make_server
from studio import Codec, Project, StudioError, Video

WIDTH, HEIGHT, COUNT = 32, 18, 8


def fixture(home, codec):
    root = home / "program-project"
    project = Project(root, create=True)
    colors = {}
    try:
        for index, name in enumerate(("first", "second")):
            frames = [
                bytes(channel for y in range(HEIGHT) for x in range(WIDTH)
                      for channel in ((31 + 100*index + 7*t + x) % 256,
                                      (37 + 31*index + 9*t + y) % 256,
                                      (85 + 42*index + t + x + y) % 256))
                for t in range(COUNT)
            ]
            raw, vvf = home / f"{name}.rgbv", home / f"{name}.vvf"
            raw.write_bytes(Video(WIDTH, HEIGHT, 1, 24, COUNT).header() + b"".join(frames))
            codec.run("encode", raw, "-o", vvf, "--max-error", 0, "--tiled", "--memory-profile", "consumer")
            codec.run("verify", vvf, "--source", raw)
            asset = codec.import_vvf(project, vvf)
            project.command({"op":"append","asset":asset,"in":0,"out":COUNT}, index, f"source-{index}")
            colors[name] = frames
    finally:
        project.close()
    return root, colors


def rgb8_png(data):
    """Independent decoder for the fixture's unfiltered RGB8 PNGs."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    position, parts = 8, []
    while position + 12 <= len(data):
        size = struct.unpack_from(">I", data, position)[0]
        kind, payload = data[position+4:position+8], data[position+8:position+8+size]
        position += 12 + size
        if kind == b"IHDR":
            assert struct.unpack(">IIBBBBB",payload)==(WIDTH,HEIGHT,8,2,0,0,0)
        elif kind == b"IDAT":
            parts.append(payload)
        elif kind == b"IEND":
            break
    scan = zlib.decompress(b"".join(parts))
    stride = WIDTH*3+1
    assert len(scan)==HEIGHT*stride and all(scan[y*stride]==0 for y in range(HEIGHT))
    return b"".join(scan[y*stride+1:(y+1)*stride] for y in range(HEIGHT))


@contextmanager
def local(root, collection, codec, fail_once=False):
    work = Workspace(root, codec.executable)
    event = threading.Event()
    real = work.frame
    if fail_once:
        def camera(revision, tick):
            if (revision,tick)==(3,4) and not event.is_set():
                event.set()
                raise StudioError("Controlled Program renderer failure")
            return real(revision,tick)
        work.frame = camera
    server = make_server(work, collection, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", event
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        work.close()


def query(url, revision, tick):
    address = urlsplit(url)
    return address.path=="/frame" and parse_qs(address.query)=={"revision":[str(revision)],"tick":[str(tick)]}


async def seek(page, n):
    await page.locator("#seek_value").fill(str(n))
    await page.locator("#seek_value").press("Enter")


async def edit(page):
    await page.goto("/")
    await page.locator("body[data-ready=true]").wait_for()
    await page.locator("#nav_edit").click()
    return page.locator("#monitor_surface")


async def shown(monitor, frame):
    image = monitor.get_by_role("img",name=f"Program frame {frame}",exact=True)
    await expect(image).to_be_visible(timeout=5000)
    pixels = await image.evaluate("""img => {
        const c=document.createElement('canvas');
        c.width=img.naturalWidth;c.height=img.naturalHeight;
        const ctx=c.getContext('2d',{willReadFrequently:true});ctx.drawImage(img,0,0);
        const rgba=ctx.getImageData(0,0,c.width,c.height).data;
        return Array.from(rgba).filter((_,i)=>i%4!==3);
    }""")
    return bytes(pixels)


async def run(observe):
    codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
    goya=os.environ.get("GOYA_STUDIO_BIN")
    if not goya or not Path(goya).is_file():
        raise SystemExit("Set GOYA_STUDIO_BIN to the pinned real Studio compiler")
    collection=load_collection(goya=goya)
    browser_errors=[]
    with tempfile.TemporaryDirectory(prefix="vvf-program-revision-") as workdir:
        root, frames=fixture(Path(workdir),codec)
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM"),
                args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"])
            with local(root,collection,codec,True) as (url,failure):
                page=await browser.new_page(base_url=url,viewport={"width":1440,"height":920})
                page.on("pageerror",lambda e:browser_errors.append(str(e)))
                monitor=await edit(page)
                assert await shown(monitor,0)==frames["first"][0]
                held,release,delivered=asyncio.Event(),asyncio.Event(),asyncio.Event()
                edit_held,edit_release=asyncio.Event(),asyncio.Event()
                stored={}
                async def stall_old(route):
                    if query(route.request.url,2,2) and not held.is_set():
                        response=await route.fetch()
                        assert response.ok
                        stored["old"]=await response.body()
                        held.set()
                        await release.wait()
                        try:
                            await route.fulfill(response=response)
                        finally:
                            delivered.set()
                    elif query(route.request.url,3,2) and not edit_held.is_set():
                        response=await route.fetch()
                        assert response.ok
                        edit_held.set()
                        await edit_release.wait()
                        await route.fulfill(response=response)
                    else:
                        await route.continue_()
                await page.route("**/frame?*",stall_old)
                try:
                    await seek(page,2)
                    await asyncio.wait_for(held.wait(),timeout=8)
                    await expect(monitor).to_have_attribute("aria-busy","true")
                    previous_visible=await monitor.locator("img").count()
                    assert rgb8_png(stored["old"])==frames["first"][2]

                    await page.locator("#delete").click()
                    await asyncio.wait_for(edit_held.wait(),timeout=8)
                    await expect(page.locator("#revision")).to_have_text("REV 003")
                    await expect(monitor).to_have_attribute("aria-busy","true")
                    previous_visible_after_edit=await monitor.locator("img").count()
                    async with page.expect_response(lambda r:query(r.url,3,2) and r.ok) as edited:
                        edit_release.set()
                    edited_bytes=await (await edited.value).body()
                    assert await shown(monitor,2)==frames["second"][2]
                    assert rgb8_png(edited_bytes)==frames["second"][2]
                    assert stored["old"]!=edited_bytes

                    async with page.expect_response(lambda r:query(r.url,2,2) and r.ok):
                        release.set()
                    await asyncio.wait_for(delivered.wait(),timeout=8)
                    await page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
                    assert await shown(monitor,2)==frames["second"][2]
                finally:
                    release.set()
                    edit_release.set()
                    await page.unroute("**/frame?*",stall_old)

                await seek(page,4)
                await expect(monitor).to_contain_text("Controlled Program renderer failure")
                assert failure.is_set() and await monitor.locator("img").count()==0
                successful=[]
                def record(response):
                    if query(response.url,3,4) and response.ok:
                        successful.append(response)
                page.on("response",record)
                await seek(page,4)
                if observe:
                    await page.wait_for_timeout(800)
                    retry_ok=bool(successful)
                else:
                    assert await shown(monitor,4)==frames["second"][4]
                    retry_ok=True
                recovered=await successful[-1].body() if retry_ok else None
                if recovered:
                    assert rgb8_png(recovered)==frames["second"][4]
                await page.close()

            # A fresh host/codec/Workspace instance opens the same committed project.
            with local(root,collection,codec) as (url,_):
                page=await browser.new_page(base_url=url,viewport={"width":1440,"height":920})
                page.on("pageerror",lambda e:browser_errors.append(str(e)))
                monitor=await edit(page)
                await expect(page.locator("#revision")).to_have_text("REV 003")
                async with page.expect_response(lambda r:query(r.url,3,4) and r.ok) as restarted:
                    await seek(page,4)
                after_restart=await (await restarted.value).body()
                assert await shown(monitor,4)==frames["second"][4]
                assert rgb8_png(after_restart)==frames["second"][4]
                if recovered is not None:
                    assert after_restart==recovered
                await page.close()
            await browser.close()
        p=Project(root,vvf=codec.executable)
        try:
            assert p.state()["revision"]==3
            frame=p.frame(4)[1]
            assert frame == frames["second"][4]
        finally:
            p.close()
    assert not browser_errors,browser_errors
    evidence={"superseded_picture_visible_while_pending":bool(previous_visible),
              "old_picture_visible_while_new_revision_pending":bool(previous_visible_after_edit),
              "delayed_old_revision_overwrote_current":False,
              "same_tick_renderer_failure_retry":retry_ok,"native_rgb_exact_after_restart":True,
              "restart_png_sha256":hashlib.sha256(after_restart).hexdigest(),
              "restart_png_identical_to_retry": after_restart==recovered if recovered else None}
    print(json.dumps(evidence,sort_keys=True))
    if not observe:
        assert not previous_visible and not previous_visible_after_edit and retry_ok


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--observe",action="store_true",help="record behavior on a pre-fix build without enforcing the two new display assertions")
    asyncio.run(run(cli.parse_args().observe))
