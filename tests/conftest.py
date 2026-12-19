"""Shared synthetic test videos (need ffmpeg with libx264)."""

from pathlib import Path
import subprocess

import pytest


@pytest.fixture(scope="session")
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


def _ffmpeg(*args: str) -> None:
	subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="session")
def numbered_mp4(tmp_path_factory: pytest.TempPathFactory) -> Path:
	"""96x64 30000/1001 fps video whose frame N has luma N*7 mod 256, so frame identity is checkable."""
	out = tmp_path_factory.mktemp("numbered") / "numbered.mp4"
	_ffmpeg(
		"-f",
		"lavfi",
		"-i",
		"color=black:s=96x64:r=30000/1001:d=4,format=gray,geq=lum='mod(N*7,256)'",
		"-c:v",
		"libx264",
		"-g",
		"40",
		"-pix_fmt",
		"yuv420p",
		str(out),
	)
	return out


def write_gif(path: Path, durations: list[int], size: tuple[int, int] = (40, 30)) -> Path:
	"""GIF whose frame N is a solid grey of N*20, with the given per-frame delays in ms."""
	from PIL import Image

	frames = [Image.new("RGB", size, (i * 20 % 256,) * 3) for i in range(len(durations))]
	frames[0].save(path, save_all=True, append_images=frames[1:], duration=durations, loop=0, disposal=2)
	return path


@pytest.fixture
def gif_factory(tmp_path: Path):
	def make(name: str, durations: list[int], size: tuple[int, int] = (40, 30)) -> Path:
		return write_gif(tmp_path / name, durations, size)

	return make
