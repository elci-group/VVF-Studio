"""Run only the explicit local Chromium check for standalone source proxies.

This is intentionally separate from the native no-skips Deliver gate.
Set VVF_STUDIO_TEST_CHROMIUM to the executable to run it.
"""
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
import test_source_proxy as _fixture
from studio_source_proxy import audition_page, build_proxy, open_proxy


class SourceProxyBrowserTrial(unittest.TestCase):
    setUp = _fixture.SourceProxyTests.setUp

    def test_offline_browser_scrubber_label_and_exact_source_ticks(self):
        from playwright.sync_api import sync_playwright
        build_proxy(self.project,self.identity,self.proxy)
        page_file = self.root / "audition.html"
        with open_proxy(self.project,self.identity,self.proxy) as proxy:
            page_file.write_text(audition_page(proxy,1,5),encoding="utf-8")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["VVF_STUDIO_TEST_CHROMIUM"],
                                         args=["--no-sandbox","--disable-dev-shm-usage","--disable-background-networking"])
            try:
                page = browser.new_page()
                remote_requests = []
                page.on("request", lambda r: remote_requests.append(r.url) if r.url.startswith(("http:","https:")) else None)
                page.goto(page_file.as_uri())
                source_before = page.locator("#view").get_attribute("src")
                for tick in (4,2):
                    page.locator("#tick").evaluate("(el,t)=>{el.value=t;el.dispatchEvent(new Event('input'))}",tick)
                    self.assertIn(f"source frame {tick}",page.locator("#where").inner_text())
                    self.assertIn("not export",page.locator("header").inner_text())
                    page.wait_for_function("document.getElementById('view').naturalWidth===4")
                    self.assertNotEqual(source_before,page.locator("#view").get_attribute("src"))
                self.assertEqual(remote_requests,[])
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
