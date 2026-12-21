# Changelog

All notable changes to GIF Studio are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- GIF Studio needs Pillow 13 or later. Earlier versions have known security problems.
- The viewer reads GIF, WebP, PNG, JPEG and BMP only. A file of another type with one of these names no longer opens.

### Fixed

- An image that is too large, or broken in an unusual way, shows a message. Before, the window stayed blank.
- A folder with a file name such as `5²5.gif` opens.

## [1.1.0] - 13:37 CET 19-12-2026

### Added

- A fast, bare viewer for GIF, animated WebP and APNG files (and PNG, JPEG and BMP). It shows the first frame at once and plays each frame for its own delay. It also steps frames, zooms and pans, goes full screen, and shows transparency on a dark, checkered or light background. Arrow keys go through the files in the folder, right-click opens a menu, and F1 lists the keys.
- `E` in the viewer opens the file in the workbench. In the workbench, `View` on the Export tab and `File > View Exported Files` open your exports in the viewer, and `File > View GIF...` opens any file.
- `--view` and `--edit` options. Several files, or a folder, open together in the viewer.

### Changed

- `gif-studio loop.gif` now opens the viewer. On Linux and Windows, so does a GIF or WebP opened from the file manager. To open one in the workbench, press `E` in the viewer or use `--edit`.
- The Linux desktop entry also opens WebP files and takes several files at once.

### Fixed

- `[` and `]` jump to `In` and `Out` with every Tk version (Tk 9 reports these keys differently).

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

[1.1.0]: https://github.com/MattFor/gif-studio/releases/tag/v1.1.0
[1.0.0]: https://github.com/MattFor/gif-studio/releases/tag/v1.0.0
