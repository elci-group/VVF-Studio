"""Measure exact cached A1 windows against an independent synthetic PCM oracle."""
import argparse
import json
from pathlib import Path
import statistics
import struct
import tempfile
from time import perf_counter

from studio import Project, Video
from studio_waveform import timeline_waveform
from studio_waveform_cache import WaveformCache

FRAME_SAMPLES = 2000  # 48 kHz on a 24 fps fixture.
PERIOD = 65521
WIDE, NEARBY = ((160,640,320),(172,652,307))


def oracle(template, window):
    start, end, bins = window
    lo, length = start*FRAME_SAMPLES, (end-start)*FRAME_SAMPLES
    points=[]
    for i in range(bins):
        a,b = lo+i*length//bins,lo+(i+1)*length//bins
        left,right = zip(*(template[j%len(template)] for j in range(a,b)))
        points.append({"start_sample":a,"end_sample":b,"left":[min(left),max(left)],
                       "right":[min(right),max(right)]})
    return points


def run(repeats):
    if not 1<=repeats<=9:
        raise ValueError("use 1–9 repetitions")
    samples = [(i*97%59101-29550, i*613%59051-29525) for i in range(PERIOD)]
    precomputed = {w:oracle(samples,w) for w in (WIDE,NEARBY)}
    stats = {kind:[] for kind in ("uncached","cold_cache","repeat","overlap")}
    with tempfile.TemporaryDirectory(prefix="vvf-wave-peak-bench-") as workdir:
        home=Path(workdir)
        picture, sound=home/"picture.rgbv",home/"fixture.pcm"
        video=Video(1,1,1,24,1440)
        picture.write_bytes(video.header()+bytes((20,30,40))*video.count)
        cycle=b"".join(struct.pack("<hh",*x) for x in samples)
        cycles,tail=divmod(video.count*FRAME_SAMPLES,PERIOD)
        with sound.open("wb") as target:
            for _ in range(cycles): target.write(cycle)
            target.write(cycle[:4*tail])
        p=Project(home/"timeline",create=True)
        try:
            asset=p.import_rgbv(picture,pcm_path=sound)
            p.command({"op":"append","asset":asset,"in":0,"out":video.count},0,"bench")
            for _ in range(repeats):
                cache=WaveformCache()
                for kind, window, store in (
                    ("uncached",WIDE,None),("cold_cache",WIDE,cache),("repeat",WIDE,cache),
                    ("overlap",NEARBY,cache),
                ):
                    t=perf_counter()
                    report=timeline_waveform(p,1,*window,cache=store)
                    ms=(perf_counter()-t)*1000
                    if report["points"]!=precomputed[window]:
                        raise AssertionError(f"{kind} differs from independent PCM oracle")
                    stats[kind].append({"ms":ms, "pcm_bytes_read":report["pcm_bytes_read"],
                                        **report.get("cache",{})})
        finally:
            p.close()
    return {"fixture":"60 s synthetic stereo, 48 kHz, 24 fps; timed local waveform stages only",
            "notes":"cold is empty application cache, not an eviction of the host filesystem cache; exact PCM oracle outside timing",
            "windows":{"wide":WIDE,"nearby":NEARBY},
            "results":{k:{"median_ms":round(statistics.median(x["ms"] for x in rows),3),
                           "pcm_bytes_read":rows[-1]["pcm_bytes_read"],
                           "hit_blocks":rows[-1].get("hit_blocks",0),
                           "peak_payload_bytes":max(x.get("payload_bytes",0) for x in rows),
                           "peak_retained_bytes_estimate":max(x.get("retained_bytes_estimate",0) for x in rows)}
                       for k,rows in stats.items()}}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repeats",type=int,default=3)
    print(json.dumps(run(cli.parse_args().repeats),indent=2))
