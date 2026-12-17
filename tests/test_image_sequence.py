from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import struct
import unittest
import zlib

from studio import HEADER, Project, StudioError
from studio_image_sequence import ingest_sequence


def png(path, pixels, width=2, height=2, alpha=False, extra=b""):
    def chunk(tag, data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
    header=struct.pack(">IIBBBBB",width,height,8,6 if alpha else 2,0,0,0)
    stride=width*(4 if alpha else 3)
    raw=b"".join(b"\0"+pixels[i*stride:(i+1)*stride] for i in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)
                     +extra+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b""))


@unittest.skipUnless(shutil.which("ffmpeg"),"FFmpeg required")
class ImageSequenceTests(unittest.TestCase):
    def setUp(self):
        session=TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.root=Path(session.name)
        self.project=Project(self.root/"edit",create=True)
        self.addCleanup(self.project.close)
        self.frames=[]
        for i in range(3):
            pixels=bytes(range(12*i,12*(i+1)))
            self.frames.append(pixels)
            png(self.root/f"camera-{9+i:03d}.png",pixels)

    def ingest(self):
        return ingest_sequence(self.project,self.root,"camera-",9,3,3,"24000/1001")

    def test_exact_rgb_order_and_timing_source_unchanged(self):
        files=sorted(self.root.glob("*.png")); original=[p.read_bytes() for p in files]
        result=self.ingest()
        self.assertEqual(self.project.asset(result["asset"]).format(),(2,2,1001,24000))
        self.assertEqual(self.project.asset_path(result["asset"]).read_bytes()[HEADER.size:],b"".join(self.frames))
        self.assertEqual([p.read_bytes() for p in files],original)

    def test_missing_and_mixed_dimensions_refuse_without_import(self):
        frame=self.root/"camera-010.png"
        frame.unlink()
        with self.assertRaises(FileNotFoundError):
            self.ingest()
        png(frame,bytes(6),width=1)
        with self.assertRaisesRegex(StudioError,"share dimensions"):
            self.ingest()
        self.assertEqual(self.project.list_assets(),[])

    def test_alpha_corrupt_and_symlink_are_refused(self):
        frame=self.root/"camera-010.png"
        png(frame,bytes(16),alpha=True)
        with self.assertRaisesRegex(StudioError,"opaque"):
            self.ingest()
        png(frame,bytes(12))
        data=bytearray(frame.read_bytes())
        data[21]^=1
        frame.write_bytes(data)
        with self.assertRaisesRegex(StudioError,"CRC"):
            self.ingest()
        frame.unlink()
        frame.symlink_to(self.root/"camera-009.png")
        with self.assertRaises(OSError):
            self.ingest()
        self.assertEqual(self.project.list_assets(),[])


if __name__=="__main__":
    unittest.main()
