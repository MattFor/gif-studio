"""Cross-platform Tkinter main application window for GIF Studio."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import Image, ImageTk

from gif_studio.gui.export_panel import ExportPanel
from gif_studio.gui.preview import PreviewCanvas, pil_from_png
from gif_studio.gui.theme import (
	C_ACCENT,
	C_ACCENT_BRIGHT,
	C_BASE,
	C_BG,
	C_BORDER,
	C_FG,
	C_FG_BRIGHT,
	C_RAISED,
	apply_dark_theme,
	ui_fonts,
)
from gif_studio.gui.timeline import TimelineBar
from gif_studio.models import (
	ClipSpec,
	CutRange,
	ExportResult,
	FramingMode,
	LoopMode,
	ProjectConfig,
	VideoInfo,
	default_gifs_root,
	format_timestamp,
	human_bytes,
	open_in_file_manager,
	slugify,
)
from gif_studio.pipeline import render_loop_preview_frames, resolve_kept_segments, run_batch_export
from gif_studio.presets import plan_export_jobs
from gif_studio.probe import download_url, extract_filmstrip, extract_frame_png, probe_video

LOOP_OPTIONS: list[tuple[str, LoopMode]] = [
	("Straight cut", LoopMode.STRAIGHT),
	("Ping-pong (forward + reverse)", LoopMode.PINGPONG),
	("Crossfade dissolve", LoopMode.CROSSFADE),
	("Black pad + fade-in", LoopMode.BLACK_FADE),
]

FRAMING_OPTIONS: list[tuple[str, FramingMode]] = [
	("Full frame (native)", FramingMode.FULL),
	("Crop 1:1 (square)", FramingMode.CROP_1X1),
	("Crop 17:6 (Discord banner)", FramingMode.CROP_17X6),
	("Crop 5:2 (taller banner)", FramingMode.CROP_5X2),
	("Stretch full to 17:6", FramingMode.STRETCH_17X6),
	("Pad full to 1:1", FramingMode.PAD_1X1),
	("Pad full to 17:6", FramingMode.PAD_17X6),
]

ROTATION_LABELS: list[tuple[str, int]] = [
	("0 deg", 0),
	("90 deg", 90),
	("180 deg", 180),
	("270 deg", 270),
]


class GifStudioWindow(tk.Tk):
	"""Dense, cross-platform dark Tkinter workbench for seamless GIF creation."""

	def __init__(self, initial_source: str | None = None, initial_project: Path | None = None) -> None:
		super().__init__()
		self.title("GIF Studio")
		self.geometry("1280x780")
		self.minsize(1060, 650)
		self._load_window_icon()

		apply_dark_theme(self)
		_, _, self._mono_font = ui_fonts()

		self.video: VideoInfo | None = None
		self.config_obj: ProjectConfig = ProjectConfig()
		self.current_clip: ClipSpec = ClipSpec(name="01-clip", start_frame=0, end_frame=47)
		self._selected_queue_idx: int | None = None
		self._current_frame: int = 0
		self._pending_cut_start: int | None = None
		self._suppress_clip_sync: bool = False

		# Background & animation state
		self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
		self._frame_req_id: int = 0
		self._strip_req_id: int = 0
		self._loop_frames: list[Image.Image] = []
		self._loop_idx: int = 0
		self._loop_after_id: str | None = None
		self._fetch_cancel: threading.Event | None = None
		self._export_cancel: threading.Event | None = None
		self._thumb_slots: list[tuple[tk.Frame, tk.Label, tk.Label]] = []
		self._thumb_photos: list[ImageTk.PhotoImage | None] = [None] * 7
		self._thumb_frame_nums: list[int] = [-1] * 7

		self._build_topbar()
		self._build_body()
		self._build_statusbar()
		self._bind_shortcuts()

		self.protocol("WM_DELETE_WINDOW", self._on_close)
		self.after(35, self._drain_ui_queue)

		if initial_project is not None:
			self.after(50, lambda: self._load_project_file(initial_project))
		elif initial_source:
			if initial_source.startswith(("http://", "https://")):
				self.url_var.set(initial_source)
				self.after(50, self._on_fetch_or_cancel)
			else:
				self.after(50, lambda: self._load_video_path(Path(initial_source)))

	def _post(self, fn: Callable[[], None]) -> None:
		self._ui_queue.put(fn)

	def _load_window_icon(self) -> None:
		import sys

		root_candidates = [
			Path(__file__).resolve().parents[3] / "data" / "gif-studio.png",
			Path(__file__).resolve().parents[2] / "data" / "gif-studio.png",
		]
		meipass = getattr(sys, "_MEIPASS", None)
		if meipass:
			root_candidates.insert(0, Path(str(meipass)) / "data" / "gif-studio.png")
		for icon_path in root_candidates:
			if icon_path.is_file():
				try:
					self._win_icon = tk.PhotoImage(file=str(icon_path))
					self.iconphoto(True, self._win_icon)
					return
				except Exception:
					return

	def _drain_ui_queue(self) -> None:
		while True:
			try:
				fn = self._ui_queue.get_nowait()
			except queue.Empty:
				break
			try:
				fn()
			except tk.TclError:
				return
		self.after(35, self._drain_ui_queue)

	def _on_close(self) -> None:
		self._stop_loop_preview()
		if self._fetch_cancel:
			self._fetch_cancel.set()
		if self._export_cancel:
			self._export_cancel.set()
		self.destroy()

	# ---- Layout construction ----

	def _build_topbar(self) -> None:
		bar = ttk.Frame(self, style="Raised.TFrame", padding=(8, 6))
		bar.pack(side="top", fill="x")

		ttk.Button(bar, text="Open Video", style="Compact.TButton", command=self._choose_video_file).pack(
			side="left", padx=(0, 4)
		)
		ttk.Button(bar, text="Load", style="Compact.TButton", command=self._choose_load_project).pack(
			side="left", padx=(0, 4)
		)
		ttk.Button(bar, text="Save", style="Compact.TButton", command=self._choose_save_project).pack(
			side="left", padx=(0, 12)
		)

		ttk.Label(bar, text="URL", style="Raised.TLabel").pack(side="left", padx=(0, 4))
		self.url_var = tk.StringVar()
		url_entry = ttk.Entry(bar, textvariable=self.url_var, width=42)
		url_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
		url_entry.bind("<Return>", lambda _e: self._on_fetch_or_cancel())

		self.fetch_btn = ttk.Button(bar, text="Fetch", style="Primary.TButton", command=self._on_fetch_or_cancel)
		self.fetch_btn.pack(side="left", padx=(0, 12))

		self.source_meta_var = tk.StringVar(value="No video loaded")
		ttk.Label(bar, textvariable=self.source_meta_var, style="RaisedMono.TLabel").pack(side="right")

		ttk.Separator(self, orient="horizontal").pack(side="top", fill="x")

	def _build_body(self) -> None:
		paned = ttk.Panedwindow(self, orient="horizontal")
		paned.pack(side="top", fill="both", expand=True, padx=6, pady=(6, 2))

		# Left pane: preview + filmstrip + timeline + transport
		left = ttk.Frame(paned)
		left.columnconfigure(0, weight=1)
		left.rowconfigure(0, weight=1)
		paned.add(left, weight=3)

		self.preview = PreviewCanvas(left, on_crop_changed=self._on_canvas_crop_drag)
		self.preview.grid(row=0, column=0, sticky="nsew", pady=(0, 6))

		# 7-frame centered filmstrip
		strip = ttk.Frame(left)
		strip.grid(row=1, column=0, pady=(0, 6))
		for slot in range(7):
			box = tk.Frame(strip, bg=C_RAISED, highlightthickness=1, highlightbackground=C_BORDER, padx=2, pady=2)
			box.pack(side="left", padx=2)
			pic_lbl = tk.Label(box, bg=C_BASE, width=66, height=48, cursor="hand2")
			pic_lbl.pack()
			num_lbl = tk.Label(box, text="-", bg=C_RAISED, fg=C_FG, font=self._mono_font, cursor="hand2")
			num_lbl.pack(fill="x")
			for w in (box, pic_lbl, num_lbl):
				w.bind("<Button-1>", lambda _e, s=slot: self._on_thumb_click(s))
			self._thumb_slots.append((box, pic_lbl, num_lbl))

		self.timeline = TimelineBar(left, on_seek=self._seek_to_frame)
		self.timeline.grid(row=2, column=0, sticky="ew", pady=(0, 6))

		# Transport strip
		trow = ttk.Frame(left)
		trow.grid(row=3, column=0, sticky="ew", pady=(0, 4))
		for lbl, delta in (("|<", -999999), ("-10", -10), ("-1", -1)):
			ttk.Button(
				trow, text=lbl, style="Compact.TButton", width=3, command=lambda d=delta: self._step_frame(d)
			).pack(side="left", padx=(0, 3))

		self.play_btn = ttk.Button(
			trow,
			text="Play Loop",
			style="Primary.TButton",
			command=lambda: self._toggle_loop_preview(seam_only=False),
		)
		self.play_btn.pack(side="left", padx=(2, 3))
		self.seam_btn = ttk.Button(
			trow,
			text="Seam",
			style="Compact.TButton",
			command=lambda: self._toggle_loop_preview(seam_only=True),
		)
		self.seam_btn.pack(side="left", padx=(0, 3))

		for lbl, delta in (("+1", 1), ("+10", 10), (">|", 999999)):
			ttk.Button(
				trow, text=lbl, style="Compact.TButton", width=3, command=lambda d=delta: self._step_frame(d)
			).pack(side="left", padx=(0, 3))

		self.frame_var = tk.IntVar(value=0)
		self.frame_spin = ttk.Spinbox(
			trow,
			from_=0,
			to=999999,
			textvariable=self.frame_var,
			width=6,
			command=self._on_frame_spin_changed,
		)
		self.frame_spin.pack(side="left", padx=(6, 6))
		self.frame_spin.bind("<Return>", lambda _e: self._on_frame_spin_changed())

		self.time_var = tk.StringVar(value="0:00.00")
		ttk.Label(trow, textvariable=self.time_var, style="Mono.TLabel").pack(side="left")

		# Marker strip
		mrow = ttk.Frame(left)
		mrow.grid(row=4, column=0, sticky="ew", pady=(0, 2))
		for lbl, fn in (
			("Set In [I]", self._set_in_current),
			("Set Out [O]", self._set_out_current),
			("Set Frame 0", self._set_frame0_current),
			("Cut Start", self._mark_cut_start),
			("Cut End", self._mark_cut_end),
		):
			ttk.Button(mrow, text=lbl, style="Compact.TButton", command=fn).pack(side="left", padx=(0, 4))

		self.zoom_var = tk.BooleanVar(value=False)
		ttk.Checkbutton(mrow, text="Zoom clip", variable=self.zoom_var, command=self._refresh_timeline).pack(
			side="left", padx=(4, 0)
		)

		# Right pane: Clip & Export Notebook
		right = ttk.Frame(paned, width=445)
		right.pack_propagate(False)
		paned.add(right, weight=0)

		self.notebook = ttk.Notebook(right)
		self.notebook.pack(fill="both", expand=True)

		clip_tab = self._build_clip_tab(self.notebook)
		self.export_panel = ExportPanel(
			self.notebook,
			on_browse_dir=self._choose_output_dir,
			on_open_dir=self._open_output_dir,
			on_export=self._start_batch_export,
			on_cancel=self._cancel_export,
			on_config_changed=self._update_export_plan,
		)
		self.notebook.add(clip_tab, text="  Clip  ")
		self.notebook.add(self.export_panel, text="  Export  ")

	def _build_clip_tab(self, parent: tk.Misc) -> ttk.Frame:
		wrap = ttk.Frame(parent)
		wrap.columnconfigure(0, weight=1)
		wrap.rowconfigure(0, weight=1)

		canvas = tk.Canvas(wrap, bg=C_BG, highlightthickness=0, bd=0)
		vscroll = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
		canvas.configure(yscrollcommand=vscroll.set)
		canvas.grid(row=0, column=0, sticky="nsew")
		vscroll.grid(row=0, column=1, sticky="ns")

		box = ttk.Frame(canvas, padding=(8, 6))
		box.columnconfigure(0, weight=1)
		win_id = canvas.create_window((0, 0), window=box, anchor="nw")
		box.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
		canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))

		# Clip name + queue actions
		ttk.Label(box, text="Clip", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 3))
		nrow = ttk.Frame(box)
		nrow.grid(row=1, column=0, sticky="ew", pady=(0, 6))
		nrow.columnconfigure(0, weight=1)
		self.clip_name_var = tk.StringVar(value=self.current_clip.name)
		self.clip_name_var.trace_add("write", lambda *_a: self._sync_clip_from_ui())
		ttk.Entry(nrow, textvariable=self.clip_name_var).grid(row=0, column=0, sticky="ew", padx=(0, 4))
		ttk.Button(nrow, text="Add / Save", style="Primary.TButton", command=self._save_clip_to_queue).grid(
			row=0, column=1, padx=(0, 4)
		)
		ttk.Button(nrow, text="New", style="Compact.TButton", command=self._new_clip).grid(row=0, column=2)

		# Range & seamless loop
		ttk.Label(box, text="Range and seamless loop", style="Section.TLabel").grid(
			row=2, column=0, sticky="w", pady=(2, 3)
		)
		rgrid = ttk.Frame(box)
		rgrid.grid(row=3, column=0, sticky="ew", pady=(0, 6))
		rgrid.columnconfigure(1, weight=1)

		ttk.Label(rgrid, text="In / Out").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=2)
		io = ttk.Frame(rgrid)
		io.grid(row=0, column=1, sticky="ew", pady=2)
		self.in_var = tk.IntVar(value=0)
		self.out_var = tk.IntVar(value=47)
		self.in_spin = ttk.Spinbox(
			io, from_=0, to=999999, textvariable=self.in_var, width=6, command=self._sync_clip_from_ui
		)
		self.in_spin.pack(side="left")
		self.in_spin.bind("<Return>", lambda _e: self._sync_clip_from_ui())
		self.in_spin.bind("<FocusOut>", lambda _e: self._sync_clip_from_ui())
		ttk.Label(io, text=" .. ").pack(side="left")
		self.out_spin = ttk.Spinbox(
			io, from_=0, to=999999, textvariable=self.out_var, width=6, command=self._sync_clip_from_ui
		)
		self.out_spin.pack(side="left")
		self.out_spin.bind("<Return>", lambda _e: self._sync_clip_from_ui())
		self.out_spin.bind("<FocusOut>", lambda _e: self._sync_clip_from_ui())
		self.clip_len_var = tk.StringVar(value="0 f")
		ttk.Label(io, textvariable=self.clip_len_var, style="Mono.TLabel").pack(side="left", padx=(6, 0))

		ttk.Label(rgrid, text="Loop mode").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=2)
		self.loop_var = tk.StringVar(value=LOOP_OPTIONS[0][0])
		loop_cb = ttk.Combobox(rgrid, textvariable=self.loop_var, values=[x[0] for x in LOOP_OPTIONS], state="readonly")
		loop_cb.grid(row=1, column=1, sticky="ew", pady=2)
		loop_cb.bind("<<ComboboxSelected>>", lambda _e: self._sync_clip_from_ui())

		ttk.Label(rgrid, text="Fade / Pad f").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=2)
		fp = ttk.Frame(rgrid)
		fp.grid(row=2, column=1, sticky="ew", pady=2)
		self.fade_var = tk.IntVar(value=8)
		self.pad_var = tk.IntVar(value=2)
		self.fade_spin = ttk.Spinbox(
			fp, from_=2, to=24, textvariable=self.fade_var, width=4, command=self._sync_clip_from_ui
		)
		self.fade_spin.pack(side="left")
		ttk.Label(fp, text="  pad ").pack(side="left")
		self.pad_spin = ttk.Spinbox(
			fp, from_=1, to=24, textvariable=self.pad_var, width=4, command=self._sync_clip_from_ui
		)
		self.pad_spin.pack(side="left")

		ttk.Label(rgrid, text="Frame 0").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=2)
		f0 = ttk.Frame(rgrid)
		f0.grid(row=3, column=1, sticky="ew", pady=2)
		self.f0_enabled_var = tk.BooleanVar(value=False)
		ttk.Checkbutton(f0, text="Rotate start", variable=self.f0_enabled_var, command=self._sync_clip_from_ui).pack(
			side="left", padx=(0, 6)
		)
		self.f0_var = tk.IntVar(value=0)
		self.f0_spin = ttk.Spinbox(
			f0,
			from_=0,
			to=999999,
			textvariable=self.f0_var,
			width=6,
			state="disabled",
			command=self._sync_clip_from_ui,
		)
		self.f0_spin.pack(side="left")
		self.f0_spin.bind("<Return>", lambda _e: self._sync_clip_from_ui())
		self.f0_spin.bind("<FocusOut>", lambda _e: self._sync_clip_from_ui())

		# Excluded ranges (cutouts)
		chdr = ttk.Frame(box)
		chdr.grid(row=4, column=0, sticky="ew", pady=(2, 2))
		ttk.Label(chdr, text="Excluded ranges (cutouts)", style="Section.TLabel").pack(side="left")
		ttk.Button(chdr, text="Clear", style="Compact.TButton", command=self._clear_cutouts).pack(side="right")
		ttk.Button(chdr, text="Remove", style="Compact.TButton", command=self._remove_selected_cutout).pack(
			side="right", padx=(0, 4)
		)

		self.cutout_lb = tk.Listbox(
			box,
			height=2,
			bg=C_BASE,
			fg=C_FG,
			selectbackground=C_ACCENT,
			selectforeground=C_FG_BRIGHT,
			relief="flat",
			highlightthickness=1,
			highlightbackground=C_BORDER,
			font=self._mono_font,
			exportselection=False,
		)
		self.cutout_lb.grid(row=5, column=0, sticky="ew", pady=(0, 6))

		# Transform and framing
		ttk.Label(box, text="Transform and framing", style="Section.TLabel").grid(
			row=6, column=0, sticky="w", pady=(2, 3)
		)
		tgrid = ttk.Frame(box)
		tgrid.grid(row=7, column=0, sticky="ew", pady=(0, 6))
		tgrid.columnconfigure(1, weight=1)

		ttk.Label(tgrid, text="Rotate / Flip").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=2)
		rf = ttk.Frame(tgrid)
		rf.grid(row=0, column=1, sticky="ew", pady=2)
		self.rot_var = tk.StringVar(value=ROTATION_LABELS[0][0])
		rot_cb = ttk.Combobox(
			rf, textvariable=self.rot_var, values=[x[0] for x in ROTATION_LABELS], state="readonly", width=8
		)
		rot_cb.pack(side="left", padx=(0, 8))
		rot_cb.bind("<<ComboboxSelected>>", lambda _e: self._sync_clip_from_ui())
		self.fliph_var = tk.BooleanVar(value=False)
		self.flipv_var = tk.BooleanVar(value=False)
		ttk.Checkbutton(rf, text="Flip H", variable=self.fliph_var, command=self._sync_clip_from_ui).pack(
			side="left", padx=(0, 6)
		)
		ttk.Checkbutton(rf, text="Flip V", variable=self.flipv_var, command=self._sync_clip_from_ui).pack(side="left")

		ttk.Label(tgrid, text="Framing").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=2)
		self.framing_var = tk.StringVar(value=FRAMING_OPTIONS[0][0])
		frm_cb = ttk.Combobox(
			tgrid, textvariable=self.framing_var, values=[x[0] for x in FRAMING_OPTIONS], state="readonly"
		)
		frm_cb.grid(row=1, column=1, sticky="ew", pady=2)
		frm_cb.bind("<<ComboboxSelected>>", lambda _e: self._sync_clip_from_ui())

		ttk.Label(tgrid, text="Crop X / Y").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=2)
		cxy = ttk.Frame(tgrid)
		cxy.grid(row=2, column=1, sticky="ew", pady=2)
		cxy.columnconfigure(0, weight=1)
		cxy.columnconfigure(1, weight=1)
		self.cropx_var = tk.DoubleVar(value=0.5)
		self.cropy_var = tk.DoubleVar(value=0.5)
		self.cropx_scale = ttk.Scale(
			cxy, from_=0.0, to=1.0, variable=self.cropx_var, command=lambda _v: self._sync_clip_from_ui()
		)
		self.cropx_scale.grid(row=0, column=0, sticky="ew", padx=(0, 6))
		self.cropy_scale = ttk.Scale(
			cxy, from_=0.0, to=1.0, variable=self.cropy_var, command=lambda _v: self._sync_clip_from_ui()
		)
		self.cropy_scale.grid(row=0, column=1, sticky="ew")

		ttk.Label(tgrid, text="Crop zoom").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=2)
		self.zoom_crop_var = tk.DoubleVar(value=1.0)
		self.zoom_scale = ttk.Scale(
			tgrid,
			from_=1.0,
			to=3.0,
			variable=self.zoom_crop_var,
			command=lambda _v: self._sync_clip_from_ui(),
		)
		self.zoom_scale.grid(row=3, column=1, sticky="ew", pady=2)

		# Queued clips
		ttk.Label(box, text="Queued clips", style="Section.TLabel").grid(row=8, column=0, sticky="w", pady=(2, 3))
		self.queue_lb = tk.Listbox(
			box,
			height=5,
			bg=C_BASE,
			fg=C_FG,
			selectbackground=C_ACCENT,
			selectforeground=C_FG_BRIGHT,
			relief="flat",
			highlightthickness=1,
			highlightbackground=C_BORDER,
			font=self._mono_font,
			exportselection=False,
		)
		self.queue_lb.grid(row=9, column=0, sticky="ew", pady=(0, 4))
		self.queue_lb.bind("<<ListboxSelect>>", self._on_queue_selected)

		qbtns = ttk.Frame(box)
		qbtns.grid(row=10, column=0, sticky="ew")
		ttk.Button(qbtns, text="Duplicate", style="Compact.TButton", command=self._duplicate_selected_clip).pack(
			side="left", padx=(0, 4)
		)
		ttk.Button(qbtns, text="Remove", style="Compact.TButton", command=self._remove_selected_clip).pack(side="left")

		self._refresh_cutout_list()
		self._refresh_queue_list()
		return wrap

	def _build_statusbar(self) -> None:
		ttk.Separator(self, orient="horizontal").pack(side="bottom", fill="x")
		bar = ttk.Frame(self, style="Raised.TFrame", padding=(8, 4))
		bar.pack(side="bottom", fill="x")

		self.status_var = tk.StringVar(value="Ready.")
		ttk.Label(bar, textvariable=self.status_var, style="RaisedMono.TLabel").pack(side="left", fill="x", expand=True)

		self.fetch_progress = ttk.Progressbar(bar, mode="determinate", length=180, maximum=100)
		self.fetch_progress.pack(side="right", padx=(8, 0))
		self.fetch_progress.pack_forget()

	def _bind_shortcuts(self) -> None:
		self.bind("<KeyPress>", self._on_key_press)
		self.bind("<Control-o>", lambda _e: self._choose_video_file())
		self.bind("<Control-s>", lambda _e: self._choose_save_project())

	def _on_key_press(self, event: tk.Event[tk.Misc]) -> None:
		focused = self.focus_get()
		if isinstance(focused, tk.Entry | ttk.Entry | ttk.Spinbox | tk.Text | ttk.Combobox):
			return
		ks = event.keysym
		shift = bool(int(event.state) & 0x1)
		step = 10 if shift else 1
		if ks == "space":
			self._toggle_loop_preview(seam_only=False)
		elif ks == "Left":
			self._step_frame(-step)
		elif ks == "Right":
			self._step_frame(step)
		elif ks in ("i", "I"):
			self._set_in_current()
		elif ks in ("o", "O"):
			self._set_out_current()
		elif ks == "0":
			self._set_frame0_current()

	def _set_status(self, text: str) -> None:
		self.status_var.set(text)

	def _set_fetch_progress(self, frac: float | None, msg: str) -> None:
		self._set_status(msg)
		if not self.fetch_progress.winfo_ismapped():
			self.fetch_progress.pack(side="right", padx=(8, 0))
		if frac is None:
			if str(self.fetch_progress["mode"]) != "indeterminate":
				self.fetch_progress.configure(mode="indeterminate")
				self.fetch_progress.start(14)
		else:
			if str(self.fetch_progress["mode"]) != "determinate":
				self.fetch_progress.stop()
				self.fetch_progress.configure(mode="determinate")
			self.fetch_progress["value"] = max(0.0, min(100.0, frac * 100.0))

	def _hide_fetch_progress(self) -> None:
		self.fetch_progress.stop()
		self.fetch_progress.configure(mode="determinate", value=0)
		self.fetch_progress.pack_forget()

	# ---- Source loading & URL fetching ----

	def _choose_video_file(self) -> None:
		selected = filedialog.askopenfilename(
			parent=self,
			title="Open Video",
			filetypes=[
				("Video and GIF files", "*.mp4 *.mkv *.webm *.mov *.avi *.gif"),
				("All files", "*.*"),
			],
		)
		if selected:
			self._load_video_path(Path(selected))

	def _on_fetch_or_cancel(self) -> None:
		if self._fetch_cancel is not None:
			self._fetch_cancel.set()
			self._set_status("Cancelling download...")
			return

		url = self.url_var.get().strip()
		if not url:
			self._set_status("Paste a video URL first.")
			return

		self._stop_loop_preview()
		cancel = threading.Event()
		self._fetch_cancel = cancel
		self.fetch_btn.configure(text="Cancel", style="Danger.TButton")
		self._set_fetch_progress(None, "Resolving URL...")

		def _worker() -> None:
			try:
				path = download_url(
					url,
					on_progress=lambda f, m: self._post(lambda f=f, m=m: self._set_fetch_progress(f, m)),
					cancel_event=cancel,
				)
				self._post(lambda: self._set_fetch_progress(None, "Probing video..."))
				info = probe_video(path, source_url=url)
				self._post(lambda: self._finish_url_fetch(info, None))
			except Exception as exc:
				self._post(lambda err=str(exc): self._finish_url_fetch(None, err))

		threading.Thread(target=_worker, daemon=True).start()

	def _finish_url_fetch(self, info: VideoInfo | None, err: str | None) -> None:
		self._fetch_cancel = None
		self.fetch_btn.configure(text="Fetch", style="Primary.TButton")
		self._hide_fetch_progress()
		if err or info is None:
			self._set_status(f"Fetch failed: {err}")
			return
		self._apply_loaded_video(info, keep_clips=False)

	def _load_video_path(self, path: Path, source_url: str = "", keep_clips: bool = False) -> None:
		self._stop_loop_preview()
		try:
			info = probe_video(path, source_url=source_url)
		except Exception as exc:
			self._set_status(f"Open failed: {exc}")
			return
		self._apply_loaded_video(info, keep_clips=keep_clips)

	def _apply_loaded_video(self, info: VideoInfo, keep_clips: bool = False) -> None:
		self.video = info
		self.config_obj.source_path = str(info.path)
		if info.source_url:
			self.config_obj.source_url = info.source_url

		max_f = max(0, info.frame_count - 1)
		for sp in (self.frame_spin, self.in_spin, self.out_spin, self.f0_spin):
			sp.configure(from_=0, to=max_f)

		self.source_meta_var.set(
			f"{info.width}x{info.height} | {info.fps:.2f} fps | {info.frame_count} f | {format_timestamp(info.duration)}"
		)

		if not keep_clips:
			default_end = min(max_f, max(1, round(info.fps * 2.0) - 1))
			self.current_clip = ClipSpec(name="01-clip", start_frame=0, end_frame=default_end)
			self.config_obj.clips = [replace(self.current_clip)]
			self._selected_queue_idx = 0
			self.config_obj.matrix_fps = info.suggested_fps_list()
			default_out = default_gifs_root() / slugify(info.path.stem, "clips")
			self.config_obj.output_dir = str(default_out)
			self.export_panel.load_from_config(self.config_obj)
			self._load_clip_into_ui(self.current_clip)
			self._refresh_queue_list()

		self._seek_to_frame(self.current_clip.start_frame)
		self._update_export_plan()
		self._set_status(f"Loaded {info.path.name} ({info.width}x{info.height}, {info.fps:.2f} fps)")

	# ---- Frame scrubbing & filmstrip ----

	def _step_frame(self, delta: int) -> None:
		if self.video is None:
			return
		self._seek_to_frame(max(0, min(self.video.frame_count - 1, self._current_frame + delta)))

	def _on_frame_spin_changed(self) -> None:
		if self.video is None:
			return
		try:
			val = int(self.frame_var.get())
		except (tk.TclError, ValueError):
			return
		if val != self._current_frame:
			self._seek_to_frame(val)

	def _on_thumb_click(self, slot: int) -> None:
		if 0 <= slot < len(self._thumb_frame_nums) and self._thumb_frame_nums[slot] >= 0:
			self._seek_to_frame(self._thumb_frame_nums[slot])

	def _seek_to_frame(self, frame_idx: int) -> None:
		if self.video is None:
			return
		self._stop_loop_preview()
		clamped = max(0, min(frame_idx, self.video.frame_count - 1))
		self._current_frame = clamped
		if self.frame_var.get() != clamped:
			self.frame_var.set(clamped)
		self.time_var.set(format_timestamp(self.video.frame_to_seconds(clamped)))
		self._refresh_timeline()

		self._frame_req_id += 1
		req_id = self._frame_req_id
		vid = self.video

		def _fetch_frame() -> None:
			try:
				png = extract_frame_png(vid, clamped, max_dim=720)
				self._post(lambda: self._apply_frame(req_id, clamped, png))
			except Exception as exc:
				self._post(lambda err=str(exc): self._set_status(f"Frame error: {err}"))

		threading.Thread(target=_fetch_frame, daemon=True).start()
		self._refresh_filmstrip_async(clamped)

	def _apply_frame(self, req_id: int, frame_idx: int, png: bytes) -> None:
		if req_id != self._frame_req_id or self.video is None:
			return
		hud = f"F {frame_idx}/{self.video.frame_count - 1} | {format_timestamp(self.video.frame_to_seconds(frame_idx))}"
		self.preview.set_source_frame(png, self.video.width, self.video.height, self.current_clip, hud)

	def _refresh_filmstrip_async(self, center: int) -> None:
		if self.video is None:
			return
		self._strip_req_id += 1
		req_id = self._strip_req_id
		vid = self.video

		def _worker() -> None:
			try:
				items = extract_filmstrip(vid, center, radius=3, step=1, thumb_size=84)
				self._post(lambda: self._apply_filmstrip(req_id, center, items))
			except Exception:
				pass

		threading.Thread(target=_worker, daemon=True).start()

	def _apply_filmstrip(self, req_id: int, center: int, items: list[tuple[int, bytes]]) -> None:
		if req_id != self._strip_req_id:
			return
		by_frame = dict(items)
		for slot, (box, pic_lbl, num_lbl) in enumerate(self._thumb_slots):
			fnum = center + (slot - 3)
			if fnum in by_frame:
				self._thumb_frame_nums[slot] = fnum
				img = pil_from_png(by_frame[fnum])
				if img is not None:
					img.thumbnail((64, 46), Image.Resampling.BILINEAR)
					photo = ImageTk.PhotoImage(img)
					self._thumb_photos[slot] = photo
					pic_lbl.configure(image=photo, width=64, height=46)
				num_lbl.configure(text=str(fnum), fg=C_FG_BRIGHT if fnum == center else C_FG)
				box.configure(highlightbackground=C_ACCENT_BRIGHT if fnum == center else C_BORDER)
			else:
				self._thumb_frame_nums[slot] = -1
				self._thumb_photos[slot] = None
				pic_lbl.configure(image="", width=64, height=46)
				num_lbl.configure(text="-", fg=C_FG)
				box.configure(highlightbackground=C_BORDER)

	# ---- Live assembled loop playback ----

	def _toggle_loop_preview(self, seam_only: bool) -> None:
		if self._loop_after_id is not None:
			self._stop_loop_preview()
			return
		if self.video is None:
			return
		self._sync_clip_from_ui()
		self.play_btn.configure(text="Building...", state="disabled")
		self.seam_btn.configure(state="disabled")
		vid = self.video
		clip = replace(self.current_clip, exclusions=list(self.current_clip.exclusions))
		preview_fps = min(16, max(8, round(vid.fps)))
		self._set_status("Rendering seamless loop preview...")

		def _worker() -> None:
			try:
				raw_frames = render_loop_preview_frames(vid, clip, max_dim=440, preview_fps=preview_fps)
				imgs = [im for im in (pil_from_png(b) for b in raw_frames) if im is not None]
				self._post(lambda: self._start_loop_playback(imgs, preview_fps, seam_only, None))
			except Exception as exc:
				self._post(lambda err=str(exc): self._start_loop_playback([], preview_fps, seam_only, err))

		threading.Thread(target=_worker, daemon=True).start()

	def _start_loop_playback(self, frames: list[Image.Image], fps: int, seam_only: bool, err: str | None) -> None:
		self.play_btn.configure(state="normal")
		self.seam_btn.configure(state="normal")
		if err or not frames:
			self.play_btn.configure(text="Play Loop")
			self._set_status(f"Loop preview failed: {err or 'no frames'}")
			return
		self._loop_frames = frames
		self._loop_idx = max(0, len(frames) - 8) if seam_only else 0
		self.play_btn.configure(text="Stop")
		interval_ms = max(25, round(1000 / max(1, fps)))
		self._set_status(f"Playing loop ({len(frames)} frames @ {fps} fps)")
		self._tick_loop(interval_ms)

	def _tick_loop(self, interval_ms: int) -> None:
		if not self._loop_frames:
			self._loop_after_id = None
			return
		img = self._loop_frames[self._loop_idx]
		tag = "SEAM -> " if self._loop_idx >= len(self._loop_frames) - 4 or self._loop_idx < 4 else ""
		self.preview.set_loop_frame(img, f"LOOP {tag}{self._loop_idx + 1}/{len(self._loop_frames)}")
		self._loop_idx = (self._loop_idx + 1) % len(self._loop_frames)
		self._loop_after_id = self.after(interval_ms, lambda: self._tick_loop(interval_ms))

	def _stop_loop_preview(self) -> None:
		if self._loop_after_id is not None:
			self.after_cancel(self._loop_after_id)
			self._loop_after_id = None
		self._loop_frames = []
		self.play_btn.configure(text="Play Loop", state="normal")
		self.seam_btn.configure(state="normal")

	# ---- Clip editing & markers ----

	def _set_in_current(self) -> None:
		self.in_var.set(self._current_frame)
		if self.out_var.get() < self._current_frame:
			self.out_var.set(self._current_frame)
		self._sync_clip_from_ui()

	def _set_out_current(self) -> None:
		self.out_var.set(self._current_frame)
		if self.in_var.get() > self._current_frame:
			self.in_var.set(self._current_frame)
		self._sync_clip_from_ui()

	def _set_frame0_current(self) -> None:
		self.f0_enabled_var.set(True)
		self.f0_var.set(self._current_frame)
		self._sync_clip_from_ui()

	def _mark_cut_start(self) -> None:
		self._pending_cut_start = self._current_frame
		self._refresh_timeline()
		self._set_status(f"Cut start: frame {self._current_frame}. Move playhead and click Cut End.")

	def _mark_cut_end(self) -> None:
		if self._pending_cut_start is None:
			self._set_status("Set Cut Start first.")
			return
		rng = CutRange(self._pending_cut_start, self._current_frame).normalized()
		self._pending_cut_start = None
		self.current_clip.exclusions.append(rng)
		self._refresh_cutout_list()
		self._sync_clip_from_ui()
		self._set_status(f"Added cutout {rng.start}..{rng.end}")

	def _clear_cutouts(self) -> None:
		self.current_clip.exclusions.clear()
		self._pending_cut_start = None
		self._refresh_cutout_list()
		self._sync_clip_from_ui()

	def _remove_selected_cutout(self) -> None:
		sel = self.cutout_lb.curselection()
		if not sel:
			return
		idx = int(sel[0])
		if 0 <= idx < len(self.current_clip.exclusions):
			self.current_clip.exclusions.pop(idx)
			self._refresh_cutout_list()
			self._sync_clip_from_ui()

	def _refresh_cutout_list(self) -> None:
		self.cutout_lb.delete(0, "end")
		if not self.current_clip.exclusions:
			self.cutout_lb.insert("end", " (none)")
			return
		for cut in self.current_clip.exclusions:
			self.cutout_lb.insert("end", f" Frames {cut.start}..{cut.end} ({cut.end - cut.start + 1} f)")

	def _on_canvas_crop_drag(self, cx: float, cy: float) -> None:
		self._suppress_clip_sync = True
		try:
			self.cropx_var.set(cx)
			self.cropy_var.set(cy)
		finally:
			self._suppress_clip_sync = False
		self._sync_clip_from_ui()

	def _safe_int(self, var: tk.IntVar, fallback: int) -> int:
		try:
			return int(var.get())
		except (tk.TclError, ValueError):
			return fallback

	def _sync_clip_from_ui(self) -> None:
		if self._suppress_clip_sync:
			return
		c = self.current_clip
		c.name = self.clip_name_var.get().strip() or "clip"
		c.start_frame = self._safe_int(self.in_var, c.start_frame)
		c.end_frame = self._safe_int(self.out_var, c.end_frame)
		c.loop_mode = dict(LOOP_OPTIONS).get(self.loop_var.get(), LoopMode.STRAIGHT)
		fade_v = max(2, self._safe_int(self.fade_var, 8))
		c.crossfade_frames = fade_v
		c.black_fade_frames = fade_v
		c.black_pad_frames = max(1, self._safe_int(self.pad_var, 2))
		use_f0 = bool(self.f0_enabled_var.get())
		self.f0_spin.configure(state="normal" if use_f0 else "disabled")
		c.start_offset_frame = self._safe_int(self.f0_var, 0) if use_f0 else None
		c.rotation = dict(ROTATION_LABELS).get(self.rot_var.get(), 0)
		c.flip_h = bool(self.fliph_var.get())
		c.flip_v = bool(self.flipv_var.get())
		c.framing = dict(FRAMING_OPTIONS).get(self.framing_var.get(), FramingMode.FULL)
		c.crop_x = float(self.cropx_var.get())
		c.crop_y = float(self.cropy_var.get())
		c.crop_zoom = float(self.zoom_crop_var.get())

		is_crop = c.framing in (FramingMode.CROP_1X1, FramingMode.CROP_17X6, FramingMode.CROP_5X2)
		st_crop = "normal" if is_crop else "disabled"
		self.cropx_scale.configure(state=st_crop)
		self.cropy_scale.configure(state=st_crop)
		self.zoom_scale.configure(state=st_crop)
		self.fade_spin.configure(
			state="normal" if c.loop_mode in (LoopMode.CROSSFADE, LoopMode.BLACK_FADE) else "disabled"
		)
		self.pad_spin.configure(state="normal" if c.loop_mode == LoopMode.BLACK_FADE else "disabled")

		segs = resolve_kept_segments(c.start_frame, c.end_frame, c.exclusions)
		kept = sum(hi - lo + 1 for lo, hi in segs)
		fps = self.video.fps if self.video else 24.0
		self.clip_len_var.set(f"{kept} f ({kept / fps:.2f}s)")

		if self._selected_queue_idx is not None and 0 <= self._selected_queue_idx < len(self.config_obj.clips):
			self.config_obj.clips[self._selected_queue_idx] = replace(c, exclusions=list(c.exclusions))

		self._refresh_timeline()
		self.preview.update_clip_overlay(c)
		self._update_export_plan()

	def _load_clip_into_ui(self, clip: ClipSpec) -> None:
		self._suppress_clip_sync = True
		try:
			self.current_clip = replace(clip, exclusions=list(clip.exclusions))
			self.clip_name_var.set(clip.name)
			self.in_var.set(clip.start_frame)
			self.out_var.set(clip.end_frame)
			for lbl, mode in LOOP_OPTIONS:
				if mode == clip.loop_mode:
					self.loop_var.set(lbl)
			self.fade_var.set(clip.crossfade_frames if clip.loop_mode == LoopMode.CROSSFADE else clip.black_fade_frames)
			self.pad_var.set(clip.black_pad_frames)
			self.f0_enabled_var.set(clip.start_offset_frame is not None)
			if clip.start_offset_frame is not None:
				self.f0_var.set(clip.start_offset_frame)
			for lbl, deg in ROTATION_LABELS:
				if deg == clip.rotation:
					self.rot_var.set(lbl)
			self.fliph_var.set(clip.flip_h)
			self.flipv_var.set(clip.flip_v)
			for lbl, frm in FRAMING_OPTIONS:
				if frm == clip.framing:
					self.framing_var.set(lbl)
			self.cropx_var.set(clip.crop_x)
			self.cropy_var.set(clip.crop_y)
			self.zoom_crop_var.set(clip.crop_zoom)
			self._refresh_cutout_list()
		finally:
			self._suppress_clip_sync = False
		self._sync_clip_from_ui()

	def _refresh_timeline(self) -> None:
		total = self.video.frame_count if self.video else 1
		self.timeline.configure_state(
			total,
			self._current_frame,
			self.current_clip,
			zoom_clip=bool(self.zoom_var.get()),
			pending_cut_start=self._pending_cut_start,
		)

	# ---- Clip queue ----

	def _save_clip_to_queue(self) -> None:
		self._sync_clip_from_ui()
		snap = replace(self.current_clip, exclusions=list(self.current_clip.exclusions))
		if self._selected_queue_idx is not None and 0 <= self._selected_queue_idx < len(self.config_obj.clips):
			self.config_obj.clips[self._selected_queue_idx] = snap
		else:
			self.config_obj.clips.append(snap)
			self._selected_queue_idx = len(self.config_obj.clips) - 1
		self._refresh_queue_list()
		self._update_export_plan()
		self._set_status(f"Saved '{snap.clean_name()}' ({len(self.config_obj.clips)} queued)")

	def _new_clip(self) -> None:
		idx = len(self.config_obj.clips) + 1
		end_f = self._current_frame + 47
		if self.video:
			end_f = min(self.video.frame_count - 1, end_f)
		fresh = ClipSpec(name=f"{idx:02d}-clip", start_frame=self._current_frame, end_frame=end_f)
		self.config_obj.clips.append(fresh)
		self._selected_queue_idx = len(self.config_obj.clips) - 1
		self._load_clip_into_ui(fresh)
		self._refresh_queue_list()
		self._update_export_plan()

	def _duplicate_selected_clip(self) -> None:
		self._sync_clip_from_ui()
		dup = replace(
			self.current_clip,
			name=f"{self.current_clip.clean_name()}-copy",
			exclusions=list(self.current_clip.exclusions),
		)
		self.config_obj.clips.append(dup)
		self._selected_queue_idx = len(self.config_obj.clips) - 1
		self._load_clip_into_ui(dup)
		self._refresh_queue_list()
		self._update_export_plan()

	def _remove_selected_clip(self) -> None:
		if self._selected_queue_idx is None or not self.config_obj.clips:
			return
		self.config_obj.clips.pop(self._selected_queue_idx)
		if self.config_obj.clips:
			self._selected_queue_idx = min(self._selected_queue_idx, len(self.config_obj.clips) - 1)
			self._load_clip_into_ui(self.config_obj.clips[self._selected_queue_idx])
		else:
			self._selected_queue_idx = None
		self._refresh_queue_list()
		self._update_export_plan()

	def _refresh_queue_list(self) -> None:
		self.queue_lb.delete(0, "end")
		for clip in self.config_obj.clips:
			rot_tag = f" {clip.rotation}d" if clip.rotation else ""
			line = f" {clip.clean_name():<20} {clip.start_frame}..{clip.end_frame} {clip.loop_mode}{rot_tag}"
			self.queue_lb.insert("end", line)
		if self._selected_queue_idx is not None and 0 <= self._selected_queue_idx < len(self.config_obj.clips):
			self.queue_lb.selection_set(self._selected_queue_idx)

	def _on_queue_selected(self, _event: tk.Event[tk.Listbox]) -> None:
		sel = self.queue_lb.curselection()
		if not sel:
			return
		idx = int(sel[0])
		if idx == self._selected_queue_idx or not (0 <= idx < len(self.config_obj.clips)):
			return
		self._selected_queue_idx = idx
		self._load_clip_into_ui(self.config_obj.clips[idx])
		self._seek_to_frame(self.current_clip.start_frame)

	# ---- Project save / load ----

	def _choose_save_project(self) -> None:
		self._sync_clip_from_ui()
		self.export_panel.apply_to_config(self.config_obj)
		target = filedialog.asksaveasfilename(
			parent=self,
			title="Save GIF Studio Project",
			defaultextension=".gifstudio.json",
			initialfile="project.gifstudio.json",
			filetypes=[("GIF Studio project", "*.json"), ("All files", "*.*")],
		)
		if target:
			p = Path(target)
			self.config_obj.save(p)
			self._set_status(f"Saved project: {p.name}")

	def _choose_load_project(self) -> None:
		target = filedialog.askopenfilename(
			parent=self,
			title="Load GIF Studio Project",
			filetypes=[("GIF Studio project", "*.json"), ("All files", "*.*")],
		)
		if target:
			self._load_project_file(Path(target))

	def _load_project_file(self, path: Path) -> None:
		try:
			cfg = ProjectConfig.load(path)
		except Exception as exc:
			self._set_status(f"Project load failed: {exc}")
			return
		self.config_obj = cfg
		self.export_panel.load_from_config(cfg)
		if cfg.source_url:
			self.url_var.set(cfg.source_url)
		if cfg.source_path and Path(cfg.source_path).is_file():
			self._load_video_path(Path(cfg.source_path), source_url=cfg.source_url, keep_clips=True)
		if cfg.clips:
			self._selected_queue_idx = 0
			self._load_clip_into_ui(cfg.clips[0])
			if self.video is not None:
				self._seek_to_frame(self.current_clip.start_frame)
		self._refresh_queue_list()
		self._update_export_plan()

	# ---- Export ----

	def _choose_output_dir(self) -> None:
		folder = filedialog.askdirectory(parent=self, title="Select Output Folder")
		if folder:
			self.export_panel.set_output_dir(Path(folder))

	def _open_output_dir(self) -> None:
		self.export_panel.apply_to_config(self.config_obj)
		open_in_file_manager(self.config_obj.resolved_output_dir())

	def _update_export_plan(self) -> None:
		self.export_panel.apply_to_config(self.config_obj)
		if self.video is None or not self.config_obj.clips:
			self.export_panel.set_plan_text("0 files planned")
			return
		jobs = plan_export_jobs(self.video, self.config_obj)
		self.export_panel.set_plan_text(
			f"{len(jobs)} files ({len(self.config_obj.clips)} clips) -> {self.config_obj.resolved_output_dir()}"
		)

	def _start_batch_export(self) -> None:
		if self.video is None:
			self._set_status("Load a video before exporting.")
			return
		self._sync_clip_from_ui()
		self.export_panel.apply_to_config(self.config_obj)
		if not self.config_obj.clips:
			self._save_clip_to_queue()
		jobs = plan_export_jobs(self.video, self.config_obj)
		if not jobs:
			self._set_status("Select at least one format preset.")
			return

		self._stop_loop_preview()
		cancel = threading.Event()
		self._export_cancel = cancel
		self.export_panel.set_busy(True)
		self.export_panel.clear_log()
		self.export_panel.set_progress(0.0, f"0/{len(jobs)}")
		self._set_status(f"Exporting {len(jobs)} files...")

		vid = self.video
		cfg = self.config_obj

		def _on_prog(done: int, total: int, msg: str) -> None:
			self._post(lambda d=done, t=total, m=msg: self._on_export_progress(d, t, m))

		def _worker() -> None:
			try:
				results = run_batch_export(vid, cfg, on_progress=_on_prog, cancel_event=cancel)
				self._post(lambda: self._on_export_finished(results, None))
			except Exception as exc:
				self._post(lambda err=str(exc): self._on_export_finished([], err))

		threading.Thread(target=_worker, daemon=True).start()

	def _on_export_progress(self, done: int, total: int, msg: str) -> None:
		self.export_panel.set_progress(done / max(1, total), f"{done}/{total}")
		self.export_panel.append_log(msg)

	def _on_export_finished(self, results: list[ExportResult], err: str | None) -> None:
		self.export_panel.set_busy(False)
		if err:
			self._set_status(f"Export failed: {err}")
			self.export_panel.append_log(f"ERROR: {err}")
			return
		if self._export_cancel and self._export_cancel.is_set():
			self._set_status("Export cancelled.")
			self.export_panel.set_progress(0.0, "Cancelled")
			return
		total_b = sum(r.size_bytes for r in results)
		out_dir = self.config_obj.resolved_output_dir()
		self.export_panel.set_progress(1.0, f"Done ({len(results)})")
		self._set_status(f"Exported {len(results)} files ({human_bytes(total_b)}) -> {out_dir}")

	def _cancel_export(self) -> None:
		if self._export_cancel:
			self._export_cancel.set()
			self._set_status("Cancelling export...")


def run_gui(initial_source: str | None = None, initial_project: Path | None = None) -> int:
	win = GifStudioWindow(initial_source=initial_source, initial_project=initial_project)
	win.mainloop()
	return 0
