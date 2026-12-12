"""Frame-accurate Tkinter Canvas timeline scrubber with range, cutouts, and Frame-0 marker."""

from __future__ import annotations

from collections.abc import Callable
import tkinter as tk

from gif_studio.gui.theme import (
	C_ACCENT,
	C_ACCENT_BRIGHT,
	C_BASE,
	C_BORDER,
	C_CUTOUT,
	C_FG_BRIGHT,
	C_FRAME0,
	C_LOOP,
	C_RAISED,
	wheel_steps,
)
from gif_studio.models import ClipSpec

HANDLE_GRAB_PX = 6


class TimelineBar(tk.Canvas):
	"""Interactive horizontal frame scrubber showing clip range, exclusions, and Frame 0.

	Click or drag to seek; drag an In/Out edge to move it; the wheel steps frames (Shift: 10).
	"""

	def __init__(
		self,
		master: tk.Misc,
		on_seek: Callable[[int], None],
		on_marker: Callable[[str, int], None] | None = None,
	) -> None:
		super().__init__(
			master,
			bg=C_BASE,
			height=38,
			highlightthickness=1,
			highlightbackground=C_BORDER,
			bd=0,
		)
		self._on_seek = on_seek
		self._on_marker = on_marker
		self._drag_kind: str | None = None
		self._drag_bounds: tuple[int, int] | None = None
		self._loop_frame: int | None = None
		self._total_frames = 1
		self._current_frame = 0
		self._clip = ClipSpec()
		self._zoom_clip = False
		self._pending_cut_start: int | None = None

		self.bind("<Configure>", lambda _e: self.redraw())
		self.bind("<Button-1>", self._on_press)
		self.bind("<B1-Motion>", self._on_motion)
		self.bind("<ButtonRelease-1>", self._on_release)
		self.bind("<Motion>", self._on_hover)
		for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
			self.bind(seq, self._on_wheel)

	def configure_state(
		self,
		total_frames: int,
		current_frame: int,
		clip: ClipSpec,
		zoom_clip: bool = False,
		pending_cut_start: int | None = None,
	) -> None:
		self._total_frames = max(1, total_frames)
		self._current_frame = max(0, min(current_frame, self._total_frames - 1))
		self._clip = clip
		self._zoom_clip = zoom_clip
		self._pending_cut_start = pending_cut_start
		self.redraw()

	def set_loop_marker(self, frame: int | None) -> None:
		"""Mark the source frame the playing loop shows, or hide the mark with None."""
		self._loop_frame = frame
		self.delete("loop")
		self._draw_loop_marker()

	def _draw_loop_marker(self) -> None:
		if self._loop_frame is None:
			return
		w = float(max(1, self.winfo_width()))
		h = float(max(1, self.winfo_height()))
		x0 = self._frame_to_x(min(self._clip.start_frame, self._clip.end_frame), w)
		xp = self._frame_to_x(self._loop_frame, w)
		self.create_rectangle(x0, h - 13, max(x0 + 1, xp), h - 10, fill=C_LOOP, outline="", tags="loop")
		self.create_line(xp, 2, xp, h - 2, fill=C_LOOP, width=2, tags="loop")

	def _visible_bounds(self) -> tuple[int, int]:
		if self._drag_bounds is not None:
			return self._drag_bounds
		max_f = max(1, self._total_frames - 1)
		if not self._zoom_clip:
			return 0, max_f
		lo = min(self._clip.start_frame, self._clip.end_frame)
		hi = max(self._clip.start_frame, self._clip.end_frame)
		span = max(12, hi - lo)
		margin = max(6, int(span * 0.2))
		return max(0, lo - margin), min(max_f, hi + margin)

	def _frame_to_x(self, frame: int, width: float) -> float:
		pad = 8.0
		v0, v1 = self._visible_bounds()
		frac = (frame - v0) / max(1, v1 - v0)
		return pad + frac * max(1.0, width - pad * 2)

	def _x_to_frame(self, x: float) -> int:
		width = float(max(1, self.winfo_width()))
		pad = 8.0
		v0, v1 = self._visible_bounds()
		frac = max(0.0, min(1.0, (x - pad) / max(1.0, width - pad * 2)))
		return max(0, min(self._total_frames - 1, round(v0 + frac * (v1 - v0))))

	def _handle_at(self, x: float) -> str | None:
		"""Return 'in' or 'out' when x is on a range edge."""
		if self._on_marker is None:
			return None
		w = float(max(1, self.winfo_width()))
		lo = min(self._clip.start_frame, self._clip.end_frame)
		hi = max(self._clip.start_frame, self._clip.end_frame)
		x_in = self._frame_to_x(lo, w)
		d_in = abs(x - x_in)
		d_out = abs(x - self._frame_to_x(hi, w))
		if min(d_in, d_out) > HANDLE_GRAB_PX:
			return None
		# Edges on the same pixel: left of them grabs In, right grabs Out
		return "in" if d_in < d_out or (d_in == d_out and x < x_in) else "out"

	def _on_press(self, event: tk.Event[tk.Canvas]) -> None:
		self.focus_set()  # take focus from text fields so playback keys work
		self._drag_kind = self._handle_at(float(event.x))
		# "Zoom clip" fits the view to In/Out: hold it still while an edge moves under the cursor
		self._drag_bounds = self._visible_bounds() if self._drag_kind else None
		self._on_motion(event)

	def _on_release(self, _event: tk.Event[tk.Canvas]) -> None:
		if self._drag_kind is not None:
			self._drag_kind, self._drag_bounds = None, None
			self.redraw()

	def _on_motion(self, event: tk.Event[tk.Canvas]) -> None:
		frame = self._x_to_frame(float(event.x))
		if self._drag_kind is not None and self._on_marker is not None:
			self._on_marker(self._drag_kind, frame)
		else:
			self._on_seek(frame)

	def _on_hover(self, event: tk.Event[tk.Canvas]) -> None:
		self.configure(cursor="sb_h_double_arrow" if self._handle_at(float(event.x)) else "")

	def _on_wheel(self, event: tk.Event[tk.Canvas]) -> None:
		step = 10 if int(event.state) & 0x1 else 1
		self._on_seek(self._current_frame + wheel_steps(event) * step)

	def redraw(self) -> None:
		self.delete("all")
		w = float(max(1, self.winfo_width()))
		h = float(max(1, self.winfo_height()))
		pad = 8.0
		ty0 = 10.0
		ty1 = h - 10.0

		# Track trough
		self.create_rectangle(pad, ty0, max(pad + 1, w - pad), ty1, fill=C_RAISED, outline="")

		# Active [In .. Out] span
		lo = min(self._clip.start_frame, self._clip.end_frame)
		hi = max(self._clip.start_frame, self._clip.end_frame)
		x0 = self._frame_to_x(lo, w)
		x1 = self._frame_to_x(hi, w)
		self.create_rectangle(x0, ty0, max(x0 + 2, x1), ty1, fill=C_ACCENT, outline="")

		# Excluded cutout ranges
		for cut in self._clip.exclusions:
			cx0 = self._frame_to_x(cut.start, w)
			cx1 = self._frame_to_x(cut.end, w)
			self.create_rectangle(cx0, ty0 + 2, max(cx0 + 2, cx1), ty1 - 2, fill=C_CUTOUT, outline="")

		# Pending cutout start marker
		if self._pending_cut_start is not None:
			px = self._frame_to_x(self._pending_cut_start, w)
			self.create_line(px, 3, px, h - 3, fill="#e85862", width=2)

		# In/Out crisp brackets
		for bx in (x0, x1):
			self.create_line(bx, ty0 - 3, bx, ty1 + 3, fill=C_ACCENT_BRIGHT, width=2)

		# Frame-0 (Discord avatar static thumbnail) marker
		if self._clip.start_offset_frame is not None:
			fx = self._frame_to_x(self._clip.start_offset_frame, w)
			self.create_polygon(fx, 2, fx - 4.5, 9, fx + 4.5, 9, fill=C_FRAME0, outline="")
			self.create_line(fx, 9, fx, h - 3, fill=C_FRAME0, width=1.5)

		# Playhead needle
		px = self._frame_to_x(self._current_frame, w)
		self.create_line(px, 2, px, h - 2, fill=C_FG_BRIGHT, width=2)
		self._draw_loop_marker()
