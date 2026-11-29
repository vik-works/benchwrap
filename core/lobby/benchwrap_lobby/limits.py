# SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
#
# SPDX-License-Identifier: Apache-2.0

"""Token buckets keyed by client IP (or one global key)."""

from __future__ import annotations

import math
import time

from .config import Rate


class Buckets:
    """Keys (client IPs) live in memory only, and only until their bucket is full again: ``prune`` runs at least every
    ``prune_every`` seconds, so an IP is forgotten a few minutes after its last request at most (the privacy notice
    says so)."""

    def __init__(self, rate: Rate, max_keys: int = 50_000, prune_every: float = 60.0):
        self.rate = rate
        self.max_keys = max_keys
        self.prune_every = prune_every
        self._b: dict[str, tuple[float, float]] = {}  # key -> (tokens, last)
        self._pruned = time.monotonic()

    def take(self, key: str, cost: float = 1.0) -> float:
        """Take ``cost`` tokens. Returns 0 when allowed, else the seconds until it would be."""
        now = time.monotonic()
        if now - self._pruned > self.prune_every:
            self.prune()
        tokens, last = self._b.get(key, (self.rate.burst, now))
        tokens = min(self.rate.burst, tokens + (now - last) * self.rate.rate)
        if tokens >= cost:
            self._b[key] = (tokens - cost, now)
            return 0.0
        self._b[key] = (tokens, now)
        if len(self._b) > self.max_keys:
            self.prune()
        return (cost - tokens) / self.rate.rate if self.rate.rate > 0 else 3600.0

    def peek(self, key: str, cost: float = 1.0) -> float:
        """Like take, without taking."""
        now = time.monotonic()
        tokens, last = self._b.get(key, (self.rate.burst, now))
        tokens = min(self.rate.burst, tokens + (now - last) * self.rate.rate)
        return 0.0 if tokens >= cost else ((cost - tokens) / self.rate.rate if self.rate.rate > 0 else 3600.0)

    def prune(self) -> None:
        """Forget keys whose bucket is full again (they are indistinguishable from new ones)."""
        now = self._pruned = time.monotonic()
        full = [k for k, (t, last) in self._b.items() if t + (now - last) * self.rate.rate >= self.rate.burst]
        for k in full:
            del self._b[k]


def retry_after(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))
