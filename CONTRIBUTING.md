# Contributing

## Setup

Install Python 3.12+, `ffmpeg`, `ffprobe`, and optionally `yt-dlp`, then install the package with development tools:

```sh
pip install -e ".[dev]"
```

## Checks

Run formatting, linting, type checking, and tests before opening a pull request:

```sh
ruff format --check .
ruff check .
basedpyright
pytest
```

Packaging scripts must pass `shellcheck packaging/*.sh`.
