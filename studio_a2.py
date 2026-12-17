"""Experimental, explicit A2 edit-plan CLI and exact 48 kHz stereo mix.

The versioned, immutable sidecar binds to a revision and canonical graph
hash, but never writes project edits or changes Studio's A1-only preview,
delivery, waveform or OTIO contract. This is not a second track in the
normal editor. Audio sources are existing Studio-linked local s16le stereo
PCM; no new media decoder or channel-layout coercion is involved.

A2 clip intervals are half-open in the unchanged project timebase and
never overlap. Source and target sample endpoints use floor conversion,
with the same at-most-one-sample pad/truncate policy as linked A1. Touching
intervals with contiguous source on the same asset are coalesced, so
splitting a clip alone does not change the result at fractional rates.
Mix is L+L, R+R, saturated once to [-32768,32767], with no gain/AGC.
"""
import argparse
from array import array
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import wave

from studio import Project, StudioError, bounded_json, index, publish, require
from studio_audio import DOMAIN, SAMPLE_BYTES, CHANNELS, RATE, audio_path, frame_to_sample, render_audio

SCHEMA = "vvf-studio.a2-plan/1"
MAX_PLAN_BYTES = 256 * 1024
MAX_CLIPS = 1024
MAX_AUTH_BYTES = 2 * 1024**3
CHUNK_SAMPLES = 16_384


def _fingerprint(graph):
    return hashlib.sha256(bounded_json(graph).encode("utf-8")).hexdigest()


def new_plan(project, revision):
    snap = project.state()
    require(snap["revision"] == index(revision,"revision"), "stale A2 revision")
    fmt, duration = project.validate(snap["graph"])
    require(fmt is not None and duration > 0, "A2 needs a nonempty timeline")
    return {"schema":SCHEMA,"revision":revision,"graph_sha256":_fingerprint(snap["graph"]),"clips":[]}


def _verify_plan(project, plan):
    require(isinstance(plan,dict) and set(plan)=={"schema","revision","graph_sha256","clips"}
            and plan["schema"]==SCHEMA, "unsupported A2 plan")
    revision = index(plan["revision"],"A2 revision")
    snap = project.state()
    require(snap["revision"]==revision and _fingerprint(snap["graph"])==plan["graph_sha256"],
            "stale A2 plan or different project snapshot")
    fmt,duration = project.validate(snap["graph"])
    require(fmt is not None and duration > 0, "A2 needs a nonempty timeline")
    num,den = fmt[2:]
    clips = plan["clips"]
    require(isinstance(clips,list) and len(clips)<=MAX_CLIPS, "A2 clip quota exceeded")
    end = 0
    sources = {}
    for c in clips:
        require(isinstance(c,dict) and set(c)=={"asset","at","in","out"}, "invalid A2 clip")
        identity = c["asset"]
        if not isinstance(identity,str) or identity not in sources:
            asset = project.asset(identity)
            require((asset.num,asset.den)==(num,den), "A2 source timebase must match timeline")
            video,pcm = project.asset_path(identity),audio_path(project,identity)
            require(pcm is not None, "A2 source has no linked local stereo PCM")
            require(pcm.stat().st_size==frame_to_sample(asset.count,num,den)*SAMPLE_BYTES,
                    "A2 PCM source length mismatch")
            sources[identity]=(asset,video,pcm)
        asset = sources[identity][0]
        at = index(c["at"],"A2 timeline start")
        first,last = index(c["in"],"A2 source in"),index(c["out"],"A2 source out")
        require(first<last<=asset.count, "A2 source range outside asset")
        require(at>=end, "A2 clips overlap or are out of timeline order")
        end = at + last - first
        require(end<=duration, "A2 range must fit the current timeline")
    return snap,(num,den),duration,sources


def edit_plan(project, plan, command):
    """Return a new sidecar; no call writes a Studio project revision."""
    _verify_plan(project,plan)
    require(isinstance(command,dict) and isinstance(command.get("op"),str),"invalid A2 edit")
    clips = list(plan["clips"])
    op = command["op"]
    if op=="place":
        require(set(command)=={"op","asset","at","in","out"},"unexpected A2 place fields")
        clips.append({k:command[k] for k in ("asset","at","in","out")})
    elif op in {"trim","split","move","delete"}:
        fields = {"trim":{"in","out"},"split":{"at"},"move":{"at"},"delete":set()}[op]
        require(set(command)=={"op","clip"}|fields,"unexpected A2 edit fields")
        i = index(command["clip"],"A2 clip")
        require(i<len(clips),"A2 clip not found")
        c = clips[i]
        if op=="trim":
            clips[i]=dict(c,**{"in":command["in"],"out":command["out"]})
        elif op=="split":
            at = index(command["at"],"A2 timeline split")
            source = c["in"]+at-c["at"]
            require(c["in"]<source<c["out"],"split must be inside A2 clip")
            clips[i:i+1]=[dict(c,out=source),dict(c,at=at,**{"in":source})]
        elif op=="move":
            clips[i]=dict(c,at=command["at"])
        else:
            del clips[i]
    else:
        raise StudioError("unsupported A2 operation")
    clips.sort(key=lambda c:index(c["at"],"A2 timeline start"))
    result = dict(plan,clips=clips)
    _verify_plan(project,result)
    return result


def _read_plan(path):
    path = Path(path)
    fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as source:
        require(stat.S_ISREG(os.fstat(source.fileno()).st_mode),"A2 plan is not a regular file")
        data = source.read(MAX_PLAN_BYTES+1)
    require(len(data)<=MAX_PLAN_BYTES,"A2 plan exceeds byte limit")
    return json.loads(data)


def _write_plan(plan, target):
    target = Path(target).absolute()
    require(target.suffix.lower()==".json","A2 plan target must end in .json")
    payload = (bounded_json(plan)+"\n").encode("utf-8")
    require(len(payload)<=MAX_PLAN_BYTES,"A2 plan exceeds byte limit")
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".studio-a2-plan-") as work:
        scratch = Path(work)/"plan.json"
        with scratch.open("xb") as file:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        publish(scratch,target)


def _coalesce(clips):
    result = []
    for c in clips:
        if result:
            prev=result[-1]
            if prev["asset"]==c["asset"] and prev["out"]==c["in"] and prev["at"]+prev["out"]-prev["in"]==c["at"]:
                result[-1]=dict(prev,out=c["out"])
                continue
        result.append(c)
    return result


def _mix(a1,a2):
    require(len(a1)==len(a2) and len(a1)%SAMPLE_BYTES==0,"unaligned A2 mix block")
    left,right=array("h"),array("h")
    require(left.itemsize==2,"host does not supply 16-bit PCM integers")
    left.frombytes(a1)
    right.frombytes(a2)
    if sys.byteorder!="little":
        left.byteswap()
        right.byteswap()
    clipped=0
    for i,value in enumerate(right):
        sum_=left[i]+value
        if sum_>32767:
            sum_=32767
            clipped+=1
        elif sum_<-32768:
            sum_=-32768
            clipped+=1
        left[i]=sum_
    if sys.byteorder!="little":
        left.byteswap()
    return left.tobytes(),clipped


def _safe_asset(path):
    fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    source = os.fdopen(fd,"rb")
    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
        source.close()
        raise StudioError("A2 source is not a regular file")
    return source


def _signature(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def _source_digest(path, signature):
    with _safe_asset(path) as source:
        require(_signature(os.fstat(source.fileno()))==signature,"A2 source changed before verification")
        remaining=signature[2]
        digest=hashlib.sha256()
        while remaining:
            block=source.read(min(1024**2,remaining))
            require(bool(block),"A2 source is truncated")
            digest.update(block)
            remaining-=len(block)
        require(not source.read(1) and _signature(os.fstat(source.fileno()))==signature,
                "A2 source changed during verification")
        return digest.digest()


def _verify_source(identity, video, pcm, signatures):
    fingerprints=_source_digest(video,signatures[0])+_source_digest(pcm,signatures[1])
    require(hashlib.sha256(DOMAIN+fingerprints).hexdigest()==identity,"A2 audio source hash mismatch")


def render_mix(project, plan, target):
    """Stage an exact A1+A2 stereo WAV; publish only for the bound snapshot."""
    target = Path(target).absolute()
    require(target.suffix.lower()==".wav","A2 mix target must end in .wav")
    require(not target.exists() and not target.is_symlink(),"A2 mix target already exists")
    snap,(num,den),duration,sources = _verify_plan(project,plan)
    signatures={}
    verified_bytes=0
    for identity,(_,video,pcm) in sources.items():
        pair=(_signature(video.stat(follow_symlinks=False)),_signature(pcm.stat(follow_symlinks=False)))
        signatures[identity]=pair
        verified_bytes+=pair[0][2]+pair[1][2]
        require(verified_bytes<=MAX_AUTH_BYTES,"A2 source verification exceeds 2 GiB input budget")
    for identity,(_,video,pcm) in sources.items():
        _verify_source(identity,video,pcm,signatures[identity])
    def sample(frame):
        return frame_to_sample(frame,num,den)
    total=sample(duration)
    clipped=0
    with tempfile.TemporaryDirectory(dir=target.parent,prefix=".studio-a2-mix-") as work:
        a1_path,mixed=Path(work)/"a1.wav",Path(work)/"mix.wav"
        render_audio(project,snap["graph"],a1_path)
        with wave.open(str(a1_path),"rb") as a1, mixed.open("xb") as out:
            require((a1.getnchannels(),a1.getsampwidth(),a1.getframerate(),a1.getnframes())==
                    (CHANNELS,2,RATE,total),"unexpected A1 WAV format")
            with wave.open(out,"wb") as target_wav:
                target_wav.setparams((CHANNELS,2,RATE,total,"NONE","not compressed"))
                cursor=0

                def copy_a1(count):
                    while count:
                        size=min(count,CHUNK_SAMPLES)
                        data=a1.readframes(size)
                        require(len(data)==size*SAMPLE_BYTES,"A1 mix input is truncated")
                        target_wav.writeframesraw(data)
                        count-=size

                for c in _coalesce(plan["clips"]):
                    identity=c["asset"]
                    at,in_sample=sample(c["at"]),sample(c["in"])
                    end=sample(c["at"]+c["out"]-c["in"])
                    used=min(end-at,sample(c["out"])-in_sample)
                    copy_a1(at-cursor)
                    with _safe_asset(sources[identity][2]) as source:
                        require(_signature(os.fstat(source.fileno()))==signatures[identity][1],
                                "A2 PCM source changed")
                        source.seek(in_sample*SAMPLE_BYTES)
                        remaining=used
                        while remaining:
                            count=min(remaining,CHUNK_SAMPLES)
                            overlay,base=source.read(count*SAMPLE_BYTES),a1.readframes(count)
                            require(len(overlay)==len(base)==count*SAMPLE_BYTES,"A2 mix input is truncated")
                            mixed_bytes,n=_mix(base,overlay)
                            target_wav.writeframesraw(mixed_bytes)
                            clipped+=n
                            remaining-=count
                        require(_signature(os.fstat(source.fileno()))==signatures[identity][1],
                                "A2 PCM source changed")
                    copy_a1(end-at-used)
                    cursor=end
                copy_a1(total-cursor)
            out.flush()
            os.fsync(out.fileno())
        for identity,(_,video,pcm) in sources.items():
            _verify_source(identity,video,pcm,signatures[identity])
        # A concurrent project edit cannot race the final revision check
        # and publication. The long render never holds the write lock.
        with project.tx():
            latest=project.state()
            require(latest["revision"]==snap["revision"] and latest["graph"]==snap["graph"],
                    "stale A2 plan; project changed during mix")
            publish(mixed,target)
    return {"schema":"vvf-studio.a2-mix/1","revision":snap["revision"],"samples":total,
            "sample_rate":RATE,"channels":CHANNELS,"saturated_channel_samples":clipped,
            "unique_a2_source_bytes_verified":verified_bytes,
            "mix":"A1+A2 unity, saturating s16le, no AGC"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project",type=Path)
    commands=parser.add_subparsers(dest="action",required=True)
    new=commands.add_parser("new",help="Bind an empty A2 plan to a Studio revision.")
    new.add_argument("output",type=Path)
    new.add_argument("--revision",type=int,required=True)
    edit=commands.add_parser("edit",help="Write a new immutable plan from one typed JSON edit.")
    edit.add_argument("plan",type=Path)
    edit.add_argument("output",type=Path)
    edit.add_argument("command",help="JSON place, trim, split, move or delete")
    render=commands.add_parser("render",help="Write a separate exact stereo WAV, not a Studio export.")
    render.add_argument("plan",type=Path)
    render.add_argument("output",type=Path)
    args=parser.parse_args()
    try:
        project=Project(args.project)
        try:
            if args.action=="new":
                _write_plan(new_plan(project,args.revision),args.output)
            elif args.action=="edit":
                result=edit_plan(project,_read_plan(args.plan),json.loads(args.command))
                _write_plan(result,args.output)
            else:
                print(json.dumps(render_mix(project,_read_plan(args.plan),args.output),sort_keys=True))
        finally:
            project.close()
    except (OSError,ValueError,StudioError,wave.Error) as exc:
        parser.exit(1,f"Studio A2 preview: {exc}\n")


if __name__=="__main__":
    main()
