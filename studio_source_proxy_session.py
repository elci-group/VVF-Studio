"""One private low-priority Source Monitor cache, separate from exact work slots."""

import json
import os
import re
import secrets
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

from studio import HASH, Video, index, require
from studio_source_proxy import open_proxy

PROCESS_TIMEOUT = 180
ROOT = Path(__file__).resolve().parent


class SourceProxySession:
    def __init__(self, root, native_vvf=None):
        self.root, self.native_vvf = Path(root), native_vvf
        self.lock = threading.Lock()
        self.read_slot = threading.BoundedSemaphore(1)
        self.store = self.proc = self.waiter = self.cache = None
        self.status = None
        self.reader = self.reader_scope = None
        self.closed = False

    def snapshot(self):
        with self.lock:
            return dict(self.status) if self.status else None

    def _command(self, asset, target):
        nice = shutil.which("nice") if sys.platform.startswith("linux") else None
        return ([nice, "-n", "8"] if nice else []) + [
            sys.executable, "-B", str(ROOT / "studio_source_proxy.py"), "--background",
            *(["--vvf", self.native_vvf] if self.native_vvf else []),
            str(self.root), asset, "build", str(target),
        ]

    @staticmethod
    def _signal(proc, what):
        try:
            if os.name == "posix":
                os.killpg(proc.pid, what)
            elif what == signal.SIGTERM:
                proc.terminate()
            else:
                proc.kill()
        except ProcessLookupError:
            pass


    def _forget_reader(self):
        # The read slot serializes access, replacement and cancellation;
        # only the current request's Project is used for binding checks.
        scope,self.reader_scope,self.reader=self.reader_scope,None,None
        if scope:
            scope.__exit__(None,None,None)

    def start(self, asset):
        require(isinstance(asset, str) and HASH.fullmatch(asset), "Invalid proxy asset ID")
        require(self.read_slot.acquire(blocking=False), "Source proxy reader busy; retry")
        try:
            with self.lock:
                require(not self.closed, "Source proxy session closed")
                if self.status and self.status["asset"] == asset and self.status["status"] in {"ready","running"}:
                    return dict(self.status)
                require(self.proc is None, "Source proxy worker busy; retry")
                self._forget_reader()
                if self.store:
                    self.store.cleanup()
                self.cache = None
                self.store = tempfile.TemporaryDirectory(dir=self.root, prefix=".studio-source-preview-")
                target = Path(self.store.name) / f"{asset}.vsp"
                target.unlink(missing_ok=True)
                command = self._command(asset, target)
                proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, start_new_session=(os.name=="posix"))
                self.proc = proc
                build = secrets.token_hex(16)
                self.status = {"asset":asset,"build":build,"status":"running","can_cancel":os.name=="posix"}
                self.waiter = threading.Thread(target=self._wait, args=(asset,build,target,proc), daemon=False)
                try:
                    self.waiter.start()
                except BaseException:
                    self._signal(proc, signal.SIGKILL)
                    proc.communicate()
                    self.proc = None
                    self.waiter = None
                    self.status = {"asset":asset, "status":"failed", "error":"Source proxy worker could not start"}
                    raise
                return dict(self.status)
        finally:
            self.read_slot.release()

    def cancel(self, asset, build):
        require(isinstance(asset,str) and HASH.fullmatch(asset)
                and isinstance(build,str) and re.fullmatch(r"[a-f0-9]{32}",build), "Invalid proxy cancellation")
        require(os.name=="posix", "Source proxy cancellation requires a POSIX worker")
        with self.lock:
            status=self.status or {}
            require(not self.closed and self.proc is not None and status.get("status")=="running"
                    and status.get("asset")==asset and status.get("build")==build,
                    "No matching active source proxy build")
            # SIGKILL is confined to the process group created for this user-initiated
            # job; the waiter, not the HTTP thread, reaps and removes its staging.
            self._signal(self.proc,signal.SIGKILL)
            self.status={**status,"status":"cancelling"}
            return dict(self.status)

    def _wait(self, asset, build, target, proc):
        result = {"asset":asset,"status":"failed","error":"Source proxy preparation failed"}
        try:
            stdout, _ = proc.communicate(timeout=PROCESS_TIMEOUT)
            if proc.returncode == 0 and len(stdout)<4096 and target.is_file() and not target.is_symlink():
                meta = json.loads(stdout)
                if (meta.get("asset")==asset and meta.get("profile")=="source-proxy-only"
                        and all(type(meta.get(key)) is int and meta[key]>0 for key in ("width","height","frames"))):
                    result = {**meta,"status":"ready"}
        except subprocess.TimeoutExpired:
            self._signal(proc,signal.SIGKILL)
            proc.communicate()
            result["error"] = "Source proxy preparation timed out"
        except (ValueError,TypeError,AttributeError,OSError):
            pass
        finally:
            result["build"]=build
            with self.lock:
                cancelled=(self.status or {}).get("status")=="cancelling"
                ready=result["status"]=="ready" and not cancelled
                try:
                    if not ready and not self.closed and self.store:
                        self.store.cleanup()
                        self.store=None
                except OSError:
                    result={"asset":asset,"build":build,"status":"failed","error":"Source proxy cleanup failed"}
                    cancelled=False
                finally:
                    if not self.closed:
                        self.status={"asset":asset,"build":build,"status":"cancelled"} if cancelled else result
                        self.cache=target if ready else None
                    self.proc=None

    def frame(self, project, asset, tick):
        require(self.read_slot.acquire(blocking=False), "Source proxy reader busy; retry")
        try:
            with self.lock:
                target=self.cache
                require(not self.closed and self.status and self.status["asset"]==asset and target is not None,
                        "Requested source proxy is not ready for this asset")
                require(index(tick,"source proxy frame") < self.status["frames"], "Source proxy frame outside source")
            try:
                if self.reader is None:
                    scope=open_proxy(project,asset,target)
                    source=scope.__enter__()
                    # Never retain a SQLite-backed Project from an earlier request.
                    source.project=None
                    self.reader,self.reader_scope=source,scope
                source=self.reader
                data=source.frame(tick,project=project)
                video=Video(source.width, source.height, source.video.num, source.video.den, source.video.count)
            except (ValueError,OSError):
                self._forget_reader()
                with self.lock:
                    if not self.closed and target==self.cache:
                        self.cache=None
                        self.status={"asset":asset,"status":"failed","error":"Source proxy failed validation; prepare it again"}
                raise
            with self.lock:
                require(not self.closed and target==self.cache, "Source proxy became stale")
            return video,data
        finally:
            self.read_slot.release()

    def close(self):
        with self.lock:
            self.closed=True
            proc, waiter, store = self.proc,self.waiter,self.store
            self.status=self.cache=None
        if proc:
            self._signal(proc,signal.SIGTERM)
        if waiter:
            waiter.join(timeout=3)
            if waiter.is_alive() and proc:
                self._signal(proc,signal.SIGKILL)
                waiter.join()
        with self.read_slot:
            self._forget_reader()
            if store:
                store.cleanup()
