"""Interactive Tkinter Canvas preview with live transforms, framing guides, and loop playback."""

from __future__ import annotations

from collections.abc import Callable
from io import BytesIO
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from gif_studio.gui.theme import (
	C_ACCENT_BRIGHT,
	C_BASE,
	C_BORDER,
	C_FG_BRIGHT,
	C_FG_DIM,
	C_RAISED,
	ui_fonts,
	wheel_steps,
)
from gif_studio.models import ClipSpec, FramingMode
from gif_studio.presets import compute_crop_rect, rotated_dimensions, target_aspect_for_framing


def pil_from_png(data: bytes) -> Image.Image | None:
	"""Decode PNG bytes into an RGB Pillow Image."""
	if not data:
		return None
	with Image.open(BytesIO(data)) as img:
		return img.convert("RGB")


class PreviewCanvas(tk.Canvas):
	"""Renders live frames or assembled loop frames with interactive crop dragging."""

	def __init__(
		self,
		master: tk.Misc,
		on_crop_changed: Callable[[float, float], None] | None = None,
		on_wheel: Callable[[int], None] | None = None,
	) -> None:
		super().__init__(
			master,
			bg=C_BASE,
			highlightthickness=1,
			highlightbackground=C_BORDER,
			bd=0,
			width=520,
			height=340,
		)
		self._on_crop_changed = on_crop_changed
		self._raw_img: Image.Image | None = None
		self._tk_img: ImageTk.PhotoImage | None = None
		self._clip: ClipSpec = ClipSpec()
		self._source_size: tuple[int, int] = (0, 0)
		self._hud_text: str = ""
		self._playing_loop: bool = False
		self._empty_text: str = "Open a video, or copy a video link and press Ctrl+V."

		self._img_rect: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
		self._drag_start_px: tuple[float, float] = (0.0, 0.0)
		self._drag_origin_crop: tuple[float, float] = (0.5, 0.5)
		_, _, self._mono_font = ui_fonts()

		self.bind("<Configure>", lambda _e: self.redraw())
		self.bind("<Button-1>", self._on_press)
		self.bind("<B1-Motion>", self._on_drag)
		if on_wheel is not None:
			for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
				self.bind(seq, lambda e: on_wheel(wheel_steps(e)))

	def set_source_frame(
		self,
		img: Image.Image,
		source_w: int,
		source_h: int,
		clip: ClipSpec,
		hud_text: str,
	) -> None:
		self._raw_img = img
		self._source_size = (source_w, source_h)
		self._clip = clip
		self._hud_text = hud_text
		self._playing_loop = False
		self.redraw()

	def set_loop_frame(self, img: Image.Image, hud_text: str) -> None:
		self._raw_img = img
		self._hud_text = hud_text
		self._playing_loop = True
		self.redraw()

	def update_clip_overlay(self, clip: ClipSpec, hud_text: str | None = None) -> None:
		self._clip = clip
		if hud_text is not None:
			self._hud_text = hud_text
		self.redraw()

	def set_empty_message(self, message: str) -> None:
		self._raw_img = None
		self._empty_text = message
		self._hud_text = ""
		self.redraw()

	def _is_crop_framing(self) -> bool:
		return (
			not self._playing_loop
			and self._raw_img is not None
			and self._clip.framing in (FramingMode.CROP_1X1, FramingMode.CROP_17X6, FramingMode.CROP_5X2)
		)

	def _on_press(self, event: tk.Event[tk.Canvas]) -> None:
		self.focus_set()  # take focus from text fields so playback keys work
		self._drag_start_px = (float(event.x), float(event.y))
		self._drag_origin_crop = (self._clip.crop_x, self._clip.crop_y)

	def _on_drag(self, event: tk.Event[tk.Canvas]) -> None:
		if not self._is_crop_framing() or not self._on_crop_changed:
			return
		_, _, draw_w, draw_h = self._img_rect
		if draw_w <= 1 or draw_h <= 1:
			return
		eff_w, eff_h = rotated_dimensions(self._source_size[0], self._source_size[1], self._clip.rotation)
		if eff_w <= 0 or eff_h <= 0:
			return
		_, _, cw, ch = compute_crop_rect(
			eff_w,
			eff_h,
			self._clip.framing,
			self._clip.crop_x,
			self._clip.crop_y,
			self._clip.crop_zoom,
		)
		free_x = max(1.0, (eff_w - cw) * (draw_w / eff_w))
		free_y = max(1.0, (eff_h - ch) * (draw_h / eff_h))
		dx = float(event.x) - self._drag_start_px[0]
		dy = float(event.y) - self._drag_start_px[1]
		nx = max(0.0, min(1.0, self._drag_origin_crop[0] + dx / free_x))
		ny = max(0.0, min(1.0, self._drag_origin_crop[1] + dy / free_y))
		self._on_crop_changed(nx, ny)

	def _transform_image(self, img: Image.Image) -> Image.Image:
		out = img
		rot = self._clip.rotation % 360
		if rot == 90:
			out = out.transpose(Image.Transpose.ROTATE_270)
		elif rot == 180:
			out = out.transpose(Image.Transpose.ROTATE_180)
		elif rot == 270:
			out = out.transpose(Image.Transpose.ROTATE_90)
		if self._clip.flip_h:
			out = out.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
		if self._clip.flip_v:
			out = out.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
		return out

	def redraw(self) -> None:
		self.delete("all")
		w = max(1, self.winfo_width())
		h = max(1, self.winfo_height())

		if self._raw_img is None:
			self.create_text(w / 2, h / 2, text=self._empty_text, fill=C_FG_DIM)
			return

		pad = 12
		avail_w = max(20, w - pad * 2)
		avail_h = max(20, h - pad * 2)

		if self._playing_loop:
			iw, ih = self._raw_img.size
			scale = min(avail_w / iw, avail_h / ih)
			dw, dh = max(1, round(iw * scale)), max(1, round(ih * scale))
			disp = self._raw_img.resize((dw, dh), Image.Resampling.BILINEAR)
			dx = (w - dw) / 2
			dy = (h - dh) / 2
			self._img_rect = (dx, dy, float(dw), float(dh))
			self._tk_img = ImageTk.PhotoImage(disp)
			self.create_image(dx, dy, anchor="nw", image=self._tk_img)
			self.create_rectangle(dx, dy, dx + dw, dy + dh, outline=C_ACCENT_BRIGHT, width=1.5)
			self._draw_hud()
			return

		transformed = self._transform_image(self._raw_img)
		iw, ih = transformed.size
		framing = self._clip.framing

		if framing == FramingMode.STRETCH_17X6:
			aspect = 17.0 / 6.0
			if avail_w / avail_h >= aspect:
				dh = avail_h
				dw = max(1, round(dh * aspect))
			else:
				dw = avail_w
				dh = max(1, round(dw / aspect))
			disp = transformed.resize((dw, dh), Image.Resampling.BILINEAR)
			dx, dy = (w - dw) / 2, (h - dh) / 2
			self._img_rect = (dx, dy, float(dw), float(dh))
			self._tk_img = ImageTk.PhotoImage(disp)
			self.create_image(dx, dy, anchor="nw", image=self._tk_img)
			self.create_rectangle(dx, dy, dx + dw, dy + dh, outline=C_ACCENT_BRIGHT, width=1)

		elif framing in (FramingMode.PAD_1X1, FramingMode.PAD_17X6):
			aspect = target_aspect_for_framing(framing, iw, ih)
			if avail_w / avail_h >= aspect:
				ch = avail_h
				cw = max(1, round(ch * aspect))
			else:
				cw = avail_w
				ch = max(1, round(cw / aspect))
			cx, cy = (w - cw) / 2, (h - ch) / 2
			self.create_rectangle(cx, cy, cx + cw, cy + ch, fill=self._clip.pad_color, outline=C_ACCENT_BRIGHT, width=1)
			fit = min(cw / iw, ch / ih)
			dw, dh = max(1, round(iw * fit)), max(1, round(ih * fit))
			disp = transformed.resize((dw, dh), Image.Resampling.BILINEAR)
			dx, dy = cx + (cw - dw) / 2, cy + (ch - dh) / 2
			self._img_rect = (dx, dy, float(dw), float(dh))
			self._tk_img = ImageTk.PhotoImage(disp)
			self.create_image(dx, dy, anchor="nw", image=self._tk_img)

		else:
			scale = min(avail_w / iw, avail_h / ih)
			dw, dh = max(1, round(iw * scale)), max(1, round(ih * scale))
			disp = transformed.resize((dw, dh), Image.Resampling.BILINEAR)
			dx, dy = (w - dw) / 2, (h - dh) / 2
			self._img_rect = (dx, dy, float(dw), float(dh))

			if framing != FramingMode.FULL and self._source_size[0] > 0:
				eff_w, eff_h = rotated_dimensions(self._source_size[0], self._source_size[1], self._clip.rotation)
				rcx, rcy, rcw, rch = compute_crop_rect(
					eff_w,
					eff_h,
					framing,
					self._clip.crop_x,
					self._clip.crop_y,
					self._clip.crop_zoom,
				)
				lx0 = round((rcx / eff_w) * dw)
				ly0 = round((rcy / eff_h) * dh)
				lx1 = round(((rcx + rcw) / eff_w) * dw)
				ly1 = round(((rcy + rch) / eff_h) * dh)

				# Dim outer region directly in PIL RGBA for smooth alpha across all OSes
				base_rgba = disp.convert("RGBA")
				overlay = Image.new("RGBA", (dw, dh), (0, 8, 8, 155))
				draw = ImageDraw.Draw(overlay)
				draw.rectangle([lx0, ly0, lx1, ly1], fill=(0, 0, 0, 0))
				disp = Image.alpha_composite(base_rgba, overlay).convert("RGB")
				self._tk_img = ImageTk.PhotoImage(disp)
				self.create_image(dx, dy, anchor="nw", image=self._tk_img)

				rx0, ry0, rx1, ry1 = dx + lx0, dy + ly0, dx + lx1, dy + ly1
				self.create_rectangle(rx0, ry0, rx1, ry1, outline=C_ACCENT_BRIGHT, width=1.5)
				if framing == FramingMode.CROP_1X1:
					self.create_oval(rx0, ry0, rx1, ry1, outline="#d8ebeb", dash=(4, 4), width=1)
			else:
				self._tk_img = ImageTk.PhotoImage(disp)
				self.create_image(dx, dy, anchor="nw", image=self._tk_img)
				self.create_rectangle(dx, dy, dx + dw, dy + dh, outline="#2b4545", width=1)

		self._draw_hud()

	def _draw_hud(self) -> None:
		if not self._hud_text:
			return
		tid = self.create_text(14, 15, anchor="nw", text=self._hud_text, fill=C_FG_BRIGHT, font=self._mono_font)
		bbox = self.bbox(tid)
		if bbox:
			bg_id = self.create_rectangle(
				bbox[0] - 6,
				bbox[1] - 3,
				bbox[2] + 6,
				bbox[3] + 3,
				fill=C_RAISED,
				outline=C_BORDER,
				width=1,
			)
			self.tag_lower(bg_id, tid)
