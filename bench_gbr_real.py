"""Bounded two-frame Studio/GBR review on an existing normalized RGB8 fixture."""
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from studio import Project, inspect_file, HEADER
from studio_playback import TimelinePlayback
from studio_gbr_preview import prepare_preview, preview_batches, _execute, _propose

def sha(data):
    return hashlib.sha256(data).hexdigest()

def timed(f):
    t=perf_counter_ns()
    v=f()
    return v,perf_counter_ns()-t

def run(source, vvf, out):
    cores=sorted(os.sched_getaffinity(0)); os.sched_setaffinity(0,{cores[0]})
    source=source.resolve()
    db=source/"edit/project.sqlite3"
    with TemporaryDirectory(prefix="gbr-real-private-",dir=source.parent) as work:
        root=Path(work); assets=root/"assets"; assets.mkdir()
        src=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)
        dst=sqlite3.connect(root/"project.sqlite3")
        try: src.backup(dst)
        finally: src.close();dst.close()
        for file in (source/"edit/assets").glob("*.vvf"):
            # Use an isolated byte copy so parent inode stamps stay untouched.
            shutil.copyfile(file,assets/file.name)
        project=Project(root,vvf=vvf)
        try:
            playback=TimelinePlayback(project)
            assert playback.video.width==3840 and playback.video.height==2160
            assert len(playback.spans)==1 and playback.spans[0][:2]==(0,playback.count)
            assert playback.spans[0][3]==0, playback.spans
            def native():
                return tuple(frame for _,group in playback.batches(0,2,batch=1) for frame in group)
            control, native_ms=timed(native)
            raw_cache, cache_ms=timed(native)
            calc_ms=0
            for _ in range(2):
                copied,ns=timed(lambda:tuple(f for f in raw_cache)); calc_ms+=ns
                assert copied==control
            assert raw_cache==control
            oracle=source/"highway.rgbv"
            meta=inspect_file(oracle)
            assert meta.frame_bytes==playback.video.frame_bytes
            with oracle.open("rb") as f:
                f.seek(HEADER.size)
                for index, frame in enumerate(control):
                    assert f.read(meta.frame_bytes)==frame, index
            (proof,report),prepare_ns=timed(lambda:prepare_preview(playback,0,2,gbr_opt_in=True))
            selected=[]
            elapsed=0
            for _ in range(2):
                def use():
                    used, batches=preview_batches(playback,0,2,prepared=proof,gbr_opt_in=True,batch=1)
                    return used,tuple(f for _, group in batches for f in group)
                (used, result), ns=timed(use); elapsed+=ns
                selected.append(used)
                assert result==control
            bc=playback.video.width*3
            per_frame=[]
            for i, frame in enumerate(control):
                (one, verdict),ns=timed(lambda:prepare_preview(playback,i,i+1,gbr_opt_in=True))
                def rejection():
                    return frame[:bc] != frame[bc:bc*2]
                def existing():
                    return frame!=_execute(_propose(frame,playback.video.width,playback.video.height),
                                           playback.video.width,playback.video.height)
                a,na=timed(lambda:sum(rejection() for _ in range(20)))
                b,nb=timed(lambda:sum(existing() for _ in range(20)))
                assert a==b==20
                per_frame.append({"frame":i,"paired_RGB8_sha256":sha(frame),"engine_proof_ns":ns,
                    "engine_report":asdict(verdict),"two_row_rejection_check_bytes_upper_bound":2*bc,
                    "post_decode_20_repeat_two_row_witness_ns":na,"post_decode_20_repeat_full_candidate_ns":nb})
            native2, native2_ns=timed(native)
            assert native2==control
            receipt={"fixture":"UVG-VCM Highway real footage","source_pixel_scope":"fixed VVF encoded from normalized RGB8; not YUV or sensor original",
                "picture_dimensions":[3840,2160],"timeline_indices":[0,1],"n0_rgb8_oracle_exact":True,
                "logical_cpu":cores[0],"native_reference_two_pass_ns":native_ms+native2_ns,
                "native_each_ns":[native_ms,native2_ns],"raster_cache_payload_bytes":sum(map(len,raw_cache)),
                "raster_cache_build_ns":cache_ms,"raster_cache_two_reads_ns":calc_ms,"raster_cache_all_in_ns":cache_ms+calc_ms,
                "gbr_window_prepare_ns":prepare_ns,"gbr_window_proof":asdict(report),"gbr_uses":selected,
                "gbr_fallback_two_reads_ns":elapsed,"gbr_all_in_ns":prepare_ns+elapsed,
                "per_frame_independent_admission_and_rejection":per_frame}
            out.write_text(json.dumps(receipt,indent=2)+"\n")
        finally: project.close()

if __name__=="__main__":
    run(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]))
