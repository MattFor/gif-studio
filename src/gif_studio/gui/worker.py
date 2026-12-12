"""Tk-free background runner: one job at a time, newest request wins."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
import threading
from typing import Any

Job = tuple[Callable[[], Any], Callable[[Any], None], Callable[[Exception], None] | None]


class LatestJobRunner:
	"""Runs jobs on one daemon thread; a submit replaces any job that has not started yet.

	So at most one ffmpeg runs per runner, however fast the user scrubs, and the last request always runs.
	Results go through `post`, which must hand the callback to the UI thread.
	"""

	def __init__(self, post: Callable[[Callable[[], None]], None]) -> None:
		self._post = post
		self._cond = threading.Condition()
		self._pending: Job | None = None
		self._thread: threading.Thread | None = None

	def submit(
		self,
		job: Callable[[], Any],
		on_done: Callable[[Any], None],
		on_error: Callable[[Exception], None] | None = None,
	) -> None:
		with self._cond:
			self._pending = (job, on_done, on_error)
			if self._thread is None:
				self._thread = threading.Thread(target=self._run, daemon=True)
				self._thread.start()
			self._cond.notify()

	def _run(self) -> None:
		while True:
			with self._cond:
				while self._pending is None:
					self._cond.wait()
				job, on_done, on_error = self._pending
				self._pending = None
			try:
				result = job()
			except Exception as exc:
				if on_error is not None:
					self._post(lambda e=exc, cb=on_error: cb(e))
				continue
			self._post(lambda r=result, cb=on_done: cb(r))


class LruCache[K, V]:
	"""Small least-recently-used map for decoded frames."""

	def __init__(self, capacity: int) -> None:
		self._capacity = capacity
		self._data: OrderedDict[K, V] = OrderedDict()

	def get(self, key: K) -> V | None:
		if key not in self._data:
			return None
		self._data.move_to_end(key)
		return self._data[key]

	def put(self, key: K, value: V) -> None:
		self._data[key] = value
		self._data.move_to_end(key)
		while len(self._data) > self._capacity:
			self._data.popitem(last=False)

	def clear(self) -> None:
		self._data.clear()
