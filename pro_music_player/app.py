"""Tkinter user interface for Pro Music Player."""

from __future__ import annotations

import io
import math
import os
import queue
import random
import threading
import time
import tkinter as tk
import traceback
import urllib.parse
import webbrowser
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
import pygame  # noqa: E402

from . import __version__, core, online_services as online  # noqa: E402
from .core import ShuffleBag, fmt_time, get_cover  # noqa: E402

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except ImportError:
    HAS_DND = False

# ------------------------------------------------------------------ CONSTANTS
APP_NAME = "Pro Music Player"
FONT = ("Segoe UI", 10)
COVER = 220
BARS = 28
SP_POLL_MS = 2500
SP_REPEAT = {"off": "off", "all": "context", "one": "track"}
SP_REPEAT_BACK = {v: k for k, v in SP_REPEAT.items()}

THEMES = {
    "dark": dict(bg="#121212", panel="#1b1b1f", fg="#eaeaea",
                 muted="#9a9aa5", select="#2c2c36", field="#23232a"),
    "light": dict(bg="#f2f3f7", panel="#ffffff", fg="#1b1b1f",
                  muted="#666b78", select="#dfe6f7", field="#f7f8fb"),
}


class MusicPlayer:
    def __init__(self, root):
        self.root = root
        root.title(APP_NAME)
        root.geometry("1020x640")
        root.minsize(860, 540)

        try:
            pygame.mixer.init()
        except pygame.error as e:
            messagebox.showerror("Audio error", f"Could not start audio device:\n{e}")
            root.destroy()
            raise SystemExit(1)

        # --- library / playback state
        self.cfg = {}             # raw settings dict (also holds online credentials)
        self.tracks = []          # whole library (user order)
        self.by_id = {}
        self.visible = []         # tracks after search / filter
        self.queue = []           # "play next" queue
        self.history = []         # for smart "previous"
        self.bag = ShuffleBag()
        self.current = None
        self.state = "stopped"    # stopped | playing | paused
        self.mode = "local"       # local | spotify  (who is producing the sound)
        self.offset = 0.0         # seconds we started from (seeking)
        self.shuffle = False
        self.repeat = "off"       # off | all | one
        self.volume = 0.7
        self.muted = False
        self.theme = "dark"
        self.accent = "#1db954"
        self.sort_col, self.sort_rev = None, False
        self.next_id = 1
        self.dragging_seek = False
        self.drag_item = None
        self.drag_moved = False
        self.sleep_end = None
        self.fading = False
        self.levels = [0.0] * BARS
        self.cover_img = None
        self.cover_bytes = None
        self.topmost = False
        self.scan_running = False
        self._marked = None       # track whose row is highlighted as "playing"

        # --- online state
        self.ui_queue = queue.Queue()      # callables posted by worker threads
        self.spotify = online.SpotifyService()
        self.apple = online.AppleMusicService(self.cfg)
        self.sp = dict(track=None, playing=False, pos=0.0, dur=0.0, at=0.0, art=None)
        self.online_items = []
        self._sp_polling = False
        self._sp_connecting = False
        self._vol_job = None

        self.style = ttk.Style()
        self.load_config()
        self.build_menu()
        self.build_ui()
        self.apply_theme()
        self.bind_keys()
        self.refresh_tree()
        self.apply_volume()
        self.update_mode_buttons()

        if HAS_DND:
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", lambda e: self.add_paths(root.tk.splitlist(e.data)))

        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.pump()
        self.tick()
        self.animate()
        self.sp_poll_loop()
        self.set_status("Welcome! Add files (Ctrl+O) or a folder (Ctrl+Shift+O) to begin.")

    # ============================================================ background work
    def run_bg(self, work, done=None, fail=None):
        """Run `work()` in a thread; `done(result)` / `fail(exc)` then run on the Tk thread."""
        def runner():
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - everything is reported to the UI
                self.ui_queue.put(lambda exc=exc: self._bg_error(exc, fail))
            else:
                if done:
                    self.ui_queue.put(lambda: done(result))

        threading.Thread(target=runner, daemon=True).start()

    def _bg_error(self, exc, fail):
        if fail:
            fail(exc)
            return
        msg = str(exc) if isinstance(exc, online.ServiceError) else f"{type(exc).__name__}: {exc}"
        self.set_status(msg)
        messagebox.showwarning(APP_NAME, msg, parent=self.root)

    def pump(self):
        """Drain results posted by worker threads (Tk is not thread-safe)."""
        try:
            for _ in range(50):
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    # ============================================================ config
    def load_config(self):
        cfg = core.load_config()
        self.cfg.update(cfg)
        try:
            self.volume = min(1.0, max(0.0, float(cfg.get("volume", self.volume))))
        except (TypeError, ValueError):
            pass
        self.shuffle = bool(cfg.get("shuffle", False))
        self.repeat = cfg.get("repeat") if cfg.get("repeat") in core.REPEAT_MODES else "off"
        self.theme = cfg.get("theme") if cfg.get("theme") in THEMES else "dark"
        self.accent = cfg.get("accent") if isinstance(cfg.get("accent"), str) else self.accent
        if isinstance(cfg.get("geometry"), str):
            try:
                self.root.geometry(cfg["geometry"])
            except tk.TclError:
                pass
        for item in cfg.get("tracks", []):
            t = core.track_from_cache(item, self.next_id) if isinstance(item, dict) else None
            if t:
                self.add_track_obj(t)

    def save_config(self):
        self.cfg.update(volume=self.volume, shuffle=self.shuffle, repeat=self.repeat,
                        theme=self.theme, accent=self.accent, geometry=self.root.geometry(),
                        tracks=[t.to_cache() for t in self.tracks])
        core.save_config(self.cfg)

    # ============================================================ menu
    def build_menu(self):
        m = tk.Menu(self.root)
        f = tk.Menu(m, tearoff=0)
        f.add_command(label="Add Files…", accelerator="Ctrl+O", command=self.add_files)
        f.add_command(label="Add Folder…", accelerator="Ctrl+Shift+O", command=self.add_folder)
        f.add_separator()
        f.add_command(label="Open Playlist (.m3u)…", command=self.load_playlist)
        f.add_command(label="Save Playlist (.m3u)…", command=self.save_playlist)
        f.add_separator()
        f.add_command(label="Clear Library", command=self.clear_library)
        f.add_command(label="Exit", accelerator="Ctrl+Q", command=self.quit)
        m.add_cascade(label="File", menu=f)

        p = tk.Menu(m, tearoff=0)
        p.add_command(label="Play / Pause", accelerator="Space", command=self.toggle_play)
        p.add_command(label="Next", accelerator="N", command=lambda: self.next_track())
        p.add_command(label="Previous", accelerator="P", command=self.prev_track)
        p.add_command(label="Stop", command=self.stop)
        p.add_separator()
        p.add_command(label="Toggle Shuffle", accelerator="S", command=self.toggle_shuffle)
        p.add_command(label="Cycle Repeat", accelerator="R", command=self.cycle_repeat)
        p.add_separator()
        sl = tk.Menu(p, tearoff=0)
        for mins in (15, 30, 45, 60):
            sl.add_command(label=f"{mins} minutes", command=lambda x=mins: self.set_sleep(x))
        sl.add_command(label="Custom…", command=self.custom_sleep)
        sl.add_separator()
        sl.add_command(label="Turn off", command=lambda: self.set_sleep(0))
        p.add_cascade(label="Sleep Timer", menu=sl)
        m.add_cascade(label="Playback", menu=p)

        v = tk.Menu(m, tearoff=0)
        v.add_command(label="Toggle Dark / Light Theme", command=self.toggle_theme)
        v.add_command(label="Accent Colour…", command=self.pick_accent)
        v.add_command(label="Always on Top", command=self.toggle_topmost)
        m.add_cascade(label="View", menu=v)

        o = tk.Menu(m, tearoff=0)
        o.add_command(label="Spotify: set Client ID…", command=self.set_spotify_client_id)
        o.add_command(label="Spotify: connect", command=lambda: self.ensure_spotify())
        o.add_command(label="Spotify: choose playback device…", command=self.spotify_devices)
        o.add_command(label="Spotify: disconnect", command=self.spotify_disconnect)
        o.add_separator()
        o.add_command(label="Apple Music: set developer credentials…",
                      command=self.apple_set_credentials)
        o.add_command(label="Apple Music: sign in…", command=self.apple_sign_in)
        o.add_command(label="Apple Music: sign out", command=self.apple_sign_out)
        o.add_separator()
        o.add_command(label="Play audio from URL…", command=self.play_url)
        m.add_cascade(label="Online", menu=o)

        h = tk.Menu(m, tearoff=0)
        h.add_command(label="Keyboard Shortcuts", command=self.show_shortcuts)
        h.add_command(label=f"About {APP_NAME}", command=self.show_about)
        m.add_cascade(label="Help", menu=h)
        self.root.config(menu=m)

    # ============================================================ UI
    def build_ui(self):
        r = self.root
        r.columnconfigure(1, weight=1)
        r.rowconfigure(0, weight=1)

        # ---- left: now playing
        left = ttk.Frame(r, style="Panel.TFrame", padding=12)
        left.grid(row=0, column=0, sticky="ns")
        self.cover = tk.Canvas(left, width=COVER, height=COVER, highlightthickness=0)
        self.cover.pack()
        self.title_var = tk.StringVar(value="Nothing playing")
        self.artist_var = tk.StringVar(value="—")
        self.album_var = tk.StringVar(value="")
        ttk.Label(left, textvariable=self.title_var, style="Title.TLabel",
                  wraplength=COVER, justify="center").pack(pady=(12, 2))
        ttk.Label(left, textvariable=self.artist_var, style="Panel.TLabel").pack()
        ttk.Label(left, textvariable=self.album_var, style="Muted.TLabel").pack(pady=(0, 10))
        self.viz = tk.Canvas(left, width=COVER, height=70, highlightthickness=0)
        self.viz.pack(pady=4)
        self.stats_var = tk.StringVar()
        ttk.Label(left, textvariable=self.stats_var, style="Muted.TLabel").pack(
            side="bottom", pady=(8, 0))

        # ---- right: library / queue / online
        right = ttk.Frame(r, padding=(12, 12, 12, 0))
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)

        top = ttk.Frame(right)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="🔍").grid(row=0, column=0, padx=(0, 4))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self.refresh_tree())
        self.search_entry = ttk.Entry(top, textvariable=self.search_var)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.filter_var = tk.StringVar(value="All")
        cb = ttk.Combobox(top, textvariable=self.filter_var, width=12, state="readonly",
                          values=["All", "Favourites", "Most played"])
        cb.grid(row=0, column=2, padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_tree())
        ttk.Button(top, text="＋ Files", command=self.add_files).grid(row=0, column=3)
        ttk.Button(top, text="＋ Folder", command=self.add_folder).grid(row=0, column=4, padx=(6, 0))

        self.nb = ttk.Notebook(right)
        self.nb.grid(row=1, column=0, sticky="nsew")
        self.build_library_tab()
        self.build_queue_tab()
        self.build_online_tab()

        # ---- bottom: transport
        bottom = ttk.Frame(r, style="Panel.TFrame", padding=(14, 8))
        bottom.grid(row=1, column=0, columnspan=2, sticky="ew")
        bottom.columnconfigure(1, weight=1)

        self.time_var = tk.StringVar(value="0:00")
        self.total_var = tk.StringVar(value="0:00")
        ttk.Label(bottom, textvariable=self.time_var, style="Panel.TLabel", width=6).grid(row=0, column=0)
        self.seek = ttk.Scale(bottom, from_=0, to=1000, orient="horizontal")
        self.seek.grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Label(bottom, textvariable=self.total_var, style="Panel.TLabel", width=6).grid(row=0, column=2)
        self.seek.bind("<ButtonPress-1>", self.seek_press)
        self.seek.bind("<B1-Motion>", self.seek_drag)
        self.seek.bind("<ButtonRelease-1>", self.seek_release)

        ctl = ttk.Frame(bottom, style="Panel.TFrame")
        ctl.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ctl.columnconfigure(1, weight=1)
        ctl.columnconfigure(3, weight=1)

        modes = ttk.Frame(ctl, style="Panel.TFrame")
        modes.grid(row=0, column=0, sticky="w")
        self.shuffle_btn = ttk.Button(modes, text="🔀 Shuffle", command=self.toggle_shuffle)
        self.shuffle_btn.pack(side="left", padx=(0, 6))
        self.repeat_btn = ttk.Button(modes, text="🔁 Off", command=self.cycle_repeat, width=9)
        self.repeat_btn.pack(side="left")

        mid = ttk.Frame(ctl, style="Panel.TFrame")
        mid.grid(row=0, column=2)
        ttk.Button(mid, text="⏮", width=4, command=self.prev_track).pack(side="left", padx=3)
        ttk.Button(mid, text="⏪ 10", width=6, command=lambda: self.seek_rel(-10)).pack(side="left", padx=3)
        self.play_text = tk.StringVar(value="▶")
        ttk.Button(mid, textvariable=self.play_text, style="Play.TButton", width=4,
                   command=self.toggle_play).pack(side="left", padx=6)
        ttk.Button(mid, text="10 ⏩", width=6, command=lambda: self.seek_rel(10)).pack(side="left", padx=3)
        ttk.Button(mid, text="⏭", width=4, command=lambda: self.next_track()).pack(side="left", padx=3)
        ttk.Button(mid, text="⏹", width=4, command=self.stop).pack(side="left", padx=3)

        vol = ttk.Frame(ctl, style="Panel.TFrame")
        vol.grid(row=0, column=4, sticky="e")
        # The label and button must exist before the scale: ttk.Scale fires its command on set().
        self.mute_btn = ttk.Button(vol, text="🔊", width=4, command=self.toggle_mute)
        self.vol_label = ttk.Label(vol, text="70%", style="Panel.TLabel", width=5)
        self.vol_scale = ttk.Scale(vol, from_=0, to=100, orient="horizontal", length=120,
                                   command=self.on_volume)
        self.mute_btn.pack(side="left")
        self.vol_scale.pack(side="left", padx=6)
        self.vol_label.pack(side="left")
        self.vol_scale.set(self.volume * 100)

        # ---- status bar
        sbar = ttk.Frame(r, style="Panel.TFrame")
        sbar.grid(row=2, column=0, columnspan=2, sticky="ew")
        sbar.columnconfigure(0, weight=1)
        self.status_var = tk.StringVar()
        self.sleep_var = tk.StringVar()
        ttk.Label(sbar, textvariable=self.status_var, style="Status.TLabel", anchor="w").grid(
            row=0, column=0, sticky="ew", padx=10, pady=3)
        ttk.Label(sbar, textvariable=self.sleep_var, style="Status.TLabel").grid(row=0, column=1, padx=10)

    def build_library_tab(self):
        lib = ttk.Frame(self.nb)
        lib.columnconfigure(0, weight=1)
        lib.rowconfigure(0, weight=1)
        cols = ("fav", "title", "artist", "album", "dur", "plays")
        self.tree = ttk.Treeview(lib, columns=cols, show="headings", selectmode="extended")
        self.col_names = dict(fav="♥", title="Title", artist="Artist",
                              album="Album", dur="Time", plays="Plays")
        widths = dict(fav=36, title=240, artist=140, album=140, dur=60, plays=50)
        for c in cols:
            self.tree.heading(c, text=self.col_names[c], command=lambda c=c: self.sort_by(c))
            self.tree.column(c, width=widths[c],
                             anchor="center" if c in ("fav", "dur", "plays") else "w",
                             stretch=c in ("title", "artist", "album"))
        sb = ttk.Scrollbar(lib, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.nb.add(lib, text="  Library  ")

        self.tree.bind("<Double-1>", self.on_tree_double)
        self.tree.bind("<Return>", lambda e: self.play_selected())
        self.tree.bind("<space>", lambda e: (self.toggle_play(), "break")[1])
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<ButtonPress-1>", self.tree_press)
        self.tree.bind("<B1-Motion>", self.tree_motion)
        self.tree.bind("<ButtonRelease-1>", self.tree_release)
        self.tree.bind("<Button-3>", self.show_context)
        self.tree.bind("<Button-2>", self.show_context)

        self.ctx = tk.Menu(self.root, tearoff=0)
        self.ctx.add_command(label="▶  Play", command=self.play_selected)
        self.ctx.add_command(label="⏭  Play next", command=lambda: self.enqueue(front=True))
        self.ctx.add_command(label="➕  Add to queue", command=self.enqueue)
        self.ctx.add_separator()
        self.ctx.add_command(label="♥  Toggle favourite", command=self.toggle_fav_selected)
        self.ctx.add_command(label="▲  Move up", command=lambda: self.move_selected(-1))
        self.ctx.add_command(label="▼  Move down", command=lambda: self.move_selected(1))
        self.ctx.add_separator()
        self.ctx.add_command(label="ℹ  Track info", command=self.show_info)
        self.ctx.add_command(label="✖  Remove from library", command=self.remove_selected)

    def build_queue_tab(self):
        qf = ttk.Frame(self.nb)
        qf.columnconfigure(0, weight=1)
        qf.rowconfigure(0, weight=1)
        self.qlist = tk.Listbox(qf, highlightthickness=0, borderwidth=0, font=FONT,
                                activestyle="none", selectmode="extended")
        self.qlist.grid(row=0, column=0, sticky="nsew")
        qb = ttk.Frame(qf)
        qb.grid(row=1, column=0, sticky="ew", pady=6)
        ttk.Button(qb, text="Remove", command=self.queue_remove).pack(side="left", padx=4)
        ttk.Button(qb, text="Clear queue", command=self.queue_clear).pack(side="left")
        self.qlist.bind("<Double-1>", self.queue_play)
        self.qlist.bind("<Delete>", lambda e: self.queue_remove())
        self.nb.add(qf, text="  Queue  ")

    def build_online_tab(self):
        f = ttk.Frame(self.nb)
        f.columnconfigure(0, weight=1)
        f.rowconfigure(2, weight=1)

        bar = ttk.Frame(f)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(8, 4), padx=4)
        bar.columnconfigure(1, weight=1)
        self.src_var = tk.StringVar(value="Spotify")
        ttk.Combobox(bar, textvariable=self.src_var, values=["Spotify", "Apple Music"],
                     width=12, state="readonly").grid(row=0, column=0)
        self.online_query = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.online_query)
        entry.grid(row=0, column=1, sticky="ew", padx=6)
        entry.bind("<Return>", lambda e: self.online_search())
        ttk.Button(bar, text="Search", command=self.online_search).grid(row=0, column=2)

        bar2 = ttk.Frame(f)
        bar2.grid(row=1, column=0, columnspan=2, sticky="ew", padx=4, pady=(0, 4))
        ttk.Button(bar2, text="My playlists", command=self.online_my_playlists).pack(side="left")
        ttk.Button(bar2, text="My songs", command=self.online_my_songs).pack(side="left", padx=6)
        ttk.Button(bar2, text="Show playlist tracks", command=self.online_open_playlist).pack(side="left")

        cols = ("kind", "title", "artist", "album", "dur")
        self.online_tree = ttk.Treeview(f, columns=cols, show="headings", selectmode="browse")
        names = dict(kind="", title="Title", artist="Artist", album="Album / info", dur="Time")
        widths = dict(kind=30, title=240, artist=150, album=150, dur=60)
        for c in cols:
            self.online_tree.heading(c, text=names[c])
            self.online_tree.column(c, width=widths[c],
                                    anchor="center" if c in ("kind", "dur") else "w",
                                    stretch=c in ("title", "artist", "album"))
        sb = ttk.Scrollbar(f, orient="vertical", command=self.online_tree.yview)
        self.online_tree.configure(yscrollcommand=sb.set)
        self.online_tree.grid(row=2, column=0, sticky="nsew", padx=(4, 0))
        sb.grid(row=2, column=1, sticky="ns")
        self.online_tree.bind("<Double-1>", lambda e: self.online_play())
        self.online_tree.bind("<Return>", lambda e: self.online_play())

        bar3 = ttk.Frame(f)
        bar3.grid(row=3, column=0, columnspan=2, sticky="ew", padx=4, pady=6)
        ttk.Button(bar3, text="▶ Play / Open", command=self.online_play).pack(side="left")
        ttk.Button(bar3, text="➕ Spotify queue", command=self.online_queue).pack(side="left", padx=6)
        ttk.Button(bar3, text="♥ Like on Spotify", command=self.online_like).pack(side="left")
        ttk.Button(bar3, text="🔗 Open in browser", command=self.online_open_url).pack(side="left", padx=6)
        self.nb.add(f, text="  Online  ")

    # ============================================================ theme
    def apply_theme(self):
        t, a, s = THEMES[self.theme], self.accent, self.style
        s.theme_use("clam")
        self.root.config(bg=t["bg"])
        s.configure(".", background=t["bg"], foreground=t["fg"],
                    fieldbackground=t["field"], font=FONT, bordercolor=t["bg"])
        s.configure("TFrame", background=t["bg"])
        s.configure("Panel.TFrame", background=t["panel"])
        s.configure("TLabel", background=t["bg"], foreground=t["fg"])
        s.configure("Panel.TLabel", background=t["panel"], foreground=t["fg"])
        s.configure("Title.TLabel", background=t["panel"], foreground=t["fg"],
                    font=(FONT[0], 14, "bold"))
        s.configure("Muted.TLabel", background=t["panel"], foreground=t["muted"])
        s.configure("Status.TLabel", background=t["panel"], foreground=t["muted"])
        s.configure("TButton", background=t["field"], foreground=t["fg"],
                    borderwidth=0, padding=(10, 6), focuscolor=t["field"])
        s.map("TButton", background=[("active", t["select"])])
        for name, size in (("On.TButton", 10), ("Play.TButton", 14)):
            s.configure(name, background=a, foreground="#ffffff",
                        font=(FONT[0], size, "bold"), focuscolor=a)
            s.map(name, background=[("active", a)])
        s.configure("Play.TButton", padding=(16, 8))
        s.configure("Treeview", background=t["field"], fieldbackground=t["field"],
                    foreground=t["fg"], rowheight=28, borderwidth=0)
        s.map("Treeview", background=[("selected", t["select"])],
              foreground=[("selected", t["fg"])])
        s.configure("Treeview.Heading", background=t["panel"], foreground=t["muted"],
                    relief="flat", font=(FONT[0], 10, "bold"))
        s.map("Treeview.Heading", background=[("active", t["select"])])
        s.configure("TEntry", fieldbackground=t["field"], foreground=t["fg"], insertcolor=t["fg"])
        s.configure("TCombobox", fieldbackground=t["field"], background=t["field"],
                    foreground=t["fg"], arrowcolor=t["fg"])
        s.map("TCombobox", fieldbackground=[("readonly", t["field"])],
              foreground=[("readonly", t["fg"])])
        s.configure("TNotebook", background=t["bg"], borderwidth=0)
        s.configure("TNotebook.Tab", background=t["panel"], foreground=t["muted"], padding=(14, 6))
        s.map("TNotebook.Tab", background=[("selected", t["field"])],
              foreground=[("selected", a)])
        s.configure("Horizontal.TScale", background=a, troughcolor=t["select"])
        s.configure("Vertical.TScrollbar", background=t["panel"], troughcolor=t["field"],
                    arrowcolor=t["muted"])

        self.cover.config(bg=t["field"])
        self.viz.config(bg=t["panel"])
        self.qlist.config(bg=t["field"], fg=t["fg"], selectbackground=t["select"],
                          selectforeground=a)
        self.tree.tag_configure("playing", foreground=a)
        self.ctx.config(bg=t["panel"], fg=t["fg"], activebackground=a)
        self.draw_cover(self.cover_bytes)

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.apply_theme()

    def pick_accent(self):
        c = colorchooser.askcolor(color=self.accent, title="Choose accent colour")[1]
        if c:
            self.accent = c
            self.apply_theme()
            self.update_mode_buttons()

    def toggle_topmost(self):
        self.topmost = not self.topmost
        self.root.attributes("-topmost", self.topmost)

    # ============================================================ library
    def add_track_obj(self, t):
        self.tracks.append(t)
        self.by_id[t.id] = t
        self.next_id = max(self.next_id, t.id) + 1

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="Select songs",
            filetypes=[("Audio", "*.mp3 *.wav *.ogg *.flac"), ("All files", "*.*")])
        if paths:
            self.add_paths(paths)

    def add_folder(self):
        folder = filedialog.askdirectory(title="Select a music folder")
        if folder:
            self.add_paths([folder])

    def add_paths(self, paths):
        """Scan files/folders and read their tags in a worker thread so the UI never freezes."""
        if self.scan_running:
            self.set_status("Still scanning the previous selection - please wait a moment.")
            return
        paths = list(paths)
        known = {os.path.normcase(t.path) for t in self.tracks}
        self.scan_running = True
        self.set_status("Scanning for audio files…")

        def work():
            files = core.find_audio_files(paths)
            found = []
            for i, p in enumerate(files, 1):
                if os.path.normcase(p) in known:
                    continue
                found.append(core.read_track(p, 0))
                if i % 25 == 0:
                    self.ui_queue.put(lambda i=i, n=len(files):
                                      self.set_status(f"Reading tags… {i}/{n}"))
            return found

        def done(found):
            self.scan_running = False
            for t in found:
                t.id = self.next_id
                self.add_track_obj(t)
            self.bag.reset()
            self.refresh_tree()
            self.set_status(f"Added {len(found)} track(s)." if found
                            else "No new supported audio files found.")

        def fail(exc):
            self.scan_running = False
            self.set_status(f"Could not read that selection: {exc}")

        self.run_bg(work, done, fail)

    def clear_library(self):
        if self.tracks and messagebox.askyesno("Clear library", "Remove all tracks from the library?"):
            if self.mode == "local":
                self.stop()
            self.tracks.clear()
            self.by_id.clear()
            self.queue.clear()
            self.history.clear()
            self.bag.reset()
            self.current = None
            if self.mode == "local":
                self.show_now_playing(None)
            self.refresh_tree()
            self.refresh_queue()

    def save_playlist(self):
        if not self.tracks:
            return
        path = filedialog.asksaveasfilename(defaultextension=".m3u",
                                            filetypes=[("M3U playlist", "*.m3u")])
        if path:
            try:
                core.write_m3u(path, self.tracks)
            except OSError as e:
                messagebox.showerror("Save playlist", f"Could not write the file:\n{e}")
                return
            self.set_status(f"Saved playlist: {os.path.basename(path)}")

    def load_playlist(self):
        path = filedialog.askopenfilename(filetypes=[("M3U playlist", "*.m3u *.m3u8")])
        if path:
            try:
                self.add_paths(core.parse_m3u(path))
            except OSError as e:
                messagebox.showerror("Open playlist", f"Could not read the file:\n{e}")

    # ---- filtering / sorting / tree
    def is_filtered(self):
        return bool(self.search_var.get().strip()) or self.filter_var.get() != "All"

    def playlist(self):
        """The list that next/previous/shuffle walk through."""
        return self.visible if self.is_filtered() else self.tracks

    def filtered(self):
        q = self.search_var.get().strip().lower()
        mode = self.filter_var.get()
        out = []
        for t in self.tracks:
            if q and q not in f"{t.title} {t.artist} {t.album}".lower():
                continue
            if mode == "Favourites" and not t.favorite:
                continue
            if mode == "Most played" and t.plays == 0:
                continue
            out.append(t)
        if mode == "Most played":
            out = sorted(out, key=lambda t: -t.plays)[:25]
        return out

    def row_values(self, t):
        return ("♥" if t.favorite else "♡", t.title, t.artist, t.album,
                fmt_time(t.duration), t.plays)

    def refresh_tree(self):
        selected = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        self.visible = self.filtered()
        for t in self.visible:
            tags = ("playing",) if t is self.current and self.mode == "local" else ()
            self.tree.insert("", "end", iid=str(t.id), values=self.row_values(t), tags=tags)
        keep = [i for i in selected if self.tree.exists(i)]
        if keep:
            self.tree.selection_set(keep)
        total = sum(t.duration for t in self.tracks)
        h, m = divmod(int(total) // 60, 60)
        self.stats_var.set(f"{len(self.visible)} of {len(self.tracks)} tracks • {h}h {m:02d}m")

    def reset_headings(self, active=None):
        for c, name in self.col_names.items():
            arrow = (" ▼" if self.sort_rev else " ▲") if c == active else ""
            self.tree.heading(c, text=name + arrow)

    def sort_by(self, col):
        keys = dict(fav=lambda t: t.favorite, title=lambda t: t.title.lower(),
                    artist=lambda t: t.artist.lower(), album=lambda t: t.album.lower(),
                    dur=lambda t: t.duration, plays=lambda t: t.plays)
        self.sort_rev = (not self.sort_rev) if self.sort_col == col else False
        self.sort_col = col
        self.tracks.sort(key=keys[col], reverse=self.sort_rev)
        self.reset_headings(col)
        self.refresh_tree()

    def selected_tracks(self):
        return [self.by_id[int(i)] for i in self.tree.selection() if int(i) in self.by_id]

    # ---- mouse: click-heart, drag-reorder, context menu
    def on_tree_double(self, e):
        if self.tree.identify_row(e.y) and self.tree.identify_column(e.x) != "#1":
            self.play_selected()

    def tree_press(self, e):
        row = self.tree.identify_row(e.y)
        self.drag_item, self.drag_moved = None, False
        if not row:
            return
        if self.tree.identify_column(e.x) == "#1":       # clicked the heart
            t = self.by_id[int(row)]
            t.favorite = not t.favorite
            self.tree.item(row, values=self.row_values(t))
            if self.filter_var.get() == "Favourites":
                self.refresh_tree()
            return "break"
        self.drag_item = row

    def tree_motion(self, e):
        if not self.drag_item or self.is_filtered():
            return
        target = self.tree.identify_row(e.y)
        if target and target != self.drag_item:
            self.tree.move(self.drag_item, "", self.tree.index(target))
            self.drag_moved = True

    def tree_release(self, e):
        if self.drag_moved:
            self.tracks = [self.by_id[int(i)] for i in self.tree.get_children()]
            self.visible = list(self.tracks)
            self.sort_col = None
            self.reset_headings()
            self.set_status("Playlist order changed.")
        self.drag_item, self.drag_moved = None, False

    def show_context(self, e):
        row = self.tree.identify_row(e.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self.ctx.tk_popup(e.x_root, e.y_root)

    def move_selected(self, delta):
        if self.is_filtered():
            self.set_status("Clear search / filter to reorder tracks.")
            return
        sel = self.selected_tracks()
        idx = sorted(self.tracks.index(t) for t in sel)
        if not idx or idx[0] + delta < 0 or idx[-1] + delta >= len(self.tracks):
            return
        for i in (idx if delta < 0 else reversed(idx)):
            self.tracks[i], self.tracks[i + delta] = self.tracks[i + delta], self.tracks[i]
        self.sort_col = None
        self.reset_headings()
        self.refresh_tree()

    def toggle_fav_selected(self):
        for t in self.selected_tracks():
            t.favorite = not t.favorite
        self.refresh_tree()

    def remove_selected(self):
        sel = self.selected_tracks()
        if not sel:
            return
        for t in sel:
            if t is self.current:
                if self.mode == "local":
                    self.stop()
                    self.show_now_playing(None)
                self.current = None
            self.tracks.remove(t)
            del self.by_id[t.id]
        gone = set(map(id, sel))
        self.queue = [q for q in self.queue if id(q) not in gone]
        self.history = [h for h in self.history if id(h) not in gone]
        self.bag.reset()
        self.refresh_tree()
        self.refresh_queue()
        self.set_status(f"Removed {len(sel)} track(s).")

    def show_info(self):
        sel = self.selected_tracks()
        if not sel:
            return
        t = sel[0]
        size = os.path.getsize(t.path) / (1024 * 1024) if os.path.exists(t.path) else 0
        messagebox.showinfo("Track info",
                            f"Title:    {t.title}\nArtist:   {t.artist}\nAlbum:    {t.album}\n"
                            f"Length:   {fmt_time(t.duration)}\nPlays:    {t.plays}\n"
                            f"Size:     {size:.1f} MB\n\nPath:\n{t.path}")

    # ============================================================ queue
    def enqueue(self, front=False):
        sel = self.selected_tracks()
        if front:
            self.queue = sel + self.queue
        else:
            self.queue += sel
        self.refresh_queue()
        self.set_status(f"Queued {len(sel)} track(s).")

    def refresh_queue(self):
        self.qlist.delete(0, tk.END)
        for i, t in enumerate(self.queue, 1):
            self.qlist.insert(tk.END, f"  {i}.  {t.title}  —  {t.artist}")
        self.nb.tab(1, text=f"  Queue ({len(self.queue)})  " if self.queue else "  Queue  ")

    def queue_remove(self):
        for i in reversed(self.qlist.curselection()):
            del self.queue[i]
        self.refresh_queue()

    def queue_clear(self):
        self.queue.clear()
        self.refresh_queue()

    def queue_play(self, e):
        sel = self.qlist.curselection()
        if sel:
            t = self.queue.pop(sel[0])
            self.refresh_queue()
            self.play_track(t)

    # ============================================================ local playback
    def _start(self, path, start):
        """Load + play; returns the real start offset (falls back to 0 if unsupported)."""
        pygame.mixer.music.load(path)
        try:
            pygame.mixer.music.play(start=start)
            return start
        except pygame.error:
            pygame.mixer.music.play()
            return 0.0

    def play_track(self, track):
        if not os.path.exists(track.path):
            messagebox.showwarning("File missing", f"Cannot find:\n{track.path}")
            return False
        try:
            offset = self._start(track.path, 0.0)
        except pygame.error as e:
            messagebox.showerror("Playback error", str(e))
            return False
        self.leave_spotify()
        self.fading = False
        self.apply_volume()
        self.offset = offset
        self.current = track
        self.state = "playing"
        track.plays += 1
        self.bag.discard(track)
        self.history.append(track)
        self.history = self.history[-200:]
        self.play_text.set("⏸")
        self.show_now_playing(track)
        self.set_status(f"Playing: {track.title}")
        return True

    def mark_playing(self, t):
        """Highlight the playing row and refresh the rows whose play count may have changed."""
        for tr in {x for x in (self._marked, t) if x is not None}:
            iid = str(tr.id)
            if self.tree.exists(iid):
                self.tree.item(iid, values=self.row_values(tr),
                               tags=("playing",) if tr is t else ())
        self._marked = t
        if t and self.tree.exists(str(t.id)):
            self.tree.see(str(t.id))

    def show_now_playing(self, t):
        if t:
            self.title_var.set(t.title)
            self.artist_var.set(t.artist)
            self.album_var.set(t.album)
            self.total_var.set(fmt_time(t.duration))
            self.root.title(f"♪ {t.title} — {APP_NAME}")
            self.draw_cover(get_cover(t.path))
        else:
            self.title_var.set("Nothing playing")
            self.artist_var.set("—")
            self.album_var.set("")
            self.total_var.set("0:00")
            self.time_var.set("0:00")
            self.seek.set(0)
            self.root.title(APP_NAME)
            self.draw_cover(None)
        self.mark_playing(t)

    def draw_cover(self, data):
        self.cover_bytes = data
        self.cover.delete("all")
        self.cover_img = None
        if data and HAS_PIL:
            try:
                img = Image.open(io.BytesIO(data)).convert("RGB").resize((COVER, COVER))
                self.cover_img = ImageTk.PhotoImage(img)
                self.cover.create_image(0, 0, anchor="nw", image=self.cover_img)
                return
            except Exception:  # noqa: BLE001 - bad artwork must never break playback
                pass
        self.cover.create_text(COVER // 2, COVER // 2, text="♪",
                               font=("Segoe UI", 80), fill=self.accent)

    def play_selected(self):
        sel = self.selected_tracks()
        if sel:
            self.play_track(sel[0])

    def toggle_play(self):
        if self.mode == "spotify":
            self.sp_toggle()
            return
        if self.state == "playing":
            pygame.mixer.music.pause()
            self.state = "paused"
            self.play_text.set("▶")
            self.set_status("Paused")
        elif self.state == "paused":
            pygame.mixer.music.unpause()
            self.state = "playing"
            self.play_text.set("⏸")
            self.set_status(f"Playing: {self.current.title}")
        else:
            sel = self.selected_tracks()
            lst = self.playlist()
            if sel:
                self.play_track(sel[0])
            elif lst:
                self.play_track(self.bag.pick(lst) if self.shuffle else lst[0])
            else:
                self.set_status("Nothing to play — add some music first.")

    def stop(self):
        if self.mode == "spotify":
            self.sp_cmd(self.spotify.pause)
            return
        pygame.mixer.music.stop()
        self.fading = False
        self.state = "stopped"
        self.offset = 0.0
        self.play_text.set("▶")
        self.time_var.set("0:00")
        self.seek.set(0)
        self.apply_volume()
        self.set_status("Stopped")

    def next_track(self, auto=False):
        if self.mode == "spotify":
            return self.sp_cmd(self.spotify.next)
        if auto and self.repeat == "one" and self.current and os.path.exists(self.current.path):
            return self.play_track(self.current)
        lst = self.playlist()
        ref = self.current
        for _ in range(len(self.queue) + len(lst) + 1):     # bounded, so missing files can't loop
            if self.queue:
                t = self.queue.pop(0)
                self.refresh_queue()
            elif not lst:
                return False
            elif self.shuffle:
                t = self.bag.pick(lst, ref, refill=self.repeat != "off" or not auto)
                if t is None:
                    return False
            else:
                i = lst.index(ref) + 1 if ref in lst else 0
                if i >= len(lst):
                    if auto and self.repeat == "off":
                        return False
                    i = 0
                t = lst[i]
            if os.path.exists(t.path) or not auto:
                return self.play_track(t)
            ref = t                                          # auto-advance: skip missing files
            self.set_status(f"Skipped missing file: {t.title}")
        return False

    def prev_track(self):
        if self.mode == "spotify":
            self.sp_cmd(self.spotify.previous)
            return
        if self.state != "stopped" and self.position() > 3:
            self.seek_to(0)
            return
        while len(self.history) > 1:
            self.history.pop()
            t = self.history.pop()
            if t.id in self.by_id:
                self.play_track(t)
                return
        lst = self.playlist()
        if lst:
            i = (lst.index(self.current) - 1) % len(lst) if self.current in lst else 0
            self.play_track(lst[i])

    def on_track_end(self):
        if not self.next_track(auto=True):
            self.stop()
            self.set_status("Reached the end of the playlist.")

    # ---- seeking
    def position(self):
        """Seconds into the local track."""
        if self.state == "stopped" or not self.current:
            return 0.0
        pos = self.offset + max(0, pygame.mixer.music.get_pos()) / 1000
        d = self.current.duration
        return min(pos, d) if d else pos

    def now_position(self):
        return self.sp_position() if self.mode == "spotify" else self.position()

    def now_duration(self):
        if self.mode == "spotify":
            return self.sp["dur"]
        return self.current.duration if self.current else 0.0

    def seek_to(self, pos):
        if self.mode == "spotify":
            if self.sp["track"]:
                pos = max(0.0, min(pos, self.sp["dur"]))
                self.sp.update(pos=pos, at=time.time())
                self.sp_cmd(lambda: self.spotify.seek(pos * 1000), refresh=False)
            return
        if not self.current or self.state == "stopped":
            return
        pos = max(0.0, min(pos, max(self.current.duration - 0.5, 0)))
        was_paused = self.state == "paused"
        try:
            self.offset = self._start(self.current.path, pos)
        except pygame.error:
            return
        if was_paused:
            pygame.mixer.music.pause()

    def seek_rel(self, delta):
        if self.mode == "spotify" or self.state != "stopped":
            self.seek_to(self.now_position() + delta)

    def _frac(self, e):
        return min(max(e.x / max(self.seek.winfo_width(), 1), 0.0), 1.0)

    def seek_press(self, e):
        self.dragging_seek = True
        self.seek_drag(e)
        return "break"

    def seek_drag(self, e):
        d = self.now_duration()
        if d > 0:
            f = self._frac(e)
            self.seek.set(f * 1000)
            self.time_var.set(fmt_time(f * d))
        return "break"

    def seek_release(self, e):
        self.dragging_seek = False
        d = self.now_duration()
        if d > 0:                       # tracks of unknown length can't be seeked by fraction
            self.seek_to(self._frac(e) * d)
        return "break"

    # ---- modes / volume
    def toggle_shuffle(self):
        self.shuffle = not self.shuffle
        self.bag.reset()
        self.update_mode_buttons()
        if self.mode == "spotify":
            self.sp_cmd(lambda: self.spotify.set_shuffle(self.shuffle), refresh=False)
        self.set_status(f"Shuffle {'on' if self.shuffle else 'off'}")

    def cycle_repeat(self):
        self.repeat = {"off": "all", "all": "one", "one": "off"}[self.repeat]
        self.update_mode_buttons()
        if self.mode == "spotify":
            self.sp_cmd(lambda: self.spotify.set_repeat(SP_REPEAT[self.repeat]), refresh=False)
        self.set_status(f"Repeat: {self.repeat}")

    def update_mode_buttons(self):
        self.shuffle_btn.config(style="On.TButton" if self.shuffle else "TButton")
        icon = "🔂" if self.repeat == "one" else "🔁"
        self.repeat_btn.config(text=f"{icon} {self.repeat.title()}",
                               style="On.TButton" if self.repeat != "off" else "TButton")

    def on_volume(self, val):
        self.volume = float(val) / 100
        if self.muted and self.volume > 0:
            self.muted = False
        self.apply_volume()

    def apply_volume(self):
        if not self.fading:
            pygame.mixer.music.set_volume(0 if self.muted else self.volume)
        shown = 0 if self.muted else int(self.volume * 100)
        self.vol_label.config(text=f"{shown}%")
        self.mute_btn.config(text="🔇" if self.muted or shown == 0 else "🔊")
        if self.mode == "spotify" and self.spotify.connected:
            if self._vol_job:
                self.root.after_cancel(self._vol_job)
            self._vol_job = self.root.after(300, self.push_sp_volume)   # debounce slider drags

    def push_sp_volume(self):
        self._vol_job = None
        pct = 0 if self.muted else int(self.volume * 100)
        self.run_bg(lambda: self.spotify.set_volume(pct),
                    fail=lambda e: self.set_status(str(e)))

    def nudge_volume(self, delta):
        self.vol_scale.set(min(100, max(0, self.volume * 100 + delta)))

    def toggle_mute(self):
        self.muted = not self.muted
        self.apply_volume()

    # ---- sleep timer
    def set_sleep(self, minutes):
        if minutes <= 0:
            self.sleep_end = None
            self.sleep_var.set("")
            self.set_status("Sleep timer off")
        else:
            self.sleep_end = time.time() + minutes * 60
            self.set_status(f"Sleep timer set for {minutes} minute(s)")

    def custom_sleep(self):
        m = simpledialog.askinteger("Sleep timer", "Stop playback after how many minutes?",
                                    minvalue=1, maxvalue=600, parent=self.root)
        if m:
            self.set_sleep(m)

    def fade_out_and_stop(self, ms=2500, steps=25):
        """Fade the volume down manually (pygame's own fadeout can block the UI), then stop."""
        self.fading = True
        start = 0 if self.muted else self.volume

        def step(i=1):
            if not self.fading:                 # cancelled: the user pressed stop / chose a track
                return
            if i > steps:
                self.stop()
                self.set_status("Sleep timer finished — goodnight 😴")
                return
            pygame.mixer.music.set_volume(start * (1 - i / steps))
            self.root.after(ms // steps, step, i + 1)

        step()

    # ============================================================ loops
    def tick(self):
        if self.mode == "local":
            if self.state == "playing" and not self.fading and not pygame.mixer.music.get_busy():
                self.on_track_end()
            pos = self.position() if (self.current and self.state != "stopped") else None
        else:
            pos = self.sp_position() if self.sp["track"] else None
        if pos is not None and not self.dragging_seek:
            d = self.now_duration()
            self.time_var.set(fmt_time(pos))
            self.seek.set(min(pos / d, 1.0) * 1000 if d else 0)

        if self.sleep_end:
            left = self.sleep_end - time.time()
            if left <= 0:
                self.sleep_end = None
                self.sleep_var.set("")
                if self.mode == "spotify":
                    self.sp_cmd(self.spotify.pause)
                    self.set_status("Sleep timer finished — goodnight 😴")
                elif self.state == "playing":
                    self.fade_out_and_stop()
            else:
                self.sleep_var.set(f"😴 {fmt_time(left)}")
        self.root.after(250, self.tick)

    def animate(self):
        """Animated equaliser bars. NOTE: simulated — pygame can't expose the real spectrum."""
        w, h = COVER, 70
        gap = 3
        bw = (w - gap * (BARS - 1)) / BARS
        now = time.time()
        playing = (self.state == "playing") if self.mode == "local" else self.sp["playing"]
        for i in range(BARS):
            if playing:
                target = (0.2 + 0.8 * abs(math.sin(now * 3 + i * 0.55))) * random.uniform(0.45, 1)
                self.levels[i] = self.levels[i] * 0.55 + target * 0.45
            else:
                self.levels[i] *= 0.85
        self.viz.delete("all")
        for i, lv in enumerate(self.levels):
            x = i * (bw + gap)
            self.viz.create_rectangle(x, h - lv * h, x + bw, h, fill=self.accent, outline="")
        self.root.after(50, self.animate)

    # ============================================================ Spotify remote control
    def sp_cmd(self, fn, refresh=True):
        """Send a command to Spotify in the background; refresh the display shortly after."""
        if not self.spotify.connected:
            self.set_status("Spotify is not connected (Online ▸ Spotify: connect).")
            return False
        self.run_bg(fn, done=(lambda _: self.root.after(500, self.sp_poll)) if refresh else None)
        return True

    def sp_toggle(self):
        if self.sp["playing"]:
            self.sp.update(playing=False, pos=self.sp_position(), at=time.time())
            self.play_text.set("▶")
            self.sp_cmd(self.spotify.pause)
        else:
            self.sp.update(playing=True, at=time.time())
            self.play_text.set("⏸")
            self.sp_cmd(self.spotify.resume)

    def sp_position(self):
        pos = self.sp["pos"] + ((time.time() - self.sp["at"]) if self.sp["playing"] else 0)
        d = self.sp["dur"]
        return min(pos, d) if d else pos

    def sp_poll_loop(self):
        if self.mode == "spotify" and self.spotify.connected:
            self.sp_poll()
        self.root.after(SP_POLL_MS, self.sp_poll_loop)

    def sp_poll(self):
        if self._sp_polling or not self.spotify.connected:
            return
        self._sp_polling = True

        def done(snap):
            self._sp_polling = False
            self.sp_apply(snap)

        def fail(exc):
            self._sp_polling = False
            self.set_status(str(exc))

        self.run_bg(self.spotify.current, done, fail)

    def sp_apply(self, snap):
        if self.mode != "spotify":
            return
        if not snap:
            self.sp.update(playing=False)
            self.play_text.set("▶")
            return
        track = snap["track"]
        changed = not self.sp["track"] or self.sp["track"].get("id") != track.get("id")
        self.sp.update(track=track, playing=snap["is_playing"], pos=snap["pos"],
                       dur=track.get("duration", 0.0), at=time.time())
        self.play_text.set("⏸" if snap["is_playing"] else "▶")
        self.shuffle = snap["shuffle"]
        self.repeat = SP_REPEAT_BACK.get(snap["repeat"], "off")
        self.update_mode_buttons()
        if changed:
            self.show_spotify_now_playing(track, snap.get("device", ""))

    def show_spotify_now_playing(self, track, device=""):
        self.title_var.set(track.get("title", ""))
        self.artist_var.set(track.get("artist", ""))
        self.album_var.set(track.get("album", ""))
        self.total_var.set(fmt_time(track.get("duration", 0)))
        self.root.title(f"♪ {track.get('title', '')} — {APP_NAME}")
        self.mark_playing(None)
        if device:
            self.set_status(f"Spotify on {device}: {track.get('title', '')}")
        url = track.get("art")
        self.sp["art"] = url
        self.draw_cover(None)
        if url:
            self.run_bg(lambda: online.fetch_bytes(url),
                        done=lambda data: self.sp["art"] == url and self.draw_cover(data),
                        fail=lambda e: None)

    def enter_spotify(self):
        if self.mode == "spotify":
            return
        pygame.mixer.music.stop()          # only one source may make sound at a time
        self.fading = False
        self.state = "stopped"
        self.mark_playing(None)
        self.mode = "spotify"

    def leave_spotify(self):
        if self.mode != "spotify":
            return
        self.mode = "local"
        self.sp.update(track=None, playing=False)
        if self.spotify.connected:
            self.run_bg(self.spotify.pause, fail=lambda e: None)

    def ensure_spotify(self, then=None):
        """Run `then` once Spotify is connected, signing in first if necessary."""
        if self.spotify.connected:
            if then:
                then()
            return True
        if self._sp_connecting:
            self.set_status("Spotify sign-in is already in progress — check your browser.")
            return False
        cid = self.cfg.get("spotify_client_id") or self.set_spotify_client_id()
        if not cid:
            return False
        self._sp_connecting = True
        self.set_status("Signing in to Spotify… finish in your browser window.")

        def done(_):
            self._sp_connecting = False
            self.set_status(f"Connected to Spotify as {self.spotify.user_name}.")
            if then:
                then()

        def fail(exc):
            self._sp_connecting = False
            self.set_status(str(exc))
            messagebox.showwarning(APP_NAME, str(exc), parent=self.root)

        self.run_bg(lambda: self.spotify.connect(cid), done, fail)
        return False

    def set_spotify_client_id(self):
        cid = simpledialog.askstring(
            "Spotify Client ID",
            "Paste the Client ID of your Spotify developer app.\n"
            f"(Redirect URI must be exactly {online.SPOTIFY_REDIRECT})",
            initialvalue=self.cfg.get("spotify_client_id", ""), parent=self.root)
        cid = (cid or "").strip()
        if not cid:
            return ""
        if cid != self.cfg.get("spotify_client_id") and self.spotify.connected:
            self.spotify_disconnect()
        self.cfg["spotify_client_id"] = cid
        self.set_status("Spotify Client ID saved.")
        return cid

    def spotify_disconnect(self):
        self.leave_spotify()
        self.spotify.disconnect()
        self.set_status("Disconnected from Spotify.")

    def spotify_devices(self):
        self.ensure_spotify(lambda: self.run_bg(self.spotify.devices, self.device_dialog))

    def device_dialog(self, devices):
        if not devices:
            messagebox.showinfo("Spotify devices",
                                "No devices found. Open Spotify on your computer or phone "
                                "and play something once.", parent=self.root)
            return
        t = THEMES[self.theme]
        dlg = tk.Toplevel(self.root)
        dlg.title("Choose Spotify device")
        dlg.transient(self.root)
        dlg.configure(bg=t["bg"], padx=12, pady=12)
        lb = tk.Listbox(dlg, width=46, height=min(len(devices), 8), font=FONT, bg=t["field"],
                        fg=t["fg"], selectbackground=self.accent, activestyle="none",
                        highlightthickness=0)
        for d in devices:
            lb.insert(tk.END, f"{d.get('name', '?')}  ({d.get('type', '')})"
                              + ("   ● active" if d.get("is_active") else ""))
        lb.pack(pady=(0, 10))

        def choose(_e=None):
            sel = lb.curselection()
            if not sel:
                return
            dev = devices[sel[0]]
            dlg.destroy()
            self.run_bg(lambda: self.spotify.transfer(dev["id"]),
                        done=lambda _: self.set_status(f"Playback moved to {dev.get('name')}."))

        lb.bind("<Double-1>", choose)
        ttk.Button(dlg, text="Use this device", command=choose).pack()
        dlg.grab_set()

    # ============================================================ Apple Music
    def apple_set_credentials(self):
        c = self.cfg
        team = simpledialog.askstring("Apple Music", "Team ID:",
                                      initialvalue=c.get("apple_team_id", ""), parent=self.root)
        if team is None:
            return
        key_id = simpledialog.askstring("Apple Music", "Key ID:",
                                        initialvalue=c.get("apple_key_id", ""), parent=self.root)
        if key_id is None:
            return
        key_path = filedialog.askopenfilename(
            title="Select your MusicKit private key (.p8)",
            filetypes=[("Apple private key", "*.p8"), ("All files", "*.*")])
        if not key_path:
            return
        store = simpledialog.askstring(
            "Apple Music", "Storefront (two-letter country code, e.g. us, gb, in):",
            initialvalue=c.get("apple_storefront", "us"), parent=self.root)
        if store is None:
            return
        c.update(apple_team_id=team.strip(), apple_key_id=key_id.strip(),
                 apple_key_path=key_path, apple_storefront=(store.strip() or "us").lower())
        self.apple.reset()
        self.set_status("Apple Music developer credentials saved.")

    def apple_sign_in(self):
        if not self.apple.has_credentials():
            messagebox.showinfo("Apple Music", "Set your developer credentials first "
                                "(Online ▸ Apple Music: set developer credentials…).",
                                parent=self.root)
            return
        self.set_status("Opening your browser to sign in to Apple Music…")

        def done(token):
            self.cfg["apple_user_token"] = token
            self.set_status("Signed in to Apple Music.")

        self.run_bg(self.apple.authorize_user, done)

    def apple_sign_out(self):
        self.cfg.pop("apple_user_token", None)
        self.set_status("Signed out of Apple Music.")

    # ============================================================ Online tab actions
    def online_fetch(self, work, label):
        self.set_status(f"{label}…")

        def done(items):
            self.show_online(items)
            self.set_status(f"{len(items)} result(s)." if items else "No results.")

        self.run_bg(work, done)

    def show_online(self, items):
        self.online_items = items
        self.online_tree.delete(*self.online_tree.get_children())
        for i, it in enumerate(items):
            icon = "▤" if it.get("kind") == "playlist" else "♪"
            dur = fmt_time(it["duration"]) if it.get("duration") else ""
            self.online_tree.insert("", "end", iid=str(i), values=(
                icon, it.get("title", ""), it.get("artist", ""), it.get("album", ""), dur))

    def selected_online(self):
        sel = self.online_tree.selection()
        if not sel:
            self.set_status("Select a result first.")
            return None
        return self.online_items[int(sel[0])]

    def online_search(self):
        q = self.online_query.get().strip()
        if not q:
            return
        if self.src_var.get() == "Spotify":
            self.ensure_spotify(lambda: self.online_fetch(
                lambda: self.spotify.search(q), f"Searching Spotify for “{q}”"))
        else:
            self.online_fetch(lambda: self.apple.search(q), f"Searching Apple Music for “{q}”")

    def online_my_playlists(self):
        if self.src_var.get() == "Spotify":
            self.ensure_spotify(lambda: self.online_fetch(self.spotify.my_playlists,
                                                          "Loading your Spotify playlists"))
        else:
            self.online_fetch(self.apple.library_playlists, "Loading your Apple Music playlists")

    def online_my_songs(self):
        if self.src_var.get() == "Spotify":
            self.ensure_spotify(lambda: self.online_fetch(self.spotify.saved_tracks,
                                                          "Loading your liked songs"))
        else:
            self.online_fetch(self.apple.library_songs, "Loading your Apple Music songs")

    def online_open_playlist(self):
        it = self.selected_online()
        if not it:
            return
        if it.get("kind") != "playlist":
            self.set_status("That result is a song, not a playlist.")
            return
        if self.src_var.get() == "Spotify":
            self.ensure_spotify(lambda: self.online_fetch(
                lambda: self.spotify.playlist_tracks(it["id"]), "Loading playlist tracks"))
        else:
            self.online_fetch(lambda: self.apple.playlist_tracks(it), "Loading playlist tracks")

    def online_play(self):
        it = self.selected_online()
        if not it:
            return
        if self.src_var.get() == "Spotify":
            self.ensure_spotify(lambda: self.sp_play(it))
        elif it.get("url"):
            online.open_in_apple_music(it["url"])
            self.set_status(f"Opened “{it.get('title', '')}” in Apple Music.")
        else:
            self.set_status("This result has no link to open.")

    def sp_play(self, it):
        def work():
            if it.get("kind") == "playlist":
                self.spotify.play(context_uri=it["uri"])
            else:
                self.spotify.play(uris=[it["uri"]])

        def done(_):
            self.enter_spotify()
            self.set_status(f"Playing on Spotify: {it.get('title', '')}")
            self.root.after(800, self.sp_poll)

        self.run_bg(work, done)

    def online_queue(self):
        it = self.selected_online()
        if not it:
            return
        if self.src_var.get() != "Spotify" or it.get("kind") != "track":
            self.set_status("Only Spotify songs can be added to the Spotify queue.")
            return
        self.ensure_spotify(lambda: self.run_bg(
            lambda: self.spotify.add_to_queue(it["uri"]),
            done=lambda _: self.set_status(f"Added to Spotify queue: {it.get('title', '')}")))

    def online_like(self):
        it = self.selected_online()
        if not it:
            return
        if self.src_var.get() != "Spotify" or it.get("kind") != "track":
            self.set_status("Only Spotify songs can be liked here.")
            return
        self.ensure_spotify(lambda: self.run_bg(
            lambda: self.spotify.like(it["uri"]),
            done=lambda _: self.set_status(f"Liked: {it.get('title', '')}")))

    def online_open_url(self):
        it = self.selected_online()
        if not it or not it.get("url"):
            self.set_status("This result has no link to open.")
            return
        if self.src_var.get() == "Spotify":
            webbrowser.open(it["url"])
        else:
            online.open_in_apple_music(it["url"])

    def play_url(self):
        url = simpledialog.askstring(
            "Play from URL", "Paste a direct link to an mp3 / ogg / wav / flac file:",
            parent=self.root)
        url = (url or "").strip()
        if not url:
            return
        self.set_status("Downloading…")
        last = [0.0]

        def progress(done, total):
            now = time.time()
            if now - last[0] < 0.3:
                return
            last[0] = now
            text = (f"Downloading… {done * 100 // total}%" if total
                    else f"Downloading… {done // 1024} KB")
            self.ui_queue.put(lambda: self.set_status(text))

        def done(path):
            known = next((t for t in self.tracks
                          if os.path.normcase(t.path) == os.path.normcase(path)), None)
            if known is None:
                known = core.read_track(path, self.next_id)
                stem = os.path.splitext(os.path.basename(path))[0]
                if known.title == stem:      # no tag: the cache name is a hash, so use the URL
                    name = os.path.splitext(os.path.basename(
                        urllib.parse.unquote(urllib.parse.urlparse(url).path)))[0]
                    known.title = name or urllib.parse.urlparse(url).netloc
                self.add_track_obj(known)
                self.refresh_tree()
            self.play_track(known)

        self.run_bg(lambda: online.download_audio(url, progress=progress), done)

    # ============================================================ keys & misc
    def bind_keys(self):
        def guard(fn):
            def handler(e):
                try:
                    w = self.root.focus_get()
                except KeyError:         # Tk quirk: focus can sit on a combobox popdown
                    return None
                if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, ttk.Button)):
                    return None          # typing, or a focused button handles Space itself
                if e.state & 0x4:        # Ctrl+<letter> belongs to the menu shortcuts
                    return None
                fn()
                return "break"
            return handler

        keys = {
            "<space>": self.toggle_play,
            "<Left>": lambda: self.seek_rel(-5),
            "<Right>": lambda: self.seek_rel(5),
            "n": self.next_track, "p": self.prev_track, "m": self.toggle_mute,
            "s": self.toggle_shuffle, "r": self.cycle_repeat, "f": self.toggle_fav_current,
        }
        for key, fn in keys.items():
            self.root.bind(key, guard(fn))
            if len(key) == 1:            # still works with Caps Lock on
                self.root.bind(key.upper(), guard(fn))
        self.root.bind("<Control-Up>", lambda e: self.nudge_volume(5))
        self.root.bind("<Control-Down>", lambda e: self.nudge_volume(-5))
        self.root.bind("<Control-o>", lambda e: self.add_files())
        self.root.bind("<Control-O>", lambda e: self.add_folder())
        self.root.bind("<Control-f>", lambda e: self.search_entry.focus_set())
        self.root.bind("<Control-q>", lambda e: self.quit())
        self.root.bind("<Escape>", lambda e: (self.search_var.set(""), self.root.focus_set()))

    def toggle_fav_current(self):
        if self.mode == "spotify":
            tr = self.sp["track"]
            if tr and tr.get("uri"):
                self.sp_cmd(lambda: self.spotify.like(tr["uri"]), refresh=False)
                self.set_status("♥ Liked on Spotify")
            return
        if self.current:
            self.current.favorite = not self.current.favorite
            self.refresh_tree()
            self.set_status(("♥ Added to" if self.current.favorite else "Removed from")
                            + " favourites")

    def show_shortcuts(self):
        messagebox.showinfo("Keyboard shortcuts",
                            "Space\t\tPlay / Pause\nN / P\t\tNext / Previous\n"
                            "← / →\t\tSeek -5s / +5s\nCtrl+↑ / ↓\tVolume\n"
                            "M\t\tMute\nS\t\tShuffle\nR\t\tCycle repeat\nF\t\tFavourite current song\n"
                            "Ctrl+O\t\tAdd files\nCtrl+Shift+O\tAdd folder\n"
                            "Ctrl+F\t\tSearch\nEsc\t\tClear search\nDel\t\tRemove selected\n\n"
                            "Mouse: double-click to play, right-click for menu,\n"
                            "click ♥ to favourite, drag rows to reorder,\n"
                            "click column headers to sort, drag the seek bar.")

    def show_about(self):
        messagebox.showinfo(f"About {APP_NAME}",
                            f"{APP_NAME} {__version__}\n\nTkinter + Pygame desktop player with "
                            "Spotify remote control, Apple Music search and URL playback.")

    def set_status(self, text):
        self.status_var.set(text)

    def quit(self):
        self.save_config()
        try:
            pygame.mixer.quit()
        except pygame.error:
            pass
        self.root.destroy()


def main():
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    MusicPlayer(root)
    root.mainloop()
