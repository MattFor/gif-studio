"""Window helpers shared by the workbench and the viewer; kept light so the viewer starts fast."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tkinter as tk

IS_MAC = sys.platform == "darwin"
MOD = "Command" if IS_MAC else "Control"
MOD_LABEL = "Cmd" if IS_MAC else "Ctrl"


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


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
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


def monitor_size(root: tk.Misc) -> tuple[int, int]:
	"""Rough size of one monitor: on X11, Tk reports all monitors side by side as one screen."""
	_x, _y, w, h = work_area(root)
	if sys.platform == "win32" or IS_MAC or h <= 0:
		return w, h
	monitors = max(1, round(w / h / (16 / 9)))
	return w // monitors, h


def enable_windows_dpi_awareness() -> None:
	# Without this, Windows bitmap-scales the whole window on high-DPI screens and text turns blurry
	try:
		import ctypes

		ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
	except (AttributeError, OSError):
		pass


def load_window_icon(win: tk.Tk | tk.Toplevel) -> tk.PhotoImage | None:
	"""Set the GIF Studio icon on a window; returns the image, which the caller must keep alive."""
	candidates: list[Path] = []
	meipass = getattr(sys, "_MEIPASS", None)
	if meipass:
		candidates.append(Path(str(meipass)) / "data" / "gif-studio.png")
	appdir = os.environ.get("APPDIR")
	if appdir:
		candidates.append(Path(appdir) / "gif-studio.png")
	here = Path(__file__).resolve()
	for depth in (3, 2):
		if len(here.parents) > depth:
			candidates.append(here.parents[depth] / "data" / "gif-studio.png")
	for icon_path in candidates:
		if icon_path.is_file():
			try:
				icon = tk.PhotoImage(master=win, file=str(icon_path))
				win.iconphoto(True, icon)
			except tk.TclError:
				return None
			return icon
	return None


_CHAR_KEYSYMS = {
	"[": "bracketleft",
	"]": "bracketright",
	"\\": "backslash",
	"+": "plus",
	"=": "equal",
	"-": "minus",
	",": "comma",
	".": "period",
	"?": "question",
	" ": "space",
}


def keysym(event: tk.Event[tk.Misc]) -> str:
	"""The X keysym name of a key event: Tk 9 builds report some punctuation as the character itself."""
	ks = str(event.keysym)
	return _CHAR_KEYSYMS.get(ks, ks)
