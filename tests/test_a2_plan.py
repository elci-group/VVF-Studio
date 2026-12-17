"""Exact-sample qualification for the opt-in A2 sidecar and CLI."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from studio import Codec, Project, StudioError, Video
from studio_a2 import edit_plan, new_plan, render_mix
from studio_audio import RATE, audio_path, render_audio

CLI=Path(__file__).resolve().parents[1]/"studio_a2.py"


def pack(frames):
    return b"".join(struct.pack("<hh",*f) for f in frames)


def wav_data(path):
    with wave.open(str(path),"rb") as wav:
        assert (wav.getnchannels(),wav.getsampwidth(),wav.getframerate())==(2,2,RATE)
        return wav.readframes(wav.getnframes())


class A2Test(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.project=Project(self.root/"project",create=True)
        self.addCleanup(self.project.close)

    def media(self,name,colors,pairs,num=1,den=24,audio=True):
        count=len(colors)
        rgb=self.root/(name+".rgbv")
        rgb.write_bytes(Video(2,1,num,den,count).header()+b"".join(bytes((v,v+1,v+2))*2 for v in colors))
        pcm=self.root/(name+".pcm")
        if audio:
            # Independent floor endpoint calculation and explicit interleave.
            payload=b"".join(struct.pack("<hh",*p)*
                (((i+1)*num*48000)//den-(i*num*48000)//den) for i,p in enumerate(pairs))
            pcm.write_bytes(payload)
        return self.project.import_rgbv(rgb,pcm_path=pcm if audio else None)

    def append(self,asset,count):
        state=self.project.state()
        self.project.command({"op":"append","asset":asset,"in":0,"out":count},state["revision"],"base-"+str(state["revision"]))

    def fixture(self):
        base=self.media("base",[20,21,22,23],[(100,-200),(22000,-27000),(-23000,22000),(400,-500)])
        overlay=self.media("overlay",[80,81,82,83],[(1,2),(20000,-20000),(-20000,20000),(100,200)])
        self.append(base,4)
        return base,overlay

    def plan(self,overlay,at=1,start=1,stop=3):
        return edit_plan(self.project,new_plan(self.project,self.project.state()["revision"]),
                         {"op":"place","asset":overlay,"at":at,"in":start,"out":stop})

    def test_exact_saturating_mix_empty_passthrough_and_unchanged_project(self):
        _,overlay=self.fixture()
        state=self.project.state()
        original=self.root/"a1.wav"
        empty=self.root/"empty.wav"
        mixed=self.root/"mixed.wav"
        render_audio(self.project,state["graph"],original)
        receipt=render_mix(self.project,new_plan(self.project,1),empty)
        self.assertEqual(receipt["saturated_channel_samples"],0)
        self.assertEqual(empty.read_bytes(),original.read_bytes())
        plan=self.plan(overlay)
        stats=render_mix(self.project,plan,mixed)
        self.assertEqual(stats["samples"],8000)
        self.assertEqual(stats["saturated_channel_samples"],8000)
        expected=[(100,-200),(32767,-32768),(-32768,32767),(400,-500)]
        self.assertEqual(wav_data(mixed),pack(p for p in expected for _ in range(2000)))
        self.assertEqual(self.project.state(),state)
        again=self.root/"canonical-a1.wav"
        render_audio(self.project,state["graph"],again)
        self.assertEqual(again.read_bytes(),original.read_bytes())
        limited=self.root/"budget.wav"
        with patch("studio_a2.MAX_AUTH_BYTES",1),self.assertRaisesRegex(StudioError,"input budget"):
            render_mix(self.project,plan,limited)
        self.assertFalse(limited.exists())
        with self.assertRaises((StudioError,FileExistsError)):
            render_mix(self.project,plan,mixed)
        self.assertEqual(wav_data(mixed),pack(p for p in expected for _ in range(2000)))
        with self.assertRaisesRegex(StudioError,"invalid graph"):
            self.project.validate(dict(state["graph"],audio_tracks=plan["clips"]))

    def test_fractional_pad_and_cut_merge_are_exact(self):
        base=self.media("base",[20,21,22,23],[(1,1)]*4,num=1001,den=30000)
        overlay=self.media("overlay",[70,71,72,73],[(50,-51),(60,-61),(70,-71),(80,-81)],num=1001,den=30000)
        self.append(base,4)
        single=self.plan(overlay,at=1,start=0,stop=1)
        out=self.root/"fractional.wav"
        render_mix(self.project,single,out)
        # 29.97: t=1 is sample 1601, t=2 is 3203, source frame zero has 1601 samples.
        expected=[(1,1)]*1601+[(51,-50)]*1601+[(1,1)]*(6406-3202)
        self.assertEqual(wav_data(out),pack(expected))
        whole=self.plan(overlay,at=1,start=0,stop=3)
        split=edit_plan(self.project,whole,{"op":"split","clip":0,"at":2})
        self.assertEqual(split["clips"],[
            {"asset":overlay,"at":1,"in":0,"out":1},{"asset":overlay,"at":2,"in":1,"out":3}])
        first,second=self.root/"whole.wav",self.root/"split.wav"
        render_mix(self.project,whole,first)
        render_mix(self.project,split,second)
        self.assertEqual(first.read_bytes(),second.read_bytes())
        trimmed=edit_plan(self.project,split,{"op":"trim","clip":1,"in":2,"out":3})
        self.assertEqual(trimmed["clips"][1],{"asset":overlay,"at":2,"in":2,"out":3})
        moved=edit_plan(self.project,trimmed,{"op":"move","clip":1,"at":3})
        self.assertEqual(moved["clips"][1]["at"],3)
        removed=edit_plan(self.project,moved,{"op":"delete","clip":0})
        self.assertEqual(len(removed["clips"]),1)
        self.assertEqual(whole["clips"],[{"asset":overlay,"at":1,"in":0,"out":3}])

    def test_invalid_frozen_mutated_and_stale_sources_are_refused(self):
        _,overlay=self.fixture()
        plan=self.plan(overlay)
        stale=dict(plan,graph_sha256="0"*64)
        with self.assertRaisesRegex(StudioError,"different project snapshot"):
            render_mix(self.project,stale,self.root/"stale.wav")
        silent=self.media("silent",[4,5,6,7],[],audio=False)
        fractional=self.media("fractional",[10,11,12,13],[(1,1)]*4,num=1001,den=30000)
        bad_edits=[
            {"op":"place","asset":overlay,"at":0,"in":0,"out":2},
            {"op":"place","asset":overlay,"at":3,"in":0,"out":2},
            {"op":"place","asset":overlay,"at":0,"in":0,"out":6},
            {"op":"place","asset":silent,"at":0,"in":0,"out":1},
            {"op":"place","asset":fractional,"at":0,"in":0,"out":1},
            {"op":"place","asset":overlay,"at":True,"in":0,"out":1},
            {"op":"place","asset":overlay,"at":0,"in":0,"out":1,"channels":6},
            {"op":"split","clip":0,"at":1},
        ]
        for command in bad_edits:
            with self.subTest(command=command),self.assertRaises(StudioError):
                edit_plan(self.project,plan,command)
        path=audio_path(self.project,overlay)
        data=path.read_bytes()
        path.write_bytes(bytes([data[0]^1])+data[1:])  # Same length, wrong authenticated asset bytes.
        dest=self.root/"tampered.wav"
        with self.assertRaisesRegex(StudioError,"audio source hash mismatch"):
            render_mix(self.project,plan,dest)
        self.assertFalse(dest.exists())
        path.write_bytes(data)

        def concurrent(project,graph,dest):
            out=render_audio(project,graph,dest)
            rival=Project(project.root)
            try:
                rival.command({"op":"undo"},1,"concurrent")
            finally:
                rival.close()
            return out
        with patch("studio_a2.render_audio",concurrent), self.assertRaisesRegex(StudioError,"changed during mix"):
            render_mix(self.project,plan,dest)
        self.assertFalse(dest.exists())

    def test_standalone_cli_edits_and_renders_without_mutation(self):
        _,overlay=self.fixture()
        before=self.project.state()
        base=self.root/"base.json"
        placed=self.root/"placed.json"
        split=self.root/"split.json"
        wav=self.root/"cli.wav"

        def run(*args,ok=True):
            result=subprocess.run([sys.executable,str(CLI),str(self.project.root),*map(str,args)],
                                  capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0 if ok else 1,result.stderr)
            return result
        run("new",base,"--revision",1)
        saved=base.read_bytes()
        run("edit",base,placed,json.dumps({"op":"place","asset":overlay,"at":1,"in":1,"out":3}))
        run("edit",placed,split,json.dumps({"op":"split","clip":0,"at":2}))
        stats=json.loads(run("render",split,wav).stdout)
        self.assertEqual(stats["saturated_channel_samples"],8000)
        self.assertEqual(self.project.state(),before)
        self.assertEqual(base.read_bytes(),saved)
        run("new",base,"--revision",1,ok=False)
        run("render",split,wav,ok=False)
        self.assertEqual(base.read_bytes(),saved)
        self.assertEqual(wav_data(wav)[8000:8004],struct.pack("<hh",32767,-32768))

    @unittest.skipUnless(os.environ.get("VVF_STUDIO_TEST_VVF"),"Native tiled VVF CLI required")
    def test_native_picture_round_trip_and_default_delivery_audio_not_changed(self):
        _,overlay=self.fixture()
        native=Codec(os.environ["VVF_STUDIO_TEST_VVF"])
        out=self.root/"native.vvf"
        receipt=native.export(self.project,out)
        self.assertEqual(receipt["frames"],4)
        frozen=out.read_bytes()
        before=self.root/"before.rgbv"
        self.project.render_rgbv(before)
        mix=self.root/"experiment.wav"
        render_mix(self.project,self.plan(overlay),mix)
        after=self.root/"after.rgbv"
        self.project.render_rgbv(after)
        self.assertEqual(before.read_bytes(),after.read_bytes())
        self.assertEqual(out.read_bytes(),frozen)
        default=self.root/"standard-a1.wav"
        render_audio(self.project,self.project.state()["graph"],default)
        self.assertNotEqual(wav_data(mix),wav_data(default))


if __name__=="__main__":
    unittest.main()
