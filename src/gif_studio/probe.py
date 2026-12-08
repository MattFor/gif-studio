"""Cross-platform video probing, frame extraction, and single-pass yt-dlp fetching."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from gif_studio.models import VideoInfo, subprocess_hidden_kwargs


class MediaToolError(RuntimeError):
	"""Raised when ffmpeg, ffprobe, or yt-dlp fails or is missing."""


def default_cache_dir() -> Path:
	"""Return the OS-appropriate cache directory for downloaded sources."""
	if sys.platform == "win32":
		base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
		return base / "gif-studio" / "cache"
	if sys.platform == "darwin":
		return Path.home() / "Library" / "Caches" / "gif-studio"
	base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
	return base / "gif-studio"


def _extra_binary_dirs() -> list[Path]:
	"""Return common install locations checked when GUI PATH is stripped."""
	if sys.platform == "win32":
		local_app = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
		return [
			local_app / "Microsoft" / "WinGet" / "Links",
			Path.home() / "scoop" / "shims",
			Path("C:/ProgramData/chocolatey/bin"),
			Path("C:/ffmpeg/bin"),
		]
	if sys.platform == "darwin":
		return [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path.home() / ".local" / "bin"]
	return [Path.home() / ".local" / "bin", Path("/usr/local/bin")]


def _bundled_binary_dirs() -> list[Path]:
	"""Return bundled bin directories when running from an AppImage or PyInstaller bundle."""
	dirs: list[Path] = []
	appdir = os.environ.get("APPDIR")
	if appdir:
		dirs.append(Path(appdir) / "usr" / "bin")
	if getattr(sys, "frozen", False):
		exe_dir = Path(sys.executable).resolve().parent
		dirs.extend([exe_dir, exe_dir / "bin"])
	return dirs


def require_binary(name: str) -> str:
	"""Locate an external CLI binary in bundle dirs, PATH, or common platform directories."""
	suffixes = (".exe", ".cmd", ".bat", "") if sys.platform == "win32" else ("",)
	for folder in _bundled_binary_dirs():
		for ext in suffixes:
			cand = folder / f"{name}{ext}"
			if cand.is_file():
				return str(cand)
	found = shutil.which(name)
	if found:
		return found
	for folder in _extra_binary_dirs():
		for ext in suffixes:
			cand = folder / f"{name}{ext}"
			if cand.is_file():
				return str(cand)
	raise MediaToolError(f"Required tool not found: {name}")


def normalize_media_url(url: str) -> tuple[str, str]:
	"""Strip playlist/radio query noise from YouTube watch URLs and return (clean_url, cache_key)."""
	raw = url.strip()
	parsed = urlparse(raw)
	host = parsed.netloc.lower().removeprefix("www.").removeprefix("m.")

	if host in ("youtube.com", "music.youtube.com") and parsed.path == "/watch":
		qs = parse_qs(parsed.query)
		v_vals = qs.get("v")
		if v_vals and v_vals[0]:
			vid_id = v_vals[0].strip()
			clean = urlunparse(("https", "www.youtube.com", "/watch", "", urlencode({"v": vid_id}), ""))
			return clean, f"yt-{vid_id}"

	if host == "youtu.be":
		vid_id = parsed.path.strip("/").split("/")[0]
		if vid_id:
			clean = urlunparse(("https", "www.youtube.com", "/watch", "", urlencode({"v": vid_id}), ""))
			return clean, f"yt-{vid_id}"

	if host in ("youtube.com", "music.youtube.com") and parsed.path.startswith("/shorts/"):
		vid_id = parsed.path.removeprefix("/shorts/").strip("/").split("/")[0]
		if vid_id:
			clean = urlunparse(("https", "www.youtube.com", f"/shorts/{vid_id}", "", "", ""))
			return clean, f"yt-{vid_id}"

	digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
	return raw, f"url-{digest}"


def _parse_ratio(raw: str) -> tuple[int, int]:
	if "/" in raw:
		num_s, den_s = raw.split("/", 1)
		num, den = int(num_s), int(den_s)
		if num > 0 and den > 0:
			return num, den
	val = float(raw)
	if val > 0:
		return round(val * 1000), 1000
	return 24, 1


def probe_video(path: Path, source_url: str = "") -> VideoInfo:
	"""Probe video stream dimensions, framerate, duration, and exact frame count."""
	ffprobe = require_binary("ffprobe")
	resolved = path.expanduser().resolve()
	if not resolved.is_file():
		raise MediaToolError(f"Video file not found: {resolved}")

	cmd = [
		ffprobe,
		"-v",
		"error",
		"-select_streams",
		"v:0",
		"-show_entries",
		"stream=codec_name,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
		"-show_entries",
		"format=duration",
		"-of",
		"json",
		str(resolved),
	]
	proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **subprocess_hidden_kwargs())
	if proc.returncode != 0:
		raise MediaToolError(f"ffprobe failed: {proc.stderr.strip()}")

	data = json.loads(proc.stdout)
	streams = data.get("streams") or []
	if not streams:
		raise MediaToolError(f"No video stream found in {resolved.name}")
	st = streams[0]

	width = int(st["width"])
	height = int(st["height"])
	rate_raw = st.get("avg_frame_rate") or st.get("r_frame_rate") or "24/1"
	if rate_raw == "0/0":
		rate_raw = st.get("r_frame_rate") or "24/1"
	fps_num, fps_den = _parse_ratio(rate_raw)
	fps = fps_num / fps_den

	dur_raw = st.get("duration") or (data.get("format") or {}).get("duration") or "0"
	duration = float(dur_raw) if dur_raw != "N/A" else 0.0

	nb_raw = st.get("nb_frames")
	if nb_raw and nb_raw != "N/A" and int(nb_raw) > 0:
		frame_count = int(nb_raw)
	else:
		pkt_cmd = [
			ffprobe,
			"-v",
			"error",
			"-select_streams",
			"v:0",
			"-count_packets",
			"-show_entries",
			"stream=nb_read_packets",
			"-of",
			"csv=p=0",
			str(resolved),
		]
		pkt_proc = subprocess.run(pkt_cmd, capture_output=True, text=True, check=False, **subprocess_hidden_kwargs())
		pkt_txt = pkt_proc.stdout.strip()
		if pkt_proc.returncode == 0 and pkt_txt.isdigit() and int(pkt_txt) > 0:
			frame_count = int(pkt_txt)
		else:
			frame_count = max(1, round(duration * fps))

	if duration <= 0 and frame_count > 0:
		duration = frame_count / fps

	return VideoInfo(
		path=resolved,
		width=width,
		height=height,
		fps_num=fps_num,
		fps_den=fps_den,
		frame_count=frame_count,
		duration=duration,
		codec=str(st.get("codec_name", "")),
		source_url=source_url,
	)


def extract_frame_png(video: VideoInfo, frame_idx: int, max_dim: int = 720) -> bytes:
	"""Extract a single frame as PNG bytes scaled to fit inside max_dim."""
	ffmpeg = require_binary("ffmpeg")
	clamped = max(0, min(frame_idx, max(0, video.frame_count - 1)))
	ts = clamped / video.fps
	scale = f"scale='min({max_dim},iw)':'min({max_dim},ih)':force_original_aspect_ratio=decrease"
	cmd = [
		ffmpeg,
		"-v",
		"error",
		"-ss",
		f"{ts:.6f}",
		"-i",
		str(video.path),
		"-frames:v",
		"1",
		"-vf",
		scale,
		"-f",
		"image2pipe",
		"-vcodec",
		"png",
		"-",
	]
	proc = subprocess.run(cmd, capture_output=True, check=False, **subprocess_hidden_kwargs())
	if proc.returncode != 0 or not proc.stdout:
		raise MediaToolError(f"Frame extract failed at frame {clamped}: {proc.stderr.decode(errors='replace').strip()}")
	return proc.stdout


def extract_filmstrip(
	video: VideoInfo,
	center_frame: int,
	radius: int = 3,
	step: int = 1,
	thumb_size: int = 112,
) -> list[tuple[int, bytes]]:
	"""Extract small thumbnail frames around center_frame for frame-accurate picking."""
	results: list[tuple[int, bytes]] = []
	for offset in range(-radius, radius + 1):
		idx = center_frame + offset * step
		if 0 <= idx < video.frame_count:
			results.append((idx, extract_frame_png(video, idx, max_dim=thumb_size)))
	return results


def parse_ytdlp_progress_line(line: str) -> tuple[float | None, str] | None:
	"""Parse one yt-dlp output line into terse (fraction_0_to_1_or_None, status_message)."""
	s = line.strip()
	if not s:
		return None

	# Custom single-line progress template: GS_PROG:42.3%|6.42MiB/s|00:08|84.04MiB
	if s.startswith("GS_PROG:"):
		parts = [p.strip() for p in s.removeprefix("GS_PROG:").split("|")]
		pct_s = parts[0] if parts else ""
		speed_s = parts[1] if len(parts) > 1 else ""
		eta_s = parts[2] if len(parts) > 2 else ""
		tot_s = parts[3] if len(parts) > 3 else ""
		m = re.search(r"(\d+(?:\.\d+)?)%", pct_s)
		frac = min(1.0, max(0.0, float(m.group(1)) / 100.0)) if m else None
		pieces = [f"Downloading {pct_s}"]
		if tot_s and tot_s != "NA":
			pieces.append(tot_s)
		if speed_s and speed_s != "NA" and "Unknown" not in speed_s:
			pieces.append(speed_s)
		if eta_s and eta_s != "NA" and "Unknown" not in eta_s:
			pieces.append(f"ETA {eta_s}")
		return frac, " | ".join(pieces)

	if "Sleeping" in s and "second" in s:
		m = re.search(r"Sleeping\s+([\d.]+)", s)
		secs = f"{float(m.group(1)):.0f}s" if m else ""
		return None, f"Waiting {secs} (site rate limit)..."

	if "Solving JS challenges" in s:
		return None, "Solving site JS challenge..."

	if "Downloading webpage" in s or "Extracting URL" in s:
		return None, "Resolving URL..."

	if "Downloading" in s and "API JSON" in s:
		return None, "Fetching stream metadata..."

	if "Downloading m3u8" in s:
		return None, "Reading stream manifest..."

	if s.startswith("[info] Downloading 1 format"):
		return 0.0, "Starting download..."

	if "has already been downloaded" in s:
		return 1.0, "Using cached download"

	return None


def download_url(
	url: str,
	cache_dir: Path | None = None,
	on_progress: Callable[[float | None, str], None] | None = None,
	cancel_event: threading.Event | None = None,
) -> Path:
	"""Download best video stream in a single yt-dlp pass with --no-playlist and terse progress."""
	yt_dlp = require_binary("yt-dlp")
	cleaned_url, cache_key = normalize_media_url(url)
	if not cleaned_url:
		raise MediaToolError("URL is empty")

	target_dir = (cache_dir or default_cache_dir()) / "sources"
	target_dir.mkdir(parents=True, exist_ok=True)

	# Reuse existing cached download for the same normalized video/URL
	for cand in sorted(target_dir.glob(f"{cache_key}.*")):
		if cand.suffix not in (".part", ".ytdl") and cand.stat().st_size > 0:
			if on_progress:
				on_progress(1.0, f"Cached: {cand.name}")
			return cand

	if on_progress:
		on_progress(None, "Resolving URL...")

	out_tmpl = str(target_dir / f"{cache_key}.%(ext)s")
	cmd = [
		yt_dlp,
		"--no-playlist",
		"--socket-timeout",
		"20",
		"--newline",
		"--progress",
		"--progress-template",
		"download:GS_PROG:%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s|%(progress._total_bytes_str)s",
		"-f",
		"bv/best",
		"-o",
		out_tmpl,
		cleaned_url,
	]

	proc = subprocess.Popen(
		cmd,
		stdout=subprocess.PIPE,
		stderr=subprocess.STDOUT,
		text=True,
		encoding="utf-8",
		errors="replace",
		**subprocess_hidden_kwargs(),
	)

	dest_re = re.compile(r"^\[download\]\s+Destination:\s+(.+)$")
	final_path: Path | None = None
	tail_lines: list[str] = []
	assert proc.stdout is not None
	for raw_line in proc.stdout:
		if cancel_event and cancel_event.is_set():
			proc.terminate()
			try:
				proc.wait(timeout=4)
			except subprocess.TimeoutExpired:
				proc.kill()
			raise MediaToolError("Download cancelled")

		stripped = raw_line.strip()
		if not stripped:
			continue
		dm = dest_re.match(stripped)
		if dm:
			final_path = Path(dm.group(1).strip())
			continue
		if not stripped.startswith("GS_PROG:"):
			tail_lines.append(stripped)
			tail_lines = tail_lines[-8:]

		parsed = parse_ytdlp_progress_line(stripped)
		if parsed is not None and on_progress:
			on_progress(parsed[0], parsed[1])

	rc = proc.wait()
	if rc != 0:
		err_lines = [ln for ln in tail_lines if "ERROR:" in ln] or tail_lines[-2:]
		raise MediaToolError(f"yt-dlp failed ({rc}): {' '.join(err_lines)}")

	if final_path and final_path.is_file():
		if on_progress:
			on_progress(1.0, f"Downloaded: {final_path.name}")
		return final_path

	matches = [p for p in sorted(target_dir.glob(f"{cache_key}.*")) if p.suffix not in (".part", ".ytdl")]
	if not matches:
		raise MediaToolError("Download finished but no output file was found")
	return matches[0]
