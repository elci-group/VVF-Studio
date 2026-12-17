"""Loopback HTTP boundary for opt-in manual bins."""
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from professional import Workspace, load_collection, make_server
from studio import Project, Video
from studio_catalog_bins import change_bin


class ManualBinsHTTP(unittest.TestCase):
    def setUp(self):
        session = tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        home = Path(session.name)
        self.root = home / "working-project"
        p = Project(self.root, create=True)
        try:
            seed = home / "clip.rgbv"
            seed.write_bytes(Video(1, 1, 1, 24, 2).header() + bytes(range(6)))
            self.media_id = p.import_rgbv(seed, "Interview")
        finally:
            p.close()
        self.workspace = Workspace(self.root)
        self.s = make_server(self.workspace, load_collection(), 0)
        self.host = f"127.0.0.1:{self.s.server_port}"
        self.worker = threading.Thread(target=self.s.serve_forever)
        self.worker.start()
        self.addCleanup(self.close_server)
        code, html, headers = self.request("GET", "/asset-catalog")
        self.assertEqual(code, 200)
        token = re.search(rb'name="studio-session" content="([^"]+)"', html)[1].decode()
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.valid = {"Cookie": cookie, "X-Studio-Token": token}

    def close_server(self):
        self.s.shutdown()
        self.s.server_close()
        self.worker.join()
        self.workspace.close()

    def request(self, method, path, headers=None, payload=None):
        headers = dict(headers or {})
        body = None
        if payload is not None:
            body = json.dumps(payload)
            headers["Content-Type"] = "application/json"
        connection = HTTPConnection(self.host, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def write(self, payload):
        return self.request("POST", "/asset-bins", self.valid, payload)

    def test_authentication_strict_inputs_and_read_only_empty_list(self):
        create = {"op":"create", "name":"Selects"}
        self.assertEqual(self.request("GET", "/asset-bins")[0], 400)
        self.assertEqual(self.request("POST", "/asset-bins", payload=create)[0], 400)
        self.assertEqual(self.request("POST", "/asset-bins", {"Cookie":self.valid["Cookie"]}, create)[0], 400)
        self.assertEqual(self.request("POST", "/asset-bins", {**self.valid, "Origin":"https://other.invalid"}, create)[0], 400)
        self.assertEqual(self.request("POST", "/asset-bins", {**self.valid, "Host":"other.invalid"}, create)[0], 400)
        self.assertEqual(self.write({**create,"path":"/tmp/elsewhere"})[0], 400)
        self.assertEqual(self.write({"op":"open","id":"a"*32})[0], 400)
        for query in ("", "id=../../x", "id=x&id=y", "id=x&path=/tmp/a", "id=x&limit=400"):
            self.assertEqual(self.request("GET", "/asset-bin-members?" + query, self.valid)[0], 400)
        self.assertEqual(json.loads(self.request("GET", "/asset-bins", self.valid)[1]), {"bins":[]})
        self.assertFalse((self.root / ".studio-catalog").exists())

    def test_membership_saved_and_removed_without_media_or_edit_DB_changes(self):
        source = self.root / "assets" / f"{self.media_id}.rgbv"
        before_av, before_db = source.read_bytes(), (self.root / "project.sqlite3").read_bytes()
        code, body, _ = self.write({"op":"create","name":"Selects"})
        self.assertEqual(code, 200)
        ident = json.loads(body)["id"]
        request = {"op":"add","id":ident,"asset_id":self.media_id}
        self.assertEqual(self.write({**request,"asset_id":"b"*64})[0], 400)
        self.assertEqual(self.write({**request,"id":"b"*32})[0], 400)
        self.assertEqual(self.write(request)[0], 200)
        code, body, headers = self.request("GET", "/asset-bin-members?id=" + ident, self.valid)
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        member, = json.loads(body)["members"]
        self.assertEqual(member, {"asset_id":self.media_id,"label":"Interview","status":"present"})
        self.assertNotIn(str(self.root), body.decode())
        self.assertEqual(self.write({**request,"op":"remove"})[0], 200)
        self.assertEqual(json.loads(self.request("GET","/asset-bin-members?id="+ident,self.valid)[1])["members"], [])
        self.assertEqual(source.read_bytes(), before_av)
        self.assertEqual((self.root / "project.sqlite3").read_bytes(), before_db)

    def test_one_mutation_slot_does_not_block_listing(self):
        entered, release = threading.Event(), threading.Event()

        def during(root, body):
            entered.set()
            if not release.wait(5):
                raise AssertionError("manual bin test failed to release first writer")
            return change_bin(root, body)

        finished = []
        first = threading.Thread(target=lambda: finished.append(self.write({"op":"create","name":"First"})))
        with patch("studio_catalog_bins.change_bin", side_effect=during):
            first.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.write({"op":"create","name":"Second"})[0], 409)
                self.assertEqual(self.request("GET","/asset-bins",self.valid)[0], 200)
            finally:
                release.set()
                first.join(5)
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0][0], 200)
