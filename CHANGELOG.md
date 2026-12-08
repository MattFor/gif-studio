# Changelog

All notable changes to GIF Studio are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Cross-platform Tkinter desktop workbench (`Linux`, `Windows`, `macOS`) with dark theme and interactive Cairo-free Pillow canvas.
- Local video loading and single-pass `yt-dlp` URL fetching with `--no-playlist`, YouTube radio/playlist URL normalisation, live stage and percent progress, and cancellation.
- Frame-accurate timeline scrubbing, 7-frame centred filmstrip, cutout exclusions, circular Frame 0 rotation for Discord static avatars, rotation (`0`/`90`/`180`/`270` deg), flips, and draggable crop guides.
- Seamless loop modes (`straight`, `pingpong`, cosine `crossfade`, `black-fade`) with live in-app loop and seam preview.
- Format presets matching `~/pictures/gifs`: full-frame resolution × FPS matrices, Discord PFP, 17:6 and 5:2 banners (crop, stretch, pad), emojis, stickers, Steam artwork, animated WebP, HQ master GIF, and clean H.264 MP4.
- Automatic size-cap fitting, per-frame 256-colour Floyd-Steinberg encoding (`diff_mode=none`), parallel export, project save/load (`.gifstudio.json`), headless CLI export, and auto-generated `README.txt` + `settings.txt`.
- Linux AppImage (`.AppImage` + `.zsync`), Windows portable `.zip`, and macOS `.app` release workflows.
