# GIF Studio

[![CI](https://github.com/MattFor/gif-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/MattFor/gif-studio/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/MattFor/gif-studio)](https://github.com/MattFor/gif-studio/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![|](https://img.shields.io/badge/-6e7681?style=flat)
[![Discord](https://img.shields.io/badge/Discord-5865F2?logo=discord&logoColor=white)](https://discord.gg/T2yNra8A9x)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/mattfor)

Cross-platform desktop workbench for making seamless looping GIFs, Discord profile assets, Steam artwork, and animated WebP from local videos or URLs. It is also a fast, bare GIF viewer.

![The workbench plays a loop of 1.8 seconds: a pale character behind red barrier tape, with the square crop and the avatar circle, the filmstrip, the loop range on the timeline and three queued clips](docs/images/showcase.webp)

The work in a good loop is the seam. GIF Studio cuts to the exact frame, plays the join again and again, and exports each
size that Discord or Steam wants. Three loops from the clip above, as it exported them:

<p>
  <img src="docs/images/loop-01.webp" width="32%" alt="First exported loop: the character shouts behind red tape">
  <img src="docs/images/loop-02.webp" width="32%" alt="Second exported loop, played forwards and backwards">
  <img src="docs/images/loop-03.webp" width="32%" alt="Third exported loop, with a crossfade over the seam">
</p>

## Features

- Open a local video or paste a link (fetched with `yt-dlp`), then scrub frame by frame with a live filmstrip. Black intros are skipped.
- Mark In and Out by key or by dragging the range edges, cut unwanted frames out of the middle, and pick which frame Discord shows on a static avatar.
- Make the loop seamless with a straight cut, ping-pong, crossfade or fade from black, and watch the seam play before the export.
- Crop, pad or stretch to square and banner shapes, rotate and flip, and drag the crop box on the preview.
- Export whole sets in one go: Discord avatars, banners, emoji and stickers, Steam artwork, WebP, HQ GIF and MP4. GIF Studio shrinks files with a platform size limit until they fit.
- Save clips as a project and re-export it later from the command line.
- Open a GIF, WebP or APNG and it plays at once, at its real speed, in a window with no menus. Arrow keys go through the folder, and `E` sends the file to the workbench.

## Requirements

- `ffmpeg` and `ffprobe`, plus `yt-dlp` for links. When one is missing, GIF Studio shows the install command.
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

The pictures show loops from [【カロガド(病)】未完成婚姻論【UTAUカバー】 - 勇者ロクノセ](https://www.youtube.com/watch?v=nsc6sx-NXMU). The video belongs to its makers and is not part of the MIT licence.
