#!/usr/bin/env python3
"""Sample live memory of one Linux benchmark process and its descendants."""
import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

PROC = Path("/proc")
MAX_PROCESSES = 64
MAX_TASKS = 256
MAX_PID_CANDIDATES = 4096
MAX_PROC_BYTES = 16 * 1024
PR_SET_CHILD_SUBREAPER = 36


class Incomplete(RuntimeError):
    """A process left the tree or the observer could not complete one sweep."""


@dataclass(frozen=True)
class Process:
    pid: int
    start: int
    parent: int
    group: int
    session: int
    state: str
    threads: int

    def identity(self):
        return self.pid, self.start, self.parent, self.group, self.session

    @property
    def live(self):
        return self.state not in {"Z", "X", "x"}


def bounded_read(path):
    with path.open("rb") as f:
        data = f.read(MAX_PROC_BYTES + 1)
    if len(data) > MAX_PROC_BYTES:
        raise Incomplete("procfs record exceeded byte budget")
    return data


def process(pid):
    raw = bounded_read(PROC/str(pid)/"stat")
    # comm in parentheses can contain spaces and closing parentheses.
    fields = raw.rsplit(b") ", 1)[-1].split()
    try:
        return Process(pid, int(fields[19]), int(fields[1]), int(fields[2]), int(fields[3]),
                       fields[0].decode("ascii"), int(fields[17]))
    except (ValueError, IndexError) as exc:
        raise Incomplete("unreadable process identity") from exc


def group_members(root):
    # Not every kernel exposes /proc/PID/task/TID/children. Ask Linux for
    # candidates' group IDs *before* opening any process-specific files.
    # A new session leader owns this otherwise unrelated group namespace.
    members = []
    examined = 0
    with os.scandir(PROC) as entries:
        for directory in entries:
            if not directory.name.isascii() or not directory.name.isdecimal():
                continue
            examined += 1
            if examined > MAX_PID_CANDIDATES:
                raise Incomplete("process membership scan exceeded PID budget")
            pid = int(directory.name)
            try:
                if os.getpgid(pid) != root.group or os.getsid(pid) != root.session:
                    continue
            except ProcessLookupError:
                continue
            members.append(pid)
            if len(members) > MAX_PROCESSES:
                raise Incomplete("process budget reached")
    if root.pid not in members:
        raise Incomplete("benchmark already exited")
    return members, examined


def memory_kib(pid, mode):
    base = PROC/str(pid)
    if mode == "rss":
        fields = bounded_read(base/"statm").split()
        try:
            return int(fields[1]) * os.sysconf("SC_PAGE_SIZE") // 1024
        except (ValueError, IndexError) as exc:
            raise Incomplete("RSS not available") from exc
    for line in bounded_read(base/"smaps_rollup").splitlines():
        if line.startswith(b"Pss:"):
            try:
                value, unit = line.split()[1:]
                if unit != b"kB":
                    raise ValueError("unexpected procfs units")
                return int(value)
            except ValueError as exc:
                raise Incomplete("PSS not available") from exc
    raise Incomplete("PSS not available")


def sweep(root, mode):
    members, examined = group_members(root)
    known = []
    tasks = total = root_kib = 0
    for pid in members:
        item = process(pid)
        if item.group != root.group or item.session != root.session:
            raise Incomplete("process identity/group changed during sweep")
        if not item.live:
            if pid == root.pid:
                raise Incomplete("benchmark already exited")
            continue
        if pid == root.pid and item.identity() != root.identity():
            raise Incomplete("benchmark process identity changed")
        tasks += item.threads
        if tasks > MAX_TASKS:
            raise Incomplete("thread budget reached")
        kib = memory_kib(pid, mode)
        total += kib
        if pid == root.pid:
            root_kib = kib
        known.append(item)
    for item in known:
        again = process(item.pid)
        if not again.live or again.identity() != item.identity():
            raise Incomplete("process changed during sweep")
    return {"combined_kib": total, "benchmark_kib": root_kib, "descendants_kib": total-root_kib,
            "processes": len(known), "threads": tasks, "pid_candidates_examined": examined}


def enable_subreaper():
    syscalls = ctypes.CDLL(None, use_errno=True)
    if syscalls.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0):
        err = ctypes.get_errno()
        raise OSError(err, "could not enable owned-process cleanup")


@contextmanager
def interrupts():
    pending = []
    def record(signum, _frame):
        if not pending:
            pending.append(signum)
    previous = {s: signal.signal(s, record) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield pending
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def ended(pid):
    # WNOWAIT preserves the leader PID until its process group is cleaned.
    return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None


def cleanup(child):
    for signum in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(child.pid, signum)
        except ProcessLookupError:
            break
        if signum == signal.SIGTERM:
            time.sleep(.15)
    try:
        code = child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        return None, False
    # Subreaping keeps orphaned ordinary group children from becoming
    # zombies in environments whose init does not promptly reap them.
    until = time.monotonic() + 1
    while time.monotonic() < until:
        try:
            pid, _ = os.waitpid(-child.pid, os.WNOHANG)
        except ChildProcessError:
            return code, True
        if pid == 0:
            time.sleep(.01)
    return code, False


def measure(command, mode, interval, timeout):
    enable_subreaper()
    scopes = {
        "pss": "PSS apportions shared pages, including sharing with processes outside the tree.",
        "rss": "The RSS sum can count the same shared pages in several processes.",
    }
    started = time.monotonic()
    with interrupts() as pending:
        child = subprocess.Popen(command, start_new_session=True)
        peak = None
        attempts = complete = with_descendants = skipped_ticks = 0
        total_sweep = longest_sweep = 0.0
        discarded = {}
        next_due, deadline = started, started + timeout
        reason = "completed"
        root = None
        try:
            while not ended(child.pid):
                now = time.monotonic()
                if pending:
                    reason = "interrupted"
                    break
                if now >= deadline:
                    reason = "timeout"
                    break
                if now < next_due:
                    time.sleep(min(.05, next_due-now, deadline-now))
                    continue
                attempts += 1
                sweep_start = now
                try:
                    if root is None:
                        root = process(child.pid)
                        if (not root.live or root.group != child.pid
                                or root.session != child.pid or root.parent != os.getpid()):
                            raise Incomplete("could not identify benchmark process group")
                    snapshot = sweep(root, mode)
                except (Incomplete, OSError) as exc:
                    category = str(exc) if isinstance(exc, Incomplete) else "procfs entry unavailable"
                    discarded[category] = discarded.get(category, 0) + 1
                else:
                    complete += 1
                    with_descendants += snapshot["processes"] > 1
                    if peak is None or snapshot["combined_kib"] > peak["combined_kib"]:
                        peak = {**snapshot, "sweep_started_ms": round((sweep_start-started)*1000, 3),
                                "sweep_finished_ms": round((time.monotonic()-started)*1000, 3)}
                now = time.monotonic()
                sweep_elapsed = now - sweep_start
                total_sweep += sweep_elapsed
                longest_sweep = max(longest_sweep, sweep_elapsed)
                next_due += interval
                if next_due <= now:
                    missed = int((now-next_due)/interval) + 1
                    skipped_ticks += missed
                    next_due += missed * interval
        finally:
            elapsed = time.monotonic() - started
            code, cleaned = cleanup(child)
    return {"schema": "vvf-studio.sampled-process-tree-memory/1",
            "metric": mode.upper(), "sharing_note": scopes[mode],
            "scope": "whole benchmark invocation; observer excluded; ordinary inherited process group",
            "timing_note": "serial procfs sweeps are non-atomic and can miss or mix adjacent peaks",
            "sample_interval_ms": round(interval*1000), "process_cap": MAX_PROCESSES, "thread_cap": MAX_TASKS,
            "pid_candidates_cap": MAX_PID_CANDIDATES,
            "attempted_samples": attempts, "complete_samples": complete,
            "samples_with_descendants": with_descendants, "discarded_sweeps": discarded,
            "skipped_cadence_ticks": skipped_ticks, "sampled_peak": peak,
            "sampling_wall_ms": round(total_sweep*1000, 3),
            "longest_sweep_ms": round(longest_sweep*1000, 3),
            "observed_invocation_ms": round(elapsed*1000, 3),
            "benchmark_exit_code": code, "completion": reason,
            "interruption_signal": pending[0] if pending else None,
            "group_cleanup_complete": cleaned,
            "cleanup_scope": "normal inherited process-group children; detached sessions are not covered"}


def save_report(report, path):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".sampled-memory-", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(report, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--report", type=Path, required=True, help="new report file, independent of benchmark stdout")
    cli.add_argument("--mode", choices=("pss","rss"), default="pss")
    cli.add_argument("--interval-ms",type=int,default=200)
    cli.add_argument("--timeout-s",type=int,default=600)
    cli.add_argument("command", nargs=argparse.REMAINDER)
    args = cli.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not sys.platform.startswith("linux") or not hasattr(os,"waitid"):
        cli.error("Linux procfs and waitid are required")
    if not command or not 50 <= args.interval_ms <= 5000 or not 1 <= args.timeout_s <= 3600:
        cli.error("specify a command, interval of 50–5000 ms, and timeout of 1–3600 s")
    if not args.report.parent.is_dir() or os.path.lexists(args.report):
        cli.error("report must be a new file in an existing directory")
    try:
        result = measure(command, args.mode, args.interval_ms/1000, args.timeout_s)
        save_report(result,args.report)
    except OSError as exc:
        cli.exit(2, f"Memory sampler: {exc}\n")
    if result["completion"] == "timeout":
        return 124
    if result["completion"] == "interrupted":
        return 128 + (result["interruption_signal"] or signal.SIGINT)
    code = result["benchmark_exit_code"]
    if code:
        return code if code > 0 else 128-code
    if not result["group_cleanup_complete"] or not result["complete_samples"]:
        print("Memory sampler: no complete sample or incomplete cleanup; inspect the report", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
