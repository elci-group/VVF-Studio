#!/usr/bin/env python3
"""Qualify the GScene editor through run-local.sh, Chromium and exact VVF export."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from playwright.async_api import async_playwright, expect
from studio import Project, Video

ROOT = Path(__file__).resolve().parent


def sha(data):
    return hashlib.sha256(data).hexdigest()


async def exercise(browser, root, work, *, remap):
    project = work / ("remapped" if remap else "normal")
    log = work / ("remapped.log" if remap else "normal.log")
    video = Video(16, 12, 1, 24, 8)
    frames = [bytes((tick * 29 + x * 17) % 256 for x in range(16 * 12 * 3)) for tick in range(8)]
    source = work / "cuts.rgbv"
    source.write_bytes(video.header() + b"".join(frames))
    with log.open("wb") as diagnostic, subprocess.Popen(
        ["sh", str(root / "run-local.sh"), str(project), "--create", "--port", "0"],
        stdout=subprocess.PIPE, stderr=diagnostic, text=True,
    ) as runner:
        try:
            url = (await asyncio.wait_for(asyncio.to_thread(runner.stdout.readline), 20)).strip()
            assert url.startswith("http://127.0.0.1:"), log.read_text()
            errors = []
            page = await browser.new_page(viewport={"width": 1440, "height": 900}, accept_downloads=True)
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(url)
            await page.locator("body[data-ready=true]").wait_for()
            async with page.expect_file_chooser() as chooser:
                await page.locator("#import_local").click()
            await (await chooser.value).set_files(source)
            await page.locator("#import_dialog button[value=import]").click()
            await expect(page.locator("#notice")).to_contain_text("Imported cuts.rgbv")
            await page.locator("#append").click()
            await expect(page.locator("#revision")).to_contain_text("001")
            await page.locator("#nav_edit").click()
            if remap:
                # Same presenter and host. The isolated GScene compiles this
                # button to append, not the undo action its ID used to imply.
                await expect(page.locator("#undo")).to_have_text("Scene-only append")
                graph_before = Project(project)
                try:
                    before = graph_before.state()
                finally:
                    graph_before.close()
                await page.locator("#undo").click()
                await expect(page.locator("#notice")).to_contain_text("Committed append")
                graph_after = Project(project)
                try:
                    after = graph_after.state()
                    assert after["revision"] == before["revision"] + 1
                    assert after["graph"]["clips"] == before["graph"]["clips"] * 2
                finally:
                    graph_after.close()
                assert not errors, errors
                await page.close()
                return {"scene_only_remap": True, "after_revision": after["revision"], "browser_errors": errors}
            seek = page.get_by_role("textbox", name="Seek to program frame")
            await seek.fill("2")
            await seek.press("Enter")
            await expect(page.locator("#monitor_surface img")).to_have_attribute("alt", "Program frame 2")
            await page.locator("#trim_begin").click()
            await expect(page.locator("#revision")).to_contain_text("002")
            await page.locator("#undo").click()
            await expect(page.locator("#revision")).to_contain_text("003")
            await page.locator("#redo").click()
            await expect(page.locator("#revision")).to_contain_text("004")
            await page.locator("#nav_operations").click()
            await page.locator("#ops_refresh").click()
            await expect(page.locator("#audit_details")).to_contain_text("r4 · redo")
            await page.locator("#nav_deliver").click()
            await page.get_by_role("textbox", name="Output filename").fill("Scene-Master.vvf")
            await page.locator("#render").click()
            await expect(page.locator("#export_status")).to_contain_text("VERIFIED", timeout=30000)
            async with page.expect_download() as transfer:
                await page.locator("#receipt_download").click()
            dest = work / "master.vvf"
            await (await transfer.value).save_as(dest)
            await page.close()
            expected = Video(16, 12, 1, 24, 6).header() + b"".join(frames[2:])
            decoded = subprocess.check_output([os.environ["VVF_BIN"], "decode", str(dest), "-o", "-", "--decode-n", "0"])
            assert decoded == expected
            assert not errors, errors
            return {"frames": 6, "exact_rgbv_bytes": len(expected), "rgbv_sha256": sha(expected), "browser_errors": errors}
        finally:
            if runner.poll() is None:
                runner.terminate()
                try:
                    runner.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    runner.kill()


async def main():
    with tempfile.TemporaryDirectory(prefix="studio-gscene-real-") as d:
        work = Path(d)
        altered = work / "alternate-ui"
        shutil.copytree(ROOT, altered, ignore=shutil.ignore_patterns(".git", ".studio-deps", "evidence", "__pycache__"))
        scene = altered / "scenes/edit.gscene"
        content = scene.read_text()
        altered_content = content.replace('set command = "undo"', 'set command = "append"').replace('text: "Undo"', 'text: "Scene-only append"')
        assert content != altered_content
        scene.write_text(altered_content)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=os.environ["CHROMIUM"],
                args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"])
            try:
                result = {"normal": await exercise(browser, ROOT, work, remap=False),
                          "remapped": await exercise(browser, altered, work, remap=True)}
            finally:
                await browser.close()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
