"""Tests for the Tk-free GUI helpers, project files, and CLI error handling."""

from pathlib import Path
import threading
import time

import pytest

from gif_studio.__main__ import main
from gif_studio.gui.worker import LatestJobRunner, LruCache
from gif_studio.models import DitherMode, ProjectConfig
from gif_studio.probe import MediaToolError, download_url


def test_latest_job_runner_is_single_flight_and_last_wins() -> None:
	delivered: list[int] = []
	running = 0
	peak = 0
	lock = threading.Lock()
	done = threading.Event()
	gate = threading.Event()  # holds the first job until every request is in, so load cannot drain the queue early

	def make_job(n: int):
		def job() -> int:
			nonlocal running, peak
			with lock:
				running += 1
				peak = max(peak, running)
			gate.wait(5)
			time.sleep(0.002)
			with lock:
				running -= 1
			return n

		return job

	def on_done(n: int) -> None:
		delivered.append(n)
		if n == 199:
			done.set()

	runner = LatestJobRunner(lambda fn: fn())
	for n in range(200):
		runner.submit(make_job(n), on_done)
	gate.set()
	assert done.wait(5)
	assert peak == 1
	assert delivered[-1] == 199
	assert len(delivered) <= 2  # the running job and the newest; the 198 queued in between were replaced


def test_latest_job_runner_reports_errors() -> None:
	errors: list[Exception] = []
	got = threading.Event()

	def boom() -> None:
		raise ValueError("bad frame")

	runner = LatestJobRunner(lambda fn: fn())
	runner.submit(boom, lambda _r: None, lambda e: (errors.append(e), got.set()))
	assert got.wait(5)
	assert str(errors[0]) == "bad frame"


def test_lru_cache_evicts_least_recent() -> None:
	cache: LruCache[int, str] = LruCache(2)
	cache.put(1, "a")
	cache.put(2, "b")
	assert cache.get(1) == "a"
	cache.put(3, "c")
	assert cache.get(2) is None
	assert cache.get(1) == "a"
	assert cache.get(3) == "c"


def test_project_finds_moved_video_next_to_it(tmp_path: Path) -> None:
	video = tmp_path / "moved" / "clip.mp4"
	video.parent.mkdir()
	video.write_bytes(b"x")
	proj = video.parent / "p.gifstudio.json"
	ProjectConfig(source_path="/old/place/clip.mp4").save(proj)
	assert ProjectConfig.load(proj).source_path == str(video.resolve())
	ProjectConfig(source_path="C:\\Users\\me\\Videos\\clip.mp4").save(proj)  # saved on Windows
	assert ProjectConfig.load(proj).source_path == str(video.resolve())


def test_export_settings_roundtrip_and_validation() -> None:
	cfg = ProjectConfig(enabled_presets=["webp"], matrix_widths=[300], dither=DitherMode.BAYER4, workers=3)
	other = ProjectConfig()
	other.apply_export_settings(cfg.export_settings())
	assert other.export_settings() == cfg.export_settings()
	other.apply_export_settings({"dither": "not-a-dither", "workers": 99})
	assert other.dither == DitherMode.BAYER4  # bad data is ignored as a whole


@pytest.mark.parametrize("url", ["-o/tmp/evil", "file:///etc/passwd", "ftp://example.com/v.mp4"])
def test_download_url_rejects_non_http_links(url: str) -> None:
	with pytest.raises(MediaToolError, match="http"):
		download_url(url)


def test_cli_reports_unreadable_project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
	bad = tmp_path / "bad.gifstudio.json"
	bad.write_text("{not json", encoding="utf-8")
	assert main(["--project", str(bad), "--export"]) == 1
	assert "cannot read project" in capsys.readouterr().err
	bad.write_text('{"clips": [{"loop_mode": "spiral"}]}', encoding="utf-8")
	assert main([str(bad), "--export"]) == 1
