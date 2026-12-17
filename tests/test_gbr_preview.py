import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from studio import Project, Video
from studio_playback import TimelinePlayback
from studio_gbr_preview import prepare_preview, preview_batches, try_preview_frame

def make_project(root, frames, vvf=None, width=8, height=4, codec=False):
    video=Video(width,height,1,24,len(frames))
    project=Project(root/"work",create=True,vvf=vvf)
    source=root/"input.rgbv"
    source.write_bytes(video.header()+b"".join(frames))
    if codec:
        from studio import Codec
        native=Codec(vvf); coded=root/"input.vvf"
        native.run("encode",source,"-o",coded,"--tiled","--memory-profile","consumer")
        asset=native.import_vvf(project,coded)
    else:
        asset=project.import_rgbv(source)
    project.command({"op":"append","asset":asset,"in":0,"out":len(frames)},0,"append")
    return project,asset

class Trial(unittest.TestCase):
    def test_opt_in_current_edit_exact_and_native_fallback_for_new_revision(self):
        with tempfile.TemporaryDirectory() as d:
            row=bytes(range(24))*4
            project,asset=make_project(Path(d),[b'\x01\x02\x03'*32,row,row])
            try:
                project.command({"op":"trim","clip":0,"in":1,"out":3},1,"kept")
                original=project.state()
                playback=TimelinePlayback(project)
                self.assertFalse(prepare_preview(playback,0,2)[1].admitted)
                proof,report=prepare_preview(playback,0,2,gbr_opt_in=True)
                self.assertTrue(report.admitted)
                self.assertEqual(report.compared_bytes,192)
                self.assertEqual(report.retained_seed_bytes,24)
                with patch.object(playback,"batches",side_effect=AssertionError("native decode mistakenly used")):
                    selected,frames=preview_batches(playback,0,2,prepared=proof,gbr_opt_in=True)
                    self.assertTrue(selected)
                    self.assertEqual(list(frames),[(0,(row,row))])
                self.assertEqual(project.state(),original)
                reopened=Project(project.root)
                try:
                    self.assertEqual(try_preview_frame(reopened,proof,0)[1],row)
                    self.assertIsNone(try_preview_frame(reopened,proof,2))
                    self.assertIsNone(try_preview_frame(reopened,proof,True))
                finally: reopened.close()
                self.assertFalse(preview_batches(playback,0,2,prepared=proof)[0])
                project.command({"op":"undo"},2,"undo")
                self.assertIsNone(try_preview_frame(project,proof,0))
                selected, frames=preview_batches(TimelinePlayback(project),0,2,prepared=proof,gbr_opt_in=True)
                self.assertFalse(selected)
                self.assertEqual(list(frames),[(0,(b'\x01\x02\x03'*32,row))])
            finally: project.close()

    def test_unverified_recipe_refused_and_no_proof_on_source_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            solid=b'\x01\x02\x03'*32
            data=bytes(range(96))
            project,asset=make_project(Path(d),[solid,data])
            try:
                playback=TimelinePlayback(project)
                proof,report=prepare_preview(playback,0,2,gbr_opt_in=True)
                self.assertIsNone(proof)
                self.assertFalse(report.admitted)
                self.assertEqual(report.compared_bytes,192)
                self.assertEqual(list(preview_batches(playback,0,2,gbr_opt_in=True)[1]),[(0,(solid,data))])
                proof,_=prepare_preview(playback,0,1,gbr_opt_in=True)
                self.assertIsNotNone(proof)
                p=project.asset_path(asset)
                p.write_bytes(p.read_bytes()[:-1]+b"\x00")
                self.assertFalse(preview_batches(playback,0,1,prepared=proof,gbr_opt_in=True)[0])
                self.assertIsNone(try_preview_frame(project,proof,0))
            finally: project.close()

if __name__=="__main__":
    unittest.main()
