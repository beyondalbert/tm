"""Shared subprocess execution used by the shell and Python tools."""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tm.tools.base import OnUpdate
from tm.utils.abort import AbortSignal

#: How long to keep draining stdout after the main process exits. A daemon
#: child (adb, npm, a server) can inherit the pipe and keep it open forever.
_DRAIN_SECONDS = 2.0


@dataclass
class CommandResult:
    output: str
    returncode: int | None
    timed_out: bool
    aborted: bool
    #: Seconds from spawn to exit (or to the timeout/abort kill).
    elapsed: float = 0.0


async def _wait_for_exit(
    proc: asyncio.subprocess.Process, timeout: float | None = None
) -> bool:
    """Wait for the process itself, not for inherited pipe handles to close."""
    deadline = None if timeout is None else time.monotonic() + timeout
    while proc.returncode is None:
        if deadline is not None and time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.05)
    return True


def _close_transport(proc: asyncio.subprocess.Process) -> None:
    """Close a subprocess transport that may still be open after wait()."""
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        with contextlib.suppress(Exception):
            transport.close()


async def kill_process_tree(proc: asyncio.subprocess.Process) -> bool:
    """Kill ``proc`` and its children. Returns False if it had already exited."""
    if proc.returncode is not None:
        return False
    if os.name == "nt":
        killer = await asyncio.create_subprocess_exec(
            "taskkill",
            "/pid",
            str(proc.pid),
            "/T",
            "/F",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        # Await the killer too: dropping it leaks its subprocess transport and
        # produces "unclosed transport" ResourceWarnings at shutdown.
        try:
            with contextlib.suppress(Exception):
                await killer.wait()
        finally:
            _close_transport(killer)
    else:
        killpg = getattr(os, "killpg", None)
        getpgid = getattr(os, "getpgid", None)
        if killpg is not None and getpgid is not None:
            try:
                killpg(getpgid(proc.pid), 9)
            except (ProcessLookupError, PermissionError):
                proc.kill()
        else:
            proc.kill()
    with contextlib.suppress(ProcessLookupError, asyncio.TimeoutError):
        # process.wait() also waits for inherited stdout handles on Windows, so
        # bound it: a daemon child may keep the pipe open forever.
        await asyncio.wait_for(proc.wait(), timeout=5.0)
    return True


async def run_capture(argv: list[str]) -> tuple[bytes, bytes, int | None]:
    """Run ``argv`` and return ``(stdout, stderr, returncode)``.

    The child is killed if the awaiting task is cancelled, so aborting a tool
    cannot leave a subprocess transport open.
    """
    proc = await asyncio.create_subprocess_exec(
        *argv,
        # No caller feeds input; an inherited console handle would let the
        # child consume the TUI's keystrokes instead of leaving them to Textual.
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await proc.communicate()
    except asyncio.CancelledError:
        await kill_process_tree(proc)
        raise
    finally:
        if proc.returncode is None:
            await kill_process_tree(proc)
        _close_transport(proc)
    return stdout, stderr, proc.returncode


#: Windows: create the child without a console window.
#:
#: A tool process that inherited TM's console can write progress bars, colours
#: and other escape sequences straight to the terminal; that output interleaves
#: with the TUI's own rendering and corrupts the screen. The child's stdout and
#: stderr are pipes either way, so only direct console writes are affected.
_CREATE_NO_WINDOW = 0x08000000


async def stream_command(
    argv: list[str],
    *,
    cwd: Path,
    timeout: int | None = None,
    signal: AbortSignal | None = None,
    on_update: OnUpdate | None = None,
    env: Mapping[str, str] | None = None,
    new_session: bool = True,
) -> CommandResult:
    """Run ``argv`` to completion, streaming combined output.

    Set ``new_session=False`` for commands that need the controlling terminal
    (for example ``sudo``, which reads the password from ``/dev/tty``). Those
    keep the console on Windows; every other command runs detached from it.

    Detached commands also get an empty stdin. Inheriting the console input
    handle would let an interactive child (for example a batch file that waits
    for a menu choice) read the keystrokes meant for the TUI, so Esc and Ctrl+C
    would stop working until that child exits.

    Raises :class:`OSError` when the process cannot be started.
    """
    creationflags = _CREATE_NO_WINDOW if os.name == "nt" and new_session else 0
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        # A detached command must never read from the TUI's console; interactive
        # commands opt in with new_session=False instead.
        stdin=asyncio.subprocess.DEVNULL if new_session else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=new_session and os.name != "nt",
        creationflags=creationflags,
        env=env,
    )

    started = time.monotonic()
    chunks: list[str] = []

    async def read_output() -> None:
        assert proc.stdout is not None
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace")
            chunks.append(text)
            if on_update is not None:
                await on_update(text)

    reader = asyncio.create_task(read_output())
    timed_out = False
    aborted = False

    async def watchdog() -> None:
        nonlocal timed_out, aborted
        tasks: list[asyncio.Task] = []
        if signal is not None:
            tasks.append(asyncio.create_task(signal.wait()))
        if timeout:
            tasks.append(asyncio.create_task(asyncio.sleep(timeout)))
        if not tasks:
            return
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            # The command may have exited naturally at the same moment the
            # timer fired. Only a process that is still running counts as a
            # timeout or abort; otherwise its real exit code is reported.
            if proc.returncode is not None:
                return
            if signal is not None and signal.aborted:
                aborted = True
            else:
                timed_out = True
            if not await kill_process_tree(proc):
                timed_out = False
                aborted = False
        finally:
            for task in tasks:
                task.cancel()

    watch = asyncio.create_task(watchdog())
    try:
        # Process.exit is visible in returncode before inherited pipes close,
        # unlike await proc.wait(), which can block on a daemon holding stdout.
        while proc.returncode is None:
            if timed_out or aborted:
                # Give the transport a moment to record the killed exit code.
                await _wait_for_exit(proc, timeout=5.0)
                break
            await asyncio.sleep(0.05)
        exit_at = time.monotonic()
        # Drain whatever is still buffered, but do not wait for inherited pipe
        # handles to close (for example the adb server).
        try:
            await asyncio.wait_for(reader, timeout=_DRAIN_SECONDS)
        except asyncio.TimeoutError:
            reader.cancel()
    except asyncio.CancelledError:
        await kill_process_tree(proc)
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
        raise
    except BaseException:
        # A failure in the output callback must not leave the child running.
        await kill_process_tree(proc)
        reader.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reader
        raise
    finally:
        watch.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watch
        _close_transport(proc)

    return CommandResult(
        output="".join(chunks).rstrip(),
        returncode=proc.returncode,
        timed_out=timed_out,
        aborted=aborted,
        elapsed=max(exit_at - started, 0.0),
    )


__all__ = ["CommandResult", "kill_process_tree", "run_capture", "stream_command"]
