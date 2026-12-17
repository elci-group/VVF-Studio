from fractions import Fraction
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

from professional import Workspace, make_server
from studio import Project, StudioError, Video
from studio_audio import audio_path, render_audio
from studio_waveform import READ_CHUNK, timeline_waveform


class WaveformTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = Project(self.root / "editing", create=True)
        self.addCleanup(self.project.close)
        self.num, self.den = 1001, 30000
        video = Video(2, 1, self.num, self.den, 120)
        source = self.root / "source.rgbv"
        source.write_bytes(video.header() + bytes(range(6)) * video.count)
        # Unique variation per channel, including signed extremes.
        self.pcm = [(i % 65536 - 32768, 32767 - (i * 13) % 65536)
                    for i in range(self.samples(video.count))]
        audio = self.root / "source.pcm"
        audio.write_bytes(b"".join(struct.pack("<hh", *p) for p in self.pcm))
        self.sound = self.project.import_rgbv(source, pcm_path=audio)
        self.silent = self.project.import_rgbv(source)
        for cmd in [
            {"op": "append", "asset": self.sound, "in": 1, "out": 2},
            {"op": "append", "asset": self.sound, "in": 0, "out": 1},
            {"op": "append", "asset": self.silent, "in": 3, "out": 4},
            {"op": "place", "asset": self.sound, "in": 5, "out": 7, "track": 1, "at": 3},
        ]:
            self.edit(cmd)

    def edit(self, cmd):
        revision = self.project.state()["revision"]
        return self.project.command(cmd, revision, f"waveform-fixture-{revision}")

    def samples(self, frames):
        return int(Fraction(frames * 48000 * self.num, self.den))

    def expected(self):
        # Independent PCM vector: truncation at first cut, one pad sample at
        # the second, then V1 silence and two picture-only overlay frames.
        count_first = self.samples(1)
        count_second = self.samples(2) - self.samples(1)
        self.assertEqual(count_second, count_first + 1)
        first = self.pcm[count_first:count_first+count_first]
        second = self.pcm[:count_first] + [(0, 0)]
        return first + second + [(0, 0)] * (self.samples(5) - self.samples(2))

    def oracle(self, begin, end, bins):
        samples = self.expected()
        a, b = self.samples(begin), self.samples(end)
        result = []
        for i in range(bins):
            x = a + i*(b-a)//bins
            y = a + (i+1)*(b-a)//bins
            cols = list(zip(*samples[x:y]))
            result.append({"start_sample": x, "end_sample": y,
                           "left": [min(cols[0]), max(cols[0])],
                           "right": [min(cols[1]), max(cols[1])]})
        return result

    def test_exact_extrema_include_silence_pad_and_ignore_overlay_pcm(self):
        report = timeline_waveform(self.project, 4, 0, 5, 37)
        self.assertEqual(report["points"], self.oracle(0, 5, 37))
        self.assertEqual(report["points"][-1]["left"], [0, 0])
        self.assertEqual(report["pcm_bytes_read"], self.samples(1) * 2 * 4)
        self.assertEqual(report["channels"], 2)
        self.assertEqual(report["revision"], 4)
        direct = self.root / "render.wav"
        render_audio(self.project, self.project.state()["graph"], direct)
        with wave.open(str(direct), "rb") as wav:
            samples = list(struct.iter_unpack("<hh", wav.readframes(wav.getnframes())))
        self.assertEqual(samples, self.expected())

    def test_window_reads_only_overlapping_sample_bytes_in_bounded_chunks(self):
        original = os.pread
        with patch("studio_waveform.os.pread", wraps=original) as reads:
            result = timeline_waveform(self.project, 4, 1, 2, 1)
        self.assertEqual(result["points"], self.oracle(1, 2, 1))
        self.assertEqual(result["pcm_bytes_read"], self.samples(1) * 4)
        self.assertEqual(sum(call.args[1] for call in reads.call_args_list), result["pcm_bytes_read"])
        self.assertLess(result["pcm_bytes_read"], len(self.pcm) * 4 // 10)
        before = self.project.state()["revision"]
        self.edit({"op":"append","asset":self.sound,"in":20,"out":100})
        self.assertEqual(self.project.state()["revision"], before + 1)
        with patch("studio_waveform.os.pread", wraps=original) as reads:
            result = timeline_waveform(self.project, before + 1, 3, 83, 1)
        self.assertTrue(len(reads.call_args_list) > 1)
        self.assertTrue(all(call.args[1] <= READ_CHUNK for call in reads.call_args_list))
        self.assertEqual(reads.call_args_list[0].args[2], self.samples(20)*4)
        self.assertEqual(sum(call.args[1] for call in reads.call_args_list), result["pcm_bytes_read"])

    def test_stale_excessive_and_malformed_queries_refuse_before_audio_io(self):
        with patch("studio_waveform.os.pread", side_effect=AssertionError("unexpected PCM read")):
            with self.assertRaisesRegex(StudioError, "stale"):
                timeline_waveform(self.project, 3, 0, 2, 7)
            for start, end, bins in ((-1,2,7),(0,6,7),(2,2,7),(0,2,513),(0,2,True)):
                with self.assertRaises(StudioError):
                    timeline_waveform(self.project, 4, start, end, bins)
            self.edit({"op":"place","asset":self.silent,"in":4,"out":5,"track":2,"at":1000})
            with self.assertRaisesRegex(StudioError, "4 MiB"):
                timeline_waveform(self.project, 5, 0, 1000, 5)

    def test_truncated_unsafe_or_changed_sidecar_fails_without_waveform(self):
        path = audio_path(self.project, self.sound)
        pcm = path.read_bytes()
        path.write_bytes(pcm[:-4])
        with self.assertRaisesRegex(StudioError, "sidecar length"):
            timeline_waveform(self.project, 4, 0, 2, 5)
        path.write_bytes(pcm)
        original = os.pread
        def read_and_touch(fd, n, offset):
            value = original(fd, n, offset)
            os.utime(path, ns=(1, 1))
            return value
        with patch("studio_waveform.os.pread", side_effect=read_and_touch):
            with self.assertRaisesRegex(StudioError, "source changed"):
                timeline_waveform(self.project, 4, 0, 2, 5)
        path.unlink()
        path.symlink_to(self.root / "source.pcm")
        with self.assertRaisesRegex(ValueError, "unsafe audio"):
            timeline_waveform(self.project, 4, 0, 2, 5)

    def test_mid_read_edit_refuses_result_at_previous_revision(self):
        original = os.pread
        once = False
        def read_and_edit(fd, n, offset):
            nonlocal once
            if not once:
                once = True
                self.edit({"op":"trim","clip":0,"in":2,"out":3})
            return original(fd, n, offset)
        with patch("studio_waveform.os.pread", side_effect=read_and_edit):
            with self.assertRaisesRegex(StudioError, "stale"):
                timeline_waveform(self.project, 4, 0, 3, 7)

    def test_cli_and_session_scoped_loopback_route(self):
        result = subprocess.run(
            [sys.executable, "studio_waveform.py", str(self.project.root), "--revision", "4",
             "--start", "0", "--end", "5", "--bins", "11"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        expected = json.loads(result.stdout)
        self.assertEqual(expected["points"], self.oracle(0, 5, 11))
        workspace = Workspace(self.project.root)
        server = make_server(workspace, None, 0)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(workspace.close)
        def stop():
            server.shutdown()
            server.server_close()
            thread.join()
        self.addCleanup(stop)
        def get(route, headers=None):
            h = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                h.request("GET", route, headers=headers or {})
                r = h.getresponse()
                return r.status, r.read(), dict((k.lower(), v) for k,v in r.getheaders())
            finally:
                h.close()
        status, page, sent = get("/")
        self.assertEqual(status, 200)
        token = re.search(rb'name="studio-session" content="([^"]+)"', page)[1].decode()
        auth = {"Cookie":sent["set-cookie"].partition(";")[0], "X-Studio-Token":token}
        route = "/waveform?revision=4&start=0&end=5&bins=11"
        self.assertEqual(get(route)[0], 400)
        self.assertEqual(get(route, {**auth, "Origin":"https://other.invalid"})[0], 400)
        self.assertEqual(get(route + "&name=/tmp/file", auth)[0], 400)
        self.assertEqual(get(route.replace("revision=4","revision=3"), auth)[0], 409)
        self.assertTrue(workspace.waveform_slot.acquire(blocking=False))
        try:
            self.assertEqual(get(route, auth)[0], 409)
        finally:
            workspace.waveform_slot.release()
        found, body, _ = get(route, auth)
        self.assertEqual(found, 200, body)
        returned = json.loads(body)
        self.assertEqual(returned.pop("cache")["hit_blocks"], 0)
        self.assertEqual(returned, expected)
        repeated_status, repeated, _ = get(route, auth)
        self.assertEqual(repeated_status, 200)
        repeated = json.loads(repeated)
        self.assertEqual(repeated["points"], expected["points"])
        self.assertGreater(repeated["cache"]["hit_blocks"], 0)
        self.assertLess(repeated["pcm_bytes_read"], expected["pcm_bytes_read"])
        self.assertEqual(self.project.state()["revision"], 4)
