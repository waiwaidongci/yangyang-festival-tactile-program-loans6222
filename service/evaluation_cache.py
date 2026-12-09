"""Content-addressed memoization for the expensive proposal evaluation.

A review repeatedly revalidates the same saved recommendation. Its evaluation
is fully determined by the request, the active feed version, the facts visible
at the review window, the window itself and the booked claims, so identical
concurrent reviews can share one computation.

The cache is additionally cleared every time a write transaction commits, so a
cached value can never outlive a change to the committed database state.
"""
import threading
from collections import OrderedDict

from .codec import payload_hash


# Maps each live SQLite connection (by id) to the cache owned by its Storage,
# letting the domain layer resolve a cache without an import of the storage
# layer. sqlite3.Connection supports neither attributes nor weak references,
# so the registry is keyed by id and explicitly cleared on connection close.
_CONNECTION_CACHE = {}


def bind_connection(db, cache):
    _CONNECTION_CACHE[id(db)] = cache


def release_connection(db):
    _CONNECTION_CACHE.pop(id(db), None)


def cache_for_connection(db):
    return _CONNECTION_CACHE.get(id(db))


class EvaluationCache:
    def __init__(self, max_entries=128):
        self.max_entries = max_entries
        self._data = OrderedDict()
        self._key_locks = {}
        self._guard = threading.Lock()

    @staticmethod
    def fingerprint(request, feed_version, fact_watermark, known_at, start, end, bookings):
        return payload_hash([request, feed_version, fact_watermark, known_at, start, end, bookings])

    def get_or_compute(self, key, compute):
        with self._guard:
            if key in self._data:
                self._data.move_to_end(key)
                return self._data[key]
            key_lock = self._key_locks.get(key)
            if key_lock is None:
                key_lock = threading.Lock()
                self._key_locks[key] = key_lock
        # Waiting here releases the GIL, letting the single computing thread run.
        with key_lock:
            with self._guard:
                if key in self._data:
                    self._data.move_to_end(key)
                    return self._data[key]
            value = compute()
            with self._guard:
                self._data[key] = value
                self._data.move_to_end(key)
                while len(self._data) > self.max_entries:
                    self._data.popitem(last=False)
                self._key_locks.pop(key, None)
            return value

    def clear(self):
        with self._guard:
            self._data.clear()
            self._key_locks.clear()
