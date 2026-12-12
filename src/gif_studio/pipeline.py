"""Lossless master assembly, seamless loop filters, and multi-format export pipeline."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
import functools
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading

from gif_studio.models import (
	ClipSpec,
	CutRange,
	DitherMode,
	ExportJob,
	ExportResult,
	FramingMode,
	LoopMode,
	PaletteMode,
	ProjectConfig,
	VideoInfo,
	format_timestamp,
	human_bytes,
	subprocess_hidden_kwargs,
)
from gif_studio.presets import (
	compute_crop_rect,
	even_int,
	plan_export_jobs,
	rotated_dimensions,
	unique_clip_slugs,
)
from gif_studio.probe import MediaToolError, require_binary


def resolve_kept_segments(start_frame: int, end_frame: int, exclusions: list[CutRange]) -> list[tuple[int, int]]:
	"""Return sorted inclusive kept [start, end] frame ranges after subtracting exclusions."""
	lo = min(start_frame, end_frame)
	hi = max(start_frame, end_frame)
	segments: list[tuple[int, int]] = [(lo, hi)]

	norm_cuts = sorted((c.normalized() for c in exclusions), key=lambda c: (c.start, c.end))
	for cut in norm_cuts:
		next_segs: list[tuple[int, int]] = []
		for seg_lo, seg_hi in segments:
			if cut.end < seg_lo or cut.start > seg_hi:
				next_segs.append((seg_lo, seg_hi))
			else:
				if cut.start > seg_lo:
					next_segs.append((seg_lo, cut.start - 1))
				if cut.end < seg_hi:
					next_segs.append((cut.end + 1, seg_hi))
		segments = next_segs

	return [s for s in segments if s[0] <= s[1]]


def map_source_frame_to_kept_index(segments: list[tuple[int, int]], target_frame: int) -> int:
	"""Map a source frame number to its 0-based index inside the kept segments."""
	offset = 0
	for seg_lo, seg_hi in segments:
		if seg_lo <= target_frame <= seg_hi:
			return offset + (target_frame - seg_lo)
		if target_frame < seg_lo:
			return offset
		offset += seg_hi - seg_lo + 1
	return 0


def loop_source_frames(clip: ClipSpec) -> list[int]:
	"""Source frame each frame of the assembled loop shows, in play order (mirrors build_master_filter_complex).

	Black pad and fade-in frames map to In; crossfade seam frames map to the tail they fade out of.
	"""
	segments = resolve_kept_segments(clip.start_frame, clip.end_frame, clip.exclusions)
	kept = [f for lo, hi in segments for f in range(lo, hi + 1)]
	n = len(kept)
	fade_n = 0
	if clip.loop_mode == LoopMode.PINGPONG and n >= 3:
		seq = kept + kept[-2:0:-1]
	elif clip.loop_mode == LoopMode.CROSSFADE and n >= 6:
		fade_n = max(2, min(clip.crossfade_frames, n // 3))
		seq = kept[fade_n:]
	elif clip.loop_mode == LoopMode.BLACK_FADE and n >= 2:
		seq = kept + [kept[0]] * (max(1, min(clip.black_pad_frames, 24)) + max(1, min(clip.black_fade_frames, 24)))
	else:
		seq = kept
	if clip.start_offset_frame is not None and len(seq) >= 2:
		rot = max(0, map_source_frame_to_kept_index(segments, clip.start_offset_frame) - fade_n) % len(seq)
		seq = seq[rot:] + seq[:rot]
	return seq


def build_transform_filters(clip: ClipSpec) -> list[str]:
	"""Return rotation and flip ffmpeg filters in canonical order."""
	filters: list[str] = []
	rot = clip.rotation % 360
	if rot == 90:
		filters.append("transpose=1")
	elif rot == 180:
		filters.append("hflip,vflip")
	elif rot == 270:
		filters.append("transpose=2")
	if clip.flip_h:
		filters.append("hflip")
	if clip.flip_v:
		filters.append("vflip")
	return filters


def build_framing_filter(
	src_w: int,
	src_h: int,
	clip: ClipSpec,
	framing: FramingMode,
	out_w: int,
	out_h: int,
) -> str:
	"""Build exact crop/pad/stretch + lanczos scale filter string."""
	ow = even_int(out_w)
	oh = even_int(out_h)

	if framing in (FramingMode.CROP_1X1, FramingMode.CROP_17X6, FramingMode.CROP_5X2):
		cx, cy, cw, ch = compute_crop_rect(src_w, src_h, framing, clip.crop_x, clip.crop_y, clip.crop_zoom)
		return f"crop={cw}:{ch}:{cx}:{cy},scale={ow}:{oh}:flags=lanczos,setsar=1"

	if framing in (FramingMode.PAD_1X1, FramingMode.PAD_17X6):
		color = clip.pad_color.lstrip("#")
		if len(color) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in color):
			color = "101418"
		return (
			f"scale={ow}:{oh}:force_original_aspect_ratio=decrease:flags=lanczos,"
			f"pad={ow}:{oh}:(ow-iw)/2:(oh-ih)/2:color=0x{color},setsar=1"
		)

	# FULL or STRETCH_17X6
	return f"scale={ow}:{oh}:flags=lanczos,setsar=1"


def _dither_filter_opts(dither: DitherMode) -> str:
	match dither:
		case DitherMode.FLOYD_STEINBERG:
			return "dither=floyd_steinberg"
		case DitherMode.SIERRA2_4A:
			return "dither=sierra2_4a"
		case DitherMode.BAYER3:
			return "dither=bayer:bayer_scale=3"
		case DitherMode.BAYER4:
			return "dither=bayer:bayer_scale=4"
		case DitherMode.BAYER5:
			return "dither=bayer:bayer_scale=5"
		case DitherMode.NONE:
			return "dither=none"


def encoder_tag(palette: PaletteMode, max_colors: int, dither: DitherMode) -> str:
	short_dith = {
		DitherMode.FLOYD_STEINBERG: "fs",
		DitherMode.SIERRA2_4A: "sierra",
		DitherMode.BAYER3: "bayer3",
		DitherMode.BAYER4: "bayer4",
		DitherMode.BAYER5: "bayer5",
		DitherMode.NONE: "none",
	}[dither]
	return f"{palette}-{max_colors}c-{short_dith}"


@functools.cache
def _encoder_list(ffmpeg: str) -> str:
	proc = subprocess.run(
		[ffmpeg, "-hide_banner", "-encoders"],
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		check=False,
		**subprocess_hidden_kwargs(),
	)
	return proc.stdout


def missing_encoder(ffmpeg: str, encoder: str, purpose: str) -> str | None:
	"""Return a readable error when this ffmpeg build lacks an encoder, else None."""
	if re.search(rf"\s{re.escape(encoder)}\s", _encoder_list(ffmpeg)):
		return None
	return f"{purpose} needs an ffmpeg build with {encoder}; this one ({ffmpeg}) has none. Install a full ffmpeg build."


def probe_output_frames(path: Path) -> tuple[int, float]:
	"""Return exact (frame_count, duration_s) of a rendered media file."""
	ffprobe = require_binary("ffprobe")
	cmd = [
		ffprobe,
		"-v",
		"error",
		"-count_frames",
		"-select_streams",
		"v:0",
		"-show_entries",
		"stream=nb_read_frames,duration",
		"-show_entries",
		"format=duration",
		"-of",
		"json",
		str(path),
	]
	proc = subprocess.run(
		cmd,
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		check=False,
		**subprocess_hidden_kwargs(),
	)
	if proc.returncode != 0 or not proc.stdout.strip():
		return 0, 0.0
	data = json.loads(proc.stdout)
	streams = data.get("streams") or []
	st = streams[0] if streams else {}
	fmt = data.get("format") or {}
	nb_raw = st.get("nb_read_frames")
	frames = int(nb_raw) if nb_raw and str(nb_raw).isdigit() else 0
	dur_raw = st.get("duration") or fmt.get("duration")
	dur = float(dur_raw) if dur_raw and dur_raw != "N/A" else 0.0
	return frames, dur


def _find_prev_keyframe(video: VideoInfo, target_frame: int) -> int:
	"""Find the nearest keyframe index <= target_frame for fast exact decoding."""
	ffprobe = require_binary("ffprobe")
	window_start = max(0.0, (target_frame / video.fps) - 12.0)
	window_end = (target_frame / video.fps) + 0.5
	cmd = [
		ffprobe,
		"-v",
		"error",
		"-select_streams",
		"v:0",
		"-read_intervals",
		f"{window_start:.3f}%{window_end:.3f}",
		"-show_entries",
		"packet=pts_time,flags",
		"-of",
		"csv=p=0",
		str(video.path),
	]
	proc = subprocess.run(
		cmd,
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		check=False,
		**subprocess_hidden_kwargs(),
	)
	if proc.returncode != 0:
		return 0
	best = 0
	for line in proc.stdout.splitlines():
		parts = line.split(",")
		if len(parts) >= 2 and "K" in parts[1] and parts[0] not in ("", "N/A"):
			idx = round(float(parts[0]) * video.fps)
			if best <= idx <= target_frame:
				best = idx
	return best


def build_master_filter_complex(
	segments: list[tuple[int, int]],
	base_frame: int,
	clip: ClipSpec,
	fps_num: int,
	fps_den: int,
) -> tuple[str, int]:
	"""Build the exact ffmpeg filter_complex assembling segments, transforms, loop, and Frame-0 rotation."""
	parts: list[str] = []
	fps_expr = f"{fps_num}/{fps_den}"

	# 1. Trim kept segments relative to base_frame and concat
	total_kept = sum(hi - lo + 1 for lo, hi in segments)
	if len(segments) == 1:
		lo, hi = segments[0]
		parts.append(
			f"[0:v]trim=start_frame={lo - base_frame}:end_frame={hi - base_frame + 1},setpts=PTS-STARTPTS[kept]"
		)
	else:
		split_labels = "".join(f"[s{i}]" for i in range(len(segments)))
		parts.append(f"[0:v]split={len(segments)}{split_labels}")
		cat_in = ""
		for i, (lo, hi) in enumerate(segments):
			parts.append(
				f"[s{i}]trim=start_frame={lo - base_frame}:end_frame={hi - base_frame + 1},setpts=PTS-STARTPTS[k{i}]"
			)
			cat_in += f"[k{i}]"
		parts.append(f"{cat_in}concat=n={len(segments)}:v=1:a=0[kept]")

	# 2. Normalize pixel format and apply rotation / flip transforms
	xforms = ["format=yuv420p", *build_transform_filters(clip)]
	parts.append(f"[kept]{','.join(xforms)}[xf]")

	# 3. Apply seamless loop construction
	mode = clip.loop_mode
	loop_frames = total_kept

	if mode == LoopMode.PINGPONG and total_kept >= 3:
		parts.append("[xf]split=2[fwd][revsrc]")
		parts.append(f"[revsrc]trim=start_frame=1:end_frame={total_kept - 1},reverse,setpts=PTS-STARTPTS[rev]")
		parts.append("[fwd][rev]concat=n=2:v=1:a=0[looped]")
		loop_frames = total_kept + (total_kept - 2)

	elif mode == LoopMode.CROSSFADE and total_kept >= 6:
		fade_n = max(2, min(clip.crossfade_frames, total_kept // 3))
		body_end = total_kept - fade_n
		parts.append("[xf]split=3[head][body][tail]")
		parts.append(f"[head]trim=start_frame=0:end_frame={fade_n},setpts=N/({fps_expr}*TB)[h]")
		parts.append(f"[body]trim=start_frame={fade_n}:end_frame={body_end},setpts=N/({fps_expr}*TB)[b]")
		parts.append(f"[tail]trim=start_frame={body_end}:end_frame={total_kept},setpts=N/({fps_expr}*TB)[t]")
		# Smooth cosine blend from tail [t] into head [h]
		expr = f"A*(0.5+0.5*cos(PI*(N+1)/{fade_n + 1}))+B*(0.5-0.5*cos(PI*(N+1)/{fade_n + 1}))"
		parts.append(f"[t][h]blend=all_expr='{expr}'[seam]")
		if body_end > fade_n:
			parts.append("[b][seam]concat=n=2:v=1:a=0[looped]")
			loop_frames = total_kept - fade_n
		else:
			parts.append("[seam]null[looped]")
			loop_frames = fade_n

	elif mode == LoopMode.BLACK_FADE and total_kept >= 2:
		pad_n = max(1, min(clip.black_pad_frames, 24))
		fade_n = max(1, min(clip.black_fade_frames, 24))
		parts.append("[xf]split=2[main][f0src]")
		parts.append(
			f"[f0src]trim=start_frame=0:end_frame=1,loop={fade_n - 1}:size=1:start=0,setpts=N/({fps_expr}*TB)[f0n]"
		)
		# Build pure black matching frame size/format by scaling RGB/YUV to 0 via lutrgb/lutyuv
		parts.append(
			f"[f0n]split=2[f0b][blksrc];"
			f"[blksrc]trim=start_frame=0:end_frame=1,lutyuv=y=16:u=128:v=128,loop={pad_n + fade_n - 1}:size=1:start=0,setpts=N/({fps_expr}*TB),split=2[bpad0][bfade0];"
			f"[bpad0]trim=start_frame=0:end_frame={pad_n},setpts=N/({fps_expr}*TB)[bpad];"
			f"[bfade0]trim=start_frame=0:end_frame={fade_n},setpts=N/({fps_expr}*TB)[bfade];"
			f"[bfade][f0b]blend=all_expr='A*(1-(N+1)/{fade_n + 1})+B*((N+1)/{fade_n + 1})'[glow];"
			f"[main][bpad][glow]concat=n=3:v=1:a=0[looped]"
		)
		loop_frames = total_kept + pad_n + fade_n

	else:
		parts.append("[xf]null[looped]")

	# 4. Circular Frame-0 rotation (so Discord static avatars display the chosen frame!)
	rotate_idx = 0
	if clip.start_offset_frame is not None and loop_frames >= 2:
		mapped = map_source_frame_to_kept_index(segments, clip.start_offset_frame)
		if mode == LoopMode.CROSSFADE and total_kept >= 6:
			fade_n = max(2, min(clip.crossfade_frames, total_kept // 3))
			mapped = max(0, mapped - fade_n)
		rotate_idx = mapped % loop_frames

	if rotate_idx > 0:
		parts.append("[looped]split=2[r1][r2]")
		parts.append(f"[r1]trim=start_frame={rotate_idx}:end_frame={loop_frames},setpts=PTS-STARTPTS[p1]")
		parts.append(f"[r2]trim=start_frame=0:end_frame={rotate_idx},setpts=PTS-STARTPTS[p2]")
		parts.append("[p1][p2]concat=n=2:v=1:a=0[rot]")
	else:
		parts.append("[looped]null[rot]")

	parts.append(f"[rot]settb={fps_den}/{fps_num},setpts=N[out]")
	return ";".join(parts), loop_frames


def build_master(
	video: VideoInfo,
	clip: ClipSpec,
	out_mkv: Path,
	max_dim: int | None = None,
) -> tuple[int, float]:
	"""Assemble a lossless frame-exact master clip into out_mkv."""
	ffmpeg = require_binary("ffmpeg")
	segments = resolve_kept_segments(clip.start_frame, clip.end_frame, clip.exclusions)
	if not segments:
		raise MediaToolError(f"Clip '{clip.name}' has zero kept frames after exclusions")

	first_frame = segments[0][0]
	base_frame = _find_prev_keyframe(video, first_frame)
	fc, expected_frames = build_master_filter_complex(segments, base_frame, clip, video.fps_num, video.fps_den)
	if max_dim is not None:
		fc = fc.replace("[out]", "[pre]") + (
			f";[pre]scale='min({max_dim},iw)':'min({max_dim},ih)':force_original_aspect_ratio=decrease:flags=lanczos[out]"
		)

	out_mkv.parent.mkdir(parents=True, exist_ok=True)
	cmd = [
		ffmpeg,
		"-v",
		"error",
		"-y",
		"-ss",
		f"{base_frame / video.fps:.6f}",
		"-i",
		str(video.path),
		"-filter_complex",
		fc,
		"-map",
		"[out]",
		"-fps_mode",
		"passthrough",
		# FFV1 is lossless and built into every ffmpeg (distro builds such as Fedora's lack libx264)
		"-c:v",
		"ffv1",
		"-level",
		"3",
		"-pix_fmt",
		"yuv420p",
		str(out_mkv),
	]
	proc = subprocess.run(
		cmd,
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		check=False,
		**subprocess_hidden_kwargs(),
	)
	if proc.returncode != 0:
		raise MediaToolError(f"Master build failed for '{clip.name}': {proc.stderr.strip()}")
	frames, dur = probe_output_frames(out_mkv)
	return (frames or expected_frames), (dur or expected_frames / video.fps)


def render_loop_preview_frames(
	video: VideoInfo,
	clip: ClipSpec,
	max_dim: int = 440,
	preview_fps: int = 16,
	max_frames: int = 360,
) -> list[bytes]:
	"""Render the assembled seamless loop into PNG frame bytes for live GUI playback."""
	ffmpeg = require_binary("ffmpeg")
	tmp_dir = Path(tempfile.mkdtemp(prefix="gif-studio-prev-"))
	try:
		master = tmp_dir / "master.mkv"
		build_master(video, clip, master, max_dim=max_dim)
		eff_w, eff_h = rotated_dimensions(video.width, video.height, clip.rotation)
		# Compute preview output size preserving framing aspect
		if clip.framing in (FramingMode.CROP_17X6, FramingMode.STRETCH_17X6, FramingMode.PAD_17X6):
			out_w, out_h = even_int(max_dim), even_int(max_dim * 6 / 17)
		elif clip.framing == FramingMode.CROP_5X2:
			out_w, out_h = even_int(max_dim), even_int(max_dim * 2 / 5)
		elif clip.framing in (FramingMode.CROP_1X1, FramingMode.PAD_1X1):
			out_w, out_h = even_int(max_dim), even_int(max_dim)
		else:
			scale_f = min(max_dim / eff_w, max_dim / eff_h, 1.0)
			out_w, out_h = even_int(eff_w * scale_f), even_int(eff_h * scale_f)

		# Master is already scaled to max_dim; probe its actual size for accurate crop math
		m_info_w, m_info_h = eff_w, eff_h
		from gif_studio.probe import probe_video

		m_probe = probe_video(master)
		m_info_w, m_info_h = m_probe.width, m_probe.height
		spatial = build_framing_filter(m_info_w, m_info_h, clip, clip.framing, out_w, out_h)

		frames_dir = tmp_dir / "frames"
		frames_dir.mkdir()
		cmd = [
			ffmpeg,
			"-v",
			"error",
			"-y",
			"-i",
			str(master),
			"-vf",
			f"fps={preview_fps},{spatial}",
			"-frames:v",
			str(max_frames),
			str(frames_dir / "%04d.png"),
		]
		proc = subprocess.run(
			cmd,
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			check=False,
			**subprocess_hidden_kwargs(),
		)
		if proc.returncode != 0:
			raise MediaToolError(f"Preview render failed: {proc.stderr.strip()}")
		return [p.read_bytes() for p in sorted(frames_dir.glob("*.png"))]
	finally:
		shutil.rmtree(tmp_dir, ignore_errors=True)


def _encode_gif_attempt(
	ffmpeg: str,
	master_mkv: Path,
	spatial_vf: str,
	fps: int,
	palette: PaletteMode,
	max_colors: int,
	dither: DitherMode,
	out_path: Path,
	threads: int = 2,
) -> int:
	# diff_mode=none with stats_mode=single avoids FFmpeg's local-palette gradient ring bug
	if palette == PaletteMode.SINGLE:
		puse = f"{_dither_filter_opts(dither)}:new=1:diff_mode=none"
	else:
		puse = f"{_dither_filter_opts(dither)}:diff_mode=rectangle"

	fc = (
		f"[0:v]fps={fps},{spatial_vf},split[s0][s1];"
		f"[s0]palettegen=max_colors={max_colors}:stats_mode={palette}[p];"
		f"[s1][p]paletteuse={puse}"
	)
	cmd = [
		ffmpeg,
		"-v",
		"error",
		"-y",
		"-threads",
		str(threads),
		"-i",
		str(master_mkv),
		"-filter_complex",
		fc,
		"-loop",
		"0",
		str(out_path),
	]
	proc = subprocess.run(
		cmd,
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		check=False,
		**subprocess_hidden_kwargs(),
	)
	if proc.returncode != 0:
		raise MediaToolError(f"GIF encode failed: {proc.stderr.strip()}")
	return out_path.stat().st_size


def encode_export_job(
	master_mkv: Path,
	eff_w: int,
	eff_h: int,
	job: ExportJob,
	out_root: Path,
	cancel_event: threading.Event | None = None,
) -> ExportResult:
	"""Encode a single ExportJob from an assembled lossless master."""
	if cancel_event and cancel_event.is_set():
		return ExportResult(job.rel_path, f"{job.width}x{job.height}", job.fps, 0, 0.0, "-", 0, "CANCELLED")

	ffmpeg = require_binary("ffmpeg")
	out_path = out_root / job.rel_path
	out_path.parent.mkdir(parents=True, exist_ok=True)
	spatial_vf = build_framing_filter(eff_w, eff_h, job.clip, job.framing, job.width, job.height)

	if job.container in ("webp", "mp4"):
		encoder = "libwebp_anim" if job.container == "webp" else "libx264"
		err = missing_encoder(ffmpeg, encoder, f"{job.container.upper()} export")
		if err:
			size_px = f"{job.width}x{job.height}"
			return ExportResult(job.rel_path, size_px, job.fps, 0, 0.0, "-", 0, "ERR", err)

	if job.container == "webp":
		cmd = [
			ffmpeg,
			"-v",
			"error",
			"-y",
			"-threads",
			"2",
			"-i",
			str(master_mkv),
			"-vf",
			f"fps={job.fps},{spatial_vf}",
			"-c:v",
			"libwebp_anim",
			"-q:v",
			"82",
			"-compression_level",
			"4",
			"-loop",
			"0",
			str(out_path),
		]
		proc = subprocess.run(
			cmd,
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			check=False,
			**subprocess_hidden_kwargs(),
		)
		if proc.returncode != 0:
			return ExportResult(
				job.rel_path,
				f"{job.width}x{job.height}",
				job.fps,
				0,
				0.0,
				"webp-q82",
				0,
				"ERR",
				proc.stderr.strip(),
			)
		sz = out_path.stat().st_size
		frames, dur = probe_output_frames(out_path)
		return ExportResult(job.rel_path, f"{job.width}x{job.height}", job.fps, frames, dur, "webp-q82", sz, "OK")

	if job.container == "mp4":
		cmd = [
			ffmpeg,
			"-v",
			"error",
			"-y",
			"-threads",
			"2",
			"-i",
			str(master_mkv),
			"-vf",
			f"fps={job.fps},{spatial_vf}",
			"-c:v",
			"libx264",
			"-crf",
			"16",
			"-preset",
			"medium",
			"-pix_fmt",
			"yuv420p",
			"-movflags",
			"+faststart",
			"-an",
			str(out_path),
		]
		proc = subprocess.run(
			cmd,
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			check=False,
			**subprocess_hidden_kwargs(),
		)
		if proc.returncode != 0:
			return ExportResult(
				job.rel_path,
				f"{job.width}x{job.height}",
				job.fps,
				0,
				0.0,
				"h264-crf16",
				0,
				"ERR",
				proc.stderr.strip(),
			)
		sz = out_path.stat().st_size
		frames, dur = probe_output_frames(out_path)
		return ExportResult(job.rel_path, f"{job.width}x{job.height}", job.fps, frames, dur, "h264-crf16", sz, "OK")

	# GIF encoding (with optional automatic size-cap ladder)
	attempts: list[tuple[PaletteMode, int, DitherMode, int]] = [
		(job.palette_mode, job.max_colors, job.dither, job.fps),
	]
	if job.max_bytes is not None:
		ladder = [
			(PaletteMode.DIFF, 256, DitherMode.FLOYD_STEINBERG, job.fps),
			(PaletteMode.DIFF, 192, DitherMode.BAYER3, job.fps),
			(PaletteMode.DIFF, 128, DitherMode.BAYER4, job.fps),
			(PaletteMode.DIFF, 96, DitherMode.BAYER4, job.fps),
			(PaletteMode.DIFF, 64, DitherMode.BAYER5, job.fps),
			(PaletteMode.DIFF, 32, DitherMode.BAYER5, min(job.fps, 12)),
			(PaletteMode.DIFF, 24, DitherMode.BAYER5, min(job.fps, 10)),
			(PaletteMode.DIFF, 16, DitherMode.BAYER5, min(job.fps, 8)),
		]
		for cand in ladder:
			if cand not in attempts:
				attempts.append(cand)

	best_size = 0
	best_tag = encoder_tag(job.palette_mode, job.max_colors, job.dither)
	used_fps = job.fps
	status = "OK"

	try:
		for pal, cols, dith, cur_fps in attempts:
			if cancel_event and cancel_event.is_set():
				return ExportResult(job.rel_path, f"{job.width}x{job.height}", cur_fps, 0, 0.0, "-", 0, "CANCELLED")
			best_size = _encode_gif_attempt(ffmpeg, master_mkv, spatial_vf, cur_fps, pal, cols, dith, out_path)
			best_tag = encoder_tag(pal, cols, dith)
			used_fps = cur_fps
			if job.max_bytes is None or best_size <= job.max_bytes:
				status = "OK"
				break
			status = "OVER"
	except MediaToolError as exc:
		return ExportResult(job.rel_path, f"{job.width}x{job.height}", used_fps, 0, 0.0, best_tag, 0, "ERR", str(exc))

	frames, dur = probe_output_frames(out_path)
	return ExportResult(job.rel_path, f"{job.width}x{job.height}", used_fps, frames, dur, best_tag, best_size, status)


def write_output_docs(
	video: VideoInfo,
	config: ProjectConfig,
	results: list[ExportResult],
	out_root: Path,
) -> None:
	"""Write settings.txt (one line per file) and README.txt (one line per clip) into the output folder."""
	ordered = sorted(results, key=lambda r: r.rel_path)
	col_w = max(36, max((len(r.rel_path) for r in ordered), default=36) + 2)
	header = (
		f"{'file':<{col_w}} {'size_px':<10} {'fps':>3} {'frames':>6} "
		f"{'dur_s':>6} {'encoder':<18} {'bytes':>10} {'human':>10} {'status'}"
	)
	lines = [header, "-" * len(header)]
	for r in ordered:
		lines.append(
			f"{r.rel_path:<{col_w}} {r.size_px:<10} {r.fps:>3d} {r.frames:>6d} "
			f"{r.duration:>6.2f} {r.encoder:<18} {r.size_bytes:>10d} {human_bytes(r.size_bytes):>10} {r.status}"
		)
	(out_root / "settings.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

	src_desc = video.source_url or video.path.name
	readme_lines = [
		f"{out_root.name} GIFs ({src_desc}, {video.width}x{video.height} {video.fps:.2f} fps source)",
		"",
		f"Generated by GIF Studio ({len(ordered)} files, {human_bytes(sum(r.size_bytes for r in ordered))} total).",
		"",
		"Clips:",
	]
	for clip, slug in zip(config.clips, unique_clip_slugs([c.name for c in config.clips]), strict=True):
		t0 = format_timestamp(video.frame_to_seconds(clip.start_frame))
		t1 = format_timestamp(video.frame_to_seconds(clip.end_frame))
		extras: list[str] = [f"loop={clip.loop_mode}", f"framing={clip.framing}"]
		if clip.rotation:
			extras.append(f"rot={clip.rotation}deg")
		if clip.flip_h:
			extras.append("flip_h")
		if clip.flip_v:
			extras.append("flip_v")
		if clip.exclusions:
			cuts = ", ".join(f"{c.start}-{c.end}" for c in clip.exclusions)
			extras.append(f"cutouts=[{cuts}]")
		if clip.start_offset_frame is not None:
			extras.append(f"frame0={clip.start_offset_frame}")
		readme_lines.append(f"- {slug:<24} {t0}-{t1} ({', '.join(extras)})")

	readme_lines.extend(
		["", "settings.txt lists dimensions, fps, frame count, duration, encoder, and exact byte sizes."]
	)
	(out_root / "README.txt").write_text("\n".join(readme_lines) + "\n", encoding="utf-8")


def run_batch_export(
	video: VideoInfo,
	config: ProjectConfig,
	on_progress: Callable[[int, int, str], None] | None = None,
	cancel_event: threading.Event | None = None,
) -> list[ExportResult]:
	"""Build lossless masters for each clip and encode all planned export jobs in parallel."""
	jobs = plan_export_jobs(video, config)
	if not jobs:
		return []

	out_root = config.resolved_output_dir()
	out_root.mkdir(parents=True, exist_ok=True)
	tmp_dir = Path(tempfile.mkdtemp(prefix="gif-studio-"))

	try:
		# Build one lossless master per clip (keyed by identity: clip names may repeat)
		masters: dict[int, tuple[Path, int, int]] = {}
		seen_clips: dict[int, ClipSpec] = {}
		for job in jobs:
			seen_clips.setdefault(id(job.clip), job.clip)

		total_steps = len(seen_clips) + len(jobs)
		done_steps = 0

		for n, (key, clip) in enumerate(seen_clips.items()):
			if cancel_event and cancel_event.is_set():
				return []
			if on_progress:
				on_progress(done_steps, total_steps, f"Assembling master: {clip.clean_name()}")
			master_path = tmp_dir / f"master-{n}.mkv"
			build_master(video, clip, master_path)
			eff_w, eff_h = rotated_dimensions(video.width, video.height, clip.rotation)
			masters[key] = (master_path, eff_w, eff_h)
			done_steps += 1
		if on_progress:
			on_progress(done_steps, total_steps, f"Encoding {len(jobs)} files")

		results: list[ExportResult] = []
		workers = max(1, min(config.workers, 16))
		with ThreadPoolExecutor(max_workers=workers) as pool:
			futures = {pool.submit(encode_export_job, *masters[id(j.clip)], j, out_root, cancel_event): j for j in jobs}
			for fut in as_completed(futures):
				res = fut.result()
				results.append(res)
				done_steps += 1
				if on_progress:
					on_progress(
						done_steps, total_steps, f"{res.rel_path} ({human_bytes(res.size_bytes)}, {res.status})"
					)

		if config.write_docs and results and not (cancel_event and cancel_event.is_set()):
			write_output_docs(video, config, results, out_root)
		return results
	finally:
		shutil.rmtree(tmp_dir, ignore_errors=True)
