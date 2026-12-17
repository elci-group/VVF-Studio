"""Local web safety and recovery endpoint tests."""
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import struct
import tempfile
import threading
import unittest

from professional import make_server
from studio import Project
from studio_recovery import auto_checkpoints
from studio_recovery_ui import RecoveryWorkspace


class RecoveryHTTPTests(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        home = Path(session.name)
        self.root = home / "original"
        source = home / "source.rgbv"
        source.write_bytes(b"RGBV" + struct.pack("<IIIII", 1, 1, 1, 24, 2) + bytes(range(6)))
        project = Project(self.root, create=True)
        try:
            self.identity = project.import_rgbv(source)
            project.command({"op": "append", "asset": self.identity, "in": 0, "out": 2}, 0, "append")
        finally:
            project.close()
        self.corrupt = b"damaged original database"
        (self.root / "project.sqlite3").write_bytes(self.corrupt)
        self.destination = home / "original-recovered-r1"
        self.server = make_server(RecoveryWorkspace(self.root), None, 0, recovery_only=True)
        self.address = f"127.0.0.1:{self.server.server_port}"
        self.worker = threading.Thread(target=self.server.serve_forever)
        self.worker.start()
        self.addCleanup(self.close_server)
        status, body, raw_headers = self.get("/recovery")
        self.assertEqual(status, 200)
        self.token = re.search(rb'name="studio-session" content="([^"]+)"', body)[1].decode()
        self.cookie = raw_headers["set-cookie"].partition(";")[0]
        self.valid = {"Cookie": self.cookie, "X-Studio-Token": self.token}

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()

    def get(self, route, headers=None):
        return self.call("GET", route, headers=headers)

    def call(self, method, route, payload=None, headers=None):
        headers = dict(headers or {})
        if payload is not None:
            payload = json.dumps(payload)
            headers["Content-Type"] = "application/json"
        connection = HTTPConnection(self.address, timeout=5)
        try:
            connection.request(method, route, payload, headers)
            response = connection.getresponse()
            return response.status, response.read(), dict((k.lower(), v) for k, v in response.getheaders())
        finally:
            connection.close()

    def test_auth_origin_scoping_and_no_arbitrary_paths(self):
        self.assertEqual(self.get("/recovery-list")[0], 400)
        self.assertEqual(self.get("/recovery-list", {"X-Studio-Token": self.token})[0], 400)
        self.assertEqual(self.get("/recovery-list", {**self.valid, "Origin": "https://not-local.example"})[0], 400)
        self.assertEqual(self.get("/recovery-list", {**self.valid, "Host": "not-local.example"})[0], 400)
        self.assertEqual(self.get("/recovery-list?path=/tmp/a", self.valid)[0], 400)
        self.assertEqual(self.get("/state")[0], 404)
        self.assertEqual(self.call("POST", "/edit", {}, self.valid)[0], 404)
        self.assertEqual(self.call("POST", "/recovery-restore", {"revision": 1})[0], 400)
        for body in ({"revision": 1, "path": "/tmp/elsewhere"}, {"revision": "../1"}, {"revision": True}, {"revision": 9}):
            self.assertEqual(self.call("POST", "/recovery-restore", body, self.valid)[0], 400)
        self.assertFalse(self.destination.exists())

    def test_recovers_exact_copy_and_refuses_overwrite(self):
        status, body, _ = self.get("/recovery-list", self.valid)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"project": "original", "checkpoints": [{"revision": 1}]})
        status, body, _ = self.call("POST", "/recovery-restore", {"revision": 1}, self.valid)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"project": self.destination.name,
                         "revision": 1, "assets": 1, "original_unchanged": True})
        recovered = Project(self.destination)
        try:
            self.assertEqual(recovered.frame(1)[1], bytes(range(3, 6)))
        finally:
            recovered.close()
        digest = (self.destination / "project.sqlite3").read_bytes()
        self.assertEqual(self.call("POST", "/recovery-restore", {"revision": 1}, self.valid)[0], 409)
        self.assertEqual((self.destination / "project.sqlite3").read_bytes(), digest)
        self.assertEqual((self.root / "project.sqlite3").read_bytes(), self.corrupt)

    def test_separate_ports_do_not_clobber_session_cookies(self):
        other = make_server(RecoveryWorkspace(self.root), None, 0, recovery_only=True)
        worker = threading.Thread(target=other.serve_forever)
        worker.start()
        connection = HTTPConnection(f"127.0.0.1:{other.server_port}", timeout=5)
        try:
            connection.request("GET", "/recovery")
            response = connection.getresponse()
            other_cookie = response.getheader("Set-Cookie").partition(";")[0]
            other_token = re.search(rb'name="studio-session" content="([^"]+)"', response.read())[1].decode()
            self.assertNotEqual(other_cookie.split("=")[0], self.cookie.split("=")[0])
            jar = "; ".join((self.cookie, other_cookie))
            self.assertEqual(self.get("/recovery-list", {"Cookie": jar, "X-Studio-Token": self.token})[0], 200)
            connection.request("GET", "/recovery-list", headers={"Cookie": jar, "X-Studio-Token": other_token})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            response.read()
        finally:
            connection.close()
            other.shutdown()
            other.server_close()
            worker.join()

    def test_rejects_mislabeled_checkpoint_before_publishing(self):
        row, = auto_checkpoints(self.root)
        prior = Path(row["path"])
        prior.rename(prior.with_name("auto-00000000000000000002.checkpoint"))
        status, body, _ = self.call("POST", "/recovery-restore", {"revision": 2}, self.valid)
        self.assertEqual(status, 400)
        self.assertIn("revision changed", json.loads(body)["error"])
        self.assertFalse((self.root.parent / "original-recovered-r2").exists())
