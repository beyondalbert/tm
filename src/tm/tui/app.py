"""Textual terminal UI for TM, styled to match pi's interactive mode."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Dict, Optional

from rich.console import Console
from rich.markdown import Markdown as RichMarkdown
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Button, Input, Label, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from tm.ai.types import AssistantMessage, Model, TextContent, ToolResultMessage, Usage, UserMessage
from tm.cli.autocomplete import (
    Completion,
    FileIndex,
    Span,
    apply_completion,
    command_completions,
    detect,
)
from tm.cli.commands import ExitSignal, command_specs
from tm.clipboard import copy_to_clipboard
from tm.config import (
    SETTING_FIELDS,
    SettingField,
    Settings,
    config_dir,
    format_setting_value,
    parse_setting_value,
)
from tm.core.agent import Agent
from tm.core.events import (
    AgentEndEvent,
    AgentEvent,
    AgentNoticeEvent,
    AgentStartEvent,
    MessageDiscardEvent,
    MessageEndEvent,
    MessageStartEvent,
    MessageUpdateEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    TurnStartEvent,
)
from tm.core.session import SessionInfo
from tm.i18n import t as _t
from tm.permissions import ApprovalOutcome, SessionApprover
from tm.utils.sanitize import sanitize

# pi dark theme palette
_TEXT = "#d4d4d4"
_DIM = "#666666"
_MUTED = "#808080"
_ACCENT = "#8abeb7"
_BORDER_MUTED = "#505050"
_ERROR = "#cc6666"
_WARNING = "#ffff00"
_USER_BG = "#343541"
_INPUT_BG = "#26262e"
_TOOL_BG = "#282832"
_TOOL_OK_BG = "#283228"
_TOOL_ERR_BG = "#3c2828"

_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

#: Cap a single rendered block so one huge message cannot stall layout.
_MAX_BODY_CHARS = 20000

#: Terminal escapes in tool output or a model reply would otherwise be written
#: straight to the terminal (Textual strips Bell/Backspace/VT/FF/CR, not ESC) and
#: corrupt the screen. Shared with the console renderer, which needs the same
#: protection.
_sanitize = sanitize


def format_tokens(count: int) -> str:
    if count < 1000:
        return str(count)
    if count < 1_000_000:
        return f"{count / 1000:.1f}k"
    return f"{count / 1_000_000:.1f}M"


def _display_path(value: object, cwd: Path | None = None) -> str:
    raw = str(value) if value else "."
    base = cwd or Path.cwd()
    path = Path(raw)
    if not path.is_absolute():
        path = base / path
    try:
        result = str(path.resolve().relative_to(base.resolve())).replace("\\", "/")
    except ValueError:
        result = str(path)
    return _sanitize(result)


def _int_or_none(value: object) -> int | None:
    """Coerce a stored tool argument to an int.

    A resumed session can contain values the model emitted as strings (for
    example ``"limit": "26"``) even though the tool schema asks for integers.
    Rendering history must tolerate that instead of raising.
    """
    if isinstance(value, (int, float, str)):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    return None


def tool_title(name: str, arguments: dict) -> Text:
    """Render a tool call title the way pi does (name bold, args coloured)."""
    text = Text()
    if name == "read":
        text.append("read", f"bold {_TEXT}")
        text.append(" " + _display_path(arguments.get("path")), _ACCENT)
        offset, limit = arguments.get("offset"), arguments.get("limit")
        if offset is not None or limit is not None:
            start = _int_or_none(offset) or 1
            count = _int_or_none(limit)
            end = start + count - 1 if count is not None else None
            text.append(f":{start}" + (f"-{end}" if end else ""), _WARNING)
    elif name in ("write", "edit"):
        text.append(name, f"bold {_TEXT}")
        text.append(" " + _display_path(arguments.get("path")), _ACCENT)
    elif name == "shell":
        text.append("$ ", f"bold {_TEXT}")
        text.append(_sanitize(str(arguments.get("command", ""))), f"bold {_TEXT}")
    elif name == "grep":
        text.append("grep", f"bold {_TEXT}")
        text.append(" /" + _sanitize(str(arguments.get("pattern", ""))) + "/", _ACCENT)
        text.append(" in " + _display_path(arguments.get("path", ".")), _MUTED)
        if arguments.get("glob"):
            text.append(f" ({_sanitize(str(arguments['glob']))})", _MUTED)
    elif name == "find":
        text.append("find", f"bold {_TEXT}")
        text.append(" " + _sanitize(str(arguments.get("pattern", ""))), _ACCENT)
        text.append(" in " + _display_path(arguments.get("path", ".")), _MUTED)
    elif name == "ls":
        text.append("ls", f"bold {_TEXT}")
        text.append(" " + _display_path(arguments.get("path", ".")), _ACCENT)
    else:
        text.append(name, f"bold {_TEXT}")
        if arguments:
            text.append(
                " " + _sanitize(json.dumps(arguments, ensure_ascii=False)), _MUTED
            )
    return text


def render_markdown(markdown: str, width: int) -> Content:
    """Render Markdown to a Rich-styled ``Content``.

    Textual can only select text from ``Text``/``Content`` visuals, so a plain
    ``Markdown`` renderable is not copyable. Rendering it to ``Content`` keeps
    the styling and makes the block selectable with correct offsets.
    """
    markdown = _sanitize(markdown)
    width = max(width, 1)
    console = Console(
        width=width,
        file=io.StringIO(),
        force_terminal=True,
        color_system="truecolor",
    )
    text = Text()
    for segment in console.render(RichMarkdown(markdown), console.options.update_width(width)):
        text.append(segment.text, segment.style)
    return Content.from_rich_text(text)


class UserMessageWidget(Static):
    """User text on a full-width background block with vertical padding."""

    def __init__(self, text: str) -> None:
        super().__init__(classes="user")
        self._text = _sanitize(text.strip())
        self._render_width = -1
        self._render_timer: Timer | None = None

    def on_mount(self) -> None:
        self._render_markdown(force=True)

    def on_resize(self) -> None:
        self._schedule_markdown_render()

    def _schedule_markdown_render(self) -> None:
        """Defer re-rendering until the resize settles.

        Rendering Markdown changes the widget height, which can toggle the
        scrollbar and resize the widget again. Feeding that resize straight back
        into another render can lock the UI in a layout/render loop.
        """
        if not self._text:
            return
        width = self.size.width or self.app.size.width - 2
        if width <= 0 or abs(width - self._render_width) <= 2:
            return
        if self._render_timer is not None:
            self._render_timer.stop()
        self._render_timer = self.set_timer(
            0.12, lambda: self._flush_markdown_render(width)
        )

    def _flush_markdown_render(self, width: int) -> None:
        self._render_timer = None
        if not self.is_mounted or width <= 0:
            return
        if abs(width - self._render_width) <= 2:
            return
        self._render_width = width
        self.update(render_markdown(self._text, width))

    def _render_markdown(self, *, force: bool = False) -> None:
        if not self._text:
            return
        width = self.size.width or self.app.size.width - 2
        if width <= 0:
            return
        # A scrollbar toggling changes the width by 1-2 columns; re-rendering
        # Markdown for that is expensive and can feed back into another resize
        # (the UI appears frozen). Only re-render on a meaningful width change.
        if not force and abs(width - self._render_width) <= 2:
            return
        self._render_width = width
        self.update(render_markdown(self._text, width))


class AssistantMessageWidget(Vertical):
    """Assistant text with an optional dim/italic thinking block and error line."""

    def __init__(self) -> None:
        super().__init__(classes="assistant")
        self._thinking = Static(Text(""), classes="thinking")
        self._body = Static(Text(""), classes="body")
        self._error = Static(Text(""), classes="error")
        self._thinking_text = ""
        self._text = ""
        self._final = False
        self._expanded = False
        self._render_width = -1
        self._render_timer: Timer | None = None
        for widget in (self._thinking, self._body, self._error):
            widget.display = False

    def compose(self) -> ComposeResult:
        yield self._thinking
        yield self._body
        yield self._error

    def set_content(
        self, thinking: str, text: str, *, error: str | None = None, final: bool = False
    ) -> None:
        thinking = _sanitize(thinking)
        text = _sanitize(text)
        if error:
            error = _sanitize(error)
        self._thinking_text = thinking.strip()
        self._render_thinking()

        self._text = text.strip()
        self._final = final
        if self._text:
            self._render_body(force=True)
            self._body.display = True
        else:
            self._body.display = False

        if error:
            self._error.update(Text(error, style=_ERROR))
            self._error.display = True
        else:
            self._error.display = False

    def set_expanded(self, expanded: bool) -> None:
        if expanded != self._expanded:
            self._expanded = expanded
            self._render_thinking()

    def _render_thinking(self) -> None:
        if not self._thinking_text:
            self._thinking.display = False
            return
        if self._expanded:
            self._thinking.update(
                Text(self._thinking_text, style=f"italic {_MUTED}")
            )
        else:
            # Reasoning models emit long thinking; fold it by default.
            label = _t("tui.thinking", chars=len(self._thinking_text))
            self._thinking.update(Text(label, style=_MUTED))
        self._thinking.display = True

    def on_resize(self) -> None:
        self._schedule_body_render()

    def _schedule_body_render(self) -> None:
        """Defer re-rendering until the resize settles (see UserMessageWidget)."""
        if not self._text:
            return
        width = self._body.size.width or self.size.width or self.app.size.width - 2
        if width <= 0 or abs(width - self._render_width) <= 2:
            return
        if self._render_timer is not None:
            self._render_timer.stop()
        self._render_timer = self.set_timer(
            0.12, lambda: self._flush_body_render(width)
        )

    def _flush_body_render(self, width: int) -> None:
        self._render_timer = None
        if not self.is_mounted or width <= 0:
            return
        if abs(width - self._render_width) <= 2:
            return
        self._render_body_at(width)

    def _render_body(self, *, force: bool = False) -> None:
        if not self._text:
            return
        width = self._body.size.width or self.size.width or self.app.size.width - 2
        if width <= 0:
            return
        # Ignore scrollbar-sized width jitter: re-rendering Markdown here can
        # feed back into layout and stall a long history (see UserMessageWidget).
        if not force and abs(width - self._render_width) <= 2:
            return
        self._render_body_at(width)

    def _render_body_at(self, width: int) -> None:
        self._render_width = width
        text = self._text
        if len(text) > _MAX_BODY_CHARS:
            text = text[:_MAX_BODY_CHARS] + "\n… (truncated for display)"
        if self._final:
            # Styled, selectable Markdown once the reply is complete.
            self._body.update(render_markdown(text, width))
        else:
            # Plain text while streaming keeps the UI responsive.
            self._body.update(Text(text, style=_TEXT))


class ToolWidget(Vertical):
    """A tool call, folded to its title line.

    Collapsed by default so the conversation stays readable; ``ctrl+o`` expands
    or collapses every tool call. A collapsed error still shows its first line.
    """

    def __init__(self, name: str, arguments: dict, *, expanded: bool = False) -> None:
        super().__init__(classes="tool")
        self._base_title = tool_title(name, arguments)
        self._title = Static(self._base_title, classes="tool-title")
        self._body = Static(Text(""), classes="tool-body")
        self._body.display = False
        self._output = ""
        self._is_error = False
        self._expanded = expanded
        self._finished = False

    def compose(self) -> ComposeResult:
        yield self._title
        yield self._body

    def on_mount(self) -> None:
        self._render_title()

    def set_result(self, output: str, is_error: bool) -> None:
        self._output = _sanitize(output.rstrip())
        self._is_error = is_error
        self._finished = True
        self.set_class(True, "error" if is_error else "success")
        self._render_title()
        self._render_body()

    def set_expanded(self, expanded: bool) -> None:
        if expanded != self._expanded:
            self._expanded = expanded
            self._render_title()
            self._render_body()

    def _render_title(self) -> None:
        text = Text()
        text.append("\u25be " if self._expanded else "\u25b8 ", style=_MUTED)
        text.append_text(self._base_title)
        if self._finished:
            lines = len(self._output.splitlines()) if self._output else 0
            if self._is_error:
                text.append("  [error]", style=_ERROR)
            if lines:
                hint = "(ctrl+o to collapse)" if self._expanded else f"({lines} lines, ctrl+o)"
                text.append(f"  {hint}", style=_MUTED)
            elif not self._is_error:
                text.append("  (no output)", style=_MUTED)
        self._title.update(text)

    def _render_body(self) -> None:
        if not self._output:
            self._body.display = False
            return
        if self._expanded:
            output = self._output
            if len(output) > _MAX_BODY_CHARS:
                output = output[:_MAX_BODY_CHARS] + "\n… (truncated for display)"
            self._body.update(Text(output, style=_MUTED))
            self._body.display = True
            return
        if self._is_error:
            # Keep failures visible even while folded.
            self._body.update(Text(self._output.splitlines()[0], style=_ERROR))
            self._body.display = True
            return
        self._body.display = False


class SystemNote(Static):
    def __init__(self, text: str, style: str = _DIM) -> None:
        super().__init__(Text(_sanitize(text), style=style), classes="system")


class PermissionScreen(ModalScreen[ApprovalOutcome]):
    """Modal that asks the user to approve a sensitive action."""

    BINDINGS = [Binding("escape", "deny", "Deny")]

    def __init__(self, description: str, reason: str) -> None:
        super().__init__()
        # A command may carry ANSI sequences; render them as plain text.
        self._description = _sanitize(description)
        self._reason = _sanitize(reason)
        self._answered = False

    def compose(self) -> ComposeResult:
        with Vertical(id="perm-box"):
            yield Label(_t("tui.perm_title"), id="perm-title")
            yield Static(f"{self._description}\n{self._reason}", id="perm-body")
            with Horizontal(id="perm-buttons"):
                yield Button(_t("tui.perm_allow"), id="allow", variant="success")
                yield Button(_t("tui.perm_always"), id="always", variant="primary")
                yield Button(_t("tui.perm_deny"), id="deny", variant="error")
            yield Static(_t("tui.perm_hint"), id="perm-hint")

    def on_mount(self) -> None:
        # Without an initial focus the modal looks frozen: keyboard events go
        # nowhere and only a mouse click can dismiss it.
        self.query_one("#allow", Button).focus()

    def _answer(self, outcome: ApprovalOutcome) -> None:
        # Guard against a second dismiss (a repeat click or Escape) popping the
        # screen twice, which raises ScreenStackError and can leave it stuck.
        if self._answered:
            return
        self._answered = True
        self.dismiss(outcome)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        choice = {
            "allow": ApprovalOutcome(allowed=True),
            "always": ApprovalOutcome(allowed=True, remember=True),
            "deny": ApprovalOutcome(allowed=False),
        }
        self._answer(choice.get(event.button.id or "deny", ApprovalOutcome(allowed=False)))

    def action_deny(self) -> None:
        self._answer(ApprovalOutcome(allowed=False))


class SessionScreen(ModalScreen[Optional[SessionInfo]]):
    """Modal listing saved sessions to resume."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, infos: list[SessionInfo]) -> None:
        super().__init__()
        self._infos = infos
        self._answered = False

    def compose(self) -> ComposeResult:
        options = [
            Option(
                f"{index}. {info.name or info.id} | {info.message_count} msgs | "
                f"{info.cwd or ''}",
                id=info.path.as_posix(),
            )
            for index, info in enumerate(self._infos, start=1)
        ]
        with Vertical(id="session-box"):
            yield Label(_t("tui.resume_title"), id="session-title")
            yield OptionList(*options, id="session-list")

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    def _answer(self, info: SessionInfo | None) -> None:
        if self._answered:
            return
        self._answered = True
        self.dismiss(info)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        for info in self._infos:
            if info.path.as_posix() == event.option.id:
                self._answer(info)
                return
        self._answer(None)

    def action_cancel(self) -> None:
        self._answer(None)


class SettingsScreen(ModalScreen[Optional[Dict[str, object]]]):
    """Modal editor for the settings that can be changed at runtime."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(
        self, settings: Settings, fields: tuple[SettingField, ...] = SETTING_FIELDS
    ) -> None:
        super().__init__()
        self._settings = settings
        self._fields = list(fields)
        self._draft: dict[str, object] = {
            field.name: getattr(settings, field.name) for field in self._fields
        }
        self._editing: SettingField | None = None
        self._answered = False

    def compose(self) -> ComposeResult:
        with Vertical(id="settings-box"):
            yield Label(_t("tui.settings_title"), id="settings-title")
            options = OptionList(id="settings-list")
            options.styles.max_height = 12
            yield options
            yield Input(id="settings-input")
            yield Static("", id="settings-hint")
            with Horizontal(id="settings-buttons"):
                yield Button(_t("tui.settings_save"), id="settings-save", variant="success")
                yield Button(_t("tui.settings_cancel"), id="settings-cancel")

    def on_mount(self) -> None:
        self._refresh()
        self._show_hint(self._fields[0])
        options = self.query_one(OptionList)
        options.highlighted = 0
        options.focus()

    def _refresh(self, highlight: int | None = None) -> None:
        options = self.query_one(OptionList)
        current = highlight if highlight is not None else options.highlighted
        options.clear_options()
        for field in self._fields:
            value = format_setting_value(field, self._draft[field.name])
            options.add_option(Option(f"{field.name} = {value}", id=field.name))
        if current is not None and self._fields:
            options.highlighted = max(0, min(current, len(self._fields) - 1))

    def _field(self, name: str | None) -> SettingField | None:
        return next((field for field in self._fields if field.name == name), None)

    def _show_hint(self, field: SettingField) -> None:
        parts = [
            _t(
                "tui.settings_hint",
                name=field.name,
                kind=field.kind,
                description=_t(f"settings.{field.name}"),
            )
        ]
        if field.choices:
            parts.append(_t("tui.settings_choices", choices=", ".join(field.choices)))
        parts.append(
            _t(
                "tui.settings_value",
                value=format_setting_value(field, self._draft[field.name]),
            )
        )
        self.query_one("#settings-hint", Static).update("\n".join(parts))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        field = self._field(event.option.id)
        if field is not None:
            self._show_hint(field)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        field = self._field(event.option.id)
        if field is None:
            return
        if field.kind == "bool":
            self._draft[field.name] = not bool(self._draft[field.name])
            self._refresh()
            self._show_hint(field)
            return
        editor = self.query_one(Input)
        editor.value = format_setting_value(field, self._draft[field.name])
        editor.display = True
        editor.focus()
        self._editing = field

    def on_input_submitted(self, event: Input.Submitted) -> None:
        field = self._editing
        if field is None:
            return
        try:
            value = parse_setting_value(field, event.value)
        except ValueError as error:
            self.query_one("#settings-hint", Static).update(Text(str(error), style=_ERROR))
            return
        self._draft[field.name] = value
        self._editing = None
        editor = self.query_one(Input)
        editor.display = False
        self._refresh()
        self._show_hint(field)
        self.query_one(OptionList).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "settings-save":
            changed = {
                name: value
                for name, value in self._draft.items()
                if value != getattr(self._settings, name)
            }
            self._answer(changed)
        else:
            self._answer(None)

    def _answer(self, values: dict[str, object] | None) -> None:
        if self._answered:
            return
        self._answered = True
        self.dismiss(values)

    def action_cancel(self) -> None:
        if self._editing is not None:
            self._editing = None
            self.query_one(Input).display = False
            self.query_one(OptionList).focus()
            return
        self._answer(None)


class TextualApprover:
    def __init__(self, app: TMPromptApp) -> None:
        self._app = app
        # Serialize approvals: parallel tool calls would otherwise push several
        # permission modals at once and leave them stuck.
        self._lock = asyncio.Lock()

    async def request(self, action, reason: str) -> ApprovalOutcome:
        async with self._lock:
            # A shell command run earlier may have reset mouse/paste modes.
            # Restore them before showing the modal so clicks work too.
            self._app._restore_terminal_modes()
            try:
                return await self._app.push_screen_wait(
                    PermissionScreen(action.describe(), reason)
                )
            finally:
                self._app._restore_terminal_modes()


class DeferredApprover:
    """Holds the real approver; lets the agent be built before the app exists."""

    def __init__(self) -> None:
        self._inner = None

    def set(self, approver) -> None:
        self._inner = approver

    async def request(self, action, reason: str) -> ApprovalOutcome:
        if self._inner is None:
            return ApprovalOutcome(allowed=False)
        return await self._inner.request(action, reason)


def _cursor_offset(area: TextArea) -> int:
    """The cursor's character offset in a TextArea's document."""
    row, column = area.cursor_location
    lines = area.document.lines
    return sum(len(line) + 1 for line in lines[:row]) + column


class PromptArea(TextArea):
    """Multi-line prompt editor.

    Pasting keeps every line (unlike Textual's single-line ``Input``). Enter
    submits; Shift+Enter or Ctrl+J insert a newline. While the completion list
    is open, Tab/Up/Down/Escape/Enter drive it as before.
    """

    class Submitted(Message):
        def __init__(self, value: str) -> None:
            self.value = value
            super().__init__()

    async def _on_key(self, event: events.Key) -> None:
        app = self.app
        if (
            event.key == "ctrl+c"
            and isinstance(app, TMPromptApp)
            and app.is_working
        ):
            event.stop()
            event.prevent_default()
            app.action_abort_run()
            return
        if isinstance(app, TMPromptApp):
            if event.key == "pageup":
                event.stop()
                event.prevent_default()
                app.scroll_page(-1)
                return
            if event.key == "pagedown":
                event.stop()
                event.prevent_default()
                app.scroll_page(1)
                return
            if event.key == "ctrl+l":
                event.stop()
                event.prevent_default()
                app.action_redraw()
                return
        if isinstance(app, TMPromptApp) and app.suggestions_active:
            if event.key == "tab":
                event.stop()
                event.prevent_default()
                app.accept_suggestion()
                return
            if event.key == "enter" and app.accepts_enter():
                event.stop()
                event.prevent_default()
                app.accept_suggestion()
                return
            if event.key == "down":
                event.stop()
                event.prevent_default()
                app.move_suggestion(1)
                return
            if event.key == "up":
                event.stop()
                event.prevent_default()
                app.move_suggestion(-1)
                return
            if event.key == "escape":
                event.stop()
                event.prevent_default()
                app.close_suggestions()
                return
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            self.post_message(self.Submitted(self.text))
            return
        if event.key in ("shift+enter", "ctrl+j"):
            event.stop()
            event.prevent_default()
            self.insert("\n")
            return
        await super()._on_key(event)


class TMPromptApp(App[None]):
    CSS = f"""
    .user {{ background: {_USER_BG}; color: {_TEXT}; width: 1fr; padding: 1 1; margin-bottom: 1; }}
    .assistant {{ width: 1fr; height: auto; padding: 0 1; margin-bottom: 1; }}
    .assistant .thinking {{ color: {_MUTED}; text-style: italic; width: 1fr; }}
    .assistant .body {{ color: {_TEXT}; width: 1fr; }}
    .assistant .error {{ color: {_ERROR}; width: 1fr; }}
    .tool {{ width: 1fr; height: auto; padding: 0 1; margin-bottom: 1; }}
    .tool .tool-title {{ width: 1fr; }}
    .tool .tool-body {{ width: 1fr; background: {_TOOL_BG}; padding: 0 1; }}
    .tool.success .tool-body {{ background: {_TOOL_OK_BG}; }}
    .tool.error .tool-body {{ background: {_TOOL_ERR_BG}; }}
    .system {{ color: {_DIM}; width: 1fr; margin-bottom: 1; }}
    #messages {{ height: 1fr; }}
    #editor-status {{ height: 1; }}
    #suggestions {{ display: none; height: auto; max-height: 8; border: round {_ACCENT}; }}
    #prompt {{ height: auto; max-height: 8; border: none; background: {_INPUT_BG}; padding: 0 1; }}
    #footer {{ height: 2; padding: 0 1; }}
    #perm-box {{ width: 60%; height: auto; padding: 1 2; background: $panel; border: round {_WARNING}; }}
    #perm-title {{ text-style: bold; padding-bottom: 1; }}
    #perm-body {{ padding-bottom: 1; }}
    #perm-buttons {{ height: auto; align-horizontal: right; }}
    #perm-hint {{ color: {_DIM}; padding-top: 1; }}
    #session-box {{ width: 70%; height: auto; max-height: 70%; padding: 1 2; background: $panel; border: round {_ACCENT}; }}
    #session-title {{ text-style: bold; padding-bottom: 1; }}
    #session-list {{ height: auto; max-height: 20; }}
    #settings-box {{ width: 76%; height: auto; max-height: 80%; padding: 1 2; background: $panel; border: round {_ACCENT}; }}
    #settings-title {{ text-style: bold; padding-bottom: 1; }}
    #settings-list {{ height: auto; max-height: 16; }}
    #settings-input {{ display: none; margin-top: 1; }}
    #settings-hint {{ color: {_DIM}; height: auto; padding: 1 0; }}
    #settings-buttons {{ height: auto; align-horizontal: right; }}
    """
    BINDINGS = [
        Binding("ctrl+shift+q", "quit", "Quit"),
        # Textual's default ctrl+q quit stays in the MRO; override it so the
        # visible shortcut is the only quit key.
        Binding("ctrl+q", "noop", show=False, priority=True),
        Binding("ctrl+o", "toggle_tools", "Expand details"),
        Binding("ctrl+y", "toggle_auto", "Auto-approve"),
        Binding("ctrl+p", "toggle_pause", "Pause"),
        Binding("ctrl+l", "redraw", "Redraw", show=False),
        Binding("ctrl+shift+d", "dump_tasks", "Dump tasks", show=False),
        Binding("pageup", "scroll_page_up", "Scroll up", show=False),
        Binding("pagedown", "scroll_page_down", "Scroll down", show=False),
        Binding("ctrl+shift+c", "copy_selection", "Copy selection", show=False),
        Binding("tab", "accept_suggestion", "Complete", show=False),
        Binding("down", "suggestion_down", "Next suggestion", show=False),
        Binding("up", "suggestion_up", "Previous suggestion", show=False),
        Binding("escape", "dismiss_suggestions", "Dismiss suggestions", show=False),
    ]

    # Bound the rendered history so the widget tree (and layout cost) stays flat
    # as a session grows long.
    MAX_HISTORY_WIDGETS = 200
    MAX_HISTORY_MESSAGES = 150
    #: Seconds without a model response before the status line warns about it.
    WAIT_WARN_SECONDS = 60

    def __init__(self, agent: Agent, model: Model, *, banner: str | None = None) -> None:
        super().__init__()
        self._agent = agent
        self._model = model
        self._banner = banner
        self.command_handler: Callable[[str], Awaitable[str | None]] | None = None
        self.resume_on_start = False
        self.recover_on_start = False
        self.session_approver: SessionApprover | None = None
        self._status = "idle"
        self._current: AssistantMessageWidget | None = None
        self._current_mounted = False
        self._last_stream_render = 0.0
        self._tools: dict[str, ToolWidget] = {}
        self._expanded = False
        self._spin_index = 0
        self._spinner_timer: Timer | None = None
        self._suggestions: list[Completion] = []
        self._suggestion_span: Span | None = None
        self._file_index: FileIndex | None = None
        self._heartbeat = time.monotonic()
        self._watchdog_stop = threading.Event()
        self._watchdog: threading.Thread | None = None
        self._recent_events: deque[tuple[float, str]] = deque(maxlen=60)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_progress = time.monotonic()
        self._last_task_dump = 0.0
        self._log_lock = threading.Lock()
        #: When the in-flight model request was sent (no response yet).
        self._request_started: float | None = None

    # -- small public API used by commands / tests ------------------------
    def write_line(self, text: str, style: str = _DIM) -> None:
        self.run_worker(self._mount(SystemNote(text, style)), exit_on_error=False)

    async def pick_session(self, infos: list[SessionInfo]) -> SessionInfo | None:
        return await self.push_screen_wait(SessionScreen(infos))

    async def edit_settings(self, settings: Settings) -> dict[str, object] | None:
        return await self.push_screen_wait(SettingsScreen(settings))

    # -- layout -----------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield VerticalScroll(id="messages")
        yield Static("", id="editor-status")
        yield OptionList(id="suggestions")
        yield PromptArea(placeholder=_t("tui.placeholder"), id="prompt")
        yield Static("", id="footer")

    def on_mount(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._agent.subscribe(self._on_agent_event)
        self.set_interval(0.5, self._beat)
        # Always-on: a wedged event loop cannot report itself, so a background
        # thread writes a stack dump the next time this happens.
        if os.environ.get("TM_TUI_WATCHDOG", "").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        ):
            self._start_watchdog()
        self._update_editor_status()
        self._update_footer()
        self.query_one("#prompt", TextArea).focus()
        self.run_worker(self._startup(), exclusive=True, exit_on_error=False)

    def on_unmount(self) -> None:
        self._watchdog_stop.set()

    def _beat(self) -> None:
        self._heartbeat = time.monotonic()

    def _note(self, text: str) -> None:
        self._last_progress = time.monotonic()
        self._recent_events.append((time.time(), text))

    def _start_watchdog(self) -> None:
        """Dump all thread stacks if the event loop stops responding.

        Textual renders on the app loop, so a wedged loop looks like a frozen
        TUI. The log identifies the blocking call instead of guessing.
        """

        def watch() -> None:
            reported = False
            while not self._watchdog_stop.wait(2.0):
                idle = time.monotonic() - self._heartbeat
                if idle >= 10.0 and not reported:
                    reported = True
                    self._dump_stacks(idle)
                elif idle < 2.0:
                    reported = False
                working_idle = time.monotonic() - self._last_progress
                if (
                    self._status != "idle"
                    and working_idle >= 60.0
                    and time.monotonic() - self._last_task_dump >= 300.0
                ):
                    self._last_task_dump = time.monotonic()
                    loop = self._loop
                    if loop is not None:
                        with contextlib.suppress(RuntimeError):
                            loop.call_soon_threadsafe(self._dump_tasks, working_idle)

        self._watchdog = threading.Thread(
            target=watch, name="tm-tui-watchdog", daemon=True
        )
        self._watchdog.start()

    def _dump_stacks(self, idle: float) -> None:
        with self._log_lock, contextlib.suppress(Exception):
            path = config_dir() / "tui-freeze.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(
                    f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"stalled {idle:.1f}s ===\n"
                )
                handle.write(f"status={self._status}\n")
                stream = sys.__stdout__
                handle.write(
                    f"stdout encoding={getattr(stream, 'encoding', None)!r} "
                    f"errors={getattr(stream, 'errors', None)!r}\n"
                )
                driver = getattr(self, "_driver", None)
                writer = getattr(driver, "_writer_thread", None)
                if writer is not None:
                    queue = getattr(writer, "_queue", None)
                    handle.write(
                        f"writer alive={writer.is_alive()} "
                        f"queue={queue.qsize() if queue is not None else '?'}\n"
                    )
                for timestamp, text in self._recent_events:
                    handle.write(
                        f"{time.strftime('%H:%M:%S', time.localtime(timestamp))} {text}\n"
                    )
                handle.write("\n--- thread stacks ---\n")
                for thread_id, frame in sys._current_frames().items():
                    handle.write(f"\n--- thread {thread_id} ---\n")
                    handle.write("".join(traceback.format_stack(frame)))

    def _dump_tasks(self, stalled: float) -> None:
        """Write suspended asyncio task stacks (for hangs that are not CPU-bound)."""
        with self._log_lock, contextlib.suppress(Exception):
            path = config_dir() / "tui-freeze.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            loop = self._loop
            if loop is None:
                return
            with path.open("a", encoding="utf-8") as handle:
                handle.write(
                    f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"agent stalled {stalled:.1f}s ===\n"
                )
                handle.write(f"status={self._status}\n")
                for timestamp, text in self._recent_events:
                    handle.write(
                        f"{time.strftime('%H:%M:%S', time.localtime(timestamp))} {text}\n"
                    )
                handle.write("\n--- asyncio tasks ---\n")
                for task in asyncio.all_tasks(loop):
                    if task.done():
                        continue
                    handle.write(f"\n--- task {task.get_name()} ---\n")
                    task.print_stack(file=handle)

    async def _startup(self) -> None:
        if self._banner:
            await self._mount(SystemNote(self._banner))
        if self.resume_on_start and self.command_handler is not None:
            await self.command_handler("resume")
        if self._agent.messages:
            await self._render_history()
        if self.recover_on_start and await self._agent.recover():
            self.write_line("recovered an interrupted operation", _DIM)

    @staticmethod
    def _user_text(message: UserMessage) -> str:
        if isinstance(message.content, str):
            return message.content
        return " ".join(b.text for b in message.content if isinstance(b, TextContent))

    async def _render_history(self) -> None:
        """Render the messages already loaded from a resumed session."""
        messages = self._agent.messages
        hidden = max(0, len(messages) - self.MAX_HISTORY_MESSAGES)
        if hidden:
            messages = messages[hidden:]
        widgets: list[Widget] = []
        if hidden:
            widgets.append(SystemNote(_t("tui.history_truncated", count=hidden)))
        tools: dict[str, ToolWidget] = {}
        for message in messages:
            if isinstance(message, UserMessage):
                widgets.append(UserMessageWidget(self._user_text(message)))
            elif isinstance(message, AssistantMessage):
                if message.text().strip() or message.thinking().strip() or message.stop_reason == "error":
                    widget = AssistantMessageWidget()
                    error = (
                        f"Error: {message.error_message or 'unknown error'}"
                        if message.stop_reason == "error"
                        else None
                    )
                    widget.set_content(
                        message.thinking(), message.text(), error=error, final=True
                    )
                    widgets.append(widget)
                for call in message.tool_calls:
                    tool_widget = ToolWidget(
                        call.name, call.arguments, expanded=self._expanded
                    )
                    tools[call.id] = tool_widget
                    widgets.append(tool_widget)
            elif isinstance(message, ToolResultMessage):
                existing = tools.get(message.tool_call_id)
                if existing is not None:
                    existing.set_result(message.text(), message.is_error)
                else:
                    widgets.append(SystemNote(f"[{message.tool_name}] {message.text()}"))
        if widgets:
            container = self.query_one("#messages", VerticalScroll)
            await container.mount(*widgets)
            await self._prune_history()
            container.scroll_end(animate=False)

    async def _reload_history(self) -> None:
        container = self.query_one("#messages", VerticalScroll)
        await container.remove_children()
        await self._render_history()

    async def _mount(self, widget: Widget) -> None:
        container = self.query_one("#messages", VerticalScroll)
        await container.mount(widget)
        await self._prune_history()
        container.scroll_end(animate=False)

    async def _prune_history(self) -> None:
        """Drop the oldest rendered widgets so the tree stays bounded and fast."""
        container = self.query_one("#messages", VerticalScroll)
        children = list(container.children)
        excess = len(children) - self.MAX_HISTORY_WIDGETS
        if excess <= 0:
            return
        for widget in children[:excess]:
            await widget.remove()

    def action_toggle_tools(self) -> None:
        self._expanded = not self._expanded
        for tool in self.query(ToolWidget):
            tool.set_expanded(self._expanded)
        for message in self.query(AssistantMessageWidget):
            message.set_expanded(self._expanded)

    def action_toggle_auto(self) -> None:
        approver = self.session_approver
        if approver is None:
            return
        approver.auto = not approver.auto
        self.notify(_t("tui.auto_on") if approver.auto else _t("tui.auto_off"))
        self._update_footer()

    def action_toggle_pause(self) -> None:
        if self._status == "idle":
            return
        if self._agent.pause.paused:
            self._agent.pause.resume()
            self._set_status("working")
            self.notify(_t("tui.resumed_notice"))
        else:
            self._agent.pause.pause()
            self._set_status("paused")
            self.notify(_t("tui.paused_notice"))

    def action_copy_selection(self) -> None:
        """Copy the mouse selection, or the last reply, to the system clipboard."""
        selection = self.screen.get_selected_text()
        if selection:
            self._copy(selection, _t("tui.selection"))
            return
        reply = self._last_reply()
        if reply:
            self._copy(reply, _t("tui.last_reply"))
            return
        self.notify(_t("tui.nothing_to_copy"))

    def _copy(self, text: str, label: str) -> None:
        if copy_to_clipboard(text):
            self.notify(_t("tui.copy_selection", label=label))
            return
        # Fall back to OSC 52 for terminals that support it. Textual cannot
        # tell whether the terminal honours the escape, so do not claim success.
        self.copy_to_clipboard(text)
        self.notify(_t("tui.copy_selection_osc52", label=label), severity="warning")

    def _last_reply(self) -> str:
        for message in reversed(self._agent.messages):
            if isinstance(message, AssistantMessage):
                text = message.text()
                if text:
                    return text
        return ""

    # -- autocomplete -----------------------------------------------------
    @property
    def suggestions_active(self) -> bool:
        return bool(self._suggestions)

    def accepts_enter(self) -> bool:
        """Enter completes only when the suggestion extends the typed token.

        Pressing Enter on an already-complete token (e.g. ``/new``) submits it
        instead of replacing it.
        """
        if not self._suggestions or self._suggestion_span is None:
            return False
        options = self.query_one("#suggestions", OptionList)
        index = options.highlighted if options.highlighted is not None else 0
        if not 0 <= index < len(self._suggestions):
            return False
        value = self._suggestions[index].value
        token = self._suggestion_span.token
        return value.startswith(token) and value != token

    def _file_index_for_cwd(self) -> FileIndex:
        if self._file_index is None:
            self._file_index = FileIndex(Path.cwd())
        return self._file_index

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self._refresh_suggestions()

    def _refresh_suggestions(self) -> None:
        inp = self.query_one("#prompt", TextArea)
        span = detect(inp.text, _cursor_offset(inp))
        if span is None:
            self.close_suggestions()
            return
        if span.kind == "command":
            completions = command_completions(span.token, command_specs())
        else:
            completions = [
                Completion(f"@{c.value}", c.label, c.description)
                for c in self._file_index_for_cwd().match(span.token[1:])
            ]
        self._suggestion_span = span
        self._show_suggestions(completions)

    def _show_suggestions(self, completions: list[Completion]) -> None:
        options = self.query_one("#suggestions", OptionList)
        options.clear_options()
        self._suggestions = completions
        if not completions:
            options.display = False
            return
        options.add_options(
            [
                Option(f"{c.label}  {c.description}".rstrip(), id=str(index))
                for index, c in enumerate(completions)
            ]
        )
        options.highlighted = 0
        options.display = True

    def close_suggestions(self) -> None:
        self._suggestions = []
        self._suggestion_span = None
        self.query_one("#suggestions", OptionList).display = False

    def move_suggestion(self, delta: int) -> None:
        if not self._suggestions:
            return
        options = self.query_one("#suggestions", OptionList)
        current = options.highlighted if options.highlighted is not None else 0
        options.highlighted = (current + delta) % len(self._suggestions)

    def accept_suggestion(self) -> None:
        if not self._suggestions or self._suggestion_span is None:
            return
        options = self.query_one("#suggestions", OptionList)
        index = options.highlighted if options.highlighted is not None else 0
        if not 0 <= index < len(self._suggestions):
            return
        inp = self.query_one("#prompt", TextArea)
        new_value = apply_completion(
            inp.text, self._suggestion_span, self._suggestions[index].value
        )
        inp.text = new_value
        inp.move_cursor(inp.document.end)
        self.close_suggestions()
        inp.focus()

    def action_accept_suggestion(self) -> None:
        self.accept_suggestion()

    def action_suggestion_down(self) -> None:
        self.move_suggestion(1)

    def action_suggestion_up(self) -> None:
        self.move_suggestion(-1)

    def action_dismiss_suggestions(self) -> None:
        if self.suggestions_active:
            self.close_suggestions()
            return
        self.action_abort_run()

    @property
    def is_working(self) -> bool:
        return self._status != "idle"

    def action_noop(self) -> None:
        """Swallow Textual's default ctrl+q quit; use Ctrl+Shift+Q."""
        return None

    def action_abort_run(self) -> None:
        """Stop the current turn (Esc, or Ctrl+C in the prompt)."""
        if not self.is_working:
            return
        self._agent.abort()
        self.notify(_t("tui.stopping"))

    # -- scrolling / terminal recovery ------------------------------------
    def scroll_page(self, direction: int) -> None:
        container = self.query_one("#messages", VerticalScroll)
        container.scroll_relative(
            y=direction * max(1, container.size.height - 2), animate=False
        )

    def action_scroll_page_up(self) -> None:
        self.scroll_page(-1)

    def action_scroll_page_down(self) -> None:
        self.scroll_page(1)

    def _restore_terminal_modes(self) -> None:
        """Re-apply mouse/paste modes after a turn.

        A command run during a turn can reset the terminal (or Windows console)
        mode, after which mouse-wheel scrolling stops working until TM restarts.
        Re-enable the modes after each turn; Ctrl+L forces it manually.
        """
        driver = getattr(self, "_driver", None)
        if driver is None:
            return
        for name in ("_enable_mouse_support", "_enable_bracketed_paste"):
            method = getattr(driver, name, None)
            if callable(method):
                with contextlib.suppress(Exception):
                    method()

    def action_dump_tasks(self) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._dump_tasks, 0.0)
            self.notify("task dump written to tui-freeze.log")

    def action_redraw(self) -> None:
        self._restore_terminal_modes()
        self.refresh()
        self.screen.refresh(layout=True)
        self.query_one("#prompt", TextArea).focus()

    def on_key(self, event: events.Key) -> None:
        """Recover input if a widget lost focus outside a modal screen."""
        if isinstance(self.screen, ModalScreen):
            return
        if self.screen.focused is not None:
            return
        if event.is_printable or event.key in ("enter", "space"):
            self.query_one("#prompt", TextArea).focus()

    # -- status / editor line --------------------------------------------
    def _set_status(self, status: str) -> None:
        self._status = status
        self._note(f"status -> {status}")
        self.sub_title = status
        if status in ("idle", "paused"):
            if self._spinner_timer is not None:
                self._spinner_timer.stop()
                self._spinner_timer = None
        elif self._spinner_timer is None:
            self._spinner_timer = self.set_interval(0.1, self._tick_spinner)
        self._update_editor_status()

    def _tick_spinner(self) -> None:
        self._spin_index = (self._spin_index + 1) % len(_SPINNER)
        self._update_editor_status()

    def _update_editor_status(self) -> None:
        width = max(self.size.width, 20)
        line = Text()
        if self._status == "idle":
            line.append("─" * width, style=_BORDER_MUTED)
        elif self._status == "paused":
            label = _t("tui.paused")
            line.append("── ", style=_BORDER_MUTED)
            line.append(label, style=_WARNING)
            line.append(" " + "─" * max(0, width - len(label) - 3), style=_BORDER_MUTED)
        else:
            label = f"{_SPINNER[self._spin_index]} {_t('tui.working')}"
            label_style = _TEXT
            if self._request_started is not None:
                waited = int(time.monotonic() - self._request_started)
                if waited >= self.WAIT_WARN_SECONDS:
                    # A silent provider must not look like a dead TUI.
                    label = f"{_SPINNER[self._spin_index]} {_t('tui.waiting_slow', secs=waited)}"
                    label_style = _WARNING
                else:
                    label = f"{label} · {_t('tui.waiting', secs=waited)}"
            hint = _t("tui.stop_hint")
            head = f"── {label} "
            tail = "─" * max(0, width - len(head) - len(hint))
            line.append(head, style=_BORDER_MUTED)
            line.append(label, style=label_style)
            line.append(tail, style=_BORDER_MUTED)
            line.append(hint, style=_DIM)
        self.query_one("#editor-status", Static).update(line)

    def _git_branch(self) -> str | None:
        head = Path.cwd() / ".git" / "HEAD"
        try:
            text = head.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if text.startswith("ref: refs/heads/"):
            return text[len("ref: refs/heads/") :]
        return None

    def _update_footer(self) -> None:
        model = self._agent.model
        cwd = str(Path.cwd())
        home = str(Path.home())
        if cwd.startswith(home):
            cwd = "~" + cwd[len(home) :]
        branch = self._git_branch()
        if branch:
            cwd = f"{cwd} ({branch})"

        total_in = total_out = cache_read = cache_write = 0
        if self._agent.session is not None:
            totals = self._agent.session.usage_totals()
            total_in = totals.input
            total_out = totals.output
            cache_read = totals.cache_read
            cache_write = totals.cache_write
        else:
            for message in self._agent.messages:
                if isinstance(message, AssistantMessage) and message.usage:
                    total_in += message.usage.input
                    total_out += message.usage.output
                    cache_read += message.usage.cache_read
                    cache_write += message.usage.cache_write
        used = self._agent.context_tokens()
        window = model.context_window or 0

        stats = f"↑{format_tokens(total_in)} ↓{format_tokens(total_out)}"
        if cache_read:
            stats += f" R{format_tokens(cache_read)}"
            prompt_tokens = total_in + cache_read + cache_write
            if prompt_tokens:
                stats += f" CH{cache_read * 100 // prompt_tokens}%"
        cost = model.cost(
            Usage(
                input=total_in,
                output=total_out,
                cache_read=cache_read,
                cache_write=cache_write,
                total=total_in + total_out + cache_read + cache_write,
            )
        )
        if cost:
            stats += f"  ${cost:.4f}"
        if window:
            stats += f"  {used * 100 // window}%/{format_tokens(window)} (auto)"

        right = f"({model.provider}) {model.id}"
        if model.reasoning:
            level = getattr(self._agent, "thinking", "auto")
            right += " • thinking" if level == "auto" else f" • thinking:{level}"
        if self.session_approver is not None and self.session_approver.auto:
            right += " • AUTO"
        width = max(self.size.width - 2, 20)
        pad = max(1, width - len(stats) - len(right))
        self.query_one("#footer", Static).update(
            Text(f"{cwd}\n{stats}{' ' * pad}{right}", style=_DIM)
        )

    # -- agent events -----------------------------------------------------
    async def _on_agent_event(self, event: AgentEvent) -> None:
        if not isinstance(event, MessageUpdateEvent):
            self._note(f"agent event {type(event).__name__}")
        if isinstance(event, AgentStartEvent):
            self._set_status("working")
            self._request_started = time.monotonic()
        elif isinstance(event, TurnStartEvent):
            # The provider request is sent right after the turn starts; until the
            # first delta arrives the UI shows how long it has been waiting.
            self._request_started = time.monotonic()
        elif isinstance(event, AgentEndEvent):
            self._request_started = None
            self._set_status("idle")
            self._restore_terminal_modes()
            self._update_footer()
            if event.stop_reason == "max_turns":
                await self._mount(
                    SystemNote(_t("tui.max_turns", n=self._agent.max_turns), _WARNING)
                )
            elif event.stop_reason == "aborted":
                await self._mount(SystemNote(_t("tui.stopped"), _WARNING))
            elif event.stop_reason == "empty":
                await self._mount(SystemNote(_t("tui.empty_reply"), _WARNING))
            elif event.stop_reason == "length":
                await self._mount(SystemNote(_t("tui.length_limit"), _WARNING))
            elif event.stop_reason == "loop":
                await self._mount(SystemNote(_t("tui.tool_loop"), _WARNING))
            elif event.stop_reason == "tool_parser":
                await self._mount(SystemNote(_t("tui.tool_markup"), _ERROR))
        elif isinstance(event, AgentNoticeEvent):
            style = _WARNING if event.level in ("warning", "error") else _DIM
            await self._mount(SystemNote(event.text, style))
        elif isinstance(event, MessageStartEvent) and isinstance(
            event.message, AssistantMessage
        ):
            self._request_started = None
            self._current = AssistantMessageWidget()
            self._current.set_expanded(self._expanded)
            self._current_mounted = False
            self._last_stream_render = 0.0
        elif isinstance(event, MessageDiscardEvent):
            if self._current is not None and self._current_mounted:
                await self._current.remove()
            self._current = None
            self._current_mounted = False
        elif isinstance(event, MessageUpdateEvent):
            if self._current is not None:
                thinking = event.message.thinking()
                text = event.message.text()
                if (thinking.strip() or text.strip()) and not self._current_mounted:
                    await self._mount(self._current)
                    self._current_mounted = True
                if self._current_mounted:
                    now = time.monotonic()
                    if now - self._last_stream_render >= 0.08:
                        self._last_stream_render = now
                        self._current.set_content(thinking, text)
                        self.query_one("#messages", VerticalScroll).scroll_end(animate=False)
        elif isinstance(event, MessageEndEvent) and isinstance(
            event.message, AssistantMessage
        ):
            message = event.message
            error = None
            self._request_started = None
            if message.stop_reason == "error":
                error = f"Error: {message.error_message or 'unknown error'}"
            thinking = message.thinking()
            text = message.text()
            self._note(
                "assistant end: "
                f"stop={message.stop_reason} text={len(text)} thinking={len(thinking)}"
            )
            # A provider may fail before emitting a start event, in which case no
            # widget was created yet (e.g. authentication errors).
            if self._current is None and (thinking.strip() or text.strip() or error):
                self._current = AssistantMessageWidget()
                self._current.set_expanded(self._expanded)
                self._current_mounted = False
            if self._current is not None:
                if thinking.strip() or text.strip() or error:
                    if not self._current_mounted:
                        await self._mount(self._current)
                        self._current_mounted = True
                    self._current.set_content(thinking, text, error=error, final=True)
                self._current = None
                self._current_mounted = False
            self._update_footer()
        elif isinstance(event, ToolExecutionStartEvent):
            self._request_started = None
            self._set_status("working")
            widget = ToolWidget(event.tool_name, event.arguments, expanded=self._expanded)
            self._tools[event.tool_call_id] = widget
            await self._mount(widget)
        elif isinstance(event, ToolExecutionEndEvent):
            finished = self._tools.get(event.tool_call_id)
            if finished is not None:
                del self._tools[event.tool_call_id]
                finished.set_result(event.output, event.is_error)
            self.query_one("#messages", VerticalScroll).scroll_end(animate=False)

    # -- input ------------------------------------------------------------
    def on_prompt_area_submitted(self, event: PromptArea.Submitted) -> None:
        text = event.value.strip()
        self.query_one("#prompt", TextArea).text = ""
        if not text:
            return
        self.close_suggestions()
        self._note(f"submit: {text[:80]!r}")
        if self.is_working:
            # Starting another exclusive worker here would cancel the running
            # agent mid-tool. Queue plain text as steering instead.
            if text.startswith("/") and "\n" not in text:
                self.notify(_t("tui.busy_command"))
                return
            self._agent.steer(text)
            self.run_worker(
                self._mount(UserMessageWidget(text)), exit_on_error=False
            )
            self.notify(_t("tui.queued"))
            return
        # Run in a worker so commands can push screens (e.g. the session picker).
        self.run_worker(self._handle_input(text), exclusive=True, exit_on_error=False)

    async def _handle_input(self, text: str) -> None:
        await self._mount(UserMessageWidget(text))
        if text.startswith("/") and "\n" not in text:
            if self.command_handler is None:
                return
            command = text[1:].split(None, 1)[0].lower()
            try:
                forwarded = await self.command_handler(text[1:])
            except ExitSignal:
                self.exit()
                return
            self.query_one("#prompt", TextArea).focus()
            self._update_footer()
            if command in ("resume", "new", "tree", "fork"):
                await self._reload_history()
            if forwarded is None:
                return
            text = forwarded
        await self._prompt(text)

    async def _prompt(self, text: str) -> None:
        # Show activity immediately: auto-compaction may run before the first token.
        self._set_status("working")
        try:
            await self._agent.prompt(text)
        except Exception as exc:  # noqa: BLE001 - surface failures in the UI
            await self._mount(SystemNote(f"error: {exc}", _ERROR))
        finally:
            self._set_status("idle")
            self._update_footer()
            self.query_one("#prompt", TextArea).focus()
            self._restore_terminal_modes()


__all__ = [
    "DeferredApprover",
    "PermissionScreen",
    "SessionScreen",
    "TMPromptApp",
    "TextualApprover",
]
