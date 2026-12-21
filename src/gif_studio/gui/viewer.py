"""Fast, quiet viewer for GIF, animated WebP and APNG files, with a hand-off to the workbench.

It imports only tkinter, Pillow and light GIF Studio modules, so a double-clicked GIF shows at once.
"""

from __future__ import annotations

from collections.abc import Callable
import contextlib
import gc
import os
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont

from PIL import Image, ImageTk

from gif_studio.animation import (
	VIEWABLE_SUFFIXES,
	FrameProducer,
	View,
	list_images,
	natural_key,
	normalize_delay,
	open_image,
	render_frame,
)
from gif_studio.gui.common import (
	IS_MAC,
	MOD,
	MOD_LABEL,
	enable_windows_dpi_awareness,
	keysym,
	load_window_icon,
	monitor_size,
	ui_scale,
	work_area,
)
from gif_studio.gui.theme import (
	C_ACCENT,
	C_ACCENT_BRIGHT,
	C_BORDER,
	C_FG,
	C_FG_BRIGHT,
	C_FG_DIM,
	C_RAISED,
	ui_fonts,
	wheel_steps,
)
from gif_studio.models import human_bytes, subprocess_hidden_kwargs

PHOTO_BUDGET = 128 * 1024 * 1024  # decoded frames kept for an instant, CPU-free loop
STREAM_BUDGET = 32 * 1024 * 1024  # frames decoded ahead when the loop does not fit
HUD_MS = 1600
POLL_MS = 4
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)
ZOOM_STEP = 1.25
ZOOM_RANGE = (0.02, 32.0)
BACKGROUNDS: dict[str, str] = {"dark": "#0b1010", "light": "#e4e8e8", "checker": "#3a4242"}
CHECKER_COLORS = ((0x5A, 0x63, 0x63), (0x45, 0x4D, 0x4D))
FILE_TYPES = " ".join(f"*{s}" for s in sorted(VIEWABLE_SUFFIXES))

HELP_ROWS: tuple[tuple[str, str], ...] = (
	("Space", "Play / pause"),
	(", / .", "Previous / next frame"),
	("Left / Right", "Previous / next file in the folder"),
	("Home / End", "First / last file"),
	("Wheel, + / -", "Zoom"),
	("0 / 1", "Fit to window / actual size"),
	("Drag", "Move a zoomed image"),
	("[ / ]  \\", "Slower / faster, normal speed"),
	("F, double-click", "Full screen"),
	("B", "Background: dark, checkered, light"),
	("I", "Keep the info bar shown"),
	("E", "Edit in GIF Studio"),
	(f"{MOD_LABEL}+O", "Open a file"),
	("Right-click", "Menu"),
	("Esc, Q", "Close"),
)


class GifViewer:
	"""Plays one image at a time in a bare window; the files of its folder are a keypress away."""

	def __init__(
		self,
		top: tk.Tk | tk.Toplevel,
		files: list[Path],
		index: int = 0,
		on_edit: Callable[[Path], None] | None = None,
		list_siblings: bool = True,
	) -> None:
		self.top = top
		self._on_edit = on_edit
		self._scale = ui_scale(top) if isinstance(top, tk.Tk) else max(1.0, top.winfo_fpixels("1i") / 96.0)
		# On a scaled (HiDPI) desktop an image opens at the size a browser shows it
		snapped = round(self._scale * 4) / 4
		self._base_zoom = snapped if snapped >= 1.25 else 1.0
		_, _, self._mono = ui_fonts()
		self._hud_font = tkfont.Font(root=top, family=self._mono[0], size=self._mono[1])
		self.files = list(files)
		self.index = max(0, min(index, len(self.files) - 1)) if self.files else 0
		self._list_siblings = list_siblings and len(self.files) == 1
		self.path: Path | None = None

		# Animation state
		self.n_frames: int | None = None
		self.src_size: tuple[int, int] | None = None
		self.delays: dict[int, int] = {}
		self.cur = 0
		self._cur_src: Image.Image | None = None
		self._cur_src_idx = -1
		self.playing = False
		self.speed = 1.0
		self._producer: FrameProducer | None = None
		self._cache: dict[int, ImageTk.PhotoImage] = {}
		self._cache_ok = False
		self._stream_photo: ImageTk.PhotoImage | None = None
		self._shown_photo: ImageTk.PhotoImage | None = None
		self._deadline: float | None = None
		self._tick_id: str | None = None
		self._await_id: str | None = None
		self._awaiting: int | None = None
		self._hidden = False
		self.error: str | None = None
		self.frames_shown = 0
		self._file_size: int | None = None

		# View state
		self._gen = 0
		self.view: View | None = None
		self._pos = (0.0, 0.0)  # canvas position of the drawn region
		self.zoom_mode = "auto"  # auto: shrink to fit; fit: fill the window; manual: zoom and offset below
		self.zoom = 1.0
		self._offset = (0.0, 0.0)  # manual mode: canvas position of the image's top-left corner
		self._planned_size: tuple[int, int] | None = None
		self._relayout_id: str | None = None
		self._drag: tuple[float, float, float, float] | None = None
		self.bg_mode = "dark"
		self._checker: ImageTk.PhotoImage | None = None

		# Chrome state
		self._fullscreen = False
		self._hud_pinned = False
		self._hud_id: str | None = None
		self.hud_visible = False
		self._help_shown = False
		self._closed = False

		top.title("GIF Studio")
		top.configure(bg=BACKGROUNDS["dark"])
		self._icon = load_window_icon(top)
		self.canvas = tk.Canvas(top, bg=BACKGROUNDS["dark"], highlightthickness=0, bd=0, cursor="")
		self.canvas.pack(fill="both", expand=True)
		self._img_item = self.canvas.create_image(0, 0, anchor="nw")
		self._checker_item = self.canvas.create_image(0, 0, anchor="nw", state="hidden")
		self.canvas.tag_lower(self._checker_item, self._img_item)
		self._msg_item = self.canvas.create_text(0, 0, fill=C_FG_DIM, justify="center", state="hidden")
		self._hud_bg = self.canvas.create_rectangle(0, 0, 0, 0, fill=C_RAISED, outline=C_BORDER, state="hidden")
		self._hud_text = self.canvas.create_text(
			0, 0, anchor="sw", fill=C_FG_BRIGHT, font=self._hud_font, state="hidden"
		)
		self._bar_bg = self.canvas.create_rectangle(0, 0, 0, 0, fill=C_ACCENT, outline="", state="hidden")
		self._bar_fg = self.canvas.create_rectangle(0, 0, 0, 0, fill=C_ACCENT_BRIGHT, outline="", state="hidden")
		self._menu = self._build_menu()
		self._bind()
		self.canvas.focus_set()

	# ---- Opening files ----

	def open_index(self, index: int) -> None:
		if not self.files:
			self._show_message(f"Open a GIF with {MOD_LABEL}+O.")
			return
		self.index = index % len(self.files)
		self._load(self.files[self.index])

	def _load(self, path: Path) -> None:
		self._reset_animation()
		self.path = path
		self.error = None
		try:
			im, n = open_image(path)
			with im:
				im.seek(0)
				src = im.convert("RGBA")
				delay = normalize_delay(im.info.get("duration"))
		except Exception as exc:  # a broken file can raise anything
			self.error = str(exc) or type(exc).__name__
			self.src_size = None
			self._update_title()
			hint = "  Press E to try it in GIF Studio." if self._on_edit else ""
			self._show_message(f"Cannot open {path.name}:\n{self.error}{hint}")
			return
		self.n_frames = n
		self.src_size = src.size
		self.delays = {0: delay}
		self._file_size = None
		with contextlib.suppress(OSError):
			self._file_size = path.stat().st_size
		self.cur = 0
		self._cur_src, self._cur_src_idx = src, 0
		self.zoom_mode = "auto"
		self._hide_message()
		self._size_window_once()
		self._compute_view()
		assert self.view is not None
		self._show(0, self._photo_for(0, render_frame(src, self.view)))
		if n is None or n > 1:
			self._producer = FrameProducer(path, self._lookahead())
			self._producer.start(self.view, 1 % n if n else 1, self._pass_count())
			self.playing = True
			self._deadline = time.perf_counter() + delay / 1000 / self.speed
			self._tick_id = self.top.after(max(1, round(delay / self.speed)), self._tick)
		self._update_title()
		self._flash_hud()

	def _reset_animation(self) -> None:
		for attr in ("_tick_id", "_await_id"):
			after_id = getattr(self, attr)
			if after_id is not None:
				self.top.after_cancel(after_id)
				setattr(self, attr, None)
		if self._producer is not None:
			self._producer.stop()
			self._producer = None
		self._awaiting = None
		self._cache.clear()
		self._stream_photo = None
		self._cur_src, self._cur_src_idx = None, -1
		self.playing = False
		self.n_frames = None
		self.delays = {}
		self.frames_shown = 0

	def _px(self, value: float) -> int:
		return round(value * self._scale)

	@property
	def closed(self) -> bool:
		return self._closed

	def list_siblings(self) -> None:
		"""List the folder's images after the first frame is up, so a big folder never delays it."""
		if not self._list_siblings or self.path is None or self._closed:
			return
		self._list_siblings = False
		siblings = list_images(self.path.parent)
		if self.path not in siblings:
			siblings.append(self.path)
			siblings.sort(key=lambda p: natural_key(p.name))
		self.files = siblings
		self.index = siblings.index(self.path)
		self._update_title()

	def _size_window_once(self) -> None:
		if self._planned_size is not None or self.src_size is None:
			return
		mon_w, mon_h = monitor_size(self.top)
		iw, ih = self.src_size
		s = min(self._base_zoom, mon_w * 0.9 / iw, mon_h * 0.85 / ih)
		w = max(self._px(360), round(iw * s))
		h = max(self._px(220), round(ih * s))
		self._planned_size = (w, h)
		pos = ""
		if sys.platform == "win32":
			wx, wy, ww, wh = work_area(self.top)
			pos = f"+{wx + max(0, (ww - w) // 2)}+{wy + max(0, (wh - h - self._px(40)) // 2)}"
		self.top.geometry(f"{w}x{h}{pos}")

	# ---- Frames ----

	def _n(self) -> int | None:
		n = self._producer.n_frames if self._producer is not None else None
		return n if n is not None else self.n_frames

	def _frame_bytes(self) -> int:
		out = self.view.out_size if self.view else (self.src_size or (1, 1))
		return max(1, out[0] * out[1] * 4)

	def _lookahead(self) -> int:
		return max(2, min(8, STREAM_BUDGET // (2 * self._frame_bytes())))

	def _pass_count(self) -> int | None:
		"""Frames to decode from a restart: one pass when the loop fits in memory, else forever."""
		n = self._n()
		return n if self._cache_ok and n else None

	def _update_cache_policy(self) -> None:
		n = self._n()
		ok = n is not None and n * self._frame_bytes() <= PHOTO_BUDGET
		if ok != self._cache_ok:
			self._cache_ok = ok
			self._cache.clear()
		if self._producer is not None:
			self._producer.set_lookahead(self._lookahead())

	def _photo_for(self, idx: int, disp: Image.Image) -> ImageTk.PhotoImage:
		if self._cache_ok:
			photo = ImageTk.PhotoImage(disp, master=self.canvas)
			self._cache[idx] = photo
			n = self._n()
			if n is not None and len(self._cache) >= n and self._producer is not None and self.view is not None:
				self._producer.restart(self.view, 0, 0)  # the whole loop is cached: the decoder rests
			return photo
		photo = self._stream_photo
		if photo is None or (photo.width(), photo.height()) != disp.size:
			photo = ImageTk.PhotoImage(disp, master=self.canvas)
			self._stream_photo = photo
		else:
			photo.paste(disp)
		return photo

	def _fetch(self, idx: int) -> ImageTk.PhotoImage | None:
		"""The photo for frame idx, from the cache or the decoder; None while it is still decoding."""
		cached = self._cache.get(idx)
		prod = self._producer
		if cached is not None:
			if prod is not None:
				prod.discard(idx)
			return cached
		if prod is None or self.view is None:
			return None
		frame = prod.take(idx)
		if frame is None:
			if prod.error:
				self._fail(prod.error)
			elif not prod.wants(idx):
				prod.restart(self.view, idx, self._pass_count())
			return None
		self.delays[idx] = frame.delay_ms
		disp = frame.disp if frame.gen == self.view.gen else render_frame(frame.src, self.view)
		self._cur_src, self._cur_src_idx = frame.src, idx
		return self._photo_for(idx, disp)

	def _show(self, idx: int, photo: ImageTk.PhotoImage) -> None:
		self.cur = idx
		self._shown_photo = photo
		self.frames_shown += 1
		self.canvas.itemconfigure(self._img_item, image=photo)
		self.canvas.coords(self._img_item, *self._pos)
		if self.hud_visible:
			self._draw_hud()

	def _fail(self, err: str) -> None:
		self.error = err
		self.playing = False
		self._show_message(f"Cannot play {self.path.name if self.path else 'this file'}:\n{err}")

	def _next_index(self, idx: int, step: int = 1) -> int:
		n = self._n()
		nxt = idx + step
		if n:
			return nxt % n
		return max(0, nxt)

	def _tick(self) -> None:
		self._tick_id = None
		if not self.playing or self._hidden or self._closed:
			return
		nxt = self._next_index(self.cur)
		photo = self._fetch(nxt)
		if photo is None:
			if self.playing:  # still decoding: try again soon and do not rush to catch up later
				self._deadline = None
				self._tick_id = self.top.after(POLL_MS, self._tick)
			return
		self._show(nxt, photo)
		delay = self.delays.get(nxt, 100) / 1000 / self.speed
		now = time.perf_counter()
		if self._deadline is None or now - self._deadline > delay:
			self._deadline = now
		self._deadline += delay
		self._tick_id = self.top.after(max(1, round((self._deadline - now) * 1000)), self._tick)

	def _schedule_from_now(self) -> None:
		if self._tick_id is not None:
			self.top.after_cancel(self._tick_id)
		delay = self.delays.get(self.cur, 100) / self.speed
		self._deadline = time.perf_counter() + delay / 1000
		self._tick_id = self.top.after(max(1, round(delay)), self._tick)

	def _await_frame(self, idx: int) -> None:
		"""Show frame idx as soon as the decoder has it (a paused step or a zoom without its source)."""
		self._awaiting = idx
		if self._await_id is None:
			self._poll_await()

	def _poll_await(self) -> None:
		self._await_id = None
		idx = self._awaiting
		if idx is None or self._closed:
			return
		photo = self._fetch(idx)
		if photo is not None:
			self._awaiting = None
			self._show(idx, photo)
			return
		if self.error is None:
			self._await_id = self.top.after(POLL_MS, self._poll_await)

	# ---- Playback controls ----

	def is_animated(self) -> bool:
		n = self._n()
		return self._producer is not None and (n is None or n > 1)

	def toggle_play(self) -> None:
		if not self.is_animated():
			return
		self.playing = not self.playing
		if self.playing:
			self._awaiting = None
			self._schedule_from_now()
		elif self._tick_id is not None:
			self.top.after_cancel(self._tick_id)
			self._tick_id = None
		self._flash_hud()

	def step(self, delta: int) -> None:
		if not self.is_animated():
			return
		if self.playing:
			self.toggle_play()
		target = self._next_index(self._awaiting if self._awaiting is not None else self.cur, delta)
		photo = self._fetch(target)
		if photo is not None:
			self._awaiting = None
			self._show(target, photo)
		else:
			self._await_frame(target)
		self._flash_hud()

	def change_speed(self, direction: int) -> None:
		if direction == 0:
			self.speed = 1.0
		else:
			i = min(range(len(SPEEDS)), key=lambda k: abs(SPEEDS[k] - self.speed))
			self.speed = SPEEDS[max(0, min(len(SPEEDS) - 1, i + direction))]
		self._speed_var.set(self.speed)
		if self.playing:
			self._schedule_from_now()
		self._flash_hud()

	def set_speed(self) -> None:
		self.speed = float(self._speed_var.get())
		if self.playing:
			self._schedule_from_now()
		self._flash_hud()

	def go_file(self, delta: int) -> None:
		self.list_siblings()
		if len(self.files) > 1:
			self.open_index(self.index + delta)

	def go_file_at(self, index: int) -> None:
		self.list_siblings()
		if self.files:
			self.open_index(index)

	# ---- View: zoom, pan, background ----

	def _canvas_size(self) -> tuple[int, int]:
		w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
		if (w <= 1 or h <= 1) and self._planned_size is not None:
			return self._planned_size
		return max(1, w), max(1, h)

	def effective_zoom(self) -> float:
		if self.src_size is None:
			return 1.0
		cw, ch = self._canvas_size()
		iw, ih = self.src_size
		fit = min(cw / iw, ch / ih)
		if self.zoom_mode == "auto":
			return min(self._base_zoom, fit)
		if self.zoom_mode == "fit":
			return fit
		return self.zoom

	def _compute_view(self) -> None:
		"""Work out what part of the image shows where; a new view drops frames drawn for the old one."""
		if self.src_size is None:
			return
		cw, ch = self._canvas_size()
		iw, ih = self.src_size
		s = self.effective_zoom()
		dw, dh = iw * s, ih * s
		if self.zoom_mode == "manual":
			ox, oy = self._offset
			ox = (cw - dw) / 2 if dw <= cw else max(cw - dw, min(0.0, ox))
			oy = (ch - dh) / 2 if dh <= ch else max(ch - dh, min(0.0, oy))
		else:
			ox, oy = (cw - dw) / 2, (ch - dh) / 2
		self._offset = (ox, oy)
		x0, y0 = max(0.0, ox), max(0.0, oy)
		x1, y1 = min(float(cw), ox + dw), min(float(ch), oy + dh)
		out = (max(1, round(x1 - x0)), max(1, round(y1 - y0)))
		box = ((x0 - ox) / s, (y0 - oy) / s, (x1 - ox) / s, (y1 - oy) / s)
		if s == 1.0:
			box = tuple(float(round(v)) for v in box)  # type: ignore[assignment]
		x0, y0 = round(x0), round(y0)
		old = self.view
		if old is not None and old.box == box and old.out_size == out and self._pos == (x0, y0):
			return
		self._gen += 1
		self.view = View(self._gen, box, out, s)  # type: ignore[arg-type]
		self._pos = (x0, y0)
		self._cache.clear()
		self._stream_photo = None
		self._update_cache_policy()
		if self._producer is not None:
			self._producer.set_view(self.view)
		self._draw_checker()

	def _relayout(self) -> None:
		"""Apply a zoom, pan or resize to the frame on screen at once; later frames follow."""
		self._relayout_id = None
		if self.src_size is None or self._closed:
			self._place_message()
			return
		before = self.view
		self._compute_view()
		if self.view is before or self.view is None:
			self._draw_hud_if_visible()
			return
		if self._cur_src is not None and self._cur_src_idx == self.cur:
			self._show(self.cur, self._photo_for(self.cur, render_frame(self._cur_src, self.view)))
		elif self._producer is not None and not self.playing:
			self._await_frame(self.cur)
		self._draw_hud_if_visible()

	def _queue_relayout(self) -> None:
		if self._relayout_id is None:
			self._relayout_id = self.top.after_idle(self._relayout)

	def zoom_by(self, factor: float, at: tuple[float, float] | None = None) -> None:
		if self.src_size is None:
			return
		cw, ch = self._canvas_size()
		old = self.effective_zoom()
		new = max(ZOOM_RANGE[0], min(ZOOM_RANGE[1], old * factor))
		# Snap to 100% when a step crosses it, so actual size is easy to land on
		if (old - 1.0) * (new - 1.0) < 0:
			new = 1.0
		ax, ay = at if at is not None else (cw / 2, ch / 2)
		ox, oy = self._offset
		self._offset = (ax - (ax - ox) * new / old, ay - (ay - oy) * new / old)
		self.zoom, self.zoom_mode = new, "manual"
		self._relayout()
		self._flash_hud()

	def zoom_fit(self) -> None:
		self.zoom_mode = "fit"
		self._relayout()
		self._flash_hud()

	def zoom_actual(self) -> None:
		if self.src_size is None:
			return
		cw, ch = self._canvas_size()
		iw, ih = self.src_size
		self.zoom, self.zoom_mode = 1.0, "manual"
		self._offset = ((cw - iw) / 2, (ch - ih) / 2)
		self._relayout()
		self._flash_hud()

	def cycle_background(self, mode: str | None = None) -> None:
		modes = list(BACKGROUNDS)
		self.bg_mode = mode or modes[(modes.index(self.bg_mode) + 1) % len(modes)]
		self._bg_var.set(self.bg_mode)
		color = BACKGROUNDS[self.bg_mode]
		self.canvas.configure(bg=color)
		self.top.configure(bg=color)
		self.canvas.itemconfigure(self._msg_item, fill="#3a4444" if self.bg_mode == "light" else C_FG_DIM)
		self._draw_checker()
		self._flash_hud()

	def _draw_checker(self) -> None:
		if self.bg_mode != "checker" or self.view is None:
			self.canvas.itemconfigure(self._checker_item, state="hidden")
			self._checker = None
			return
		w, h = self.view.out_size
		cell = self._px(8)
		tile = Image.new("RGB", (cell * 2, cell * 2), CHECKER_COLORS[0])
		tile.paste(CHECKER_COLORS[1], (cell, 0, cell * 2, cell))
		tile.paste(CHECKER_COLORS[1], (0, cell, cell, cell * 2))
		img = Image.new("RGB", (w, h))
		for y in range(0, h, cell * 2):
			for x in range(0, w, cell * 2):
				img.paste(tile, (x, y))
		self._checker = ImageTk.PhotoImage(img, master=self.canvas)
		self.canvas.itemconfigure(self._checker_item, image=self._checker, state="normal")
		self.canvas.coords(self._checker_item, *self._pos)

	def toggle_fullscreen(self, on: bool | None = None) -> None:
		self._fullscreen = (not self._fullscreen) if on is None else on
		self.top.attributes("-fullscreen", self._fullscreen)
		self._flash_hud()

	# ---- Info bar, messages, help ----

	def _flash_hud(self, redraw: bool = True) -> None:
		if redraw or not self.hud_visible:
			self.canvas.configure(cursor="")
			self.hud_visible = True
			self._draw_hud()
		if self._hud_id is not None:
			self.top.after_cancel(self._hud_id)
		self._hud_id = self.top.after(HUD_MS, self._hide_hud)

	def _hide_hud(self) -> None:
		self._hud_id = None
		if self._closed:
			return
		if self._hud_pinned or (self.is_animated() and not self.playing):
			return
		self.hud_visible = False
		self._hide_hud_items()
		if self._fullscreen:
			self.canvas.configure(cursor="none")

	def _hide_hud_items(self) -> None:
		for item in (self._hud_bg, self._hud_text, self._bar_bg, self._bar_fg):
			self.canvas.itemconfigure(item, state="hidden")

	def toggle_info(self) -> None:
		self._hud_pinned = not self._hud_pinned
		self._info_var.set(self._hud_pinned)
		self._flash_hud()

	def _hud_parts(self) -> list[tuple[int, str]]:
		"""Info bar fields as (rank, text); a narrow window drops the highest ranks first."""
		if self.path is None:
			return []
		parts = [(0, self.path.name)]
		if self.src_size is not None:
			parts.append((5, f"{self.src_size[0]}x{self.src_size[1]}"))
		n = self._n()
		if self.is_animated():
			parts.append((1, f"frame {self.cur + 1}/{n or '?'}"))
			if n and len(self.delays) >= n:
				parts.append((6, f"{sum(self.delays.values()) / 1000:.2f} s"))
		if self._file_size is not None:
			parts.append((7, human_bytes(self._file_size)))
		parts.append((3, f"{round(self.effective_zoom() * 100)}%"))
		if self.speed != 1.0:
			parts.append((2, f"{self.speed:g}x speed"))
		if len(self.files) > 1:
			parts.append((4, f"file {self.index + 1}/{len(self.files)}"))
		if self.is_animated() and not self.playing:
			parts.append((0, "paused"))
		parts.append((8, "F1 keys"))
		return parts

	def hud_text(self, max_width: float | None = None) -> str:
		parts = self._hud_parts()
		sep = "   "
		if max_width is None or not parts:
			return sep.join(t for _r, t in parts)
		measure = self._hud_font.measure
		while len(parts) > 2 and measure(sep.join(t for _r, t in parts)) > max_width:
			worst = max(range(len(parts)), key=lambda i: (parts[i][0], i))
			if parts[worst][0] == 0:
				break
			parts.pop(worst)
		name, rest = parts[0][1], sep.join(t for _r, t in parts[1:])
		room = max_width - measure(sep + rest if rest else "")
		if measure(name) > room:
			while len(name) > 4 and measure(name + "...") > room:
				name = name[:-1]
			name += "..."
		return sep.join([name, rest]) if rest else name

	def _draw_hud_if_visible(self) -> None:
		if self.hud_visible:
			self._draw_hud()

	def _draw_hud(self) -> None:
		if self._help_shown:
			return
		cw, ch = self._canvas_size()
		pad = self._px(8)
		text = self.hud_text(cw - 2 * pad - 12)
		if not text:
			return
		bar_h = self._px(4) if self.is_animated() else 0
		self.canvas.itemconfigure(self._hud_text, text=text, state="normal")
		self.canvas.coords(self._hud_text, pad, ch - pad - bar_h)
		bbox = self.canvas.bbox(self._hud_text)
		if bbox:
			self.canvas.coords(self._hud_bg, bbox[0] - 6, bbox[1] - 3, bbox[2] + 6, bbox[3] + 3)
			self.canvas.itemconfigure(self._hud_bg, state="normal")
		for item in (self._hud_bg, self._hud_text):
			self.canvas.tag_raise(item)
		n = self._n()
		if bar_h and n:
			frac = (self.cur + 1) / n
			self.canvas.coords(self._bar_bg, 0, ch - bar_h, cw, ch)
			self.canvas.coords(self._bar_fg, 0, ch - bar_h, cw * frac, ch)
			for item in (self._bar_bg, self._bar_fg):
				self.canvas.itemconfigure(item, state="normal")
				self.canvas.tag_raise(item)
		else:
			for item in (self._bar_bg, self._bar_fg):
				self.canvas.itemconfigure(item, state="hidden")

	def _show_message(self, text: str) -> None:
		self.canvas.itemconfigure(self._img_item, image="")
		self.canvas.itemconfigure(self._checker_item, state="hidden")
		self._shown_photo = None
		self.canvas.itemconfigure(self._msg_item, text=text, state="normal")
		self._place_message()

	def _hide_message(self) -> None:
		self.canvas.itemconfigure(self._msg_item, state="hidden")

	def _place_message(self) -> None:
		cw, ch = self._canvas_size()
		self.canvas.coords(self._msg_item, cw / 2, ch / 2)
		self.canvas.itemconfigure(self._msg_item, width=max(100, cw - self._px(40)))

	def show_help(self) -> None:
		if self._help_shown:
			self.hide_help()
			return
		self._help_shown = True
		self._hide_hud_items()
		cw, ch = self._canvas_size()
		family, size = self._mono
		# The panel shrinks its font until it fits a small window
		font = tkfont.Font(root=self.top, family=family, size=size)
		key_w = panel_w = panel_h = line_h = 0
		for s in range(size, 5, -1):
			font.configure(size=s)
			key_w = max(font.measure(k) for k, _w in HELP_ROWS) + font.measure("    ")
			panel_w = key_w + max(font.measure(w) for _k, w in HELP_ROWS)
			line_h = font.metrics("linespace") + 1
			panel_h = line_h * (len(HELP_ROWS) + 1)
			if panel_w + 56 <= cw and panel_h + 40 <= ch:
				break
		self._help_font = font
		x, y = max(16.0, (cw - panel_w) / 2), max(12.0, (ch - panel_h) / 2)
		self.canvas.create_text(x, y, anchor="nw", text="Viewer keys", fill=C_FG_BRIGHT, font=font, tags="help")
		for i, (key, what) in enumerate(HELP_ROWS, start=1):
			yy = y + i * line_h
			self.canvas.create_text(x, yy, anchor="nw", text=key, fill=C_ACCENT_BRIGHT, font=font, tags="help")
			self.canvas.create_text(x + key_w, yy, anchor="nw", text=what, fill=C_FG, font=font, tags="help")
		bbox = self.canvas.bbox("help")
		if bbox:
			bg = self.canvas.create_rectangle(
				bbox[0] - 12, bbox[1] - 8, bbox[2] + 12, bbox[3] + 8, fill=C_RAISED, outline=C_BORDER, tags="help"
			)
			self.canvas.tag_lower(bg, "help")
			self.canvas.tag_raise("help")

	def hide_help(self) -> None:
		self._help_shown = False
		self.canvas.delete("help")
		self._draw_hud_if_visible()

	def _update_title(self) -> None:
		if self.path is None:
			self.top.title("GIF Studio")
			return
		count = f" ({self.index + 1}/{len(self.files)})" if len(self.files) > 1 else ""
		self.top.title(f"{self.path.name}{count} - GIF Studio")

	# ---- Actions on the file ----

	def edit(self) -> None:
		if self.path is not None and self._on_edit is not None:
			self._on_edit(self.path)

	def choose_file(self) -> None:
		was_playing = self.playing
		if was_playing:
			self.toggle_play()
		start = str(self.path.parent) if self.path else None
		chosen = filedialog.askopenfilename(
			parent=self.top,
			title="Open Image",
			initialdir=start,
			filetypes=[("GIF and other images", FILE_TYPES), ("All files", "*.*")],
		)
		if chosen:
			self.files, self._list_siblings = [Path(chosen)], True
			self.open_index(0)
			self.list_siblings()
		elif was_playing:
			self.toggle_play()

	def copy_path(self) -> None:
		if self.path is not None:
			self.top.clipboard_clear()
			self.top.clipboard_append(str(self.path))

	def show_in_folder(self) -> None:
		if self.path is None:
			return
		if sys.platform == "win32":
			cmd = ["explorer", f"/select,{self.path}"]
		elif IS_MAC:
			cmd = ["open", "-R", str(self.path)]
		else:
			cmd = ["xdg-open", str(self.path.parent)]
		with contextlib.suppress(OSError):
			subprocess.Popen(cmd, **subprocess_hidden_kwargs())

	def close(self) -> None:
		if self._closed:
			return
		self._release()
		self.top.destroy()

	def _release(self) -> None:
		"""Drop every Tk image, font and callback here, on the UI thread.

		Tk objects freed by the garbage collector inside a decoder thread call Tcl from the wrong thread,
		which crashes it; so nothing of Tk may wait for the collector.
		"""
		self._closed = True
		# A timer left behind would fire on a dead window in the next Tk window's loop (macOS Tk crashes)
		for after_id in (self._hud_id, self._relayout_id):
			if after_id is not None:
				with contextlib.suppress(tk.TclError):
					self.top.after_cancel(after_id)
		self._hud_id = self._relayout_id = None
		self._reset_animation()
		self._on_edit = None
		self._shown_photo = self._checker = self._icon = None
		self._cur_src = None
		with contextlib.suppress(tk.TclError):  # the canvas may be gone already
			self.canvas.itemconfigure(self._img_item, image="")
		gc.collect()

	# ---- Input ----

	def _build_menu(self) -> tk.Menu:
		menu = tk.Menu(self.top, tearoff=False)
		sub_kw: dict[str, object] = {}
		if not IS_MAC and sys.platform != "win32":
			sub_kw = {"bg": C_RAISED, "fg": C_FG, "activebackground": C_ACCENT, "activeforeground": C_FG_BRIGHT}
			menu.configure(**sub_kw)  # type: ignore[arg-type]
		self._speed_var = tk.DoubleVar(master=self.top, value=1.0)
		self._bg_var = tk.StringVar(master=self.top, value=self.bg_mode)
		self._info_var = tk.BooleanVar(master=self.top, value=False)
		menu.add_command(label="Play / Pause", accelerator="Space", command=self.toggle_play)
		menu.add_command(label="Next Frame", accelerator=".", command=lambda: self.step(1))
		menu.add_command(label="Previous Frame", accelerator=",", command=lambda: self.step(-1))
		speed = tk.Menu(menu, tearoff=False, **sub_kw)  # type: ignore[arg-type]
		for s in SPEEDS:
			speed.add_radiobutton(label=f"{s:g}x", value=s, variable=self._speed_var, command=self.set_speed)
		menu.add_cascade(label="Speed", menu=speed)
		menu.add_separator()
		menu.add_command(label="Next File", accelerator="Right", command=lambda: self.go_file(1))
		menu.add_command(label="Previous File", accelerator="Left", command=lambda: self.go_file(-1))
		menu.add_separator()
		menu.add_command(label="Fit to Window", accelerator="0", command=self.zoom_fit)
		menu.add_command(label="Actual Size", accelerator="1", command=self.zoom_actual)
		menu.add_command(label="Full Screen", accelerator="F", command=self.toggle_fullscreen)
		bg = tk.Menu(menu, tearoff=False, **sub_kw)  # type: ignore[arg-type]
		for mode, label in (("dark", "Dark"), ("checker", "Checkered"), ("light", "Light")):
			bg.add_radiobutton(
				label=label, value=mode, variable=self._bg_var, command=lambda m=mode: self.cycle_background(m)
			)
		menu.add_cascade(label="Background", menu=bg)
		menu.add_checkbutton(label="Show Info", accelerator="I", variable=self._info_var, command=self.toggle_info)
		menu.add_separator()
		if self._on_edit is not None:
			menu.add_command(label="Edit in GIF Studio", accelerator="E", command=self.edit)
		menu.add_command(label="Open...", accelerator=f"{MOD_LABEL}+O", command=self.choose_file)
		menu.add_command(label="Show in Folder", command=self.show_in_folder)
		menu.add_command(label="Copy Path", command=self.copy_path)
		menu.add_separator()
		menu.add_command(label="Keyboard Shortcuts", accelerator="F1", command=self.show_help)
		menu.add_command(label="Close", accelerator="Esc", command=self.close)
		return menu

	def _bind(self) -> None:
		c, t = self.canvas, self.top
		c.bind("<Configure>", lambda _e: self._queue_relayout())
		c.bind("<Motion>", lambda _e: self._flash_hud(redraw=False))  # frames redraw it while it shows
		c.bind("<ButtonPress-1>", self._on_press)
		c.bind("<B1-Motion>", self._on_drag)
		c.bind("<ButtonRelease-1>", self._on_release)
		c.bind("<Double-Button-1>", lambda _e: self.toggle_fullscreen())
		for seq in ("<Button-3>",) + (("<Button-2>", "<Control-Button-1>") if IS_MAC else ()):
			c.bind(seq, self._popup)
		for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
			c.bind(seq, self._on_wheel)
		c.bind("<KeyPress>", self._on_key)
		c.bind(f"<{MOD}-o>", lambda _e: self.choose_file())
		c.bind(f"<{MOD}-w>", lambda _e: self.close())
		t.bind("<Unmap>", self._on_unmap, add="+")
		t.bind("<Map>", self._on_map, add="+")
		t.bind("<Destroy>", self._on_destroy, add="+")
		t.protocol("WM_DELETE_WINDOW", self.close)

	def _on_key(self, event: tk.Event[tk.Misc]) -> str | None:
		state = int(event.state)
		if state & 0x4 or (IS_MAC and state & 0x8):
			return None  # Ctrl/Cmd shortcuts have their own bindings
		ks = keysym(event)
		if self._help_shown and ks not in ("F1", "question"):
			self.hide_help()
			if ks == "Escape":
				return "break"
		actions: dict[str, Callable[[], None]] = {
			"space": self.toggle_play,
			"k": self.toggle_play,
			"period": lambda: self.step(1),
			"comma": lambda: self.step(-1),
			"Right": lambda: self.go_file(1),
			"Next": lambda: self.go_file(1),
			"n": lambda: self.go_file(1),
			"Left": lambda: self.go_file(-1),
			"Prior": lambda: self.go_file(-1),
			"BackSpace": lambda: self.go_file(-1),
			"p": lambda: self.go_file(-1),
			"Home": lambda: self.go_file_at(0),
			"End": lambda: self.go_file_at(-1),
			"plus": lambda: self.zoom_by(ZOOM_STEP),
			"equal": lambda: self.zoom_by(ZOOM_STEP),
			"KP_Add": lambda: self.zoom_by(ZOOM_STEP),
			"minus": lambda: self.zoom_by(1 / ZOOM_STEP),
			"KP_Subtract": lambda: self.zoom_by(1 / ZOOM_STEP),
			"0": self.zoom_fit,
			"1": self.zoom_actual,
			"f": self.toggle_fullscreen,
			"F11": self.toggle_fullscreen,
			"b": self.cycle_background,
			"bracketleft": lambda: self.change_speed(-1),
			"bracketright": lambda: self.change_speed(1),
			"backslash": lambda: self.change_speed(0),
			"i": self.toggle_info,
			"e": self.edit,
			"F1": self.show_help,
			"question": self.show_help,
			"h": self.show_help,
			"q": self.close,
			"Escape": self._on_escape,
		}
		action = actions.get(ks)
		if action is None and len(ks) == 1:
			action = actions.get(ks.lower())  # Caps Lock or Shift
		if action is None:
			return None
		action()
		return "break"

	def _on_escape(self) -> None:
		if self._fullscreen:
			self.toggle_fullscreen(False)
		else:
			self.close()

	def _on_press(self, event: tk.Event[tk.Misc]) -> None:
		self.canvas.focus_set()
		if self._help_shown:
			self.hide_help()
		self._drag = (float(event.x), float(event.y), *self._offset)

	def _can_pan(self) -> bool:
		if self.src_size is None:
			return False
		cw, ch = self._canvas_size()
		s = self.effective_zoom()
		return self.src_size[0] * s > cw + 0.5 or self.src_size[1] * s > ch + 0.5

	def _on_drag(self, event: tk.Event[tk.Misc]) -> None:
		if self._drag is None or not self._can_pan():
			return
		x, y, ox, oy = self._drag
		if self.zoom_mode != "manual":
			self.zoom, self.zoom_mode = self.effective_zoom(), "manual"
		self.canvas.configure(cursor="fleur")
		self._offset = (ox + event.x - x, oy + event.y - y)
		self._relayout()

	def _on_release(self, _event: tk.Event[tk.Misc]) -> None:
		self._drag = None
		self.canvas.configure(cursor="")

	def _on_wheel(self, event: tk.Event[tk.Misc]) -> str:
		steps = wheel_steps(event)
		self.zoom_by(ZOOM_STEP if steps < 0 else 1 / ZOOM_STEP, (float(event.x), float(event.y)))
		return "break"

	def _popup(self, event: tk.Event[tk.Misc]) -> None:
		self._info_var.set(self._hud_pinned)
		try:
			self._menu.tk_popup(event.x_root, event.y_root)
		finally:
			self._menu.grab_release()

	def _on_unmap(self, event: tk.Event[tk.Misc]) -> None:
		if event.widget is self.top:
			self._hidden = True  # minimised: stop drawing frames nobody sees

	def _on_map(self, event: tk.Event[tk.Misc]) -> None:
		if event.widget is self.top and self._hidden:
			self._hidden = False
			if self.playing:
				self._schedule_from_now()

	def _on_destroy(self, event: tk.Event[tk.Misc]) -> None:
		if event.widget is self.top and not self._closed:
			self._release()


def collect_files(sources: list[str]) -> tuple[list[Path], bool]:
	"""Files to view from command-line sources; True when the folder of a single file should be listed."""
	paths = [Path(s).expanduser() for s in sources]
	if len(paths) == 1 and paths[0].is_dir():
		files = list_images(paths[0]) or list_images(paths[0], recursive=True)
		return files, False
	files: list[Path] = []
	for p in paths:
		files.extend(list_images(p) if p.is_dir() else [p])
	return files, len(files) == 1


def run_viewer(sources: list[str]) -> int:
	"""Run the viewer as the app's main window; E hands the file over to the workbench."""
	if sys.platform == "win32":
		enable_windows_dpi_awareness()
	files, siblings = collect_files(sources)
	root = tk.Tk(className="gif-studio")
	root.withdraw()  # shown once sized to the first frame, so it never flashes at the wrong size
	edit_target: list[Path] = []

	def on_edit(path: Path) -> None:
		edit_target.append(path)
		viewer.close()

	viewer = GifViewer(root, files, on_edit=on_edit, list_siblings=siblings)
	viewer.open_index(0)
	if viewer._planned_size is None:
		root.geometry(f"{viewer._px(480)}x{viewer._px(300)}")
	root.deiconify()
	if os.environ.get("GIF_STUDIO_SMOKE_EXIT") == "1":
		root.update()
		ok = viewer.error is None and viewer.frames_shown > 0
		if sys.stderr is not None:  # windowed builds have none
			print(f"viewer: {'showed' if ok else 'could not show'} {viewer.path}", file=sys.stderr)
		viewer.close()
		return 0 if ok else 1
	root.after(200, viewer.list_siblings)
	root.mainloop()
	if edit_target:
		from gif_studio.gui.app import run_gui

		return run_gui(initial_source=str(edit_target[0]))
	return 0
