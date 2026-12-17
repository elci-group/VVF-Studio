"""Native Program frame keys, exact VVF picture samples and bounded renderer IPC."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from native_program import HEADER, MAGIC, MAX_HEIGHT, MAX_WIDTH, SCENE, display_sample, snapshot
from studio import Codec, Project, StudioError, Video

ROOT = Path(__file__).resolve().parents[1]


def create_fixture(tmp):
    """Distinct frames and quadrants so layer/order/channel errors are visible."""
    cli = os.environ["VVF_STUDIO_TEST_VVF"]
    raw, vvf = tmp / "source.rgbv", tmp / "source.vvf"
    width, height = 96, 64
    def pixels(i):
        colours = [(31 + 20*i, 48, 87), (77, 80 + 20*i, 10), (191, 44, 13 + 20*i), (41, 125, 176)]
        def row(a, b):
            return bytes(a) * (width//2) + bytes(b) * (width//2)
        return row(*colours[:2]) * (height//2) + row(*colours[2:]) * (height//2)
    frames = [pixels(i) for i in range(4)]
    raw.write_bytes(Video(width, height, 1, 24, len(frames)).header() + b"".join(frames))
    subprocess.run([cli, "encode", str(raw), "-o", str(vvf), "--tiled", "--max-error", "0"],
                   check=True, capture_output=True, timeout=30)
    p = Project(tmp/"edit", create=True, vvf=cli)
    try:
        asset = Codec(cli).import_vvf(p, vvf)
        p.command({"op": "append", "asset":asset, "in": 0, "out":3}, 0, "base")
        p.command({"op": "place", "asset":asset, "in": 3, "out":4, "track":1, "at":1}, 1, "overlay")
    except BaseException:
        p.close()
        raise
    return p, width, height, frames


class NativeProgram(unittest.TestCase):
    def test_exact_base_overlay_and_revision_change(self):
        with tempfile.TemporaryDirectory() as d:
            p, width, height, frames = create_fixture(Path(d))
            try:
                for tick, source in enumerate((0, 3, 2)):
                    w, h, shot = snapshot(p, 2, tick)
                    self.assertEqual((w, h), (width, height))
                    self.assertEqual(bytes(shot[3::4]), b"\xff" * (w*h))
                    self.assertEqual(bytes(v for i, v in enumerate(shot) if i % 4 != 3), frames[source])
                with self.assertRaisesRegex(StudioError, "stale Program"):
                    snapshot(p, 1, 1)
                with self.assertRaisesRegex(StudioError, "outside timeline"):
                    snapshot(p, 2, 3)
                other = Project(Path(d)/"edit")
                original = p.frame
                try:
                    def edit_after_decode(tick):
                        data = original(tick)
                        other.command({"op":"undo"}, 2, "peer")
                        return data
                    with patch.object(p, "frame", side_effect=edit_after_decode):
                        with self.assertRaisesRegex(StudioError, "stale Program"):
                            snapshot(p, 2, 1)
                    alternate = snapshot(p, 3, 1)[2]
                    self.assertNotEqual(alternate, shot)
                    self.assertEqual(bytes(v for i, v in enumerate(alternate) if i%4 != 3), frames[1])
                finally:
                    other.close()
            finally:
                p.close()

    def test_timeline_overview_is_exactly_pinned_across_edits(self):
        import struct
        from native_program_review import split_base, timeline_packet
        read = struct.Struct("<QQB")
        def overview(project, revision, duration):
            _, _, _, packet = snapshot(project, revision, 0,
                projection=lambda graph: timeline_packet(graph, duration))
            return struct.unpack_from("<I", packet)[0], list(read.iter_unpack(packet[4:]))

        with tempfile.TemporaryDirectory() as d:
            project, _, _, _ = create_fixture(Path(d))
            try:
                self.assertEqual(overview(project, 2, 3), (2, [(0,3,0), (1,2,1)]))
                asset = project.state()["graph"]["clips"][0]["asset"]
                project.command({"op":"place", "asset":asset, "in":0, "out":2, "track":2, "at":1}, 2, "overlap")
                project.command({"op":"place", "asset":asset, "in":2, "out":4, "track":3, "at":5}, 3, "tail")
                self.assertEqual(overview(project, 4, 7), (4, [(0,3,0), (1,2,1), (1,3,2), (5,7,3)]))
                with self.assertRaisesRegex(StudioError, "stale"):
                    overview(project, 3, 3)
                with self.assertRaisesRegex(StudioError, "overview interval"):
                    overview(project, 4, 6)
                project.command({"op":"undo"}, 4, "undo-tail")
                project.command({"op":"undo"}, 5, "undo-overlap")
                self.assertEqual(split_base(project, 6, 2, "overview-split"), 7)
                self.assertEqual(overview(project, 7, 3), (3, [(0,2,0), (2,3,0), (1,2,1)]))
                self.assertEqual(project.state()["revision"], 7)
            finally:
                project.close()

    def test_display_budget_and_independent_pixel_mapping(self):
        video = Video(3840, 2160, 1, 24, 1)
        row = b"".join(bytes((p % 256, (p + 1) % 256, 90)) for p in range(video.width))
        w, h, rgba = display_sample(video, row * video.height)
        self.assertLessEqual(w, MAX_WIDTH)
        self.assertLessEqual(h, MAX_HEIGHT)
        self.assertEqual((w, h), (768, 432))
        self.assertEqual(rgba[4:8], bytes((5, 6, 90, 255)))
        self.assertEqual(rgba[-4:], bytes((251, 252, 90, 255)))
        with self.assertRaisesRegex(StudioError, "Incomplete"):
            display_sample(video, b"")

    def test_review_queue_coalesces_and_refuses_old_or_out_of_range_requests(self):
        from native_program_review import Latest
        q = Latest(10)
        self.assertFalse(q.accept(b"unrelated diagnostic\n"))
        self.assertTrue(q.accept(b"studio-review request 1 0\n"))
        self.assertEqual(q.take(), (1, 0))
        self.assertTrue(q.wanted(1))
        for tag in range(2, 10):
            self.assertTrue(q.accept(f"studio-review request {tag} {tag}\n".encode()))
        self.assertTrue(q.accept(b"studio-review request 10 99\n"))
        self.assertTrue(q.accept(b"studio-review request 8 0\n"))
        self.assertFalse(q.wanted(1))
        self.assertEqual(q.take(), (9, 9))
        self.assertTrue(q.accept(b"studio-review request 10 0\n"))
        q.close()
        self.assertFalse(q.wanted(10))
        self.assertIsNone(q.take())

    def test_split_base_preserves_project_picture_and_refuses_stale_boundary_or_layer(self):
        from native_program_review import split_base
        with tempfile.TemporaryDirectory() as d:
            project, _, _, _ = create_fixture(Path(d))
            try:
                before = [snapshot(project, 2, tick)[2] for tick in range(3)]
                for revision, tick, message in ((1, 2, "stale"), (2, 0, "boundary"), (2, 1, "Upper")):
                    with self.assertRaisesRegex(StudioError, message):
                        split_base(project, revision, tick, f"reject-{revision}-{tick}")
                    self.assertEqual(project.state()["revision"], 2)
                self.assertEqual(split_base(project, 2, 2, "native-fixture"), 3)
                graph = project.state()["graph"]
                self.assertEqual([(c["in"],c["out"]) for c in graph["clips"]], [(0,2),(2,3)])
                self.assertEqual(len(graph["layers"]), 1)
                self.assertEqual(before, [snapshot(project, 3, tick)[2] for tick in range(3)])
                project.command({"op":"undo"}, 3, "undo-native-fixture")
                self.assertEqual([(c["in"],c["out"]) for c in project.state()["graph"]["clips"]], [(0,3)])
            finally:
                project.close()

    def test_native_history_stays_with_its_own_splits_and_detects_peer_edits(self):
        from native_program_review import SplitHistory
        with tempfile.TemporaryDirectory() as d:
            project, _, _, _ = create_fixture(Path(d))
            try:
                session = SplitHistory()
                def apply(revision, op):
                    return session.apply(project, revision, 2, f"history-{revision}-{op}", op)
                for action in ("undo","redo"):
                    with self.assertRaisesRegex(StudioError, "No native split"):
                        apply(2, action)
                original = [snapshot(project, 2, i)[2] for i in range(3)]
                for revision, operation, count in ((2,"split",2),(3,"undo",1),(4,"redo",2)):
                    self.assertEqual(apply(revision, operation), revision+1)
                    self.assertEqual(len(project.state()["graph"]["clips"]), count)
                    self.assertEqual(original, [snapshot(project, revision+1, i)[2] for i in range(3)])
                self.assertEqual(apply(5,"undo"), 6)
                self.assertEqual(apply(6,"split"), 7)
                with self.assertRaisesRegex(StudioError, "No native split to redo"):
                    apply(7,"redo")
                project.command({"op":"undo"}, 7, "peer-edit")
                with self.assertRaisesRegex(StudioError, "stale"):
                    apply(7,"undo")
                self.assertEqual(project.state()["revision"], 8)
            finally:
                project.close()

    def test_split_scene_admits_only_the_compiled_split_command(self):
        goya = os.environ["GOYA_STUDIO_BIN"]
        scene = ROOT / "scenes/native-program-edit.gscene"
        env = {**os.environ, "XDG_RUNTIME_DIR":"/not-a-display", "WAYLAND_DISPLAY":"no-socket"}
        env.pop("WAYLAND_SOCKET", None)
        command = [goya, "studio-program-review", str(scene), "2", "1", "3", "edit"]
        run = subprocess.run(command, env=env, capture_output=True, timeout=6)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(b"native Wayland display unavailable", run.stderr)
        with tempfile.TemporaryDirectory() as d:
            wrong = Path(d) / "invalid.gscene"
            wrong.write_text(scene.read_text().replace('"split_base"', '"delete"'))
            command[2] = str(wrong)
            run = subprocess.run(command, env=env, capture_output=True, timeout=6)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(b"program_split may only request split_base", run.stderr)

    def test_renderer_rejects_malformed_packets_before_display(self):
        goya = os.environ["GOYA_STUDIO_BIN"]
        command = [goya, "studio-program", str(SCENE), "1"]
        valid = HEADER.pack(MAGIC, 7, 1, 1, 1)
        packets = (
            (b"x" * 32, "invalid Program picture magic"),
            (valid[:20], "truncated Program header"),
            (HEADER.pack(MAGIC, 7, 1, 0xffffffff, 1), "invalid Program picture dimensions"),
            (valid + b"123", "truncated Program picture"),
            (valid + bytes((1,2,3,0)), "opaque RGBA8"),
            (valid + bytes((1,2,3,255,0)), "trailing Program picture bytes"),
        )
        for data, error in packets:
            with self.subTest(error=error):
                run = subprocess.run(command, input=data, capture_output=True, timeout=6)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(error.encode(), run.stderr)
        env = {**os.environ, "XDG_RUNTIME_DIR":"/not-a-display", "WAYLAND_DISPLAY":"no-socket"}
        env.pop("WAYLAND_SOCKET", None)
        run = subprocess.run(command, input=valid+bytes((1,2,3,255)), env=env, capture_output=True, timeout=6)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn(b"Wayland display unavailable", run.stderr)
