"""Explicit SDR/RGB8 CFR video ingest via trusted local FFmpeg utilities."""
from pathlib import Path
from fractions import Fraction
import json
import shutil
import subprocess
import tempfile

VIDEO_DEMUX = {".mp4":"mov", ".m4v":"mov", ".mov":"mov",
               ".mkv":"matroska", ".webm":"matroska", ".mxf":"mxf"}
ALLOWED = frozenset(VIDEO_DEMUX)
HDR = {"smpte2084", "arib-std-b67", "smpte428"}
SUPPORTED_8BIT = {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p", "rgb24", "bgr24", "gbrp", "nv12"}


DISPLAY_MATRICES = {
    0: (65536,0,0,0,65536,0,0,0,1073741824),
    90: (0,-65536,0,65536,0,0,0,0,1073741824),
    180: (-65536,0,0,0,-65536,0,0,0,1073741824),
    270: (0,65536,0,-65536,0,0,0,0,1073741824),
}
ROTATE_FILTER = {0:[],90:["transpose=cclock"],180:["hflip","vflip"],270:["transpose=clock"]}


def display_policy(stream, require):
    require(stream.get("sample_aspect_ratio") in (None,"1:1","0:1","N/A"),
            "non-square pixels require explicit conform before import")
    require(stream.get("field_order") in (None,"progressive","unknown"),
            "interlaced video needs explicit deinterlacing before import")

    def angle(value):
        try:
            a = Fraction(str(value))
        except (ValueError, ZeroDivisionError):
            require(False,"invalid camera rotation metadata")
        require(a.denominator==1 and a.numerator%90==0,
                "only quarter-turn camera rotation is supported")
        return a.numerator%360

    entries = [side for side in stream.get("side_data_list",[]) if "displaymatrix" in side or "rotation" in side]
    require(len(entries)<=1,"conflicting display transforms")
    legacy = stream.get("tags",{}).get("rotate")
    if not entries:
        return 0 if legacy is None else angle(legacy)
    side=entries[0]
    rotation=angle(side.get("rotation"))
    try:
        matrix=tuple(int(x) for line in side.get("displaymatrix","").strip().splitlines()
                     for x in line.split(":",1)[1].split())
    except (ValueError,IndexError):
        require(False,"unreadable camera display matrix")
    require(matrix==DISPLAY_MATRICES[rotation],
            "flipped, scaled or translated camera display matrix needs explicit conform")
    require(legacy is None or angle(legacy)==rotation,"conflicting display rotation metadata")
    return rotation


def ingest(project, path, fps, discard_audio, video_type, require, max_asset, header_size):
    path = path.resolve(strict=True)
    require(path.is_file() and path.suffix.lower() in ALLOWED, "expected a local MP4/MOV/MKV/WebM/MXF source")
    require(0 < path.stat().st_size <= max_asset, "conventional input exceeds asset cap")
    require(isinstance(fps,str) and len(fps) <= 20, "invalid output fps")
    try:
        rate = Fraction(fps)
    except (ValueError, ZeroDivisionError):
        require(False, "invalid output fps")
    require(1 <= rate <= 120 and rate.numerator <= 2**31-1 and rate.denominator <= 2**31-1, "output fps outside supported range")
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    require(ffmpeg and ffprobe, "FFmpeg and FFprobe required")
    prefix = ["-v","error","-protocol_whitelist","file,pipe","-f",VIDEO_DEMUX[path.suffix.lower()]]
    with tempfile.TemporaryDirectory(dir=project.root,prefix=".media-import-") as d:
        probe = subprocess.run([ffprobe,*prefix,"-show_entries",
                                "stream=codec_type,width,height,pix_fmt,color_transfer,sample_aspect_ratio,field_order:"
                                "stream_side_data=rotation,displaymatrix:stream_tags=rotate:stream_disposition=attached_pic",
                                "-of","json",str(path)],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30)
        require(probe.returncode == 0 and len(probe.stdout) <= 256*1024, "media probe failed")
        streams = json.loads(probe.stdout)["streams"]
        videos = [x for x in streams if x.get("codec_type")=="video" and not x.get("disposition",{}).get("attached_pic")]
        require(len(videos)==1 and sum(x.get("codec_type")=="video" for x in streams)==1,
                "import needs exactly one video stream and no attached picture")
        v=videos[0]
        require(v.get("color_transfer") not in HDR and v.get("pix_fmt") in SUPPORTED_8BIT,
                "HDR, alpha and higher-bit-depth sources are not supported")
        rotation=display_policy(v,require)
        w,h=v["width"],v["height"]
        if rotation in (90,270):
            w,h=h,w
        filters=",".join([*ROTATE_FILTER[rotation],f"fps={rate.numerator}/{rate.denominator}:round=near"])
        frame=video_type(w,h,rate.denominator,rate.numerator,1).validate()
        limit=(max_asset-header_size)//frame.frame_bytes
        rgb=Path(d)/"normalized.rgbv"
        with rgb.open("w+b") as out:
            out.write(frame.header()); out.flush()
            # The extra frame detects a limit hit instead of silently truncating.
            proc=subprocess.run([ffmpeg,"-nostdin",*prefix,"-xerror","-noautorotate","-i",str(path),
                                 "-map","0:v:0","-an","-sn","-dn",
                                 "-vf",filters,
                                 "-c:v","rawvideo","-threads:v","1","-pix_fmt","rgb24",
                                 "-frames:v",str(limit+1),"-f","rawvideo","pipe:1"],
                                stdout=out,stderr=subprocess.DEVNULL,timeout=300)
            require(proc.returncode==0, "video normalization failed")
            count, rest = divmod(out.tell()-header_size,frame.frame_bytes)
            require(not rest and 0<count<=limit, "normalized media exceeds cap or contains an incomplete frame")
            out.seek(0)
            out.write(video_type(w,h,rate.denominator,rate.numerator,count).header())
        from studio_audio import decode_audio
        pcm=Path(d)/"normalized.pcm"
        audio_retained = (not discard_audio and decode_audio(
            path, pcm, video_type(w,h,rate.denominator,rate.numerator,count), ffprobe, ffmpeg))
        identity=project.import_rgbv(rgb,path.name,pcm_path=pcm if audio_retained else None)
    return {"asset":identity,"normalization":"SDR RGB8 constant frame rate; original left unchanged",
            "frames":count,"output_fps":str(rate),"audio_retained":bool(audio_retained),
            "display_rotation_ccw":rotation,"frame_selection":"ffmpeg fps nearest presentation timestamp"}
