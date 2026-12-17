"""The Media Catalogue HTTP filter is read-only and bound to the local session."""
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

from professional import Workspace, load_collection, make_server
from studio import Project


class AssetCatalogHTTPTest(unittest.TestCase):
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        home = Path(store.name)
        root = home / "working-project"
        p = Project(root, create=True)
        try:
            p.db.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?)", ("a" * 64, "River shot", 3840, 2160, 1, 24, 72))
        finally:
            p.close()
        self.workspace = Workspace(root)
        self.server = make_server(self.workspace, load_collection(), 0)
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.worker = threading.Thread(target=self.server.serve_forever)
        self.worker.start()
        self.addCleanup(self.close_server)
        code, body, headers = self.request("GET", "/asset-catalog")
        self.assertEqual(code, 200)
        token = re.search(rb'name="studio-session" content="([^"]+)"', body)[1].decode()
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        self.valid = {"Cookie": cookie, "X-Studio-Token": token}

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()
        self.workspace.close()

    def request(self, method, path, headers=None, payload=None):
        connection = HTTPConnection(self.host, timeout=5)
        try:
            actual = dict(headers or {})
            body = None
            if payload is not None:
                actual["Content-Type"] = "application/json"
                body = json.dumps(payload)
            connection.request(method, path, body=body, headers=actual)
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def test_requires_cookie_token_and_origin_and_no_arbitrary_route_inputs(self):
        self.assertEqual(self.request("GET", "/asset-search")[0], 400)
        self.assertEqual(self.request("GET", "/asset-search", {"X-Studio-Token": self.valid["X-Studio-Token"]})[0], 400)
        self.assertEqual(self.request("GET", "/asset-search", {**self.valid, "Origin": "https://example.test"})[0], 400)
        self.assertEqual(self.request("GET", "/asset-search", {**self.valid, "Host": "example.test"})[0], 400)
        for prefix in ("path=/tmp/other", "query=lorem&query=ipsum", "limit=201", "width=-1", "height=0", "after=../../x"):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.request("GET", "/asset-search?" + prefix, self.valid)[0], 400)
        self.assertEqual(self.request("POST", "/asset-search", self.valid)[0], 404)

    def test_returns_filtered_metadata_only_and_does_not_open_workspace_state(self):
        url = "/asset-search?query=river&representation=offline&width=3840&audio=absent&limit=1"
        self.workspace.state = lambda: self.fail("catalog hit the full Workspace state endpoint")
        code, body, headers = self.request("GET", url, self.valid)
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        result = json.loads(body)
        self.assertEqual(result["project"], "working-project")
        row, = result["assets"]
        self.assertEqual(row["label"], "River shot")
        self.assertEqual(row["video"]["height"], 2160)
        self.assertNotIn(str(self.workspace.root), body.decode())
        self.assertIsNone(result["next_after"])

    def test_damaged_catalog_reports_actionable_failure(self):
        (self.workspace.root / "project.sqlite3").write_bytes(b"damaged")
        code, body, _ = self.request("GET", "/asset-search", self.valid)
        self.assertEqual(code, 400)
        self.assertIn("use recovery", json.loads(body)["error"])
        self.assertNotIn(str(self.workspace.root), body.decode())

    def test_saved_search_writes_require_session_origin_and_exact_command_fields(self):
        command = {"op":"save", "name":"Aircheck", "filters":{"query":"river", "width":3840}}
        route = "/asset-collections"
        self.assertEqual(self.request("GET", route)[0], 400)
        self.assertEqual(self.request("POST", route, payload=command)[0], 400)
        self.assertEqual(self.request("POST", route, {"Cookie":self.valid["Cookie"]}, command)[0], 400)
        self.assertEqual(self.request("POST", route, {**self.valid, "Origin":"https://other.invalid"}, command)[0], 400)
        self.assertEqual(self.request("POST", route, self.valid, {**command, "path":"/tmp/elsewhere"})[0], 400)
        self.assertEqual(json.loads(self.request("GET", route, self.valid)[1]), {"collections":[]})
        code, raw, _ = self.request("POST", route, self.valid, command)
        self.assertEqual(code, 200)
        created = json.loads(raw)
        saved, = created["collections"]
        self.assertEqual(saved, {"id": created["id"], "name":"Aircheck", "filters":command["filters"]})
        self.assertEqual(json.loads(self.request("GET", route, self.valid)[1]), {"collections":[saved]})
