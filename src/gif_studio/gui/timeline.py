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
	C_RAISED,
)
from gif_studio.models import ClipSpec


class TimelineBar(tk.Canvas):
	"""Interactive horizontal frame scrubber showing clip range, exclusions, and Frame 0."""

	def __init__(self, master: tk.Misc, on_seek: Callable[[int], None]) -> None:
		super().__init__(
			master,
			bg=C_BASE,
			height=38,
			highlightthickness=1,
			highlightbackground=C_BORDER,
			bd=0,
		)
		self._on_seek = on_seek
		self._total_frames = 1
		self._current_frame = 0
		self._clip = ClipSpec()
		self._zoom_clip = False
		self._pending_cut_start: int | None = None

		self.bind("<Configure>", lambda _e: self.redraw())
		self.bind("<Button-1>", self._handle_pointer)
		self.bind("<B1-Motion>", self._handle_pointer)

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

	def _visible_bounds(self) -> tuple[int, int]:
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

	def _handle_pointer(self, event: tk.Event[tk.Canvas]) -> None:
		self._on_seek(self._x_to_frame(float(event.x)))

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
