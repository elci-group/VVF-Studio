import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from professional import Workspace
from studio import Project, StudioError, Video
from studio_source_proxy import open_proxy


class SourceProxySessionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home=Path(self.temp.name)
        self.root=home/"project"
        clip=home/"clip.rgbv"
        self.video=Video(12,8,1,24,5)
        clip.write_bytes(self.video.header()+b"".join(bytes((40+i,90,160))*96 for i in range(5)))
        p=Project(self.root,create=True)
        try:
            self.asset=p.import_rgbv(clip)
            p.command({"op":"append","asset":self.asset,"in":1,"out":4},0,"cut")
        finally:
            p.close()
        self.work=Workspace(self.root)
        self.addCleanup(self.work.close)

    def test_explicit_background_build_does_not_change_exact_paths(self):
        w=self.work
        self.assertIsNone(w.state()["source_proxy"])
        self.assertIsNone(w.source_proxy_session.store)
        with w.project() as p:
            state=p.state()
            canonical=p.render_rgbv(self.root/"before.rgbv")
        original=w.source_frame(self.asset,2)
        self.assertNotEqual(original,b"")
        self.assertEqual(w.start_source_proxy({"asset":self.asset})["status"],"running")
        deadline=time.monotonic()+10
        while w.state()["source_proxy"]["status"]=="running" and time.monotonic()<deadline:
            time.sleep(.025)
        status=w.state()["source_proxy"]
        self.assertEqual((status["status"],status["width"],status["height"],status["frames"]),("ready",6,4,5))
        self.assertEqual(w.source_frame(self.asset,2),original)
        with patch("studio_source_proxy_session.open_proxy",wraps=open_proxy) as seal:
            self.assertNotEqual(w.source_proxy_frame(self.asset,2),original)
            self.assertTrue(w.source_proxy_frame(self.asset,0).startswith(b"\x89PNG"))
            self.assertTrue(w.source_proxy_frame(self.asset,4).startswith(b"\x89PNG"))
            self.assertEqual(seal.call_count,1)
        with self.assertRaisesRegex(StudioError,"outside"):
            w.source_proxy_frame(self.asset,500)
        with self.assertRaisesRegex(StudioError,"not ready"):
            w.source_proxy_frame("0"*64,2)
        self.assertEqual(w.state()["source_proxy"]["status"],"ready")
        with w.project() as p:
            self.assertEqual(p.state(),state)
            output=p.render_rgbv(self.root/"after.rgbv")
        self.assertEqual(canonical["samples_sha256"],output["samples_sha256"])
        target=w.source_proxy_session.cache
        with target.open("r+b") as cache:
            cache.seek(-1,os.SEEK_END)
            old=cache.read(1)
            cache.seek(-1,os.SEEK_END)
            cache.write(bytes([old[0]^255]))
        with self.assertRaisesRegex(StudioError,"integrity|changed"):
            w.source_proxy_frame(self.asset,2)
        self.assertEqual(w.state()["source_proxy"]["status"],"failed")
        self.assertEqual(w.source_frame(self.asset,2),original)

    def _ready(self):
        w=self.work
        self.assertEqual(w.start_source_proxy({"asset":self.asset})["status"],"running")
        deadline=time.monotonic()+10
        while w.state()["source_proxy"]["status"]=="running" and time.monotonic()<deadline:
            time.sleep(.025)
        self.assertEqual(w.state()["source_proxy"]["status"],"ready")
        w.source_proxy_frame(self.asset,0)

    def test_cached_path_replacement_invalidates_open_verified_descriptor(self):
        self._ready()
        w=self.work
        target=w.source_proxy_session.cache
        previous=target.with_suffix(".old")
        target.rename(previous)
        target.write_bytes(previous.read_bytes())
        with self.assertRaisesRegex(StudioError,"changed"):
            w.source_proxy_frame(self.asset,1)
        self.assertEqual(w.state()["source_proxy"]["status"],"failed")
        self.assertIsNone(w.source_proxy_session.reader)
        self.assertTrue(w.source_frame(self.asset,1).startswith(b"\x89PNG"))

    def test_canonical_path_replacement_invalidates_open_verified_descriptor(self):
        self._ready()
        w=self.work
        with w.project() as p:
            target=p.asset_path(self.asset)
            previous=target.with_suffix(".old")
            target.rename(previous)
            target.write_bytes(previous.read_bytes())
        with self.assertRaisesRegex(StudioError,"canonical asset changed"):
            w.source_proxy_frame(self.asset,1)
        self.assertEqual(w.state()["source_proxy"]["status"],"failed")
        self.assertIsNone(w.source_proxy_session.reader)
        self.assertTrue(w.source_frame(self.asset,1).startswith(b"\x89PNG"))

    def test_active_child_does_not_hold_exact_slots_and_shutdown_reaps_it(self):
        w=self.work
        descendant_path=self.root/"owned-descendant.pid"
        slow_code=("import pathlib,subprocess,sys,time; "
                   "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)']); "
                   "pathlib.Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(120)")
        slow=[sys.executable,"-c",slow_code,str(descendant_path)]
        with patch.object(w.source_proxy_session,"_command",return_value=slow):
            w.start_source_proxy({"asset":self.asset})
        session=w.source_proxy_session
        process=session.proc
        self.assertIsNone(process.poll())
        deadline=time.monotonic()+3
        while not descendant_path.exists() and time.monotonic()<deadline: time.sleep(.025)
        descendant=int(descendant_path.read_text())
        if os.name=="posix": self.assertEqual(os.getpgid(descendant),process.pid)
        self.assertTrue(w.source_slot.acquire(blocking=False))
        w.source_slot.release()
        self.assertTrue(w.decode_slots.acquire(blocking=False))
        w.decode_slots.release()
        self.assertTrue(w.source_frame(self.asset,1).startswith(b"\x89PNG"))
        self.assertTrue(w.frame(1,1).startswith(b"\x89PNG"))
        store=Path(session.store.name)
        self.assertTrue(store.exists())
        w.close()
        self.assertIsNotNone(process.poll())
        self.assertFalse(store.exists())
        self.assertIsNone(session.snapshot())
        # Linux may briefly retain the killed orphan as a zombie until init reaps it.
        status=Path(f"/proc/{descendant}/status")
        if sys.platform.startswith("linux") and status.exists():
            try:
                fields=dict(line.split(":",1) for line in status.read_text().splitlines() if ":" in line)
            except FileNotFoundError:
                fields={}
            if fields: self.assertTrue(fields["State"].strip().startswith(("Z","X")),fields["State"])


    def test_build_token_cancels_only_current_group_and_cleans_partial_files(self):
        if os.name!="posix":
            # Other hosts do not advertise cancellation; no skipped qualification.
            with self.assertRaisesRegex(StudioError,"POSIX"):
                self.work.cancel_source_proxy({"asset":self.asset,"build":"0"*32})
            return
        w=self.work
        session=w.source_proxy_session
        with w.project() as p:
            state=p.state()
            before=p.render_rgbv(self.root/"before-cancel.rgbv")
        original=w.source_frame(self.asset,2)
        def blocked(_asset,target):
            code=("import pathlib,subprocess,sys,time; "
                  "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)']); "
                  "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); time.sleep(120)")
            return [sys.executable,"-c",code,str(target.parent/"partial")]
        def start():
            with patch.object(session,"_command",side_effect=blocked):
                status=w.start_source_proxy({"asset":self.asset})
            store=Path(session.store.name)
            deadline=time.monotonic()+3
            marker=store/"partial"
            while time.monotonic()<deadline:
                try: child=marker.read_text()
                except FileNotFoundError: child=""
                if child.isdigit():
                    return status,session.proc,session.waiter,store,int(child)
                time.sleep(.025)
            self.fail("source-proxy descendant did not report its PID")
        def cancel(status,process,waiter,store,child):
            outcome=w.cancel_source_proxy({"asset":self.asset,"build":status["build"]})
            self.assertEqual(outcome["status"],"cancelling")
            waiter.join(timeout=3)
            self.assertFalse(waiter.is_alive())
            self.assertIsNotNone(process.poll())
            self.assertFalse(store.exists())
            self.assertEqual(session.snapshot()["status"],"cancelled")
            self.assertIsNone(session.cache)
            statusfile=Path(f"/proc/{child}/status")
            try:
                fields=dict(line.split(":",1) for line in statusfile.read_text().splitlines() if ":" in line)
            except FileNotFoundError:
                fields={}
            if fields: self.assertTrue(fields["State"].strip().startswith(("Z","X")),fields["State"])
        started=start()
        with self.assertRaisesRegex(StudioError,"No matching"):
            w.cancel_source_proxy({"asset":"f"*64,"build":started[0]["build"]})
        with self.assertRaisesRegex(StudioError,"No matching"):
            w.cancel_source_proxy({"asset":self.asset,"build":"0"*32})
        self.assertIsNone(started[1].poll())
        self.assertEqual(w.source_frame(self.asset,2),original)
        cancel(*started)
        second=start()
        self.assertNotEqual(second[0]["build"],started[0]["build"])
        with self.assertRaisesRegex(StudioError,"No matching"):
            w.cancel_source_proxy({"asset":self.asset,"build":started[0]["build"]})
        self.assertIsNone(second[1].poll())
        cancel(*second)
        self.assertEqual(w.source_frame(self.asset,2),original)
        with w.project() as p:
            self.assertEqual(p.state(),state)
            after=p.render_rgbv(self.root/"after-cancel.rgbv")
        self.assertEqual(before["samples_sha256"],after["samples_sha256"])
        self.assertEqual((self.root/"before-cancel.rgbv").read_bytes(),(self.root/"after-cancel.rgbv").read_bytes())


if __name__=="__main__":
    unittest.main()
