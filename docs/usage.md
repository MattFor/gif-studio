# Usage and Reference

## External tools

GIF Studio calls `ffmpeg` and `ffprobe` (version 5.1 or newer), and `yt-dlp` to fetch links. When one is missing, it shows the install command for the OS.

- **Linux**: install `ffmpeg` and `yt-dlp` from the package manager (for example `sudo apt install ffmpeg yt-dlp` or `sudo xbps-install -S ffmpeg yt-dlp`).
  - Fedora's stock `ffmpeg-free` has no H.264 encoder. GIF and WebP export work, but the `mp4` preset needs the full `ffmpeg` package from RPM Fusion.
- **Windows**: `winget install Gyan.FFmpeg yt-dlp.yt-dlp`. GIF Studio also looks in the WinGet links folder, Scoop, Chocolatey and `C:\ffmpeg\bin`, so `PATH` does not have to change.
- **macOS**: `brew install ffmpeg yt-dlp`. GIF Studio also looks in `/opt/homebrew/bin` and `/usr/local/bin`, which apps started from Finder do not have on `PATH`.

## Workflow

1. Open a video (`Open Video`, or pass it on the command line). For a link, paste it into the `Link` field and press `Fetch`, or copy it and press `Ctrl+V` (`Cmd+V`) in the window. YouTube links with `&list=` or `&start_radio=` are cut down to the one video, so a download never crawls a playlist.
2. If the video opens on black frames, GIF Studio jumps to the first visible frame and starts the first clip there.
3. Scrub the timeline, or click or scroll the filmstrip. Press `I` and `O` to set `In` and `Out`, or drag the range edges on the timeline. `Out` stops at `In`, and `In` stops at `Out`.
4. Optional: press `Cut Start` and `Cut End` to drop frames inside the clip, such as a title card.
5. Optional: press `0` (or tick `Rotate start`) to choose the clip's first frame. A static Discord avatar shows that frame when nobody hovers over it. The loop still plays every frame in order.
6. Choose a loop mode (`Straight cut`, `Ping-pong`, `Crossfade dissolve` or `Black pad + fade-in`). Press `Space` (`Play Loop`) to watch the loop, or `Seam` to watch only the join. While it plays, an amber line on the timeline marks the source frame on screen, so it runs back in `Ping-pong` and skips cutouts.
7. Set rotation, flips and framing (`Full frame`, `Crop 1:1`, `Crop 17:6`, `Crop 5:2`, `Stretch` or `Pad`). In a crop mode, drag the crop box on the preview and use the mouse wheel to zoom it.
8. Press `Add / Save` and `New` to queue more clips from the same video. Then open the `Export` tab, pick presets, widths and frame rates, and press `Export All` (`Ctrl+E`). Press `View` to watch the results in the viewer.

## Keyboard and mouse

| Input                     | Action                                           |
|---------------------------|--------------------------------------------------|
| `Space`                   | Play or stop the loop preview                    |
| `Left` / `Right`          | Step one frame (`Shift`: ten frames)             |
| `Home` / `End`            | First or last frame of the video                 |
| `[` / `]`                 | Jump to `In` / `Out`                             |
| `I` / `O`                 | Set `In` / `Out` at the playhead                 |
| `0`                       | Set Frame 0 at the playhead                      |
| `Esc`                     | Stop the preview, or leave a text field          |
| `Ctrl+O`                  | Open a video                                     |
| `Ctrl+L`                  | Go to the link field                             |
| `Ctrl+V`                  | Open a copied link or file path                  |
| `Ctrl+Shift+O`            | Open a project                                   |
| `Ctrl+S` / `Ctrl+Shift+S` | Save the project / save it under a new name      |
| `Ctrl+E`                  | Export all queued clips                          |
| `F1`                      | Show the shortcuts                               |
| Wheel on the timeline     | Step frames (`Shift`: ten frames)                |
| Wheel on the filmstrip    | Step frames (`Shift`: ten frames)                |
| Wheel on the preview      | Step frames, or zoom the crop box in a crop mode |
| Drag a range edge         | Move `In` or `Out`                               |

On macOS, use `Cmd` in place of `Ctrl`.

## Viewer

GIF Studio is also a quick viewer for GIF, animated WebP and APNG files, and for PNG, JPEG and BMP. `gif-studio loop.gif` opens the viewer, not the workbench. On Linux and Windows, so does a GIF opened from the file manager when GIF Studio is its default app. The viewer has no menus or panels. It shows the image at its real size, or smaller when it does not fit the screen. On a scaled (HiDPI) desktop, it shows the image as large as a browser does. Each frame plays for its own delay, and a delay of 0 or 10 ms plays as 100 ms, as in a browser. The info bar shows for a moment when the image opens or the mouse moves.

- Several files, or a folder, open together: `gif-studio *.gif` or `gif-studio gifs/`.
- `E` opens the file in the workbench to cut a new loop from it. `gif-studio --edit loop.gif` starts there directly, and `--view` forces the viewer.
- In the workbench, `View` on the Export tab (or `File > View Exported Files`) opens the viewer on everything in the output folder. `File > View GIF...` opens any file.
- The viewer keeps the decoded frames of a loop that fits in memory (128 MiB), so a playing loop costs almost no CPU. A larger one decodes as it plays.

| Input                    | Action                             |
|--------------------------|------------------------------------|
| `Space`                  | Play or pause                      |
| `,` / `.`                | Previous / next frame              |
| `Left` / `Right`         | Previous / next file in the folder |
| `Home` / `End`           | First / last file                  |
| Wheel, `+` / `-`         | Zoom about the cursor              |
| `0` / `1`                | Fit to the window / actual size    |
| Drag                     | Move a zoomed image                |
| `[` / `]`, `\`           | Slower / faster, normal speed      |
| `F`, `F11`, double-click | Full screen                        |
| `B`                      | Background: dark, checkered, light |
| `I`                      | Keep the info bar shown            |
| `E`                      | Edit in GIF Studio                 |
| `Ctrl+O`                 | Open a file                        |
| Right-click              | Menu with all of the above         |
| `Esc`, `Q`               | Leave full screen, or close        |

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

## Projects and settings

- A project (`.gifstudio.json`) stores the video path or link, every queued clip and the export settings. If the video has moved, GIF Studio looks for it next to the project file. If it is still missing, it fetches the saved link again, or keeps the clips until `Open Video` picks the video.
- When the window closes with unsaved project changes, GIF Studio asks whether to save them.
- GIF Studio remembers the window size, the last folders and the export choices in `settings.json`:
  - Linux: `~/.config/gif-studio/`
  - Windows: `%APPDATA%\gif-studio\`
  - macOS: `~/Library/Application Support/gif-studio/`
- Exports go to `gifs/<video name>/` in the Pictures folder, or in the folder chosen on the Export tab. Downloads are kept in the cache folder (`~/.cache/gif-studio/sources` on Linux), so a second fetch of the same link is instant.

## Troubleshooting

- **The window is too small or too large on a high-DPI screen.** Windows and macOS scale it automatically. On Linux, set the scale by hand, for example `GIF_STUDIO_SCALE=1.5 gif-studio`.
- **MP4 or WebP export fails with "needs an ffmpeg build with ...".** The installed `ffmpeg` lacks `libx264` or `libwebp`. Install a full build (see External tools); GIF export works without them.
- **macOS says the app cannot be opened.** The app is not signed by Apple. Open System Settings > Privacy & Security and choose `Open Anyway`, or run `xattr -dr com.apple.quarantine "GIF Studio.app"` once.
- **Windows SmartScreen blocks `gif-studio.exe`.** Choose `More info`, then `Run anyway`.
- **Something else fails.** Start GIF Studio from a terminal (on Windows, `gif-studio-cli.exe`) and include what it prints in a [bug report](https://github.com/MattFor/gif-studio/issues/new?template=bug_report.yml).

## Building an AppImage locally

Install `pyinstaller`, `zsync`, and `curl`, then run:

```sh
bash packaging/build-appimage.sh
```

The built `GIF-Studio-x86_64.AppImage` and `.zsync` file are written to `dist/`.
