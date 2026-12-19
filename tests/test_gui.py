"""Drive the real Tk window: scrubbing, loop preview, and project files. Skipped without a display."""

import contextlib
import gc
from io import BytesIO
from pathlib import Path
import threading
import time
import tkinter as tk
from types import SimpleNamespace

from gui_helpers import has_display, pump
from PIL import Image
import pytest

from gif_studio.gui import app as app_mod
from gif_studio.models import ClipSpec, ProjectConfig

pytestmark = pytest.mark.skipif(not has_display(), reason="needs a display (run under xvfb-run)")


@pytest.fixture
def win(monkeypatch: pytest.MonkeyPatch):
	monkeypatch.setattr(app_mod, "load_settings", dict)
	monkeypatch.setattr(app_mod, "save_settings", lambda _s: None)
	monkeypatch.setattr(app_mod.messagebox, "askyesnocancel", _no_dialogs)  # a modal would hang the run
	w = app_mod.GifStudioWindow()
	yield w
	with contextlib.suppress(tk.TclError):  # a test may have closed it
		w.destroy()
	gc.collect()  # free Tk objects here, never inside a worker thread of the next test


def _no_dialogs(*_a, **_k) -> bool | None:
	raise AssertionError("unexpected dialog")


def load(win: app_mod.GifStudioWindow, path: Path) -> None:
	win._load_video_path(path)
	pump(win, lambda: win.video is not None and win._shown_frame is not None)


def test_scrub_storm_runs_one_decoder_and_lands_on_last_frame(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	running = peak = calls = 0
	lock = threading.Lock()
	gate = threading.Event()  # decoders wait until the storm is over, so a slow test thread cannot let each seek decode
	real = app_mod.extract_frames

	def counting(*args, **kwargs):
		nonlocal running, peak, calls
		with lock:
			running += 1
			calls += 1
			peak = max(peak, running)
		try:
			gate.wait(10)
			time.sleep(0.03)
			return real(*args, **kwargs)
		finally:
			with lock:
				running -= 1

	monkeypatch.setattr(app_mod, "extract_frames", counting)
	for frame in range(10, 110):
		win._seek_to_frame(frame)
		win.update()
	gate.set()
	pump(win, lambda: win._shown_frame == 109 and win._thumb_frame_nums[3] == 109)
	assert peak <= 2  # one preview decoder plus one filmstrip decoder
	assert calls <= 4  # per decoder: the first request and the newest; 100 seeks in between were dropped
	assert win.preview._hud_text.startswith("F 109/")


def test_cached_neighbours_paint_without_decoding(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	win._seek_to_frame(50)
	pump(win, lambda: win._thumb_frame_nums[3] == 50)
	monkeypatch.setattr(app_mod, "extract_frames", lambda *_a, **_k: pytest.fail("decoded a cached frame"))
	win._step_frame(1)
	assert win._shown_frame == 51


def _fake_loop(delay: float, calls: list[int]):
	buf = BytesIO()
	Image.new("RGB", (32, 32), "red").save(buf, "PNG")

	def render(*_a, **_k) -> list[bytes]:
		calls.append(1)
		time.sleep(delay)
		return [buf.getvalue()] * 12

	return render


def test_scrub_during_loop_render_cancels_it(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	calls: list[int] = []
	monkeypatch.setattr(app_mod, "render_loop_preview_frames", _fake_loop(0.4, calls))
	win._toggle_loop_preview(seam_only=False)
	assert win._loop_state == "building"
	win._seek_to_frame(20)
	pump(win, lambda: bool(calls))
	end = time.monotonic() + 1.0
	while time.monotonic() < end:
		win.update()
		time.sleep(0.01)
	assert win._loop_state is None
	assert str(win.play_btn.cget("text")) == "Play Loop"
	assert not win.preview._playing_loop


def test_loop_preview_reuses_render_for_unchanged_clip(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	calls: list[int] = []
	monkeypatch.setattr(app_mod, "render_loop_preview_frames", _fake_loop(0.0, calls))
	win._toggle_loop_preview(seam_only=False)
	pump(win, lambda: win._loop_state == "playing")
	win._toggle_loop_preview(seam_only=False)
	assert win._loop_state is None
	win._toggle_loop_preview(seam_only=False)
	assert win._loop_state == "playing"
	assert len(calls) == 1


def test_loop_render_shows_activity_and_playback_marks_the_timeline(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	assert not win.activity_bar.winfo_manager()  # the open finished, so its bar is gone
	monkeypatch.setattr(app_mod, "render_loop_preview_frames", _fake_loop(0.3, []))
	win._toggle_loop_preview(seam_only=False)
	assert win.activity_bar.winfo_manager() == "pack"
	assert str(win.activity_bar["mode"]) == "indeterminate"
	pump(win, lambda: win._loop_state == "playing")
	assert not win.activity_bar.winfo_manager()
	first = win.timeline.coords(win.timeline.find_withtag("loop")[-1])[0]
	pump(win, lambda: win.timeline.coords(win.timeline.find_withtag("loop")[-1])[0] != first)  # it moves
	win._toggle_loop_preview(seam_only=False)
	assert not win.timeline.find_withtag("loop")


def test_out_never_goes_before_in(win: app_mod.GifStudioWindow, numbered_mp4: Path) -> None:
	load(win, numbered_mp4)
	win.in_var.set(10)
	win.out_var.set(30)
	win._sync_clip_from_ui()
	win.out_var.set(4)  # typed or spun below In
	win._sync_clip_from_ui()
	assert (win.current_clip.start_frame, win.current_clip.end_frame, win.out_var.get()) == (10, 10, 10)
	win.out_var.set(30)
	win._sync_clip_from_ui()
	win.in_var.set(50)
	win._sync_clip_from_ui()
	assert (win.current_clip.start_frame, win.current_clip.end_frame, win.in_var.get()) == (30, 30, 30)
	win._on_timeline_marker("out", 2)  # dragged left past In
	assert (win.current_clip.end_frame, win._current_frame) == (30, 30)
	win._on_timeline_marker("in", 90)  # dragged right past Out
	assert (win.current_clip.start_frame, win._current_frame) == (30, 30)


def test_wheel_over_filmstrip_steps_frames(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	win._seek_to_frame(10)
	pic = win._thumb_slots[0][1]
	monkeypatch.setattr(win, "winfo_containing", lambda *_a: pic)  # CI's Xvfb screen may not reach the strip
	ev = SimpleNamespace(x_root=0, y_root=0, num=5, delta=0, state=0)
	win._route_wheel(ev)  # pyright: ignore[reportArgumentType]
	assert win._current_frame == 11
	ev.state = 0x1  # Shift
	win._route_wheel(ev)  # pyright: ignore[reportArgumentType]
	assert win._current_frame == 21


def test_project_save_load_and_missing_video(win: app_mod.GifStudioWindow, numbered_mp4: Path, tmp_path: Path) -> None:
	load(win, numbered_mp4)
	win.in_var.set(10)
	win.out_var.set(40)
	win._sync_clip_from_ui()
	win._new_clip()
	assert win._dirty
	proj = tmp_path / "p.gifstudio.json"
	assert win._write_project(proj)
	assert not win._dirty
	assert win.title().startswith("p.gifstudio.json")

	cfg = ProjectConfig.load(proj)
	assert (cfg.clips[0].start_frame, cfg.clips[0].end_frame) == (10, 40)
	assert len({c.name for c in cfg.clips}) == 2

	cfg.source_path = str(tmp_path / "gone.mp4")
	cfg.save(proj)
	win._load_project_file(proj)
	assert win.video is None
	assert len(win.config_obj.clips) == 2
	assert "not found" in win.status_var.get()


def test_slow_open_does_not_replace_a_newer_video(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, sample_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	real = app_mod.probe_video
	gate = threading.Event()
	slow: list[threading.Thread] = []

	def slow_for_first(path: Path, source_url: str = ""):
		if path == numbered_mp4:
			slow.append(threading.current_thread())
			gate.wait(10)
		return real(path, source_url=source_url)

	monkeypatch.setattr(app_mod, "probe_video", slow_for_first)
	win._load_video_path(numbered_mp4)
	win._load_video_path(sample_mp4)
	pump(win, lambda: win.video is not None and bool(slow))
	gate.set()
	slow[0].join(10)  # its result is now queued
	pump(win, win._ui_queue.empty)
	assert win.video is not None and win.video.path == sample_mp4


def test_opening_another_video_asks_before_dropping_unsaved_clips(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, sample_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	win._new_clip()
	assert win._dirty
	asked: list[str] = []
	monkeypatch.setattr(app_mod.messagebox, "askyesnocancel", lambda _t, msg, **_k: asked.append(msg))  # Cancel
	win._load_video_path(sample_mp4)
	assert asked and win.video is not None and win.video.path == numbered_mp4
	assert len(win.config_obj.clips) == 2


def test_quit_during_export_waits_for_it_to_clean_up(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	load(win, numbered_mp4)
	events: list[str] = []

	def fake_export(_video, _cfg, **kwargs):
		cancel_event = kwargs["cancel_event"]
		assert cancel_event is not None and cancel_event.wait(10)
		time.sleep(0.3)  # the ffmpeg step that was running when the user quit
		events.append("export removed its temp folder")
		return []

	real_destroy = win.destroy
	monkeypatch.setattr(app_mod, "run_batch_export", fake_export)
	monkeypatch.setattr(app_mod.messagebox, "askokcancel", lambda *_a, **_k: True)
	monkeypatch.setattr(win, "destroy", lambda: (events.append("window closed"), real_destroy()))
	win._start_batch_export()
	assert win._export_cancel is not None
	win._on_close()
	end = time.monotonic() + 10
	while "window closed" not in events:
		assert time.monotonic() < end, "window never closed"
		win.update()
		time.sleep(0.01)
	assert events == ["export removed its temp folder", "window closed"]


def test_export_progress_shows_in_the_status_bar(
	win: app_mod.GifStudioWindow, numbered_mp4: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.setattr(app_mod, "first_visible_frame", lambda _info: 0)  # the real check can land mid-test
	load(win, numbered_mp4)
	gate = threading.Event()

	def fake_export(_video, _cfg, **kwargs):
		kwargs["on_progress"](1, 4, "Assembling master: clip")
		assert gate.wait(10)
		return []

	monkeypatch.setattr(app_mod, "run_batch_export", fake_export)
	win._start_batch_export()
	assert str(win.activity_bar["mode"]) == "indeterminate"
	assert str(win.export_panel.progress["mode"]) == "indeterminate"  # nothing done yet
	pump(win, lambda: "(1/4 done)" in win.status_var.get())
	assert win.activity_bar.winfo_manager() == "pack"
	assert float(win.export_panel.progress["value"]) == 25.0
	clip = (win.current_clip.start_frame, win.current_clip.end_frame)
	win._apply_black_intro(win._load_seq, 3, clip[1])  # a late black-intro result must not move the exported clip
	assert (win.current_clip.start_frame, win.current_clip.end_frame) == clip
	assert "(1/4 done)" in win.status_var.get()
	gate.set()
	pump(win, lambda: win._export_cancel is None)
	assert not win.activity_bar.winfo_manager()


def test_new_clip_names_stay_unique_after_removal(win: app_mod.GifStudioWindow, numbered_mp4: Path) -> None:
	load(win, numbered_mp4)
	win._new_clip()
	win._new_clip()
	win._selected_queue_idx = 0
	win._remove_selected_clip()
	win._new_clip()
	names = [c.clean_name() for c in win.config_obj.clips]
	assert len(names) == len(set(names)), names


def test_open_path_dispatches_projects_and_links(
	win: app_mod.GifStudioWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	seen: list[str] = []
	monkeypatch.setattr(win, "_start_fetch", lambda url, **_k: seen.append(f"fetch {url}"))
	monkeypatch.setattr(win, "_load_project_file", lambda p: seen.append(f"project {p.name}"))
	monkeypatch.setattr(win, "_load_video_path", lambda p, **_k: seen.append(f"video {p.name}"))
	win._open_path("https://youtu.be/abc")
	win._open_path(str(tmp_path / "x.gifstudio.json"))
	win._open_path("file:///tmp/some%20clip.mp4")
	assert seen == ["fetch https://youtu.be/abc", "project x.gifstudio.json", "video some clip.mp4"]


def test_clip_spec_equality_drives_loop_cache() -> None:
	assert ClipSpec(start_frame=1) == ClipSpec(start_frame=1)
	assert ClipSpec(start_frame=1) != ClipSpec(start_frame=2)


def test_viewer_opened_from_the_workbench_hands_its_file_over(win: app_mod.GifStudioWindow, gif_factory) -> None:
	path = gif_factory("x.gif", [40] * 6, size=(64, 48))
	win._open_viewer([path], list_siblings=False)
	viewer = win._viewers[-1]
	assert viewer.frames_shown >= 1 and viewer.error is None
	viewer.edit()
	pump(win, lambda: win.video is not None and win.video.path == path.resolve())
	assert viewer.closed
	assert win.video is not None and win.video.frame_count == 6


def test_view_exported_files(win: app_mod.GifStudioWindow, gif_factory, tmp_path: Path) -> None:
	out = tmp_path / "out"
	win.export_panel.set_output_dir(out)
	win._view_output_dir()
	assert "No GIF or WebP files" in win.status_var.get()
	(out / "discord-pfp").mkdir(parents=True)
	gif = gif_factory("x.gif", [40, 40])
	gif.rename(out / "discord-pfp" / "x.gif")
	win._view_output_dir()
	assert win._viewers[-1].files == [out / "discord-pfp" / "x.gif"]
	win._viewers[-1].close()
