"""In-memory TTL cache with stale-while-revalidate and single flight (architecture 3.3).

An entry younger than its TTL is served as it is. An older one is stale: it is refreshed, inline
or in the background, and served in the meantime or when the refresh fails. Past `max_stale` it is
not served any more. One lock per key means concurrent requests trigger one upstream fetch.
"""

import copy
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from school_ical_pl.errors import (
    FeatureUnavailable,
    OutOfTime,
    RateLimited,
    Unreachable,
    UpstreamError,
)
from school_ical_pl.models import FeedCache

log = logging.getLogger(__name__)

FREE_DAYS_TTL = 24 * 3600
LOOKUPS_TTL = 4 * 3600
CHILDREN_TTL = 24 * 3600
# Timetables, HomeWorks and meetings use Settings.cache_ttl (30 minutes or more).
MAX_STALE_SECONDS = 7 * 24 * 3600
# After a failed refresh a stale entry is served this long before upstream is asked again.
RETRY_COOLDOWN_SECONDS = 60
# A request starts no new upstream load after this long. A load already running is not cut off, and
# one load can chain several calls (an API token renewal, even a password login), each with its own
# timeouts and retries. Worst case measured in review: about 130 s on a cold start, about 173 s when
# both portal tokens are dead after 8 idle days.
REQUEST_BUDGET_SECONDS = 40
# Filtered feeds are asked for by URL, so only this many last-good copies of them are kept.
MAX_FILTERED_FEEDS = 64


@dataclass(frozen=True)
class Hit[T]:
    value: T
    age: float
    stale: bool
    fetched: datetime  # wall-clock time (UTC) this value was first loaded


@dataclass
class _Slot:
    lock: threading.Lock = field(default_factory=threading.Lock)
    # (value, clock reading of the last load, wall-clock time the value was first loaded)
    entry: tuple[Any, float, datetime] | None = None
    retry_at: float = 0.0
    failures: int = 0
    error: Exception | None = None


def _spawn_thread(task: Callable[[], None]) -> None:
    threading.Thread(target=task, daemon=True).start()


def _cooldown(error: Exception) -> float:
    hint = error.capped_retry_after if isinstance(error, RateLimited) else None
    return max(RETRY_COOLDOWN_SECONDS, hint or 0)


class Cache:
    def __init__(
        self,
        clock: Callable[[], float],
        *,
        max_stale: float = MAX_STALE_SECONDS,
        spawn: Callable[[Callable[[], None]], None] = _spawn_thread,
    ) -> None:
        self.max_stale = max_stale
        self._clock = clock
        self._spawn = spawn
        self._slots: dict[Hashable, _Slot] = {}
        self._guard = threading.Lock()

    def now(self) -> float:
        return self._clock()

    def get[T](
        self,
        key: Hashable,
        ttl: float,
        load: Callable[[], T],
        *,
        background: bool = False,
    ) -> Hit[T]:
        """The value for `key`. Raises what `load` raises when there is nothing usable to serve.

        `background=True` serves a stale value at once and refreshes it in another thread; use it
        only on a server that runs more than one thread.
        """
        slot = self._slot(key)
        entry = slot.entry
        if entry is None or self._clock() - entry[1] > self.max_stale:
            return self._load(slot, ttl, load)
        if self._clock() - entry[1] <= ttl:
            return self._hit(entry, ttl)
        if background:
            self._refresh_in_background(slot, ttl, load)
            return self._hit(entry, ttl)
        return self._refresh(slot, ttl, load)

    def reload[T](self, key: Hashable, load: Callable[[], T]) -> Hit[T]:
        """Fetch `key` now, whatever its age: for a caller that sees the stored value lacks
        something. A failure raises and keeps the stored value; the pause after one holds.
        """
        slot = self._slot(key)
        with slot.lock:
            if slot.error is not None and self._clock() < slot.retry_at:
                raise copy.copy(slot.error)
            return self._store(slot, load)

    def forget(self, key: Hashable) -> None:
        with self._guard:
            self._slots.pop(key, None)

    def _slot(self, key: Hashable) -> _Slot:
        with self._guard:
            return self._slots.setdefault(key, _Slot())

    def _hit(self, entry: tuple[Any, float, datetime], ttl: float) -> Hit[Any]:
        age = self._clock() - entry[1]
        return Hit(entry[0], age, age > ttl, entry[2])

    def _is_fresh(self, slot: _Slot, ttl: float) -> bool:
        return slot.entry is not None and self._clock() - slot.entry[1] <= ttl

    def _store[T](self, slot: _Slot, load: Callable[[], T]) -> Hit[T]:
        """Call `load` (the slot lock is held) and keep the result; a failure keeps nothing."""
        try:
            value = load()
        except OutOfTime:
            raise  # nothing was asked, so the key is not paused
        except Exception as e:
            slot.failures += 1
            slot.error = e
            slot.retry_at = self._clock() + _cooldown(e)
            raise
        # A reload with the same value keeps its time: the feed's DTSTAMP, and so its bytes,
        # change only when the data does.
        previous = slot.entry
        unchanged = previous is not None and previous[0] == value
        fetched = previous[2] if previous and unchanged else datetime.now(UTC)
        slot.entry = (value, self._clock(), fetched)
        slot.error, slot.retry_at = None, 0.0
        return Hit(value, 0.0, False, fetched)

    def _load[T](self, slot: _Slot, ttl: float, load: Callable[[], T]) -> Hit[T]:
        """Nothing usable is stored: fetch now. Callers that waited share the outcome, and after
        a 429 nobody asks again before the pause is over.
        """
        seen = slot.failures
        with slot.lock:
            if slot.entry is not None and self._is_fresh(slot, ttl):
                return self._hit(slot.entry, ttl)
            if slot.error is not None and (
                slot.failures != seen  # failed while this caller waited
                or (
                    isinstance(slot.error, RateLimited)
                    and self._clock() < slot.retry_at
                )
            ):
                # A copy: raising the stored one again and again would grow its traceback.
                raise copy.copy(slot.error)
            return self._store(slot, load)

    def _refresh[T](self, slot: _Slot, ttl: float, load: Callable[[], T]) -> Hit[T]:
        with slot.lock:
            if not self._is_fresh(slot, ttl) and self._clock() >= slot.retry_at:
                try:
                    return self._store(slot, load)
                except OutOfTime as e:
                    log.warning(f"Serving stale data: {e}")
                except Exception:
                    log.exception("Refresh failed; serving stale data")
            assert slot.entry is not None  # only stale entries are refreshed
            return self._hit(slot.entry, ttl)

    def _refresh_in_background(
        self, slot: _Slot, ttl: float, load: Callable[[], object]
    ) -> None:
        if not slot.lock.acquire(blocking=False):
            return  # a refresh is already running
        if self._clock() < slot.retry_at:  # read under the lock: paused after a failure
            slot.lock.release()
            return

        def task() -> None:
            try:
                if not self._is_fresh(slot, ttl):
                    self._store(slot, load)
            except OutOfTime as e:
                log.warning(f"Keeping stale data: {e}")
            except Exception:
                log.exception("Background refresh failed; keeping stale data")
            finally:
                slot.lock.release()

        try:
            self._spawn(task)
        except RuntimeError:
            slot.lock.release()
            log.exception("Could not start a background refresh")


class RecentFeeds:
    """The last good copies of filtered feeds, the least recently built dropped first."""

    def __init__(self, size: int = MAX_FILTERED_FEEDS) -> None:
        self._size = size
        self._feeds: OrderedDict[Hashable, FeedCache] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, key: Hashable, feed: FeedCache) -> None:
        with self._lock:
            self._feeds[key] = feed
            self._feeds.move_to_end(key)
            while len(self._feeds) > self._size:
                self._feeds.popitem(last=False)

    def get(self, key: Hashable) -> FeedCache | None:
        with self._lock:
            return self._feeds.get(key)

    def __len__(self) -> int:
        return len(self._feeds)


class Reading:
    """One request's view of the cache: how old and how stale what it got was.

    After one upstream failure the request does not go upstream again (a missing feature, 403/404,
    is not a failure), so a slow or unwilling Librus costs one failed call, not one per section.
    A `tolerated` part (a name lookup: the feed is built without it) only stops the others when
    there was no answer at all or Librus said 429. A slow 5xx there is bounded by time instead:
    after `REQUEST_BUDGET_SECONDS` the request starts no new load.
    """

    def __init__(self, cache: Cache, *, background: bool = False) -> None:
        self.oldest = 0.0
        self.stale = False
        # Latest change among what was read; it goes into every DTSTAMP.
        self.newest = datetime.fromtimestamp(0, UTC)
        self._cache = cache
        self._background = background
        self._down: UpstreamError | None = None
        self._deadline = cache.now() + REQUEST_BUDGET_SECONDS

    def get[T](
        self,
        key: Hashable,
        ttl: float,
        load: Callable[[], T],
        *,
        tolerated: bool = False,
    ) -> T:
        guarded = self._guarded(load, tolerated=tolerated)
        hit = self._cache.get(key, ttl, guarded, background=self._background)
        self.stale = self.stale or hit.stale
        self.oldest = max(self.oldest, hit.age)
        self.newest = max(self.newest, hit.fetched)
        return hit.value

    def reload[T](self, key: Hashable, load: Callable[[], T]) -> T:
        """`Cache.reload` for a tolerated part of this request, under the same limits."""
        hit = self._cache.reload(key, self._guarded(load, tolerated=True))
        self.newest = max(self.newest, hit.fetched)
        return hit.value

    def _guarded[T](self, load: Callable[[], T], *, tolerated: bool) -> Callable[[], T]:
        """`load`, refused once upstream is down or the request's time is used up."""

        def guarded() -> T:
            if self._down is not None:
                raise self._down
            if self._cache.now() >= self._deadline:
                raise OutOfTime("the request's time for upstream calls is used up")
            try:
                return load()
            except UpstreamError as e:
                stops = (Unreachable, RateLimited) if tolerated else UpstreamError
                if isinstance(e, stops) and not isinstance(e, FeatureUnavailable):
                    self._down = e
                raise

        return guarded
