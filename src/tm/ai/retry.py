"""Provider retry classification and scheduling.

Shared by the agent loop so transient failures are retried with a consistent
policy: exponential backoff with jitter, server-provided ``Retry-After`` hints,
and a configurable cap.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

#: Substrings that mark a provider error as transient (safe to retry).
RETRYABLE_MARKERS = (
    "connection",
    "connect",
    "timeout",
    "timed out",
    "temporarily",
    "temporary",
    "rate limit",
    "429",
    "internal server error",
    "502",
    "503",
    "504",
    "overloaded",
    "unavailable",
    "reset by peer",
    "getaddrinfo",
    "network",
    "timedout",
    "ssl",
    "handshake",
    "broken pipe",
    "server error",
)

_RETRY_AFTER_SECONDS = re.compile(
    r"retry[-_ ]?after\s*[:=]?\s*(\d+(?:\.\d+)?)", re.IGNORECASE
)
_RETRY_AFTER_HTTP = re.compile(r"retry[-_ ]?after\s*[:=]\s*([^\r\n]+)", re.IGNORECASE)
_RETRY_IN = re.compile(
    r"retry\s+(?:again\s+)?in\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b",
    re.IGNORECASE,
)


@dataclass
class RetryOptions:
    """How the agent retries transient provider failures."""

    max_retries: int = 3
    base_delay: float = 2.0
    max_delay: float = 30.0
    #: Fraction of the delay added as random jitter, in [0, 1].
    jitter: float = 0.2

    def schedule(self, attempt: int, retry_after: float | None = None) -> float:
        """Delay in seconds before retry number ``attempt`` (1-based)."""
        if retry_after is not None:
            return max(0.0, min(retry_after, self.max_delay))
        exponent = max(attempt - 1, 0)
        delay = min(self.base_delay * (2.0**exponent), self.max_delay)
        if self.jitter > 0:
            delay += random.uniform(0.0, delay * self.jitter)
        return max(0.0, min(delay, self.max_delay))


DEFAULT_RETRY_OPTIONS = RetryOptions()


def is_retryable_error(message: str | None) -> bool:
    if not message:
        return False
    text = message.lower()
    return any(marker in text for marker in RETRYABLE_MARKERS)


def parse_retry_after(message: str | None) -> float | None:
    """Extract a ``Retry-After`` delay in seconds from an error message."""
    if not message:
        return None
    match = _RETRY_AFTER_SECONDS.search(message)
    if match:
        return max(0.0, float(match.group(1)))
    match = _RETRY_IN.search(message)
    if match:
        return max(0.0, float(match.group(1)))
    match = _RETRY_AFTER_HTTP.search(message)
    if match:
        raw = match.group(1).strip()
        try:
            when = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
        if when is None:
            return None
        if when.tzinfo is None:
            return None
        return max(0.0, when.timestamp() - time.time())
    return None


def retry_delay(
    attempt: int,
    options: RetryOptions | None = None,
    retry_after: float | None = None,
) -> float:
    return (options or DEFAULT_RETRY_OPTIONS).schedule(attempt, retry_after)


__all__ = [
    "DEFAULT_RETRY_OPTIONS",
    "RETRYABLE_MARKERS",
    "RetryOptions",
    "is_retryable_error",
    "parse_retry_after",
    "retry_delay",
]
