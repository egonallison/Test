import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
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
        cls.videos = base / "Cello Backtrack"
        (cls.videos / "Suzuki").mkdir(parents=True)
        (cls.videos / "Suzuki" / "Minuet.mp4").write_bytes(bytes(range(256)) * 4)
        (cls.videos / "Old.avi").write_bytes(b"avi")
        (cls.videos / "readme.txt").write_text("ignored")
        cls.cp.update_state({"videosDir": str(cls.videos)})

        cls.server = cls.cp.make_server(0)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def req(self, path, body=None, headers=None):
        if isinstance(body, dict) and path not in ("/api/instruments", "/api/pick-folder"):
            body = {"instrument": self.cp.load_state()["activeInstrument"], **body}
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                   headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_browse_lists_visible_subfolders(self):
        status, body = self.req("/api/browse?path=" + urllib.parse.quote(str(self.videos)))
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["dirs"], ["Suzuki"])
        self.assertEqual(data["parent"], str(self.videos.parent))

    def test_pick_folder_falls_back_without_a_display(self):
        env = {k: os.environ.pop(k) for k in ("DISPLAY", "WAYLAND_DISPLAY") if k in os.environ}
        try:
            if sys.platform.startswith("linux"):
                status, body = self.req("/api/pick-folder", {"title": "x"})
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body), {"unavailable": True})
        finally:
            os.environ.update(env)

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
        self.assertEqual(on_disk["data"][on_disk["activeInstrument"]]["playlists"][0]["videoId"], "abc")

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

    def test_lists_videos(self):
        vids = {v["path"]: v for v in json.loads(self.req("/api/videos")[1])["videos"]}
        minuet, old = str(self.videos / "Suzuki" / "Minuet.mp4"), str(self.videos / "Old.avi")
        self.assertEqual(sorted(vids), sorted([old, minuet]))   # full paths
        self.assertEqual(vids[minuet]["folder"], "Suzuki")
        self.assertTrue(vids[minuet]["playable"])
        self.assertFalse(vids[old]["playable"])

    def test_video_range_request(self):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/video-file?path=Suzuki/Minuet.mp4",
                                   headers={"Range": "bytes=10-19"})
        with urllib.request.urlopen(r) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers["Content-Range"], "bytes 10-19/1024")
            self.assertEqual(resp.read(), bytes(range(10, 20)))
        status, body = self.req("/api/video-file?path=Suzuki/Minuet.mp4")
        self.assertEqual((status, len(body)), (200, 1024))
        self.assertEqual(self.req("/api/video-file?path=../Scores/Etude.pdf")[0], 403)

    def test_video_progress_saved(self):
        self.req("/api/video-progress", {"path": "Suzuki/Minuet.mp4", "time": 83.5, "duration": 200,
                                         "finished": False, "started": True})
        st = json.loads(self.req("/api/state")[1])
        key = str(self.videos / "Suzuki" / "Minuet.mp4")
        self.assertEqual(st["lastVideo"], key)
        self.assertEqual(st["videoProgress"][key]["time"], 83.5)
        self.assertEqual(st["videoProgress"][key]["count"], 1)

    def test_playlist_survives_folder_change(self):
        from urllib.parse import quote
        other = Path(self.tmp.name) / "Elsewhere"
        other.mkdir(exist_ok=True)
        clip = other / "Scales.webm"
        clip.write_bytes(b"webm" * 10)
        stray = other / "Stray.webm"
        stray.write_bytes(b"webm")
        # not in the videos folder and not in a playlist: refused
        self.assertEqual(self.req("/api/video-file?path=" + quote(str(clip)))[0], 403)
        self.req("/api/state", {"localPlaylists": [{"id": "x", "name": "Mixed", "index": 0,
                                                     "items": [str(self.videos / "Suzuki" / "Minuet.mp4"), str(clip)]}]})
        self.assertEqual(self.req("/api/video-file?path=" + quote(str(clip)))[0], 200)
        self.assertEqual(self.req("/api/video-file?path=" + quote(str(stray)))[0], 403)
        r = json.loads(self.req("/api/videos")[1])
        self.assertEqual([v["path"] for v in r["playlistVideos"]], [str(clip)])
        # change the videos folder: the playlist's videos are all still playable
        self.req("/api/videos-dir", {"dir": str(other)})
        try:
            r = json.loads(self.req("/api/videos")[1])
            self.assertEqual([v["path"] for v in r["playlistVideos"]], [str(self.videos / "Suzuki" / "Minuet.mp4")])
            self.assertTrue(r["playlistVideos"][0]["playable"])
            self.assertEqual(self.req("/api/video-file?path=" + quote(str(self.videos / "Suzuki" / "Minuet.mp4")))[0], 200)
        finally:
            self.req("/api/videos-dir", {"dir": str(self.videos)})
            self.req("/api/state", {"localPlaylists": []})

    def test_old_relative_playlists_are_migrated(self):
        self.cp.update_state({"localPlaylists": [{"id": "o", "name": "Old", "index": 0,
                                                   "items": ["Suzuki/Minuet.mp4", "Gone.mp4"]}],
                              "videoProgress": {"Suzuki/Minuet.mp4": {"time": 12}}, "lastVideo": "Suzuki/Minuet.mp4"})
        self.cp.migrate_video_paths()
        st = self.cp.load_state()
        full = str(self.videos / "Suzuki" / "Minuet.mp4")
        self.assertEqual(st["localPlaylists"][0]["items"], [full, str(self.videos / "Gone.mp4")])
        self.assertEqual(st["videoProgress"][full]["time"], 12)
        self.assertEqual(st["lastVideo"], full)
        self.cp.update_state({"localPlaylists": [], "videoProgress": {}, "lastVideo": None})

    def test_local_playlists_persist(self):
        pl = [{"id": "w", "name": "Warm-up", "items": ["Suzuki/Minuet.mp4"], "index": 0}]
        pl[0]["items"] = [str(self.videos / "Suzuki" / "Minuet.mp4")]
        self.req("/api/state", {"localPlaylists": pl, "activeLocalPlaylist": "w"})
        st = json.loads(self.req("/api/state")[1])
        self.assertEqual(st["localPlaylists"][0]["items"], [str(self.videos / "Suzuki" / "Minuet.mp4")])
        self.assertEqual(st["activeLocalPlaylist"], "w")
        # saving the YouTube playlists must not touch the local ones
        self.req("/api/state", {"playlists": [], "activePlaylist": None})
        self.assertEqual(len(json.loads(self.req("/api/state")[1])["localPlaylists"]), 1)

    def test_static_pages(self):
        self.assertEqual(self.req("/")[0], 200)
        self.assertEqual(self.req("/static/app.js")[0], 200)
        self.assertEqual(self.req("/static/../cello_practice.py")[0], 404)


class InstrumentTest(unittest.TestCase):
    """Each instrument has its own folders, playlists and practice log."""

    def setUp(self):
        import importlib
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CELLO_PRACTICE_HOME"] = self.tmp.name
        import cello_practice
        self.cp = importlib.reload(cello_practice)

    def tearDown(self):
        self.tmp.cleanup()

    def test_old_single_instrument_file_becomes_cello(self):
        old = {"scoresDir": "/music/scores", "videosDir": "/music/videos", "musescorePath": "/bin/mscore",
               "playlists": [{"id": "y", "listId": "PL1"}], "localPlaylists": [{"id": "l", "items": []}]}
        self.cp.DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.cp.STATE_FILE.write_text(json.dumps(old))
        st = self.cp.load_state()
        self.assertEqual([i["name"] for i in st["instruments"]], ["Cello"])
        self.assertEqual(st["scoresDir"], "/music/scores")
        self.assertEqual(st["playlists"][0]["listId"], "PL1")
        self.assertEqual(st["musescorePath"], "/bin/mscore")
        self.cp.update_state({"scoresDir": "/music/scores2"})   # writes the new layout
        self.assertTrue((self.cp.DATA_DIR / "state.before-instruments.json").exists())
        self.assertEqual(json.loads(self.cp.STATE_FILE.read_text())["version"], 2)

    def test_instruments_are_separate(self):
        self.cp.update_state({"scoresDir": "/cello/scores", "musescorePath": "/bin/ms"})
        cello = self.cp.load_state()["activeInstrument"]
        piano = self.cp.add_instrument("Piano")["id"]
        st = self.cp.load_state()
        self.assertEqual(st["activeInstrument"], piano)
        self.assertEqual(st["scoresDir"], "")            # nothing carried over from cello
        self.assertEqual(st["musescorePath"], "/bin/ms")  # global settings are shared
        self.cp.update_state({"scoresDir": "/piano/scores"})
        self.cp.switch_instrument(cello)
        self.assertEqual(self.cp.load_state()["scoresDir"], "/cello/scores")
        with self.assertRaises(ValueError):
            self.cp.add_instrument("piano")               # duplicate name
        self.cp.delete_instrument(piano)
        self.assertEqual([i["name"] for i in self.cp.load_state()["instruments"]], ["Cello"])
        with self.assertRaises(ValueError):
            self.cp.delete_instrument(cello)              # can't delete the last one

    def test_late_save_after_switching_stays_with_its_instrument(self):
        cello = self.cp.load_state()["activeInstrument"]
        self.cp.update_state({"playlists": [{"id": "c", "listId": "PLcello"}]})
        sax = self.cp.add_instrument("Saxophone")["id"]      # now active
        server = self.cp.make_server(0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def post(path, body):
                r = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}{path}",
                                           data=json.dumps(body).encode(),
                                           headers={"Content-Type": "application/json"})
                urllib.request.urlopen(r).read()
            # What the old Cello page sends as it closes, after the switch:
            post("/api/state", {"playlists": [{"id": "c", "listId": "PLcello"}], "activePlaylist": "c",
                                "instrument": cello})
            post("/api/practice", {"seconds": 120, "date": "2026-12-14", "instrument": cello})
            # An old page (no instrument named) or one for a deleted instrument is refused.
            for stale in ({}, {"instrument": "gone"}):
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    post("/api/state", {"playlists": [{"id": "x", "listId": "PLold"}], **stale})
                self.assertEqual(cm.exception.code, 409)
                cm.exception.close()
        finally:
            server.shutdown()
            server.server_close()
        st = self.cp.load_state()
        self.assertEqual(st["activeInstrument"], sax)
        self.assertEqual(st["playlists"], [])
        self.assertEqual(st["practiceLog"], {})
        self.cp.switch_instrument(cello)
        st = self.cp.load_state()
        self.assertEqual(st["activePlaylist"], "c")
        self.assertEqual(st["practiceLog"], {"2026-12-14": 120})

    def test_practice_log(self):
        self.cp.log_practice(600, "2026-12-14")
        self.cp.log_practice(90, "2026-12-14")
        self.assertEqual(self.cp.log_practice(-60, "2026-12-14"), 630)
        self.assertEqual(self.cp.log_practice(-5000, "2026-12-13"), 0)   # never below zero
        self.cp.add_instrument("Violin")
        self.cp.log_practice(300, "2026-12-14")
        summary = {i["name"]: i["practiceLog"] for i in self.cp.practice_summary()["instruments"]}
        self.assertEqual(summary, {"Cello": {"2026-12-14": 630}, "Violin": {"2026-12-14": 300}})
        with self.assertRaises(ValueError):
            self.cp.log_practice(10, "yesterday")


class MuteTest(unittest.TestCase):
    MSCX = b"""<?xml version="1.0" encoding="UTF-8"?>
<museScore version="4.20"><Score>
  <Part id="1"><Instrument><Channel><program value="42"/></Channel></Instrument></Part>
  <Part id="2"><Instrument><Channel><program value="0"/></Channel></Instrument></Part>
</Score></museScore>"""

    def setUp(self):
        import cello_practice
        self.cp = cello_practice

    def test_mutes_only_selected_part(self):
        import xml.etree.ElementTree as ET
        out, ids = self.cp._mute_parts_in_mscx(self.MSCX, {0})
        parts = ET.fromstring(out).find("Score").findall("Part")
        self.assertEqual(parts[0].find(".//Channel/mute").text, "1")
        self.assertIsNone(parts[1].find(".//Channel/mute"))
        self.assertEqual(ids, {"1"})

    def test_musescore4_audiosettings(self):
        raw = json.dumps({"tracks": [
            {"partId": "1", "out": {"muted": False, "volumeDb": 0}},
            {"partId": "2", "out": {"muted": False, "volumeDb": 0}}]}).encode()
        data = json.loads(self.cp._mute_audiosettings(raw, {"1"}, {0}))
        self.assertTrue(data["tracks"][0]["out"]["muted"])
        self.assertFalse(data["tracks"][1]["out"]["muted"])

    def test_mscz_copy_is_muted(self):
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "song.mscz"
            with zipfile.ZipFile(src, "w") as z:
                z.writestr("song.mscx", self.MSCX)
                z.writestr("audiosettings.json", json.dumps({"tracks": [{"partId": "1", "out": {}}]}))
            work = Path(d) / "work"
            work.mkdir()
            out = self.cp._muted_copy(src, {0}, work)
            with zipfile.ZipFile(out) as z:
                self.assertIn(b"<mute>1</mute>", z.read("song.mscx"))
                self.assertTrue(json.loads(z.read("audiosettings.json"))["tracks"][0]["out"]["muted"])

    def test_positions_parsed_in_time_order(self):
        xml = """<score><elements>
          <element id="0" x="120" y="60" sx="240" sy="36" page="0"/>
          <element id="1" x="360" y="60" sx="240" sy="36" page="0"/></elements>
          <events><event elid="1" position="2000"/><event elid="0" position="0"/></events></score>"""
        elements, events = self.cp._parse_positions(xml)
        self.assertEqual(events, [(0, "0"), (2000, "1")])
        self.assertEqual(elements["1"]["x"], 360)


class PlaylistParseTest(unittest.TestCase):
    def test_current_and_old_page_layouts(self):
        import cello_practice as cp
        data = {"contents": {"items": [
            {"lockupViewModel": {"contentId": "CGoYY1k6XcA", "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                                 "contentImage": {"thumbnailViewModel": {"overlays": [{"thumbnailBottomOverlayViewModel": {
                                     "badges": [{"thumbnailBadgeViewModel": {"icon": {"sources": [{}]}, "text": "2:49"}}]}}]}},
                                 "metadata": {"lockupMetadataViewModel": {"title": {"content": "Fly Love"}}}}},
            {"lockupViewModel": {"contentId": "PLnotavideo", "contentType": "LOCKUP_CONTENT_TYPE_PLAYLIST"}},
            {"playlistVideoRenderer": {"videoId": "proy5Y8AH10", "title": {"runs": [{"text": "Nothing's Gonna"}]},
                                       "lengthText": {"simpleText": "4:01"}}},
            {"continuationItemRenderer": {}}]},
            "metadata": {"playlistMetadataRenderer": {"title": "Backtracks"}}}
        r = cp.parse_playlist_data(data)
        self.assertEqual(r["title"], "Backtracks")
        self.assertEqual([(v["id"], v["title"], v["duration"]) for v in r["videos"]],
                         [("CGoYY1k6XcA", "Fly Love", "2:49"), ("proy5Y8AH10", "Nothing's Gonna", "4:01")])
        self.assertTrue(r["truncated"])


if __name__ == "__main__":
    unittest.main()
