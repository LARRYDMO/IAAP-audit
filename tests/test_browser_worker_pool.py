"""Concurrency, browser affinity and rate-limit regressions without external requests."""

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from threading import Barrier, get_ident

import pytest

from a11y_audit.config import AppConfig
from a11y_audit.crawler import worker_pool
from a11y_audit.crawler.worker_pool import BrowserWorkerPool


@pytest.mark.parametrize(
    ("pending", "cpu", "memory_mib", "expected"),
    [
        (0, 12, 8192, 0), (1, 12, 8192, 1), (3, 12, 8192, 3),
        (100, 12, 8192, 5), (100, 4, 8192, 2), (100, 12, 2048, 1),
        (100, 12, None, 2), (100, None, 8192, 1),
    ],
)
def test_automatic_checks_fit_the_page_count_cpu_and_memory(
    monkeypatch: pytest.MonkeyPatch, pending: int, cpu: int | None, memory_mib: int | None,
    expected: int,
) -> None:
    """Unknown hardware or low free memory must not trigger a large pool."""
    memory = None if memory_mib is None else memory_mib * 1024**2
    monkeypatch.setattr(worker_pool, "_available_memory", lambda: memory)
    monkeypatch.setattr(worker_pool.os, "cpu_count", lambda: cpu)
    assert worker_pool.dashboard_workers(pending) == expected


def test_load_gate_releases_capacity_before_local_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Five local checks can overlap while the two webpage slots remain rate limited."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Lock

    gate = worker_pool.PageLoadGate(AppConfig(page_delay_seconds=1))
    first_loads = Barrier(2, timeout=5)
    all_checks = Barrier(5, timeout=5)
    lock = Lock()
    now = [20.0]
    starts: list[float] = []
    monkeypatch.setattr(worker_pool, "monotonic", lambda: now[0])
    monkeypatch.setattr(worker_pool, "sleep", lambda t: now.__setitem__(0, now[0] + t))
    active = peak = 0

    def inspect() -> None:
        nonlocal active, peak
        with gate.loading():
            with lock:
                starts.append(now[0])
                active += 1
                peak = max(peak, active)
                first_pair = len(starts) <= 2
            if first_pair:
                first_loads.wait()
            with lock:
                active -= 1
        all_checks.wait()

    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(inspect) for _ in range(5)]
        for future in futures:
            future.result()
    assert peak == 2
    assert len(starts) == 5 and now[0] == 24


def test_lazily_reuse_browser_on_owner_thread_and_clean_up_after_failure() -> None:
    """A single page requires just one context even with a high worker limit."""
    opened: list[int] = []
    closed: list[int] = []

    @contextmanager
    def browser(_: AppConfig) -> Iterator[int]:
        opened.append(get_ident())
        try:
            yield get_ident()
        finally:
            closed.append(get_ident())

    def fail(owner: int) -> None:
        assert owner == get_ident()
        raise ValueError("page processing failed")

    cfg = AppConfig(max_concurrent_pages=10, page_delay_seconds=0)
    with pytest.raises(ValueError, match="page processing failed"), BrowserWorkerPool(
        cfg, context_factory=browser,
    ) as pool:
        assert not opened
        assert pool.submit(lambda owner: owner == get_ident()).result()
        pool.submit(fail).result()
    assert len(opened) == 1 and opened == closed
    with pytest.raises(RuntimeError):
        pool.submit(fail)


def test_five_concurrent_browsers_observe_one_global_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shared clock verifies spacing even when all five jobs overlap."""
    now = [10.0]
    sleeps: list[float] = []

    def advance(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(worker_pool, "monotonic", lambda: now[0])
    monkeypatch.setattr(worker_pool, "sleep", advance)
    cfg = AppConfig(max_concurrent_pages=5, page_delay_seconds=1)
    barrier = Barrier(5, timeout=10)

    def hold(owner: int) -> int:
        assert owner == get_ident()
        barrier.wait()
        return owner

    with BrowserWorkerPool(cfg, context_factory=lambda _: nullcontext(get_ident())) as pool:
        jobs = [pool.submit(hold) for _ in range(5)]
        assert len({job.result() for job in jobs}) == 5
        assert sleeps == [1.0] * 4
        assert pool.wait_for_turn() == 1.0
        assert sleeps == [1.0] * 5


def test_limit_allows_main_thread_only_and_rejects_extra_workers() -> None:
    """The coordinator can contribute its browser to the configured capacity."""
    cfg = AppConfig(max_concurrent_pages=1)
    with pytest.raises(ValueError, match="concurrency limit"):
        BrowserWorkerPool(cfg, max_workers=2)
    with BrowserWorkerPool(cfg, max_workers=0) as pool:
        assert pool.wait_for_turn() == 0
        with pytest.raises(RuntimeError):
            pool.submit(lambda ctx: None)
