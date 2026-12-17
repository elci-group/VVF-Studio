"""Opt-in, local GBR-style preview experiment; no change to edit or delivery state."""
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns

from studio_playback import fingerprint

MAX_FRAMES = 32
MAX_VERIFIED_BYTES = 64 * 1024**2
MAX_RECIPE_BYTES = 1024**2
MAX_FRAMES_PER_BATCH = 4


@dataclass(frozen=True)
class Report:
    admitted: bool
    reason: str
    native_bytes: int
    compared_bytes: int
    retained_seed_bytes: int
    native_ns: int
    verify_ns: int


def _propose(frame, width, height):
    # Closed, local candidate set; no executable text or network response.
    # Try a solid pixel, then a repeated scanline (including exact integer ramps).
    return frame[:3] if frame==frame[:3]*(width*height) else frame[:width*3]


def _execute(seed, width, height):
    if type(seed) is not bytes:
        raise ValueError("invalid local recipe")
    if len(seed)==3:
        return seed*(width*height)
    if len(seed)==width*3:
        return seed*height
    raise ValueError("invalid local recipe width")


def _binding(playback):
    state = playback.project.state()
    from studio import bounded_json
    return (Path(playback.project.root).resolve(), playback.revision, playback.video,
            state["revision"], bounded_json(state["graph"]),
            tuple(tuple(row) for row in playback.spans),
            tuple(sorted((identity, str(path), video, stamp)
                         for identity, (path,video,stamp) in playback.sources.items())))


def _unchanged(playback):
    try:
        return all(fingerprint(path)==stamp for path,_,stamp in playback.sources.values())
    except OSError:
        return False


@dataclass(frozen=True)
class _Prepared:
    _binding: tuple
    _first: int
    _end: int
    _recipes: tuple


def prepare_preview(playback, first, end, *, gbr_opt_in=False):
    """Acquire canonical Studio frames once, screen recipes and compare every RGB byte."""
    if gbr_opt_in is not True:
        return None, Report(False,"disabled",0,0,0,0,0)
    if (type(first) is not int or type(end) is not int or not 0 <= first < end <= playback.count
        or end-first>MAX_FRAMES or (end-first)*playback.video.frame_bytes>MAX_VERIFIED_BYTES):
        return None, Report(False,"preview proof budget exceeded",0,0,0,0,0)
    width,height=playback.video.width,playback.video.height
    recipes, intern={}, {}
    got = compared = retained = native_ns = verify_ns = 0
    expected=first
    binding=_binding(playback)
    if binding[3]!=playback.revision:
        return None,Report(False,"stale project revision",0,0,0,0,0)
    start=perf_counter_ns()
    from contextlib import closing
    with closing(playback.batches(first, end, batch=1)) as canonical:
        for index,frames in canonical:
            native_ns+=perf_counter_ns()-start
            if index!=expected or len(frames)!=1 or len(frames[0])!=playback.video.frame_bytes:
                return None,Report(False,"native range order/length mismatch",got,compared,retained,native_ns,verify_ns)
            frame=frames[0]; got+=len(frame)
            start=perf_counter_ns()
            seed=_propose(frame,width,height)
            candidate=_execute(seed,width,height)
            exact=candidate==frame
            # Count checked bytes conservatively even when equality aborts early.
            compared+=len(frame)
            verify_ns+=perf_counter_ns()-start
            if not exact:
                return None, Report(False,"recipe failed exact comparison",got,compared,retained,native_ns,verify_ns)
            if seed not in intern:
                intern[seed]=seed; retained+=len(seed)
            if retained>MAX_RECIPE_BYTES:
                return None, Report(False,"recipe retention budget exceeded",got,compared,retained,native_ns,verify_ns)
            recipes[index]=intern[seed]
            expected+=1
            start=perf_counter_ns()
        native_ns+=perf_counter_ns()-start # includes native generator exit
    if expected!=end or _binding(playback)!=binding or not _unchanged(playback):
        return None, Report(False,"incomplete proof or changed source",got,compared,retained,native_ns,verify_ns)
    return _Prepared(binding,first,end,tuple(recipes[i] for i in range(first,end))), Report(
        True,"exact local preview recipes verified",got,compared,retained,native_ns,verify_ns)


def preview_batches(playback, first, end, *, prepared=None, gbr_opt_in=False, batch=2):
    """Return (used_GBR, iterator). Fallback is the original canonical batch stream."""
    if (gbr_opt_in is not True or type(first) is not int or type(end) is not int
        or type(batch) is not int or not 1<=batch<=MAX_FRAMES_PER_BATCH
        or type(prepared) is not _Prepared or not prepared._first<=first<end<=prepared._end
        or _binding(playback)!=prepared._binding or not _unchanged(playback)):
        return False, playback.batches(first,end,batch=batch)
    # Scope and verification are immutable; file changes mid-render refuse the
    # rest of the operation instead of combining two revisions in one preview.
    def batches():
        from studio import StudioError
        for pos in range(first,end,batch):
            if playback.project.state()["revision"]!=playback.revision or not _unchanged(playback):
                raise StudioError("source changed during verified preview; reopen canonical session")
            window=prepared._recipes[pos-prepared._first:min(pos+batch,end)-prepared._first]
            yield pos,tuple(_execute(seed,playback.video.width,playback.video.height) for seed in window)
    return True,batches()


def try_preview_frame(project, proof, tick):
    """Use a previous proof from another host request, or return None for native fallback.

    `project` must be the current thread's own Project. Never uses a saved
    SQLite connection or reads disk from an external proof. Proof objects
    remain private to the process and cannot be loaded from disk or clients.
    """
    if type(proof) is not _Prepared or type(tick) is not int or not proof._first<=tick<proof._end:
        return None
    root, revision, video, live, graph, _, sources=proof._binding
    if live!=revision or Path(project.root).resolve()!=root:
        return None
    from studio import bounded_json
    def current():
        try:
            state=project.state()
            return (state["revision"]==revision and bounded_json(state["graph"])==graph
                    and all(fingerprint(path)==stamp for _,path,_,stamp in sources))
        except (OSError, ValueError):
            return False
    if not current():
        return None
    rgb=_execute(proof._recipes[tick-proof._first],video.width,video.height)
    return (video,rgb) if current() else None
