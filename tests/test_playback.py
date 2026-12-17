from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess
import unittest
from unittest.mock import patch

from studio import Codec, Project, StudioError, Video
from studio_playback import TimelinePlayback, overlap_groups, stream_vvf_range


class PlaybackTests(unittest.TestCase):
    def test_revision_composite_gaps_and_mutation(self):
        with TemporaryDirectory() as d:
            path = Path(d)
            p = Project(path/"edit", create=True)
            try:
                a = path/"a.rgbv"
                a.write_bytes(Video(2,2,1,24,6).header()+bytes(range(72)))
                src=p.import_rgbv(a)
                p.command({"op":"append","asset":src,"in":1,"out":4},0,"base")
                p.command({"op":"place","asset":src,"in":0,"out":2,"track":1,"at":2},1,"overlay")
                p.command({"op":"place","asset":src,"in":3,"out":4,"track":1,"at":5},2,"gap")
                snapshot = TimelinePlayback(p)
                expected = [p.frame(i)[1] for i in range(6)]
                self.assertEqual(expected[4],bytes(12))
                p.command({"op":"undo"},3,"later-revision")
                self.assertEqual(snapshot.revision,3)
                self.assertEqual([f for _,g in snapshot.batches(1,6,2) for f in g],expected[1:])
                with p.asset_path(src).open("r+b") as changed:
                    changed.seek(25)
                    changed.write(b"!")
                with self.assertRaisesRegex(StudioError,"source changed"):
                    list(snapshot.batches())
            finally:
                p.close()


    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"), "native VVF executable not configured")
    def test_native_window_independent_of_host_batch(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            cli = os.environ["VVF_STUDIO_TEST_VVF"]
            original = root / "source.rgbv"
            coded = root / "source.vvf"
            frames = [bytes((i, i+1, 200)) * 16 for i in range(10)]
            original.write_bytes(Video(4,4,1,24,len(frames)).header() + b"".join(frames))
            subprocess.run([cli, "encode", str(original), "-o", str(coded),
                            "--tiled", "--window-frames", "5", "--max-error", "0"],
                           check=True, capture_output=True, timeout=30)
            p = Project(root / "edit", create=True)
            try:
                asset = Codec(cli).import_vvf(p, coded)
                p.command({"op":"append","asset":asset,"in":1,"out":7},0,"base")
                p.command({"op":"place","asset":asset,"in":7,"out":10,"track":1,"at":3},1,"overlay")
                snapshot = TimelinePlayback(p)
                expected = frames[1:4] + frames[7:10]
                for batch in (1, 2, 4):
                    for native_window in (None, 1, 8):
                        result = list(snapshot.batches(1, 6, batch, native_window=native_window))
                        self.assertTrue(all(len(group) <= batch for _, group in result))
                        self.assertEqual([frame for _, group in result for frame in group], expected[1:])
                for invalid in (0, 9, True):
                    with self.assertRaisesRegex(StudioError, "continuous native"):
                        list(snapshot.batches(native_window=invalid))
                for workers in (1, 4):
                    result = snapshot.batches(1, 6, 2, native_window=8, native_workers=workers)
                    self.assertEqual([frame for _, group in result for frame in group], expected[1:])
                for invalid in (0, 5, True):
                    with self.assertRaisesRegex(StudioError, "invalid worker count"):
                        list(snapshot.batches(native_workers=invalid))
                with self.assertRaisesRegex(StudioError, "continuous native"):
                    list(snapshot.batches(stream=False, native_window=8))
            finally:
                p.close()


    def test_overlap_group_bounds_source_gaps_and_other_assets(self):
        rows=[(0,2,"A",0),(2,4,"A",1),(4,6,"A",2),(6,8,"A",6),
              (8,10,"A",5),(10,12,"B",4),(12,14,None,0),(14,16,"A",4)]
        grouped=list(overlap_groups(iter(rows),4,lambda a:a in ("A","B")))
        self.assertEqual([(len(data),lo,hi) for data,lo,hi in grouped],[(3,0,4),(2,5,8),(1,4,6),(1,0,2),(1,4,6)])
        self.assertEqual([row for data,_,_ in grouped for row in data],rows)
        repeats=[(i,i+1,"A",0) for i in range(13)]
        self.assertEqual([len(g) for g,_,_ in overlap_groups(repeats,4,lambda _:True)],[4,4,4,1])
        self.assertEqual([len(g) for g,_,_ in overlap_groups(rows,0,lambda _:True)],[1]*len(rows))
        self.assertEqual([len(g) for g,_,_ in overlap_groups(rows,4,lambda _:False)],[1]*len(rows))

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"), "native VVF executable not configured")
    def test_real_native_overlaps_preserve_clips_source_checks_and_default(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            cli=os.environ["VVF_STUDIO_TEST_VVF"]
            original,coded=root/"source.rgbv",root/"source.vvf"
            frames=[bytes((i,2*i,200))*16 for i in range(10)]
            original.write_bytes(Video(4,4,1,24,len(frames)).header()+b"".join(frames))
            subprocess.run([cli,"encode",str(original),"-o",str(coded),"--tiled",
                            "--window-frames","10","--max-error","0"],check=True,capture_output=True,timeout=30)
            p=Project(root/"edit",create=True)
            try:
                asset=Codec(cli).import_vvf(p,coded)
                spans=((0,2),(1,3),(2,4),(7,9),(6,8))
                for revision,(start,end) in enumerate(spans):
                    p.command({"op":"append","asset":asset,"in":start,"out":end},revision,f"clip-{revision}")
                snapshot=TimelinePlayback(p)
                expected=[frames[i] for start,end in spans for i in range(start,end)]
                for enabled,predicted in ((False,[(0,2),(1,3),(2,4),(7,9),(6,8)]),(True,[(0,4),(6,9)])):
                    with patch("studio_playback.stream_vvf_range",wraps=stream_vvf_range) as reader:
                        actual=list(snapshot.batches(reuse_overlaps=enabled))
                    self.assertEqual([(c.args[3],c.args[4]) for c in reader.call_args_list],predicted)
                    self.assertEqual([f for _,group in actual for f in group],expected)
                for batch in (1,2,4):
                    runs=list(snapshot.batches(1,9,batch,reuse_overlaps=True))
                    self.assertTrue(all(len(group)<=batch for _,group in runs))
                    self.assertEqual([f for _,group in runs for f in group],expected[1:9])
                for options in ({"reuse_overlaps":1},{"reuse_overlaps":True,"stream":False}):
                    with self.assertRaisesRegex(StudioError,"overlap reuse"):
                        list(snapshot.batches(**options))
                pending=snapshot.batches(reuse_overlaps=True)
                first,group=next(pending)
                self.assertEqual((first,group),(0,tuple(expected[:2])))
                with p.asset_path(asset).open("r+b") as mutable:
                    mutable.seek(-1,os.SEEK_END);mutable.write(b"!")
                with self.assertRaisesRegex(StudioError,"source changed"):
                    next(pending)
            finally:
                p.close()


if __name__ == "__main__":
    unittest.main()
