from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from studio import Project, StudioError, Video
from studio_audio import render_audio
from studio_interchange import export_timeline
from studio_interchange_import import inspect_document, plan_conform

class ConformTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = Project(self.root / "source", create=True)
        self.dest = Project(self.root / "destination", create=True)
        self.addCleanup(self.dest.close)
        self.addCleanup(self.source.close)
        choices = [self.root / c for c in ("linked.rgbv", "silent.rgbv")]
        for i, path in enumerate(choices):
            path.write_bytes(Video(2, 1, 1001, 24000, 8).header() + bytes((i + 1,)) * 48)
        pcm = self.root / "linked.pcm"
        pcm.write_bytes(b"\x00\x02\x00\x04" * (8 * 2002))
        for p in (self.source, self.dest):
            self.a = p.import_rgbv(choices[0], pcm_path=pcm)
            self.b = p.import_rgbv(choices[1])
        for cmd in [
            {"op": "append", "asset": self.a, "in": 1, "out": 4},
            {"op": "append", "asset": self.b, "in": 0, "out": 2},
            {"op": "place", "asset": self.b, "in": 2, "out": 4, "track": 2, "at": 2},
        ]:
            rev = self.source.state()["revision"]
            self.source.command(cmd, rev, f"source-{rev}")
        self.otio = self.root / "cuts.otio"
        export_timeline(self.source, self.otio)
        self.doc = json.loads(self.otio.read_bytes())
        self.mapping = {"V1:0": self.a, "V1:1": self.b, "V3:1": self.b, "A1:0": self.a}

    def plan(self, doc=None, mapping=None):
        data = self.doc if doc is None else doc
        digest = hashlib.sha256(json.dumps(data).encode()).hexdigest()
        return plan_conform(self.dest, data, self.mapping if mapping is None else mapping, digest)

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "studio_interchange_import.py", *map(str, args)],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=20,
        )

    def test_roundtrip_graph_and_independent_picture_and_pcm_evidence(self):
        before = self.dest.state()
        report = self.plan()
        self.assertEqual(report["graph"], self.source.state()["graph"])
        self.assertEqual(report["timebase"], {"num": 1001, "den": 24000})
        self.assertEqual(report["frames"], 5)
        self.assertEqual(report["expected_revision"], before["revision"])
        self.assertEqual(report["project_id"], self.dest.project_id)
        self.assertFalse(report["applied"])
        self.assertFalse(report["media_references_opened"])
        self.source.render_rgbv(self.root / "source.rgbv")
        self.dest.render_rgbv(self.root / "destination.rgbv", snapshot={
            "graph": report["graph"], "revision": 0})
        self.assertEqual((self.root / "source.rgbv").read_bytes(), (self.root / "destination.rgbv").read_bytes())
        render_audio(self.source, self.source.state()["graph"], self.root / "source.wav")
        render_audio(self.dest, report["graph"], self.root / "destination.wav")
        self.assertEqual((self.root / "source.wav").read_bytes(), (self.root / "destination.wav").read_bytes())
        self.assertEqual(self.dest.state(), before)

    def test_cli_inspect_and_plan_does_not_follow_urls(self):
        ref = self.doc["tracks"]["children"][0]["children"][0]["media_references"]["DEFAULT_MEDIA"]
        ref["OTIO_SCHEMA"] = "ExternalReference.1"
        ref["target_url"] = "https://127.0.0.1:1/not-a-source"
        ref["metadata"]["studio"]["asset_id"] = "embedded ID must not be trusted"
        self.otio.write_text(json.dumps(self.doc))
        read = self.cli("inspect", self.otio)
        self.assertEqual(read.returncode, 0, read.stderr.decode())
        self.assertNotIn(b"127.0.0.1", read.stdout)
        self.assertNotIn(b"embedded ID", read.stdout)
        manifest = self.root / "asset-map.json"
        manifest.write_text(json.dumps(self.mapping))
        read = self.cli("plan", self.dest.root, self.otio, "--asset-map", manifest)
        self.assertEqual(read.returncode, 0, read.stderr.decode())
        plan = json.loads(read.stdout)
        self.assertEqual(plan["graph"], self.source.state()["graph"])
        self.assertEqual(plan["source_sha256"], hashlib.sha256(self.otio.read_bytes()).hexdigest())
        self.assertEqual(self.dest.state()["revision"], 0)

    def cli_manifest(self):
        manifest = self.root / "asset-map.json"
        manifest.write_text(json.dumps(self.mapping))
        read = self.cli("plan", self.dest.root, self.otio, "--asset-map", manifest)
        self.assertEqual(read.returncode, 0, read.stderr.decode())
        return manifest, json.loads(read.stdout)["confirm_sha256"]

    def test_reviewed_apply_is_one_undoable_native_edit_with_exact_output(self):
        manifest, confirmation = self.cli_manifest()
        run = self.cli("apply", self.dest.root, self.otio, "--asset-map", manifest,
                       "--confirm-sha256", confirmation)
        self.assertEqual(run.returncode, 0, run.stderr.decode())
        self.assertEqual(json.loads(run.stdout)["committed_revision"], 1)
        self.assertEqual(self.dest.state()["graph"], self.source.state()["graph"])
        for i in range(5):
            self.assertEqual(self.dest.frame(i), self.source.frame(i))
        render_audio(self.source, self.source.state()["graph"], self.root/"a.wav")
        render_audio(self.dest, self.dest.state()["graph"], self.root/"b.wav")
        self.assertEqual((self.root/"a.wav").read_bytes(), (self.root/"b.wav").read_bytes())
        self.dest.command({"op":"undo"}, 1, "undo")
        self.assertEqual(self.dest.state()["graph"], {"clips":[]})
        self.dest.command({"op":"redo"}, 2, "redo")
        self.assertEqual(self.dest.state()["graph"], self.source.state()["graph"])

    def test_apply_refuses_changed_map_stale_review_and_unapproved_replacement(self):
        manifest, confirmation = self.cli_manifest()
        def apply(value,*flags):
            return self.cli("apply", self.dest.root, self.otio, "--asset-map", manifest,
                            "--confirm-sha256",value,*flags)
        manifest.write_text(json.dumps(self.mapping,indent=2))
        self.assertNotEqual(apply(confirmation).returncode,0)
        self.assertEqual(self.dest.state()["revision"],0)
        self.dest.command({"op":"append","asset":self.b,"in":0,"out":1},0,"prior")
        self.assertNotEqual(apply(confirmation).returncode,0)
        manifest, confirmation = self.cli_manifest()
        self.assertNotEqual(apply(confirmation).returncode,0)
        self.assertEqual(self.dest.state()["revision"],1)
        good=apply(confirmation,"--replace-existing")
        self.assertEqual(good.returncode,0,good.stderr.decode())
        self.dest.command({"op":"undo"},2,"undo-existing")
        self.assertEqual(self.dest.state()["graph"]["clips"],[{"asset":self.b,"in":0,"out":1}])

    def test_asset_map_requires_every_slot_without_extra_or_unknown_id(self):
        for mapping in ({"V1:0": self.a}, {**self.mapping,"unused":self.a}):
            with self.assertRaisesRegex(StudioError, "exactly the listed"):
                self.plan(mapping=mapping)
        with self.assertRaisesRegex(StudioError, "asset not in project"):
            self.plan(mapping={**self.mapping,"V1:0":"a"*64})
        path = self.dest.asset_path(self.a)
        path.write_bytes(path.read_bytes()[:-1] + b"\x80")
        with self.assertRaisesRegex(StudioError, "hash mismatch"):
            self.plan()

    def test_refuses_unsupported_item_timebase_and_source_origins(self):
        choices = [
            ("transitions", lambda t: t["children"][0].update(OTIO_SCHEMA="Transition.1")),
            ("disabled, effected or marked", lambda t: t["children"][0].update(effects=[{}])),
            ("mixed or unsupported", lambda t: t["children"][0]["source_range"]["start_time"].update(rate=25)),
            ("noninteger", lambda t: t["children"][0]["source_range"]["start_time"].update(value=1.5)),
            ("nonzero source origins", lambda t: t["children"][0]["media_references"]["DEFAULT_MEDIA"]
             ["available_range"]["start_time"].update(value=1)),
        ]
        for message, change in choices:
            with self.subTest(message=message):
                doc = deepcopy(self.doc)
                change(doc["tracks"]["children"][0])
                with self.assertRaisesRegex(StudioError, message):
                    self.plan(doc)
        doc = deepcopy(self.doc)
        doc["global_start_time"] = doc["tracks"]["children"][0]["children"][0]["source_range"]["start_time"]
        with self.assertRaisesRegex(StudioError, "nonzero timeline"):
            self.plan(doc)

    def test_refuses_unrepresentable_base_gap_and_tail_extension(self):
        doc = deepcopy(self.doc)
        v1, v3, _ = doc["tracks"]["children"]
        v1["children"].insert(0, deepcopy(v3["children"][0]))
        with self.assertRaisesRegex(StudioError, "gaps before or between"):
            self.plan(doc, {"V1:1":self.a, "V1:2":self.b, "V3:1":self.b, "A1:0":self.a})
        doc = deepcopy(self.doc)
        doc["tracks"]["children"][1]["children"][-1]["source_range"]["duration"]["value"] = 4
        with self.assertRaisesRegex(StudioError, "duration is not representable"):
            self.plan(doc)

    def test_refuses_audio_mute_independent_track_and_nonlinked_mappings(self):
        doc = deepcopy(self.doc)
        doc["tracks"]["children"].pop()
        with self.assertRaisesRegex(StudioError, "does not exactly match"):
            self.plan(doc, {slot:asset for slot,asset in self.mapping.items() if not slot.startswith("A1:")})
        doc = deepcopy(self.doc)
        doc["tracks"]["children"].append(deepcopy(doc["tracks"]["children"][-1]))
        with self.assertRaisesRegex(StudioError, "multiple audio tracks"):
            self.plan(doc)
        with self.assertRaisesRegex(StudioError, "linked PCM"):
            self.plan(mapping={**self.mapping, "A1:0":self.b})
        doc = deepcopy(self.doc)
        doc["tracks"]["children"][-1]["children"][0]["source_range"]["start_time"]["value"] = 0
        with self.assertRaisesRegex(StudioError, "does not exactly match"):
            self.plan(doc)

    def test_cli_refuses_duplicate_keys_and_symlink_without_editing(self):
        self.otio.write_text('{"OTIO_SCHEMA":"Timeline.1","OTIO_SCHEMA":"Stack.1"}')
        result = self.cli("inspect", self.otio)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"duplicate JSON key", result.stderr)
        link = self.root / "link.otio"
        link.symlink_to(self.otio)
        self.assertNotEqual(self.cli("inspect", link).returncode, 0)
        self.assertEqual(self.dest.state()["graph"], {"clips":[]})
