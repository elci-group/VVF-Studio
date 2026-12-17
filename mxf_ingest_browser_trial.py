"""Real Goya/Chromium media chooser smoke for an aligned local MXF source."""
import asyncio
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Project


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-mxf-browser-") as workdir:
        root = Path(workdir)
        camera = root/"Broadcast.mxf"
        subprocess.run(["ffmpeg","-v","error","-nostdin",
                        "-f","lavfi","-i","testsrc2=size=128x96:rate=25",
                        "-f","lavfi","-i","sine=frequency=523:sample_rate=48000",
                        "-t","0.24","-c:v","mpeg2video","-pix_fmt","yuv422p","-threads:v","1",
                        "-c:a","pcm_s16le","-ac","2","-f","mxf",str(camera)],check=True,timeout=20)
        project = root/"edit"
        Project(project,create=True).close()
        work = Workspace(project,os.environ.get("VVF_STUDIO_TEST_VVF"))
        server = make_server(work,load_collection(goya=os.environ["GOYA_STUDIO_BIN"]),0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}"
        try:
            async with async_playwright() as pw:
                options={"args":["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"]}
                if os.environ.get("CHROMIUM"):
                    options["executable_path"]=os.environ["CHROMIUM"]
                browser = await pw.chromium.launch(**options)
                page=await browser.new_page(viewport={"width":1280,"height":920})
                errors=[]
                page.on("pageerror",lambda e: errors.append(str(e)))
                await page.goto(url)
                await page.locator("body[data-ready=true]").wait_for()
                assert ".mxf" in (await page.locator("#file").get_attribute("accept")).split(",")
                async with page.expect_file_chooser() as picker:
                    await page.locator("#import_local").click()
                await (await picker.value).set_files(camera)
                await page.locator("#import_fps").fill("25")
                await page.locator("#import_dialog button[value=import]").click()
                await expect(page.locator("#notice")).to_contain_text("Imported Broadcast.mxf with stereo audio",timeout=12000)
                await page.locator('#asset_list button[title="Broadcast.mxf"]').click()
                await page.locator("#append").click()
                await expect(page.locator("#revision")).to_contain_text("001")
                response=await page.request.get(url+"/state")
                assert response.ok
                state=await response.json()
                assert state["frames"]==6,state
                assert not errors,errors
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
        print("PASS: real Library file chooser imported aligned MXF picture and stereo, then cut all six frames")


if __name__=="__main__":
    asyncio.run(run())
