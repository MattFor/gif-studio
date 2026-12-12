"""Export presets: output sizes, frame rates and platform size caps."""

from __future__ import annotations

from dataclasses import dataclass

from gif_studio.models import (
	DitherMode,
	ExportJob,
	FramingMode,
	PaletteMode,
	ProjectConfig,
	VideoInfo,
	slugify,
)

DISCORD_NITRO_CAP = int(9.8 * 1024 * 1024)
DISCORD_EMOJI_CAP = 256 * 1024
DISCORD_STICKER_CAP = 512 * 1024
STEAM_ARTWORK_CAP = 5 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PresetMeta:
	"""Metadata displayed in the GUI export checklist."""

	preset_id: str
	label: str
	folder: str
	summary: str


PRESETS: tuple[PresetMeta, ...] = (
	PresetMeta("full-frame", "Full-frame matrix", "<clip>/", "Native aspect at selected widths x FPS (no cap)"),
	PresetMeta("discord-pfp", "Discord PFP", "discord-pfp/", "1:1 square (512, 384, 256 px), auto-fit < 9.8 MiB"),
	PresetMeta(
		"discord-banner", "Discord banner (17:6 crop)", "discord-banner/", "1088x384, 816x288, 680x240, < 9.8 MiB"
	),
	PresetMeta(
		"discord-banner-stretch",
		"Discord banner (17:6 stretch)",
		"discord-banner-stretch/",
		"Full frame stretched to 17:6, < 9.8 MiB",
	),
	PresetMeta(
		"discord-banner-fit",
		"Discord banner (17:6 pad)",
		"discord-banner-fit/",
		"Full frame padded onto 17:6 canvas, < 9.8 MiB",
	),
	PresetMeta(
		"discord-banner-5x2", "Discord banner (5:2 crop)", "discord-banner-5x2/", "900x360, 750x300, 600x240, < 9.8 MiB"
	),
	PresetMeta("discord-emoji", "Discord emoji", "discord-emoji/", "128x128 square, auto-fit < 256 KiB"),
	PresetMeta("discord-sticker", "Discord sticker", "discord-sticker/", "320x320 square, auto-fit < 512 KiB"),
	PresetMeta("steam-artwork", "Steam artwork", "steam-artwork/", "506 px main + 630 px featured, < 5 MiB"),
	PresetMeta("webp", "Animated WebP", "webp/", "24-bit animated WebP for Discord chat"),
	PresetMeta("gif-hq", "HQ master GIF", "gif-hq/", "Uncapped native-FPS per-frame 256-colour GIF"),
	PresetMeta("mp4", "Clean MP4", "mp4/", "H.264 loop master (crf 16, no audio)"),
)

PRESET_BY_ID: dict[str, PresetMeta] = {p.preset_id: p for p in PRESETS}


def even_int(value: float) -> int:
	"""Round a pixel dimension to the nearest positive even integer (>= 2)."""
	return max(2, round(value / 2.0) * 2)


def rotated_dimensions(width: int, height: int, rotation: int) -> tuple[int, int]:
	"""Return effective frame dimensions after a multiple-of-90 rotation."""
	if rotation % 180 == 90:
		return height, width
	return width, height


def target_aspect_for_framing(framing: FramingMode, src_w: int, src_h: int) -> float:
	"""Return width/height aspect ratio produced by a framing mode."""
	match framing:
		case FramingMode.FULL:
			return src_w / src_h
		case FramingMode.CROP_1X1 | FramingMode.PAD_1X1:
			return 1.0
		case FramingMode.CROP_17X6 | FramingMode.STRETCH_17X6 | FramingMode.PAD_17X6:
			return 17.0 / 6.0
		case FramingMode.CROP_5X2:
			return 5.0 / 2.0


def compute_crop_rect(
	src_w: int,
	src_h: int,
	framing: FramingMode,
	crop_x: float = 0.5,
	crop_y: float = 0.5,
	crop_zoom: float = 1.0,
) -> tuple[int, int, int, int]:
	"""Compute exact pixel crop box (x, y, w, h) shared by preview and ffmpeg."""
	zoom = max(1.0, min(4.0, crop_zoom))
	if framing in (FramingMode.FULL, FramingMode.STRETCH_17X6, FramingMode.PAD_1X1, FramingMode.PAD_17X6):
		return 0, 0, src_w, src_h

	aspect = target_aspect_for_framing(framing, src_w, src_h)
	src_aspect = src_w / src_h
	if src_aspect >= aspect:
		base_h = float(src_h)
		base_w = base_h * aspect
	else:
		base_w = float(src_w)
		base_h = base_w / aspect

	crop_w = min(src_w, even_int(base_w / zoom))
	crop_h = min(src_h, even_int(base_h / zoom))
	max_x = max(0, src_w - crop_w)
	max_y = max(0, src_h - crop_h)
	cx = max(0.0, min(1.0, crop_x))
	cy = max(0.0, min(1.0, crop_y))
	x = round(cx * max_x)
	y = round(cy * max_y)
	return x, y, crop_w, crop_h


def dimensions_for_width(width: int, framing: FramingMode, src_w: int, src_h: int) -> tuple[int, int]:
	"""Compute output (width, height) from target width and framing aspect."""
	w = even_int(width)
	aspect = target_aspect_for_framing(framing, src_w, src_h)
	h = even_int(w / aspect)
	return w, h


def _clean_fps_list(fps_values: list[int], native_fps: float) -> list[int]:
	cap = max(1, round(native_fps))
	cleaned = sorted({max(1, min(cap, int(f))) for f in fps_values if int(f) > 0})
	return cleaned or [min(24, cap)]


def _clean_widths(widths: list[int], max_w: int) -> list[int]:
	cleaned = sorted({max(64, min(max_w, even_int(w))) for w in widths if int(w) > 0})
	return cleaned or [min(512, even_int(max_w))]


def unique_clip_slugs(names: list[str]) -> list[str]:
	"""Slugify clip names, suffixing repeats (-2, -3, ...) so outputs never overwrite each other."""
	seen: set[str] = set()
	out: list[str] = []
	for name in names:
		base = slugify(name, "clip")
		slug, n = base, 2
		while slug in seen:
			slug, n = f"{base}-{n}", n + 1
		seen.add(slug)
		out.append(slug)
	return out


def plan_export_jobs(video: VideoInfo, config: ProjectConfig) -> list[ExportJob]:
	"""Expand enabled presets and clips into concrete ExportJob items."""
	jobs: list[ExportJob] = []
	fps_list = _clean_fps_list(config.matrix_fps, video.fps)
	top_fps = fps_list[-1]
	mid_fps = fps_list[len(fps_list) // 2]
	low_fps = fps_list[0]
	pal = config.palette_mode
	dith = config.dither

	for clip, slug in zip(config.clips, unique_clip_slugs([c.name for c in config.clips]), strict=True):
		eff_w, eff_h = rotated_dimensions(video.width, video.height, clip.rotation)
		widths = _clean_widths(config.matrix_widths, eff_w)

		for preset_id in config.enabled_presets:
			if preset_id == "full-frame":
				for w in widths:
					ow, oh = dimensions_for_width(w, clip.framing, eff_w, eff_h)
					for fps in fps_list:
						jobs.append(
							ExportJob(
								clip=clip,
								preset_id=preset_id,
								subfolder=slug,
								filename=f"{slug}-{ow}x{oh}-{fps}fps.gif",
								width=ow,
								height=oh,
								fps=fps,
								framing=clip.framing,
								palette_mode=pal,
								dither=dith,
							)
						)

			elif preset_id == "discord-pfp":
				for w in (256, 384, 512):
					if w > max(eff_w, eff_h):
						continue
					for fps in sorted({low_fps, mid_fps, top_fps}):
						jobs.append(
							ExportJob(
								clip=clip,
								preset_id=preset_id,
								subfolder="discord-pfp",
								filename=f"{slug}-pfp-{w}px-{fps}fps.gif",
								width=w,
								height=w,
								fps=fps,
								framing=FramingMode.CROP_1X1,
								palette_mode=pal,
								dither=dith,
								max_bytes=DISCORD_NITRO_CAP,
							)
						)

			elif preset_id in ("discord-banner", "discord-banner-stretch", "discord-banner-fit"):
				framing_map = {
					"discord-banner": FramingMode.CROP_17X6,
					"discord-banner-stretch": FramingMode.STRETCH_17X6,
					"discord-banner-fit": FramingMode.PAD_17X6,
				}
				tag_map = {
					"discord-banner": "banner",
					"discord-banner-stretch": "banner-stretch",
					"discord-banner-fit": "banner-fit",
				}
				for ow, oh in ((680, 240), (816, 288), (1088, 384)):
					for fps in sorted({low_fps, top_fps}):
						jobs.append(
							ExportJob(
								clip=clip,
								preset_id=preset_id,
								subfolder=preset_id,
								filename=f"{slug}-{tag_map[preset_id]}-{ow}x{oh}-{fps}fps.gif",
								width=ow,
								height=oh,
								fps=fps,
								framing=framing_map[preset_id],
								palette_mode=pal,
								dither=dith,
								max_bytes=DISCORD_NITRO_CAP,
							)
						)

			elif preset_id == "discord-banner-5x2":
				for ow, oh in ((600, 240), (750, 300), (900, 360)):
					for fps in sorted({low_fps, top_fps}):
						jobs.append(
							ExportJob(
								clip=clip,
								preset_id=preset_id,
								subfolder="discord-banner-5x2",
								filename=f"{slug}-banner-5x2-{ow}x{oh}-{fps}fps.gif",
								width=ow,
								height=oh,
								fps=fps,
								framing=FramingMode.CROP_5X2,
								palette_mode=pal,
								dither=dith,
								max_bytes=DISCORD_NITRO_CAP,
							)
						)

			elif preset_id == "discord-emoji":
				for fps in sorted({min(10, low_fps), min(12, mid_fps)}):
					jobs.append(
						ExportJob(
							clip=clip,
							preset_id=preset_id,
							subfolder="discord-emoji",
							filename=f"{slug}-emoji-128px-{fps}fps.gif",
							width=128,
							height=128,
							fps=fps,
							framing=FramingMode.CROP_1X1,
							palette_mode=PaletteMode.DIFF,
							dither=DitherMode.BAYER4,
							max_colors=128,
							max_bytes=DISCORD_EMOJI_CAP,
						)
					)

			elif preset_id == "discord-sticker":
				for fps in sorted({min(10, low_fps), min(12, mid_fps)}):
					jobs.append(
						ExportJob(
							clip=clip,
							preset_id=preset_id,
							subfolder="discord-sticker",
							filename=f"{slug}-sticker-320px-{fps}fps.gif",
							width=320,
							height=320,
							fps=fps,
							framing=FramingMode.CROP_1X1,
							palette_mode=PaletteMode.DIFF,
							dither=DitherMode.BAYER4,
							max_colors=128,
							max_bytes=DISCORD_STICKER_CAP,
						)
					)

			elif preset_id == "steam-artwork":
				for label, target_w in (("main", 506), ("featured", 630)):
					ow, oh = dimensions_for_width(target_w, clip.framing, eff_w, eff_h)
					jobs.append(
						ExportJob(
							clip=clip,
							preset_id=preset_id,
							subfolder="steam-artwork",
							filename=f"{slug}-steam-{label}-{ow}x{oh}-{top_fps}fps.gif",
							width=ow,
							height=oh,
							fps=top_fps,
							framing=clip.framing,
							palette_mode=pal,
							dither=dith,
							max_bytes=STEAM_ARTWORK_CAP,
						)
					)

			elif preset_id == "webp":
				target_w = min(eff_w, max(widths[-1], 720), 960)
				ow, oh = dimensions_for_width(target_w, clip.framing, eff_w, eff_h)
				jobs.append(
					ExportJob(
						clip=clip,
						preset_id=preset_id,
						subfolder="webp",
						filename=f"{slug}-{ow}x{oh}-{top_fps}fps.webp",
						width=ow,
						height=oh,
						fps=top_fps,
						container="webp",
						framing=clip.framing,
					)
				)

			elif preset_id == "gif-hq":
				target_w = min(eff_w, 960)
				ow, oh = dimensions_for_width(target_w, clip.framing, eff_w, eff_h)
				jobs.append(
					ExportJob(
						clip=clip,
						preset_id=preset_id,
						subfolder="gif-hq",
						filename=f"{slug}-{ow}x{oh}-{top_fps}fps.gif",
						width=ow,
						height=oh,
						fps=top_fps,
						framing=clip.framing,
						palette_mode=PaletteMode.SINGLE,
						dither=DitherMode.FLOYD_STEINBERG,
					)
				)

			elif preset_id == "mp4":
				ow, oh = dimensions_for_width(eff_w, clip.framing, eff_w, eff_h)
				jobs.append(
					ExportJob(
						clip=clip,
						preset_id=preset_id,
						subfolder="mp4",
						filename=f"{slug}-{ow}x{oh}-{round(video.fps)}fps.mp4",
						width=ow,
						height=oh,
						fps=max(1, round(video.fps)),
						container="mp4",
						framing=clip.framing,
					)
				)

	return jobs
