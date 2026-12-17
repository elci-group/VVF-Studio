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
