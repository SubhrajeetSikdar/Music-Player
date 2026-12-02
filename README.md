# 🎧 Pro Music Player

[![CI](https://github.com/<your-username>/pro-music-player/actions/workflows/ci.yml/badge.svg)](https://github.com/<your-username>/pro-music-player/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

A feature-rich desktop music player written in Python with **Tkinter** and **Pygame**. It has a library view, a play queue, seekable playback, album art, themes and a lot of keyboard and mouse shortcuts, and it remembers your session between launches. It can also search **Spotify** and **Apple Music** and play audio from web links.

<!-- Add a screenshot: save it as docs/screenshot.png and uncomment the line below -->
<!-- ![Pro Music Player screenshot](docs/screenshot.png) -->

## Table of contents

- [Features](#-features)
- [Installation](#-installation)
- [Usage](#-usage)
- [Online setup](#-online-setup)
- [How it works](#-how-it-works) (architecture and flowcharts)
- [Project structure](#-project-structure)
- [Saved data](#-saved-data)
- [Limitations](#-limitations)
- [Troubleshooting](#-troubleshooting)
- [Development](#-development)
- [Contributing](#-contributing)
- [License](#-license)

## ✨ Features

**Playback**
- Play, pause, stop, next and previous, with a seekable progress bar (click or drag) and ±10 s skip buttons
- Shuffle (every song plays once per cycle, no immediate repeats), plus repeat modes: **Off / All / One**
- Smart "previous": restarts the song if more than 3 s in, otherwise returns to the last song played
- Volume slider and mute
- Sleep timer (15 / 30 / 45 / 60 min or custom) with a smooth fade-out

**Library and playlists**
- Add individual files or whole folders (scanned recursively, in the background, so the window never freezes)
- Reads title, artist, album and duration from tags (via `mutagen`) and caches them for fast start-up
- Sortable columns: click any header
- Live search across title, artist and album
- Filters: **All**, **Favourites** and **Most played** (top 25)
- Favourites: click the ♥ in a row or press `F`
- Play counts are tracked per song
- Drag rows to reorder, or use Move up / Move down
- Open and save `.m3u` playlists (relative paths are resolved against the playlist's folder)
- Track info dialog (length, size, path and more)

**Play queue**
- "Play next" and "Add to queue" from the right-click menu
- A dedicated Queue tab, where you can double-click to play or remove items

**Online**
- **Spotify:** search tracks and playlists, browse your playlists and liked songs, and use the player as a remote control (play, pause, next, previous, seek, volume, shuffle, repeat, add to queue, like). Audio plays on a Spotify device such as the desktop app or your phone.
- **Apple Music:** search the catalogue (works with no sign-in via the free iTunes Search API), browse your library playlists and songs (with developer credentials), and open songs in the Apple Music app.
- **Play from URL:** paste a direct link to an mp3, ogg, wav or flac file and it is downloaded, added to your library and played.
- All network calls run in background threads, so the window never freezes.

**Interface**
- Album art display (mp3 and flac embedded covers; needs Pillow)
- Animated equaliser bars (visual only, see [Limitations](#-limitations))
- Dark and light themes, with a custom accent colour picker
- Always-on-top option
- Optional drag-and-drop of files and folders onto the window
- Session restore: library, favourites, play counts, volume, shuffle, repeat, theme and window size

## 📦 Supported formats

`.mp3` · `.wav` · `.ogg` · `.flac`

## 🚀 Installation

**Requirements:** Python 3.9 or newer.

```bash
git clone https://github.com/<your-username>/pro-music-player.git
cd pro-music-player
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pro_music_player
```

Or install it as a command:

```bash
pip install .            # core player only
pip install ".[online]"  # + Spotify / Apple Music support
pip install ".[all]"     # + drag & drop as well
pro-music-player
```

Only want local playback? `pip install pygame mutagen pillow` is enough; the online features switch themselves off (with a helpful message) if `spotipy` / `pyjwt` are missing. For drag & drop add `pip install tkinterdnd2`.

> **Linux:** Tkinter is not always bundled with Python. Install it with  
> `sudo apt install python3-tk` (Debian/Ubuntu) or `sudo dnf install python3-tkinter` (Fedora).

## 🎮 Usage

1. Click **＋ Files** or **＋ Folder** (or press `Ctrl+O` / `Ctrl+Shift+O`), or drag music onto the window.
2. Double-click a song to play it.
3. Right-click a song for queue, favourite, reorder, info and remove options.

### Keyboard shortcuts

| Key | Action |
|---|---|
| `Space` | Play / Pause |
| `N` / `P` | Next / Previous |
| `←` / `→` | Seek −5 s / +5 s |
| `Ctrl` + `↑` / `↓` | Volume up / down |
| `M` | Mute |
| `S` | Toggle shuffle |
| `R` | Cycle repeat mode |
| `F` | Favourite the current song (like it, when controlling Spotify) |
| `Ctrl+O` | Add files |
| `Ctrl+Shift+O` | Add folder |
| `Ctrl+F` | Focus search |
| `Esc` | Clear search |
| `Del` | Remove selected tracks from the library |
| `Ctrl+Q` | Quit |

Single-letter shortcuts are ignored while you are typing in a text box, and never fire together with `Ctrl`.

### Mouse

| Action | Result |
|---|---|
| Double-click a row | Play it |
| Right-click a row | Context menu |
| Click the ♥ column | Toggle favourite |
| Drag a row | Reorder (only when no search or filter is active) |
| Click a column header | Sort (click again to reverse) |
| Click or drag the seek bar | Jump to a position |

## 🌐 Online setup

All online features live in the **Online** tab and the **Online** menu.

### Spotify

1. You need a **Spotify Premium** account. Spotify requires Premium both to create a developer app and to control playback.
2. Go to the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard), create an app and choose **Web API**.
3. In the app settings add this exact Redirect URI: `http://127.0.0.1:8888/callback`
4. In the player choose **Online ▸ Spotify: set Client ID…** and paste the Client ID. No client secret is needed (the app uses the PKCE sign-in flow).
5. Search in the Online tab. The first time, your browser opens so you can approve access.
6. Open Spotify on your computer or phone and play something once, so there is an active device. Use **Online ▸ Spotify: choose playback device…** to switch devices.

Spotify rules that affect this app (as of the February 2026 changes):
- Apps in Development Mode work only for the app owner plus up to 5 users you add under *User Management* in the dashboard.
- Search returns at most 10 results per request, so the player makes two requests and shows up to 20 tracks.
- The tracks inside a playlist can only be listed for playlists you own or collaborate on. Other playlists can still be played with **Play**.

### Apple Music

- **No setup needed for search.** Without credentials the player uses the free iTunes Search API. Results open in the Apple Music app (or your browser).
- **For catalogue search through the official API and your own library** you need a paid [Apple Developer Program](https://developer.apple.com/programs/) membership:
  1. Create a **MusicKit key** and download the `.p8` file. Note your **Team ID** and the **Key ID**.
  2. Choose **Online ▸ Apple Music: set developer credentials…** and enter the Team ID, Key ID, the `.p8` file and your storefront (a two-letter country code such as `us`).
  3. For library access choose **Online ▸ Apple Music: sign in…**. A page opens in your browser where you approve access with your Apple ID.

### Play from URL

Choose **Online ▸ Play audio from URL…** and paste a direct link to an audio file. Files are downloaded to a temporary cache (200 MB limit) and added to your library.

## 🧭 How it works

### Architecture

The player is split so that everything that doesn't need a window lives in `core.py` (and is unit tested), the network code lives in `online_services.py`, and `app.py` only deals with the UI and glues the rest together.

```mermaid
flowchart LR
    User([User]) --> UI

    subgraph App["pro_music_player"]
        UI["app.py<br/>Tkinter UI + controller"]
        Core["core.py<br/>Track model, tags, shuffle,<br/>m3u, config"]
        Online["online_services.py<br/>Spotify, Apple Music,<br/>URL download"]
    end

    UI -->|"local playback"| Pygame["pygame.mixer"]
    UI --> Core
    UI -->|"background threads"| Online
    Core --> Mutagen["mutagen<br/>(tags, cover art)"]
    Core --> Config[("~/.pro_music_player.json")]
    Online --> Spotify["Spotify Web API<br/>(spotipy, PKCE)"]
    Online --> Apple["Apple Music API<br/>and iTunes Search"]
    Online --> Web["Direct audio URLs"]
    Spotify -.->|"remote control"| Device["Spotify device<br/>(app / phone)"]
    Pygame --> Speakers([Speakers])
    Device --> Speakers
```

### Choosing the next song

This is what happens when a song ends (`auto`) or you press Next. Play queue items always win, except that **Repeat: One** repeats the current song when it ends on its own.

```mermaid
flowchart TD
    A([Song ended or Next pressed]) --> M{"Controlling<br/>Spotify?"}
    M -- yes --> M1["Send 'next' to Spotify"]
    M -- no --> B{"Auto-advance and<br/>Repeat = One?"}
    B -- yes --> B1["Replay the current song"]
    B -- no --> C{"Play queue<br/>empty?"}
    C -- no --> C1["Pop first queued song"]
    C -- yes --> D{"Shuffle on?"}
    D -- yes --> E{"Songs left in<br/>this shuffle cycle?"}
    E -- yes --> E1["Take next song from the shuffle bag"]
    E -- "no, and repeat off, auto" --> STOP
    E -- "no, otherwise" --> E2["Refill the bag and take a song"]
    D -- no --> F{"Reached the end<br/>of the list?"}
    F -- no --> F1["Take the following song"]
    F -- yes --> G{"Auto-advance and<br/>Repeat = Off?"}
    G -- yes --> STOP
    G -- no --> G1["Wrap around to the first song"]
    B1 --> H
    C1 --> H
    E1 --> H
    E2 --> H
    F1 --> H
    G1 --> H
    H{"File exists?"} -- yes --> PLAY(["Play it"])
    H -- "no, auto-advance" --> I["Skip it and pick again"] --> C
    H -- "no, manual" --> W(["Warn: file missing"])
    STOP(["Stop: end of playlist"])
```

### Threading model

Tkinter is not thread-safe, so slow work (scanning folders, reading tags, network calls, Spotify sign-in) runs in a worker thread. The worker never touches a widget: it posts a callback to a queue, and the Tk main loop runs those callbacks a few times a second.

```mermaid
sequenceDiagram
    participant UI as Tk main thread
    participant W as Worker thread
    participant Q as ui_queue
    participant S as Network / disk

    UI->>W: run_bg(work, done, fail)
    UI->>UI: stays responsive
    W->>S: work()
    S-->>W: result or error
    W->>Q: put(done(result)) or put(fail(error))
    loop every 100 ms (pump)
        UI->>Q: get callbacks
        Q-->>UI: done(result) / fail(error)
    end
    UI->>UI: update widgets
```

### Playing from Spotify

Spotify does not let third-party apps decode its audio, so in Spotify mode the player is a remote control. Only one source makes sound at a time: starting a local song pauses Spotify, and starting Spotify stops the local engine.

```mermaid
flowchart TD
    A([Double-click a Spotify result]) --> B{"Signed in<br/>to Spotify?"}
    B -- no --> C{"Client ID<br/>saved?"}
    C -- no --> C1["Ask for the Client ID"] --> C2{"Entered?"}
    C2 -- no --> X([Cancel])
    C2 -- yes --> D
    C -- yes --> D["Browser sign-in (PKCE)<br/>in a worker thread"]
    D --> E
    B -- yes --> E["Send play request<br/>to the active device"]
    E --> F{"Success?"}
    F -- no --> G["Show the reason, e.g. no active device<br/>or Premium required<br/>(local audio keeps playing)"]
    F -- yes --> H["Switch to Spotify mode<br/>and stop local audio"]
    H --> I["Poll Spotify every 2.5 s:<br/>title, position, shuffle, repeat"]
    I --> J["Transport buttons, seek bar,<br/>volume and shortcuts<br/>control the Spotify device"]
```

## 🗂️ Project structure

```
pro-music-player/
├── pro_music_player/
│   ├── __init__.py
│   ├── __main__.py          # python -m pro_music_player
│   ├── app.py               # Tkinter UI and playback controller
│   ├── core.py              # Track model, tags, shuffle, .m3u, config (no GUI imports)
│   └── online_services.py   # Spotify, Apple Music and URL download helpers
├── tests/                   # unit tests (run headless, no audio or display needed)
├── .github/workflows/ci.yml # runs the tests on Python 3.9 - 3.12
├── CHANGELOG.md
├── LICENSE
├── pyproject.toml
├── requirements.txt
└── README.md
```

## 💾 Saved data

Your session is saved on exit to a JSON file in your home folder:

```
~/.pro_music_player.json            # settings, library, and online credentials
~/.pro_music_player_spotify.json    # Spotify sign-in token cache
```

The first file may contain your Apple Music user token and Spotify Client ID, so the player restricts it to your user account where the OS supports that. Do not share or commit these files (they are already in `.gitignore`). Delete them to reset the player or sign out. Music files themselves are never modified or copied.

## ⚠️ Limitations

- **Spotify audio is not played inside this app.** Spotify does not allow third-party apps to decode its streams, so the player controls a Spotify device instead. The seek bar, volume, shuffle and repeat all control that device.
- **Apple Music songs are not played inside this app either.** Apple only allows playback through MusicKit in its own apps or a browser, so songs are opened in the Apple Music app.
- **The local play queue, favourites and play counts apply to local files only.** In Spotify mode the Spotify queue is used.
- **Web links must be direct audio files.** Live radio streams and pages like YouTube are not supported.
- **The equaliser bars are simulated.** Pygame cannot expose the real audio spectrum, so the animation reacts to play/pause but not to the music itself.
- **No real equalizer or playback-speed control.** Pygame's mixer doesn't support them. A different backend such as `python-vlc` would be needed.
- **Seeking depends on the format.** It works for mp3 and ogg. For some wav files, seeking may restart the song from the beginning.
- **Album art** is only read from mp3 (ID3) and flac files, and requires Pillow.
- **You are not signed in automatically on start-up.** Spotify sign-in happens the first time you use an online feature in each session (your browser may not need to open again if the saved token is still valid).

## 🛠️ Troubleshooting

| Problem | Fix |
|---|---|
| `Could not start audio device` | Make sure an output device is connected and not exclusively used by another app. |
| `ModuleNotFoundError: No module named 'tkinter'` | Install Tkinter for your OS (see the Linux note above). |
| `ModuleNotFoundError: No module named 'pro_music_player'` | Run from the repository root with `python -m pro_music_player`, not `python app.py`. |
| No album art shown | Install Pillow (`pip install pillow`) and check the file has embedded art. |
| Spotify: `INVALID_CLIENT: Invalid redirect URI` | The Redirect URI in the dashboard must be exactly `http://127.0.0.1:8888/callback`. |
| Spotify: `No active device` | Open Spotify on any device and play a song once, or use **Choose playback device**. |
| Spotify: 403 errors | Check that the app owner has Premium and that your account is listed under *User Management*. |
| Apple Music: developer token rejected | Check the Team ID, Key ID and that the `.p8` file matches that Key ID. |
| Apple Music sign-in page fails | Try another browser, and make sure port 8765 is free. Sign-in is the least-tested part of the app. |
| Drag & drop does nothing | Install the optional package: `pip install tkinterdnd2`. |
| Emoji icons look broken | Your system font may lack emoji glyphs. Install a font such as *Segoe UI Emoji* or *Noto Color Emoji*. |

## 🧪 Development

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -t . -v
```

The tests need neither a display nor an audio device: `tests/test_app_logic.py` swaps Tkinter and pygame for lightweight fakes, `tests/test_online_services.py` talks to a local HTTP server instead of the internet, and `tests/test_core.py` covers the pure logic. They check behaviour (playback order, shuffle, repeat, sleep fade, Spotify mode switching, config round-trip), **not** how the window looks or how audio sounds, so please still try your changes in the real app.

## 🤝 Contributing

Contributions are welcome:

1. Fork the repository
2. Create a branch: `git checkout -b feature/my-feature`
3. Add or update tests for your change and run them (see above)
4. Commit your changes: `git commit -m "Add my feature"`
5. Push the branch: `git push origin feature/my-feature`
6. Open a pull request

Ideas for future work: lyrics display, a mini-player mode, a VLC backend with a real equalizer and speed control, extra tag formats (m4a, opus), and internet radio streaming.

## 📄 License

Released under the [MIT License](LICENSE). Replace `<your name>` in the license file with your own.
