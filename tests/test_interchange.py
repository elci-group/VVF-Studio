import json
from pathlib import Path
import tempfile
import unittest

from studio import Project, StudioError, Video
from studio_interchange import export_timeline


class OpenTimelineIOExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = Project(self.root/"edit",create=True)
        self.addCleanup(self.project.close)
        paths = []
        for i in range(2):
            path = self.root/f"camera-{i}.rgbv"
            path.write_bytes(Video(2,1,1001,24000,8).header()+bytes((i+1,))*48)
            paths.append(path)
        # 48 kHz stereo s16, 2002 PCM samples per frame at 24000/1001 fps.
        audio = self.root/"linked.pcm"
        audio.write_bytes(bytes(8*2002*4))
        self.a = self.project.import_rgbv(paths[0], pcm_path=audio)
        self.b = self.project.import_rgbv(paths[1])
        for command in [
            {"op":"append","asset":self.a,"in":1,"out":4},
            {"op":"append","asset":self.b,"in":0,"out":2},
            {"op":"place","asset":self.b,"in":2,"out":4,"track":2,"at":2},
        ]:
            rev = self.project.state()["revision"]
            self.project.command(command,rev,f"fixture-{rev}")
        self.destination=self.root/"cuts.otio"

    @staticmethod
    def ranges(track):
        return [(c["OTIO_SCHEMA"],c["source_range"]["start_time"]["value"],
                 c["source_range"]["duration"]["value"]) for c in track["children"]]

    def test_exact_placements_rational_rate_and_linked_audio_track(self):
        before=self.project.state()
        report=export_timeline(self.project,self.destination)
        payload=json.loads(self.destination.read_text())
        v1,v3,a1=payload["tracks"]["children"]
        self.assertEqual([(t["name"],t["kind"]) for t in (v1,v3,a1)],
                         [("V1","Video"),("V3","Video"),("A1","Audio")])
        self.assertEqual(self.ranges(v1),[("Clip.2",1,3),("Clip.2",0,2)])
        self.assertEqual(self.ranges(v3),[("Gap.1",0,2),("Clip.2",2,2),("Gap.1",0,1)])
        self.assertEqual(self.ranges(a1),[("Clip.2",1,3),("Gap.1",0,2)])
        self.assertEqual(payload["metadata"]["studio"]["timebase_num"],1001)
        self.assertEqual(payload["metadata"]["studio"]["timebase_den"],24000)
        self.assertEqual(report["frames"],5)
        self.assertEqual(report["revision"],before["revision"])
        self.assertEqual(len(report["unlinked_media"]),3)
        self.assertEqual(self.project.state(),before)

    def test_operator_relink_map_is_explicit_and_never_treated_as_verified(self):
        mov=self.root/"my camera.mov"
        mov.write_bytes(b"fixture path; the OTIO exporter does not decode mapped sources")
        manifest=self.root/"map.json"
        manifest.write_text(json.dumps({self.a:{"video":mov.name}}))
        report=export_timeline(self.project,self.destination,manifest)
        self.assertFalse(report["mapped_sources_verified"])
        payload=json.loads(self.destination.read_text())
        ref=payload["tracks"]["children"][0]["children"][0]["media_references"]["DEFAULT_MEDIA"]
        self.assertEqual(ref["target_url"],mov.as_uri())
        self.assertEqual(ref["OTIO_SCHEMA"],"ExternalReference.1")
        self.assertEqual(len(report["unlinked_media"]),2)
        original=self.destination.read_bytes()
        with self.assertRaises(FileExistsError):
            export_timeline(self.project,self.destination)
        self.assertEqual(self.destination.read_bytes(),original)

    def test_refuses_unknown_map_ids_without_an_output(self):
        clip=self.root/"x.mov"; clip.touch()
        manifest=self.root/"map.json"
        manifest.write_text(json.dumps({"not-an-asset":{"video":clip.name}}))
        with self.assertRaisesRegex(StudioError,"unknown asset"):
            export_timeline(self.project,self.destination,manifest)
        self.assertFalse(self.destination.exists())


if __name__=="__main__":
    unittest.main()
