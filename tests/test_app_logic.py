"""Headless tests for the player's logic.

Tkinter and pygame are replaced by light fakes, so these run on any machine (CI included)
without a display or audio device. They check wiring and behaviour - playback order, shuffle,
repeat, sleep fade, Spotify mode switching, config round-trip - not pixels.
"""

import importlib
import os
import sys
import tempfile
import types
import unittest
from unittest import mock


# ------------------------------------------------------------------ fakes
class FakeVar:
    def __init__(self, master=None, value=""):
        self.v = value

    def get(self):
        return self.v

    def set(self, v):
        self.v = v

    def trace_add(self, *a, **k):
        pass


class Widget:
    def __init__(self, *args, **kwargs):
        self.kw = kwargs

    def __getattr__(self, name):          # any other Tk method is a harmless no-op
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None


class FakeEntry(Widget):
    pass


class FakeScale(Widget):
    """ttk.Scale calls its command from set() - the real widget did this at start-up."""

    def __init__(self, *a, command=None, **k):
        super().__init__(*a, **k)
        self.command, self.value = command, 0

    def set(self, v):
        self.value = v
        if self.command:
            self.command(str(v))

    def get(self):
        return self.value


class FakeListbox(Widget):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows = []

    def delete(self, *a):
        self.rows = []

    def insert(self, _i, text):
        self.rows.append(text)

    def curselection(self):
        return ()


class FakeTree(Widget):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows, self.sel = {}, []

    def insert(self, parent, index, iid=None, values=(), tags=()):
        self.rows[iid] = dict(values=values, tags=tags)

    def delete(self, *ids):
        for i in ids:
            self.rows.pop(i, None)

    def get_children(self):
        return list(self.rows)

    def exists(self, iid):
        return iid in self.rows

    def item(self, iid, values=None, tags=None):
        if values is not None:
            self.rows[iid]["values"] = values
        if tags is not None:
            self.rows[iid]["tags"] = tags

    def selection(self):
        return tuple(self.sel)

    def selection_set(self, ids):
        self.sel = list(ids)


class FakeRoot(Widget):
    def __init__(self):
        super().__init__()
        self.scheduled = []
        self.destroyed = False

    def geometry(self, g=None):
        return "1020x640+0+0"

    def after(self, ms, fn=None, *args):
        self.scheduled.append((ms, fn, args))
        return len(self.scheduled)

    def focus_get(self):
        return None

    def destroy(self):
        self.destroyed = True


class FakeMusic:
    def __init__(self):
        self.loaded = None
        self.busy = False
        self.volume = 1.0
        self.calls = []

    def load(self, p):
        self.loaded = p

    def play(self, start=0.0):
        self.busy = True
        self.calls.append(("play", start))

    def pause(self):
        self.calls.append(("pause",))

    def unpause(self):
        self.calls.append(("unpause",))

    def stop(self):
        self.busy = False
        self.calls.append(("stop",))

    def set_volume(self, v):
        self.volume = v

    def get_pos(self):
        return 2000

    def get_busy(self):
        return self.busy


def install_fakes():
    tk = types.ModuleType("tkinter")
    tk.END, tk.TclError = "end", type("TclError", (Exception,), {})
    tk.Tk = tk.Toplevel = tk.Menu = tk.Canvas = Widget
    tk.Entry, tk.Listbox, tk.StringVar = FakeEntry, FakeListbox, FakeVar
    ttk = types.ModuleType("tkinter.ttk")
    for n in ("Frame", "Label", "Button", "Combobox", "Notebook", "Scrollbar", "Style"):
        setattr(ttk, n, Widget)
    ttk.Entry, ttk.Scale, ttk.Treeview = FakeEntry, FakeScale, FakeTree
    dialogs = {n: mock.MagicMock() for n in
               ("colorchooser", "filedialog", "messagebox", "simpledialog")}
    tk.ttk = ttk
    for n, m in dialogs.items():
        setattr(tk, n, m)

    pg = types.ModuleType("pygame")
    pg.error = type("error", (Exception,), {})
    pg.mixer = types.SimpleNamespace(init=lambda: None, quit=lambda: None, music=FakeMusic())

    mods = {"tkinter": tk, "tkinter.ttk": ttk, "pygame": pg,
            **{f"tkinter.{n}": m for n, m in dialogs.items()}}
    return mods, dialogs


class AppTestCase(unittest.TestCase):
    def setUp(self):
        mods, self.dialogs = install_fakes()
        patcher = mock.patch.dict(sys.modules, mods)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in [m for m in sys.modules if m.startswith("pro_music_player.app")]:
            del sys.modules[name]
        self.addCleanup(lambda: sys.modules.pop("pro_music_player.app", None))
        self.app_mod = importlib.import_module("pro_music_player.app")
        self.music = sys.modules["pygame"].mixer.music

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_path = os.path.join(self._tmp.name, "cfg.json")
        cfg_patch = mock.patch("pro_music_player.core.CONFIG_PATH", self.cfg_path)
        cfg_patch.start()
        self.addCleanup(cfg_patch.stop)

        self.root = FakeRoot()
        self.p = self.app_mod.MusicPlayer(self.root)

    # helpers ---------------------------------------------------------
    def add_songs(self, n=4):
        self.files = []
        for i in range(n):
            path = os.path.join(self._tmp.name, f"s{i}.mp3")
            with open(path, "wb") as f:
                f.write(b"x")
            self.files.append(path)
            t = self.app_mod.core.Track(self.p.next_id, path, f"Song {i}", duration=100.0)
            self.p.add_track_obj(t)
        self.p.refresh_tree()
        return self.p.tracks

    def sync_bg(self):
        """Run background work immediately instead of on a thread."""
        def run(work, done=None, fail=None):
            try:
                res = work()
            except Exception as e:  # noqa: BLE001
                self.p._bg_error(e, fail)
            else:
                if done:
                    done(res)
        self.p.run_bg = run


# ------------------------------------------------------------------ tests
class StartupTests(AppTestCase):
    def test_constructs_and_defaults(self):
        self.assertEqual(self.p.mode, "local")
        self.assertEqual(self.p.vol_label.kw["text"], "70%")       # label existed when Scale fired
        self.assertAlmostEqual(self.music.volume, 0.7)
        self.assertTrue(self.root.scheduled)                        # tick / animate / pump armed

    def test_config_round_trip_keeps_online_settings_and_tracks(self):
        tracks = self.add_songs(2)
        tracks[0].favorite, tracks[0].plays = True, 5
        self.p.cfg["spotify_client_id"] = "abc"
        self.p.volume, self.p.repeat, self.p.theme = 0.3, "all", "light"
        self.p.save_config()

        again = self.app_mod.MusicPlayer(FakeRoot())
        self.assertEqual((again.volume, again.repeat, again.theme), (0.3, "all", "light"))
        self.assertEqual(again.cfg["spotify_client_id"], "abc")
        self.assertEqual(len(again.tracks), 2)
        self.assertTrue(again.tracks[0].favorite)
        self.assertEqual(again.tracks[0].plays, 5)

    def test_corrupt_config_values_do_not_crash(self):
        import json
        with open(self.cfg_path, "w") as f:
            json.dump({"volume": "loud", "repeat": "sideways", "theme": "neon",
                       "tracks": [None, 5, {"path": 3}, {}]}, f)
        again = self.app_mod.MusicPlayer(FakeRoot())
        self.assertEqual((again.repeat, again.theme, again.tracks), ("off", "dark", []))


class PlaybackOrderTests(AppTestCase):
    def test_sequential_next_and_end_of_list(self):
        t = self.add_songs(3)
        self.p.play_track(t[0])
        self.p.next_track()
        self.assertIs(self.p.current, t[1])
        self.p.next_track()
        self.assertIs(self.p.current, t[2])
        self.assertFalse(self.p.next_track(auto=True))             # repeat off: stop at the end
        self.p.next_track()                                        # manual next wraps around
        self.assertIs(self.p.current, t[0])

    def test_repeat_all_wraps_and_repeat_one_loops(self):
        t = self.add_songs(2)
        self.p.repeat = "all"
        self.p.play_track(t[1])
        self.p.next_track(auto=True)
        self.assertIs(self.p.current, t[0])
        self.p.repeat = "one"
        self.p.next_track(auto=True)
        self.assertIs(self.p.current, t[0])

    def test_repeat_one_beats_the_queue(self):
        t = self.add_songs(3)
        self.p.repeat = "one"
        self.p.play_track(t[0])
        self.p.queue = [t[2]]
        self.p.next_track(auto=True)
        self.assertIs(self.p.current, t[0])
        self.assertEqual(self.p.queue, [t[2]])

    def test_queue_has_priority_otherwise(self):
        t = self.add_songs(3)
        self.p.play_track(t[0])
        self.p.queue = [t[2]]
        self.p.next_track()
        self.assertIs(self.p.current, t[2])
        self.assertEqual(self.p.queue, [])

    def test_shuffle_plays_everything_before_repeating(self):
        t = self.add_songs(6)
        self.p.shuffle = True
        self.p.play_track(t[0])
        seen = [t[0]]
        for _ in range(5):
            self.p.next_track(auto=True)
            seen.append(self.p.current)
        self.assertEqual({id(x) for x in seen}, {id(x) for x in t})
        self.assertFalse(self.p.next_track(auto=True))             # cycle over, repeat off

    def test_auto_advance_skips_missing_files(self):
        t = self.add_songs(4)
        os.remove(t[1].path)
        os.remove(t[2].path)
        self.p.play_track(t[0])
        self.p.next_track(auto=True)
        self.assertIs(self.p.current, t[3])

    def test_previous_restarts_then_goes_back(self):
        t = self.add_songs(3)
        self.p.play_track(t[0])
        self.p.play_track(t[1])
        self.p.prev_track()                      # fake clock says 2s in -> go to previous song
        self.assertIs(self.p.current, t[0])

    def test_track_end_detection_advances(self):
        t = self.add_songs(2)
        self.p.play_track(t[0])
        self.music.busy = False                  # song finished
        self.p.tick()
        self.assertIs(self.p.current, t[1])

    def test_empty_library_toggle_play(self):
        self.p.toggle_play()
        self.assertIn("Nothing to play", self.p.status_var.get())

    def test_pause_resume_stop(self):
        t = self.add_songs(1)
        self.p.play_track(t[0])
        self.p.toggle_play()
        self.assertEqual(self.p.state, "paused")
        self.p.toggle_play()
        self.assertEqual(self.p.state, "playing")
        self.p.stop()
        self.assertEqual(self.p.state, "stopped")

    def test_play_counts_and_row_highlight(self):
        t = self.add_songs(2)
        self.p.play_track(t[0])
        self.p.play_track(t[1])
        self.assertEqual((t[0].plays, t[1].plays), (1, 1))
        rows = self.p.tree.rows
        self.assertEqual(rows[str(t[1].id)]["tags"], ("playing",))
        self.assertEqual(rows[str(t[0].id)]["tags"], ())


class SeekingTests(AppTestCase):
    def test_unknown_duration_cannot_seek_by_fraction(self):
        t = self.add_songs(1)
        t[0].duration = 0.0
        self.p.play_track(t[0])
        calls_before = len(self.music.calls)
        self.p.seek_release(types.SimpleNamespace(x=50))
        self.assertEqual(len(self.music.calls), calls_before)      # no accidental restart

    def test_seek_clamped(self):
        t = self.add_songs(1)
        self.p.play_track(t[0])
        self.p.seek_to(10_000)
        self.assertEqual(self.music.calls[-1], ("play", 99.5))
        self.p.seek_to(-5)
        self.assertEqual(self.music.calls[-1], ("play", 0.0))


class LibraryTests(AppTestCase):
    def test_remove_current_resets_player(self):
        t = self.add_songs(3)
        self.p.play_track(t[1])
        self.p.tree.sel = [str(t[1].id)]
        self.p.remove_selected()
        self.assertEqual(self.p.state, "stopped")
        self.assertIsNone(self.p.current)
        self.assertEqual(self.p.title_var.get(), "Nothing playing")
        self.assertEqual(len(self.p.tracks), 2)

    def test_clear_library_resets_now_playing(self):
        t = self.add_songs(2)
        self.p.play_track(t[0])
        self.dialogs["messagebox"].askyesno.return_value = True
        self.p.clear_library()
        self.assertEqual(self.p.title_var.get(), "Nothing playing")
        self.assertEqual(self.p.tracks, [])

    def test_search_and_favourites_filter(self):
        t = self.add_songs(4)
        t[2].favorite = True
        self.p.filter_var.set("Favourites")
        self.assertEqual(self.p.filtered(), [t[2]])
        self.p.filter_var.set("All")
        self.p.search_var.set("song 3")
        self.assertEqual(self.p.filtered(), [t[3]])

    def test_add_paths_scans_and_dedupes(self):
        self.sync_bg()
        folder = os.path.join(self._tmp.name, "lib")
        os.makedirs(folder)
        for n in ("a.mp3", "b.flac", "c.txt"):
            with open(os.path.join(folder, n), "wb") as f:
                f.write(b"x")
        self.p.add_paths([folder])
        self.assertEqual(len(self.p.tracks), 2)
        self.p.add_paths([folder])
        self.assertEqual(len(self.p.tracks), 2)
        self.assertFalse(self.p.scan_running)

    def test_stats_updates(self):
        self.add_songs(3)
        self.assertIn("3 of 3 tracks", self.p.stats_var.get())


class SleepTimerTests(AppTestCase):
    def test_fade_then_stop_without_advancing(self):
        t = self.add_songs(3)
        self.p.play_track(t[0])
        self.root.after = lambda ms, fn, *a: fn(*a)               # run the fade steps immediately
        self.p.fade_out_and_stop()
        self.assertEqual(self.p.state, "stopped")
        self.assertIs(self.p.current, t[0])                        # did not skip to the next song
        self.assertAlmostEqual(self.music.volume, 0.7)             # volume restored afterwards

    def test_tick_does_not_advance_during_fade(self):
        t = self.add_songs(3)
        self.p.play_track(t[0])
        self.p.fading = True
        self.music.busy = False
        self.p.tick()
        self.assertIs(self.p.current, t[0])

    def test_new_track_cancels_fade(self):
        t = self.add_songs(2)
        self.p.play_track(t[0])
        steps = []
        self.root.after = lambda ms, fn, *a: steps.append((fn, a))
        self.p.fade_out_and_stop()
        self.p.play_track(t[1])
        fn, a = steps.pop()
        fn(*a)                                                     # stale step must do nothing
        self.assertEqual(self.p.state, "playing")
        self.assertAlmostEqual(self.music.volume, 0.7)


class SpotifyModeTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.sync_bg()
        self.p.spotify = mock.MagicMock(connected=True, user_name="me")
        self.p.spotify.current.return_value = None
        self.item = dict(kind="track", uri="spotify:track:1", id="1", title="Remote", artist="A",
                         album="B", duration=200.0, art=None, url="http://u")

    def test_play_switches_mode_and_silences_local(self):
        t = self.add_songs(1)
        self.p.play_track(t[0])
        self.p.sp_play(self.item)
        self.assertEqual(self.p.mode, "spotify")
        self.p.spotify.play.assert_called_once_with(uris=["spotify:track:1"])
        self.assertEqual(self.p.state, "stopped")

    def test_playlist_uses_context_uri(self):
        self.p.sp_play(dict(kind="playlist", uri="spotify:playlist:9", title="Mix"))
        self.p.spotify.play.assert_called_once_with(context_uri="spotify:playlist:9")

    def test_controls_route_to_spotify(self):
        self.p.enter_spotify()
        self.p.next_track()
        self.p.prev_track()
        self.p.toggle_shuffle()
        self.p.cycle_repeat()
        sp = self.p.spotify
        sp.next.assert_called()
        sp.previous.assert_called()
        sp.set_shuffle.assert_called_with(True)
        sp.set_repeat.assert_called_with("context")
        self.assertEqual(self.p.state, "stopped")                  # local engine untouched

    def test_seek_and_pause_toggle(self):
        self.p.enter_spotify()
        self.p.sp.update(track=self.item, dur=200.0, playing=True, pos=10.0, at=self.app_mod.time.time())
        self.p.seek_to(50)
        self.p.spotify.seek.assert_called_with(50000)
        self.p.sp_toggle()
        self.p.spotify.pause.assert_called()
        self.assertEqual(self.p.play_text.get(), "▶")

    def test_playing_local_track_leaves_spotify_and_pauses_it(self):
        t = self.add_songs(1)
        self.p.enter_spotify()
        self.p.play_track(t[0])
        self.assertEqual(self.p.mode, "local")
        self.p.spotify.pause.assert_called()

    def test_poll_snapshot_updates_display_and_modes(self):
        self.p.enter_spotify()
        self.p.sp_apply(dict(is_playing=True, pos=30.0, track=self.item, shuffle=True,
                             repeat="track", device="Phone"))
        self.assertEqual(self.p.title_var.get(), "Remote")
        self.assertEqual((self.p.shuffle, self.p.repeat), (True, "one"))
        self.assertEqual(self.p.play_text.get(), "⏸")
        self.assertGreaterEqual(self.p.sp_position(), 30.0)

    def test_snapshot_ignored_in_local_mode(self):
        self.p.sp_apply(dict(is_playing=True, pos=1.0, track=self.item, shuffle=True, repeat="off"))
        self.assertEqual(self.p.title_var.get(), "Nothing playing")

    def test_not_connected_gives_hint_not_crash(self):
        self.p.spotify.connected = False
        self.p.mode = "spotify"
        self.assertFalse(self.p.sp_cmd(self.p.spotify.next))
        self.assertIn("not connected", self.p.status_var.get())

    def test_ensure_spotify_asks_for_client_id_first(self):
        self.p.spotify.connected = False
        self.dialogs["simpledialog"].askstring.return_value = ""
        ran = []
        self.assertFalse(self.p.ensure_spotify(lambda: ran.append(1)))
        self.assertEqual(ran, [])
        self.p.spotify.connect.assert_not_called()

    def test_ensure_spotify_connects_then_continues(self):
        self.p.spotify.connected = False
        self.p.cfg["spotify_client_id"] = "cid"
        ran = []
        self.p.ensure_spotify(lambda: ran.append(1))
        self.p.spotify.connect.assert_called_once_with("cid")
        self.assertEqual(ran, [1])
        self.assertFalse(self.p._sp_connecting)

    def test_failed_play_keeps_local_audio(self):
        t = self.add_songs(1)
        self.p.play_track(t[0])
        online = self.app_mod.online
        self.p.spotify.play.side_effect = online.ServiceError("No active Spotify device.")
        self.p.sp_play(self.item)
        self.assertEqual(self.p.mode, "local")
        self.assertEqual(self.p.state, "playing")
        self.dialogs["messagebox"].showwarning.assert_called()


class OnlineTabTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.sync_bg()

    def test_apple_search_populates_results(self):
        self.p.src_var.set("Apple Music")
        self.p.online_query.set("daft punk")
        self.p.apple = mock.MagicMock()
        self.p.apple.search.return_value = [
            dict(kind="track", title="One More Time", artist="Daft Punk", album="Discovery",
                 duration=320.0, url="https://music.apple.com/x"),
            dict(kind="playlist", title="Mix", artist="", album="Playlist", duration=0, url=None)]
        self.p.online_search()
        self.assertEqual(len(self.p.online_tree.rows), 2)
        self.assertEqual(self.p.online_tree.rows["0"]["values"][1], "One More Time")
        self.assertEqual(self.p.online_tree.rows["0"]["values"][4], "5:20")

    def test_apple_play_opens_link(self):
        self.p.src_var.set("Apple Music")
        self.p.show_online([dict(kind="track", title="T", url="https://music.apple.com/x")])
        self.p.online_tree.sel = ["0"]
        with mock.patch.object(self.app_mod.online, "open_in_apple_music") as opener:
            self.p.online_play()
        opener.assert_called_once_with("https://music.apple.com/x")

    def test_errors_surface_as_status_and_dialog(self):
        self.p.src_var.set("Apple Music")
        self.p.online_query.set("x")
        self.p.apple = mock.MagicMock()
        self.p.apple.search.side_effect = self.app_mod.online.ServiceError("Network error: down")
        self.p.online_search()
        self.assertIn("Network error", self.p.status_var.get())
        self.dialogs["messagebox"].showwarning.assert_called()

    def test_empty_query_and_no_selection_are_ignored(self):
        self.p.online_query.set("   ")
        self.p.apple = mock.MagicMock()
        self.p.online_search()
        self.p.apple.search.assert_not_called()
        self.p.online_play()
        self.assertIn("Select a result", self.p.status_var.get())

    def test_queue_and_like_refuse_non_spotify(self):
        self.p.src_var.set("Apple Music")
        self.p.show_online([dict(kind="track", title="T", uri=None)])
        self.p.online_tree.sel = ["0"]
        self.p.online_queue()
        self.assertIn("Only Spotify", self.p.status_var.get())

    def test_play_from_url_adds_to_library_and_plays(self):
        path = os.path.join(self._tmp.name, "0123456789abcdef.mp3")
        with open(path, "wb") as f:
            f.write(b"x")
        self.dialogs["simpledialog"].askstring.return_value = "http://example.com/music/My%20Tune.mp3"
        with mock.patch.object(self.app_mod.online, "download_audio", return_value=path):
            self.p.play_url()
        self.assertEqual(len(self.p.tracks), 1)
        self.assertEqual(self.p.tracks[0].title, "My Tune")        # URL name, not the cache hash
        self.assertEqual(self.p.state, "playing")
        # asking for the same file again reuses the library entry
        with mock.patch.object(self.app_mod.online, "download_audio", return_value=path):
            self.p.play_url()
        self.assertEqual(len(self.p.tracks), 1)

    def test_apple_credentials_saved(self):
        d = self.dialogs
        d["simpledialog"].askstring.side_effect = ["TEAM123", "KEY456", "GB"]
        d["filedialog"].askopenfilename.return_value = "/keys/AuthKey.p8"
        self.p.apple_set_credentials()
        self.assertEqual(self.p.cfg["apple_team_id"], "TEAM123")
        self.assertEqual(self.p.cfg["apple_storefront"], "gb")
        self.assertEqual(self.p.apple.storefront, "gb")            # service shares the same dict


class KeyGuardTests(AppTestCase):
    def test_ctrl_letter_does_not_trigger_single_key_shortcuts(self):
        bound = {}
        self.root.bind = lambda seq, fn: bound.__setitem__(seq, fn)
        self.p.bind_keys()
        self.p.add_songs = None
        t = self.add_songs(1)
        t[0].favorite = False
        self.p.current = t[0]
        ctrl_f = types.SimpleNamespace(state=0x4)
        self.assertIsNone(bound["f"](ctrl_f))
        self.assertFalse(t[0].favorite)
        plain_f = types.SimpleNamespace(state=0)
        self.assertEqual(bound["f"](plain_f), "break")
        self.assertTrue(t[0].favorite)
        self.assertEqual(bound["F"](plain_f), "break")             # Caps Lock variant

    def test_typing_in_entry_is_ignored(self):
        bound = {}
        self.root.bind = lambda seq, fn: bound.__setitem__(seq, fn)
        self.p.bind_keys()
        self.root.focus_get = lambda: self.app_mod.ttk.Entry()
        self.assertIsNone(bound["n"](types.SimpleNamespace(state=0)))


if __name__ == "__main__":
    unittest.main()
