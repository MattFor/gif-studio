"""Tk-free parts of the viewer: delays, file lists, view rendering and the decoder thread."""

from pathlib import Path
import subprocess
import sys
import time

from PIL import GifImagePlugin, Image
import pytest

from gif_studio import __main__ as cli
from gif_studio.animation import (
	FrameProducer,
	View,
	is_viewable,
	list_images,
	natural_key,
	normalize_delay,
	open_image,
	render_frame,
)


def test_short_delays_play_at_browser_speed() -> None:
	assert [normalize_delay(v) for v in (None, 0, 10, 20, "40", "x")] == [100, 100, 100, 20, 40, 100]


def test_natural_order_and_listing(tmp_path: Path) -> None:
	for name in ("clip-10.gif", "Clip-2.gif", "clip-1.webp", "notes.txt", "x.mp4"):
		(tmp_path / name).write_bytes(b"")
	sub = tmp_path / "discord-pfp"
	sub.mkdir()
	(sub / "a.gif").write_bytes(b"")
	assert [p.name for p in list_images(tmp_path)] == ["clip-1.webp", "Clip-2.gif", "clip-10.gif"]
	assert [p.name for p in list_images(tmp_path, recursive=True)][-1] == "a.gif"
	assert natural_key("a2") < natural_key("a10")
	assert natural_key("5²5") == ["", 5, "²", 5, ""]
	assert is_viewable(tmp_path) and is_viewable(tmp_path / "clip-10.gif")
	assert not is_viewable(tmp_path / "x.mp4") and not is_viewable(tmp_path / "gone.gif")


def test_render_frame_crops_and_scales() -> None:
	src = Image.new("RGBA", (100, 50), "red")
	assert render_frame(src, View(1, (0.0, 0.0, 100.0, 50.0), (100, 50), 1.0)) is src
	half = render_frame(src, View(2, (0.0, 0.0, 100.0, 50.0), (50, 25), 0.5))
	assert half.size == (50, 25)
	zoomed = render_frame(src, View(3, (10.0, 10.0, 30.0, 20.0), (80, 40), 4.0))
	assert zoomed.size == (80, 40)


def _drain(prod: FrameProducer, indices: list[int], timeout: float = 10.0) -> list[tuple[int, int]]:
	got: list[tuple[int, int]] = []
	end = time.monotonic() + timeout
	for idx in indices:
		while (frame := prod.take(idx)) is None:
			assert time.monotonic() < end, f"frame {idx} never came"
			time.sleep(0.002)
		got.append((frame.index, frame.src.getpixel((0, 0))[0]))  # type: ignore[index]
	return got


def test_producer_decodes_in_order_with_delays(gif_factory) -> None:
	path = gif_factory("a.gif", [0, 20, 50, 70, 90])
	prod = FrameProducer(path, lookahead=2)
	view = View(1, (0.0, 0.0, 40.0, 30.0), (40, 30), 1.0)
	prod.start(view, 0, None)
	try:
		got = _drain(prod, [0, 1, 2, 3, 4, 0, 1])
		assert [i for i, _ in got] == [0, 1, 2, 3, 4, 0, 1]  # loops forever
		assert [g for _, g in got[:5]] == [0, 20, 40, 60, 80]
		assert prod.n_frames == 5
		prod.restart(view, 3, 2)
		assert prod.wants(3) and not prod.wants(0)
		assert _drain(prod, [3, 4]) == [(3, 60), (4, 80)]
		time.sleep(0.05)
		assert prod.idle() and not prod.wants(0)  # stops after its count: a cached loop costs no CPU
	finally:
		prod.stop()


def test_producer_delays_and_truncated_file(gif_factory, tmp_path: Path) -> None:
	path = gif_factory("b.gif", [0, 30, 40, 50, 60, 70], size=(64, 48))
	data = path.read_bytes()
	cut = tmp_path / "cut.gif"
	cut.write_bytes(data[: len(data) * 2 // 3])
	prod = FrameProducer(cut, lookahead=3)
	prod.start(View(1, (0.0, 0.0, 64.0, 48.0), (64, 48), 1.0), 0, None)
	try:
		end = time.monotonic() + 10
		seen: list[int] = []
		idx = 0
		while len(seen) < 12:
			assert time.monotonic() < end
			frame = prod.take(idx)
			if frame is None:
				n = prod.n_frames
				if n and idx >= n:
					idx = 0
				elif not prod.wants(idx):
					prod.restart(View(1, (0.0, 0.0, 64.0, 48.0), (64, 48), 1.0), idx, None)
				time.sleep(0.002)
				continue
			seen.append(frame.index)
			idx = frame.index + 1
		n = prod.n_frames
		assert prod.error is None and n is not None and 1 < n < 6
		assert set(seen) == set(range(n)) and 0 in seen[1:]  # it loops over the frames the file still holds
	finally:
		prod.stop()


def test_producer_reports_unreadable_file(tmp_path: Path) -> None:
	bad = tmp_path / "bad.gif"
	bad.write_bytes(b"GIF89a\x01\x00")
	prod = FrameProducer(bad)
	prod.start(View(1, (0.0, 0.0, 1.0, 1.0), (1, 1), 1.0), 0, None)
	end = time.monotonic() + 5
	while prod.error is None:
		assert time.monotonic() < end
		time.sleep(0.01)
	prod.stop()


def test_huge_or_disguised_image_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	path = tmp_path / "a.png"
	Image.new("RGB", (40, 40)).save(path)
	with monkeypatch.context() as m:
		m.setattr(Image, "MAX_IMAGE_PIXELS", 100)
		with pytest.raises(ValueError, match="too large"):
			open_image(path)
	Image.new("RGB", (4, 4)).save(path, "TIFF")
	with pytest.raises(OSError):
		open_image(path)


@pytest.mark.parametrize("bad_frame", [0, 2])
def test_producer_survives_any_decoder_error(gif_factory, monkeypatch: pytest.MonkeyPatch, bad_frame: int) -> None:
	path = gif_factory("a.gif", [40, 40, 40, 40])
	seek = GifImagePlugin.GifImageFile.seek

	def broken(im: GifImagePlugin.GifImageFile, frame: int) -> None:
		if frame == bad_frame:
			raise IndexError("broken frame")
		seek(im, frame)

	monkeypatch.setattr(GifImagePlugin.GifImageFile, "seek", broken)
	monkeypatch.setattr(GifImagePlugin.GifImageFile, "n_frames", 4)
	prod = FrameProducer(path)
	prod.start(View(1, (0.0, 0.0, 40.0, 30.0), (40, 30), 1.0), 0, None)
	try:
		end = time.monotonic() + 5
		while prod.error is None and prod.n_frames != 2:
			assert time.monotonic() < end
			time.sleep(0.01)
		assert prod.error == ("broken frame" if bad_frame == 0 else None)
	finally:
		prod.stop()


def test_cli_sends_images_to_the_viewer_and_videos_to_the_workbench(
	gif_factory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from gif_studio.gui import app, viewer

	calls: list[tuple[str, object]] = []
	monkeypatch.setattr(viewer, "run_viewer", lambda sources: calls.append(("view", sources)) or 0)
	monkeypatch.setattr(app, "run_gui", lambda **kw: calls.append(("edit", kw.get("initial_source"))) or 0)
	gif = str(gif_factory("a.gif", [40, 40]))
	video = tmp_path / "v.mp4"
	video.write_bytes(b"")
	cli.main([gif])
	cli.main([gif, str(tmp_path)])
	cli.main(["--edit", gif])
	cli.main([str(video)])
	cli.main(["https://youtu.be/abc"])
	cli.main(["--view"])
	assert calls == [
		("view", [gif]),
		("view", [gif, str(tmp_path)]),
		("edit", gif),
		("edit", str(video)),
		("edit", "https://youtu.be/abc"),
		("view", []),
	]


def test_viewer_imports_stay_light() -> None:
	code = (
		"import sys; import gif_studio.__main__; import gif_studio.gui.viewer; "
		"print(sorted(m for m in sys.modules if m.startswith('gif_studio')))"
	)
	out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
	for heavy in ("gif_studio.gui.app", "gif_studio.pipeline", "gif_studio.probe", "gif_studio.presets"):
		assert heavy not in out, out
