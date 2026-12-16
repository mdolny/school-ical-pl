"""The cache on its own: TTL, stale-while-revalidate, single flight and the retry pause."""

import threading
import traceback
from datetime import UTC, datetime, timedelta

import pytest
import time_machine
from conftest import FakeClock

from school_ical_pl.cache import REQUEST_BUDGET_SECONDS, Cache, Reading
from school_ical_pl.errors import (
    FeatureUnavailable,
    OutOfTime,
    PortalChanged,
    RateLimited,
    TokenExpired,
    Unreachable,
    UpstreamUnavailable,
)

TTL = 1800
WEEK = 7 * 24 * 3600


class Loader:
    """Returns the queued results in order; an exception in the queue is raised."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def cache(clock):
    return Cache(clock.monotonic)


def test_a_value_is_served_without_loading_until_it_is_older_than_its_ttl(cache, clock):
    load = Loader("one", "two")
    assert cache.get("k", TTL, load).value == "one"
    clock.advance(TTL)

    hit = cache.get("k", TTL, load)

    assert (hit.value, hit.stale, hit.age, load.calls) == ("one", False, TTL, 1)


def test_keys_are_independent(cache):
    assert cache.get(("a", 1), TTL, Loader("a")).value == "a"
    assert cache.get(("b", 1), TTL, Loader("b")).value == "b"


def test_inline_a_stale_value_is_reloaded_before_it_is_served(cache, clock):
    load = Loader("one", "two")
    cache.get("k", TTL, load)
    clock.advance(TTL + 1)

    hit = cache.get("k", TTL, load)

    assert (hit.value, hit.stale, hit.age) == ("two", False, 0)


def test_inline_a_failed_reload_serves_the_old_value_and_pauses_before_retrying(
    cache, clock
):
    load = Loader("one", UpstreamUnavailable("down"), "two")
    cache.get("k", TTL, load)
    clock.advance(TTL + 1)

    failed = cache.get("k", TTL, load)
    clock.advance(59)
    paused = cache.get("k", TTL, load)

    assert (failed.value, failed.stale, failed.age) == ("one", True, TTL + 1)
    assert (paused.value, paused.stale, load.calls) == ("one", True, 2)
    clock.advance(1)
    assert cache.get("k", TTL, load).value == "two"


def test_the_pause_follows_a_longer_retry_after(cache, clock):
    load = Loader("one", RateLimited("429", 600), "two")
    cache.get("k", TTL, load)
    clock.advance(TTL + 1)
    cache.get("k", TTL, load)

    clock.advance(599)
    assert cache.get("k", TTL, load).value == "one"
    clock.advance(1)
    assert cache.get("k", TTL, load).value == "two"


def test_nothing_is_stored_after_a_failed_first_load(cache):
    load = Loader(UpstreamUnavailable("down"), "one")

    with pytest.raises(UpstreamUnavailable):
        cache.get("k", TTL, load)

    assert cache.get("k", TTL, load).value == "one"


def test_past_max_stale_the_old_value_is_not_served_any_more(cache, clock):
    load = Loader("one", UpstreamUnavailable("down"), "two")
    cache.get("k", TTL, load)
    clock.advance(WEEK + 1)

    with pytest.raises(UpstreamUnavailable):
        cache.get("k", TTL, load)

    assert cache.get("k", TTL, load).value == "two"


def test_reload_fetches_a_fresh_value_and_keeps_it_when_that_fails(cache, clock):
    cache.get("k", 60, Loader("old"))

    assert cache.reload("k", Loader("new")).value == "new"

    with pytest.raises(UpstreamUnavailable):
        cache.reload("k", Loader(UpstreamUnavailable("down")))
    paused = Loader("never asked")
    with pytest.raises(UpstreamUnavailable):
        cache.reload("k", paused)  # the pause after a failure holds
    assert paused.calls == 0
    assert cache.get("k", 60, paused).value == "new"


def test_a_forgotten_key_is_loaded_again(cache):
    load = Loader("one", "two")
    cache.get("k", TTL, load)
    cache.forget("k")
    cache.forget("never-there")

    assert cache.get("k", TTL, load).value == "two"


# --- Background refresh -----------------------------------------------------------------------------


def _background(clock):
    tasks = []
    return Cache(clock.monotonic, spawn=tasks.append), tasks


def test_in_the_background_the_old_value_is_served_first_and_refreshed_once(clock):
    cache, tasks = _background(clock)
    load = Loader("one", "two")
    cache.get("k", TTL, load, background=True)  # the first load is always inline
    clock.advance(TTL + 1)

    first = cache.get("k", TTL, load, background=True)
    second = cache.get("k", TTL, load, background=True)  # a refresh is already running

    assert (first.value, first.stale, second.value) == ("one", True, "one")
    assert (load.calls, len(tasks)) == (1, 1)
    tasks[0]()
    assert cache.get("k", TTL, load, background=True).value == "two"


def test_a_failed_background_refresh_is_logged_and_keeps_the_old_value(clock, caplog):
    cache, tasks = _background(clock)
    load = Loader("one", UpstreamUnavailable("down"), "two")
    cache.get("k", TTL, load, background=True)
    clock.advance(TTL + 1)
    cache.get("k", TTL, load, background=True)

    tasks.pop()()

    assert "Background refresh failed" in caplog.text
    assert cache.get("k", TTL, load, background=True).value == "one"
    assert tasks == []  # paused: no new refresh yet
    clock.advance(60)
    cache.get("k", TTL, load, background=True)
    tasks.pop()()
    assert cache.get("k", TTL, load, background=True).value == "two"


def test_a_refresh_thread_that_cannot_start_does_not_block_later_ones(clock, caplog):
    def refuse(task):
        raise RuntimeError("can't start new thread")

    cache = Cache(clock.monotonic, spawn=refuse)
    load = Loader("one", "two")
    cache.get("k", TTL, load, background=True)
    clock.advance(TTL + 1)

    assert cache.get("k", TTL, load, background=True).value == "one"
    assert cache.get("k", TTL, load).value == "two"  # the key is not left locked
    assert "Could not start" in caplog.text


def test_the_default_background_refresh_runs_in_a_thread(clock):
    cache = Cache(clock.monotonic)
    done = threading.Event()
    cache.get("k", TTL, lambda: "one", background=True)
    clock.advance(TTL + 1)

    def reload():
        done.set()
        return "two"

    cache.get("k", TTL, reload, background=True)

    assert done.wait(5)


# --- Single flight ----------------------------------------------------------------------------------

THREADS = 5


class CountingLock:
    """A lock that says when `THREADS` callers have asked for it."""

    def __init__(self):
        self.lock = threading.Lock()
        self.asked = 0
        self.all_asked = threading.Event()

    def __enter__(self):
        self.asked += 1
        if self.asked == THREADS:
            self.all_asked.set()
        self.lock.acquire()

    def __exit__(self, *exc):
        self.lock.release()


def _race(cache, outcome):
    """`THREADS` concurrent first requests for one key while its load is held open."""
    lock = CountingLock()
    cache._slot("k").lock = lock
    calls, results = [], []

    def load():
        calls.append(1)
        assert lock.all_asked.wait(5)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def request():
        try:
            results.append(cache.get("k", TTL, load).value)
        except UpstreamUnavailable as e:
            results.append(e)

    threads = [threading.Thread(target=request) for _ in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    return len(calls), results


def test_concurrent_requests_trigger_one_fetch():
    assert _race(Cache(FakeClock().monotonic), "one") == (1, ["one"] * THREADS)


def test_concurrent_requests_share_one_failure():
    error = UpstreamUnavailable("down")

    calls, results = _race(Cache(FakeClock().monotonic), error)

    assert calls == 1
    assert [(type(r), r.args) for r in results] == [(type(error), error.args)] * THREADS


# --- One request's view -----------------------------------------------------------------------------


def test_a_reading_remembers_the_oldest_and_whether_anything_was_stale(cache, clock):
    cache.get("old", TTL, lambda: "a")
    clock.advance(100)
    reading = Reading(cache)

    reading.get("new", TTL, lambda: "b")
    reading.get("old", TTL, lambda: "unused")

    assert (reading.oldest, reading.stale) == (100, False)


@pytest.mark.parametrize(
    "error",
    [
        UpstreamUnavailable("timeout"),
        RateLimited("429", None),
        TokenExpired("401"),
        PortalChanged("no key"),
    ],
    ids=["unavailable", "429", "401", "changed"],
)
def test_after_an_upstream_failure_a_request_does_not_go_upstream_again(
    cache, clock, error
):
    cache.get("b", TTL, lambda: "old b")
    clock.advance(TTL + 1)
    reading = Reading(cache)
    untouched = Loader("new b")
    cold = Loader("c")

    with pytest.raises(type(error)):
        reading.get("a", TTL, Loader(error))
    assert reading.get("b", TTL, untouched) == "old b"
    with pytest.raises(type(error)):
        reading.get("c", TTL, cold)

    assert (untouched.calls, cold.calls, reading.stale) == (0, 0, True)


def test_a_feature_the_school_lacks_does_not_stop_the_other_parts(cache):
    reading = Reading(cache)

    with pytest.raises(FeatureUnavailable):
        reading.get("a", TTL, Loader(FeatureUnavailable("404")))

    assert reading.get("b", TTL, Loader("b")) == "b"


@pytest.mark.parametrize(
    ("error", "stops"),
    [
        (UpstreamUnavailable("500"), False),
        (PortalChanged("no key"), False),
        (Unreachable("timeout"), True),
        (RateLimited("429", None), True),
    ],
    ids=["500", "changed", "timeout", "429"],
)
def test_a_tolerated_part_stops_the_others_only_without_an_answer(cache, error, stops):
    reading = Reading(cache)
    with pytest.raises(type(error)):
        reading.get("names", TTL, Loader(error), tolerated=True)
    other = Loader("b")

    if stops:
        with pytest.raises(type(error)):
            reading.get("b", TTL, other)
    else:
        assert reading.get("b", TTL, other) == "b"
    assert other.calls == (0 if stops else 1)


def test_a_429_pauses_a_key_that_has_nothing_to_serve_too(cache, clock):
    load = Loader(RateLimited("429", 600), "one")
    with pytest.raises(RateLimited):
        cache.get("k", TTL, load)

    clock.advance(599)
    with pytest.raises(RateLimited):
        cache.get("k", TTL, load)
    assert load.calls == 1
    clock.advance(1)
    assert cache.get("k", TTL, load).value == "one"


# --- Long-running processes and threads -------------------------------------------------------------


def test_a_stored_error_is_raised_as_a_fresh_copy(cache):
    load = Loader(RateLimited("slow down", retry_after=600))
    with pytest.raises(RateLimited):
        cache.get("k", TTL, load)

    errors = []
    for _ in range(200):
        with pytest.raises(RateLimited) as caught:
            cache.get("k", TTL, load)
        errors.append(caught.value)

    depths = {len(traceback.extract_tb(e.__traceback__)) for e in errors}
    assert len(depths) == 1  # the traceback does not grow with every request
    assert errors[0] is not errors[1]
    assert (str(errors[-1]), errors[-1].retry_after) == ("slow down", 600)


def test_a_request_out_of_time_asks_nothing_more_and_does_not_pause_the_key(
    cache, clock
):
    cache.get("k", TTL, lambda: "old")
    clock.advance(TTL + 1)
    late = Reading(cache)
    clock.advance(REQUEST_BUDGET_SECONDS)
    load = Loader("new", "cold")

    assert late.get("k", TTL, load) == "old"
    assert late.stale
    with pytest.raises(OutOfTime):
        late.get("other", TTL, load)
    assert load.calls == 0
    assert Reading(cache).get("k", TTL, load) == "new"  # the next request asks at once
    assert Reading(cache).get("other", TTL, load) == "cold"


def test_a_pause_that_starts_while_a_refresh_is_being_claimed_is_respected(clock):
    cache, tasks = _background(clock)
    cache.get("k", TTL, lambda: "one")
    clock.advance(TTL + 1)
    slot = cache._slot("k")

    class FailedJustBefore:
        """Another thread's refresh fails between this one's first look and its claim."""

        lock = threading.Lock()

        def acquire(self, blocking=True):
            slot.retry_at = clock.monotonic() + 60
            return self.lock.acquire(blocking=blocking)

        def release(self):
            self.lock.release()

    slot.lock = FailedJustBefore()

    assert cache.get("k", TTL, lambda: "two", background=True).value == "one"
    assert tasks == []
    assert not FailedJustBefore.lock.locked()


def test_a_background_refresh_that_is_out_of_time_is_a_warning_without_a_traceback(
    clock, caplog
):
    cache, tasks = _background(clock)
    cache.get("k", TTL, lambda: "one")
    clock.advance(TTL + 1)
    reading = Reading(cache, background=True)
    reading.get("k", TTL, lambda: "two")
    clock.advance(REQUEST_BUDGET_SECONDS)

    tasks.pop()()

    (record,) = caplog.records
    assert (record.levelname, record.exc_info) == ("WARNING", None)


def test_a_reload_that_brings_the_same_value_keeps_the_time_it_was_first_seen(
    cache, clock
):
    answers = iter([["a"], ["a"], ["b"]])
    seen = []
    for minutes in (0, 31, 62):
        moment = datetime(2026, 3, 4, 9, tzinfo=UTC) + timedelta(minutes=minutes)
        with time_machine.travel(moment, tick=False):
            seen.append(cache.get("k", 1800, lambda: next(answers)))
        clock.advance(1860)

    assert [(hit.value, hit.fetched.minute, hit.stale) for hit in seen] == [
        (["a"], 0, False),
        (["a"], 0, False),
        (["b"], 2, False),
    ]
    assert seen[2].fetched.hour == 10
