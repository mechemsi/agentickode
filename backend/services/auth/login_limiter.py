# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Slow down password guessing."""

import time
from collections import deque


class LoginLimiter:
    """Refuse logins from an address for a while after too many wrong passwords.

    ponytail: in memory, so per backend process. Clients share a counter when they share an
    address: behind one router, or behind a proxy that is not in TRUSTED_PROXIES. There one
    of them can hold up the login of the others; sessions and tokens keep working.
    """

    def __init__(self, max_failures: int = 10, window_seconds: float = 60):
        self._max_failures = max_failures
        self._window = window_seconds
        self._failures: dict[str, deque[float]] = {}

    def seconds_to_wait(self, address: str) -> int:
        now = time.monotonic()
        for known, failures in list(self._failures.items()):
            while failures and failures[0] <= now - self._window:
                failures.popleft()
            if not failures:
                del self._failures[known]
        failures = self._failures.get(address, deque())
        if len(failures) < self._max_failures:
            return 0
        return int(failures[0] + self._window - now) + 1

    def record_failure(self, address: str) -> None:
        self._failures.setdefault(address, deque()).append(time.monotonic())

    def reset(self, address: str) -> None:
        self._failures.pop(address, None)


login_limiter = LoginLimiter()
