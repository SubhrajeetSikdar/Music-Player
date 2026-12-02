import http.server
import os
import tempfile
import threading
import unittest
from unittest import mock

from pro_music_player import online_services as online
from pro_music_player.online_services import ServiceError


class _Handler(http.server.BaseHTTPRequestHandler):
    """Tiny local server so the downloader can be tested without the internet."""

    def do_GET(self):
        if self.path == "/song.mp3":
            self._send(200, b"ID3" + b"x" * 1000, "audio/mpeg")
        elif self.path == "/noext":
            self._send(200, b"y" * 500, "audio/ogg; charset=binary")
        elif self.path == "/page":
            self._send(200, b"<html></html>", "text/html")
        elif self.path == "/big.flac":
            self._send(200, b"z" * (3 * 1024 * 1024), "audio/flac")
        elif self.path == "/json":
            self._send(200, b'{"ok": true}', "application/json")
        elif self.path == "/badjson":
            self._send(200, b"nope", "application/json")
        else:
            self._send(404, b"missing", "text/plain")

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):   # client hung up (size-limit test)
            pass

    def log_message(self, *args):
        pass


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.object(online, "CACHE_DIR", self._tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    def test_downloads_and_caches(self):
        seen = []
        path = online.download_audio(self.base + "/song.mp3", progress=lambda d, t: seen.append((d, t)))
        self.assertTrue(path.endswith(".mp3"))
        self.assertEqual(os.path.getsize(path), 1003)
        self.assertEqual(seen[-1], (1003, 1003))
        # second call is served from the cache (works even with the server gone)
        self.assertEqual(online.download_audio(self.base + "/song.mp3"), path)
        self.assertEqual([f for f in os.listdir(self._tmp.name) if f.endswith(".part")], [])

    def test_extension_from_content_type(self):
        self.assertTrue(online.download_audio(self.base + "/noext").endswith(".ogg"))

    def test_rejects_non_audio(self):
        with self.assertRaises(ServiceError):
            online.download_audio(self.base + "/page")

    def test_rejects_bad_scheme_and_empty(self):
        for bad in ("ftp://x/y.mp3", "file:///etc/passwd", "not a url", ""):
            with self.assertRaises(ServiceError, msg=bad):
                online.download_audio(bad)

    def test_http_error(self):
        with self.assertRaises(ServiceError) as cm:
            online.download_audio(self.base + "/nothing.mp3")
        self.assertIn("404", str(cm.exception))

    def test_size_limit_leaves_no_partial_file(self):
        with self.assertRaises(ServiceError) as cm:
            online.download_audio(self.base + "/big.flac", max_mb=1)
        self.assertIn("larger", str(cm.exception))
        self.assertEqual(os.listdir(self._tmp.name), [])

    def test_connection_refused_is_service_error(self):
        with self.assertRaises(ServiceError):
            online.download_audio("http://127.0.0.1:1/x.mp3")

    def test_http_json(self):
        self.assertEqual(online.http_json(self.base + "/json"), {"ok": True})
        with self.assertRaises(ServiceError):
            online.http_json(self.base + "/badjson")
        with self.assertRaises(ServiceError):
            online.http_json("http://127.0.0.1:1/")


class MappingTests(unittest.TestCase):
    def test_spotify_track_mapping(self):
        raw = dict(uri="spotify:track:1", id="1", name="Song", duration_ms=185000,
                   artists=[{"name": "A"}, {"name": "B"}],
                   album={"name": "Alb", "images": [{"url": "http://img"}]},
                   external_urls={"spotify": "http://open"})
        t = online._spotify_track(raw)
        self.assertEqual((t["title"], t["artist"], t["album"]), ("Song", "A, B", "Alb"))
        self.assertEqual((t["duration"], t["art"], t["url"]), (185.0, "http://img", "http://open"))
        self.assertIsNone(online._spotify_track(None))

    def test_spotify_episode_uses_show_name(self):
        t = online._spotify_track(dict(name="Ep", show={"name": "Podcast"}, images=[{"url": "u"}]))
        self.assertEqual((t["artist"], t["art"]), ("Podcast", "u"))

    def test_spotify_playlist_mapping(self):
        p = online.SpotifyService._playlist(dict(uri="u", id="i", name="Mix",
                                                 owner={"display_name": "me"}, tracks={"total": 12}))
        self.assertEqual((p["kind"], p["album"], p["artist"]), ("playlist", "12 tracks", "me"))

    def test_apple_song_mapping(self):
        svc = online.AppleMusicService({"apple_storefront": "GB"})
        self.assertEqual(svc.storefront, "gb")
        s = svc._song(dict(id="9", type="songs", attributes=dict(
            name="S", artistName="Ar", albumName="Al", durationInMillis=60000,
            artwork={"url": "http://a/{w}x{h}.jpg"})))
        self.assertEqual((s["title"], s["duration"], s["art"]), ("S", 60.0, "http://a/300x300.jpg"))
        self.assertEqual(s["url"], "https://music.apple.com/gb/song/9")

    def test_apple_search_without_credentials_uses_itunes(self):
        svc = online.AppleMusicService({})
        fake = {"results": [dict(trackName="T", artistName="A", collectionName="C",
                                 trackTimeMillis=1000, artworkUrl100="u", trackViewUrl="v", trackId=1),
                            dict(artistName="no track name")]}
        with mock.patch.object(online, "http_json", return_value=fake) as hj:
            out = svc.search("hello world")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["title"], "T")
        self.assertIn("term=hello+world", hj.call_args[0][0])

    def test_developer_token_requires_credentials(self):
        with self.assertRaises(ServiceError):
            online.AppleMusicService({}).developer_token()


class SpotifyErrorTests(unittest.TestCase):
    def _err(self, status, reason="", msg=""):
        return mock.Mock(http_status=status, reason=reason, msg=msg)

    def test_explanations(self):
        svc = online.SpotifyService()
        self.assertIn("No active Spotify device", svc._explain(self._err(404, "NO_ACTIVE_DEVICE")))
        self.assertIn("Premium", svc._explain(self._err(403, "PREMIUM_REQUIRED")))
        self.assertIn("expired", svc._explain(self._err(401)))
        self.assertIn("403", svc._explain(self._err(403)))
        self.assertIn("rate limit", svc._explain(self._err(429)))

    def test_connect_without_spotipy(self):
        with mock.patch.object(online, "HAS_SPOTIPY", False):
            with self.assertRaises(ServiceError):
                online.SpotifyService().connect("cid")


if __name__ == "__main__":
    unittest.main()
