#!/usr/bin/env python3
"""Exercise a corrupt-project recovery through the real loopback Chromium workflow."""
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from playwright.async_api import async_playwright, expect
from studio import Project, Video

ROOT = Path(__file__).resolve().parent


async def run():
    with tempfile.TemporaryDirectory(prefix="studio-recovery-web-") as directory:
        top = Path(directory)
        original = top / "original"
        source = top / "range.rgbv"
        source.write_bytes(Video(2, 1, 1, 24, 2).header() + bytes(range(12)))
        p = Project(original, create=True)
        try:
            asset = p.import_rgbv(source)
            p.command({"op": "append", "asset": asset, "in": 0, "out": 2}, 0, "append")
            p.command({"op": "undo"}, 1, "undo-after-checkpoint")
        finally:
            p.close()
        broken = b"not an SQLite database"
        (original / "project.sqlite3").write_bytes(broken)
        serve = subprocess.Popen([sys.executable, str(ROOT / "studio_recovery_ui.py"), str(original)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            address = await asyncio.wait_for(asyncio.to_thread(serve.stdout.readline), 5)
            assert address.startswith("http://127.0.0.1:"), address
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(
                    executable_path=os.environ.get("CHROMIUM") or shutil.which("chromium"),
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking"],
                )
                page = await browser.new_page(viewport={"width": 390, "height": 844})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(address.strip())
                await expect(page.get_by_role("heading", name="Recover a project")).to_be_visible()
                await expect(page.get_by_label("Checkpoint revision")).to_have_value("1")
                button = page.get_by_role("button", name="Restore to a new project")
                await expect(button).to_be_disabled()
                await page.get_by_role("checkbox").check()
                await button.focus()
                await page.keyboard.press("Enter")
                await expect(page.get_by_role("heading", name="Recovered project is ready")).to_be_visible()
                await expect(page.locator("#result-project")).to_contain_text("original-recovered-r1 · revision 1")
                evidence = os.environ.get("STUDIO_RECOVERY_SCREENSHOT")
                if evidence:
                    await page.screenshot(path=evidence)
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                await page.get_by_role("checkbox").check()
                await button.click()
                await expect(page.get_by_role("alert")).to_contain_text("Nothing was overwritten")
                assert not errors, errors
                await browser.close()
            recovered = Project(top / "original-recovered-r1")
            try:
                assert recovered.state()["revision"] == 1
                assert recovered.frame(1)[1] == bytes(range(6, 12))
            finally:
                recovered.close()
            assert (original / "project.sqlite3").read_bytes() == broken
        finally:
            serve.terminate()
            serve.communicate(timeout=10)
    print("PASS: recovery-only launch, keyboard confirmation, exact recovered pixels, no overwrite and no mobile overflow")


if __name__ == "__main__":
    asyncio.run(run())
