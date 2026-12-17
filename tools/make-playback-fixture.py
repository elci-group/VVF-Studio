#!/usr/bin/env python3
"""Make an owned, synthetic 3840x2160 Studio playback control (16 frames)."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio import Codec, Project, Video

def write_textured(out, size, np):
    rng = np.random.default_rng(20261217)
    grain = rng.integers(0, 64, (size.height, size.width, 3), dtype=np.uint8)
    shading = (np.arange(size.width, dtype=np.uint16) % 192 // 3).astype(np.uint8)[None, :, None]
    rock = grain + shading + np.array([18,37,60], dtype=np.uint8)
    foreground = rng.integers(0, 96, (480,768,3), dtype=np.uint8) + np.array([100,24,17], dtype=np.uint8)
    for tick in range(size.count):
        rendered = np.roll(rock, tick * 7, axis=1)
        rendered[800:1280,1000+tick*39:1768+tick*39] = foreground
        if tick % 4 == 3:
            rendered[200:520,2800:3312] = rng.integers(0, 256, (320,512,3), dtype=np.uint8)
        out.write(rendered.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vvf", required=True, help="Native VVF executable from the runtime lock")
    parser.add_argument("--pattern", choices=("flat", "textured"), default="flat")
    parser.add_argument("work", type=Path, help="New directory: allow 400 MiB flat or 1.1 GiB textured")
    args = parser.parse_args()
    if args.pattern == "textured":
        try:
            import numpy as np
        except ImportError:
            parser.error("the optional textured fixture requires NumPy")
    args.work.mkdir()
    codec = Codec(args.vvf)
    rgbv = args.work / "uhd.rgbv"
    vvf = args.work / "uhd.vvf"
    size = Video(3840, 2160, 1, 24, 16)
    background = bytes((14, 26, 42)) * size.width
    with rgbv.open("xb") as out:
        out.write(size.header())
        if args.pattern == "textured":
            write_textured(out, size, np)
        else:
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
