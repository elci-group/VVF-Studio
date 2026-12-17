"""Verify opt-in local GBR-style Goya still-preview and native fallback."""
import asyncio
from io import BytesIO
import os
from pathlib import Path
import tempfile
import threading

from PIL import Image
from playwright.async_api import async_playwright, expect
from professional import Workspace, load_collection, make_server
from studio import Codec, Project, Video


async def run():
    codec=Codec(os.environ["VVF_STUDIO_TEST_VVF"])
    goya=os.environ["GOYA_STUDIO_BIN"]
    with tempfile.TemporaryDirectory(prefix="studio-gbr-browser-") as workdir:
        root=Path(workdir)
        picture=[bytes((25,60,90))*32,bytes(range(24))*4,bytes((200,81,39))*32]
        video=Video(8,4,1,24,len(picture))
        rgbv=root/"source.rgbv"
        rgbv.write_bytes(video.header()+b"".join(picture))
        coded=root/"source.vvf"
        codec.run("encode",rgbv,"-o",coded,"--tiled","--window-frames",3)
        project=Project(root/"edit",create=True,vvf=codec.executable)
        aid=codec.import_vvf(project,coded)
        project.command({"op":"append","asset":aid,"in":0,"out":3},0,"cut")
        original=project.state()
        project.close()
        work=Workspace(root/"edit",codec.executable,gbr_preview=True)
        server=make_server(work,load_collection(goya=goya),0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f"http://127.0.0.1:{server.server_port}"
        try:
            async with async_playwright() as pw:
                options={"args":["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"]}
                if os.environ.get("CHROMIUM"):
                    options["executable_path"]=os.environ["CHROMIUM"]
                browser=await pw.chromium.launch(**options)
                page=await browser.new_page(viewport={"width":1280,"height":920})
                await page.goto(url)
                await page.locator("body[data-ready=true]").wait_for()
                token=await page.locator('meta[name="studio-session"]').get_attribute("content")

                async def frame(rev,tick):
                    response=await page.request.get(url+f"/frame?revision={rev}&tick={tick}")
                    assert response.ok,(response.status,await response.text())
                    image=Image.open(BytesIO(await response.body()))
                    assert image.size==(8,4),image.size
                    return image.convert("RGB").tobytes()

                assert await frame(1,1)==picture[1]
                unauth=await page.request.post(url+"/gbr-preview",data={"revision":1,"start":0,"end":3})
                assert unauth.status==400,(unauth.status,await unauth.text())
                await page.locator("#nav_operations").click()
                await page.locator("#ops_gbr_prepare").click()
                await expect(page.locator("#notice")).to_contain_text("Verified reusable frames 0–2")
                assert await frame(1,1)==picture[1]
                status=await (await page.request.get(url+"/state")).json()
                assert status["gbr_preview"]["last_prepare"]["admitted"]
                assert status["gbr_preview"]["hits"]>=1,status
                assert status["revision"]==original["revision"] and status["graph"]==original["graph"]
                reply=await page.request.post(url+"/edit",headers={"X-Studio-Token":token},
                    data={"revision":1,"id":"later-edit","command":{"op":"trim","clip":0,"in":1,"out":3}})
                assert reply.ok,(reply.status,await reply.text())
                assert (await page.request.get(url+"/frame?revision=1&tick=0")).status==409
                assert await frame(2,0)==picture[1]
                status=await (await page.request.get(url+"/state")).json()
                assert status["gbr_preview"]["last_prepare"] is None
                assert status["gbr_preview"]["native_fallbacks"]>=2,status
                await browser.close()
        finally:
            server.shutdown()
            server.server_close()
            work.close()
        print("PASS: Goya Operations opt-in, exact native/recipe still bytes, unauthorized refusal, unchanged edit, stale proof and native fallback")


if __name__=="__main__":
    asyncio.run(run())
