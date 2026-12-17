"""Explicit interchange trial using the official OpenTimelineIO 0.18.1 reader."""
import json
from pathlib import Path
import sys
import unittest

try:
    import opentimelineio as otio
except ModuleNotFoundError:
    raise SystemExit("Install OpenTimelineIO 0.18.1: python3 -m pip install opentimelineio==0.18.1")

if otio.__version__ != "0.18.1":
    raise SystemExit(f"Expected OpenTimelineIO 0.18.1, got {otio.__version__}; pin opentimelineio==0.18.1")

sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
from test_interchange_import import ConformTests


class OfficialConformTrial(ConformTests):
    def test_official_otio_roundtrip_and_independently_constructed_timeline(self):
        timeline = otio.adapters.read_from_file(str(self.otio))
        self.assertEqual([x.name for x in timeline.tracks], ["V1", "V3", "A1"])
        self.assertEqual(timeline.tracks[1][1].range_in_parent().start_time.value, 2)
        self.assertEqual(timeline.tracks[0][0].source_range.start_time.value, 1)
        payload = json.loads(otio.adapters.write_to_string(timeline, adapter_name="otio_json"))
        self.assertEqual(self.plan(payload)["graph"], self.source.state()["graph"])

        rate = 24000 / 1001
        span = lambda a, n: otio.opentime.TimeRange(otio.opentime.RationalTime(a, rate),
                                                  otio.opentime.RationalTime(n, rate))
        origin = otio.schema.Timeline(name="Independent fixture")
        origin.tracks.append(otio.schema.Track(
            name="Unlabelled picture", kind=otio.schema.TrackKind.Video,
            children=[otio.schema.Clip(name="silent", source_range=span(2, 3),
                                       media_reference=otio.schema.ExternalReference(target_url="https://invalid"))]))
        payload = json.loads(otio.adapters.write_to_string(origin, adapter_name="otio_json"))
        report = self.plan(payload, {"V1:0":self.b})
        self.assertEqual(report["graph"], {"clips":[{"asset":self.b,"in":2,"out":5}]})
        self.assertEqual(report["timebase"], {"num":1001,"den":24000})


if __name__ == "__main__":
    tests = unittest.TestSuite([OfficialConformTrial("test_official_otio_roundtrip_and_independently_constructed_timeline")])
    result = unittest.TextTestRunner(verbosity=2).run(tests)
    sys.exit(0 if result.testsRun == 1 and not result.skipped and result.wasSuccessful() else 1)
