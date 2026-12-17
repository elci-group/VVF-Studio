"""Restore a missing Studio asset component from an independently matched file."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import tempfile

from studio import Project, StudioError, Video, inspect_file, require, sync_dir
from studio_audio import MAX_BYTES, SAMPLE_BYTES, audio_identity, audio_path, frame_to_sample
from studio_range import RangeError, inspect_vvf
from studio_recovery import _copy


def relink(project, identity, supplied, component, *, apply=False):
    """Match exact stored bytes; never replace an asset or change project state."""
    expected = project.asset(identity)
    supplied = Path(supplied)
    kind = supplied.suffix.lower()
    if component == "picture":
        require(kind in {".rgbv", ".vvf"}, "picture must be original .rgbv or .vvf bytes")
        target = project.assets / (identity + kind)
        other = project.assets / (identity + (".vvf" if kind == ".rgbv" else ".rgbv"))
        require(not os.path.lexists(other), "a different picture container already exists for this asset")
    else:
        require(component == "audio" and kind == ".pcm", "audio must be original .pcm bytes")
        target = project.assets / (identity + ".pcm")

    require(not os.path.lexists(target), "asset component already exists; refusing to replace it")
    before = project.state()["revision"]
    with tempfile.TemporaryDirectory(dir=project.assets, prefix=".studio-relink-") as work:
        staged = Path(work) / ("candidate" + kind)
        _copy(supplied, staged, MAX_BYTES if component == "audio" else None)
        with project.tx():
            if component == "picture":
                require(not os.path.lexists(other), "another picture appeared during relink")
                actual = inspect_file(staged) if kind == ".rgbv" else Video(**inspect_vvf(project.vvf, staged))
                require(expected == actual, "picture dimensions, duration or timebase do not match")
                picture, pcm = staged, audio_path(project, identity)
            else:
                picture, pcm = project.asset_path(identity), staged
            if pcm is not None:
                exact_pcm_size = frame_to_sample(expected.count, expected.num, expected.den) * SAMPLE_BYTES
                require(pcm.stat().st_size == exact_pcm_size, "PCM length does not match the stored asset")
            require(audio_identity(picture, pcm) == identity, "candidate bytes do not match the stored asset identity")
            require(not os.path.lexists(target), "asset component appeared during relink")
            if apply:
                os.link(staged, target)
                try:
                    sync_dir(project.assets)
                    project.checked_path(identity)
                except (OSError, ValueError):
                    if os.path.samestat(target.stat(), staged.stat()):
                        target.unlink()
                    raise

    return {"asset_id":identity,"component":component,"bytes_matched":True,
            "restored":apply,"revision_before":before,"revision_after":project.state()["revision"]}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project",type=Path)
    parser.add_argument("identity")
    parser.add_argument("candidate",type=Path)
    parser.add_argument("--component",choices=("picture","audio"),default="picture")
    parser.add_argument("--apply",action="store_true",help="Publish the checked component without overwriting an existing file")
    parser.add_argument("--vvf",help="Pinned VVF executable for VVF metadata reads")
    args = parser.parse_args()
    try:
        project = Project(args.project,vvf=args.vvf)
        try:
            print(json.dumps(relink(project,args.identity,args.candidate,args.component,apply=args.apply),sort_keys=True))
        finally:
            project.close()
    except (StudioError, RangeError, OSError) as exc:
        parser.exit(1,f"Studio relink: {exc}\n")


if __name__=="__main__":
    main()
