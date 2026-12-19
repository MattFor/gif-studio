"""CLI and GUI entry point for GIF Studio."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from gif_studio import __version__


def build_parser() -> argparse.ArgumentParser:
	parser = argparse.ArgumentParser(
		prog="gif-studio",
		description="Cross-platform workbench for seamless looping GIFs, Discord profile assets, Steam artwork, and animated WebP.",
		epilog="GIF, WebP, PNG and JPEG files and folders open in the viewer; videos, links and projects open in the workbench.",
	)
	parser.add_argument(
		"sources",
		nargs="*",
		metavar="source",
		help="Video file, video link, .gifstudio.json project, or images and folders to view",
	)
	parser.add_argument(
		"-p",
		"--project",
		type=Path,
		help="Load a saved .gifstudio.json project file",
	)
	parser.add_argument(
		"--export",
		action="store_true",
		help="Run headless batch export for --project without launching the GUI",
	)
	mode = parser.add_mutually_exclusive_group()
	mode.add_argument("--view", action="store_true", help="Open the sources in the viewer")
	mode.add_argument("--edit", action="store_true", help="Open a GIF or WebP in the workbench, not the viewer")
	parser.add_argument(
		"--version",
		action="version",
		version=f"%(prog)s {__version__}",
	)
	parser.add_argument(
		"--list-presets",
		action="store_true",
		help="List built-in format presets and exit",
	)
	return parser


def _run_headless_export(project_path: Path) -> int:
	from gif_studio.models import ProjectConfig, human_bytes
	from gif_studio.pipeline import run_batch_export
	from gif_studio.probe import download_url, probe_video

	config = ProjectConfig.load(project_path)
	src_path = Path(config.source_path) if config.source_path else None
	if (src_path is None or not src_path.is_file()) and config.source_url:
		src_path = download_url(config.source_url, on_progress=lambda _f, m: print(m, flush=True))
	if src_path is None or not src_path.is_file():
		print("Error: project has no readable source video.", file=sys.stderr)
		return 1

	video = probe_video(src_path, source_url=config.source_url)
	results = run_batch_export(
		video,
		config,
		on_progress=lambda done, total, msg: print(f"[{done}/{total}] {msg}", flush=True),
	)
	total_bytes = sum(r.size_bytes for r in results)
	errs = [r for r in results if r.status == "ERR"]
	print(f"Finished: {len(results)} files ({human_bytes(total_bytes)}) -> {config.resolved_output_dir()}")
	if errs:
		for r in errs:
			print(f"ERROR {r.rel_path}: {r.error}", file=sys.stderr)
		return 1
	return 0


def _opens_in_viewer(sources: list[str]) -> bool:
	from gif_studio.animation import is_viewable

	return bool(sources) and all(is_viewable(Path(s).expanduser()) for s in sources)


def main(argv: list[str] | None = None) -> int:
	args = build_parser().parse_args(argv)
	if args.list_presets:
		from gif_studio.presets import PRESETS

		for meta in PRESETS:
			print(f"{meta.preset_id:<24} {meta.folder:<24} {meta.summary}")
		return 0

	sources: list[str] = list(args.sources)
	if args.project is None and len(sources) == 1 and sources[0].lower().endswith(".json"):
		args.project, sources = Path(sources[0]), []

	if args.export:
		if args.project is None:
			print("Error: --export requires --project FILE.", file=sys.stderr)
			return 2
		from gif_studio.probe import MediaToolError

		try:
			return _run_headless_export(args.project)
		except MediaToolError as exc:
			print(f"Error: {exc}", file=sys.stderr)
			return 1
		except (OSError, ValueError, KeyError, TypeError) as exc:
			print(f"Error: cannot read project {args.project}: {exc}", file=sys.stderr)
			return 1
		except KeyboardInterrupt:
			return 130

	if args.project is None and (args.view or (not args.edit and _opens_in_viewer(sources))):
		from gif_studio.gui.viewer import run_viewer

		return run_viewer(sources)

	from gif_studio.gui.app import run_gui

	return run_gui(initial_source=sources[0] if sources else None, initial_project=args.project)


if __name__ == "__main__":
	raise SystemExit(main())
