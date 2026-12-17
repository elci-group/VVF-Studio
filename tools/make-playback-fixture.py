#!/usr/bin/env python3
"""Make an owned, synthetic 3840x2160 Studio playback control (16 frames)."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import Codec, Project, Video

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vvf", required=True, help="Native VVF executable from the runtime lock")
    parser.add_argument("work", type=Path, help="New directory with at least 400 MiB free")
    args = parser.parse_args()
    args.work.mkdir()
    codec = Codec(args.vvf)
    rgbv = args.work / "uhd.rgbv"
    vvf = args.work / "uhd.vvf"
    size = Video(3840, 2160, 1, 24, 16)
    background = bytes((14, 26, 42)) * size.width
    with rgbv.open("xb") as out:
        out.write(size.header())
        for tick in range(size.count):
            x = 1400 + tick * 12
            band = background[:3*x] + bytes((215, 85, 40+tick)) * 320 + background[3*(x+320):]
            out.write(background * 760)
            out.write(band * 500)
            out.write(background * (size.height-1260))
    subprocess.run([codec.executable, "encode", str(rgbv), "-o", str(vvf), "--max-error", "0",
                    "--max-output-bytes", "1073741824", "--tiled", "--tile-edge", "256",
                    "--window-frames", "16", "--workers", "6", "--block-samples", "--copy-blocks"],
                   stdin=subprocess.DEVNULL, check=True, timeout=600)
    edit = Project(args.work / "edit", create=True)
    try:
        asset = codec.import_vvf(edit, vvf)
        edit.command({"op": "append", "asset": asset, "in": 0, "out": size.count}, 0, "bench")
    finally:
        edit.close()

if __name__ == "__main__":
    main()
