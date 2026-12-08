"""Core data models, cross-platform paths, and JSON serialization for GIF Studio."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any


class LoopMode(StrEnum):
	STRAIGHT = "straight"
	PINGPONG = "pingpong"
	CROSSFADE = "crossfade"
	BLACK_FADE = "black-fade"


class FramingMode(StrEnum):
	FULL = "full"
	CROP_1X1 = "crop-1x1"
	CROP_17X6 = "crop-17x6"
	CROP_5X2 = "crop-5x2"
	STRETCH_17X6 = "stretch-17x6"
	PAD_1X1 = "pad-1x1"
	PAD_17X6 = "pad-17x6"


class PaletteMode(StrEnum):
	SINGLE = "single"
	DIFF = "diff"
	FULL = "full"


class DitherMode(StrEnum):
	FLOYD_STEINBERG = "floyd_steinberg"
	SIERRA2_4A = "sierra2_4a"
	BAYER3 = "bayer3"
	BAYER4 = "bayer4"
	BAYER5 = "bayer5"
	NONE = "none"


def slugify(text: str, fallback: str = "clip") -> str:
	"""Convert arbitrary text to lowercase kebab-case safe for paths."""
	cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
	return cleaned or fallback


def format_timestamp(seconds: float) -> str:
	"""Format seconds as M:SS.mm for timeline readouts."""
	total = max(0.0, seconds)
	mins = int(total // 60)
	secs = total - mins * 60
	return f"{mins}:{secs:05.2f}"


def human_bytes(size: int) -> str:
	"""Format byte count using binary KiB/MiB units."""
	if size >= 1048576:
		return f"{size / 1048576:.2f} MiB"
	if size >= 1024:
		return f"{size / 1024:.1f} KiB"
	return f"{size} B"


def default_gifs_root() -> Path:
	"""Return the user's GIFs folder, reusing lowercase ~/pictures when present."""
	home = Path.home()
	lower = home / "pictures"
	if lower.exists():
		return lower / "gifs"
	return home / "Pictures" / "gifs"


def open_in_file_manager(path: Path) -> None:
	"""Open a directory in the OS native file manager."""
	target = path.expanduser()
	target.mkdir(parents=True, exist_ok=True)
	if sys.platform == "win32":
		os.startfile(str(target))  # type: ignore[attr-defined]
	elif sys.platform == "darwin":
		subprocess.Popen(["open", str(target)])
	else:
		subprocess.Popen(["xdg-open", str(target)])


def subprocess_hidden_kwargs() -> dict[str, Any]:
	"""Prevent console window flashes on Windows when invoking ffmpeg/yt-dlp."""
	if sys.platform == "win32":
		flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
		return {"creationflags": flags}
	return {}


@dataclass(slots=True)
class CutRange:
	"""Inclusive source-frame range removed from a clip."""

	start: int
	end: int

	def normalized(self) -> CutRange:
		lo = min(self.start, self.end)
		hi = max(self.start, self.end)
		return CutRange(lo, hi)

	def to_dict(self) -> dict[str, int]:
		return {"start": self.start, "end": self.end}

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> CutRange:
		return cls(start=int(data["start"]), end=int(data["end"])).normalized()


@dataclass(slots=True)
class VideoInfo:
	"""Probed metadata for a loaded video file."""

	path: Path
	width: int
	height: int
	fps_num: int
	fps_den: int
	frame_count: int
	duration: float
	codec: str = ""
	source_url: str = ""

	@property
	def fps(self) -> float:
		return self.fps_num / self.fps_den if self.fps_den else 24.0

	def frame_to_seconds(self, frame: int) -> float:
		return max(0, frame) / self.fps

	def seconds_to_frame(self, seconds: float) -> int:
		idx = round(max(0.0, seconds) * self.fps)
		return min(max(0, idx), max(0, self.frame_count - 1))

	def suggested_fps_list(self) -> list[int]:
		"""Return native-aligned FPS tiers for the source framerate."""
		native = round(self.fps)
		if native <= 15:
			return [max(8, native // 2), native]
		if native <= 25:
			return [12, 16, native]
		return [15, 20, 25, min(30, native)]


@dataclass(slots=True)
class ClipSpec:
	"""Single clip configuration inside a GIF Studio project."""

	name: str = "01-clip"
	start_frame: int = 0
	end_frame: int = 47
	exclusions: list[CutRange] = field(default_factory=list)
	loop_mode: LoopMode = LoopMode.STRAIGHT
	crossfade_frames: int = 8
	black_pad_frames: int = 2
	black_fade_frames: int = 3
	start_offset_frame: int | None = None
	rotation: int = 0
	flip_h: bool = False
	flip_v: bool = False
	framing: FramingMode = FramingMode.FULL
	crop_x: float = 0.5
	crop_y: float = 0.5
	crop_zoom: float = 1.0
	pad_color: str = "#101418"

	def clean_name(self) -> str:
		return slugify(self.name, "clip")

	def to_dict(self) -> dict[str, Any]:
		return {
			"name": self.name,
			"start_frame": self.start_frame,
			"end_frame": self.end_frame,
			"exclusions": [r.to_dict() for r in self.exclusions],
			"loop_mode": str(self.loop_mode),
			"crossfade_frames": self.crossfade_frames,
			"black_pad_frames": self.black_pad_frames,
			"black_fade_frames": self.black_fade_frames,
			"start_offset_frame": self.start_offset_frame,
			"rotation": self.rotation,
			"flip_h": self.flip_h,
			"flip_v": self.flip_v,
			"framing": str(self.framing),
			"crop_x": self.crop_x,
			"crop_y": self.crop_y,
			"crop_zoom": self.crop_zoom,
			"pad_color": self.pad_color,
		}

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> ClipSpec:
		offset_raw = data.get("start_offset_frame")
		return cls(
			name=str(data.get("name", "01-clip")),
			start_frame=int(data.get("start_frame", 0)),
			end_frame=int(data.get("end_frame", 47)),
			exclusions=[CutRange.from_dict(r) for r in data.get("exclusions", [])],
			loop_mode=LoopMode(data.get("loop_mode", LoopMode.STRAIGHT)),
			crossfade_frames=int(data.get("crossfade_frames", 8)),
			black_pad_frames=int(data.get("black_pad_frames", 2)),
			black_fade_frames=int(data.get("black_fade_frames", 3)),
			start_offset_frame=int(offset_raw) if offset_raw is not None else None,
			rotation=int(data.get("rotation", 0)) % 360,
			flip_h=bool(data.get("flip_h", False)),
			flip_v=bool(data.get("flip_v", False)),
			framing=FramingMode(data.get("framing", FramingMode.FULL)),
			crop_x=float(data.get("crop_x", 0.5)),
			crop_y=float(data.get("crop_y", 0.5)),
			crop_zoom=float(data.get("crop_zoom", 1.0)),
			pad_color=str(data.get("pad_color", "#101418")),
		)


@dataclass(slots=True)
class ExportJob:
	"""Concrete output file planned by a preset for one clip."""

	clip: ClipSpec
	preset_id: str
	subfolder: str
	filename: str
	width: int
	height: int
	fps: int
	container: str = "gif"
	framing: FramingMode = FramingMode.FULL
	palette_mode: PaletteMode = PaletteMode.SINGLE
	dither: DitherMode = DitherMode.FLOYD_STEINBERG
	max_colors: int = 256
	max_bytes: int | None = None

	@property
	def rel_path(self) -> str:
		return f"{self.subfolder}/{self.filename}" if self.subfolder else self.filename


@dataclass(slots=True)
class ExportResult:
	"""Outcome of encoding a single ExportJob."""

	rel_path: str
	size_px: str
	fps: int
	frames: int
	duration: float
	encoder: str
	size_bytes: int
	status: str
	error: str = ""


@dataclass(slots=True)
class ProjectConfig:
	"""Full serializable GIF Studio project state."""

	source_path: str = ""
	source_url: str = ""
	output_dir: str = ""
	clips: list[ClipSpec] = field(default_factory=list)
	enabled_presets: list[str] = field(default_factory=lambda: ["full-frame"])
	matrix_widths: list[int] = field(default_factory=lambda: [256, 384, 512, 720])
	matrix_fps: list[int] = field(default_factory=lambda: [12, 16, 24])
	palette_mode: PaletteMode = PaletteMode.SINGLE
	dither: DitherMode = DitherMode.FLOYD_STEINBERG
	workers: int = 6
	write_docs: bool = True

	def resolved_output_dir(self) -> Path:
		if self.output_dir.strip():
			return Path(self.output_dir).expanduser()
		stem = slugify(Path(self.source_path).stem, "untitled") if self.source_path else "untitled"
		return default_gifs_root() / stem

	def save(self, path: Path) -> None:
		payload = {
			"source_path": self.source_path,
			"source_url": self.source_url,
			"output_dir": self.output_dir,
			"clips": [c.to_dict() for c in self.clips],
			"enabled_presets": list(self.enabled_presets),
			"matrix_widths": list(self.matrix_widths),
			"matrix_fps": list(self.matrix_fps),
			"palette_mode": str(self.palette_mode),
			"dither": str(self.dither),
			"workers": self.workers,
			"write_docs": self.write_docs,
		}
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

	@classmethod
	def load(cls, path: Path) -> ProjectConfig:
		data = json.loads(path.read_text(encoding="utf-8"))
		return cls(
			source_path=str(data.get("source_path", "")),
			source_url=str(data.get("source_url", "")),
			output_dir=str(data.get("output_dir", "")),
			clips=[ClipSpec.from_dict(c) for c in data.get("clips", [])],
			enabled_presets=[str(p) for p in data.get("enabled_presets", ["full-frame"])],
			matrix_widths=[int(w) for w in data.get("matrix_widths", [256, 384, 512, 720])],
			matrix_fps=[int(f) for f in data.get("matrix_fps", [12, 16, 24])],
			palette_mode=PaletteMode(data.get("palette_mode", PaletteMode.SINGLE)),
			dither=DitherMode(data.get("dither", DitherMode.FLOYD_STEINBERG)),
			workers=max(1, int(data.get("workers", 6))),
			write_docs=bool(data.get("write_docs", True)),
		)
