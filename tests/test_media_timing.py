from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from studio import HEADER, MAX_ASSET, Project, StudioError, Video, require
from studio_media import display_policy, ingest


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required")
class MediaTimingTests(unittest.TestCase):
    def setUp(self):
        session=tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.root=Path(session.name)
        self.project=Project(self.root/"edit",create=True)
        self.addCleanup(self.project.close)

    def convert(self,*args):
        subprocess.run(["ffmpeg","-v","error","-nostdin",*map(str,args)],
                       cwd=self.root,check=True,timeout=20)

    def ppm(self,name,w,h,pixels):
        (self.root/name).write_bytes(f"P6\n{w} {h}\n255\n".encode()+pixels)

    def ingest(self,name,fps="25"):
        return ingest(self.project,self.root/name,fps,False,Video,require,MAX_ASSET,HEADER.size)

    def test_quarter_turn_exact_orientation_and_size(self):
        pixels=[bytes((30*i,20+i,180-i)) for i in range(8)]
        self.ppm("shape.ppm",4,2,b"".join(pixels))
        self.convert("-framerate",25,"-i","shape.ppm","-c:v","png","-threads:v",1,
                     "-pix_fmt","rgb24","base.mov")
        self.convert("-display_rotation:v:0",90,"-i","base.mov","-map",0,"-c","copy","portrait.mov")
        result=self.ingest("portrait.mov")
        self.assertEqual(result["display_rotation_ccw"],90)
        self.assertEqual(self.project.asset(result["asset"]).format(),(2,4,1,25))
        reference=b"".join(pixels[row*4+col] for col in range(3,-1,-1) for row in (0,1))
        self.assertEqual(self.project.asset_path(result["asset"]).read_bytes()[HEADER.size:],reference)

    def test_vfr_cadence_uses_presentation_time(self):
        colors=[bytes(c) for c in ((240,30,10),(20,230,30),(10,20,245),(205,205,205))]
        for i,color in enumerate(colors):
            self.ppm(f"frame-{i}.ppm",4,4,color*16)
        (self.root/"concat.txt").write_text(
            "ffconcat version 1.0\nfile frame-0.ppm\nduration 0.08\nfile frame-1.ppm\n"
            "duration 0.12\nfile frame-2.ppm\nduration 0.04\nfile frame-3.ppm\n"
        )
        self.convert("-f","concat","-safe",1,"-i","concat.txt","-fps_mode","vfr",
                     "-c:v","png","-threads:v",1,"-pix_fmt","rgb24","variable.mov")
        result=self.ingest("variable.mov")
        self.assertEqual(result["frames"],7)
        reference=b"".join(colors[i]*16 for i in (0,0,1,1,1,2,3))
        self.assertEqual(self.project.asset_path(result["asset"]).read_bytes()[HEADER.size:],reference)

    def test_refuses_unrepresented_pixel_aspect_interlace_and_mirror(self):
        for stream,message in [
            ({"sample_aspect_ratio":"4:3"},"non-square"),
            ({"field_order":"tt"},"interlaced"),
            ({"side_data_list":[{"rotation":0,"displaymatrix":
                "00000000: -65536 0 0\n00000001: 0 65536 0\n00000002: 0 0 1073741824"}]},"flipped"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(StudioError,message):
                display_policy(stream,require)
        self.assertEqual(self.project.list_assets(),[])


if __name__=="__main__":
    unittest.main()
