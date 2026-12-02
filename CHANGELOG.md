# Changelog

## 2.1.0

### Added
- **Online tab and menu are now actually wired up.** The previous version documented Spotify,
  Apple Music and play-from-URL, but `online_services.py` was never imported by the player.
  Spotify remote control (search, playlists, liked songs, devices, queue, like, seek, volume,
  shuffle, repeat), Apple Music search/library and URL playback are all reachable from the UI.
- Shuffle that plays every track once per cycle (no immediate repeats); with repeat off it
  stops after the cycle ends.
- Library scan and tag reading run in a background thread (large folders no longer freeze the UI).
- Tag cache: start-up no longer re-reads every file's tags; files are re-read only if they changed.
- Relative paths in `.m3u` playlists are resolved against the playlist's folder.
- Atomic config saving (no corrupt file if the app is killed mid-save); config is `chmod 600`.
- Auto-advance skips files that have gone missing instead of stopping.
- Package layout, tests (80+), CI workflow, `pyproject.toml`, `requirements.txt`.

### Fixed
- `Ctrl+F` (focus search) also toggled the current song's favourite, because Tk single-letter
  bindings fire regardless of modifiers. Letter shortcuts now ignore `Ctrl`, and work with Caps Lock.
- Pressing `Space` while a button had focus could trigger the button *and* the global Play/Pause
  shortcut (pause, then immediately resume). Focused buttons now handle Space themselves.
- Sleep timer could skip to the next song during the fade-out; the fade is now a manual volume
  ramp that cannot trigger track-advance and cannot block the UI.
- Clicking the seek bar on a track with unknown length restarted the song.
- "Repeat one" was overridden by the play queue.
- The volume label could be referenced before it was created during start-up (`ttk.Scale` fires its
  callback on `set()`); widgets are now created in a safe order.
- "Clear library" and "Remove" left the removed song's title in the Now Playing panel.
- A malformed config file entry could stop the whole library from loading.
- Download helper left `.part` files behind on errors and did not handle timeouts.
- Sort arrows stayed on the column header after a manual drag-reorder.
- Per-play full-table refresh replaced by updating only the affected rows.
- Filter label unified to "Favourites" (README and UI disagreed).

### Changed
- Entry point is now `python -m pro_music_player` (or the `pro-music-player` command).
- `Enhanced_Verison.py` (sic) became `pro_music_player/app.py`; non-GUI logic moved to `core.py`.
