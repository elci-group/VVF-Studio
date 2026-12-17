"""Verify slide timing, neighbor compensation and an independent audiovisual oracle."""
import os
import struct
import unittest
import wave

from studio import Codec, StudioError, Video
from studio_audio import render_audio
import test_roll_trim as prior


class SlideTrimTest(unittest.TestCase):
    setUp = prior.RollTrimTest.setUp
    media = prior.RollTrimTest.media
    command = prior.RollTrimTest.command

    def fixture(self, a, b, c):
        self.command("append",asset=a,**{"in":1,"out":5})
        self.command("append",asset=b,**{"in":3,"out":7})
        self.command("append",asset=c,**{"in":4,"out":8})
        self.command("place",asset=c,track=1,at=5,**{"in":10,"out":11})
        return self.project.state()

    def test_exact_audio_middle_source_and_total_length_with_history(self):
        a,_,pa,da = self.media("a",30,audio=True)
        b,_,pb,db = self.media("b",90,audio=True)
        c,_,pc,dc = self.media("c",150,audio=True)
        before = self.fixture(a,b,c)
        self.command("slide",clip=1,delta=2)
        after = self.project.state()
        self.assertEqual(after["graph"]["clips"],[
            {"asset":a,"in":1,"out":7},
            {"asset":b,"in":3,"out":7},
            {"asset":c,"in":6,"out":8},
        ])
        self.assertEqual(before["graph"]["layers"],after["graph"]["layers"])
        target = self.root / "slid.wav"
        audio = render_audio(self.project,after["graph"],target)
        self.assertEqual(audio["samples"],24_000)
        with wave.open(str(target),"rb") as wav:
            samples = wav.readframes(wav.getnframes())
        reference = [*range(31,37),*range(93,97),156,157]
        self.assertEqual(samples,b"".join(struct.pack("<hh",v,v)*2000 for v in reference))
        self.command("undo")
        self.assertEqual(self.project.state()["graph"],before["graph"])
        self.command("redo")
        self.assertEqual(self.project.state()["graph"],after["graph"])
        for path,data in [(pa,da),(pb,db),(pc,dc)]: self.assertEqual(path.read_bytes(),data)

    def test_invalid_moves_are_atomic_at_source_and_duration_bounds(self):
        a,*_ = self.media("a",30)
        b,*_ = self.media("b",90)
        c,*_ = self.media("c",150)
        before = self.fixture(a,b,c)
        for clip,delta in [(True,1),(-1,1),(0,1),(2,1),(3,1),(1,True),(1,0),(1,1.5),
                            (1,1<<32),(1,-4),(1,4)]:
            with self.subTest(clip=clip,delta=delta):
                with self.assertRaises(StudioError):
                    self.command("slide",clip=clip,delta=delta)
                self.assertEqual(self.project.state(),before)
        req = {"op":"slide","clip":1,"delta":3}
        got = self.project.command(req,before["revision"],"retry")
        self.assertEqual(self.project.state()["graph"]["clips"][2],{"asset":c,"in":7,"out":8})
        self.assertEqual(self.project.command(req,before["revision"],"retry"),
                         {"revision":got["revision"],"replayed":True})
        self.command("slide",clip=1,delta=-6)
        self.assertEqual(self.project.state()["graph"]["clips"],[
            {"asset":a,"in":1,"out":2},
            {"asset":b,"in":3,"out":7},
            {"asset":c,"in":1,"out":8},
        ])

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"),"Native tiled VVF CLI required")
    def test_native_picture_matches_all_three_sources_and_fixed_overlay(self):
        codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        a,af,pa,da = self.media("a",30,codec=codec)
        b,bf,pb,db = self.media("b",90,codec=codec)
        c,cf,pc,dc = self.media("c",150,codec=codec)
        self.fixture(a,b,c)
        self.command("slide",clip=1,delta=2)
        expected = [*af[1:7],*bf[3:7],*cf[6:8]]
        expected[5] = cf[10]
        path = self.root / "slid.rgbv"
        self.project.render_rgbv(path)
        self.assertEqual(path.read_bytes(),Video(4,2,1,24,12).header()+b"".join(expected))
        for source,data in [(pa,da),(pb,db),(pc,dc)]: self.assertEqual(source.read_bytes(),data)


if __name__ == "__main__":
    unittest.main()
