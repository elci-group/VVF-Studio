"""Verify non-ripple upper track overwrite against exact roles and samples."""
import copy
import json
import os
import struct
import unittest
import wave

from studio import Codec, StudioError, Video
from studio_audio import render_audio
import test_roll_trim as prior


class TrackPatchTest(unittest.TestCase):
    setUp = prior.RollTrimTest.setUp
    media = prior.RollTrimTest.media
    command = prior.RollTrimTest.command

    def place(self, asset, track, at, start, stop):
        self.command("place",asset=asset,track=track,at=at,**{"in":start,"out":stop})

    def cut(self, asset, track, at, start, stop):
        return self.command("overwrite-layer-range",asset=asset,track=track,at=at,**{"in":start,"out":stop})

    def fixture(self, a, b, d):
        self.command("append",asset=a,**{"in":0,"out":12})
        self.place(b,1,1,0,4)
        self.place(b,1,5,4,5)
        self.place(b,1,6,5,9)
        self.place(b,1,0,10,11)
        self.place(b,1,10,11,12)
        self.place(d,2,6,2,3)
        return self.project.state()

    def test_exact_pcm_and_patch_graph_with_undo_redo(self):
        a,_,path,data = self.media("base",30,audio=True)
        b,*_ = self.media("old",90,audio=True)
        c,*_ = self.media("patch",140,audio=True)
        d,*_ = self.media("upper",190,audio=True)
        before = self.fixture(a,b,d)
        self.cut(c,1,4,2,6)
        after = self.project.state()
        self.assertEqual(after["graph"]["clips"],before["graph"]["clips"])
        self.assertEqual(after["graph"]["layers"],[
            {"asset":b,"track":1,"at":1,"in":0,"out":3},  # Left tail trimmed
            {"asset":b,"track":1,"at":8,"in":7,"out":9},  # Right head trimmed
            {"asset":b,"track":1,"at":0,"in":10,"out":11},
            {"asset":b,"track":1,"at":10,"in":11,"out":12},
            {"asset":d,"track":2,"at":6,"in":2,"out":3},  # Higher track untouched
            {"asset":c,"track":1,"at":4,"in":2,"out":6},
        ])
        for name,state in [("before",before),("after",after)]:
            target = self.root / (name+".wav")
            audio = render_audio(self.project,state["graph"],target)
            self.assertEqual(audio["samples"],24_000)
            with wave.open(str(target),"rb") as wav:
                samples = wav.readframes(wav.getnframes())
            self.assertEqual(samples,b"".join(struct.pack("<hh",v,v)*2000 for v in range(30,42)))
        self.command("undo")
        self.assertEqual(self.project.state()["graph"],before["graph"])
        self.command("redo")
        self.assertEqual(self.project.state()["graph"],after["graph"])
        self.assertEqual(path.read_bytes(),data)

    def test_split_preserves_both_edges_and_all_other_tracks(self):
        a,*_ = self.media("base",30)
        b,*_ = self.media("old",90)
        c,*_ = self.media("patch",140)
        self.command("append",asset=a,**{"in":0,"out":12})
        self.place(b,1,1,1,11)
        self.place(b,2,2,0,3)
        before = self.project.state()
        self.cut(c,1,4,2,6)
        self.assertEqual(self.project.state()["graph"]["layers"],[
            {"asset":b,"track":1,"at":1,"in":1,"out":4},
            {"asset":b,"track":1,"at":8,"in":8,"out":11},
            before["graph"]["layers"][1],
            {"asset":c,"track":1,"at":4,"in":2,"out":6},
        ])

    def test_bad_target_selection_range_or_ambiguous_overlap_is_atomic(self):
        a,*_ = self.media("base",30)
        b,*_ = self.media("old",90)
        self.command("append",asset=a,**{"in":0,"out":12})
        self.place(b,1,2,0,5)
        before = self.project.state()
        with self.assertRaisesRegex(StudioError,"overlap within same track"):
            self.place(b,1,3,5,10)
        self.assertEqual(self.project.state(),before)
        for track,at,start,end in [(0,2,0,2),(32,2,0,2),(True,2,0,2),(2,11,0,2),
                                  (2,-1,0,2),(2,2,0,13),(2,2,2,2)]:
            with self.subTest(track=track,at=at,start=start,end=end):
                with self.assertRaises(StudioError):
                    self.cut(a,track,at,start,end)
                self.assertEqual(self.project.state(),before)
        # Defense in depth: a legacy invalid row observed by an already-open
        # project must not be silently rewritten as a verified overwrite.
        legacy = copy.deepcopy(before["graph"])
        legacy["layers"].append({"asset":b,"track":1,"at":3,"in":5,"out":10})
        def install_graph(graph):
            self.project.db.execute("UPDATE states SET graph=? WHERE pos=?",
                                    (json.dumps(graph),before["cursor"]))
        try:
            install_graph(legacy)
            with self.assertRaisesRegex(StudioError,"resolve overlapping clips"):
                self.cut(a,1,4,0,3)
            self.assertEqual(self.project.state()["graph"],legacy)
            self.assertEqual(self.project.state()["revision"],before["revision"])
        finally:
            install_graph(before["graph"])
        req = {"op":"overwrite-layer-range","asset":a,"track":2,"at":4,"in":0,"out":2}
        got = self.project.command(req,before["revision"],"retry")
        self.assertEqual(self.project.state()["graph"]["layers"][:-1],before["graph"]["layers"])
        self.assertEqual(self.project.command(req,before["revision"],"retry"),
                         {"revision":got["revision"],"replayed":True})

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"),"Native tiled VVF CLI required")
    def test_native_rgb_exact_outside_range_and_on_unaffected_higher_track(self):
        codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        a,af,pa,da = self.media("base",30,codec=codec)
        b,bf,pb,db = self.media("old",90,codec=codec)
        c,cf,pc,dc = self.media("patch",140,codec=codec)
        d,df,pd,dd = self.media("upper",190,codec=codec)
        self.fixture(a,b,d)
        original = self.root/"original.rgbv"
        self.project.render_rgbv(original)
        self.cut(c,1,4,2,6)
        changed = self.root/"patched.rgbv"
        self.project.render_rgbv(changed)
        expected = [bf[10],bf[0],bf[1],bf[2],cf[2],cf[3],df[2],cf[5],
                    bf[7],bf[8],bf[11],af[11]]
        header = Video(4,2,1,24,12).header()
        self.assertEqual(changed.read_bytes(),header+b"".join(expected))
        old = original.read_bytes()[len(header):]
        new = changed.read_bytes()[len(header):]
        self.assertEqual(old[:4*24],new[:4*24])
        self.assertEqual(old[8*24:],new[8*24:])
        for path,data in [(pa,da),(pb,db),(pc,dc),(pd,dd)]:
            self.assertEqual(path.read_bytes(),data)


if __name__ == "__main__":
    unittest.main()
