#!/usr/bin/env python3
"""Real compiled Source Monitor proof; optional Chromium 4× CPU-throttle smoke."""
import argparse
import asyncio
import json
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.async_api import async_playwright,expect
from professional import Workspace,load_collection,make_server
from studio import Project,Video


async def run(args):
    with tempfile.TemporaryDirectory(prefix="studio-source-preview-test-") as workdir:
        home=Path(workdir)
        root=home/"project"
        clip=home/"source.rgbv"
        video=Video(32,18,1,24,8)
        clip.write_bytes(video.header()+b"".join(bytes((40+i*18,90,160))*576 for i in range(8)))
        p=Project(root,create=True)
        try:
            asset=p.import_rgbv(clip)
            p.command({"op":"append","asset":asset,"in":1,"out":7},0,"cut")
            original=p.state()
            before=p.render_rgbv(home/"before.rgbv")
        finally:
            p.close()
        work=Workspace(root)
        server=make_server(work,load_collection(goya=args.goya),0)
        server_thread=threading.Thread(target=server.serve_forever,daemon=True)
        server_thread.start()
        requested=[]
        page_errors=[]
        smoke=[]
        try:
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path=args.chromium,
                    args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"])
                context=await browser.new_context(viewport={"width":1440,"height":900})
                page=await context.new_page()
                page.on("pageerror",lambda e:page_errors.append(str(e)))
                page.on("request",lambda r:requested.append(r.url))
                base_url=f"http://127.0.0.1:{server.server_port}"
                await page.goto(base_url)
                await page.locator("body[data-ready=true]").wait_for()
                await page.locator("#nav_edit").click()
                control=page.locator("#source_proxy_toggle")
                viewer=page.locator("#source_monitor_surface")
                await expect(control).to_have_text("Prepare proxy")
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame 0")
                assert any("/source-frame?" in url for url in requested)
                assert not any("/source-proxy-frame?" in url for url in requested)
                assert work.state()["source_proxy"] is None

                normal=work.source_proxy_session._command
                def delayed(asset, target):
                    import sys
                    cmd=normal(asset,target)
                    return [sys.executable,"-c","import os,sys,time; time.sleep(2); os.execv(sys.argv[1],sys.argv[1:])",*cmd]

                status=page.locator("#source_proxy_status")
                import sys
                slow=[sys.executable,"-c","import time; time.sleep(120)"]
                with patch.object(work.source_proxy_session,"_command",return_value=slow):
                    await control.click()
                await expect(control).to_have_text("Cancel proxy")
                await expect(status).to_have_text("Preparing proxy · original active")
                first=work.source_proxy_session.snapshot()
                first_proc=work.source_proxy_session.proc
                first_dir=Path(work.source_proxy_session.store.name)
                denied_cancel=await page.request.post(base_url+"/source-proxy-cancel",
                    data={"asset":asset,"build":first["build"]})
                assert denied_cancel.status==400 and (await denied_cancel.json())["error"]=="Session token required"
                async with page.expect_response(lambda r:r.url.endswith("/source-proxy-cancel") and r.ok) as cancelled:
                    await control.click()
                token=(await (await cancelled.value).request.all_headers())["x-studio-token"]
                await expect(status).to_have_text("Proxy cancelled · original active")
                await expect(control).to_have_text("Prepare proxy")
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame 0")
                assert first_proc.poll() is not None and not first_dir.exists()
                with patch.object(work.source_proxy_session,"_command",side_effect=delayed):
                    await control.click()
                await expect(control).to_have_text("Cancel proxy")
                assert work.state()["source_proxy"]["build"]!=first["build"]
                stale=await page.request.post(base_url+"/source-proxy-cancel",headers={"X-Studio-Token":token},
                    data={"asset":asset,"build":first["build"]})
                assert stale.status==400 and "No matching active" in (await stale.json())["error"]
                assert work.state()["source_proxy"]["status"]=="running"
                async with page.expect_response(lambda r:"/source-frame?" in r.url and "tick=1" in r.url):
                    await page.locator("#source_next").click()
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame 1")
                assert not any("/source-proxy-frame?" in url for url in requested)
                await expect(control).to_have_text("Use proxy",timeout=12000)
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame 1")

                denied=await page.request.get(base_url+f"/source-proxy-frame?asset={asset}&tick=1")
                assert denied.status==400 and (await denied.json())["error"]=="Session token required"

                async with page.expect_response(lambda r:"/source-proxy-frame?" in r.url and r.ok):
                    await control.click()
                await expect(viewer).to_contain_text("SOURCE PROXY · 16×9 · preview only")
                await expect(viewer.locator("img")).to_have_attribute("alt","Source proxy frame 1")
                assert await viewer.locator("img").evaluate("i=>[i.naturalWidth,i.naturalHeight]")==[16,9]
                assert "F 00001" in await page.locator("#source_playhead").inner_text()

                async with page.expect_response(lambda r:"/source-frame?" in r.url and "tick=1" in r.url and r.ok):
                    await control.click()
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame 1")
                await expect(viewer).not_to_contain_text("SOURCE PROXY")
                async with page.expect_response(lambda r:"/source-frame?" in r.url and "tick=2" in r.url and r.ok):
                    await page.locator("#source_next").click()
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame 2")
                await control.click()
                await expect(viewer.locator("img")).to_have_attribute("alt","Source proxy frame 2")

                if args.cpu_throttle:
                    session=await context.new_cdp_session(page)
                    await session.send("Emulation.setCPUThrottlingRate",{"rate":args.cpu_throttle})
                    try:
                        for tick in (3,4,5):
                            start=time.perf_counter()
                            await page.locator("#source_next").click()
                            await expect(viewer.locator("img")).to_have_attribute("alt",f"Source proxy frame {tick}")
                            smoke.append((time.perf_counter()-start)*1000)
                    finally:
                        await session.send("Emulation.setCPUThrottlingRate",{"rate":1})
                        await session.detach()

                with work.source_proxy_session.cache.open("r+b") as cache:
                    cache.seek(-1,2)
                    was=cache.read(1)
                    cache.seek(-1,2)
                    cache.write(bytes([was[0]^255]))
                await page.locator("#source_next").click()
                await expect(viewer.locator("img")).to_have_attribute("alt","Source frame "+("6" if smoke else "3"))
                await expect(viewer).not_to_contain_text("SOURCE PROXY")
                await expect(control).to_have_text("Retry proxy")
                assert work.state()["source_proxy"]["status"]=="failed"
                assert not page_errors,page_errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join()
            work.close()

        p=Project(root)
        try:
            assert p.state()==original
            after=p.render_rgbv(home/"after.rgbv")
            assert before["samples_sha256"]==after["samples_sha256"]
            assert (home/"before.rgbv").read_bytes()==(home/"after.rgbv").read_bytes()
        finally:
            p.close()
    print(json.dumps({"goya_source_monitor_pass":True,"cancel_reaped_worker":True,
                      "stale_cancel_rejected":True,"unauthenticated_cancel_rejected":True,"native_first_and_after_toggle":True,
                      "stale_proxy_falls_back_to_labelled_original":True,"exact_export_unchanged":True,
                      "emulated_cpu_rate":args.cpu_throttle,"proxy_seek_smoke_ms":smoke,
                      "scope":"Actual Goya-compiled Chromium interaction. CPU throttle is emulation, not low-end hardware."},indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--goya",required=True)
    p.add_argument("--chromium",required=True)
    p.add_argument("--cpu-throttle",type=int,choices=(2,4,6))
    asyncio.run(run(p.parse_args()))
