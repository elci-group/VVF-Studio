"""Frame-accurate V1 roll with independent picture/PCM references."""
import os
from pathlib import Path
import struct
import tempfile
import unittest
import wave

from studio import Codec, Project, StudioError, Video
from studio_audio import render_audio


class RollTrimTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.project = Project(self.root / "project", create=True)
        self.addCleanup(self.project.close)

    def media(self, name, value, *, audio=False, codec=None):
        path = self.root / (name + ".rgbv")
        frames = [bytes((value+i, value+12+i, value+24+i)) * 8 for i in range(12)]
        data = Video(4, 2, 1, 24, 12).header() + b"".join(frames)
        path.write_bytes(data)
        pcm = None
        if audio:
            pcm = self.root / (name + ".pcm")
            pcm.write_bytes(b"".join(struct.pack("<hh", value + i, value + i) * 2000 for i in range(12)))
        if codec:
            compressed = path.with_suffix(".vvf")
            codec.run("encode", path, "-o", compressed, "--max-error", 0, "--tiled", "--memory-profile", "consumer")
            return codec.import_vvf(self.project, compressed), frames, compressed, compressed.read_bytes()
        return self.project.import_rgbv(path, pcm_path=pcm), frames, path, data

    def command(self, op, **fields):
        revision = self.project.state()["revision"]
        return self.project.command({"op": op, **fields}, revision, "edit-" + str(revision))

    def fixture(self, left, right, overlay=True):
        self.command("append", asset=left, **{"in": 2, "out": 6})
        self.command("append", asset=right, **{"in": 3, "out": 9})
        if overlay:
            self.command("place", asset=right, track=1, at=4, **{"in": 10, "out": 11})
        return self.project.state()

    def test_roll_audio_exact_length_history_and_layers(self):
        a, _, ap, ad = self.media("a", 30, audio=True)
        b, _, bp, bd = self.media("b", 150, audio=True)
        before = self.fixture(a,b)
        self.command("roll", right=1, delta=2)
        after = self.project.state()
        self.assertEqual(after["graph"]["clips"], [
            {"asset": a, "in": 2, "out": 8}, {"asset": b, "in": 5, "out": 9}])
        self.assertEqual(after["graph"]["layers"], before["graph"]["layers"])
        target = self.root / "rolled.wav"
        audio = render_audio(self.project,after["graph"],target)
        self.assertEqual(audio["samples"], 20_000)
        with wave.open(str(target), "rb") as wav:
            samples = wav.readframes(wav.getnframes())
        reference = [*range(32,38), *range(155,159)]
        self.assertEqual(samples,b"".join(struct.pack("<hh", v, v)*2000 for v in reference))
        self.command("undo")
        self.assertEqual(self.project.state()["graph"], before["graph"])
        self.command("redo")
        self.assertEqual(self.project.state()["graph"], after["graph"])
        self.command("roll", right=1, delta=-2)
        self.assertEqual(self.project.state()["graph"], before["graph"])
        self.assertEqual(ap.read_bytes(),ad)
        self.assertEqual(bp.read_bytes(),bd)

    def test_invalid_moves_are_atomic_and_successful_retry_idempotent(self):
        a, *_ = self.media("a", 30)
        b, *_ = self.media("b", 150)
        before = self.fixture(a,b,overlay=False)
        for right,delta in [(0,1),(2,1),(True,1),(1,True),(1,0),(1,1.5),
                            (1,1<<32),(1,-4),(1,6)]:
            with self.subTest(right=right,delta=delta):
                with self.assertRaises(StudioError):
                    self.command("roll",right=right,delta=delta)
                self.assertEqual(self.project.state(),before)
        req = {"op":"roll","right":1,"delta":-3}
        got = self.project.command(req,before["revision"],"retry")
        self.assertEqual(self.project.state()["graph"]["clips"], [
            {"asset":a,"in":2,"out":3},{"asset":b,"in":0,"out":9}])
        self.assertEqual(self.project.command(req,before["revision"],"retry"),
                         {"revision":got["revision"],"replayed":True})
        with self.assertRaisesRegex(StudioError,"stale revision"):
            self.project.command(dict(req,delta=1),before["revision"],"stale")

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"),"Native tiled VVF CLI required")
    def test_native_exact_picture_with_fixed_overlay(self):
        codec = Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        a, af, ap, ad = self.media("a", 30, codec=codec)
        b, bf, bp, bd = self.media("b", 150, codec=codec)
        self.fixture(a,b)
        self.command("roll",right=1,delta=2)
        expected = [*af[2:8], *bf[5:9]]
        expected[4] = bf[10]  # Opaque upper layer stayed at its original timeline frame.
        path = self.root / "rolled.rgbv"
        self.project.render_rgbv(path)
        self.assertEqual(path.read_bytes(),Video(4,2,1,24,10).header()+b"".join(expected))
        self.assertEqual(ap.read_bytes(),ad)
        self.assertEqual(bp.read_bytes(),bd)


if __name__ == "__main__":
    unittest.main()
