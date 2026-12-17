"""Transactional experimental V3 markers: opt-in, compatibility and exact media."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest

from studio import Codec, Project, StudioError, Video
from studio_interchange import export_timeline
from studio_marker_metadata import marker_digest
from studio_recovery import checkpoint, recover

CLI=Path(__file__).resolve().parents[1]/"studio.py"


def independently_digest(markers):
    return hashlib.sha256(json.dumps(markers,separators=(",",":"),sort_keys=True).encode()).hexdigest()


class NativeMarkersTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.project=Project(self.root/"project",create=True,marker_schema=True)
        self.addCleanup(self.project.close)
        self.source=self.root/"source.rgbv"
        self.source.write_bytes(Video(2,1,1001,30000,12).header()+
                                b"".join(bytes((40+i,80+i,120+i))*2 for i in range(12)))
        self.source_pcm=self.root/"source.pcm"
        self.source_pcm.write_bytes(b"".join(struct.pack("<hh",100+i,-100-i)*
            ((((i+1)*1001*48000)//30000)-((i*1001*48000)//30000)) for i in range(12)))
        self.asset=self.project.import_rgbv(self.source,pcm_path=self.source_pcm)
        self.command("append",asset=self.asset,**{"in":0,"out":8})
        self.command("place",asset=self.asset,track=1,at=10,**{"in":2,"out":4})

    def command(self,op,**fields):
        revision=self.project.state()["revision"]
        return self.project.command({"op":op,**fields},revision,"action-"+str(revision))

    def marker(self,ident,frame,label="Slate",kind="cue"):
        return {"id":ident,"frame":frame,"label":label,"kind":kind}

    def set_markers(self,items):
        old=self.project.state()["graph"].get("markers",[])
        return self.command("set-markers",before_sha256=independently_digest(old),markers=items)

    def test_program_anchors_and_full_list_revision_guard(self):
        a,b=self.marker("a",0),self.marker("b",11,"Credits","chapter")
        request={"op":"set-markers","before_sha256":independently_digest([]),"markers":[a,b]}
        original=self.project.command(request,2,"marker-retry")
        self.assertEqual(self.project.command(request,2,"marker-retry"),
                         {"revision":original["revision"],"replayed":True})
        with self.assertRaisesRegex(StudioError,"reused with changed payload"):
            self.project.command(dict(request,markers=[a]),2,"marker-retry")
        state=self.project.state()
        with self.assertRaisesRegex(StudioError,"no changes"):
            self.set_markers([a,b])
        self.assertEqual(self.project.schema_version,3)
        self.assertEqual(state["graph"]["markers"],[a,b])
        self.assertEqual(marker_digest([a,b]),independently_digest([a,b]))
        with self.assertRaisesRegex(StudioError,"stale full marker list"):
            self.command("set-markers",before_sha256=independently_digest([]),markers=[])
        with self.assertRaisesRegex(StudioError,"stale revision"):
            self.project.command({"op":"set-markers","before_sha256":marker_digest([a,b]),"markers":[]},
                                 2,"old-revision")
        for bad in [[a,b,self.marker("outside",12)],[b,a],[a,a],[self.marker("bad",True)],
                    [self.marker("bad",1,"control\ncharacter")]]:
            with self.subTest(bad=bad),self.assertRaises(StudioError):
                self.set_markers(bad)
            self.assertEqual(self.project.state(),state)
        self.command("insert-range",asset=self.asset,at=3,**{"in":2,"out":4})
        rippled=self.project.state()
        self.assertEqual(rippled["graph"]["markers"],[a,b])
        self.assertEqual(rippled["graph"]["layers"][0]["at"],12)
        with self.assertRaisesRegex(StudioError,"move or remove"):
            self.command("delete-layer",layer=0)  # 10-frame V1 would orphan frame 11.
        self.assertEqual(self.project.state(),rippled)
        self.set_markers([a])
        self.command("delete-layer",layer=0)
        self.assertEqual(self.project.state()["graph"]["markers"],[a])
        self.command("undo")
        self.command("undo")
        self.assertEqual(self.project.state()["graph"],rippled["graph"])
        self.command("redo")
        self.command("redo")
        self.assertEqual(self.project.state()["graph"]["markers"],[a])
        reopened=Project(self.project.root)
        try:
            self.assertEqual(reopened.state(),self.project.state())
        finally:
            reopened.close()

    def test_checkpoint_restore_and_history_include_native_markers(self):
        first=self.marker("first",1)
        second=self.marker("second",10,"Camera","comment")
        self.set_markers([first])
        self.set_markers([first,second])
        snap=self.project.state()
        save=self.root/"markers.checkpoint"
        receipt=checkpoint(self.project,save)
        self.assertEqual(receipt["schema_version"],3)
        restored_root=self.root/"restored"
        self.assertEqual(recover(self.project.assets,save,restored_root)["schema_version"],3)
        restored=Project(restored_root)
        try:
            self.assertEqual(restored.state(),snap)
            restored.command({"op":"undo"},snap["revision"],"restore-undo")
            undone=restored.state()
            self.assertEqual(undone["graph"]["markers"],[first])
            restored.command({"op":"redo"},undone["revision"],"restore-redo")
            self.assertEqual(restored.state()["graph"]["markers"],[first,second])
        finally:
            restored.close()
        self.assertEqual(self.project.state(),snap)

    def test_crash_and_corrupt_history_fail_closed(self):
        self.set_markers([self.marker("stable",2)])
        state=self.project.state()
        crash_code = (
            "import json,os,sys; from studio import Project; p=Project(sys.argv[1]); "
            "s=p.state(); s['graph']['markers'][0]['frame']=5; "
            "p.db.execute('BEGIN IMMEDIATE'); "
            "p.db.execute('UPDATE states SET graph=? WHERE pos=?',(json.dumps(s['graph']),s['cursor'])); "
            "p.db.execute('UPDATE meta SET revision=999'); os._exit(73)"
        )
        crash=subprocess.run([sys.executable,"-c",crash_code,str(self.project.root)],
                             cwd=CLI.parent,capture_output=True,text=True,timeout=10)
        self.assertEqual(crash.returncode,73,crash.stderr)
        reopened=Project(self.project.root)
        try:
            self.assertEqual(reopened.state(),state)
        finally:
            reopened.close()
        cursor=state["cursor"]-1
        old=self.project.db.execute("SELECT graph FROM states WHERE pos=?",(cursor,)).fetchone()[0]
        bad=dict(json.loads(old),markers=[self.marker("outside",99)])
        self.project.db.execute("UPDATE states SET graph=? WHERE pos=?",(json.dumps(bad),cursor))
        try:
            with self.assertRaisesRegex(StudioError,"outside timeline"):
                self.command("undo")
            self.assertEqual(self.project.state(),state)
        finally:
            self.project.db.execute("UPDATE states SET graph=? WHERE pos=?",(old,cursor))

    def test_existing_v1_v2_defaults_and_marker_cli_snapshots(self):
        ordinary=Project(self.root/"ordinary",create=True)
        try:
            self.assertEqual(ordinary.schema_version,2)
            self.assertEqual(ordinary.state(),{"revision":0,"cursor":0,"graph":{"clips":[]}})
            with self.assertRaisesRegex(StudioError,"explicitly created V3"):
                ordinary.command({"op":"set-markers","before_sha256":marker_digest([]),"markers":[]},0,"bad")
        finally:
            ordinary.close()
        # A V1 file has no lineage table or marker and retains its prior shape.
        legacy_root=self.root/"legacy"
        legacy_root.mkdir()
        with sqlite3.connect(legacy_root/"project.sqlite3") as db:
            db.executescript("""
                CREATE TABLE meta(schema_version INTEGER NOT NULL,revision INTEGER NOT NULL,cursor INTEGER NOT NULL);
                CREATE TABLE states(pos INTEGER PRIMARY KEY,graph TEXT NOT NULL);
                INSERT INTO meta VALUES(1,0,0);
                INSERT INTO states VALUES(0,'{"clips":[]}');
            """)
        legacy=Project(legacy_root)
        try:
            self.assertEqual(legacy.schema_version,1)
            self.assertEqual(legacy.state()["graph"],{"clips":[]})
        finally:
            legacy.close()

        new=self.root/"cli-new"
        out=subprocess.run([sys.executable,str(CLI),str(new),"init","--timeline-markers"],
                           capture_output=True,text=True,timeout=10,check=True)
        self.assertEqual(json.loads(out.stdout)["graph"],{"clips":[]})
        out=subprocess.run([sys.executable,str(CLI),str(new),"markers"],
                           capture_output=True,text=True,timeout=10,check=True)
        self.assertEqual(json.loads(out.stdout),{"enabled":True,"revision":0,
                                               "markers":[],"before_sha256":marker_digest([])})
        enabled=Project(new)
        try:
            self.assertEqual(enabled.schema_version,3)
        finally:
            enabled.close()

    def test_otio_refusal_preservation_and_ordinary_otio_behavior(self):
        unmarked=self.root/"unmarked.otio"
        export_timeline(self.project,unmarked)
        self.assertTrue(unmarked.is_file())
        markers=[self.marker("keep",7),self.marker("tail",11)]
        self.set_markers(markers)
        attempted=self.root/"marked.otio"
        with self.assertRaisesRegex(StudioError,"refuses native timeline markers"):
            export_timeline(self.project,attempted)
        self.assertFalse(attempted.exists())
        state=self.project.state()
        replacement=copy.deepcopy(state["graph"])
        del replacement["markers"]
        replacement["clips"][0]["in"]=1
        fields={"replace_existing":True,"source_sha256":"0"*64,"plan_sha256":"1"*64}
        self.command("conform-otio",graph=replacement,**fields)
        self.assertEqual(self.project.state()["graph"]["markers"],markers)
        conform=self.project.state()
        with self.assertRaisesRegex(StudioError,"outside timeline"):
            self.command("conform-otio",graph={"clips":replacement["clips"]},**fields)
        self.assertEqual(self.project.state(),conform)
        with self.assertRaisesRegex(StudioError,"cannot supply native markers"):
            self.command("conform-otio",graph=dict(replacement,markers=[]),**fields)

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"),"Native tiled VVF CLI required")
    def test_exact_vvf_and_pcm_master_from_marked_project(self):
        from studio_delivery import export_master
        import wave
        import zipfile
        codec=Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        expected=self.root/"expected.rgbv"
        self.project.render_rgbv(expected)
        self.set_markers([self.marker("timing",3)])
        source_rgb=self.source.read_bytes()
        source_pcm=self.source_pcm.read_bytes()
        receipt=codec.export(self.project,self.root/"exact.vvf")
        self.assertEqual(receipt["frames"],12)
        decoded=self.root/"decoded.rgbv"
        codec.run("decode",self.root/"exact.vvf","-o",decoded,"--decode-n",0)
        self.assertEqual(expected.read_bytes(),decoded.read_bytes())
        zip_path=self.root/"exact-master.zip"
        export_master(self.project,codec,zip_path)
        with zipfile.ZipFile(zip_path) as package:
            package.extractall(self.root/"master")
        wav_path=next((self.root/"master").glob("*.wav"))
        with wave.open(str(wav_path),"rb") as wav:
            samples=wav.readframes(wav.getnframes())
        a1_count=8*1001*48000//30000
        full_count=12*1001*48000//30000
        self.assertEqual(samples,source_pcm[:4*a1_count]+bytes(4*(full_count-a1_count)))
        self.assertEqual(self.source.read_bytes(),source_rgb)
        self.assertEqual(self.source_pcm.read_bytes(),source_pcm)
        self.assertEqual(self.project.state()["graph"]["markers"],[self.marker("timing",3)])


if __name__=="__main__":
    unittest.main()
