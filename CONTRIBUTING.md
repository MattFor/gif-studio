# Contributing

## Setup

Install Python 3.12+ with Tkinter, `ffmpeg` and `ffprobe`, and optionally `yt-dlp`. Then install the package with the development tools:

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

The hooks run the format, lint and type checks on each commit, and the tests before each push. They need `pre-commit` and `shellcheck` on your `PATH`.

## Checks

Run these before you open a pull request:

```sh
ruff format --check .
ruff check .
basedpyright
pytest
shellcheck packaging/*.sh .github/bump-version
```

`tests/test_gui.py` opens real windows and skips when no display is available. On a headless Linux box, run `xvfb-run -a pytest`.

## Code style

- Indent Python with tabs (`ruff.toml`).
- Pass `**subprocess_hidden_kwargs()` (`models.py`) to every child process. It cleans the environment in frozen builds and hides the console window on Windows.
- Keep Tk calls on the main thread. Background work posts its result through the window's UI queue.
- Note user-visible changes under `## [Unreleased]` in `CHANGELOG.md`.
