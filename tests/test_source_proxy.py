import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio import Codec, Project, StudioError, Video
from studio_source_proxy import VSP, audition_page, build_proxy, open_proxy

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "studio_source_proxy.py"
VIDEO = Video(8, 6, 1001, 24000, 5)


def source(root, name="source.rgbv", seed=0):
    path = root / name
    frames = [bytes((seed + 37*t + 7*y + 3*x + c) % 256
                    for y in range(VIDEO.height) for x in range(VIDEO.width) for c in range(3))
              for t in range(VIDEO.count)]
    path.write_bytes(VIDEO.header() + b"".join(frames))
    return path, frames


def pixels(frame):
    return b"".join(frame[(y*VIDEO.width+x)*3:(y*VIDEO.width+x)*3+3]
                    for y in range(0, VIDEO.height, 2) for x in range(0, VIDEO.width, 2))


class SourceProxyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = Project(self.root / "project", create=True)
        self.addCleanup(self.project.close)
        self.original, self.frames = source(self.root)
        self.identity = self.project.import_rgbv(self.original)
        self.proxy = self.root / "source.vsp"

    def test_seek_preserves_canonical_identity_timebase_still_and_edit_export(self):
        p = self.project
        p.command({"op": "append", "asset": self.identity, "in": 1, "out": 5}, 0, "edit")
        state = p.state()
        exact_before = p.frame(2)
        p.render_rgbv(self.root / "before.rgbv")
        result = build_proxy(p, self.identity, self.proxy)
        self.assertEqual((result["width"], result["height"], result["frames"]), (4,3,5))
        self.assertEqual((result["timebase_num"], result["timebase_den"]), (1001,24000))
        with open_proxy(p, self.identity, self.proxy) as proxy:
            self.assertEqual(proxy.video, VIDEO)
            for tick in (4,0,2):
                self.assertEqual(proxy.frame(tick), pixels(self.frames[tick]))
            for tick in (-1,5,True):
                with self.assertRaises(StudioError):
                    proxy.frame(tick)
            page = audition_page(proxy, 1, 5)
            self.assertIn("LOW-RES SOURCE PROXY", page)
            self.assertIn("not export", page)
            self.assertIn('min="1" max="4"', page)
            self.assertIn("1001/24000", page)
        p.render_rgbv(self.root / "after.rgbv")
        self.assertEqual(p.state(), state)
        self.assertEqual(p.frame(2), exact_before)
        self.assertEqual(p.source_frame(self.identity, 2), (VIDEO,self.frames[2]))
        self.assertEqual((self.root/"before.rgbv").read_bytes(), (self.root/"after.rgbv").read_bytes())

    def test_wrong_identity_geometry_timebase_count_payload_and_type(self):
        p = self.project
        build_proxy(p, self.identity, self.proxy)
        other, _ = source(self.root, "other.rgbv", seed=13)
        other_id = p.import_rgbv(other)
        with self.assertRaisesRegex(StudioError,"identity"):
            with open_proxy(p, other_id, self.proxy):
                self.fail("proxy must not open for another asset")
        original = self.proxy.read_bytes()
        header = list(VSP.unpack(original[:VSP.size]))
        for field in (2,4,5,6,7,8):
            modified = header.copy()
            modified[field] += 1
            self.proxy.write_bytes(VSP.pack(*modified)+original[VSP.size:])
            with self.assertRaisesRegex(StudioError,"metadata|geometry"):
                with open_proxy(p,self.identity,self.proxy):
                    self.fail("modified proxy metadata must fail validation")
        for broken in (original[:-1], original[:-1] + bytes([original[-1]^255])):
            self.proxy.write_bytes(broken)
            with self.assertRaisesRegex(StudioError,"length|integrity"):
                with open_proxy(p,self.identity,self.proxy):
                    self.fail("modified proxy payload must fail validation")
        self.proxy.write_bytes(original)
        link = self.root / "link.vsp"
        link.symlink_to(self.proxy)
        with self.assertRaisesRegex(StudioError,"unsafe"):
            with open_proxy(p,self.identity,link):
                self.fail("proxy symlink must not be used")
        if hasattr(os,"mkfifo"):
            fifo = self.root / "proxy-fifo"
            os.mkfifo(fifo)
            with self.assertRaisesRegex(StudioError,"type"):
                with open_proxy(p,self.identity,fifo):
                    self.fail("proxy FIFO must not be used")
        with self.assertRaisesRegex(StudioError,"already exists"):
            build_proxy(p,self.identity,self.proxy)

    def test_bounds_and_failed_generation_leave_no_cache(self):
        too_long = self.root / "too-long.rgbv"
        video = Video(2,2,1,24,241)
        too_long.write_bytes(video.header() + bytes(video.frame_bytes * video.count))
        asset = self.project.import_rgbv(too_long)
        with self.assertRaisesRegex(StudioError, "input-work limit"):
            build_proxy(self.project,asset,self.proxy)
        self.assertFalse(self.proxy.exists())
        with patch("studio_source_proxy.downsample",side_effect=StudioError("injected generation failure")):
            with self.assertRaisesRegex(StudioError,"injected generation failure"):
                build_proxy(self.project,self.identity,self.proxy)
        self.assertFalse(self.proxy.exists())
        self.assertEqual(list(self.root.glob(".source-proxy-*")),[])

    def test_mutation_after_open_fails_closed(self):
        p = self.project
        build_proxy(p,self.identity,self.proxy)
        with open_proxy(p,self.identity,self.proxy) as proxy:
            before = self.proxy.read_bytes()
            self.proxy.write_bytes(before[:-1]+bytes([before[-1]^255]))
            with self.assertRaisesRegex(StudioError,"changed or truncated"):
                proxy.frame(0)
        self.proxy.write_bytes(before)
        with open_proxy(p,self.identity,self.proxy) as proxy:
            with p.asset_path(self.identity).open("r+b") as changed:
                changed.seek(-1,2)
                changed.write(b"!")
            with self.assertRaisesRegex(StudioError,"stale"):
                proxy.frame(0)
        with self.assertRaisesRegex(StudioError,"hash mismatch"):
            with open_proxy(p,self.identity,self.proxy):
                self.fail("mutated canonical asset must not open")

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"), "native VVF executable not configured")
    def test_native_vvf_cache_one_proxy_per_canonical_frame(self):
        cli = os.environ["VVF_STUDIO_TEST_VVF"]
        coded = self.root/"canonical.vvf"
        subprocess.run([cli,"encode",str(self.original),"-o",str(coded),"--tiled",
                        "--window-frames","3","--max-error","0"],check=True,capture_output=True,timeout=30)
        vvf_id = Codec(cli).import_vvf(self.project,coded)
        result = build_proxy(self.project,vvf_id,self.proxy)
        self.assertEqual(result["frames"],VIDEO.count)
        with open_proxy(self.project,vvf_id,self.proxy) as proxy:
            self.assertEqual([proxy.frame(i) for i in range(VIDEO.count)], [pixels(f) for f in self.frames])
        self.assertEqual(self.project.source_frame(vvf_id,4),(VIDEO,self.frames[4]))

    def test_cli_writes_local_labelled_page(self):
        stage = lambda *args: subprocess.run([sys.executable,str(SCRIPT),str(self.project.root),self.identity,*args],
                                             check=True,capture_output=True,text=True,timeout=15)
        stage("build",str(self.proxy))
        target = self.root/"audition.html"
        stage("audition",str(self.proxy),str(target),"--start","1","--end","5")
        page = target.read_text()
        self.assertIn('LOW-RES SOURCE PROXY',page)
        self.assertIn('not export',page)



if __name__ == "__main__":
    unittest.main()
