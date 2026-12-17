import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import random
import tempfile
from time import perf_counter_ns

from studio_playback import TimelinePlayback
from studio_gbr_preview import prepare_preview, preview_batches
from test_gbr_preview import make_project

def measure(name,frames,root,vvf,w,h):
    proj,asset=make_project(root,frames,vvf,width=w,height=h,codec=True)
    try:
        # Exercise a real trim and a picture-only overlay through the edit graph.
        proj.command({"op":"trim","clip":0,"in":2,"out":len(frames)-1},1,"trim")
        proj.command({"op":"place","asset":asset,"in":1,"out":3,"track":1,"at":3},2,"overlay")
        before=proj.state(); playback=TimelinePlayback(proj); n=playback.count
        def collect(b): return [f for _,group in b for f in group]
        start=perf_counter_ns()
        canonical=collect(playback.batches(0,n))
        raw_cache_build_ns=perf_counter_ns()-start
        iterations=8
        start=perf_counter_ns()
        for _ in range(iterations):
            assert collect(playback.batches(0,n))==canonical
        native_ns=perf_counter_ns()-start
        start=perf_counter_ns()
        cache=tuple(canonical)
        for _ in range(iterations):
            assert [f for f in cache]==canonical
        raw_cache_reuse_ns=perf_counter_ns()-start
        start=perf_counter_ns()
        prepared,report=prepare_preview(playback,0,n,gbr_opt_in=True)
        prep_ns=perf_counter_ns()-start
        hits=0;start=perf_counter_ns()
        for _ in range(iterations):
            hit,batch=preview_batches(playback,0,n,prepared=prepared,gbr_opt_in=True)
            hits+=hit
            assert collect(batch)==canonical
        reuse_ns=perf_counter_ns()-start
        assert proj.state()==before
        return {"fixture":name,"frames":n,"native_input_bytes":proj.asset_path(asset).stat().st_size,
                "repeated_previews":iterations,"native_repeated_ns":native_ns,
                "raw_cache_sample_bytes":sum(map(len,canonical)),"raw_cache_build_ns":raw_cache_build_ns,
                "raw_cache_reuse_ns":raw_cache_reuse_ns,"gbr_prepare_all_in_ns":prep_ns,
                "gbr_reuse_ns":reuse_ns,"gbr_all_in_ns":prep_ns+reuse_ns,"gbr_hits":hits,"proof":asdict(report),
                "rgb_preview_exact":True,"edit_graph_unchanged":True}
    finally: proj.close()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--vvf",required=True); p.add_argument("--out",type=Path,default=Path("benchmark.json"))
    args=p.parse_args()
    cores=None
    if hasattr(os,"sched_getaffinity"):
        try:
            cores=[min(os.sched_getaffinity(0))]
            os.sched_setaffinity(0,set(cores))
        except OSError: cores=None
    w,h,n=160,90,12
    rows=[bytes(byte for x in range(w) for byte in ((x+i)%256,x%256,16))*h for i in range(n)]
    rng=random.Random(8081)
    mixed=list(rows); mixed[3]=rng.randbytes(w*h*3)
    with tempfile.TemporaryDirectory() as parent:
        root=Path(parent)
        for k in ("rows","mixed"): (root/k).mkdir()
        trials=[measure(name,fixture,root/name,args.vvf,w,h) for name,fixture in (("rows",rows),("mixed",mixed))]
    result={"execution":"native Studio/VVF; single process, no external model or GPU",
            "constraint":"single CPU affinity" if cores else "unconstrained; low-end proxy not measured",
            "logical_core_affinity":cores,"synthetic_fixtures_only":True,"trials":trials}
    args.out.write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))
