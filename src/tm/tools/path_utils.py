from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
from pathlib import Path

from tm.compat import to_thread


def resolve_path(cwd: Path, raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = cwd / path
    return path


def atomic_write_text(path: Path, content: str) -> None:
    """Write ``content`` to ``path`` without ever exposing a partial file.

    The data goes to a temporary file in the same directory and is moved into
    place with ``os.replace``. A crash or cancellation leaves either the old
    file or the complete new one.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp), str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


async def write_text_atomic(path: Path, content: str) -> None:
    """Run :func:`atomic_write_text` off the event loop, cancellation-safe.

    Once the write has started it is allowed to finish before cancellation
    propagates; an abort before the call leaves the file untouched.
    """
    task = asyncio.ensure_future(to_thread(atomic_write_text, path, content))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await task
        raise


__all__ = ["atomic_write_text", "resolve_path", "write_text_atomic"]
