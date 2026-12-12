"""Real ffmpeg integration tests for probing, seamless masters, and batch exports."""

from pathlib import Path
import subprocess

import pytest

from gif_studio.models import ClipSpec, CutRange, FramingMode, LoopMode, ProjectConfig
from gif_studio.pipeline import (
	build_master,
	build_master_filter_complex,
	loop_source_frames,
	render_loop_preview_frames,
	resolve_kept_segments,
	run_batch_export,
)
from gif_studio.presets import plan_export_jobs
from gif_studio.probe import extract_frames, first_visible_frame, probe_video


def _ffmpeg(*args: str) -> None:
	subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def test_probe_and_frame_extract(sample_mp4: Path) -> None:
	info = probe_video(sample_mp4)
	assert info.width == 320
	assert info.height == 320
	assert info.frame_count == 72
	assert round(info.fps) == 24

	frames = extract_frames(info, 12, 1, max_dim=160)
	assert len(frames) == 1
	assert frames[0].size == (160, 160)
	assert frames[0].mode == "RGB"


def test_extract_frames_is_frame_exact(numbered_mp4: Path) -> None:
	info = probe_video(numbered_mp4)
	for first in (0, 1, 37, 41, info.frame_count - 3):
		frames = extract_frames(info, first, 7)
		assert len(frames) == min(7, info.frame_count - first)
		for i, img in enumerate(frames):
			lum = img.convert("L").getpixel((48, 32))
			assert isinstance(lum, int)
			assert abs(lum - ((first + i) * 7) % 256) <= 6, f"frame {first + i}"


def test_probe_reports_displayed_size_for_rotated_video(numbered_mp4: Path, tmp_path: Path) -> None:
	rotated = tmp_path / "phone.mp4"
	_ffmpeg("-display_rotation", "90", "-i", str(numbered_mp4), "-c", "copy", str(rotated))
	info = probe_video(rotated)
	assert (info.width, info.height) == (64, 96)
	assert extract_frames(info, 5, 1)[0].size == (64, 96)


def test_first_visible_frame_skips_black_intro(tmp_path: Path) -> None:
	clip = tmp_path / "intro.mp4"
	_ffmpeg(
		"-f",
		"lavfi",
		"-i",
		"color=black:s=64x64:r=24:d=1",
		"-f",
		"lavfi",
		"-i",
		"testsrc2=s=64x64:r=24:d=1",
		"-filter_complex",
		"[0:v][1:v]concat=n=2:v=1:a=0",
		"-c:v",
		"libx264",
		"-pix_fmt",
		"yuv420p",
		str(clip),
	)
	assert first_visible_frame(probe_video(clip)) == 24


def test_extract_frames_has_no_duplicates_on_variable_frame_rate(tmp_path: Path) -> None:
	vfr = tmp_path / "vfr.mkv"
	# 60 fps timebase, every other frame dropped after the first ten: r_frame_rate 60, real rate lower
	_ffmpeg(
		"-f", "lavfi", "-i", "testsrc2=s=96x64:r=60:d=1",
		"-vf", "select='lt(n,10)+not(mod(n,2))'", "-fps_mode", "vfr", "-c:v", "ffv1", str(vfr),
	)  # fmt: skip
	frames = extract_frames(probe_video(vfr), 12, count=7, max_dim=96)
	assert len({f.tobytes() for f in frames}) == len(frames)


def test_loop_preview_renders_odd_preview_sizes(tmp_path: Path) -> None:
	src = tmp_path / "wide.mp4"
	_ffmpeg("-f", "lavfi", "-i", "testsrc2=s=854x480:r=24:d=1", "-pix_fmt", "yuv420p", str(src))
	frames = render_loop_preview_frames(probe_video(src), ClipSpec(start_frame=0, end_frame=11))
	assert len(frames) > 0


def test_first_visible_frame_is_zero_without_black_intro(sample_mp4: Path) -> None:
	assert first_visible_frame(probe_video(sample_mp4)) == 0


@pytest.mark.parametrize(
	("mode", "expected_frames"),
	[
		(LoopMode.STRAIGHT, 24),
		(LoopMode.PINGPONG, 46),
		(LoopMode.CROSSFADE, 18),
		(LoopMode.BLACK_FADE, 29),
	],
)
def test_build_master_loop_modes(sample_mp4: Path, tmp_path: Path, mode: LoopMode, expected_frames: int) -> None:
	info = probe_video(sample_mp4)
	clip = ClipSpec(
		name=f"test-{mode}",
		start_frame=10,
		end_frame=33,  # 24 frames
		loop_mode=mode,
		crossfade_frames=6,
		black_pad_frames=2,
		black_fade_frames=3,
		rotation=180,
	)
	master = tmp_path / f"{mode}.mkv"
	frames, dur = build_master(info, clip, master)
	assert frames == expected_frames
	assert dur > 0.5


def test_exclusions_and_frame0_rotation(sample_mp4: Path, tmp_path: Path) -> None:
	info = probe_video(sample_mp4)
	clip = ClipSpec(
		name="cut-and-rotate",
		start_frame=0,
		end_frame=39,  # 40 frames
		exclusions=[CutRange(4, 11)],  # removes 8 frames -> 32 kept
		loop_mode=LoopMode.STRAIGHT,
		start_offset_frame=16,
	)
	master = tmp_path / "rot.mkv"
	frames, _ = build_master(info, clip, master)
	assert frames == 32


def test_full_batch_export_and_docs(sample_mp4: Path, tmp_path: Path) -> None:
	info = probe_video(sample_mp4)
	out_dir = tmp_path / "export-out"
	cfg = ProjectConfig(
		source_path=str(sample_mp4),
		output_dir=str(out_dir),
		clips=[
			ClipSpec(
				name="01-demo",
				start_frame=0,
				end_frame=23,
				loop_mode=LoopMode.PINGPONG,
				framing=FramingMode.FULL,
			)
		],
		enabled_presets=["full-frame", "discord-emoji", "discord-banner-stretch", "webp", "mp4"],
		matrix_widths=[128, 256],
		matrix_fps=[12, 24],
		workers=2,
		write_docs=True,
	)
	results = run_batch_export(info, cfg)
	assert results
	assert all(r.status in ("OK", "OVER") for r in results)
	assert all(r.status != "ERR" for r in results)

	# Verify GIF headers and infinite loop=0 on all emitted GIFs
	gifs = list(out_dir.rglob("*.gif"))
	assert len(gifs) >= 5
	for g in gifs:
		hdr = g.read_bytes()[:1024]
		assert hdr.startswith(b"GIF89a")
		assert b"NETSCAPE2.0\x03\x01\x00\x00\x00" in hdr

	# Verify README.txt & settings.txt
	assert (out_dir / "README.txt").is_file()
	settings_txt = (out_dir / "settings.txt").read_text(encoding="utf-8")
	assert "01-demo/01-demo-256x256-24fps.gif" in settings_txt

	# Same-named clips must not share a master or overwrite each other's files
	dup = ProjectConfig(
		output_dir=str(tmp_path / "dup-out"),
		clips=[ClipSpec(name="same", start_frame=0, end_frame=5), ClipSpec(name="same", start_frame=30, end_frame=35)],
		enabled_presets=["full-frame"],
		matrix_widths=[64],
		matrix_fps=[12],
		write_docs=False,
	)
	names = sorted(j.rel_path for j in plan_export_jobs(info, dup))
	assert names == ["same-2/same-2-64x64-12fps.gif", "same/same-64x64-12fps.gif"]
	dup_results = run_batch_export(info, dup)
	assert sorted(r.rel_path for r in dup_results) == names
	sizes = {r.rel_path: r.size_bytes for r in dup_results}
	assert sizes[names[0]] != sizes[names[1]]

	# Verify preview frame rendering works too
	prev_frames = render_loop_preview_frames(info, cfg.clips[0], max_dim=160, preview_fps=12)
	assert len(prev_frames) >= 10
	assert prev_frames[0].startswith(b"\x89PNG")


@pytest.mark.parametrize(
	("clip", "expected"),
	[
		(ClipSpec(start_frame=10, end_frame=14), [10, 11, 12, 13, 14]),
		(ClipSpec(start_frame=10, end_frame=14, loop_mode=LoopMode.PINGPONG), [10, 11, 12, 13, 14, 13, 12, 11]),
		(ClipSpec(start_frame=0, end_frame=11, loop_mode=LoopMode.CROSSFADE, crossfade_frames=3), list(range(3, 12))),
		(
			ClipSpec(
				start_frame=0, end_frame=4, loop_mode=LoopMode.BLACK_FADE, black_pad_frames=2, black_fade_frames=3
			),
			[0, 1, 2, 3, 4, 0, 0, 0, 0, 0],
		),
		(ClipSpec(start_frame=0, end_frame=9, exclusions=[CutRange(3, 5)]), [0, 1, 2, 6, 7, 8, 9]),
		(ClipSpec(start_frame=0, end_frame=9, start_offset_frame=4), [4, 5, 6, 7, 8, 9, 0, 1, 2, 3]),
		(
			ClipSpec(
				start_frame=0, end_frame=11, loop_mode=LoopMode.CROSSFADE, crossfade_frames=3, start_offset_frame=7
			),
			[7, 8, 9, 10, 11, 3, 4, 5, 6],
		),
	],
)
def test_loop_source_frames_follow_the_master(clip: ClipSpec, expected: list[int]) -> None:
	assert loop_source_frames(clip) == expected
	segments = resolve_kept_segments(clip.start_frame, clip.end_frame, clip.exclusions)
	assert len(expected) == build_master_filter_complex(segments, segments[0][0], clip, 30, 1)[1]
