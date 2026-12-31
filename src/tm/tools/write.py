from __future__ import annotations

import asyncio

from pydantic import BaseModel

from tm.compat import to_thread
from tm.safety import record_file_change
from tm.tools.base import Tool, ToolContext, ToolResult, text_result
from tm.tools.path_utils import resolve_path, write_text_atomic


class WriteParams(BaseModel):
    path: str
    content: str


class WriteTool(Tool[WriteParams]):
    name = "write"
    description = "Create or overwrite a file, creating parent directories as needed."
    parameters_model = WriteParams

    async def execute(self, call_id: str, args: WriteParams, ctx: ToolContext) -> ToolResult:
        path = resolve_path(ctx.cwd, args.path)
        line_count = args.content.count("\n") + (1 if args.content else 0)
        if ctx.dry_run:
            return text_result(f"[dry-run] would write {line_count} lines to {path}")

        existed = path.exists()
        old: bytes | None = None
        if existed:
            try:
                old = await to_thread(path.read_bytes)
            except OSError:
                old = None
        try:
            await write_text_atomic(path, args.content)
        except asyncio.CancelledError:
            # The started write finishes before cancellation propagates; keep
            # the journal in sync so the change remains reversible.
            record_file_change(
                ctx.journal,
                session=ctx.session,
                tool="write",
                path=path,
                existed=existed,
                content=old,
                summary=f"write {path}",
            )
            raise
        except OSError as exc:
            return text_result(f"Could not write {path}: {exc}", is_error=True)
        record_file_change(
            ctx.journal,
            session=ctx.session,
            tool="write",
            path=path,
            existed=existed,
            content=old,
            summary=f"write {path}",
        )
        return text_result(f"Wrote {line_count} lines to {path}")


__all__ = ["WriteParams", "WriteTool"]
