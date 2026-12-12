"""Cross-platform dark utilitarian theme for Tkinter / ttk (Linux, Windows, macOS)."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont, ttk
from typing import Final

# Deep slate-teal dark palette
C_BASE: Final[str] = "#000808"
C_BG: Final[str] = "#050e0e"
C_RAISED: Final[str] = "#0b1616"
C_HOVER: Final[str] = "#131f1f"
C_ACTIVE: Final[str] = "#1a2828"
C_BORDER: Final[str] = "#1a2a2a"
C_FG: Final[str] = "#c8d3d3"
C_FG_DIM: Final[str] = "#7b8888"
C_FG_BRIGHT: Final[str] = "#eef6f6"

C_ACCENT: Final[str] = "#144a4d"
C_ACCENT_HOVER: Final[str] = "#1c5f63"
C_ACCENT_BORDER: Final[str] = "#28797e"
C_ACCENT_BRIGHT: Final[str] = "#3eb7bc"

C_DANGER: Final[str] = "#4a1920"
C_DANGER_HOVER: Final[str] = "#63222b"
C_DANGER_FG: Final[str] = "#f4d8dc"
C_CUTOUT: Final[str] = "#9e2a38"
C_FRAME0: Final[str] = "#57db75"
C_LOOP: Final[str] = "#e8b04a"


def wheel_steps(event: tk.Event[tk.Misc]) -> int:
	"""Return +1 (down) or -1 (up) for a wheel event on X11 (Button-4/5), Windows and macOS (MouseWheel)."""
	if event.num == 4:
		return -1
	if event.num == 5:
		return 1
	return -1 if event.delta > 0 else 1


def ui_fonts() -> tuple[tuple[str, int], tuple[str, int, str], tuple[str, int]]:
	"""Return crisp platform-native (body, heading, mono) font tuples."""
	if sys.platform == "win32":
		return ("Segoe UI", 9), ("Segoe UI", 9, "bold"), ("Consolas", 9)
	if sys.platform == "darwin":
		return ("SF Pro Text", 11), ("SF Pro Text", 11, "bold"), ("Menlo", 10)
	return ("DejaVu Sans", 9), ("DejaVu Sans", 9, "bold"), ("DejaVu Sans Mono", 9)


def apply_dark_theme(root: tk.Tk, scale: float = 1.0) -> ttk.Style:
	"""Configure ttk 'clam' theme with consistent dark styling across all OSes."""
	body_font, head_font, mono_font = ui_fonts()
	root.configure(bg=C_BG)
	if sys.platform != "darwin":
		# Entries, menus and lists use Tk's named fonts; point sizes make them follow HiDPI scaling too
		for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkTooltipFont", "TkIconFont"):
			tkfont.nametofont(name, root).configure(family=body_font[0], size=body_font[1])
		tkfont.nametofont("TkFixedFont", root).configure(family=mono_font[0], size=mono_font[1])

	# Dark popup menus and combobox drop lists
	root.option_add("*TCombobox*Listbox.background", C_RAISED)
	root.option_add("*TCombobox*Listbox.foreground", C_FG)
	root.option_add("*TCombobox*Listbox.selectBackground", C_ACCENT)
	root.option_add("*TCombobox*Listbox.selectForeground", C_FG_BRIGHT)
	root.option_add("*TCombobox*Listbox.font", body_font)

	style = ttk.Style(root)
	style.theme_use("clam")

	style.configure(
		".",
		background=C_BG,
		foreground=C_FG,
		fieldbackground=C_BASE,
		bordercolor=C_BORDER,
		darkcolor=C_BORDER,
		lightcolor=C_BORDER,
		troughcolor=C_BASE,
		focuscolor=C_ACCENT_BORDER,
		font=body_font,
	)

	style.configure("TFrame", background=C_BG)
	style.configure("Raised.TFrame", background=C_RAISED)
	style.configure("TLabel", background=C_BG, foreground=C_FG, font=body_font)
	style.configure("Raised.TLabel", background=C_RAISED, foreground=C_FG, font=body_font)
	style.configure("Dim.TLabel", background=C_BG, foreground=C_FG_DIM, font=body_font)
	style.configure("Section.TLabel", background=C_BG, foreground="#9fb8b8", font=head_font)
	style.configure("Mono.TLabel", background=C_BG, foreground=C_FG, font=mono_font)
	style.configure("RaisedMono.TLabel", background=C_RAISED, foreground=C_FG, font=mono_font)

	style.configure(
		"TButton",
		background=C_RAISED,
		foreground=C_FG,
		bordercolor=C_BORDER,
		padding=(8, 4),
		relief="flat",
		borderwidth=1,
	)
	style.map(
		"TButton",
		background=[("disabled", C_BG), ("pressed", C_ACTIVE), ("active", C_HOVER)],
		foreground=[("disabled", C_FG_DIM), ("active", C_FG_BRIGHT)],
		bordercolor=[("active", C_ACCENT_BORDER)],
	)

	style.configure(
		"Compact.TButton",
		background=C_RAISED,
		foreground=C_FG,
		bordercolor=C_BORDER,
		padding=(6, 3),
		relief="flat",
		borderwidth=1,
	)
	style.map(
		"Compact.TButton",
		background=[("disabled", C_BG), ("pressed", C_ACTIVE), ("active", C_HOVER)],
		foreground=[("disabled", C_FG_DIM), ("active", C_FG_BRIGHT)],
	)

	style.configure(
		"Primary.TButton",
		background=C_ACCENT,
		foreground=C_FG_BRIGHT,
		bordercolor=C_ACCENT_BORDER,
		padding=(10, 4),
		font=head_font,
		relief="flat",
		borderwidth=1,
	)
	style.map(
		"Primary.TButton",
		background=[("disabled", C_RAISED), ("pressed", C_ACCENT), ("active", C_ACCENT_HOVER)],
		foreground=[("disabled", C_FG_DIM), ("active", "#ffffff")],
	)

	style.configure(
		"Danger.TButton",
		background=C_DANGER,
		foreground=C_DANGER_FG,
		bordercolor="#6e2630",
		padding=(8, 4),
		relief="flat",
		borderwidth=1,
	)
	style.map(
		"Danger.TButton",
		background=[("disabled", C_BG), ("pressed", C_DANGER), ("active", C_DANGER_HOVER)],
		foreground=[("disabled", C_FG_DIM), ("active", "#ffffff")],
	)

	style.configure(
		"TEntry",
		fieldbackground=C_BASE,
		foreground=C_FG_BRIGHT,
		insertcolor=C_FG_BRIGHT,
		bordercolor=C_BORDER,
		padding=(5, 3),
	)
	style.map("TEntry", bordercolor=[("focus", C_ACCENT_BORDER)])

	style.configure(
		"TSpinbox",
		fieldbackground=C_BASE,
		foreground=C_FG_BRIGHT,
		insertcolor=C_FG_BRIGHT,
		background=C_RAISED,
		arrowcolor=C_FG,
		bordercolor=C_BORDER,
		padding=(4, 2),
	)
	style.map(
		"TSpinbox",
		fieldbackground=[("disabled", C_BG)],
		foreground=[("disabled", C_FG_DIM)],
		bordercolor=[("focus", C_ACCENT_BORDER)],
	)

	style.configure(
		"TCombobox",
		fieldbackground=C_BASE,
		foreground=C_FG_BRIGHT,
		background=C_RAISED,
		arrowcolor=C_FG,
		bordercolor=C_BORDER,
		selectbackground=C_ACCENT,
		selectforeground=C_FG_BRIGHT,
		padding=(5, 3),
	)
	style.map(
		"TCombobox",
		fieldbackground=[("readonly", C_BASE), ("disabled", C_BG)],
		foreground=[("readonly", C_FG_BRIGHT), ("disabled", C_FG_DIM)],
		bordercolor=[("focus", C_ACCENT_BORDER)],
	)

	style.configure(
		"TCheckbutton",
		background=C_BG,
		foreground=C_FG,
		indicatorbackground=C_BASE,
		indicatorforeground=C_FG_BRIGHT,
		upperbordercolor=C_BORDER,
		lowerbordercolor=C_BORDER,
		indicatorrelief="flat",
		indicatorsize=round(10 * scale),
	)
	style.map(
		"TCheckbutton",
		background=[("active", C_BG)],
		foreground=[("disabled", C_FG_DIM), ("active", C_FG_BRIGHT)],
		indicatorbackground=[("selected", C_ACCENT), ("active", C_HOVER), ("!selected", C_BASE)],
		indicatorforeground=[("selected", C_FG_BRIGHT), ("disabled", C_FG_DIM)],
		upperbordercolor=[("selected", C_ACCENT_BORDER), ("active", C_ACCENT_BORDER)],
		lowerbordercolor=[("selected", C_ACCENT_BORDER), ("active", C_ACCENT_BORDER)],
	)

	style.configure("TNotebook", background=C_BG, bordercolor=C_BORDER, tabmargins=(0, 0, 0, 0))
	style.configure(
		"TNotebook.Tab",
		background=C_RAISED,
		foreground=C_FG_DIM,
		bordercolor=C_BORDER,
		padding=(16, 5),
		font=head_font,
	)
	style.map(
		"TNotebook.Tab",
		background=[("selected", C_ACTIVE), ("active", C_HOVER)],
		foreground=[("selected", C_FG_BRIGHT), ("active", C_FG)],
	)

	style.configure(
		"Horizontal.TScale",
		background=C_BG,
		troughcolor=C_RAISED,
		bordercolor=C_BORDER,
		sliderlength=round(14 * scale),
	)
	style.configure(
		"Horizontal.TProgressbar",
		background=C_ACCENT_BRIGHT,
		troughcolor=C_RAISED,
		bordercolor=C_BORDER,
		thickness=round(10 * scale),
	)
	style.configure(
		"Vertical.TScrollbar",
		background=C_ACTIVE,
		troughcolor=C_BG,
		bordercolor=C_BG,
		arrowcolor=C_FG_DIM,
		width=round(10 * scale),
	)
	style.map("Vertical.TScrollbar", background=[("active", "#2e4646")])
	style.configure("TSeparator", background=C_BORDER)
	style.configure("TPanedwindow", background=C_BORDER)
	style.configure("Sash", sashthickness=5, gripcount=0, background=C_BORDER)

	return style
