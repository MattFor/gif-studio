"""Cross-platform Tkinter main application window for GIF Studio."""

from __future__ import annotations

from collections.abc import Callable
import contextlib
from dataclasses import replace
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import traceback
from urllib.parse import unquote, urlparse

from PIL import Image, ImageTk

from gif_studio import __version__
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
	wheel_steps,
)
from gif_studio.gui.timeline import TimelineBar
from gif_studio.gui.worker import LatestJobRunner, LruCache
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
	load_settings,
	open_in_file_manager,
	save_settings,
	slugify,
	subprocess_hidden_kwargs,
)
from gif_studio.pipeline import (
	loop_source_frames,
	render_loop_preview_frames,
	resolve_kept_segments,
	run_batch_export,
)
from gif_studio.presets import plan_export_jobs
from gif_studio.probe import (
	MediaToolError,
	download_url,
	extract_frames,
	first_visible_frame,
	install_hint,
	probe_video,
	require_binary,
)

IS_MAC = sys.platform == "darwin"
MOD = "Command" if IS_MAC else "Control"
MOD_LABEL = "Cmd" if IS_MAC else "Ctrl"
VIDEO_TYPES = "*.mp4 *.mkv *.webm *.mov *.avi *.m4v *.gif"
STRIP_RADIUS = 3
STRIP_DEBOUNCE_MS = 120

SHORTCUTS = f"""Space\tPlay or stop the loop preview
Left / Right\tStep 1 frame (Shift: 10)
Home / End\tFirst / last frame
[ / ]\tJump to In / Out
I / O\tSet In / Out at the playhead
0\tSet Frame 0 at the playhead
Esc\tStop preview, leave a text field
Mouse wheel\tStep frames (on a crop: zoom)
Drag In/Out\tMove a range edge on the timeline
{MOD_LABEL}+O\tOpen video
{MOD_LABEL}+L\tPaste a link and fetch
{MOD_LABEL}+V\tOpen a copied link or file path
{MOD_LABEL}+Shift+O\tOpen project
{MOD_LABEL}+S / {MOD_LABEL}+Shift+S\tSave project / Save as
{MOD_LABEL}+E\tExport all queued clips
F1\tThis list"""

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


def ui_scale(root: tk.Tk) -> float:
	"""Return the factor for pixel sizes: Tk scales fonts with the screen DPI, but not pixel widths."""
	override = os.environ.get("GIF_STUDIO_SCALE", "")
	try:
		forced = float(override) if override else 0.0
	except ValueError:
		forced = 0.0
	if 0.5 <= forced <= 4.0:
		root.tk.call("tk", "scaling", forced * 96 / 72)
		return forced
	if IS_MAC:
		return 1.0  # macOS scales Retina screens itself
	return max(1.0, root.winfo_fpixels("1i") / 96.0)


def _queue_line(clip: ClipSpec) -> str:
	rot_tag = f" {clip.rotation}d" if clip.rotation else ""
	return f" {clip.clean_name():<20} {clip.start_frame}..{clip.end_frame} {clip.loop_mode}{rot_tag}"


class GifStudioWindow(tk.Tk):
	"""Dense, cross-platform dark Tkinter workbench for seamless GIF creation."""

	def __init__(self, initial_source: str | None = None, initial_project: Path | None = None) -> None:
		super().__init__(className="gif-studio")
		self._settings = load_settings()
		self._scale = ui_scale(self)
		self._thumb_w, self._thumb_h = self._px(64), self._px(46)
		self.title("GIF Studio")
		self._apply_start_geometry()
		self._load_window_icon()

		apply_dark_theme(self, self._scale)
		_, _, self._mono_font = ui_fonts()

		self.video: VideoInfo | None = None
		self.config_obj: ProjectConfig = ProjectConfig()
		self.config_obj.apply_export_settings(self._settings.get("export") or {})
		self.current_clip: ClipSpec = ClipSpec(name="01-clip", start_frame=0, end_frame=47)
		self._selected_queue_idx: int | None = None
		self._current_frame: int = 0
		self._pending_cut_start: int | None = None
		self._suppress_clip_sync: bool = False
		self._project_path: Path | None = None
		self._dirty: bool = False

		# Background & animation state
		self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
		self._frame_runner = LatestJobRunner(self._post)
		self._strip_runner = LatestJobRunner(self._post)
		self._frame_cache: LruCache[int, Image.Image] = LruCache(40)
		self._shown_frame: int | None = None
		self._preview_wanted: int | None = None
		self._strip_after_id: str | None = None
		self._load_seq: int = 0
		self._open_seq: int = 0  # bumped by every video open, fetch and project load; older results are dropped
		self._activities: dict[str, tuple[float | None, str]] = {}  # status-bar tasks, oldest first
		self._loop_state: str | None = None
		self._loop_req_id: int = 0
		self._loop_cache: tuple[ClipSpec, int, list[Image.Image]] | None = None
		self._loop_frames: list[Image.Image] = []
		self._loop_idx: int = 0
		self._loop_src: tuple[list[int], float] = ([], 1.0)  # source frame per master frame, master/preview fps
		self._loop_after_id: str | None = None
		self._fetch_cancel: threading.Event | None = None
		self._export_cancel: threading.Event | None = None
		self._thumb_slots: list[tuple[tk.Frame, tk.Label, tk.Label]] = []
		self._thumb_photos: list[ImageTk.PhotoImage | None] = [None] * (2 * STRIP_RADIUS + 1)
		self._thumb_frame_nums: list[int] = [-1] * (2 * STRIP_RADIUS + 1)
		self._empty_thumb: tk.PhotoImage = tk.PhotoImage(width=1, height=1)
		self._scrollables: list[tk.Canvas] = []

		self._build_menu()
		self._build_topbar()
		self._build_body()
		self._build_statusbar()
		self._bind_shortcuts()
		self._install_wheel_router()
		self.export_panel.load_from_config(self.config_obj)  # remembered export choices

		self.protocol("WM_DELETE_WINDOW", self._on_close)
		if IS_MAC:
			self.createcommand("::tk::mac::Quit", self._on_close)
			self.createcommand("::tk::mac::OpenDocument", lambda *paths: self._open_path(str(paths[0])))
		self.after(35, self._drain_ui_queue)
		self.after(300, self._check_tools)

		if initial_project is not None:
			self.after(50, lambda: self._load_project_file(initial_project))
		elif initial_source:
			self.after(50, lambda: self._open_path(initial_source))

	def report_callback_exception(self, exc: type[BaseException], val: BaseException, tb: object) -> None:
		# Windowed builds have no console: show the error instead of losing it
		if sys.stderr is not None:
			traceback.print_exception(exc, val, tb)  # type: ignore[arg-type]
		self.status_var.set(f"Internal error: {exc.__name__}: {val}")

	def _apply_start_geometry(self) -> None:
		saved = str(self._settings.get("window", "")).split("+")[0]
		try:
			w, h = (int(v) for v in saved.split("x"))
		except ValueError:
			w, h = self._px(1280), self._px(780)
		wx, wy, ww, wh = _work_area(self)
		# Leave room for the title bar and borders on small laptop screens
		max_w, max_h = ww - 40, wh - self._px(50)
		min_w, min_h = min(self._px(980), max_w), min(self._px(600), max_h)
		w, h = max(min_w, min(w, max_w)), max(min_h, min(h, max_h))
		self.minsize(min_w, min_h)
		# Windows may place the window so its bottom hides under the taskbar
		pos = f"+{wx + (ww - w) // 2}+{wy + max(0, (wh - h - self._px(50)) // 2)}" if sys.platform == "win32" else ""
		self.geometry(f"{w}x{h}{pos}")

	def _px(self, value: float) -> int:
		return round(value * self._scale)

	def _post(self, fn: Callable[[], None]) -> None:
		self._ui_queue.put(fn)

	def _check_tools(self) -> None:
		missing: list[str] = []
		for name in ("ffmpeg", "ffprobe"):
			try:
				require_binary(name)
			except MediaToolError:
				missing.append(name)
		if missing:
			# Both tools come in the ffmpeg package, so one install line covers them
			msg = f"{' and '.join(missing)} not found. To fix: {install_hint('ffmpeg')}"
			self._set_status(msg)
			messagebox.showwarning(
				"ffmpeg is missing",
				f"GIF Studio needs ffmpeg and ffprobe to read and write video.\n\n{msg}\n\n"
				"Install it, then open a video again. No restart is needed.",
				parent=self,
			)

	def _open_path(self, raw: str) -> None:
		"""Open a video, project file, or link given on the command line, pasted, or dropped on the Dock."""
		text = raw.strip().strip('"')
		if text.startswith(("http://", "https://")):
			self.url_var.set(text)
			self._start_fetch(text)
			return
		if text.startswith("file://"):
			text = unquote(urlparse(text).path)
			if sys.platform == "win32" and len(text) > 2 and text[0] == "/" and text[2] == ":":
				text = text[1:]
		path = Path(text).expanduser()
		if path.suffix.lower() == ".json":
			self._load_project_file(path)
		else:
			self._load_video_path(path)

	def _mark_dirty(self, dirty: bool = True) -> None:
		if self._dirty != dirty:
			self._dirty = dirty
			self._update_title()

	def _update_title(self) -> None:
		name = self._project_path.name if self._project_path else (self.video.path.name if self.video else "")
		mark = " *" if self._dirty and self._project_path else ""
		self.title(f"{name}{mark} - GIF Studio" if name else "GIF Studio")

	def _build_menu(self) -> None:
		menubar = tk.Menu(self)
		if not IS_MAC and sys.platform != "win32":
			# X11 menus take colours; native Windows and macOS menus ignore them
			menubar.configure(
				bg=C_RAISED, fg=C_FG, activebackground=C_ACCENT, activeforeground=C_FG_BRIGHT, bd=0, relief="flat"
			)

		def sub(label: str) -> tk.Menu:
			menu = tk.Menu(menubar, tearoff=False)
			if not IS_MAC and sys.platform != "win32":
				menu.configure(bg=C_RAISED, fg=C_FG, activebackground=C_ACCENT, activeforeground=C_FG_BRIGHT, bd=1)
			menubar.add_cascade(label=label, menu=menu)
			return menu

		file_m = sub("File")
		file_m.add_command(label="Open Video...", accelerator=f"{MOD_LABEL}+O", command=self._choose_video_file)
		file_m.add_command(label="Fetch Link...", accelerator=f"{MOD_LABEL}+L", command=self._focus_url)
		file_m.add_separator()
		file_m.add_command(
			label="Open Project...", accelerator=f"{MOD_LABEL}+Shift+O", command=self._choose_load_project
		)
		file_m.add_command(label="Save Project", accelerator=f"{MOD_LABEL}+S", command=self._save_project)
		file_m.add_command(
			label="Save Project As...", accelerator=f"{MOD_LABEL}+Shift+S", command=self._choose_save_project
		)
		file_m.add_separator()
		file_m.add_command(label="Export All", accelerator=f"{MOD_LABEL}+E", command=self._start_batch_export)
		file_m.add_command(label="Open Output Folder", command=self._open_output_dir)
		if not IS_MAC:
			file_m.add_separator()
			file_m.add_command(label="Quit", accelerator=f"{MOD_LABEL}+Q", command=self._on_close)

		help_m = sub("Help")
		help_m.add_command(label="Keyboard Shortcuts", accelerator="F1", command=self._show_shortcuts)
		help_m.add_command(label="About GIF Studio", command=self._show_about)
		self.configure(menu=menubar)

	def _show_shortcuts(self) -> None:
		messagebox.showinfo("Keyboard shortcuts", SHORTCUTS.replace("\t", "    "), parent=self)

	def _show_about(self) -> None:
		lines = [f"GIF Studio {__version__}", "MIT licence", "https://github.com/MattFor/gif-studio", ""]
		for name in ("ffmpeg", "yt-dlp"):
			try:
				exe = require_binary(name)
				out = subprocess.run(
					[exe, "-version" if name == "ffmpeg" else "--version"],
					capture_output=True,
					text=True,
					encoding="utf-8",
					errors="replace",
					timeout=10,
					check=False,
					**subprocess_hidden_kwargs(),
				).stdout.split("\n")[0]
				lines.append(f"{name}: {exe}\n  {out.strip()}")
			except (MediaToolError, OSError, subprocess.TimeoutExpired) as exc:
				lines.append(f"{name}: {exc}")
		messagebox.showinfo("About GIF Studio", "\n".join(lines), parent=self)

	def _focus_url(self) -> None:
		self.url_entry.focus_set()
		self.url_entry.select_range(0, "end")

	def _load_window_icon(self) -> None:
		root_candidates: list[Path] = []
		meipass = getattr(sys, "_MEIPASS", None)
		if meipass:
			root_candidates.append(Path(str(meipass)) / "data" / "gif-studio.png")
		appdir = os.environ.get("APPDIR")
		if appdir:
			root_candidates.append(Path(appdir) / "gif-studio.png")
		here = Path(__file__).resolve()
		for depth in (3, 2):
			if len(here.parents) > depth:
				root_candidates.append(here.parents[depth] / "data" / "gif-studio.png")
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
			except Exception as exc:
				self.report_callback_exception(type(exc), exc, exc.__traceback__)
		with contextlib.suppress(tk.TclError):  # window already destroyed
			self.after(35, self._drain_ui_queue)

	def _on_close(self) -> None:
		exporting = self._export_cancel is not None and not self._export_cancel.is_set()
		if exporting and not messagebox.askokcancel(
			"Export running", "An export is still running. Stop it and quit?", parent=self
		):
			return
		if not self._keep_unsaved_clips("before closing"):
			return
		self._stop_loop_preview()
		if self._fetch_cancel:
			self._fetch_cancel.set()
		if self._export_cancel:
			self._export_cancel.set()
		self.export_panel.apply_to_config(self.config_obj)
		self._settings["window"] = self.geometry().split("+")[0]
		self._settings["export"] = self.config_obj.export_settings()
		save_settings(self._settings)
		if self._export_cancel:
			# Let the running ffmpeg step end so the export deletes its temporary masters
			self.withdraw()
			self._destroy_after_export(time.monotonic() + 15.0)
			return
		self.destroy()

	def _keep_unsaved_clips(self, when: str) -> bool:
		"""Offer to save unsaved clips; False when the user cancels."""
		if not (self._dirty and self.config_obj.clips):
			return True
		answer = messagebox.askyesnocancel("Unsaved project", f"Save your clips as a project {when}?", parent=self)
		return answer is not None and (not answer or self._save_project())

	def _destroy_after_export(self, deadline: float) -> None:
		if self._export_cancel is None or time.monotonic() > deadline:
			self.destroy()
		else:
			self.after(100, lambda: self._destroy_after_export(deadline))

	# ---- Layout construction ----

	def _build_topbar(self) -> None:
		bar = ttk.Frame(self, style="Raised.TFrame", padding=(8, 6))
		bar.pack(side="top", fill="x")

		# Packed first so the long info text keeps its space and the link field shrinks instead
		self.source_meta_var = tk.StringVar(value="No video loaded")
		ttk.Label(bar, textvariable=self.source_meta_var, style="RaisedMono.TLabel").pack(side="right")

		ttk.Button(bar, text="Open Video", style="Compact.TButton", command=self._choose_video_file).pack(
			side="left", padx=(0, 4)
		)
		ttk.Button(bar, text="Open Project", style="Compact.TButton", command=self._choose_load_project).pack(
			side="left", padx=(0, 4)
		)
		ttk.Button(bar, text="Save Project", style="Compact.TButton", command=self._save_project).pack(
			side="left", padx=(0, 12)
		)

		ttk.Label(bar, text="Link", style="Raised.TLabel").pack(side="left", padx=(0, 4))
		self.url_var = tk.StringVar()
		self.url_entry = ttk.Entry(bar, textvariable=self.url_var, width=24)
		self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
		self.url_entry.bind("<Return>", lambda _e: self._on_fetch_or_cancel())

		self.fetch_btn = ttk.Button(bar, text="Fetch", style="Primary.TButton", command=self._on_fetch_or_cancel)
		self.fetch_btn.pack(side="left", padx=(0, 12))

		ttk.Separator(self, orient="horizontal").pack(side="top", fill="x")

	def _build_body(self) -> None:
		paned = ttk.Panedwindow(self, orient="horizontal")
		paned.pack(side="top", fill="both", expand=True, padx=6, pady=(6, 2))

		# Left pane: preview + filmstrip + timeline + transport
		left = ttk.Frame(paned)
		left.columnconfigure(0, weight=1)
		left.rowconfigure(0, weight=1)
		paned.add(left, weight=3)

		self.preview = PreviewCanvas(left, on_crop_changed=self._on_canvas_crop_drag, on_wheel=self._on_preview_wheel)
		self.preview.grid(row=0, column=0, sticky="nsew", pady=(0, 6))
		self.preview.set_empty_message(f"Open a video, or copy a video link and press {MOD_LABEL}+V.")

		# 7-frame centered filmstrip
		strip = ttk.Frame(left)
		strip.grid(row=1, column=0, pady=(0, 6))
		self._strip_frame = strip  # the wheel steps frames over it (see _route_wheel)
		for slot in range(2 * STRIP_RADIUS + 1):
			box = tk.Frame(strip, bg=C_RAISED, highlightthickness=1, highlightbackground=C_BORDER, padx=2, pady=2)
			box.pack(side="left", padx=2)
			pic_lbl = tk.Label(
				box, bg=C_BASE, image=self._empty_thumb, width=self._thumb_w, height=self._thumb_h, cursor="hand2"
			)
			pic_lbl.pack()
			num_lbl = tk.Label(box, text="-", bg=C_RAISED, fg=C_FG, font=self._mono_font, cursor="hand2")
			num_lbl.pack(fill="x")
			for w in (box, pic_lbl, num_lbl):
				w.bind("<Button-1>", lambda _e, s=slot: self._on_thumb_click(s))
			self._thumb_slots.append((box, pic_lbl, num_lbl))

		self.timeline = TimelineBar(left, on_seek=self._seek_to_frame, on_marker=self._on_timeline_marker)
		self.timeline.grid(row=2, column=0, sticky="ew", pady=(0, 6))

		# Transport strip
		trow = ttk.Frame(left)
		trow.grid(row=3, column=0, sticky="ew", pady=(0, 4))
		for lbl, delta in (("|<", -999999), ("-10", -10), ("-1", -1)):
			ttk.Button(
				trow, text=lbl, style="Compact.TButton", width=4, command=lambda d=delta: self._step_frame(d)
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
				trow, text=lbl, style="Compact.TButton", width=4, command=lambda d=delta: self._step_frame(d)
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
		right = ttk.Frame(paned, width=self._px(445))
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
			on_config_changed=self._on_export_config_changed,
		)
		self.notebook.add(clip_tab, text="  Clip  ")
		self.notebook.add(self.export_panel, text="  Export  ")

	def _build_clip_tab(self, parent: tk.Misc) -> ttk.Frame:
		wrap = ttk.Frame(parent)
		wrap.columnconfigure(0, weight=1)
		wrap.rowconfigure(0, weight=1)

		canvas = tk.Canvas(wrap, bg=C_BG, highlightthickness=0, bd=0)
		self._scrollables.append(canvas)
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

		# One bar for whatever runs in the background: opening, downloading, rendering, exporting
		self.activity_bar = ttk.Progressbar(bar, mode="determinate", length=self._px(180), maximum=100)

	def _bind_shortcuts(self) -> None:
		self.bind("<KeyPress>", self._on_key_press)
		for keys, fn in (
			("o", self._choose_video_file),
			("O", self._choose_load_project),
			("s", self._save_project),
			("S", self._choose_save_project),
			("e", self._start_batch_export),
			("l", self._focus_url),
			("q", self._on_close),
		):
			self.bind(f"<{MOD}-{keys}>", lambda _e, f=fn: (f(), "break")[1])
		self.bind(f"<{MOD}-v>", self._on_paste_shortcut)
		self.bind("<F1>", lambda _e: self._show_shortcuts())
		# Esc leaves a text field so the playback keys work again
		for cls in ("TEntry", "TSpinbox", "TCombobox"):
			self.bind_class(cls, "<Escape>", lambda _e: self.focus_set(), add="+")

	def _typing_focus(self) -> bool:
		try:
			focused = self.focus_get()
		except KeyError:  # Tk raises for a combobox popdown
			return True
		return isinstance(focused, tk.Entry | ttk.Entry | ttk.Spinbox | tk.Text | ttk.Combobox | tk.Listbox)

	def _on_paste_shortcut(self, _event: tk.Event[tk.Misc]) -> str | None:
		if self._typing_focus():
			return None
		try:
			text = self.clipboard_get().strip()
		except tk.TclError:
			return "break"
		first = text.splitlines()[0] if text else ""
		try:
			is_file = Path(first.strip('"')).expanduser().is_file()
		except (RuntimeError, OSError, ValueError):  # "~name" of no user, or a name the OS rejects
			is_file = False
		if first.startswith(("http://", "https://", "file://")) or is_file:
			self._open_path(first)
		else:
			self._set_status("The clipboard holds no link or video file path.")
		return "break"

	def _on_key_press(self, event: tk.Event[tk.Misc]) -> None:
		if self._typing_focus() or int(event.state) & 0x4 or (IS_MAC and int(event.state) & 0x8):
			return  # typing, or a Ctrl/Cmd shortcut
		ks = event.keysym
		shift = bool(int(event.state) & 0x1)
		step = 10 if shift else 1
		if ks == "space":
			self._toggle_loop_preview(seam_only=False)
		elif ks == "Escape":
			self._stop_loop_preview()
		elif ks == "Left":
			self._step_frame(-step)
		elif ks == "Right":
			self._step_frame(step)
		elif ks == "Home":
			self._seek_to_frame(0)
		elif ks == "End" and self.video is not None:
			self._seek_to_frame(self.video.frame_count - 1)
		elif ks == "bracketleft":
			self._seek_to_frame(self.current_clip.start_frame)
		elif ks == "bracketright":
			self._seek_to_frame(self.current_clip.end_frame)
		elif ks in ("i", "I"):
			self._set_in_current()
		elif ks in ("o", "O"):
			self._set_out_current()
		elif ks == "0":
			self._set_frame0_current()

	def _install_wheel_router(self) -> None:
		# Comboboxes and spinboxes change value on wheel, which hijacks scrolling the side panels
		for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
			self.unbind_class("TCombobox", seq)
			self.unbind_class("TSpinbox", seq)
		self._scrollables.append(self.export_panel.scroll_canvas)
		for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
			self.bind_all(seq, self._route_wheel, add="+")

	def _route_wheel(self, event: tk.Event[tk.Misc]) -> None:
		try:
			widget = self.winfo_containing(event.x_root, event.y_root)
		except KeyError:
			return  # an open combobox list is a Tcl-only widget that tkinter cannot name
		if isinstance(widget, tk.Listbox | tk.Text):
			return  # these scroll themselves
		while widget is not None:
			if widget is self._strip_frame:
				self._step_frame(wheel_steps(event) * (10 if int(event.state) & 0x1 else 1))
				return
			if isinstance(widget, tk.Canvas) and widget in self._scrollables:
				widget.yview_scroll(wheel_steps(event), "units")
				return
			widget = widget.master  # type: ignore[assignment]

	def _set_status(self, text: str) -> None:
		self.status_var.set(text)

	def _set_activity(self, key: str, frac: float | None, msg: str) -> None:
		"""Show a background task in the status bar: a moving bar while frac is None, else the share done."""
		self._activities[key] = (frac, msg)
		if key == next(reversed(self._activities)):  # the newest task owns the bar and the text
			self._set_status(msg)
		self._show_activity()

	def _end_activity(self, key: str) -> None:
		if self._activities.pop(key, None) is not None:
			self._show_activity()

	def _show_activity(self) -> None:
		bar = self.activity_bar
		if not self._activities:
			bar.stop()
			bar.configure(mode="determinate", value=0)
			bar.pack_forget()
			return
		frac, _msg = next(reversed(self._activities.values()))
		if not bar.winfo_manager():
			bar.pack(side="right", padx=(8, 0))
		if frac is None:
			if str(bar["mode"]) != "indeterminate":
				bar.configure(mode="indeterminate")
				bar.start(14)
		else:
			if str(bar["mode"]) != "determinate":
				bar.stop()
				bar.configure(mode="determinate")
			bar["value"] = max(0.0, min(100.0, frac * 100.0))

	# ---- Source loading & URL fetching ----

	def _choose_video_file(self) -> None:
		selected = filedialog.askopenfilename(
			parent=self,
			title="Open Video",
			initialdir=self._settings.get("video_dir") or None,
			filetypes=[("Video and GIF files", VIDEO_TYPES), ("All files", "*.*")],
		)
		if selected:
			self._settings["video_dir"] = str(Path(selected).parent)
			# A project whose video went missing keeps its clips: this relinks it
			relink = self._project_path is not None and self.video is None
			self._load_video_path(Path(selected), keep_clips=relink)

	def _on_fetch_or_cancel(self) -> None:
		if self._fetch_cancel is not None:
			self._fetch_cancel.set()
			self._set_status("Cancelling download...")
			return
		url = self.url_var.get().strip()
		if not url:
			self._set_status("Paste a video link first.")
			self._focus_url()
			return
		self._start_fetch(url)

	def _start_fetch(self, url: str, keep_clips: bool = False) -> None:
		if self._fetch_cancel is not None:
			self._set_status("A download is already running.")
			return
		if not keep_clips and not self._keep_unsaved_clips("before opening another video"):
			return
		self._stop_loop_preview()
		self._open_seq += 1
		token = self._open_seq
		cancel = threading.Event()
		self._fetch_cancel = cancel
		self.fetch_btn.configure(text="Cancel", style="Danger.TButton")
		self._set_activity("fetch", None, "Resolving link...")

		def _worker() -> None:
			try:
				path = download_url(
					url,
					on_progress=lambda f, m: self._post(lambda f=f, m=m: self._set_activity("fetch", f, m)),
					cancel_event=cancel,
				)
				self._post(lambda: self._set_activity("fetch", None, "Reading the downloaded video..."))
				info = probe_video(path, source_url=url)
				self._post(lambda: self._finish_url_fetch(info, None, keep_clips, token))
			except Exception as exc:
				self._post(lambda err=str(exc): self._finish_url_fetch(None, err, keep_clips, token))

		threading.Thread(target=_worker, daemon=True).start()

	def _finish_url_fetch(self, info: VideoInfo | None, err: str | None, keep_clips: bool, token: int) -> None:
		self._fetch_cancel = None
		self.fetch_btn.configure(text="Fetch", style="Primary.TButton")
		self._end_activity("fetch")
		if token != self._open_seq:
			return  # another video or project was opened meanwhile
		if err or info is None:
			self._set_status(f"Fetch failed: {err}")
			return
		self._apply_loaded_video(info, keep_clips=keep_clips)

	def _load_video_path(self, path: Path, source_url: str = "", keep_clips: bool = False) -> None:
		if not path.is_file():
			self._set_status(f"File not found: {path}")
			return
		if not keep_clips and not self._keep_unsaved_clips("before opening another video"):
			return
		self._stop_loop_preview()
		self._open_seq += 1
		token = self._open_seq
		self._set_activity(f"open-{token}", None, f"Opening {path.name}...")

		def _done(info: VideoInfo | None, err: str) -> None:
			self._end_activity(f"open-{token}")
			if token != self._open_seq:
				return  # another video or project was opened meanwhile
			if info is None:
				self._set_status(f"Open failed: {err}")
			else:
				self._apply_loaded_video(info, keep_clips=keep_clips)

		# Probing can read a whole file (WebM without a frame count), so keep it off the UI thread
		def _worker() -> None:
			try:
				info = probe_video(path, source_url=source_url)
			except Exception as exc:
				self._post(lambda err=str(exc): _done(None, err))
				return
			self._post(lambda: _done(info, ""))

		threading.Thread(target=_worker, daemon=True).start()

	def _apply_loaded_video(self, info: VideoInfo, keep_clips: bool = False) -> None:
		self._stop_loop_preview()
		self.video = info
		self._load_seq += 1
		self._frame_cache.clear()
		self._loop_cache = None
		self._shown_frame = None
		self._preview_wanted = None
		relinked = keep_clips and self.config_obj.source_path != str(info.path)
		self.config_obj.source_path = str(info.path)
		if info.source_url or not keep_clips:
			self.config_obj.source_url = info.source_url

		max_f = max(0, info.frame_count - 1)
		for sp in (self.frame_spin, self.in_spin, self.out_spin, self.f0_spin):
			sp.configure(from_=0, to=max_f)

		self.source_meta_var.set(
			f"{info.width}x{info.height} | {info.fps:.2f} fps | {info.frame_count} f | {format_timestamp(info.duration)}"
		)

		if not keep_clips:
			self._project_path = None
			default_end = min(max_f, max(1, round(info.fps * 2.0) - 1))
			self.current_clip = ClipSpec(name="01-clip", start_frame=0, end_frame=default_end)
			self.config_obj.clips = [replace(self.current_clip)]
			self._selected_queue_idx = 0
			self.config_obj.matrix_fps = info.suggested_fps_list()
			out_root = Path(self._settings.get("output_root") or default_gifs_root())
			self.config_obj.output_dir = str(out_root / slugify(info.path.stem, "clips"))
			self.export_panel.load_from_config(self.config_obj)
			self._load_clip_into_ui(self.current_clip)
			self._refresh_queue_list()
			self._detect_black_intro(info, default_end)

		self._current_frame = -1  # force a repaint
		self._seek_to_frame(self.current_clip.start_frame)
		self._update_export_plan()
		self._mark_dirty(relinked)  # a project that now points at another file needs saving
		self._update_title()
		self._set_status(f"Loaded {info.path.name} ({info.width}x{info.height}, {info.fps:.2f} fps)")

	def _detect_black_intro(self, info: VideoInfo, default_end: int) -> None:
		seq = self._load_seq

		def _worker() -> None:
			try:
				first = first_visible_frame(info)
			except Exception:
				return
			self._post(lambda: self._apply_black_intro(seq, first, default_end))

		threading.Thread(target=_worker, daemon=True).start()

	def _apply_black_intro(self, seq: int, first: int, default_end: int) -> None:
		c = self.current_clip
		untouched = (
			seq == self._load_seq
			and self.video is not None
			and self._current_frame == 0
			and self._loop_state is None
			and self._export_cancel is None  # never move a clip that is being exported
			and (c.start_frame, c.end_frame) == (0, default_end)
			and len(self.config_obj.clips) == 1
		)
		if first <= 0 or not untouched or self.video is None:
			return
		self.in_var.set(first)
		self.out_var.set(min(self.video.frame_count - 1, first + default_end))
		self._sync_clip_from_ui()
		self._seek_to_frame(first)
		self._mark_dirty(False)
		self._set_status(f"Skipped a black intro: the clip now starts at frame {first}.")

	# ---- Frame scrubbing & filmstrip ----

	def _step_frame(self, delta: int) -> None:
		if self.video is None:
			return
		self._seek_to_frame(max(0, min(self.video.frame_count - 1, self._current_frame + delta)))

	def _on_frame_spin_changed(self) -> None:
		if self.video is None:
			return
		val = self._safe_int(self.frame_var, self._current_frame)
		if val != self._current_frame:
			self._seek_to_frame(val)

	def _on_thumb_click(self, slot: int) -> None:
		self.focus_set()
		if 0 <= slot < len(self._thumb_frame_nums) and self._thumb_frame_nums[slot] >= 0:
			self._seek_to_frame(self._thumb_frame_nums[slot])

	def _seek_to_frame(self, frame_idx: int) -> None:
		if self.video is None:
			return
		was_looping = self._loop_state is not None
		self._stop_loop_preview()
		clamped = max(0, min(frame_idx, self.video.frame_count - 1))
		if clamped == self._current_frame and self._shown_frame == clamped and not was_looping:
			return
		self._current_frame = clamped
		if self._safe_int(self.frame_var, -1) != clamped:
			self.frame_var.set(clamped)
		self.time_var.set(format_timestamp(self.video.frame_to_seconds(clamped)))
		self._refresh_timeline()
		self._highlight_strip()

		cached = self._frame_cache.get(clamped)
		if cached is not None:
			self._preview_wanted = None
			self._apply_frame(clamped, cached)
		else:
			# One decoder at a time: rapid seeks replace the queued request instead of piling up ffmpeg runs
			self._preview_wanted = clamped
			vid = self.video
			self._frame_runner.submit(
				lambda: extract_frames(vid, clamped, 1)[0],
				lambda img: self._on_frame_ready(vid, clamped, img),
				lambda exc: self._set_status(f"Frame error: {exc}") if vid is self.video else None,
			)
		if self._strip_after_id is not None:
			self.after_cancel(self._strip_after_id)
		self._strip_after_id = self.after(STRIP_DEBOUNCE_MS, self._refresh_filmstrip)

	def _on_frame_ready(self, vid: VideoInfo, idx: int, img: Image.Image) -> None:
		if vid is not self.video:
			return
		self._frame_cache.put(idx, img)
		if self._loop_state is not None:
			return
		# Paint in-between frames while a newer request is still decoding; never repaint a stale one
		if self._preview_wanted is None and idx != self._current_frame:
			return
		if idx == self._preview_wanted:
			self._preview_wanted = None
		self._apply_frame(idx, img)

	def _apply_frame(self, frame_idx: int, img: Image.Image) -> None:
		if self.video is None:
			return
		self._shown_frame = frame_idx
		hud = f"F {frame_idx}/{self.video.frame_count - 1} | {format_timestamp(self.video.frame_to_seconds(frame_idx))}"
		if max(hi for _lo, hi in img.getextrema()) < 24:  # type: ignore[union-attr]
			hud += " | black frame"
		self.preview.set_source_frame(img, self.video.width, self.video.height, self.current_clip, hud)

	def _refresh_filmstrip(self) -> None:
		self._strip_after_id = None
		if self.video is None:
			return
		vid = self.video
		center = self._current_frame
		first = max(0, center - STRIP_RADIUS)
		idxs = range(first, min(vid.frame_count, center + STRIP_RADIUS + 1))
		cached = {i: img for i in idxs if (img := self._frame_cache.get(i)) is not None}
		if len(cached) == len(idxs):
			self._apply_filmstrip(center, cached)
			return
		# Seven neighbours in one ffmpeg run; the full-size frames also fill the cache for instant stepping
		self._strip_runner.submit(
			lambda: extract_frames(vid, first, len(idxs)),
			lambda imgs: self._on_strip_ready(vid, center, first, imgs),
		)

	def _on_strip_ready(self, vid: VideoInfo, center: int, first: int, imgs: list[Image.Image]) -> None:
		if vid is not self.video:
			return
		frames = {first + i: img for i, img in enumerate(imgs)}
		for idx, img in frames.items():
			self._frame_cache.put(idx, img)
		cur = self._current_frame
		if self._loop_state is None and self._shown_frame != cur and cur in frames:
			self._preview_wanted = None
			self._apply_frame(cur, frames[cur])
		if center == cur:  # a strip for an older position must not replace a newer one
			self._apply_filmstrip(center, frames)

	def _apply_filmstrip(self, center: int, frames: dict[int, Image.Image]) -> None:
		for slot, (_box, pic_lbl, num_lbl) in enumerate(self._thumb_slots):
			fnum = center + slot - STRIP_RADIUS
			img = frames.get(fnum)
			if img is None:
				self._thumb_frame_nums[slot] = -1
				self._thumb_photos[slot] = None
				pic_lbl.configure(image=self._empty_thumb, width=self._thumb_w, height=self._thumb_h)
				num_lbl.configure(text="-")
				continue
			thumb = img.copy()
			thumb.thumbnail((self._thumb_w, self._thumb_h), Image.Resampling.BILINEAR)
			photo = ImageTk.PhotoImage(thumb)
			self._thumb_frame_nums[slot] = fnum
			self._thumb_photos[slot] = photo
			pic_lbl.configure(image=photo, width=self._thumb_w, height=self._thumb_h)
			num_lbl.configure(text=str(fnum))
		self._highlight_strip()

	def _highlight_strip(self) -> None:
		for (box, _pic, num_lbl), fnum in zip(self._thumb_slots, self._thumb_frame_nums, strict=True):
			cur = fnum == self._current_frame and fnum >= 0
			num_lbl.configure(fg=C_FG_BRIGHT if cur else C_FG)
			box.configure(highlightbackground=C_ACCENT_BRIGHT if cur else C_BORDER)

	def _on_timeline_marker(self, kind: str, frame: int) -> None:
		if kind == "in":
			edge = min(frame, self._safe_int(self.out_var, frame))
			self.in_var.set(edge)
		else:
			edge = max(frame, self._safe_int(self.in_var, frame))
			self.out_var.set(edge)
		self._sync_clip_from_ui()
		# The playhead stays on the edge: following the cursor past the other edge looked like Out before In
		self._seek_to_frame(edge)
		if edge != frame:
			self._set_status(f"{'In' if kind == 'in' else 'Out'} stops at frame {edge}, the other edge of the clip.")

	def _on_preview_wheel(self, steps: int) -> None:
		c = self.current_clip
		if self._loop_state is None and c.framing in (
			FramingMode.CROP_1X1,
			FramingMode.CROP_17X6,
			FramingMode.CROP_5X2,
		):
			self.zoom_crop_var.set(max(1.0, min(3.0, c.crop_zoom * (1.08 if steps < 0 else 1 / 1.08))))
			self._sync_clip_from_ui()
		else:
			self._step_frame(steps)

	# ---- Live assembled loop playback ----

	def _toggle_loop_preview(self, seam_only: bool) -> None:
		if self._loop_state is not None:
			self._stop_loop_preview()
			return
		if self.video is None:
			return
		self._sync_clip_from_ui()
		vid = self.video
		clip = replace(self.current_clip, exclusions=list(self.current_clip.exclusions))
		preview_fps = min(16, max(8, round(vid.fps)))
		self._loop_src = (loop_source_frames(clip), vid.fps / preview_fps)
		self._loop_req_id += 1
		req = self._loop_req_id
		self._loop_state = "building"
		if self._loop_cache is not None and self._loop_cache[:2] == (clip, preview_fps):
			self._start_loop_playback(self._loop_cache[2], preview_fps, seam_only, None)
			return
		self.play_btn.configure(text="Cancel")
		self.seam_btn.configure(state="disabled")
		self._set_activity(f"loop-{req}", None, "Rendering the loop preview... Space or Esc cancels it.")
		self.preview.update_clip_overlay(self.current_clip, "Rendering loop preview...")

		def _worker() -> None:
			try:
				raw_frames = render_loop_preview_frames(vid, clip, max_dim=440, preview_fps=preview_fps)
				imgs = [im for im in (pil_from_png(b) for b in raw_frames) if im is not None]
				self._post(lambda: self._on_loop_rendered(req, vid, clip, imgs, preview_fps, seam_only, None))
			except Exception as exc:
				self._post(lambda err=str(exc): self._on_loop_rendered(req, vid, clip, [], preview_fps, seam_only, err))

		threading.Thread(target=_worker, daemon=True).start()

	def _on_loop_rendered(
		self,
		req: int,
		vid: VideoInfo,
		clip: ClipSpec,
		frames: list[Image.Image],
		fps: int,
		seam_only: bool,
		err: str | None,
	) -> None:
		self._end_activity(f"loop-{req}")
		if frames and vid is self.video:
			self._loop_cache = (clip, fps, frames)
		if req != self._loop_req_id:
			return  # stopped or replaced while rendering
		self._start_loop_playback(frames, fps, seam_only, err)

	def _start_loop_playback(self, frames: list[Image.Image], fps: int, seam_only: bool, err: str | None) -> None:
		self.seam_btn.configure(state="normal")
		if err or not frames:
			self._loop_state = None
			self.play_btn.configure(text="Play Loop")
			self._shown_frame = None
			self._seek_to_frame(self._current_frame)  # put the frame and its HUD back
			self._set_status(f"Loop preview failed: {err or 'no frames'}")
			return
		self._loop_state = "playing"
		self._shown_frame = None
		self._loop_frames = frames
		self._loop_idx = max(0, len(frames) - 8) if seam_only else 0
		self.play_btn.configure(text="Stop")
		interval_ms = max(25, round(1000 / max(1, fps)))
		self._set_status(f"Playing loop ({len(frames)} frames at {fps} fps). Space or Esc stops it.")
		self._tick_loop(interval_ms)

	def _tick_loop(self, interval_ms: int) -> None:
		if self._loop_state != "playing" or not self._loop_frames:
			self._loop_after_id = None
			return
		n = len(self._loop_frames)
		img = self._loop_frames[self._loop_idx]
		tag = "SEAM -> " if self._loop_idx >= n - 4 or self._loop_idx < 4 else ""
		self.preview.set_loop_frame(img, f"LOOP {tag}{self._loop_idx + 1}/{n}")
		seq, ratio = self._loop_src
		if seq:
			self.timeline.set_loop_marker(seq[min(len(seq) - 1, round(self._loop_idx * ratio))])
		self._loop_idx = (self._loop_idx + 1) % n
		self._loop_after_id = self.after(interval_ms, lambda: self._tick_loop(interval_ms))

	def _stop_loop_preview(self) -> None:
		was = self._loop_state
		if was == "building":
			self._end_activity(f"loop-{self._loop_req_id}")
		self._loop_req_id += 1
		self._loop_state = None
		if self._loop_after_id is not None:
			self.after_cancel(self._loop_after_id)
			self._loop_after_id = None
		self._loop_frames = []
		self.timeline.set_loop_marker(None)
		self.play_btn.configure(text="Play Loop", state="normal")
		self.seam_btn.configure(state="normal")
		if was is not None:
			self._shown_frame = None
			self._seek_to_frame(self._current_frame)  # show the playhead frame and its HUD again
			self._set_status("Loop preview cancelled." if was == "building" else "Loop preview stopped.")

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
		start = self._safe_int(self.in_var, c.start_frame)
		end = self._safe_int(self.out_var, c.end_frame)
		if start > end:
			# The edge that moved stops at the other one, so Out never sits before In
			if end != c.end_frame:
				end = start
			else:
				start = end
			self.in_var.set(start)
			self.out_var.set(end)
		c.start_frame, c.end_frame = start, end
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

		sel = self._selected_queue_idx
		if sel is not None and 0 <= sel < len(self.config_obj.clips):
			synced = replace(c, exclusions=list(c.exclusions))
			if self.config_obj.clips[sel] != synced:
				self.config_obj.clips[sel] = synced
				self._mark_dirty()
			if sel < self.queue_lb.size() and self.queue_lb.get(sel) != _queue_line(c):
				self.queue_lb.delete(sel)
				self.queue_lb.insert(sel, _queue_line(c))
				self.queue_lb.selection_set(sel)

		self._refresh_timeline()
		self.preview.update_clip_overlay(c)
		self._update_export_plan()

	def _load_clip_into_ui(self, clip: ClipSpec) -> None:
		was_dirty = self._dirty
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
		self._mark_dirty(was_dirty)  # showing a clip is not an edit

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
		used = {c.clean_name() for c in self.config_obj.clips}
		idx = len(self.config_obj.clips) + 1
		while f"{idx:02d}-clip" in used:
			idx += 1
		end_f = self._current_frame + 47
		if self.video:
			end_f = min(self.video.frame_count - 1, end_f)
		fresh = ClipSpec(name=f"{idx:02d}-clip", start_frame=self._current_frame, end_frame=end_f)
		self.config_obj.clips.append(fresh)
		self._selected_queue_idx = len(self.config_obj.clips) - 1
		self._load_clip_into_ui(fresh)
		self._refresh_queue_list()
		self._update_export_plan()
		self._mark_dirty()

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
		self._mark_dirty()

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
		self._mark_dirty()

	def _refresh_queue_list(self) -> None:
		self.queue_lb.delete(0, "end")
		for clip in self.config_obj.clips:
			self.queue_lb.insert("end", _queue_line(clip))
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

	def _save_project(self) -> bool:
		if self._project_path is None:
			return self._choose_save_project()
		return self._write_project(self._project_path)

	def _choose_save_project(self) -> bool:
		stem = slugify(self.video.path.stem, "project") if self.video else "project"
		target = filedialog.asksaveasfilename(
			parent=self,
			title="Save Project",
			defaultextension=".json",
			initialdir=self._settings.get("project_dir") or None,
			initialfile=self._project_path.name if self._project_path else f"{stem}.gifstudio.json",
			filetypes=[("GIF Studio project", "*.json"), ("All files", "*.*")],
		)
		return bool(target) and self._write_project(Path(target))

	def _write_project(self, path: Path) -> bool:
		self._sync_clip_from_ui()
		self.export_panel.apply_to_config(self.config_obj)
		try:
			self.config_obj.save(path)
		except OSError as exc:
			messagebox.showerror("Save failed", f"Could not save the project:\n{exc}", parent=self)
			return False
		self._project_path = path
		self._settings["project_dir"] = str(path.parent)
		self._mark_dirty(False)
		self._update_title()
		self._set_status(f"Saved project: {path}")
		return True

	def _choose_load_project(self) -> None:
		target = filedialog.askopenfilename(
			parent=self,
			title="Open Project",
			initialdir=self._settings.get("project_dir") or None,
			filetypes=[("GIF Studio project", "*.json"), ("All files", "*.*")],
		)
		if target:
			self._load_project_file(Path(target))

	def _load_project_file(self, path: Path) -> None:
		try:
			cfg = ProjectConfig.load(path)
		except (OSError, ValueError, KeyError, TypeError) as exc:
			messagebox.showerror("Cannot open project", f"{path.name} is not a readable project:\n{exc}", parent=self)
			return
		if not self._keep_unsaved_clips("before opening another project"):
			return
		self._stop_loop_preview()
		found = bool(cfg.source_path) and Path(cfg.source_path).is_file()
		# Drop the old video at once, so the project's clips never sit on it while its own video loads
		self._open_seq += 1
		self.video = None
		self._frame_cache.clear()
		self._shown_frame = None
		self._apply_filmstrip(0, {})
		self.source_meta_var.set("No video loaded")
		self.preview.set_empty_message(
			"Opening the project's video..."
			if found or cfg.source_url
			else "The project's video was not found. Use Open Video to pick it."
		)
		self.config_obj = cfg
		self._project_path = path
		self._settings["project_dir"] = str(path.parent)
		self.export_panel.load_from_config(cfg)
		self.url_var.set(cfg.source_url)
		self._selected_queue_idx = 0 if cfg.clips else None
		if cfg.clips:
			self._load_clip_into_ui(cfg.clips[0])
		self._refresh_queue_list()
		self._update_export_plan()
		self._mark_dirty(False)
		self._update_title()
		if found:
			self._load_video_path(Path(cfg.source_path), source_url=cfg.source_url, keep_clips=True)
		elif cfg.source_url:
			self._set_status("The project's video is missing; fetching it again from its link...")
			self._start_fetch(cfg.source_url, keep_clips=True)
		else:
			self._set_status(f"Video not found: {cfg.source_path or '(none)'}. Open Video relinks it.")

	# ---- Export ----

	def _choose_output_dir(self) -> None:
		folder = filedialog.askdirectory(parent=self, title="Select Output Folder")
		if folder:
			self._settings["output_root"] = str(Path(folder).parent)
			self.export_panel.set_output_dir(Path(folder))

	def _on_export_config_changed(self) -> None:
		self._update_export_plan()
		self._mark_dirty()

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
		if self._export_cancel is not None:
			self.notebook.select(self.export_panel)
			return  # already exporting
		self._sync_clip_from_ui()
		self.export_panel.apply_to_config(self.config_obj)
		if not self.config_obj.clips:
			self._save_clip_to_queue()
		jobs = plan_export_jobs(self.video, self.config_obj)
		if not jobs:
			self._set_status("Select at least one format preset.")
			return

		self._stop_loop_preview()
		self.notebook.select(self.export_panel)
		cancel = threading.Event()
		self._export_cancel = cancel
		self.export_panel.set_busy(True)
		self.export_panel.clear_log()
		self.export_panel.set_progress(None, f"0/{len(jobs)}")
		self._set_activity("export", None, f"Exporting {len(jobs)} files...")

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
		# The tab shows the share of steps done; the status bar keeps moving while a step runs
		self.export_panel.set_progress(done / max(1, total) if done else None, f"{done}/{total}")
		self.export_panel.append_log(msg)
		self._set_activity("export", None, f"Exporting ({done}/{total} done): {msg}")

	def _on_export_finished(self, results: list[ExportResult], err: str | None) -> None:
		self._end_activity("export")
		cancelled = self._export_cancel is not None and self._export_cancel.is_set()
		self._export_cancel = None
		self.export_panel.set_busy(False)
		if err:
			self._set_status(f"Export failed: {err}")
			self.export_panel.append_log(f"ERROR: {err}")
			self.export_panel.set_progress(0.0, "Failed")
			return
		if cancelled:
			self._set_status("Export cancelled.")
			self.export_panel.set_progress(0.0, "Cancelled")
			return
		total_b = sum(r.size_bytes for r in results)
		out_dir = self.config_obj.resolved_output_dir()
		over = sum(r.status == "OVER" for r in results)
		failed = [r for r in results if r.status == "ERR"]
		summary = f"Exported {len(results) - len(failed)} files ({human_bytes(total_b)}) to {out_dir}"
		if over:
			summary += f"; {over} still over their size cap"
		if failed:
			summary += f"; {len(failed)} failed"
			for r in failed:
				self.export_panel.append_log(f"FAILED {r.rel_path}: {r.error.splitlines()[-1] if r.error else ''}")
		self.export_panel.append_log(summary)
		self.export_panel.set_progress(1.0, f"Done ({len(results)})")
		self._set_status(summary)
		if not failed and self._project_path is None:
			self._mark_dirty(False)  # the exported files are the result of an unsaved session

	def _cancel_export(self) -> None:
		if self._export_cancel:
			self._export_cancel.set()
			self._set_status("Cancelling export...")


def _work_area(root: tk.Misc) -> tuple[int, int, int, int]:
	"""Screen area outside taskbars and docks as (x, y, width, height)."""
	if sys.platform == "win32":
		try:
			import ctypes
			from ctypes import wintypes

			rect = wintypes.RECT()
			if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):  # type: ignore[attr-defined]  # SPI_GETWORKAREA
				return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
		except (AttributeError, OSError):
			pass
	# No portable work-area query in Tk: assume a panel or dock of about 60 px
	return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 60


def _enable_windows_dpi_awareness() -> None:
	# Without this, Windows bitmap-scales the whole window on high-DPI screens and text turns blurry
	try:
		import ctypes

		ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
	except (AttributeError, OSError):
		pass


def run_gui(initial_source: str | None = None, initial_project: Path | None = None) -> int:
	if sys.platform == "win32":
		_enable_windows_dpi_awareness()
	win = GifStudioWindow(initial_source=initial_source, initial_project=initial_project)
	if os.environ.get("GIF_STUDIO_SMOKE_EXIT") == "1":
		win.update_idletasks()
		win.destroy()
		return 0
	win.mainloop()
	return 0
