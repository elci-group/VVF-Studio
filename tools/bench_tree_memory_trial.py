"""Owned Linux fixtures for process-tree memory attribution and cleanup."""
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import bench_tree_memory as profiler

WRAPPER = Path(__file__).with_name("bench_tree_memory.py")
ALLOC_KIB = 44*1024

ALLOCATION = """
import mmap
def allocate(kib):
    region=mmap.mmap(-1,kib*1024)
    for step in range(0,kib*1024,4096):
        region[step]=1
    return region
"""
CHILD = ALLOCATION + f"""
import time
data=allocate({ALLOC_KIB})
print('child allocation ready',flush=True)
time.sleep(.65)
"""
PARENT = ALLOCATION + f"""
import subprocess,sys,threading,time
data=allocate({ALLOC_KIB})
if sys.argv[1]=='separate':
    time.sleep(.65)
    data.close()
def descendant():
    sub=subprocess.Popen([sys.executable,'-c',{CHILD!r}],stdout=subprocess.PIPE,text=True)
    assert sub.stdout.readline().strip()=='child allocation ready'
    assert sub.wait(timeout=4)==0
t=threading.Thread(target=descendant)
t.start();t.join(timeout=5)
assert not t.is_alive()
if sys.argv[1]=='joint':
    data.close()
print('owned fixture benchmark stdout preserved',flush=True)
"""
LINGERING = """
from pathlib import Path
import os,subprocess,sys,time
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'])
Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}')
time.sleep(float(sys.argv[2]))
"""


class TreeMemoryTrial(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="vvf-tree-memory-")))

    def args(self, report, *command, timeout=6, mode="pss"):
        return [sys.executable,str(WRAPPER),"--report",str(report),"--interval-ms","50",
                "--timeout-s",str(timeout),"--mode",mode,"--", sys.executable, "-c", *command]

    def read(self, report):
        return json.loads(report.read_bytes())

    def trial(self, name):
        report=self.home/f"{name}.json"
        p=subprocess.run(self.args(report,PARENT,name),capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual(p.stdout,b"owned fixture benchmark stdout preserved\n")
        d=self.read(report)
        self.assertGreater(d["samples_with_descendants"],0)
        self.assertGreater(d["complete_samples"],3)
        self.assertEqual(d["sampled_peak"]["combined_kib"],
                         d["sampled_peak"]["benchmark_kib"]+d["sampled_peak"]["descendants_kib"])
        self.assertEqual(d["sampled_peak"]["processes"],2)
        self.assertTrue(d["group_cleanup_complete"])
        return d

    def test_equal_per_process_allocations_separate_vs_simultaneous(self):
        joint,separate=self.trial("joint"),self.trial("separate")
        difference=joint["sampled_peak"]["combined_kib"]-separate["sampled_peak"]["combined_kib"]
        self.assertGreater(difference,ALLOC_KIB*.65)
        self.assertIn("apportions shared pages",joint["sharing_note"])
        print("PSS peaks (KiB): simultaneous",joint["sampled_peak"]["combined_kib"],
              "non-overlap",separate["sampled_peak"]["combined_kib"],flush=True)

    def test_rss_explicit_and_shared_page_caveat(self):
        path=self.home/"rss.json"
        p=subprocess.run(self.args(path,"import time; time.sleep(.35)",mode="rss"),capture_output=True,timeout=5)
        self.assertEqual(p.returncode,0,p.stderr.decode())
        d=self.read(path)
        self.assertEqual(d["metric"],"RSS")
        self.assertIn("in several processes",d["sharing_note"])
        self.assertGreater(d["sampled_peak"]["benchmark_kib"],0)

    def check_reaped(self, pid_file):
        for pid in map(int,pid_file.read_text().split()):
            self.assertFalse(Path(f"/proc/{pid}").exists(),f"owned process {pid} remained")

    def test_normal_exit_reaps_lingering_child(self):
        report=self.home/"normal.json"
        pids=self.home/"normal.pids"
        p=subprocess.run(self.args(report,LINGERING,str(pids),".35"),capture_output=True,timeout=8)
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertTrue(self.read(report)["group_cleanup_complete"])
        self.check_reaped(pids)

    def test_timeout_cleans_up_only_owned_group(self):
        report=self.home/"timeout.json"
        pids=self.home/"timeout.pids"
        p=subprocess.run(self.args(report,LINGERING,str(pids),"20",timeout=1),
                         capture_output=True,timeout=8)
        self.assertEqual(p.returncode,124,p.stderr.decode())
        d=self.read(report)
        self.assertEqual(d["completion"],"timeout")
        self.assertTrue(d["group_cleanup_complete"])
        self.check_reaped(pids)

    def test_interrupt_cleans_up_only_owned_group(self):
        report=self.home/"interrupt.json"
        pids=self.home/"interrupt.pids"
        p=subprocess.Popen(self.args(report,LINGERING,str(pids),"20"),
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            until=time.monotonic()+3
            while not pids.exists() and time.monotonic()<until:
                time.sleep(.01)
            self.assertTrue(pids.exists(),"benchmark child did not become ready")
            p.send_signal(signal.SIGTERM)
            stdout,stderr=p.communicate(timeout=6)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=3)
        self.assertEqual(p.returncode,143,stderr.decode())
        self.assertEqual(stdout,b"")
        d=self.read(report)
        self.assertEqual(d["completion"],"interrupted")
        self.assertEqual(d["interruption_signal"],signal.SIGTERM)
        self.assertTrue(d["group_cleanup_complete"])
        self.check_reaped(pids)

    def test_incomplete_sweeps_cannot_publish_zero_as_measurement(self):
        with patch.object(profiler,"sweep",side_effect=profiler.Incomplete("synthetic sweep loss")):
            report=profiler.measure([sys.executable,"-c","import time; time.sleep(.22)"],
                                    "pss",.05,3)
        self.assertIsNone(report["sampled_peak"])
        self.assertEqual(report["complete_samples"],0)
        self.assertGreater(report["discarded_sweeps"]["synthetic sweep loss"],0)
        self.assertTrue(report["group_cleanup_complete"])


if __name__=="__main__":
    if not sys.platform.startswith("linux"):
        raise SystemExit("This explicit fixture trial needs Linux procfs and a working Python")
    unittest.main(verbosity=2)
