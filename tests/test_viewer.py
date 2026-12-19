"""Drive the real viewer window: timing, caching, stepping, zoom, files and the hand-off. Skipped without a display."""

import contextlib
import gc
import itertools
import os
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
from types import SimpleNamespace

from gui_helpers import has_display, pump, run_for
from PIL import ImageTk
import pytest

from gif_studio.gui import viewer as viewer_mod
from gif_studio.gui.viewer import GifViewer

pytestmark = pytest.mark.skipif(not has_display(), reason="needs a display (run under xvfb-run)")


@pytest.fixture
def root():
	r = tk.Tk(className="gif-studio")
	yield r
	with contextlib.suppress(tk.TclError):  # a test may have closed it
		r.update()  # macOS Tk 9: a root destroyed before any update() crashes the next root's update()
		r.destroy()
	gc.collect()  # free Tk objects here, never inside a decoder thread of the next test


def open_viewer(root: tk.Tk, files: list[Path], **kwargs) -> GifViewer:
	v = GifViewer(root, files, **kwargs)
	v.open_index(0)
	root.update()
	return v


def shown_grey(v: GifViewer) -> int:
	"""Red channel of the top-left pixel on screen; the test GIFs paint frame N in grey N*20."""
	photo = v._shown_photo
	assert photo is not None
	pixel = v.top.tk.splitlist(v.top.tk.call(str(photo), "get", 0, 0))
	return int(pixel[0])


def record_frames(root: tk.Tk, v: GifViewer, count: int, timeout: float = 10.0) -> list[tuple[int, float]]:
	"""Every frame the viewer draws, with its time; polling v.cur would miss frames one update() runs together."""
	seen = [(v.cur, time.monotonic())]
	show = v._show

	def spy(idx: int, photo: ImageTk.PhotoImage) -> None:
		show(idx, photo)
		seen.append((idx, time.monotonic()))

	v._show = spy  # pyright: ignore[reportAttributeAccessIssue]
	try:
		end = time.monotonic() + timeout
		while len(seen) < count:
			assert time.monotonic() < end, f"playback stalled at {seen}"
			root.update()
			time.sleep(0.001)
	finally:
		del v._show  # no reference cycle may outlive the test
	return seen[:count]


def test_first_frame_is_up_before_the_event_loop(root: tk.Tk, gif_factory) -> None:
	v = GifViewer(root, [gif_factory("a.gif", [60] * 5)])
	v.open_index(0)
	assert v.frames_shown == 1 and v.error is None
	assert v.canvas.itemcget(v._img_item, "image")


def test_playback_follows_each_frame_delay(root: tk.Tk, gif_factory) -> None:
	v = open_viewer(root, [gif_factory("a.gif", [100, 20, 200, 80])])  # one loop: 400 ms
	seen = record_frames(root, v, 12)
	order = [i for i, _t in seen]
	assert all((b - a) % 4 == 1 for a, b in itertools.pairwise(order)), order
	first = order.index(1)
	loops = seen[first + 8][1] - seen[first][1]  # frame 1 to frame 1, two loops later
	assert 0.68 < loops < 1.0, loops
	gap = seen[first + 2][1] - seen[first + 1][1]  # frame 2 stays 200 ms; 20 ms delays are not raised to 100 ms
	assert 0.15 < gap < 0.32, gap


def test_cached_loop_leaves_the_decoder_idle(root: tk.Tk, gif_factory) -> None:
	v = open_viewer(root, [gif_factory("a.gif", [20] * 10)])
	pump(root, lambda: len(v._cache) == 10)
	run_for(root, 0.1)
	assert v._producer is not None and v._producer.idle()
	seen = record_frames(root, v, 12)
	assert len({i for i, _t in seen}) == 10


def test_a_loop_too_big_for_memory_streams(root: tk.Tk, gif_factory, monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(viewer_mod, "PHOTO_BUDGET", 1)
	v = open_viewer(root, [gif_factory("a.gif", [20] * 6)])
	order = [i for i, _t in record_frames(root, v, 14)]
	assert all((b - a) % 6 == 1 for a, b in itertools.pairwise(order)), order  # no frame skipped
	assert not v._cache
	assert shown_grey(v) == order[-1] * 20


def test_pause_and_step_frames(root: tk.Tk, gif_factory, monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(viewer_mod, "PHOTO_BUDGET", 1)  # stepping back must re-decode
	v = open_viewer(root, [gif_factory("a.gif", [40] * 5)])
	v.toggle_play()
	cur = v.cur
	run_for(root, 0.2)
	assert not v.playing and v.cur == cur
	v.step(1)
	pump(root, lambda: v.cur == (cur + 1) % 5)
	v.step(-1)
	v.step(-1)
	pump(root, lambda: v.cur == (cur - 1) % 5)
	assert shown_grey(v) == (cur - 1) % 5 * 20
	assert "paused" in v.hud_text()


def test_keys_from_tk8_and_tk9_builds(root: tk.Tk, gif_factory) -> None:
	v = open_viewer(root, [gif_factory("a.gif", [40] * 5)])

	def press(ks: str) -> None:
		v._on_key(SimpleNamespace(keysym=ks, state=0))  # pyright: ignore[reportArgumentType]

	press("]")  # Tk 9 gives the character
	press("bracketright")  # Tk 8.6 gives the name
	assert v.speed == 1.5
	press("\\")
	assert v.speed == 1.0
	press("space")
	assert not v.playing
	press("I")  # Caps Lock
	assert v._hud_pinned


def test_zoom_pan_and_fit(root: tk.Tk, gif_factory) -> None:
	v = open_viewer(root, [gif_factory("big.gif", [50] * 3, size=(800, 600))])
	root.geometry("400x300")
	pump(root, lambda: v.canvas.winfo_width() == 400 and v.canvas.winfo_height() == 300)
	run_for(root, 0.05)
	assert abs(v.effective_zoom() - 0.5) < 0.01
	assert v.view is not None and v.view.out_size == (400, 300)
	v.zoom_actual()
	assert v.effective_zoom() == 1.0 and v.view.out_size == (400, 300)
	v._on_press(SimpleNamespace(x=10, y=10))  # pyright: ignore[reportArgumentType]
	v._on_drag(SimpleNamespace(x=2000, y=2000))  # pyright: ignore[reportArgumentType]
	assert v._offset == (0.0, 0.0)  # the image edge stops at the window edge
	v._on_drag(SimpleNamespace(x=-2000, y=-2000))  # pyright: ignore[reportArgumentType]
	assert v._offset == (-400.0, -300.0)
	v._on_release(SimpleNamespace())  # pyright: ignore[reportArgumentType]
	# The wheel zooms about the cursor: the image point under it stays put
	at = (100.0, 80.0)
	before = ((at[0] - v._offset[0]) / v.effective_zoom(), (at[1] - v._offset[1]) / v.effective_zoom())
	v.zoom_by(1.25, at)
	after = ((at[0] - v._offset[0]) / v.effective_zoom(), (at[1] - v._offset[1]) / v.effective_zoom())
	assert abs(before[0] - after[0]) < 1 and abs(before[1] - after[1]) < 1
	v.zoom_fit()
	assert abs(v.effective_zoom() - 0.5) < 0.01


def test_scaled_desktop_opens_small_images_at_browser_size(gif_factory, monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setenv("GIF_STUDIO_SCALE", "2")
	r = tk.Tk(className="gif-studio")
	scaling = r.tk.call("tk", "scaling")  # Tk keeps it per display, so later tests would inherit 200%
	try:
		v = open_viewer(r, [gif_factory("small.gif", [50] * 3, size=(64, 48))])
		run_for(r, 0.05)
		assert v.effective_zoom() == 2.0  # as a browser shows it on a 200% desktop
		v.zoom_actual()
		assert v.effective_zoom() == 1.0  # 1 still means one image pixel per screen pixel
	finally:
		with contextlib.suppress(tk.TclError):
			r.tk.call("tk", "scaling", scaling)
			r.destroy()
		gc.collect()


def test_next_and_previous_file_in_the_folder(root: tk.Tk, gif_factory, tmp_path: Path) -> None:
	a = gif_factory("clip-1.gif", [40, 40])
	b = gif_factory("clip-2.gif", [40])
	c = gif_factory("clip-10.gif", [40, 40, 40])
	(tmp_path / "notes.txt").write_text("not an image")
	v = open_viewer(root, [b])
	v.list_siblings()
	assert root.title() == "clip-2.gif (2/3) - GIF Studio"
	v.go_file(1)
	assert v.path == c and v.n_frames == 3
	v.go_file(1)
	assert v.path == a  # wraps round
	v.go_file(-1)
	assert v.path == c
	v.go_file_at(0)
	assert v.path == a


def test_unreadable_file_shows_a_message(root: tk.Tk, tmp_path: Path) -> None:
	bad = tmp_path / "bad.gif"
	bad.write_bytes(b"")
	edits: list[Path] = []
	v = open_viewer(root, [bad], on_edit=edits.append)
	assert v.error is not None
	assert "Cannot open bad.gif" in v.canvas.itemcget(v._msg_item, "text")
	v.edit()
	assert edits == [bad]


def test_minimised_viewer_draws_nothing(root: tk.Tk, gif_factory) -> None:
	v = open_viewer(root, [gif_factory("a.gif", [20] * 4)])
	v._on_unmap(SimpleNamespace(widget=root))  # pyright: ignore[reportArgumentType]
	shown = v.frames_shown
	run_for(root, 0.2)
	assert v.frames_shown == shown
	v._on_map(SimpleNamespace(widget=root))  # pyright: ignore[reportArgumentType]
	run_for(root, 0.2)
	assert v.frames_shown > shown


def test_help_and_info_bar_fit_a_small_window(root: tk.Tk, gif_factory) -> None:
	name = "a-very-long-file-name-that-does-not-fit-in-the-info-bar.gif"
	v = open_viewer(root, [gif_factory(name, [40, 40])])
	root.geometry("360x220")
	pump(root, lambda: v.canvas.winfo_width() == 360)
	v.show_help()
	x0, y0, x1, y1 = v.canvas.bbox("help")
	assert x0 >= 0 and y0 >= 0 and x1 <= 360 and y1 <= 220
	v.hide_help()
	v._flash_hud()
	assert v.canvas.bbox(v._hud_text)[2] <= 360
	assert "frame" in v.canvas.itemcget(v._hud_text, "text")  # the name is cut, never the frame number


def test_smoke_exit_reports_the_first_frame(gif_factory, tmp_path: Path) -> None:
	env = {**os.environ, "GIF_STUDIO_SMOKE_EXIT": "1"}
	good = gif_factory("a.gif", [40, 40])
	bad = tmp_path / "bad.gif"
	bad.write_bytes(b"GIF89a")
	run = [sys.executable, "-m", "gif_studio"]
	assert subprocess.run([*run, str(good)], env=env, capture_output=True, timeout=60, check=False).returncode == 0
	assert subprocess.run([*run, str(bad)], env=env, capture_output=True, timeout=60, check=False).returncode == 1


def test_destroyed_window_leaves_no_timers(gif_factory) -> None:
	r = tk.Tk(className="gif-studio")
	v = open_viewer(r, [gif_factory("a.gif", [40] * 4)])
	v._flash_hud()
	v.zoom_by(1.25)  # queues a relayout
	r.destroy()  # from outside, as when the workbench quits with a viewer open
	assert v.closed
	assert not r.tk.call("after", "info")  # nothing left to fire inside the next window's loop
	gc.collect()


def test_closed_viewer_is_freed_without_the_garbage_collector(gif_factory) -> None:
	"""Tk objects the collector frees inside a decoder thread crash Tcl, so a viewer must hold no cycles."""
	import weakref

	root = tk.Tk(className="gif-studio")
	edits: list[Path] = []
	v = open_viewer(root, [gif_factory("a.gif", [20] * 8)], on_edit=edits.append)
	run_for(root, 0.2)
	v.show_help()
	v.cycle_background("checker")
	ref = weakref.ref(v)
	gc.disable()
	try:
		v.close()  # destroys the window too
		del v
		assert ref() is None
	finally:
		gc.enable()
