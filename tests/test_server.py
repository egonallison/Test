import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        os.environ["CELLO_PRACTICE_HOME"] = str(base / "home")
        import importlib
        import cello_practice
        cls.cp = importlib.reload(cello_practice)

        cls.scores = base / "Scores"
        (cls.scores / "Suzuki Book 1").mkdir(parents=True)
        (cls.scores / "Suzuki Book 1" / "Minuet 1.mscz").write_bytes(b"x")
        (cls.scores / "Bach Prelude.musicxml").write_text("<score-partwise/>")
        (cls.scores / "Etude.pdf").write_bytes(b"%PDF-1.4 test")
        (cls.scores / "notes.txt").write_text("ignored")
        (base / "secret.mscz").write_bytes(b"secret")
        cls.cp.update_state({"scoresDir": str(cls.scores)})

        cls.server = cls.cp.make_server(0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def req(self, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                   headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_lists_only_score_files(self):
        status, body = self.req("/api/scores")
        self.assertEqual(status, 200)
        paths = sorted(s["path"] for s in json.loads(body)["scores"])
        self.assertEqual(paths, ["Bach Prelude.musicxml", "Etude.pdf", "Suzuki Book 1/Minuet 1.mscz"])

    def test_playlist_position_persists(self):
        pl = [{"id": "a", "name": "Book 2", "listId": "PL123", "index": 6, "time": 192.5,
               "videoId": "abc", "total": 20}]
        status, _ = self.req("/api/state", {"playlists": pl, "activePlaylist": "a"})
        self.assertEqual(status, 200)
        state = json.loads(self.req("/api/state")[1])
        self.assertEqual(state["playlists"][0]["index"], 6)
        self.assertEqual(state["playlists"][0]["time"], 192.5)
        self.assertEqual(state["activePlaylist"], "a")
        # and it survives on disk
        on_disk = json.loads(self.cp.STATE_FILE.read_text())
        self.assertEqual(on_disk["playlists"][0]["videoId"], "abc")

    def test_path_traversal_refused(self):
        status, _ = self.req("/api/score-file?path=../secret.mscz")
        self.assertEqual(status, 403)
        status, _ = self.req("/api/open", {"path": "../secret.mscz"})
        self.assertEqual(status, 403)

    def test_cross_origin_post_refused(self):
        status, _ = self.req("/api/state", {"playlists": []}, {"Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    def test_pdf_preview_served(self):
        status, body = self.req("/api/preview?path=Etude.pdf")
        self.assertEqual(status, 200)
        self.assertTrue(body.startswith(b"%PDF"))

    def test_opened_is_recorded(self):
        self.req("/api/opened", {"path": "Etude.pdf"})
        self.req("/api/opened", {"path": "Etude.pdf"})
        h = json.loads(self.req("/api/state")[1])["scoreHistory"]["Etude.pdf"]
        self.assertEqual(h["count"], 2)

    def test_static_pages(self):
        self.assertEqual(self.req("/")[0], 200)
        self.assertEqual(self.req("/static/app.js")[0], 200)
        self.assertEqual(self.req("/static/../cello_practice.py")[0], 404)


if __name__ == "__main__":
    unittest.main()
