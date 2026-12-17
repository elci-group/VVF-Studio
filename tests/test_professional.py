"""Local projection, revision isolation, exact pixels, and delivery guardrails."""
import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
import zlib

from professional import Workspace, filename, load_collection, png_preview, compile_scene
from studio import Project, StudioError, Video, digest


class ProTests(unittest.TestCase):
    def test_collection(self):
        v=load_collection(goya=os.environ.get("GOYA_STUDIO_BIN"))
        self.assertEqual(set(v["nodes"]),{"library","edit","deliver","operations"})
        self.assertTrue(all(len(nodes)>28 for nodes in v["nodes"].values()))

    def test_goya_owns_proportional_layout_and_button_intent(self):
        scene = """@ontology fixture {
          @state { command: text = "" session; }
          @cell root { extent: (100,80,0);
            @cell panel { position: (10,20,0); extent: (80,40,0);
              @button different_id {
                position_p: (0.25,0.25,0); extent_p: (0.5,0.5,0);
                text: "https://local"; text-size-p: 0.5;
                @iden { label: "Append from fixture"; }
              }
            }
          }
          @interaction audition {
            id: "editorial.audition"; trigger: button.different_id.activate; class: D1;
            state { write command: text; } input { } set command = "append";
          }
        }"""
        goya = os.environ["GOYA_STUDIO_BIN"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "layout.gscene"
            p.write_text(scene)
            n = compile_scene(goya, p, 100, 80)[-1]
            self.assertEqual([n[k] for k in ("id", "action", "x", "y", "w", "h", "size", "text", "label")],
                ["different_id", "append", 30, 30, 40, 20, 10, "https://local", "Append from fixture"])
            for invalid in (
                scene.replace("button.different_id.activate", "button.missing.activate"),
                scene.replace("extent_p: (0.5,0.5,0)", "extent_p: (1,0.5,0)"),
                scene.replace("@cell panel", "@cell root"),
                scene.replace('set command = "append"', "set command = 42"),
                scene.replace('set command = "append"', 'set command = ""'),
            ):
                with self.subTest(invalid=invalid):
                    p.write_text(invalid)
                    with self.assertRaisesRegex(StudioError, "Goya refused"):
                        compile_scene(goya, p, 100, 80)

    def test_goya_binding_cannot_extend_studio_capabilities(self):
        import shutil
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            isolated = Path(d)
            shutil.copy(root / "collection.ggm.json", isolated)
            shutil.copytree(root / "scenes", isolated / "scenes")
            scene = isolated / "scenes/library.gscene"
            src = scene.read_text()
            modified = src.replace('set command = "append"', 'set command = "unsupported_host_action"')
            self.assertNotEqual(src, modified)
            scene.write_text(modified)
            with self.assertRaisesRegex(StudioError, "unknown capability"):
                load_collection(root=isolated, goya=os.environ["GOYA_STUDIO_BIN"])

    def test_trim_scene_cannot_dispatch_another_edit(self):
        import shutil
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            isolated = Path(d)
            shutil.copy(root / "collection.ggm.json", isolated)
            shutil.copytree(root / "scenes", isolated / "scenes")
            scene = isolated / "scenes/slip-dialog.gscene"
            original = scene.read_text()
            for command in ("trim_apply_slide", "delete"):
                scene.write_text(original.replace('set command = "trim_apply_slip"',
                                                f'set command = "{command}"'))
                with self.assertRaisesRegex(StudioError, "different host action"):
                    load_collection(root=isolated, goya=os.environ["GOYA_STUDIO_BIN"])

    def test_marker_scene_cannot_bind_non_marker_action(self):
        import shutil
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            isolated = Path(d)
            shutil.copy(root / "collection.ggm.json", isolated)
            shutil.copytree(root / "scenes", isolated / "scenes")
            scene = isolated / "scenes/marker-dialog.gscene"
            original = scene.read_text()
            for command in ("marker_remove", "delete"):
                scene.write_text(original.replace('set command = "marker_add"',
                                                f'set command = "{command}"'))
                with self.assertRaisesRegex(StudioError, "invalid control or capability"):
                    load_collection(root=isolated, goya=os.environ["GOYA_STUDIO_BIN"])

    def test_keyboard_scene_cannot_duplicate_a_key_or_expand_scope(self):
        import shutil
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            isolated = Path(d)
            shutil.copy(root / "collection.ggm.json", isolated)
            shutil.copytree(root / "scenes", isolated / "scenes")
            scene = isolated / "scenes/keyboard-dialog.gscene"
            original = scene.read_text()
            for old, new, error in (
                ('label: "ArrowLeft"', 'label: "ArrowRight"', "duplicate Studio shortcut"),
                ('label: "ArrowLeft"', 'label: "Ctrl+Anything"', "Invalid or duplicate"),
                ('set command = "source_previous"', 'set command = "render"', "Invalid shortcut capability"),
                ('set command = "clip_focus_left"', 'set command = "trim_begin"', "Invalid shortcut capability"),
            ):
                with self.subTest(new=new):
                    scene.write_text(original.replace(old, new, 1))
                    with self.assertRaisesRegex(StudioError, error):
                        load_collection(root=isolated, goya=os.environ["GOYA_STUDIO_BIN"])

    def test_path_policy(self):
        for q in ('../../master.vvf','file:///v.vvf','/v.vvf','x.vvf\n','x..vvf','.bin','a/b.vvf'):
            with self.assertRaises(StudioError): filename(q)
        self.assertEqual(filename("Final Master-N0.vvf"),"Final Master-N0.vvf")

    def test_display_pixels_not_export_transform(self):
        v=Video(3,2,1,24,1)
        data=bytes(range(18))
        png=png_preview(v,data,limit=2)
        self.assertEqual(struct.unpack(">2I",png[16:24]),(2,1))
        n=int.from_bytes(png[33:37],"big")
        self.assertEqual(zlib.decompress(png[41:41+n]),b"\0"+data[:3]+data[6:9])

    def test_stale_revisions_and_retry(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            p=Project(root/"work",create=True)
            s=root/"f.rgbv"; s.write_bytes(Video(1,1,1,24,4).header()+bytes(range(12)))
            a=p.import_rgbv(s)
            p.close()
            w=Workspace(root/"work")
            cmd={"command":{"op":"append","asset":a,"in":0,"out":4},"revision":0,"id":"o"}
            self.assertEqual(w.edit(cmd)["revision"],1)
            self.assertTrue(w.edit(cmd)["replayed"])
            with self.assertRaisesRegex(StudioError,"stale"):
                w.edit(dict(cmd,id="different"))
            self.assertTrue(w.frame(1,0).startswith(b"\x89PNG"))
            self.assertEqual(w.state()["frames"],4)
            w.edit({"command":{"op":"undo"},"revision":1,"id":"u"})
            with self.assertRaisesRegex(StudioError,"stale"): w.frame(1,0)
            self.assertEqual(w.state()["frames"],0)
            self.assertTrue(w.state()["redo"])

    @unittest.skipUnless(os.getenv("VVF_STUDIO_TEST_VVF"),"real VVF encoder required")
    def test_export_pins_revision_and_refuses_collision(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); p=Project(root/"work",create=True)
            s=root/"f.rgbv"; s.write_bytes(Video(8,8,1,24,4).header()+bytes(8*8*3*4))
            a=p.import_rgbv(s)
            p.command({"op":"append","asset":a,"in":0,"out":4},0,"o");p.close()
            w=Workspace(root/"work",os.environ["VVF_STUDIO_TEST_VVF"])
            ident=w.export("Rendered.vvf",1)
            w.edit({"command":{"op":"undo"},"revision":1,"id":"u"})
            end=time.monotonic()+30
            while w.jobs[ident]["status"]=="running" and time.monotonic()<end: time.sleep(.05)
            j=w.jobs[ident]
            self.assertEqual(j["status"],"verified",j)
            self.assertEqual(j["receipt"]["revision"],1)
            self.assertEqual(j["receipt"]["frames"],4)
            self.assertEqual(j["receipt"]["output_sha256"],digest(w.output/"Rendered.vvf"))
            w.edit({"command":{"op":"redo"},"revision":2,"id":"r"})
            with self.assertRaisesRegex(StudioError,"already exists"):w.export("Rendered.vvf",3)

if __name__=="__main__":unittest.main()
