"""Run a real Goya/Chromium trial of the Edit pane's bounded A1 waveform."""
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import threading
import struct

try:
    from playwright.async_api import async_playwright, expect
except ModuleNotFoundError:
    raise SystemExit("Install Playwright and provide CHROMIUM and the pinned GOYA_STUDIO_BIN")

from professional import Workspace, load_collection, make_server
from studio import Project, Video


def fixture(home, *, long=False):
    root = home / ("long" if long else "short")
    video = home / ("long.rgbv" if long else "short.rgbv")
    pcm = home / ("long.pcm" if long else "short.pcm")
    count = 1400 if long else 20
    video.write_bytes(Video(32, 18, 1, 24, count).header() + bytes((30,70,120)) * (32*18*count))
    if long:
        # Distinct signed peak on each channel; not an empty or muted clip.
        pcm.write_bytes(struct.pack("<hh",2800,-6300) * (count * 2000))
        data = None
    else:
        data = [(((i//96)%16)*2734-20505, 13100-((i//139)%16)*1800) for i in range(count * 2000)]
        pcm.write_bytes(b"".join(struct.pack("<hh", *pair) for pair in data))
    project = Project(root, create=True)
    try:
        linked = project.import_rgbv(video, pcm_path=pcm)
        project.command({"op":"append","asset":linked,"in":0 if long else 2,"out":count if long else 10},
                        0,"initial-audio")
        if not long:
            silent = project.import_rgbv(video)
            project.command({"op":"append","asset":silent,"in":0,"out":6},1,"initial-silence")
            data = data[4000:20000] + [(0,0)] * 12000
    finally:
        project.close()
    return root, linked, data


@contextmanager
def local(root, collection):
    workspace = Workspace(root)
    server = make_server(workspace, collection, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield workspace, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        workspace.close()


async def edit(page):
    await page.goto("/")
    await page.locator("body[data-ready=true]").wait_for()
    await page.locator("#nav_edit").click()
    return page.get_by_role("group", name="A1 linked audio waveform")


async def seek(page, frame):
    await page.locator("#seek_value").fill(str(frame))
    await page.locator("#seek_value").press("Enter")


def oracle(data, bins):
    points = []
    for i in range(bins):
        start, stop = i*len(data)//bins, (i+1)*len(data)//bins
        left,right = zip(*data[start:stop])
        points.append({"start_sample":start,"end_sample":stop,
                       "left":[min(left),max(left)],"right":[min(right),max(right)]})
    return points


async def run():
    goya = os.environ.get("GOYA_STUDIO_BIN")
    if not goya or not Path(goya).is_file():
        raise SystemExit("Set GOYA_STUDIO_BIN to the pinned real Studio compiler")
    collection = load_collection(goya=goya)
    errors = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM"),
                    args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"])
        with tempfile.TemporaryDirectory(prefix="vvf-waveform-ui-") as dirname:
            home = Path(dirname)
            root, _, pcm = fixture(home)
            with local(root, collection) as (_, url):
                page = await browser.new_page(base_url=url, viewport={"width":1440,"height":900})
                page.on("pageerror", lambda err: errors.append(str(err)))
                async with page.expect_response(lambda r: "/waveform?revision=2" in r.url) as received:
                    lane = await edit(page)
                reply = await (await received.value).json()
                assert reply["points"]==oracle(pcm, len(reply["points"]))
                await expect(lane).to_have_attribute("data-state","ready")
                await expect(lane.get_by_role("status")).to_contain_text("Linked A1 peaks")
                await expect(lane.get_by_role("status")).to_contain_text("Left -20505 to 20505")
                path = lane.locator(".a1-wave-left")
                before = await path.get_attribute("d")
                assert before and before.count("M ")==len(reply["points"])
                assert await lane.evaluate("(n)=>n.scrollWidth===n.clientWidth")
                save=os.environ.get("WAVEFORM_SCREENSHOT")
                if save:
                    await page.screenshot(path=save)
                await page.set_viewport_size({"width":980,"height":760})
                assert await lane.evaluate("(n)=>n.scrollWidth===n.clientWidth")
                await page.locator('#timeline_surface button[data-track-focus="base-0"]').click()
                await page.locator("#delete").click()
                await expect(lane).to_have_attribute("data-revision","3")
                await expect(lane).to_have_attribute("data-state","silent")
                await expect(lane.get_by_role("status")).to_contain_text("Silent A1 window")
                assert await lane.locator(".a1-wave-left").get_attribute("d")!=before
                await page.close()

            root, linked, _ = fixture(home,long=True)
            with local(root,collection) as (workspace,url):
                page=await browser.new_page(base_url=url,viewport={"width":980,"height":760})
                page.on("pageerror",lambda err:errors.append(str(err)))
                # Record real AbortSignal events without changing any normal reply.
                await page.add_init_script("""(() => {
                    window.waveAborts=[];
                    const native=window.fetch;
                    window.fetch=(url,options)=>{
                      if(typeof url==='string' && url.startsWith('/waveform?'))
                        options.signal.addEventListener('abort',()=>window.waveAborts.push(url),{once:true});
                      return native(url,options);
                    };
                })()""")
                async with page.expect_response(lambda r: "/waveform?revision=1&start=0" in r.url) as received:
                    lane=await edit(page)
                initial=await (await received.value).json()
                await expect(lane).to_have_attribute("data-state","ready")
                await expect(lane).to_have_attribute("data-window-end","524")
                assert initial["pcm_bytes_read"]<=4*1024**2
                assert initial["pcm_bytes_read"]<1400*2000*4
                assert all(row["left"]==[2800,2800] and row["right"]==[-6300,-6300] for row in initial["points"])
                await expect(lane).to_contain_text("Playhead window")
                waiting,release=asyncio.Event(),asyncio.Event()
                async def hold(route):
                    if "&start=524&" in route.request.url:
                        waiting.set()
                        await release.wait()
                        try:
                            await route.continue_()
                        except Exception:
                            return  # Chromium can already have cancelled this route.
                    else:
                        await route.continue_()
                await page.route("**/waveform?*",hold)
                try:
                    await seek(page,700)
                    await asyncio.wait_for(waiting.wait(),timeout=8)
                    await seek(page,1200)
                    await expect(lane).to_have_attribute("data-window-start","1048")
                    await expect(lane).to_have_attribute("data-state","ready")
                    assert await page.evaluate("window.waveAborts.some(url=>url.includes('&start=524&'))")
                finally:
                    release.set()
                    await page.unroute("**/waveform?*",hold)
                workspace.edit({"command":{"op":"append","asset":linked,"in":1,"out":3},
                                "revision":1,"id":"external-edit"})
                await seek(page,0)
                await expect(lane).to_have_attribute("data-state","stale")
                await expect(lane.get_by_role("status")).to_contain_text("revision changed")
                assert await lane.locator(".a1-wave-left").get_attribute("d")==""
                await page.route("**/waveform?*",lambda r:r.abort())
                await page.locator("#nav_library").click()
                await page.locator("#nav_edit").click()
                await expect(lane).to_have_attribute("data-state","unavailable")
                await expect(lane.get_by_role("status")).to_contain_text("Could not load")
                assert await lane.evaluate("(n)=>n.scrollWidth===n.clientWidth")
                await page.close()
        await browser.close()
    assert not errors, errors
    print("Goya + Chromium A1 waveform: exact PCM oracle, real edit/silence, capped playhead block, "
          "request cancellation, stale/unavailable status, and 1440/980 px containment passed")


if __name__=="__main__":
    asyncio.run(run())
