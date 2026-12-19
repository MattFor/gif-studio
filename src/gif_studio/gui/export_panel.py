"""Right-pane Export tab: presets checklist, matrix settings, and pinned export footer."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from gif_studio.gui.theme import C_BASE, C_BG, C_BORDER, C_FG, ui_fonts
from gif_studio.models import DitherMode, PaletteMode, ProjectConfig
from gif_studio.presets import PRESETS


def parse_int_csv(raw: str, fallback: list[int]) -> list[int]:
	vals: list[int] = []
	for token in raw.replace(";", ",").split(","):
		tok = token.strip().lower().removesuffix("px").removesuffix("fps")
		if tok.isdigit() and int(tok) > 0:
			vals.append(int(tok))
	return sorted(set(vals)) or list(fallback)


PALETTE_LABELS = [
	("Per-frame 256c (single, best)", PaletteMode.SINGLE),
	("Global 256c (diff, smaller)", PaletteMode.DIFF),
	("Global 256c (full)", PaletteMode.FULL),
]

DITHER_LABELS = [
	("Floyd-Steinberg", DitherMode.FLOYD_STEINBERG),
	("Sierra2-4a", DitherMode.SIERRA2_4A),
	("Bayer 3", DitherMode.BAYER3),
	("Bayer 4", DitherMode.BAYER4),
	("None", DitherMode.NONE),
]


class ExportPanel(ttk.Frame):
	"""Controls output folder, resolution/FPS matrix, format presets, and batch export."""

	def __init__(
		self,
		master: tk.Misc,
		on_browse_dir: Callable[[], None],
		on_open_dir: Callable[[], None],
		on_view_dir: Callable[[], None],
		on_export: Callable[[], None],
		on_cancel: Callable[[], None],
		on_config_changed: Callable[[], None],
	) -> None:
		super().__init__(master)
		self._on_config_changed = on_config_changed
		self._suppress = False
		_, _, mono_font = ui_fonts()

		self.columnconfigure(0, weight=1)
		self.rowconfigure(0, weight=1)

		# Scrollable top configuration area
		top_wrap = ttk.Frame(self)
		top_wrap.grid(row=0, column=0, sticky="nsew")
		top_wrap.columnconfigure(0, weight=1)
		top_wrap.rowconfigure(0, weight=1)

		self._canvas = tk.Canvas(top_wrap, bg=C_BG, highlightthickness=0, bd=0)
		self.scroll_canvas = self._canvas  # the app routes wheel scrolling here
		vscroll = ttk.Scrollbar(top_wrap, orient="vertical", command=self._canvas.yview)
		self._canvas.configure(yscrollcommand=vscroll.set)
		self._canvas.grid(row=0, column=0, sticky="nsew")
		vscroll.grid(row=0, column=1, sticky="ns")

		body = ttk.Frame(self._canvas, padding=(8, 6))
		body.columnconfigure(0, weight=1)
		self._body_win = self._canvas.create_window((0, 0), window=body, anchor="nw")
		body.bind("<Configure>", lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")))
		self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfigure(self._body_win, width=e.width))

		# Output folder
		ttk.Label(body, text="Output folder", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 3))
		out_row = ttk.Frame(body)
		out_row.grid(row=1, column=0, sticky="ew", pady=(0, 6))
		out_row.columnconfigure(0, weight=1)
		self.output_var = tk.StringVar()
		self.output_var.trace_add("write", self._emit_changed)
		ttk.Entry(out_row, textvariable=self.output_var).grid(row=0, column=0, sticky="ew", padx=(0, 4))
		ttk.Button(out_row, text="Browse", style="Compact.TButton", command=on_browse_dir).grid(
			row=0, column=1, padx=(0, 4)
		)
		ttk.Button(out_row, text="Open", style="Compact.TButton", command=on_open_dir).grid(
			row=0, column=2, padx=(0, 4)
		)
		ttk.Button(out_row, text="View", style="Compact.TButton", command=on_view_dir).grid(row=0, column=3)

		# Resolution and FPS matrix
		ttk.Label(body, text="Resolution and FPS matrix", style="Section.TLabel").grid(
			row=2, column=0, sticky="w", pady=(2, 3)
		)
		mat = ttk.Frame(body)
		mat.grid(row=3, column=0, sticky="ew", pady=(0, 6))
		mat.columnconfigure(1, weight=1)
		ttk.Label(mat, text="Widths (px)").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=2)
		self.widths_var = tk.StringVar(value="256, 384, 512, 720")
		self.widths_var.trace_add("write", self._emit_changed)
		ttk.Entry(mat, textvariable=self.widths_var).grid(row=0, column=1, sticky="ew", pady=2)

		ttk.Label(mat, text="FPS tiers").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=2)
		self.fps_var = tk.StringVar(value="12, 16, 24")
		self.fps_var.trace_add("write", self._emit_changed)
		ttk.Entry(mat, textvariable=self.fps_var).grid(row=1, column=1, sticky="ew", pady=2)

		# GIF encoder
		ttk.Label(body, text="GIF encoder", style="Section.TLabel").grid(row=4, column=0, sticky="w", pady=(2, 3))
		enc = ttk.Frame(body)
		enc.grid(row=5, column=0, sticky="ew", pady=(0, 6))
		enc.columnconfigure(1, weight=1)

		ttk.Label(enc, text="Palette").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=2)
		self.palette_var = tk.StringVar(value=PALETTE_LABELS[0][0])
		pal_cb = ttk.Combobox(
			enc, textvariable=self.palette_var, values=[x[0] for x in PALETTE_LABELS], state="readonly"
		)
		pal_cb.grid(row=0, column=1, sticky="ew", pady=2)
		pal_cb.bind("<<ComboboxSelected>>", self._emit_changed)

		ttk.Label(enc, text="Dither").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=2)
		self.dither_var = tk.StringVar(value=DITHER_LABELS[0][0])
		dith_cb = ttk.Combobox(
			enc, textvariable=self.dither_var, values=[x[0] for x in DITHER_LABELS], state="readonly"
		)
		dith_cb.grid(row=1, column=1, sticky="ew", pady=2)
		dith_cb.bind("<<ComboboxSelected>>", self._emit_changed)

		ttk.Label(enc, text="Workers").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=2)
		wrow = ttk.Frame(enc)
		wrow.grid(row=2, column=1, sticky="ew", pady=2)
		self.workers_var = tk.IntVar(value=6)
		self.workers_var.trace_add("write", self._emit_changed)
		ttk.Spinbox(wrow, from_=1, to=16, textvariable=self.workers_var, width=4).pack(side="left", padx=(0, 8))
		self.docs_var = tk.BooleanVar(value=True)
		self.docs_var.trace_add("write", self._emit_changed)
		ttk.Checkbutton(wrow, text="Write README + settings.txt", variable=self.docs_var).pack(side="left")

		# Format presets checklist
		ttk.Label(body, text="Format presets", style="Section.TLabel").grid(row=6, column=0, sticky="w", pady=(2, 3))
		pframe = ttk.Frame(body)
		pframe.grid(row=7, column=0, sticky="ew")
		pframe.columnconfigure(1, weight=1)
		self._preset_vars: dict[str, tk.BooleanVar] = {}
		for idx, meta in enumerate(PRESETS):
			var = tk.BooleanVar(value=(meta.preset_id == "full-frame"))
			var.trace_add("write", self._emit_changed)
			self._preset_vars[meta.preset_id] = var
			chk = ttk.Checkbutton(pframe, text=meta.label, variable=var)
			chk.grid(row=idx, column=0, sticky="w", padx=(0, 6), pady=1)
			lbl = ttk.Label(pframe, text=meta.summary, style="Dim.TLabel", wraplength=200, justify="left")
			lbl.grid(row=idx, column=1, sticky="w", pady=1)

		# Pinned bottom action footer (always visible)
		footer = ttk.Frame(self, padding=(8, 6))
		footer.grid(row=1, column=0, sticky="ew")
		footer.columnconfigure(0, weight=1)

		ttk.Separator(footer, orient="horizontal").grid(row=0, column=0, sticky="ew", pady=(0, 5))

		self.plan_var = tk.StringVar(value="0 files planned")
		ttk.Label(footer, textvariable=self.plan_var, style="Mono.TLabel").grid(
			row=1, column=0, sticky="w", pady=(0, 4)
		)

		btn_row = ttk.Frame(footer)
		btn_row.grid(row=2, column=0, sticky="ew", pady=(0, 5))
		btn_row.columnconfigure(0, weight=1)
		self.export_btn = ttk.Button(btn_row, text="Export All", style="Primary.TButton", command=on_export)
		self.export_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
		self.cancel_btn = ttk.Button(
			btn_row, text="Cancel", style="Danger.TButton", command=on_cancel, state="disabled"
		)
		self.cancel_btn.grid(row=0, column=1)

		prog_row = ttk.Frame(footer)
		prog_row.grid(row=3, column=0, sticky="ew", pady=(0, 5))
		prog_row.columnconfigure(0, weight=1)
		self.progress = ttk.Progressbar(prog_row, mode="determinate", maximum=100)
		self.progress.grid(row=0, column=0, sticky="ew", padx=(0, 6))
		self.progress_var = tk.StringVar(value="Idle")
		ttk.Label(prog_row, textvariable=self.progress_var, style="Mono.TLabel", width=11, anchor="e").grid(
			row=0, column=1
		)

		log_wrap = ttk.Frame(footer)
		log_wrap.grid(row=4, column=0, sticky="ew")
		log_wrap.columnconfigure(0, weight=1)
		self.log_text = tk.Text(
			log_wrap,
			height=5,
			bg=C_BASE,
			fg=C_FG,
			insertbackground=C_FG,
			relief="flat",
			highlightthickness=1,
			highlightbackground=C_BORDER,
			font=mono_font,
			wrap="word",
			state="disabled",
		)
		lscroll = ttk.Scrollbar(log_wrap, orient="vertical", command=self.log_text.yview)
		self.log_text.configure(yscrollcommand=lscroll.set)
		self.log_text.grid(row=0, column=0, sticky="ew")
		lscroll.grid(row=0, column=1, sticky="ns")

	def _emit_changed(self, *_args: object) -> None:
		if not self._suppress:
			self._on_config_changed()

	def apply_to_config(self, config: ProjectConfig) -> None:
		config.output_dir = self.output_var.get().strip()
		config.matrix_widths = parse_int_csv(self.widths_var.get(), [256, 384, 512, 720])
		config.matrix_fps = parse_int_csv(self.fps_var.get(), [12, 16, 24])
		config.enabled_presets = [pid for pid, var in self._preset_vars.items() if var.get()]
		pal_map = dict(PALETTE_LABELS)
		config.palette_mode = pal_map.get(self.palette_var.get(), PaletteMode.SINGLE)
		dith_map = dict(DITHER_LABELS)
		config.dither = dith_map.get(self.dither_var.get(), DitherMode.FLOYD_STEINBERG)
		try:
			config.workers = max(1, min(16, int(self.workers_var.get())))
		except (tk.TclError, ValueError):
			config.workers = 6
		config.write_docs = bool(self.docs_var.get())

	def load_from_config(self, config: ProjectConfig) -> None:
		self._suppress = True
		try:
			self.output_var.set(config.output_dir)
			self.widths_var.set(", ".join(str(w) for w in config.matrix_widths))
			self.fps_var.set(", ".join(str(f) for f in config.matrix_fps))
			for pid, var in self._preset_vars.items():
				var.set(pid in config.enabled_presets)
			for lbl, mode in PALETTE_LABELS:
				if mode == config.palette_mode:
					self.palette_var.set(lbl)
			for lbl, dith in DITHER_LABELS:
				if dith == config.dither:
					self.dither_var.set(lbl)
			self.workers_var.set(config.workers)
			self.docs_var.set(config.write_docs)
		finally:
			self._suppress = False

	def set_output_dir(self, path: Path) -> None:
		self.output_var.set(str(path))

	def set_plan_text(self, text: str) -> None:
		if len(text) > 56:
			text = text[:30] + "..." + text[-23:]
		self.plan_var.set(text)

	def set_busy(self, busy: bool) -> None:
		self.export_btn.configure(state="disabled" if busy else "normal")
		self.cancel_btn.configure(state="normal" if busy else "disabled")

	def set_progress(self, fraction: float | None, text: str) -> None:
		"""Show the share done, or a moving bar while fraction is None."""
		if fraction is None:
			if str(self.progress["mode"]) != "indeterminate":
				self.progress.configure(mode="indeterminate")
				self.progress.start(14)
		else:
			self.progress.stop()
			self.progress.configure(mode="determinate", value=max(0.0, min(100.0, fraction * 100.0)))
		self.progress_var.set(text)

	def append_log(self, line: str) -> None:
		self.log_text.configure(state="normal")
		self.log_text.insert("end", line + "\n")
		self.log_text.see("end")
		self.log_text.configure(state="disabled")

	def clear_log(self) -> None:
		self.log_text.configure(state="normal")
		self.log_text.delete("1.0", "end")
		self.log_text.configure(state="disabled")
