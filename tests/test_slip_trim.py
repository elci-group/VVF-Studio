"""Verify clip slip against original native VVF pixels and linked PCM."""
import os
import struct
import unittest
import wave

from studio import Codec, StudioError, Video
from studio_audio import render_audio
import test_roll_trim as prior


class SlipTrimTest(unittest.TestCase):
    # Reuse the two-source independent roll fixture builders, not the roll tests.
    setUp = prior.RollTrimTest.setUp
    media = prior.RollTrimTest.media
    command = prior.RollTrimTest.command
    fixture = prior.RollTrimTest.fixture

    def test_exact_pcm_and_fixed_slot_with_undo_redo(self):
        a, _, ap, ad = self.media("a",30,audio=True)
        b, _, bp, bd = self.media("b",150,audio=True)
        before = self.fixture(a,b)
        self.command("slip",clip=1,delta=-2)
        after = self.project.state()
        self.assertEqual(after["graph"]["clips"], [
            {"asset":a,"in":2,"out":6},{"asset":b,"in":1,"out":7}])
        self.assertEqual(after["graph"]["layers"],before["graph"]["layers"])
        target = self.root / "slipped.wav"
        audio = render_audio(self.project,after["graph"],target)
        self.assertEqual(audio["samples"],20_000)
        with wave.open(str(target),"rb") as wav:
            samples = wav.readframes(wav.getnframes())
        reference = [*range(32,36),*range(151,157)]
        self.assertEqual(samples,b"".join(struct.pack("<hh",v,v)*2000 for v in reference))
        self.command("undo")
        self.assertEqual(self.project.state()["graph"],before["graph"])
        self.command("redo")
        self.assertEqual(self.project.state()["graph"],after["graph"])
        self.assertEqual(ap.read_bytes(),ad)
        self.assertEqual(bp.read_bytes(),bd)

    def test_invalid_moves_rollback_and_source_bounds_exact(self):
        a,*_ = self.media("a",30)
        b,*_ = self.media("b",150)
        before = self.fixture(a,b)
        for clip,delta in [(True,1),(-1,1),(2,1),(1,True),(1,0),(1,1.5),
                            (1,1<<32),(1,-4),(1,4)]:
            with self.subTest(clip=clip,delta=delta):
                with self.assertRaises(StudioError):
                    self.command("slip",clip=clip,delta=delta)
                self.assertEqual(self.project.state(),before)
        req = {"op":"slip","clip":1,"delta":-3}
        got = self.project.command(req,before["revision"],"retry")
        self.assertEqual(self.project.state()["graph"]["clips"][1],{"asset":b,"in":0,"out":6})
        self.assertEqual(self.project.command(req,before["revision"],"retry"),
                         {"revision":got["revision"],"replayed":True})
        self.command("slip",clip=1,delta=6)
        self.assertEqual(self.project.state()["graph"]["clips"][1],{"asset":b,"in":6,"out":12})

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"),"Native tiled VVF CLI required")
    def test_native_picture_matches_slipped_source_and_fixed_layer(self):
        codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        a,af,ap,ad = self.media("a",30,codec=codec)
        b,bf,bp,bd = self.media("b",150,codec=codec)
        self.fixture(a,b)
        self.command("slip",clip=1,delta=-2)
        expected = [*af[2:6],*bf[1:7]]
        expected[4] = bf[10]  # Opaque overlay remains at frame 4.
        path = self.root / "slipped.rgbv"
        self.project.render_rgbv(path)
        self.assertEqual(path.read_bytes(),Video(4,2,1,24,10).header()+b"".join(expected))
        self.assertEqual(ap.read_bytes(),ad)
        self.assertEqual(bp.read_bytes(),bd)


if __name__ == "__main__":
    unittest.main()
