# GIF Studio

[![CI](https://github.com/MattFor/gif-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/MattFor/gif-studio/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/MattFor/gif-studio)](https://github.com/MattFor/gif-studio/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Cross-platform desktop workbench for making seamless looping GIFs, Discord profile assets, Steam artwork, and animated WebP from local videos or URLs. It is also a fast, bare GIF viewer.

![The workbench plays a one-second loop of a rabbit with a skipping rope: the square crop, the filmstrip, the loop range on the timeline, the clip settings and three queued clips](docs/images/showcase.gif)

## Features

- Open a local video or paste a link (fetched with `yt-dlp`), then scrub frame by frame with a live filmstrip. Black intros are skipped for you.
- Mark In and Out by key or by dragging the range edges, cut unwanted frames out of the middle, and pick which frame Discord shows on a static avatar.
- Make the loop seamless with a straight cut, ping-pong, crossfade or fade from black, and watch the seam play before you export.
- Crop, pad or stretch to square and banner shapes, rotate and flip, and drag the crop box on the preview.
- Export whole sets in one go: Discord avatars, banners, emoji and stickers, Steam artwork, WebP, HQ GIF and MP4. GIF Studio shrinks files with a platform size limit until they fit.
- Save clips as a project and re-export it later from the command line.
- Open a GIF, WebP or APNG and it plays at once, at its real speed, in a window with no menus. Arrow keys go through the folder, and `E` sends the file to the workbench.

## Requirements

- `ffmpeg` and `ffprobe`, plus `yt-dlp` for links. GIF Studio tells you how to install them if they are missing.
- From source: Python 3.12+ with Tkinter. The release builds bundle Python.

## Install

Download the Linux AppImage, the Windows `.zip` or the macOS app (Apple silicon or Intel) from [Releases](https://github.com/MattFor/gif-studio/releases/latest). Or install from source:

```sh
git clone https://github.com/MattFor/gif-studio.git
pipx install ./gif-studio
```

## Usage

```sh
# Open the workbench
gif-studio

# Open a video, a link or a saved project in the workbench
gif-studio clip.mp4
gif-studio "https://www.youtube.com/watch?v=nsc6sx-NXMU"
gif-studio clips.gifstudio.json

# View GIFs (a folder or several files go through in order); --edit opens one in the workbench
gif-studio loop.gif
gif-studio --edit loop.gif

# List the export presets, or export a saved project without the window
gif-studio --list-presets
gif-studio --project clips.gifstudio.json --export
```

Press F1 in the app or the viewer for the keyboard shortcuts. See [docs/usage.md](docs/usage.md) for the workflow, the viewer, presets, platform setup and troubleshooting.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE). By [MattFor](https://github.com/MattFor).

The recording shows a clip from Big Buck Bunny, © copyright 2008, Blender Foundation / [www.bigbuckbunny.org](https://www.bigbuckbunny.org), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
