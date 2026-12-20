"""Bounded, thread-affine browser workers for synchronous Playwright."""

import os
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import monotonic, sleep
from types import TracebackType
from typing import Any, TypeVar

from ..config import AppConfig
from .browser import chromium_context

_T = TypeVar("_T")
_UNOPENED = object()


def _available_memory() -> int | None:
    """Read available physical memory in bytes, falling back safely on other hosts."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong), ("available", ctypes.c_ulonglong),
                    ("remaining", ctypes.c_ulonglong * 5),
                ]

            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.available
        elif sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, AttributeError, ValueError, IndexError):
        pass
    return None


def dashboard_workers(pending: int) -> int:
    """Size local browser checks after discovery, with headroom for the OS and UI."""
    if pending <= 1:
        return pending
    # The coordinator's browser is already open. Budget 768 MiB for each extra
    # instance and leave 1.5 GiB free. Five is the largest benchmarked pool.
    memory = _available_memory()
    ram_limit = 2 if memory is None else max(1, memory // (768 * 1024**2) - 1)
    cpu_limit = max(1, (os.cpu_count() or 2) // 2)
    return min(pending, 5, cpu_limit, ram_limit)


class PageLoadGate:
    """Bound simultaneous page loads independently of checks on already loaded pages."""

    def __init__(self, config: AppConfig) -> None:
        self._slots = BoundedSemaphore(config.max_concurrent_pages)
        self._delay = config.page_delay_seconds
        self._gate = Lock()
        self._next_start = 0.0

    def wait_for_turn(self) -> float:
        """Space navigation starts even when several slots open together."""
        if not self._delay:
            return 0.0
        started = monotonic()
        with self._gate:
            delay = self._next_start - monotonic()
            if delay > 0:
                sleep(delay)
            self._next_start = monotonic() + self._delay
        return monotonic() - started if delay > 0 else 0.0

    @contextmanager
    def loading(self) -> Iterator[None]:
        """Acquire capacity before applying the start interval and release it on errors."""
        with self._slots:
            self.wait_for_turn()
            yield


class _Worker:
    """Keep browser creation, use and shutdown on one thread."""

    def __init__(self) -> None:
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="audit-browser")
        self.stack = ExitStack()
        self.context: Any = _UNOPENED
        self.current: Future[Any] | None = None

    def close(self) -> None:
        """Drain pending work before releasing Playwright resources."""
        try:
            self.executor.submit(self.stack.close).result()
        finally:
            self.executor.shutdown()


class BrowserWorkerPool:
    """Reuse one isolated browser context per worker, starting only as many as needed.

    The coordinator submits jobs and consumes plain data returned by each callback.
    Playwright objects belong exclusively to the worker that created them.
    """

    def __init__(
        self,
        config: AppConfig,
        *,
        context_factory: Callable[[AppConfig], AbstractContextManager[Any]] = chromium_context,
        max_workers: int | None = None,
    ) -> None:
        self._config = config
        self._factory = context_factory
        self._limit = config.max_concurrent_pages if max_workers is None else max_workers
        if not 0 <= self._limit <= config.max_concurrent_pages:
            raise ValueError("Worker count must be within the configured page concurrency limit")
        self._workers: list[_Worker] = []
        self._stack = ExitStack()
        self._loads = PageLoadGate(config)
        self._closed = False

    def __enter__(self) -> "BrowserWorkerPool":
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._closed = True
        self._stack.close()

    def wait_for_turn(self) -> float:
        """Share the navigation interval with any work on the coordinator thread."""
        return self._loads.wait_for_turn()

    def submit(
        self, callback: Callable[..., _T], *args: Any,
        on_delay: Callable[[float], None] | None = None,
    ) -> Future[_T]:
        """Run callback(context, *args) after the shared rate limiter permits a start."""
        if self._closed or not self._limit:
            raise RuntimeError("No browser workers available")
        worker = next(
            (item for item in self._workers if item.current is None or item.current.done()), None
        )
        if worker is None:
            if len(self._workers) < self._limit:
                worker = _Worker()
                self._stack.callback(worker.close)
            else:
                worker = self._workers.pop(0)
            self._workers.append(worker)

        def run() -> _T:
            if worker.context is _UNOPENED:
                worker.context = worker.stack.enter_context(self._factory(self._config))
            delay = self.wait_for_turn()
            if delay and on_delay is not None:
                on_delay(delay)
            return callback(worker.context, *args)

        worker.current = worker.executor.submit(run)
        return worker.current
