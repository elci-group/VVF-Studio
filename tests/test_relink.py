import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from studio import Codec, Project, StudioError, Video
from studio_relink import relink


class RelinkTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.project=Project(self.root/"edit",create=True)
        self.addCleanup(self.project.close)
        self.source=self.root/"source.rgbv"
        self.header=Video(2,1,1,24,2).header()
        self.source.write_bytes(self.header+b"abcdefuvwxyz")
        self.pcm=self.root/"source.pcm"
        self.pcm.write_bytes(bytes(16000))
        self.asset=self.project.import_rgbv(self.source,pcm_path=self.pcm)
        self.project.command({"op":"append","asset":self.asset,"in":0,"out":2},0,"cut")
        self.picture=self.project.asset_path(self.asset)
        self.audio=self.project.assets/(self.asset+".pcm")

    def test_picture_relink_rejects_substitute_even_with_same_shape(self):
        self.picture.unlink()
        substitute=self.root/"different.rgbv"
        substitute.write_bytes(self.header+b"abcdefghijXX")
        with self.assertRaisesRegex(StudioError,"candidate bytes"):
            relink(self.project,self.asset,substitute,"picture",apply=True)
        self.assertFalse(self.picture.exists())
        self.assertFalse(relink(self.project,self.asset,self.source,"picture")["restored"])
        self.assertFalse(self.picture.exists())
        receipt=relink(self.project,self.asset,self.source,"picture",apply=True)
        self.assertEqual(receipt["revision_before"],receipt["revision_after"])
        self.assertEqual(self.project.frame(1)[1],b"uvwxyz")
        with self.assertRaisesRegex(StudioError,"already exists"):
            relink(self.project,self.asset,self.source,"picture",apply=True)

    def test_audio_relink_checks_canonical_identity(self):
        self.audio.unlink()
        different=self.root/"different.pcm"
        different.write_bytes(b"X"+bytes(15999))
        with self.assertRaisesRegex(StudioError,"candidate bytes"):
            relink(self.project,self.asset,different,"audio",apply=True)
        self.assertFalse(self.audio.exists())
        self.assertTrue(relink(self.project,self.asset,self.pcm,"audio",apply=True)["restored"])
        self.assertEqual(self.audio.read_bytes(),self.pcm.read_bytes())

    def test_sync_failure_leaves_missing_source_and_original_bytes_untouched(self):
        self.picture.unlink()
        with patch("studio_relink.sync_dir",side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                relink(self.project,self.asset,self.source,"picture",apply=True)
        self.assertFalse(self.picture.exists())
        self.assertEqual(self.source.read_bytes(),self.header+b"abcdefuvwxyz")

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"), "native VVF executable not configured")
    def test_relink_original_vvf_supports_native_frame_access(self):
        codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        media = self.root / "source.vvf"
        codec.run("encode", self.source, "-o", media, "--max-error", 0, "--tiled",
                  "--tile-edge", 8, "--window-frames", 2, "--workers", 1)
        self.project.vvf = codec.executable
        identity = codec.import_vvf(self.project, media)
        path = self.project.asset_path(identity)
        path.unlink()
        self.assertTrue(relink(self.project, identity, media, "picture", apply=True)["restored"])
        contract = self.project.asset(identity).__dict__
        self.assertEqual(contract["count"], 2)
        self.assertEqual(self.project.source_frame(identity, 1)[1], b"uvwxyz")

    def test_symlink_candidate_is_refused(self):
        self.picture.unlink()
        link=self.root/"symlink.rgbv"
        link.symlink_to(self.source)
        with self.assertRaises(OSError):
            relink(self.project,self.asset,link,"picture",apply=True)
        self.assertFalse(self.picture.exists())


if __name__=="__main__":
    unittest.main()
