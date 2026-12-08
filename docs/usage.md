# Usage and Reference

## External tools

GIF Studio calls `ffmpeg`, `ffprobe`, and optionally `yt-dlp` (for URL fetching).

- **Linux**: install `ffmpeg` and `yt-dlp` from your distro package manager (for example `xbps-install -S ffmpeg yt-dlp` or `apt install ffmpeg yt-dlp`).
- **Windows**: `winget install Gyan.FFmpeg yt-dlp.yt-dlp`. GIF Studio checks `PATH`, WinGet links, Scoop, and Chocolatey folders automatically.
- **macOS**: `brew install ffmpeg yt-dlp`. GIF Studio checks `PATH`, `/opt/homebrew/bin`, and `/usr/local/bin`.

## Workflow

1. Open a local video (`Open Video` or `Ctrl+O`) or paste a URL and click `Fetch`. YouTube watch links with `&list=` or `&start_radio=` are normalised to the single video automatically so downloads never crawl playlists.
2. Scrub the timeline or click frames in the 7-frame filmstrip. Press `I` and `O` to set `In` and `Out`.
3. Optional: click `Cut Start` and `Cut End` to strip unwanted frames inside a clip (such as transition cards or title flashes).
4. Optional: press `0` (or enable `Rotate start`) to pick which kept frame becomes Frame 0. Static Discord avatars show Frame 0 when not hovered, while the animation wraps seamlessly through consecutive source frames.
5. Choose a seamless loop mode (`Straight cut`, `Ping-pong`, `Crossfade dissolve`, or `Black pad + fade-in`) and press `Space` (`Play Loop`) or click `Seam` to verify the loop boundary live.
6. Set rotation (`0`/`90`/`180`/`270` deg), flips, and framing (`Full frame`, `Crop 1:1`, `Crop 17:6`, `Crop 5:2`, `Stretch`, or `Pad`). In crop modes, drag directly on the preview canvas to reposition the crop box.
7. Click `Add / Save` to queue multiple clips from the same source, switch to the `Export` tab, pick presets and resolutions/FPS, and click `Export All`.

## Format presets

| Preset                   | Output folder             | Notes                                                          |
|--------------------------|---------------------------|----------------------------------------------------------------|
| `full-frame`             | `<clip>/`                 | Native aspect ratio at every width × FPS combination, no cap   |
| `discord-pfp`            | `discord-pfp/`            | `1:1` square (`256`, `384`, `512` px), auto-fitted `< 9.8 MiB` |
| `discord-banner`         | `discord-banner/`         | `17:6` crop (`680×240`, `816×288`, `1088×384`), `< 9.8 MiB`    |
| `discord-banner-stretch` | `discord-banner-stretch/` | Full frame stretched to `17:6`, `< 9.8 MiB`                    |
| `discord-banner-fit`     | `discord-banner-fit/`     | Full frame padded onto `17:6`, `< 9.8 MiB`                     |
| `discord-banner-5x2`     | `discord-banner-5x2/`     | `5:2` crop (`600×240`, `750×300`, `900×360`), `< 9.8 MiB`      |
| `discord-emoji`          | `discord-emoji/`          | `128×128` square, auto-fitted `< 256 KiB`                      |
| `discord-sticker`        | `discord-sticker/`        | `320×320` square, auto-fitted `< 512 KiB`                      |
| `steam-artwork`          | `steam-artwork/`          | `506` px main and `630` px featured, `< 5.0 MiB`               |
| `webp`                   | `webp/`                   | 24-bit animated WebP for Discord chat                          |
| `gif-hq`                 | `gif-hq/`                 | Uncapped native-FPS per-frame 256-colour master GIF            |
| `mp4`                    | `mp4/`                    | Clean H.264 loop master (`crf 16`, no audio)                   |

## Building an AppImage locally

Install `pyinstaller`, `zsync`, and `curl`, then run:

```sh
bash packaging/build-appimage.sh
```

The built `GIF-Studio-x86_64.AppImage` and `.zsync` file are written to `dist/`.
