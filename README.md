# GIF Studio

[![CI](https://github.com/MattFor/gif-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/MattFor/gif-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Cross-platform desktop workbench for making seamless looping GIFs, Discord profile assets, Steam artwork, and animated WebP from local videos or URLs.

![GIF Studio](docs/screenshot.png)

## Features

- Cut local videos or fetched URLs (`yt-dlp` with `--no-playlist` and live progress) into multi-resolution, multi-FPS full-frame GIFs.
- Build seamless loops with straight cut, ping-pong, cosine crossfade, black fade-in, mid-clip cutout exclusions, and circular Frame 0 rotation for Discord static avatars.
- Preview rotation (`0`/`90`/`180`/`270` deg), flips, draggable crop guides, and live loop seams in one dark desktop window on Linux, Windows, and macOS.
- Export platform-ready sets (`discord-pfp`, `discord-banner` crop/stretch/pad/5:2, `discord-emoji`, `discord-sticker`, `steam-artwork`, `webp`, `gif-hq`, `mp4`) with automatic size-cap fitting and `settings.txt` logs.
- Save `.gifstudio.json` projects and run headless batch exports from the command line.

## Requirements

- `ffmpeg` and `ffprobe` on `PATH` (optional `yt-dlp` for URL downloads).
- Running from source needs Python 3.12+ with Tkinter and Pillow; pre-built releases bundle Python, Tk, and Pillow.

## Install

Download the Linux AppImage, Windows `.zip`, or macOS `.tar.gz` from [Releases](https://github.com/MattFor/gif-studio/releases/latest), or install from source:

```sh
git clone https://github.com/MattFor/gif-studio.git
cd gif-studio
pip install -e .
```

## Usage

```sh
# Launch the desktop workbench
gif-studio

# Open a local video or fetch a URL directly
gif-studio clip.mp4
gif-studio "https://www.youtube.com/watch?v=nsc6sx-NXMU"

# List built-in presets or export a saved project headlessly
gif-studio --list-presets
gif-studio --project clips.gifstudio.json --export
```

See [docs/usage.md](docs/usage.md) for platform tool setup, shortcuts, preset details, and local AppImage builds.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE). By [MattFor](https://github.com/MattFor).
