"""Real ffmpeg integration tests for probing, seamless masters, and batch exports."""

from pathlib import Path
import subprocess

import pytest

from gif_studio.models import ClipSpec, CutRange, FramingMode, LoopMode, ProjectConfig
from gif_studio.pipeline import build_master, render_loop_preview_frames, run_batch_export
from gif_studio.probe import extract_frame_png, probe_video


@pytest.fixture(scope="module")
def sample_mp4(tmp_path_factory: pytest.TempPathFactory) -> Path:
	"""Generate a 3-second 320x320 24 fps synthetic test video with crisp color change."""
	d = tmp_path_factory.mktemp("video")
	out = d / "synth.mp4"
	subprocess.run(
		[
			"ffmpeg",
			"-v",
			"error",
			"-y",
			"-f",
			"lavfi",
			"-i",
			"testsrc2=size=320x320:rate=24:duration=3",
			"-c:v",
			"libx264",
			"-pix_fmt",
			"yuv420p",
			"-g",
			"24",
			str(out),
		],
		check=True,
	)
	return out


def test_probe_and_frame_extract(sample_mp4: Path) -> None:
	info = probe_video(sample_mp4)
	assert info.width == 320
	assert info.height == 320
	assert info.frame_count == 72
	assert round(info.fps) == 24

	png = extract_frame_png(info, 12, max_dim=160)
	assert png.startswith(b"\x89PNG\r\n\x1a\n")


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

	# Verify preview frame rendering works too
	prev_frames = render_loop_preview_frames(info, cfg.clips[0], max_dim=160, preview_fps=12)
	assert len(prev_frames) >= 10
	assert prev_frames[0].startswith(b"\x89PNG")
