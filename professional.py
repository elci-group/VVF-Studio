#!/usr/bin/env python3
"""Local working presenter for the Astra-authored VVF Studio GScene collection."""
import argparse
import contextlib
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import tempfile
import threading
from urllib.parse import parse_qs, unquote, urlsplit
import zlib

from studio import (Codec, HEADER, MAX_ASSET, Project, StudioError, Video,
                    require)
from studio_media import ALLOWED, ingest
from studio_audio import audio_path
from studio_range import RangeError

ROOT = Path(__file__).resolve().parent
FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,95}\.(vvf|mp4|zip)\Z")
ID = r'[a-z][a-z0-9_]*'
MUTATIONS = {"undo", "redo", "append", "place", "move-layer", "trim-layer",
             "delete-layer", "split-layer", "split", "delete", "trim", "insert-range", "overwrite-range", "roll", "slip", "slide", "overwrite-layer-range"}


def compile_scene(goya, path, width, height):
    """Goya owns parsing, layout, identities and deterministic action bindings."""
    try:
        compiled = subprocess.run(
            [goya, "studio-editorial", str(path), str(width), str(height)],
            capture_output=True, text=True, timeout=15, check=True,
        )
        data = json.loads(compiled.stdout)
        require(data["schema"] == "goya.studio.editorial/1" and
                isinstance(data["nodes"], list) and 0 < len(data["nodes"]) <= 512,
                f"Incompatible Goya layout for {path.name}")
        return data["nodes"]
    except subprocess.CalledProcessError as error:
        raise StudioError(f"Goya refused {path.name}: {error.stderr.strip()[:500]}. "
                          "Use the Studio-pinned build from tools/build-deps.sh.") from error
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as error:
        raise StudioError(f"Could not compile {path.name} with the Studio Goya build") from error


SHORTCUT_CHORD = re.compile(r"(?:Mod\+)?(?:Shift\+)?(?:[A-Z,.]|Arrow(?:Left|Right|Up|Down)|Space|Home|End)\Z")
SHORTCUT_ACTIONS = {
    "source": {"source_previous", "source_next", "source_mark_in", "source_mark_out"},
    "program": {"previous", "next", "trim_begin", "trim_end", "play_toggle"},
    "timeline": {"clip_focus_left", "clip_focus_right", "clip_focus_up", "clip_focus_down",
                 "clip_focus_first", "clip_focus_last"},
    "edit": {"source_mark_in", "source_mark_out", "insert_range", "overwrite_range",
             "split_selection", "undo", "redo"},
}


def load_shortcuts(goya, root, config):
    require(config["scene"] == "scenes/keyboard-dialog.gscene", "Unexpected keyboard scene path")
    nodes = compile_scene(goya, root / config["scene"], config["width"], config["height"])
    fields = {"keyboard_panel", "keyboard_title", "keyboard_intro", "keyboard_extra",
              *(f"title_{scope}" for scope in SHORTCUT_ACTIONS)}
    groups = {scope: {} for scope in SHORTCUT_ACTIONS}
    seen = set()
    for node in sorted(nodes, key=lambda n: (n["y"], n["x"])):
        ident = node["id"]
        require(ident not in seen, "Duplicate keyboard control")
        seen.add(ident)
        if ident in fields:
            require(node["kind"] == "cell" and (node["text"] or ident == "keyboard_panel"),
                    "Invalid keyboard layout slot")
        elif ident == "keyboard_close":
            require(node["kind"] == "button" and node["action"] == ident and node["text"],
                    "Invalid keyboard close capability")
        else:
            row = re.fullmatch(r"key_(source|program|timeline|edit)_[0-9]+", ident)
            require(row is not None and node["kind"] == "button" and node["text"],
                    "Unexpected keyboard control")
            scope, chord = row[1], node["label"] or ""
            action = node["action"]
            require(SHORTCUT_CHORD.fullmatch(chord) and chord not in groups[scope]
                    and not (scope == "timeline" and "+" in chord),
                    f"Invalid or duplicate Studio shortcut: {scope} {chord}")
            require(action in SHORTCUT_ACTIONS[scope],
                    f"Invalid shortcut capability: {scope} {action}")
            groups[scope][chord] = node
    require(all(not groups["edit"].keys() & groups[scope].keys()
                for scope in ("program", "source", "timeline")),
            "An Edit-wide shortcut would shadow a focused shortcut")
    require(fields | {"keyboard_close"} <= seen and all(groups.values()),
            "GScene keyboard layout is incomplete")
    return {**config, "nodes": nodes, "groups": groups}


def load_collection(root=ROOT, goya=None):
    goya = goya or os.environ.get("GOYA_STUDIO_BIN")
    require(goya, "Set GOYA_STUDIO_BIN or launch via run-local.sh")
    config = json.loads((root / "collection.ggm.json").read_text(encoding="utf-8"))
    pages = {"library", "edit", "deliver", "operations"}
    require(config["schema"] == "goya.studio.ggm/1" and set(config["scenes"]) == pages
            and config["start"] in pages, "Invalid Studio GGM collection")
    width, height = config["width"], config["height"]
    allow = set(config["actions"])
    names = {}
    for key, path in config["scenes"].items():
        require(path == f"scenes/{key}.gscene", f"Unexpected workspace path for {key}")
        nodes = compile_scene(goya, root / path, width, height)
        by_id = {n["id"]: n for n in nodes}
        require(len(by_id) == len(nodes), f"{key}: duplicate node names")
        for nav in pages:
            ident = f"nav_{nav}"
            require(by_id.get(ident, {}).get("action") == ident, f"{key}: invalid workspace navigation")
        for slot in config["required"][key]:
            require(slot in by_id, f"{key}: required slot {slot} missing")
        for n in nodes:
            require(re.fullmatch(ID, n["id"]) and n["x"] >= 0 and n["y"] >= 0
                    and n["w"] > 0 and n["h"] > 0
                    and n["x"]+n["w"] <= width+.01 and n["y"]+n["h"] <= height+.01,
                    f"{key}: invalid layout node {n['id']}")
            if n["kind"] == "button":
                require(n["action"] in allow, f"{key}: unknown capability for {n['id']}")
        names[key] = nodes
    modals = config["trim_dialogs"]
    require(set(modals["scenes"]) == {"slip", "slide"}, "Studio requires both trim dialogs")
    dialog_nodes = {}
    shared = dict.fromkeys(("trim_panel", "slip_title", "slip_context", "slip_description",
                            "slip_bounds", "slip_direction", "slip_result", "slip_shift_label"), "cell")
    expected = {**shared, "slip_delta": "input", "slip_cancel": "button", "slip_apply": "button"}
    for kind, path in modals["scenes"].items():
        require(path == f"scenes/{kind}-dialog.gscene", "Unexpected trim dialog scene path")
        nodes = compile_scene(goya, root / path, modals["width"], modals["height"])
        require({n["id"]: n["kind"] for n in nodes} == expected and len(nodes) == len(expected),
                f"{kind}: invalid compiled trim controls")
        require({n["id"]: n["action"] for n in nodes if n["kind"] == "button"} ==
                {"slip_cancel": "trim_cancel", "slip_apply": f"trim_apply_{kind}"},
                f"{kind}: trim scene cannot select a different host action")
        dialog_nodes[kind] = nodes
    marker = config["marker_dialog"]
    require(marker["scene"] == "scenes/marker-dialog.gscene", "Unexpected marker dialog path")
    marker_nodes = compile_scene(goya, root / marker["scene"], marker["width"], marker["height"])
    marker_actions = {"marker_add": "marker_add", "marker_close": "marker_close",
                      "marker_row_seek": "marker_seek", "marker_row_remove": "marker_remove"}
    marker_slots = dict.fromkeys(("marker_panel", "marker_title", "marker_intro", "marker_status",
                                 "marker_list", "marker_field_label"), "cell")
    marker_slots.update({k: "button" for k in marker_actions}, marker_label="input")
    require(len(marker_nodes) == len(marker_slots)
            and {n["id"]: n["kind"] for n in marker_nodes} == marker_slots
            and {n["id"]: n["action"] for n in marker_nodes if n["kind"] == "button"} == marker_actions,
            "Marker scene has an invalid control or capability")
    return {**config, "nodes": names, "trim_dialogs": {**modals, "nodes": dialog_nodes},
            "marker_dialog": {**marker, "nodes": marker_nodes},
            "keyboard_dialog": load_shortcuts(goya, root, config["keyboard_dialog"])}


def filename(value):
    require(isinstance(value,str) and value==value.strip() and FILENAME.fullmatch(value)
            and ".." not in value, "Choose a local filename ending in .vvf, .mp4 or .zip")
    return value


def png_preview(video,rgb,limit=768):
    divisor=max(1, (max(video.width,video.height)+limit-1)//limit)
    w=(video.width+divisor-1)//divisor
    h=(video.height+divisor-1)//divisor
    x_stop=video.width*3
    src=memoryview(rgb)
    rows=bytearray()
    for y in range(0,video.height,divisor):
        row=src[y*x_stop:(y+1)*x_stop]
        rows.append(0)
        if divisor==1:
            rows.extend(row)
        else:
            packed=bytearray(w*3)
            for c in range(3):
                packed[c::3]=row[c::divisor*3].tobytes()
            rows.extend(packed)
    def chunk(kind,payload):
        return struct.pack(">I",len(payload))+kind+payload+struct.pack(">I",zlib.crc32(kind+payload))
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">2I5B",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(rows,2))+chunk(b"IEND",b"")


class Workspace:
    def __init__(self, root, codec=None, *, gbr_preview=False):
        self.root=Path(root).resolve()
        self.codec=Codec(codec) if codec else None
        self.output=self.root/"deliverables"
        self.output.mkdir(mode=0o700,exist_ok=True)
        require(self.output.is_dir() and not self.output.is_symlink(),"Unsafe output directory")
        self.lock=threading.RLock()
        self.decode_slots=threading.BoundedSemaphore(1)
        self.source_slot=threading.BoundedSemaphore(1)
        self.waveform_slot=threading.BoundedSemaphore(1)
        from studio_waveform_cache import WaveformCache
        self.waveform_cache=WaveformCache()
        from studio_source_proxy_session import SourceProxySession
        self.source_proxy_session=SourceProxySession(self.root,self.codec.executable if self.codec else None)
        self.gbr_enabled=gbr_preview
        self.gbr_slot=threading.BoundedSemaphore(1)
        self.gbr_proof=None
        self.gbr_result=None
        self.gbr_hits=0
        self.gbr_fallbacks=0
        self.source_cache=None
        self.jobs={}
        self.recent=deque(maxlen=16)
        self.cache=None
        self.ingesting=False
        self.proxy_store=None
        self.proxy_thread=None
        self.proxy=None
        self.proxy_running=False

    def close(self):
        self.source_proxy_session.close()
        if self.proxy_thread: self.proxy_thread.join()
        if self.proxy_store: self.proxy_store.cleanup()


    @contextlib.contextmanager
    def project(self):
        p=Project(self.root,vvf=self.codec.executable if self.codec else None)
        try: yield p
        finally: p.close()

    def state(self):
        with self.lock, self.project() as p:
            p.db.execute("BEGIN")
            state=p.state()
            fmt,total=p.validate(state["graph"])
            assets=p.list_assets()
            for a in assets:
                try: a["representation"]=p.asset_path(a["id"]).suffix[1:].upper()
                except StudioError: a["representation"]="OFFLINE"
                a["audio"]=audio_path(p,a["id"]) is not None
            undo=state["cursor"]>0
            redo=p.db.execute("SELECT 1 FROM states WHERE pos>?",(state["cursor"],)).fetchone() is not None
            from studio_schema import MARKER_GRAPH
            from studio_marker_metadata import marker_digest
            marker_list=state["graph"].get("markers", [])
            timeline_markers={"before_sha256":marker_digest(marker_list)} if p.schema_version==MARKER_GRAPH else None
            jobs=[dict(j) for j in self.jobs.values()]
            p.db.execute("COMMIT")
            return {**state,"frames":total,"format":fmt,"assets":assets,"undo":undo,"redo":redo,
                    "project":self.root.name,"jobs":jobs,"recent":list(self.recent),
                    "codec":self.codec is not None,"ingesting":self.ingesting,"timeline_markers":timeline_markers,
                    "gbr_preview":{"enabled":self.gbr_enabled,"hits":self.gbr_hits,
                                   "native_fallbacks":self.gbr_fallbacks,
                                   "last_prepare":self.gbr_result if self.gbr_result
                                   and self.gbr_result["revision"]==state["revision"] else None},
                    "proxy":dict(self.proxy) if self.proxy and self.proxy["revision"]==state["revision"]
                    else None,"proxy_running":self.proxy_running,
                    "source_proxy":self.source_proxy_session.snapshot()}

    def edit_markers(self, body):
        command=body.get("command")
        require(isinstance(command,dict) and command.get("op")=="set-markers",
                "Marker route only accepts marker edits")
        return self.edit(body, marker_only=True)

    def edit(self, body, *, marker_only=False):
        require(set(body)=={"command","revision","id"}, "Unsupported command envelope")
        cmd=body["command"]
        require(isinstance(cmd,dict) and isinstance(cmd.get("op"),str)
                and cmd["op"] in ({"set-markers"} if marker_only else MUTATIONS),"Unsupported operation")
        with self.lock, self.project() as p:
            receipt=p.command(cmd,body["revision"],body["id"])
            if not receipt["replayed"]:
                self.gbr_proof=None
                self.recent.appendleft(f"r{receipt['revision']} · {cmd['op']}")
            return receipt

    def prepare_gbr(self, body):
        from dataclasses import asdict
        from studio_gbr_preview import prepare_preview
        from studio_playback import TimelinePlayback
        require(self.gbr_enabled,"GBR preview is not enabled")
        require(set(body)=={"revision","start","end"} and all(
            type(body[k]) is int and 0 <= body[k] < 2**32 for k in body
        ),"Invalid GBR preview request")
        revision,start,end=(body[k] for k in ("revision","start","end"))
        require(0 < end-start <= 32,"GBR preview range exceeds 32 frames")
        require(self.gbr_slot.acquire(blocking=False),"GBR preview worker busy; retry")
        try:
            with self.project() as p:
                state=p.state()
                require(state["revision"]==revision,"stale revision")
                fmt,total=p.validate(state["graph"])
                require(fmt is not None and end<=total,"Invalid GBR preview range")
                require((end-start)*fmt[0]*fmt[1]*3<=64*1024**2,"GBR preview pixel budget exceeded")
                sources={span[2] for span in p.timeline_spans(state["graph"]) if span[2] is not None}
                require(len(sources)<=8 and sum(p.asset_path(aid).stat().st_size for aid in sources)<=128*1024**2,
                        "GBR preview source verification budget exceeded; native preview unchanged")
                playback=TimelinePlayback(p,state)
                proof,report=prepare_preview(playback,start,end,gbr_opt_in=True)
                with self.lock:
                    require(p.state()["revision"]==revision,"stale GBR preview revision")
                    result={"revision":revision,"start":start,"end":end,**asdict(report)}
                    self.gbr_proof=proof
                    self.gbr_result=result
            return result
        finally:
            self.gbr_slot.release()

    def frame(self,revision,tick):
        key=revision,tick
        if self.gbr_enabled:
            from studio_gbr_preview import try_preview_frame
            with self.lock:
                proof=self.gbr_proof
            with self.project() as p:
                require(p.state()["revision"]==revision,"stale revision")
                preview=try_preview_frame(p,proof,tick)
                if preview is not None:
                    video,rgb=preview
                    png=png_preview(video,rgb)
                    require(p.state()["revision"]==revision,"stale revision")
                    with self.lock:
                        self.gbr_hits+=1
                    return png
            with self.lock:
                self.gbr_fallbacks+=1
        else:
            with self.lock,self.project() as p:
                require(p.state()["revision"]==revision,"stale revision")
                if self.cache and self.cache[0]==key:
                    return self.cache[1]
        require(self.decode_slots.acquire(blocking=False),"Preview worker busy; retry")
        try:
            with self.project() as p:
                p.db.execute("BEGIN")
                require(p.state()["revision"]==revision,"stale revision")
                video,rgb=p.frame(tick)
                p.db.execute("COMMIT")
            png=png_preview(video,rgb)
            with self.lock:
                self.cache=key,png
            return png
        finally: self.decode_slots.release()

    def waveform(self, revision, start, end, bins):
        from time import monotonic
        from studio_waveform import timeline_waveform
        require(self.waveform_slot.acquire(blocking=False), "Waveform worker busy; retry")
        try:
            deadline=monotonic()+1.25
            with self.project() as p:
                return timeline_waveform(p, revision, start, end, bins,
                                         cache=self.waveform_cache,deadline=deadline)
        finally:
            self.waveform_slot.release()

    def source_frame(self, asset, tick):
        # Keyed by immutable source, not by program revision. A cache hit
        # still verifies identity so an out-of-band change never looks healthy.
        require(self.source_slot.acquire(blocking=False),"Source preview worker busy; retry")
        try:
            with self.project() as p:
                key=asset,tick
                if self.source_cache and self.source_cache[0]==key:
                    p.checked_path(asset)
                    return self.source_cache[1]
                video,rgb=p.source_frame(asset,tick)
            png=png_preview(video,rgb)
            self.source_cache=key,png
            return png
        finally:
            self.source_slot.release()

    def start_source_proxy(self, body):
        require(set(body)=={"asset"}, "Invalid source proxy request")
        with self.project() as p:
            p.asset(body["asset"])
        return self.source_proxy_session.start(body["asset"])

    def cancel_source_proxy(self, body):
        require(set(body)=={"asset","build"}, "Invalid source proxy cancellation request")
        return self.source_proxy_session.cancel(body["asset"],body["build"])

    def source_proxy_frame(self, asset, tick):
        with self.project() as p:
            video,rgb=self.source_proxy_session.frame(p,asset,tick)
        return png_preview(video,rgb)

    def import_file(self, path, label, fps, discard):
        with self.project() as p:
            suff=path.suffix.lower()
            if suff in ALLOWED:
                ident=ingest(p,path,fps,discard,Video,require,MAX_ASSET,HEADER.size)["asset"]
            elif suff==".vvf":
                require(self.codec is not None,"VVF codec unavailable")
                ident=self.codec.import_vvf(p,path)
            elif suff==".rgbv":
                ident=p.import_rgbv(path,label)
            else: raise StudioError("Unsupported media extension")
        with self.lock:
            self.recent.appendleft(f"Imported {label}")
        return ident

    def reserve_ingest(self):
        with self.lock:
            require(not self.ingesting,"Import already running")
            self.ingesting=True

    def release_ingest(self):
        with self.lock: self.ingesting=False

    def start_proxy(self,revision):
        from studio_delivery import MAX_PROXY_WORK, export_mp4
        with self.lock,self.project() as p:
            snap=p.state()
            require(type(revision) is int and snap["revision"]==revision,"stale revision")
            fmt,count=p.validate(snap["graph"])
            require(fmt is not None and 0<count and count*fmt[2] <= 30*fmt[3],
                    "Audible preview currently supports up to 30 seconds; trim the sequence first")
            require(count*fmt[0]*fmt[1]*3<=MAX_PROXY_WORK,
                    "Preview source budget exceeded: use a shorter or smaller sequence")
            if self.proxy and self.proxy["revision"]==revision and self.proxy["status"] in {"ready","running"}:
                return dict(self.proxy)
            require(not self.proxy_running,"Preview worker busy; retry")
            self.proxy_running=True
            if self.proxy_store is None:
                self.proxy_store=tempfile.TemporaryDirectory(dir=self.root,prefix=".studio-preview-")
            directory=Path(self.proxy_store.name)
            for stale in directory.glob("r*.mp4"):
                stale.unlink()
            target=directory/f"r{revision}.mp4"
            self.proxy={"revision":revision,"status":"running"}
        def build():
            try:
                from time import monotonic
                started=monotonic()
                with self.project() as p:
                    result=export_mp4(p,target,snapshot=snap,proxy=True,
                                      cancelled=lambda: p.state()["revision"]!=revision)
                update={"revision":revision,"status":"ready","frames":result["frames"],
                        "bytes":result["bytes"],"prepare_seconds":monotonic()-started}
            except (ValueError,OSError,subprocess.SubprocessError) as e:
                target.unlink(missing_ok=True)
                update={"revision":revision,"status":"failed","error":str(e)[:400]}
            with self.lock:
                self.proxy=update
                self.proxy_running=False
        self.proxy_thread=threading.Thread(target=build,daemon=False)
        self.proxy_thread.start()
        return dict(self.proxy)

    @contextlib.contextmanager
    def open_proxy(self,revision):
        with self.lock,self.project() as p:
            require(p.state()["revision"]==revision,"stale revision")
            require(self.proxy and self.proxy["revision"]==revision and self.proxy["status"]=="ready",
                    "Preview not ready")
            target=Path(self.proxy_store.name)/f"r{revision}.mp4"
            require(target.is_file() and not target.is_symlink(),"Preview unavailable")
            media=target.open("rb")
        try: yield media
        finally: media.close()

    def export(self,value,revision):
        name=filename(value)
        kind=Path(name).suffix.lower()
        require(kind==".mp4" or self.codec is not None,"VVF codec unavailable")
        with self.lock,self.project() as p:
            snap=p.state()
            require(type(revision) is int and snap["revision"]==revision,"stale revision")
            require(p.validate(snap["graph"])[1]>0,"Add clips before exporting")
            require(not any(j["status"]=="running" for j in self.jobs.values()),"Another export is running")
            require(len(self.jobs)<64,"Session job limit (64) reached")
            target=self.output/name
            require(not os.path.lexists(target),"That output already exists")
            job_id=secrets.token_hex(8)
            self.jobs[job_id]={"id":job_id,"status":"running","name":name,"revision":revision}
            self.recent.appendleft(f"r{revision} · export started")
        def render():
            try:
                with self.project() as p:
                    if kind==".vvf":
                        receipt=self.codec.export(p,target,snapshot=snap)
                    else:
                        from studio_delivery import export_master, export_mp4
                        receipt=(export_mp4(p,target,snapshot=snap) if kind==".mp4"
                                 else export_master(p,self.codec,target,snapshot=snap))
                update={"status":"verified","receipt":receipt}
            except (StudioError,RangeError,ValueError,OSError,subprocess.SubprocessError) as e:
                update={"status":"failed","error":str(e)[:400]}
            with self.lock:
                self.jobs[job_id].update(update)
                self.recent.appendleft(f"r{revision} · export {update['status']}")
        threading.Thread(target=render,daemon=False).start()
        return job_id


def make_server(work, collection, port, *, recovery_only=False):
    from studio_recovery_ui import RecoveryWorkspace

    recovery = work if recovery_only else RecoveryWorkspace(work.root)
    bin_slot = threading.BoundedSemaphore(1)
    token=secrets.token_urlsafe(32)
    class Handler(BaseHTTPRequestHandler):
        server_version="VVFStudioLocal"
        def reply(self,status,data,typ=None,extra=None):
            if not isinstance(data,bytes):
                data=json.dumps(data,ensure_ascii=False).encode()
                typ=typ or "application/json; charset=utf-8"
            self.send_response(status)
            for k,v in {"Content-Type":typ or "application/octet-stream","Content-Length":str(len(data)),
                        "Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
                        "Referrer-Policy":"no-referrer","Cross-Origin-Resource-Policy":"same-origin",
                        "Content-Security-Policy":"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:",
                        **(extra or {})}.items(): self.send_header(k,v)
            self.end_headers()
            if data: self.wfile.write(data)
        def cookie_name(self):
            # Browser cookies ignore ports; keep separate local Studio hosts isolated.
            return f"studio_{self.server.server_port}"

        def allowed(self,mutate=False):
            expected=f"127.0.0.1:{self.server.server_port}"
            require(self.headers.get("Host")==expected,"Unrecognised local host")
            origin=self.headers.get("Origin")
            require(not origin or origin==f"http://{expected}","Wrong Origin")
            if mutate:
                cookie=SimpleCookie(self.headers.get("Cookie","")).get(self.cookie_name())
                require(cookie is not None and secrets.compare_digest(cookie.value,token)
                        and secrets.compare_digest(self.headers.get("X-Studio-Token",""),token),"Session token required")
        def send_proxy(self,revision):
            cookie=SimpleCookie(self.headers.get("Cookie","")).get(self.cookie_name())
            require(cookie and secrets.compare_digest(cookie.value,token),"Session cookie required")
            with work.open_proxy(revision) as f:
                size=os.fstat(f.fileno()).st_size
                lo,hi,status=0,size-1,200
                value=self.headers.get("Range")
                if value:
                    q=re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})",value)
                    if q and (q[1] or q[2]):
                        if q[1]:
                            lo=int(q[1]); hi=min(size-1,int(q[2])) if q[2] else size-1
                        else:
                            lo=max(0,size-int(q[2]))
                    if not q or not (q[1] or q[2]) or not 0<=lo<=hi<size:
                        self.reply(416,b"",extra={"Content-Range":f"bytes */{size}"})
                        return
                    status=206
                self.send_response(status)
                self.send_header("Content-Type","video/mp4")
                self.send_header("Content-Length",str(hi-lo+1))
                self.send_header("Accept-Ranges","bytes")
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Cross-Origin-Resource-Policy","same-origin")
                if status==206:
                    self.send_header("Content-Range",f"bytes {lo}-{hi}/{size}")
                self.end_headers()
                f.seek(lo)
                remain=hi-lo+1
                while remain:
                    b=f.read(min(1024*1024,remain))
                    if not b: break
                    self.wfile.write(b);remain-=len(b)

        def setup(self):
            super().setup()
            self.connection.settimeout(35)
        def read_json(self, limit=16*1024):
            length=int(self.headers.get("Content-Length",0))
            require(0<length<=limit and self.headers.get("Content-Type","").split(";")[0]=="application/json","Invalid JSON request")
            v=json.loads(self.rfile.read(length))
            require(isinstance(v,dict),"Expected a JSON object")
            return v
        def do_GET(self):
            try:
                self.allowed()
                parsed=urlsplit(self.path)
                if parsed.path == "/recovery" or (recovery_only and parsed.path == "/"):
                    html=(ROOT/"recovery.html").read_text().replace("STUDIO_SESSION_TOKEN",token)
                    self.reply(200,html.encode(),"text/html; charset=utf-8",
                               {"Set-Cookie":f"{self.cookie_name()}={token}; HttpOnly; SameSite=Strict; Path=/"})
                elif parsed.path in {"/recovery.js","/recovery.css"}:
                    self.reply(200,(ROOT/parsed.path[1:]).read_bytes(),
                               "text/javascript" if parsed.path.endswith(".js") else "text/css")
                elif parsed.path == "/recovery-list":
                    self.allowed(True)
                    require(not parsed.query, "Unexpected recovery query")
                    self.reply(200,recovery.listing())
                elif recovery_only: self.reply(404,{"error":"Unknown recovery route"})
                elif parsed.path == "/asset-catalog":
                    html=(ROOT/"asset-catalog.html").read_text().replace("STUDIO_SESSION_TOKEN",token)
                    self.reply(200,html.encode(),"text/html; charset=utf-8",
                               {"Set-Cookie":f"{self.cookie_name()}={token}; HttpOnly; SameSite=Strict; Path=/"})
                elif parsed.path in {"/asset-catalog.js","/asset-catalog.css","/asset-catalog-bins.js"}:
                    self.reply(200,(ROOT/parsed.path[1:]).read_bytes(),
                               "text/javascript" if parsed.path.endswith(".js") else "text/css")
                elif parsed.path in {"/asset-bins","/asset-bin-members"}:
                    import sqlite3
                    from studio_catalog_bins import bin_members, list_bins

                    self.allowed(True)
                    try:
                        if parsed.path == "/asset-bins":
                            require(not parsed.query, "Unexpected manual bin query")
                            result = {"bins": list_bins(work.root)}
                        else:
                            values = parse_qs(parsed.query, max_num_fields=3, keep_blank_values=True, strict_parsing=True)
                            require("id" in values and set(values) <= {"id", "after", "limit"}
                                    and all(len(items) == 1 for items in values.values()), "Invalid bin member query")
                            limit = values.get("limit", ["25"])[0]
                            require(re.fullmatch(r"[0-9]{1,3}", limit), "Bin page size must be an integer")
                            result = bin_members(work.root, values["id"][0], after=values.get("after", [None])[0],
                                                 limit=int(limit))
                    except (OSError, sqlite3.Error) as error:
                        raise StudioError("Manual bins are not readable. Check the project and file permissions.") from error
                    self.reply(200, result)
                elif parsed.path == "/asset-collections":
                    import sqlite3
                    from studio_catalog_collections import list_collections
                    self.allowed(True)
                    require(not parsed.query, "Unexpected saved collection query")
                    try:
                        result = list_collections(work.root)
                    except (OSError, sqlite3.Error) as error:
                        raise StudioError("Saved collections are not readable. Check the project and file permissions.") from error
                    self.reply(200, {"collections": result})
                elif parsed.path == "/asset-search":
                    import sqlite3
                    from studio_asset_search import asset_search
                    self.allowed(True)
                    raw = parse_qs(parsed.query, max_num_fields=7, keep_blank_values=True, strict_parsing=True)
                    require(set(raw) <= {"query", "representation", "audio", "width", "height", "after", "limit"}
                            and all(len(values) == 1 for values in raw.values()), "Invalid asset search parameters")
                    values = {key: items[0] for key, items in raw.items()}
                    for key in ("width", "height", "limit"):
                        if key in values:
                            require(re.fullmatch(r"[0-9]{1,10}", values[key]), "Asset dimensions and page size must be integers")
                            values[key] = int(values[key])
                    try:
                        result = asset_search(work.root, **values)
                    except (OSError, sqlite3.Error) as error:
                        raise StudioError("The catalogue database is not readable. Check the project or use recovery.") from error
                    self.reply(200, {"project": work.root.name, **result})
                elif parsed.path=="/":
                    html=(ROOT/"presenter.html").read_text().replace("STUDIO_SESSION_TOKEN",token)
                    self.reply(200,html.encode(),"text/html; charset=utf-8",
                               {"Set-Cookie":f"{self.cookie_name()}={token}; HttpOnly; SameSite=Strict; Path=/"})
                elif parsed.path in {"/presenter.js","/presenter.css","/studio-waveform-ui.js","/studio-waveform-ui.css"}:
                    self.reply(200,(ROOT/parsed.path[1:]).read_bytes(),
                               "text/javascript" if parsed.path.endswith(".js") else "text/css")
                elif parsed.path=="/collection": self.reply(200,collection)
                elif parsed.path=="/state": self.reply(200,work.state())
                elif parsed.path=="/frame":
                    q=parse_qs(parsed.query,max_num_fields=4)
                    require(set(q)=={"revision","tick"} and all(len(a)==1 for a in q.values()),"Invalid frame request")
                    self.reply(200,work.frame(int(q["revision"][0]),int(q["tick"][0])),"image/png")
                elif parsed.path=="/waveform":
                    self.allowed(True)
                    q=parse_qs(parsed.query,max_num_fields=4,strict_parsing=True)
                    keys=("revision","start","end","bins")
                    require(set(q)==set(keys) and all(len(q[k])==1 and
                        re.fullmatch(r"[0-9]{1,10}",q[k][0]) for k in keys),"Invalid waveform request")
                    self.reply(200,work.waveform(*(int(q[k][0]) for k in keys)))
                elif parsed.path=="/source-frame":
                    q=parse_qs(parsed.query,max_num_fields=4)
                    require(set(q)=={"asset","tick"} and all(len(a)==1 for a in q.values()),"Invalid source request")
                    self.reply(200,work.source_frame(q["asset"][0],int(q["tick"][0])),"image/png")
                elif parsed.path=="/source-proxy-frame":
                    self.allowed(True)
                    q=parse_qs(parsed.query,max_num_fields=2,strict_parsing=True)
                    require(set(q)=={"asset","tick"} and all(len(a)==1 for a in q.values())
                            and re.fullmatch(r"[0-9]{1,10}",q["tick"][0]),"Invalid source proxy frame request")
                    self.reply(200,work.source_proxy_frame(q["asset"][0],int(q["tick"][0])),"image/png")
                elif parsed.path=="/proxy-media":
                    q=parse_qs(parsed.query,max_num_fields=1)
                    require(set(q)=={"revision"} and len(q["revision"])==1,"Invalid proxy request")
                    self.send_proxy(int(q["revision"][0]))
                elif parsed.path=="/download":
                    q=parse_qs(parsed.query,max_num_fields=1)
                    ident=q.get("job",[""])[0]
                    with work.lock:
                        job=work.jobs.get(ident)
                        require(job and job["status"]=="verified","Verified output unavailable")
                        name=filename(job["name"])
                    f=work.output/name
                    require(f.is_file() and not f.is_symlink(),"Output unavailable")
                    from studio import digest
                    require(digest(f)==job["receipt"]["output_sha256"],"Output changed after verification")
                    self.send_response(200)
                    self.send_header("Content-Type","application/octet-stream")
                    self.send_header("Content-Length",str(f.stat().st_size))
                    self.send_header("Content-Disposition",f'attachment; filename="{name}"')
                    self.send_header("Cache-Control","no-store")
                    self.end_headers()
                    with f.open("rb") as stream:
                        while block:=stream.read(1024*1024): self.wfile.write(block)
                else: self.reply(404,{"error":"Unknown route"})
            except (StudioError,RangeError,ValueError,KeyError,OSError,subprocess.SubprocessError) as e:
                if isinstance(e,(BrokenPipeError,ConnectionResetError)): return
                self.reply(409 if ("stale" in str(e) or "busy" in str(e)) else 400,{"error":str(e)[:400]})
        def do_POST(self):
            try:
                self.allowed(True)
                if self.path == "/recovery-restore":
                    self.reply(200,recovery.restore(self.read_json()))
                elif recovery_only: self.reply(404,{"error":"Unknown recovery route"})
                elif self.path == "/asset-bins":
                    import sqlite3
                    from studio_catalog_bins import change_bin

                    body = self.read_json()
                    require(bin_slot.acquire(blocking=False), "Manual bins are busy verifying an asset. Try again.")
                    try:
                        result = change_bin(work.root, body)
                    except (OSError, sqlite3.Error) as error:
                        raise StudioError("Manual bin change failed. Check source files, permissions and free space.") from error
                    finally:
                        bin_slot.release()
                    self.reply(200, result)
                elif self.path == "/asset-collections":
                    import sqlite3
                    from studio_catalog_collections import change_collection
                    try:
                        result = change_collection(work.root, self.read_json())
                    except (OSError, sqlite3.Error) as error:
                        raise StudioError("Saved collection change failed. Check free disk space and file permissions.") from error
                    self.reply(200, result)
                elif self.path=="/markers-edit":
                    # A 512-entry snapshot can exceed the normal edit message cap.
                    self.reply(200,work.edit_markers(self.read_json(384*1024)))
                elif self.path=="/edit": self.reply(200,work.edit(self.read_json()))
                elif self.path=="/gbr-preview":
                    self.reply(200,work.prepare_gbr(self.read_json()))
                elif self.path=="/source-proxy":
                    self.reply(202,work.start_source_proxy(self.read_json()))
                elif self.path=="/source-proxy-cancel":
                    self.reply(202,work.cancel_source_proxy(self.read_json()))
                elif self.path=="/proxy":
                    q=self.read_json()
                    require(set(q)=={"revision"},"Invalid proxy request")
                    self.reply(202,work.start_proxy(q["revision"]))
                elif self.path=="/export":
                    q=self.read_json()
                    self.reply(202,{"job":work.export(q["name"],q["revision"])})
                elif self.path=="/import":
                    label=unquote(self.headers.get("X-File-Name",""),errors="strict")
                    require(0<len(label)<=160 and label not in {".",".."} and
                            not any(c in label for c in "/\\\n\r\0"),"Invalid local file name")
                    length=int(self.headers.get("Content-Length",0))
                    require(0<length<=64*1024*1024,"Browser preview import limit: 64 MiB")
                    work.reserve_ingest()
                    try:
                        with tempfile.TemporaryDirectory(dir=work.root,prefix=".studio-ui-input-") as d:
                            file=Path(d)/label
                            with file.open("xb") as out:
                                while length:
                                    b=self.rfile.read(min(1024*1024,length))
                                    require(b,"Incomplete upload");out.write(b);length-=len(b)
                            result=work.import_file(file,label,self.headers.get("X-Frame-Rate","24"),
                                                    self.headers.get("X-Discard-Audio")=="yes")
                        self.reply(200,{"asset":result})
                    finally: work.release_ingest()
                else: self.reply(404,{"error":"Unknown route"})
            except (StudioError,RangeError,ValueError,KeyError,OSError,subprocess.SubprocessError) as e:
                if isinstance(e,(BrokenPipeError,ConnectionResetError)): return
                self.reply(409 if any(tag in str(e) for tag in ("stale", "already exists", "busy")) else 400,{"error":str(e)[:400]})
        def log_message(self,*args):
            pass
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("project",type=Path,nargs="?")
    p.add_argument("--create",action="store_true")
    p.add_argument("--codec")
    p.add_argument("--goya",required=True,help="goya-studio compiler executable")
    p.add_argument("--check",action="store_true")
    p.add_argument("--port",type=int,default=0)
    p.add_argument("--gbr-preview",action="store_true",help="enable local verified GBR-style preview experiments")
    args=p.parse_args()
    scenes=load_collection(goya=args.goya)
    if args.check:
        print(f"Goya validated {len(scenes['nodes'])} scenes"); return
    if not args.project: p.error("project is required")
    if args.create: Project(args.project,create=True).close()
    work=Workspace(args.project,args.codec,gbr_preview=args.gbr_preview)
    s=make_server(work,scenes,args.port)
    print(f"http://127.0.0.1:{s.server_port}",flush=True)
    try: s.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        s.server_close()
        work.close()

if __name__=="__main__":
    main()
