"""Tk-free animated image decoding for the viewer: frame timing, view rendering, and a decoder thread."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import re
import threading

from PIL import Image, ImageFile

# A cut-off download still shows the frames it holds, as browsers do
ImageFile.LOAD_TRUNCATED_IMAGES = True

# Only these decoders run, whatever a file with one of these names really holds
FORMATS = {
	".gif": "GIF",
	".webp": "WEBP",
	".apng": "PNG",
	".png": "PNG",
	".jpg": "JPEG",
	".jpeg": "JPEG",
	".bmp": "BMP",
}
VIEWABLE_SUFFIXES = frozenset(FORMATS)
MAX_LISTED_FILES = 5000


def is_viewable(path: Path) -> bool:
	"""True for an image file the viewer opens, or a folder (the viewer lists its images)."""
	try:
		return path.is_dir() or (path.suffix.lower() in VIEWABLE_SUFFIXES and path.is_file())
	except OSError:
		return False


def natural_key(name: str) -> list[int | str]:
	"""Sort key that puts clip-2 before clip-10."""
	return [int(t) if t.isdecimal() else t.casefold() for t in re.split(r"(\d+)", name)]


def list_images(folder: Path, recursive: bool = False) -> list[Path]:
	"""Viewable files in folder in natural order; recursive walks subfolders too (for export folders)."""
	found: list[Path] = []
	if recursive:
		for dirpath, dirnames, filenames in os.walk(folder):
			dirnames[:] = sorted((d for d in dirnames if not d.startswith(".")), key=natural_key)
			base = Path(dirpath)
			for name in sorted(filenames, key=natural_key):
				if Path(name).suffix.lower() in VIEWABLE_SUFFIXES:
					found.append(base / name)
			if len(found) >= MAX_LISTED_FILES:
				break
		return found[:MAX_LISTED_FILES]
	try:
		with os.scandir(folder) as it:
			names = [
				e.name
				for e in it
				if Path(e.name).suffix.lower() in VIEWABLE_SUFFIXES and e.is_file(follow_symlinks=True)
			]
	except OSError:
		return []
	return [folder / n for n in sorted(names, key=natural_key)[:MAX_LISTED_FILES]]


def normalize_delay(raw: object) -> int:
	"""Frame delay in ms; 0 and 10 ms mean 100 ms, as in every browser."""
	try:
		ms = round(float(raw))  # type: ignore[arg-type]
	except (TypeError, ValueError):
		return 100
	return 100 if ms <= 10 else ms


@dataclass(frozen=True, slots=True)
class View:
	"""How frames map to the screen: the visible source box and the pixel size it is drawn at."""

	gen: int
	box: tuple[float, float, float, float]
	out_size: tuple[int, int]
	scale: float


def render_frame(src: Image.Image, view: View) -> Image.Image:
	"""Cut the visible part of src and scale it for the screen; untouched when shown 1:1 and whole."""
	w, h = src.size
	if view.out_size == (w, h) and view.box == (0.0, 0.0, float(w), float(h)):
		return src
	if view.scale >= 2.0:  # crisp pixels when zoomed in far
		return src.resize(view.out_size, Image.Resampling.NEAREST, box=view.box)
	if view.scale >= 1.0:
		return src.resize(view.out_size, Image.Resampling.BILINEAR, box=view.box)
	gap = 2.0 if view.scale < 0.5 else None  # shrink in two steps: much faster, same look
	return src.resize(view.out_size, Image.Resampling.BILINEAR, box=view.box, reducing_gap=gap)


@dataclass(frozen=True, slots=True)
class DecodedFrame:
	gen: int
	index: int
	src: Image.Image  # full-size RGBA, needed to redraw at another zoom
	disp: Image.Image  # rendered for view `gen`
	delay_ms: int


def open_image(path: Path) -> tuple[Image.Image, int | None]:
	"""Open an image and count its frames; the count is None when the file is damaged past frame 0."""
	own = FORMATS.get(path.suffix.lower(), "GIF")
	try:
		# The file's own format first: Pillow loads every plugin it has to try another one
		im = Image.open(path, formats=[own, *FORMATS.values()])
	except Image.DecompressionBombError as exc:
		raise ValueError("The image is too large to show.") from exc
	try:
		n = int(getattr(im, "n_frames", 1))
	except (OSError, EOFError, ValueError, SyntaxError):
		n = None
	return im, (max(1, n) if n is not None else None)


class FrameProducer:
	"""Decodes frames in order on one thread and renders each for the current view.

	The UI thread takes frames with `take`; the thread stays at most `lookahead` frames ahead,
	and stops after `count` frames (all of them, when the UI keeps them), so a cached loop costs no CPU.
	"""

	def __init__(self, path: Path, lookahead: int = 6) -> None:
		self.path = path
		self.n_frames: int | None = None
		self.error: str | None = None
		self._lookahead = max(1, lookahead)
		self._cond = threading.Condition()
		self._queue: deque[DecodedFrame] = deque()
		self._view: View | None = None
		self._next = 0
		self._remaining: int | None = 0
		self._epoch = 0
		self._stopped = False
		self._thread = threading.Thread(target=self._run, name="gif-studio-decoder", daemon=True)

	def start(self, view: View, start: int, count: int | None) -> None:
		self.restart(view, start, count)
		self._thread.start()

	def restart(self, view: View, start: int, count: int | None) -> None:
		"""Drop queued frames and decode `count` frames from `start` (None: loop forever)."""
		with self._cond:
			self._epoch += 1
			self._queue.clear()
			self._view = view
			self._next = start
			self._remaining = count
			self._cond.notify_all()

	def set_view(self, view: View) -> None:
		"""Render later frames for a new view; queued ones keep the old one (the UI redraws them)."""
		with self._cond:
			self._view = view

	def set_lookahead(self, lookahead: int) -> None:
		with self._cond:
			self._lookahead = max(1, lookahead)
			self._cond.notify_all()

	def take(self, index: int) -> DecodedFrame | None:
		"""Return frame `index` when it is next in line and decoded; None otherwise."""
		with self._cond:
			if self._queue and self._queue[0].index == index:
				self._cond.notify_all()
				return self._queue.popleft()
			return None

	def discard(self, index: int) -> None:
		"""Drop frame `index` when it is next in line (the UI showed it from its cache)."""
		self.take(index)

	def wants(self, index: int) -> bool:
		"""True when `index` is the next frame this thread delivers, so waiting for it is enough."""
		with self._cond:
			if self._queue:
				return self._queue[0].index == index
			return self._next == index and self._remaining != 0 and not self._stopped

	def idle(self) -> bool:
		with self._cond:
			return self._remaining == 0 or self._stopped

	def stop(self) -> None:
		with self._cond:
			self._stopped = True
			self._queue.clear()
			self._cond.notify_all()

	def _run(self) -> None:
		try:
			im, self.n_frames = open_image(self.path)
			with im:
				self._decode_loop(im)
		except Exception as exc:  # a broken file can raise anything, and the window waits for an answer
			self.error = str(exc) or type(exc).__name__

	def _decode_loop(self, im: Image.Image) -> None:
		while True:
			with self._cond:
				while not self._stopped and (self._remaining == 0 or len(self._queue) >= self._lookahead):
					self._cond.wait()
				if self._stopped:
					return
				idx, view, epoch = self._next, self._view, self._epoch
			assert view is not None
			try:
				im.seek(idx)
				src = im.convert("RGBA")
				delay = normalize_delay(im.info.get("duration"))
			except Exception:
				if idx == 0:
					raise
				with self._cond:
					# A damaged frame ends the animation: loop over the frames before it
					self.n_frames = idx
					if epoch == self._epoch:
						self._next = 0
				continue
			disp = render_frame(src, view)
			with self._cond:
				if epoch != self._epoch or self._stopped:
					continue  # restarted while this frame decoded
				self._queue.append(DecodedFrame(view.gen, idx, src, disp, delay))
				n = self.n_frames
				self._next = (idx + 1) % n if n else idx + 1
				if self._remaining is not None:
					self._remaining -= 1
