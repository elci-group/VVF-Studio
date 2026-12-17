import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from studio import Project, StudioError, digest
from studio_delivery_queue import DeliveryQueue
from test_studio import fixture


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required")
class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "project"
        self.project = Project(self.root, create=True)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.project.close)
        source = self.base / "source.rgbv"
        fixture(source, [20, 40, 60, 80], width=32, height=16)
        self.asset = self.project.import_rgbv(source)
        self.edit("append", asset=self.asset, **{"in": 0, "out": 4})

    def edit(self, op, **args):
        revision = self.project.state()["revision"]
        return self.project.command({"op": op, **args}, revision, "edit-" + str(revision))

    def crash(self, boundary):
        inject = {
            "running": """
def stop(project, path, **kwargs):
    path.write_bytes(b'partial')
    os._exit(71)
qmod.export_mp4 = stop
""",
            "staged": """
def stop(*args):
    os._exit(71)
qmod.DeliveryQueue._complete = stop
""",
            "linked": """
real = qmod.publish
def stop(stage, target):
    real(stage, target)
    os._exit(71)
qmod.publish = stop
""",
        }
        code = ("import os,sys\nimport studio_delivery_queue as qmod\n"
                "from studio import Project\n" + inject[boundary] +
                "qmod.DeliveryQueue(Project(sys.argv[1])).run_next()\n")
        result = subprocess.run([sys.executable, "-c", code, str(self.root)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 71, result.stderr.decode())

    def test_fifo_frozen_revision_and_verified_final_hash(self):
        with DeliveryQueue(self.project) as q:
            a = q.enqueue("one.mp4", "mp4")
            self.edit("trim", clip=0, **{"in": 0, "out": 2})
            b = q.enqueue("two.mp4", "mp4")
            self.assertEqual([x["id"] for x in q.list()], [a["id"], b["id"]])
        with DeliveryQueue(self.project) as q:
            first, second = q.run_next(), q.run_next()
            self.assertEqual((first["revision"], first["receipt"]["frames"]), (1, 4))
            self.assertEqual((second["revision"], second["receipt"]["frames"]), (2, 2))
            self.assertEqual(first["receipt"]["output_sha256"], digest(q.output / first["name"]))
            self.assertEqual(second["receipt"]["output_sha256"], digest(q.output / second["name"]))
            self.assertIsNone(q.run_next())

    def test_worker_crash_during_render_restarts_original_revision(self):
        with DeliveryQueue(self.project) as q:
            job = q.enqueue("run.mp4", "mp4")
        self.crash("running")
        self.edit("trim", clip=0, **{"in": 1, "out": 2})
        with DeliveryQueue(self.project) as q:
            self.assertEqual(q.get(job["id"])["state"], "running")
            self.assertFalse((q.output / job["name"]).exists())
            complete = q.run_next()
            self.assertEqual((complete["state"], complete["attempts"]), ("done", 2))
            self.assertEqual(complete["receipt"]["frames"], 4)

    def test_crash_after_validation_publishes_without_repeat_encode(self):
        with DeliveryQueue(self.project) as q:
            job = q.enqueue("stage.mp4", "mp4")
        self.crash("staged")
        with DeliveryQueue(self.project) as q:
            self.assertEqual(q.get(job["id"])["state"], "staged")
            self.assertFalse((q.output / job["name"]).exists())
            expected = q.get(job["id"])["receipt"]["output_sha256"]
            self.assertEqual(q.run_next()["attempts"], 1)
            self.assertEqual(digest(q.output / job["name"]), expected)

    def test_crash_after_atomic_link_recovers_verified_result_without_overwrite(self):
        with DeliveryQueue(self.project) as q:
            job = q.enqueue("link.mp4", "mp4")
        self.crash("linked")
        with DeliveryQueue(self.project) as q:
            self.assertEqual(q.get(job["id"])["state"], "staged")
            target = q.output / job["name"]
            before = target.stat()
            result = q.run_next()
            self.assertEqual((result["state"], result["attempts"]), ("done", 1))
            self.assertTrue(os.path.samestat(target.stat(), before))
            self.assertEqual(result["receipt"]["output_sha256"], digest(target))

    def test_collision_has_no_overwrite_then_explicit_retry(self):
        with DeliveryQueue(self.project) as q:
            job = q.enqueue("taken.mp4", "mp4")
        self.crash("staged")
        with DeliveryQueue(self.project) as q:
            target = q.output / job["name"]
            staged = q.root / job["id"] / "verified.mp4"
            # Identical bytes are not proof that this worker owns the output.
            shutil.copyfile(staged, target)
            before = target.stat()
            self.assertEqual(q.run_next()["state"], "failed")
            self.assertTrue(os.path.samestat(target.stat(), before))
            self.assertEqual(digest(target), digest(staged))
            target.unlink()
            self.assertEqual(q.retry(job["id"])["state"], "queued")
            self.assertEqual(q.run_next()["state"], "done")

    def test_name_escaping_cancellation_and_single_worker(self):
        with DeliveryQueue(self.project) as q, DeliveryQueue(self.project) as other:
            with self.assertRaises(StudioError):
                q.enqueue("../escape.mp4", "mp4")
            cancelled = q.enqueue("cancel.mp4", "mp4")
            self.assertEqual(q.cancel(cancelled["id"])["state"], "cancelled")
            wanted = q.enqueue("wanted.mp4", "mp4")
            with q._worker(), self.assertRaisesRegex(StudioError, "worker is active"):
                other.run_next()
            self.assertEqual(other.run_next()["id"], wanted["id"])
            self.assertFalse((q.output / cancelled["name"]).exists())

    def test_console_enqueue_run_show(self):
        def command(*args):
            result = subprocess.run(
                [sys.executable, "studio_delivery_queue.py", str(self.root), *args],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            return json.loads(result.stdout)

        job = command("enqueue", "mp4", "console.mp4")
        self.assertEqual(command("list")[0]["state"], "queued")
        self.assertEqual(command("run-next")["id"], job["id"])
        receipt = command("show", job["id"])
        self.assertEqual(receipt["state"], "done")
        self.assertEqual(receipt["receipt"]["output_sha256"],
                         digest(self.root / "deliveries" / "console.mp4"))
        self.assertIsNone(command("run-next"))

    def test_preset_freezes_review_profile_and_real_scaled_output(self):
        path = self.base / "hd"
        project = Project(path, create=True)
        self.addCleanup(project.close)
        source = self.base / "hd.rgbv"
        fixture(source, [20, 40], width=1920, height=1080)
        asset = project.import_rgbv(source)
        project.command({"op": "append", "asset": asset, "in": 0, "out": 2}, 0, "hd-add")
        with DeliveryQueue(project) as q:
            job = q.enqueue("review.mp4", "mp4", preset="h264-review-720p@1")
            self.assertEqual(job["preset"], "h264-review-720p@1")
        project.command({"op": "trim", "clip": 0, "in": 0, "out": 1}, 1, "hd-trim")
        result = subprocess.run(
            [sys.executable, "studio_delivery_queue.py", str(path), "run-next"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        item = json.loads(result.stdout)
        receipt = item["receipt"]
        self.assertEqual((item["revision"], receipt["frames"]), (1, 2))
        self.assertEqual((receipt["width"], receipt["height"]), (1280, 720))
        self.assertEqual(receipt["profile"], "web-proxy")
        self.assertEqual(receipt["preset"]["identifier"], "h264-review-720p@1")
        self.assertEqual(receipt["output_sha256"], digest(path / "deliveries" / "review.mp4"))

    def test_unknown_wrong_format_and_extra_saved_preset_key_are_refused(self):
        with DeliveryQueue(self.project) as q:
            with self.assertRaisesRegex(StudioError, "unknown"):
                q.enqueue("unknown.mp4", "mp4", preset="h264-delivery@999")
            with self.assertRaisesRegex(StudioError, "incompatible"):
                q.enqueue("wrong.mp4", "mp4", preset="vvf-n0-master@1")
            job = q.enqueue("corrupt.mp4", "mp4", preset="h264-review-720p@1")
            changed = json.loads(q._row(job["id"])["snapshot"])
            changed["delivery_preset"]["unexpected"] = True
            q.db.execute("UPDATE jobs SET snapshot=? WHERE id=?", (json.dumps(changed), job["id"]))
        with DeliveryQueue(self.project) as q:
            result = q.run_next()
            self.assertEqual(result["state"], "failed")
            self.assertIn("preset does not match", result["error"])
            self.assertFalse((q.output / "corrupt.mp4").exists())

    def test_review_preset_rejects_odd_layout_without_queueing(self):
        odd = Project(self.base / "odd", create=True)
        self.addCleanup(odd.close)
        source = self.base / "odd.rgbv"
        fixture(source, [40], width=31, height=16)
        asset = odd.import_rgbv(source)
        odd.command({"op": "append", "asset": asset, "in": 0, "out": 1}, 0, "add")
        with DeliveryQueue(odd) as q:
            with self.assertRaisesRegex(StudioError, "even source dimensions"):
                q.enqueue("odd.mp4", "mp4", preset="h264-review-720p@1")
            self.assertEqual(q.list(), [])
            q.enqueue("padded.mp4", "mp4", preset="h264-delivery@1")
            self.assertEqual(q.run_next()["receipt"]["width"], 32)

    def test_legacy_staged_and_queued_jobs_resume_using_original_export_path(self):
        with DeliveryQueue(self.project) as q:
            staged = q.enqueue("legacy-stage.mp4", "mp4")
            queued = q.enqueue("legacy-queued.mp4", "mp4")
            for job in (staged, queued):
                saved = json.loads(q._row(job["id"])["snapshot"])
                saved.pop("delivery_preset")
                q.db.execute("UPDATE jobs SET snapshot=? WHERE id=?", (json.dumps(saved), job["id"]))
        self.crash("staged")
        with DeliveryQueue(self.project) as q:
            receipt = q.get(staged["id"])["receipt"]
            receipt.pop("preset")
            q.db.execute("UPDATE jobs SET receipt=? WHERE id=?", (json.dumps(receipt), staged["id"]))
            self.assertEqual(q.run_next()["attempts"], 1)
            item = q.run_next()
            self.assertEqual(item["receipt"]["profile"], "delivery")
            self.assertEqual(item["preset"], "h264-delivery@1")

    def test_cli_drain_and_filter_leave_remaining_jobs_queued(self):
        with DeliveryQueue(self.project) as q:
            for name in ("first.mp4", "second.mp4", "third.mp4"):
                q.enqueue(name, "mp4")
            with self.assertRaisesRegex(StudioError, "1 to 20"):
                q.drain(100)
        def command(*args):
            result = subprocess.run(
                [sys.executable, "studio_delivery_queue.py", str(self.root), *args],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            return json.loads(result.stdout)
        self.assertEqual(len(command("presets")), 3)
        drained = command("drain", "--max-jobs", "2")
        self.assertEqual([x["name"] for x in drained], ["first.mp4", "second.mp4"])
        self.assertEqual([x["name"] for x in command("list", "--state", "queued")], ["third.mp4"])
        self.assertEqual(len(command("list", "--state", "done")), 2)

    def test_vvf_master_queue_uses_verified_native_receipt(self):
        binary = os.environ.get("VVF_STUDIO_TEST_VVF")
        if not binary:
            self.skipTest("native VVF executable not supplied")
        self.project.vvf = binary
        with DeliveryQueue(self.project) as q:
            job = q.enqueue("exact.zip", "master")
            result = q.run_next()
            self.assertEqual(result["id"], job["id"])
            self.assertEqual(result["state"], "done")
            self.assertTrue(result["receipt"]["exact"])
            self.assertEqual(result["receipt"]["output_sha256"], digest(q.output / job["name"]))
