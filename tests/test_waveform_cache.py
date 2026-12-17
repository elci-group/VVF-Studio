import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from studio import Project, StudioError, Video
from studio_audio import audio_path
from studio_waveform import timeline_waveform
from studio_waveform_cache import BLOCKS_PER_PAGE, WaveformCache


class ExactCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.project = Project(home / "project", create=True)
        self.addCleanup(self.project.close)
        video = Video(1,1,1,24,128)
        rgb = home / "source.rgbv"
        rgb.write_bytes(video.header() + bytes(range(3))*video.count)
        pcm = home / "source.pcm"
        self.data = [(i*97%59001-29500, i*613%59001-29500) for i in range(video.count*2000)]
        pcm.write_bytes(b"".join(struct.pack("<hh",*x) for x in self.data))
        self.asset = self.project.import_rgbv(rgb, pcm_path=pcm)
        self.project.command({"op":"append","asset":self.asset,"in":10,"out":110},0,"cache-link")
        self.cache = WaveformCache()

    def expected(self,start,end,bins,source_in=10):
        total = (end-start)*2000
        offset = (start+source_in)*2000
        result=[]
        for i in range(bins):
            a,b=i*total//bins,(i+1)*total//bins
            left,right=zip(*self.data[offset+a:offset+b])
            result.append({"start_sample":start*2000+a,"end_sample":start*2000+b,
                           "left":[min(left),max(left)],"right":[min(right),max(right)]})
        return result

    def request(self,start=2,end=80,bins=101,revision=1, **opts):
        return timeline_waveform(self.project,revision,start,end,bins,cache=self.cache,**opts)

    def test_exact_overlap_with_distinct_bins_and_requested_pcm_io_only(self):
        cold = self.request()
        self.assertEqual(cold["points"],self.expected(2,80,101))
        self.assertEqual(cold["pcm_bytes_read"],78*2000*4)
        self.assertEqual(cold["cache"]["hit_blocks"],0)
        self.assertGreater(cold["cache"]["miss_blocks"],0)
        original=os.pread
        with patch("studio_waveform.os.pread",wraps=original) as reads:
            warm = self.request(5,81,109)
        self.assertEqual(warm["points"],self.expected(5,81,109))
        self.assertGreater(warm["cache"]["hit_blocks"],0)
        self.assertLess(warm["pcm_bytes_read"],(81-5)*2000*4//4)
        self.assertEqual(warm["pcm_bytes_read"],sum(c.args[1] for c in reads.call_args_list))
        lo,hi=(5+10)*2000*4,(81+10)*2000*4
        self.assertTrue(all(lo<=c.args[2] and c.args[2]+c.args[1]<=hi
                            for c in reads.call_args_list))
        again=self.request(5,81,109)
        self.assertEqual(again["points"],warm["points"])
        self.assertLessEqual(again["pcm_bytes_read"],warm["pcm_bytes_read"])
        self.assertLess(again["cache"]["retained_bytes_estimate"],512*1024)

    def test_edit_clears_old_revision_generation(self):
        self.request()
        self.assertGreater(self.request()["cache"]["hit_blocks"],0)
        self.project.command({"op":"trim","clip":0,"in":15,"out":110},1,"cache-trim")
        with self.assertRaisesRegex(StudioError,"stale"):
            self.request()
        new=self.request(revision=2)
        self.assertEqual(new["cache"]["hit_blocks"],0)
        self.assertEqual(new["points"],self.expected(2,80,101,15))

    def test_same_size_sidecar_rewrite_with_restored_mtime_cannot_reuse_peaks(self):
        old=self.request()
        pcm=audio_path(self.project,self.asset)
        stamp=pcm.stat()
        sample=(2+10)*2000
        with pcm.open("r+b") as f:
            f.seek(sample*4);f.write(struct.pack("<hh",-32768,32767))
        os.utime(pcm,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
        self.data[sample]=(-32768,32767)
        new=self.request()
        self.assertNotEqual(old["points"],new["points"])
        self.assertEqual(new["points"],self.expected(2,80,101))
        self.assertEqual(new["cache"]["hit_blocks"],0)
        pcm.unlink()
        blank=self.request()
        self.assertTrue(all(row["left"]==[0,0] and row["right"]==[0,0] for row in blank["points"]))
        self.assertEqual(blank["cache"]["pages"],0)

    def test_hard_page_eviction_keeps_exact_peaks(self):
        self.cache=WaveformCache(max_pages=1)
        for start,end in ((0,6),(55,68),(0,6)):
            result=self.request(start,end,9)
            self.assertEqual(result["points"],self.expected(start,end,9))
            self.assertEqual(result["cache"]["pages"],1)
            self.assertEqual(result["cache"]["payload_bytes"],BLOCKS_PER_PAGE*8)
            self.assertLess(result["cache"]["retained_bytes_estimate"],10000)

    def test_expired_request_and_mid_read_deadline_fail_closed(self):
        with patch("studio_waveform.monotonic",return_value=9), patch(
                "studio_waveform.os.pread",side_effect=AssertionError("unexpected PCM read")):
            with self.assertRaisesRegex(StudioError,"deadline"):
                self.request(deadline=8)
        now=0
        original=os.pread
        def read(fd,size,offset):
            nonlocal now
            actual=original(fd,size,offset)
            now=2
            return actual
        with patch("studio_waveform.monotonic",side_effect=lambda:now), patch(
                "studio_waveform.os.pread",side_effect=read):
            with self.assertRaisesRegex(StudioError,"deadline"):
                self.request(deadline=1)
        self.assertEqual(len(self.cache.pages),0)
        self.assertEqual(self.request()["points"],self.expected(2,80,101))
