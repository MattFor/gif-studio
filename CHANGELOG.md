# Changelog

All notable changes to GIF Studio are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 19:16 CET 12-12-2026

### Added

- Desktop workbench for Linux, Windows and macOS with a dark theme, File and Help menus, keyboard shortcuts (F1 lists them) and high-DPI scaling.
- Local videos, or links fetched with `yt-dlp` (`--no-playlist`; YouTube radio and playlist links are cut down to one video) with progress and cancel. `Ctrl+V` opens a copied link or file path.
- Frame-accurate scrubbing that decodes one frame at a time, a 7-frame filmstrip that the mouse wheel scrolls, and a skip past black intros.
- `In` and `Out` by key or by dragging the range edges (`Out` never goes before `In`), cutout ranges, Frame 0 rotation for static Discord avatars, rotation, flips, and a draggable crop box with wheel zoom.
- Seamless loop modes (`straight`, `pingpong`, cosine `crossfade`, `black-fade`) with a live loop and seam preview that marks its place on the timeline.
- A progress bar in the status bar while a video opens, downloads, renders or exports.
- Presets for full-frame size and frame-rate matrices, Discord avatars, 17:6 and 5:2 banners (crop, stretch or pad), emoji, stickers, Steam artwork, animated WebP, HQ GIF and H.264 MP4.
- Automatic size-cap fitting, per-frame 256-colour Floyd-Steinberg GIFs (`diff_mode=none`), parallel export, and `README.txt` and `settings.txt` next to the files.
- Projects (`.gifstudio.json`) that find a moved video next to them or fetch it again, a prompt before unsaved clips are lost, and headless export from the command line.
- Remembered window size, folders and export choices.
- Linux AppImage (with `.zsync` update data), Windows portable zip, and macOS apps for Apple silicon and Intel.

[1.0.0]: https://github.com/MattFor/gif-studio/releases/tag/v1.0.0
