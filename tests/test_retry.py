from __future__ import annotations

from tm.ai.retry import RetryOptions, is_retryable_error, parse_retry_after


def test_retryable_error_classification() -> None:
    assert is_retryable_error("429 Too Many Requests")
    assert is_retryable_error("Connection reset by peer")
    assert not is_retryable_error("401 Unauthorized")
    assert not is_retryable_error(None)


def test_parse_retry_after_seconds_and_http_date() -> None:
    assert parse_retry_after("429 rate limit; Retry-After: 12") == 12.0
    assert parse_retry_after("please retry in 3 seconds") == 3.0
    assert parse_retry_after("Retry-After: Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert parse_retry_after("no hint here") is None


def test_retry_schedule_honors_retry_after_and_caps_delay() -> None:
    options = RetryOptions(base_delay=2.0, max_delay=30.0, jitter=0.0)
    assert options.schedule(1) == 2.0
    assert options.schedule(2) == 4.0
    assert options.schedule(10) == 30.0
    assert options.schedule(1, retry_after=5.0) == 5.0
    assert options.schedule(1, retry_after=120.0) == 30.0


def test_retry_schedule_jitter_stays_within_cap() -> None:
    options = RetryOptions(base_delay=2.0, max_delay=2.0, jitter=0.5)
    for _ in range(20):
        delay = options.schedule(1)
        assert 2.0 <= delay <= 2.0
