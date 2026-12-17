"""Lossless import of explicitly numbered local RGB8 PNG frames."""
from argparse import ArgumentParser
import contextlib
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zlib

from studio import HEADER, MAX_ASSET, MAX_FRAME, Project, StudioError, Video, require

SIGNATURE = b"\x89PNG\r\n\x1a\n"
FRAME_LIMIT = 10_000
IMAGE_BYTES_LIMIT = MAX_FRAME + 4 * 1024**2
PREFIX = re.compile(r"[A-Za-z0-9_. -]{0,100}")


def read_frame(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and 45 <= info.st_size <= IMAGE_BYTES_LIMIT,
                "PNG frame is not a bounded regular file")
        data = f.read(IMAGE_BYTES_LIMIT + 1)
        require(len(data) == info.st_size, "PNG frame changed during read")
    require(data[:8] == SIGNATURE, "not a PNG frame")
    cursor, shape, image_data, chunks = 8, None, False, 0
    while cursor + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s",data,cursor)
        body, end = cursor + 8, cursor + 12 + length
        require(end <= len(data), "truncated PNG chunk")
        checksum = struct.unpack_from(">I",data,end-4)[0]
        require(zlib.crc32(memoryview(data)[cursor+4:end-4]) == checksum, "PNG chunk CRC mismatch")
        chunks += 1
        require(chunks <= 4096, "PNG chunk count exceeds limit")
        if kind == b"IHDR":
            require(cursor == 8 and length == 13, "invalid PNG header")
            width,height,depth,color,compression,filtering,interlace = struct.unpack_from(">IIBBBBB",data,body)
            require((depth,color,compression,filtering,interlace)==(8,2,0,0,0),
                    "PNG sequence requires opaque, non-interlaced RGB8")
            Video(width,height,1,1,1).validate()
            shape=(width,height)
        else:
            require(shape is not None, "PNG starts without a valid header")
            require(kind not in {b"acTL",b"fcTL",b"fdAT",b"tRNS"}, "animated or transparent PNG unsupported")
            if kind==b"IDAT":
                image_data=True
            if kind==b"IEND":
                require(length==0 and end==len(data) and image_data, "incomplete PNG or trailing data")
                return shape,data
        cursor=end
    raise StudioError("PNG frame has no end chunk")


def ingest_sequence(project,directory,prefix,start,count,digits,fps):
    directory=Path(directory).resolve(strict=True)
    require(directory.is_dir() and isinstance(prefix,str) and PREFIX.fullmatch(prefix), "invalid PNG directory or prefix")
    require(type(start) is int and type(count) is int and type(digits) is int
            and 1 <= digits <= 9 and 0 <= start and 1 <= count <= FRAME_LIMIT
            and start + count <= 10**digits,"invalid frame numbering or count")
    require(isinstance(fps,str) and len(fps) <= 20, "invalid output fps")
    rate=Fraction(fps)
    require(1 <= rate <= 120,"output fps outside supported range")
    ffmpeg=shutil.which("ffmpeg")
    require(ffmpeg,"FFmpeg required")
    with tempfile.TemporaryDirectory(dir=project.root,prefix=".studio-image-seq-") as work:
        source=Path(work)/"frames.png"
        target=Path(work)/"sequence.rgbv"
        info=None
        total=0
        with source.open("xb") as staged:
            for n in range(start,start+count):
                path=directory/f"{prefix}{n:0{digits}d}.png"
                shape,data=read_frame(path)
                if info is None:
                    info=Video(*shape,rate.denominator,rate.numerator,count).validate()
                require(shape==(info.width,info.height),"PNG frames must share dimensions")
                total+=len(data)
                require(total<=MAX_ASSET,"compressed sequence exceeds asset cap")
                staged.write(data)
        with source.open("rb") as staged, target.open("w+b") as output:
            output.write(info.header()); output.flush()
            run=subprocess.run([
                ffmpeg,"-v","error","-nostdin","-xerror","-protocol_whitelist","file,pipe",
                "-f","image2pipe","-framerate",str(rate),"-codec:v","png","-err_detect","explode",
                "-i","pipe:0","-map","0:v:0","-frames:v",str(count+1),"-threads:v","1",
                "-pix_fmt","rgb24","-f","rawvideo","pipe:1"],
                stdin=staged,stdout=output,stderr=subprocess.DEVNULL,timeout=300)
            require(run.returncode==0 and output.tell()==HEADER.size+count*info.frame_bytes,
                    "PNG sequence decode failed or disagreed with the declared frame count")
        identity=project.import_rgbv(target,prefix.strip(" ._-") or "PNG sequence")
    return {"asset":identity,"frames":count,"output_fps":str(rate),
            "normalization":"original opaque RGB8 sample values; no embedded audio or colour conversion"}


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("project",type=Path)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--prefix",required=True)
    parser.add_argument("--start",type=int,required=True)
    parser.add_argument("--count",type=int,required=True)
    parser.add_argument("--digits",type=int,default=5)
    parser.add_argument("--fps",required=True)
    args=parser.parse_args()
    try:
        project=Project(args.project)
        with contextlib.closing(project):
            print(json.dumps(ingest_sequence(project,args.directory,args.prefix,args.start,
                                             args.count,args.digits,args.fps),sort_keys=True))
    except (ValueError,ZeroDivisionError,OSError) as exc:
        parser.exit(1,f"Studio PNG sequence: {exc}\n")


if __name__=="__main__":
    main()
