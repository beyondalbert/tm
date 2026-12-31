"""Console renderer for agent events."""

from __future__ import annotations

import json

from rich.console import Console
from rich.text import Text

from tm.ai.types import AssistantMessage
from tm.core.events import (
    AgentEndEvent,
    AgentEvent,
    AgentNoticeEvent,
    MessageDiscardEvent,
    MessageEndEvent,
    MessageStartEvent,
    MessageUpdateEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
)
from tm.i18n import t as _t
from tm.utils.sanitize import sanitize

_MAX_TOOL_OUTPUT = 4000


class ConsoleAgentUI:
    def __init__(self, console: Console) -> None:
        self.console = console
        self._text_printed = 0
        self._thinking_printed = 0
        self._text_started = False

    async def handle(self, event: AgentEvent) -> None:
        if isinstance(event, MessageStartEvent):
            if isinstance(event.message, AssistantMessage):
                self._text_printed = 0
                self._thinking_printed = 0
                self._text_started = False
        elif isinstance(event, MessageDiscardEvent):
            self._text_printed = 0
            self._thinking_printed = 0
            self._text_started = False
        elif isinstance(event, MessageUpdateEvent):
            self._render_assistant(event.message)
        elif isinstance(event, MessageEndEvent):
            message = event.message
            if isinstance(message, AssistantMessage):
                self._render_assistant(message)
                if self._text_started or self._thinking_printed:
                    self.console.print()
                if message.stop_reason == "error":
                    self.console.print(
                        _t(
                            "console.error",
                            message=sanitize(message.error_message or "unknown error"),
                        ),
                        style="red",
                        markup=False,
                        highlight=False,
                    )
                elif message.stop_reason == "aborted":
                    self.console.print(_t("console.aborted"), style="yellow", markup=False)
                if message.usage and (message.usage.input or message.usage.output):
                    self.console.print(
                        _t(
                            "console.tokens",
                            input=message.usage.input,
                            output=message.usage.output,
                        ),
                        style="dim",
                        markup=False,
                    )
        elif isinstance(event, ToolExecutionStartEvent):
            arguments = sanitize(json.dumps(event.arguments, ensure_ascii=False))
            if len(arguments) > 200:
                arguments = arguments[:200] + "..."
            line = Text()
            line.append("> " + event.tool_name, style="yellow")
            line.append(" " + arguments, style="dim")
            self.console.print(line)
        elif isinstance(event, ToolExecutionEndEvent):
            # Sanitize before truncating: cutting a raw string can leave half a
            # terminal escape sequence in the output.
            output = sanitize(event.output)
            if len(output) > _MAX_TOOL_OUTPUT:
                output = output[:_MAX_TOOL_OUTPUT] + "\n... (trimmed)"
            self.console.print(
                output, style="red" if event.is_error else "dim", markup=False, highlight=False
            )
        elif isinstance(event, AgentNoticeEvent):
            style = "yellow" if event.level in ("warning", "error") else "dim"
            self.console.print(
                sanitize(event.text), style=style, markup=False, highlight=False
            )
        elif isinstance(event, AgentEndEvent) and event.stop_reason == "max_turns":
            self.console.print(
                _t("console.turn_limit"),
                style="yellow",
                markup=False,
            )
        elif isinstance(event, AgentEndEvent) and event.stop_reason == "empty":
            self.console.print(
                _t("console.empty_reply"),
                style="yellow",
                markup=False,
            )
        elif isinstance(event, AgentEndEvent) and event.stop_reason == "length":
            self.console.print(
                _t("console.length_limit"),
                style="yellow",
                markup=False,
            )
        elif isinstance(event, AgentEndEvent) and event.stop_reason == "loop":
            self.console.print(
                _t("console.tool_loop"),
                style="yellow",
                markup=False,
            )
        elif isinstance(event, AgentEndEvent) and event.stop_reason == "tool_parser":
            self.console.print(
                _t("console.tool_markup"),
                style="yellow",
                markup=False,
            )

    def _render_assistant(self, message: AssistantMessage) -> None:
        # Count and print sanitized text, not raw text: a sequence may span two
        # deltas, and removing only the ESC would leave its parameters visible.
        thinking = sanitize(message.thinking())
        self._thinking_printed = min(self._thinking_printed, len(thinking))
        if len(thinking) > self._thinking_printed:
            if self._thinking_printed == 0 and not self._text_started:
                self.console.print(_t("console.thinking"), style="dim", markup=False)
            self.console.print(
                thinking[self._thinking_printed :],
                end="",
                style="dim",
                markup=False,
                highlight=False,
            )
            self._thinking_printed = len(thinking)

        text = sanitize(message.text())
        self._text_printed = min(self._text_printed, len(text))
        if len(text) > self._text_printed:
            if self._thinking_printed and not self._text_started:
                self.console.print()
            self.console.print(
                text[self._text_printed :], end="", markup=False, highlight=False
            )
            self._text_printed = len(text)
            self._text_started = True


__all__ = ["ConsoleAgentUI"]
