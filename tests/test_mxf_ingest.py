from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from studio import HEADER, MAX_ASSET, Project, StudioError, Video, require
from studio_audio import audio_path
from studio_media import ingest


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required")
class MxfIngestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = Project(self.root/"edit",create=True)
        self.addCleanup(self.project.close)

    def media(self, extra_audio=False):
        target = self.root/("multiple.mxf" if extra_audio else "source.mxf")
        inputs=["-f","lavfi","-i","testsrc2=size=128x96:rate=25",
                "-f","lavfi","-i","sine=frequency=523:sample_rate=48000"]
        maps=["-map","0:v:0","-map","1:a:0"]
        if extra_audio:
            inputs += ["-f","lavfi","-i","sine=frequency=997:sample_rate=48000"]
            maps += ["-map","2:a:0"]
        subprocess.run(["ffmpeg","-v","error","-nostdin",*inputs,*maps,"-t","0.24",
                        "-c:v","mpeg2video","-pix_fmt","yuv422p","-threads:v","1",
                        "-c:a","pcm_s16le","-ac","2","-f","mxf",str(target)],check=True,timeout=20)
        return target

    def ingest(self, source, discard=False):
        return ingest(self.project,source,"25",discard,Video,require,MAX_ASSET,HEADER.size)

    def test_real_mxf_ingest_preserves_normalized_rgb_and_pcm(self):
        source=self.media()
        fingerprint=sha256(source.read_bytes()).hexdigest()
        result=self.ingest(source)
        self.assertEqual(result["frames"],6)
        self.assertTrue(result["audio_retained"])
        copied=self.project.asset_path(result["asset"])
        picture=subprocess.check_output(["ffmpeg","-v","error","-i",str(source),"-map","0:v:0",
                                         "-an","-threads:v","1","-pix_fmt","rgb24","-f","rawvideo","pipe:1"],timeout=20)
        source_sound=subprocess.check_output(["ffmpeg","-v","error","-i",str(source),"-map","0:a:0",
                                               "-c:a","pcm_s16le","-f","s16le","pipe:1"],timeout=20)
        self.assertEqual(copied.read_bytes()[HEADER.size:],picture)
        self.assertEqual(audio_path(self.project,result["asset"]).read_bytes(),source_sound)
        self.assertEqual(sha256(source.read_bytes()).hexdigest(),fingerprint)

    def test_multistream_sound_requires_explicit_discard(self):
        source=self.media(extra_audio=True)
        with self.assertRaisesRegex(ValueError,"exactly one video and one audio"):
            self.ingest(source)
        self.assertEqual(self.project.list_assets(),[])
        kept=self.ingest(source,discard=True)
        self.assertFalse(kept["audio_retained"])
        self.assertIsNone(audio_path(self.project,kept["asset"]))

    def test_invalid_mxf_does_not_publish_catalog_entry(self):
        source=self.root/"invalid.mxf"; source.write_bytes(b"not an MXF")
        with self.assertRaisesRegex(StudioError,"media probe failed"):
            self.ingest(source)
        self.assertEqual(self.project.list_assets(),[])


if __name__=="__main__":
    unittest.main()
