from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from tm.config import load_settings
from tm.tools.base import Tool, ToolContext, ToolResult, text_result
from tm.tools.output import format_truncation, spill_output
from tm.tools.subprocess_utils import stream_command
from tm.tools.truncate import truncate_tail


def shell_argv(command: str) -> list[str]:
    """Return the argv to run ``command`` in the platform's native shell."""
    override = os.environ.get("TM_SHELL")
    if override:
        if os.name == "nt":
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
        return [override, "-lc", command]
    if os.name == "nt":
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    return ["/bin/bash", "-lc", command]


class ShellParams(BaseModel):
    command: str
    timeout: Optional[int] = None
    cwd: Optional[str] = None


class ShellTool(Tool[ShellParams]):
    name = "shell"
    description = (
        "Run a shell command and return its combined stdout/stderr. Output is "
        "truncated to the last 2000 lines or 50KB (the full output is saved to a "
        "file); a non-zero exit code is reported as an error. The command's "
        "stdin is empty, so interactive prompts cannot be answered."
    )
    parameters_model = ShellParams
    execution_mode = "sequential"

    async def execute(self, call_id: str, args: ShellParams, ctx: ToolContext) -> ToolResult:
        cwd = Path(args.cwd) if args.cwd else ctx.cwd
        if not cwd.is_absolute():
            cwd = ctx.cwd / cwd
        if not cwd.exists():
            return text_result(f"Working directory does not exist: {cwd}", is_error=True)

        argv = shell_argv(args.command)
        # A command that never exits would otherwise leave the agent (and the
        # TUI "Working…" spinner) stuck forever. Default to a timeout unless the
        # model asked for a specific one.
        timeout = args.timeout if args.timeout is not None else load_settings().shell_timeout
        try:
            result = await stream_command(
                argv,
                cwd=cwd,
                timeout=timeout,
                signal=ctx.signal,
                on_update=ctx.on_update,
            )
        except OSError as exc:
            return text_result(f"Could not start shell: {exc}", is_error=True)

        truncation = truncate_tail(result.output)
        full_path = (
            spill_output(result.output, name="shell") if truncation.truncated else None
        )
        notes = []
        if result.aborted:
            notes.append("aborted")
        elif result.timed_out:
            notes.append(f"timed out after {timeout}s")
        notes.append(f"exit code {result.returncode}")
        notes.append(f"{result.elapsed:.2f}s")
        parts = [truncation.content] if truncation.content else []
        notice = format_truncation(truncation, full_path=full_path, tail=True)
        if notice:
            parts.append(notice)
        parts.append(f"[{', '.join(notes)}]")
        return text_result(
            "\n".join(parts),
            is_error=result.aborted or result.timed_out or result.returncode != 0,
        )


__all__ = ["ShellParams", "ShellTool", "shell_argv"]
