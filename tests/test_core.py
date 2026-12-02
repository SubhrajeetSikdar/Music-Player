import json
import os
import tempfile
import unittest

from pro_music_player import core
from pro_music_player.core import ShuffleBag, Track, fmt_time


def _w(path, data=b""):
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def _r(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def make_tracks(n):
    return [Track(i, f"/music/{i}.mp3", f"Song {i}") for i in range(n)]


class FmtTimeTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(fmt_time(0), "0:00")
        self.assertEqual(fmt_time(65), "1:05")
        self.assertEqual(fmt_time(3599), "59:59")

    def test_negative_and_none(self):
        self.assertEqual(fmt_time(-5), "0:00")
        self.assertEqual(fmt_time(None), "0:00")


class ShuffleBagTests(unittest.TestCase):
    def test_every_track_once_per_cycle(self):
        tracks = make_tracks(20)
        bag = ShuffleBag()
        picked = [bag.pick(tracks) for _ in range(20)]
        self.assertEqual({id(t) for t in picked}, {id(t) for t in tracks})

    def test_stops_when_cycle_ends_without_refill(self):
        tracks = make_tracks(3)
        bag = ShuffleBag()
        for _ in range(3):
            self.assertIsNotNone(bag.pick(tracks, refill=False))
        self.assertIsNone(bag.pick(tracks, refill=False))

    def test_refills_when_allowed(self):
        tracks = make_tracks(3)
        bag = ShuffleBag()
        for _ in range(3):
            bag.pick(tracks)
        self.assertIsNotNone(bag.pick(tracks, refill=True))

    def test_current_excluded_on_fill(self):
        tracks = make_tracks(5)
        for _ in range(50):
            bag = ShuffleBag()
            self.assertIsNot(bag.pick(tracks, current=tracks[0]), tracks[0])

    def test_single_track_library(self):
        tracks = make_tracks(1)
        bag = ShuffleBag()
        self.assertIs(bag.pick(tracks, current=tracks[0]), tracks[0])

    def test_discard_and_stale_tracks(self):
        tracks = make_tracks(4)
        bag = ShuffleBag()
        bag.pick(tracks)
        bag.discard(tracks[1])
        remaining = [t for t in tracks if t is not tracks[0]]
        # a removed track must never be returned
        for _ in range(3):
            t = bag.pick(remaining[:2], refill=True)
            self.assertIn(t, remaining[:2])

    def test_empty_candidates(self):
        self.assertIsNone(ShuffleBag().pick([]))


class M3UTests(unittest.TestCase):
    def test_round_trip_and_relative_paths(self):
        with tempfile.TemporaryDirectory() as d:
            sub = os.path.join(d, "music")
            os.makedirs(sub)
            song = os.path.join(sub, "a.mp3")
            _w(song)

            pl = os.path.join(d, "list.m3u")
            with open(pl, "w", encoding="utf-8") as f:
                f.write("\ufeff#EXTM3U\n#EXTINF:1,x\nmusic/a.mp3\n\nhttp://radio.example/stream\n"
                        f"{song}\n")
            paths = core.parse_m3u(pl)
            self.assertEqual(len(paths), 2)                       # URL skipped
            self.assertEqual(os.path.normpath(paths[0]), os.path.normpath(song))
            self.assertTrue(all(os.path.isabs(p) for p in paths))

    def test_write(self):
        with tempfile.TemporaryDirectory() as d:
            pl = os.path.join(d, "out.m3u")
            t = Track(1, "/m/a.mp3", "A", "Artist", duration=12.7)
            core.write_m3u(pl, [t])
            text = _r(pl)
            self.assertIn("#EXTINF:12,Artist - A", text)
            self.assertIn("/m/a.mp3", text)


class FindAudioTests(unittest.TestCase):
    def test_recursive_filter_and_dedupe(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "x", "y"))
            for rel in ("a.mp3", "b.TXT", "x/c.FLAC", "x/y/d.ogg", "x/y/e.wav", "x/y/f.m4a"):
                open(os.path.join(d, rel), "wb").close()
            found = core.find_audio_files([d, os.path.join(d, "a.mp3")])
            names = sorted(os.path.basename(p) for p in found)
            self.assertEqual(names, ["a.mp3", "c.FLAC", "d.ogg", "e.wav"])

    def test_missing_path_ignored(self):
        self.assertEqual(core.find_audio_files(["/no/such/file.mp3"]), [])


class ConfigTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cfg.json")
            self.assertTrue(core.save_config({"volume": 0.5, "tracks": []}, path))
            self.assertEqual(core.load_config(path), {"volume": 0.5, "tracks": []})
            if os.name == "posix":
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(os.listdir(d), ["cfg.json"])         # no temp files left behind

    def test_corrupt_or_wrong_type_gives_empty(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cfg.json")
            self.assertEqual(core.load_config(path), {})           # missing
            _w(path, "{not json")
            self.assertEqual(core.load_config(path), {})
            _w(path, "[1, 2, 3]")
            self.assertEqual(core.load_config(path), {})

    def test_save_to_unwritable_dir_fails_quietly(self):
        self.assertFalse(core.save_config({"a": 1}, "/no/such/dir/cfg.json"))


class TrackCacheTests(unittest.TestCase):
    def test_uses_cache_when_file_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.mp3")
            _w(p, b"not really audio")
            t = Track(1, p, "Cached", "Art", "Alb", 99.0, True, 7, os.path.getmtime(p))
            back = core.track_from_cache(json.loads(json.dumps(t.to_cache())), 5)
            self.assertEqual((back.id, back.title, back.artist, back.duration), (5, "Cached", "Art", 99.0))
            self.assertTrue(back.favorite)
            self.assertEqual(back.plays, 7)

    def test_rereads_when_file_changed(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fresh.mp3")
            _w(p, b"x")
            item = dict(path=p, title="Stale", mtime=1.0, favorite=True, plays=2)
            back = core.track_from_cache(item, 1)
            self.assertNotEqual(back.title, "Stale")               # re-read -> filename fallback
            self.assertTrue(back.favorite)

    def test_bad_entries_are_dropped(self):
        self.assertIsNone(core.track_from_cache({}, 1))
        self.assertIsNone(core.track_from_cache({"path": "/definitely/missing.mp3"}, 1))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.mp3")
            _w(p, b"x")
            self.assertIsNone(core.track_from_cache({"path": p, "plays": "many"}, 1))


class ReadTrackTests(unittest.TestCase):
    def test_unreadable_file_falls_back_to_filename(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "My Song.mp3")
            _w(p, b"garbage")
            t = core.read_track(p, 3)
            self.assertEqual((t.id, t.title, t.artist, t.album), (3, "My Song", "Unknown", "Unknown"))

    def test_get_cover_on_bad_file_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.mp3")
            _w(p, b"garbage")
            self.assertIsNone(core.get_cover(p))
            self.assertIsNone(core.get_cover(os.path.join(d, "x.wav")))


if __name__ == "__main__":
    unittest.main()
