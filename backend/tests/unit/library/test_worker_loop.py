from __future__ import annotations

import threading

from procurement_app.library.adapters.inbound.worker import run_worker


class ScriptedRunner:
    """Returns the scripted results in order, then sets `stop`; an Exception is raised."""

    def __init__(self, stop: threading.Event, results: list[bool | Exception]) -> None:
        self.stop, self.results, self.calls = stop, list(results), 0

    def run_once(self) -> bool:
        self.calls += 1
        result = self.results.pop(0)
        if not self.results:
            self.stop.set()
        if isinstance(result, Exception):
            raise result
        return result


def test_stopped_before_start_never_polls() -> None:
    stop = threading.Event()
    stop.set()
    runner = ScriptedRunner(stop, [True])
    run_worker(runner, stop, poll_s=0.01)
    assert runner.calls == 0


def test_runs_until_stop_is_set() -> None:
    stop = threading.Event()
    runner = ScriptedRunner(stop, [True, True, False])
    run_worker(runner, stop, poll_s=0.01)
    assert runner.calls == 3


def test_a_failing_pass_does_not_end_the_worker() -> None:
    stop = threading.Event()
    runner = ScriptedRunner(stop, [ConnectionError("db restarting"), True])
    run_worker(runner, stop, poll_s=0.01)
    assert runner.calls == 2


def test_empty_queue_waits_for_the_poll_interval_or_stop() -> None:
    stop = threading.Event()
    waited: list[float] = []
    original = stop.wait
    stop.wait = lambda timeout=None: waited.append(timeout or 0) or original(0)  # type: ignore[method-assign,func-returns-value]
    run_worker(ScriptedRunner(stop, [False, True]), stop, poll_s=2.5)
    assert waited == [2.5]
