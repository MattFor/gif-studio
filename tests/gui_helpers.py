"""Helpers for tests that drive real Tk windows."""

from collections.abc import Callable
import sys
import time
import tkinter as tk


def has_display() -> bool:
	if sys.platform == "darwin":
		# A probe root destroyed before any update() makes the next root's update() segfault (Tk 9)
		return True
	try:
		root = tk.Tk()
	except tk.TclError:
		return False
	root.destroy()
	return True


def pump(win: tk.Misc, until: Callable[[], bool], timeout: float = 15.0) -> None:
	end = time.monotonic() + timeout
	while not until():
		assert time.monotonic() < end, "timed out waiting for the GUI"
		win.update()
		time.sleep(0.005)


def run_for(win: tk.Misc, seconds: float) -> None:
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		win.update()
		time.sleep(0.005)
