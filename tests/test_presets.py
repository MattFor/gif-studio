"""Unit tests for models, framing geometry, and export preset planning."""

from pathlib import Path
import sys

import pytest

from gif_studio.models import (
	ClipSpec,
	CutRange,
	FramingMode,
	LoopMode,
	ProjectConfig,
	VideoInfo,
	slugify,
	subprocess_clean_env,
)
from gif_studio.pipeline import map_source_frame_to_kept_index, resolve_kept_segments
from gif_studio.presets import (
	DISCORD_EMOJI_CAP,
	DISCORD_NITRO_CAP,
	DISCORD_STICKER_CAP,
	STEAM_ARTWORK_CAP,
	compute_crop_rect,
	dimensions_for_width,
	plan_export_jobs,
)
from gif_studio.probe import normalize_media_url, parse_ytdlp_progress_line


def _sample_video(w: int = 1440, h: int = 1440, fps_num: int = 24) -> VideoInfo:
	return VideoInfo(
		path=Path("/tmp/sample.mp4"),
		width=w,
		height=h,
		fps_num=fps_num,
		fps_den=1,
		frame_count=240,
		duration=240 / fps_num,
	)


def test_slugify_and_project_roundtrip(tmp_path: Path) -> None:
	assert slugify("04b Chorus 1 (No Heart)!") == "04b-chorus-1-no-heart"
	assert slugify("   ") == "clip"

	cfg = ProjectConfig(
		source_path="/tmp/a.mp4",
		output_dir=str(tmp_path / "out"),
		clips=[
			ClipSpec(
				name="01-shocked",
				start_frame=10,
				end_frame=60,
				exclusions=[CutRange(20, 25)],
				loop_mode=LoopMode.PINGPONG,
				start_offset_frame=30,
				rotation=180,
				flip_h=True,
			)
		],
		enabled_presets=["full-frame", "discord-pfp"],
		matrix_widths=[256, 512],
		matrix_fps=[12, 24],
	)
	proj = tmp_path / "test.gifstudio.json"
	cfg.save(proj)
	loaded = ProjectConfig.load(proj)
	assert loaded.source_path == "/tmp/a.mp4"
	assert len(loaded.clips) == 1
	assert loaded.clips[0].rotation == 180
	assert loaded.clips[0].exclusions == [CutRange(20, 25)]
	assert loaded.clips[0].start_offset_frame == 30


def test_resolve_kept_segments_and_frame_mapping() -> None:
	segs = resolve_kept_segments(10, 40, [CutRange(15, 19), CutRange(35, 50), CutRange(5, 11)])
	assert segs == [(12, 14), (20, 34)]
	assert map_source_frame_to_kept_index(segs, 12) == 0
	assert map_source_frame_to_kept_index(segs, 20) == 3
	assert map_source_frame_to_kept_index(segs, 25) == 8


def test_crop_rect_and_dimensions() -> None:
	# 16:9 source cropped to 1:1 square
	x, y, cw, ch = compute_crop_rect(1920, 1080, FramingMode.CROP_1X1, crop_x=0.5, crop_y=0.5, crop_zoom=1.0)
	assert (cw, ch) == (1080, 1080)
	assert x == 420 and y == 0

	# Full frame preserves square 1:1 and widescreen 16:9
	assert dimensions_for_width(720, FramingMode.FULL, 1440, 1440) == (720, 720)
	assert dimensions_for_width(640, FramingMode.FULL, 1920, 1080) == (640, 360)


def test_plan_export_jobs_presets_and_caps() -> None:
	vid = _sample_video(1440, 1440, 24)
	cfg = ProjectConfig(
		clips=[ClipSpec(name="01-shocked", start_frame=0, end_frame=47)],
		enabled_presets=[
			"full-frame",
			"discord-pfp",
			"discord-banner-stretch",
			"discord-emoji",
			"discord-sticker",
			"steam-artwork",
			"webp",
			"mp4",
		],
		matrix_widths=[256, 512],
		matrix_fps=[12, 24],
	)
	jobs = plan_export_jobs(vid, cfg)
	by_preset: dict[str, list] = {}
	for j in jobs:
		by_preset.setdefault(j.preset_id, []).append(j)

	assert len(by_preset["full-frame"]) == 4
	assert all(j.width == j.height and j.max_bytes is None for j in by_preset["full-frame"])
	assert all(j.max_bytes == DISCORD_NITRO_CAP for j in by_preset["discord-pfp"])
	assert all(j.framing == FramingMode.STRETCH_17X6 for j in by_preset["discord-banner-stretch"])
	assert all(j.max_bytes == DISCORD_EMOJI_CAP and j.width == 128 for j in by_preset["discord-emoji"])
	assert all(j.max_bytes == DISCORD_STICKER_CAP and j.width == 320 for j in by_preset["discord-sticker"])
	assert all(j.max_bytes == STEAM_ARTWORK_CAP for j in by_preset["steam-artwork"])
	assert len(by_preset["webp"]) == 1 and by_preset["webp"][0].container == "webp"
	assert len(by_preset["mp4"]) == 1 and by_preset["mp4"][0].container == "mp4"


def test_normalize_media_url_strips_youtube_radio_playlist() -> None:
	radio = "https://www.youtube.com/watch?v=nsc6sx-NXMU&list=RDnsc6sx-NXMU&start_radio=1&pp=oAcB"
	clean, key = normalize_media_url(radio)
	assert clean == "https://www.youtube.com/watch?v=nsc6sx-NXMU"
	assert key == "yt-nsc6sx-NXMU"

	short_clean, short_key = normalize_media_url("https://youtu.be/nsc6sx-NXMU?si=abc")
	assert short_clean == clean
	assert short_key == key


def test_parse_ytdlp_progress_line() -> None:
	assert parse_ytdlp_progress_line("[youtube] [jsc:node] Solving JS challenges using node") == (
		None,
		"Solving site JS challenge...",
	)
	assert parse_ytdlp_progress_line("[download] Sleeping 6.00 seconds as required by the site...") == (
		None,
		"Waiting 6s (site rate limit)...",
	)
	parsed = parse_ytdlp_progress_line("GS_PROG: 42.5%| 10.2MiB/s|00:05|84.04MiB")
	assert parsed is not None
	frac, msg = parsed
	assert frac is not None and abs(frac - 0.425) < 0.001
	assert "42.5%" in msg and "10.2MiB/s" in msg and "ETA 00:05" in msg


def test_subprocess_clean_env_restores_frozen_vars(monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.delattr(sys, "frozen", raising=False)
	assert subprocess_clean_env() is None

	monkeypatch.setattr(sys, "frozen", True, raising=False)
	monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_internal:/usr/lib")
	monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib")
	monkeypatch.setenv("DYLD_LIBRARY_PATH", "/tmp/_internal")
	monkeypatch.delenv("DYLD_LIBRARY_PATH_ORIG", raising=False)
	monkeypatch.setenv("PYTHONHOME", "/tmp/_internal")
	monkeypatch.setenv("TCL_LIBRARY", "/tmp/_internal/_tcl_data")

	cleaned = subprocess_clean_env()
	assert cleaned is not None
	assert cleaned["LD_LIBRARY_PATH"] == "/usr/lib"
	assert "LD_LIBRARY_PATH_ORIG" not in cleaned
	assert "DYLD_LIBRARY_PATH" not in cleaned
	assert "PYTHONHOME" not in cleaned
	assert "TCL_LIBRARY" not in cleaned
