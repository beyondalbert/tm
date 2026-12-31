"""High-level agent with state, message queues, and event subscription."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional, Union

from pydantic import BaseModel, ValidationError

from tm.ai.providers.base import Provider, StreamOptions
from tm.ai.retry import RetryOptions
from tm.ai.types import (
    AssistantMessage,
    Context,
    Message,
    Model,
    TextContent,
    ToolCall,
    ToolResultMessage,
    UserMessage,
    now_ms,
)
from tm.core.compaction import (
    SUMMARY_PREFIX,
    estimate_context_tokens,
    is_context_overflow,
    is_recoverable_length,
    token_cut_index,
)
from tm.core.events import (
    AgentEndEvent,
    AgentEvent,
    AgentNoticeEvent,
    MessageEndEvent,
    ToolExecutionEndEvent,
    ToolExecutionStartEvent,
    ToolExecutionUpdateEvent,
    TurnStartEvent,
)
from tm.core.loop import LoopHooks, StreamFn, agent_loop
from tm.core.messages import repair_tool_messages
from tm.core.operation import Operation, OperationState, OperationStatus, PendingEffect
from tm.core.pruning import PrunePolicy, prune_tool_results
from tm.core.session import Session
from tm.core.store import Store
from tm.i18n import t as _t
from tm.safety.journal import Journal
from tm.telemetry import (
    SPAN_OPERATION,
    SPAN_TOOL,
    NoopTelemetry,
    Span,
    Telemetry,
    TelemetryContext,
)
from tm.tools.base import Tool, ToolContext, ToolResult, text_result
from tm.utils.abort import AbortSignal
from tm.utils.pause import PauseController

Listener = Callable[[AgentEvent], Awaitable[None]]


@dataclass
class BeforeToolCallResult:
    block: bool = False
    reason: str | None = None
    terminate: bool = False


BeforeToolCall = Callable[
    [ToolCall, "BaseModel"],
    Union[Awaitable[Optional[BeforeToolCallResult]], BeforeToolCallResult, None],
]
AfterToolCall = Callable[
    [ToolCall, "BaseModel", ToolResult],
    Union[Awaitable[ToolResult], ToolResult],
]


async def _maybe_await(value):
    if asyncio.iscoroutine(value):
        return await value
    return value


def _normalize(content: str | Message | list[Message]) -> list[Message]:
    if isinstance(content, str):
        return [UserMessage(content=content)]
    if isinstance(content, list):
        return list(content)
    return [content]


@dataclass
class _Entry:
    call: ToolCall
    tool: Tool | None
    args: BaseModel | None
    error: str | None


class Agent:
    def __init__(
        self,
        model: Model,
        *,
        provider: Provider | None = None,
        tools: list[Tool] | None = None,
        system_prompt: str | None = None,
        stream_fn: StreamFn | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        thinking: str = "auto",
        max_turns: int = 300,
        max_retries: int = 3,
        retry_options: RetryOptions | None = None,
        max_length_continues: int = 3,
        max_length_stalls: int = 2,
        max_repeated_tool_calls: int = 3,
        max_loop_nudges: int = 2,
        cwd: Path | None = None,
        session: Session | None = None,
        auto_compact: bool = False,
        compact_threshold: float = 0.8,
        compact_keep_recent: int = 6,
        compact_keep_tokens: int = 0,
        compact_max_tokens: int = 0,
        prune: PrunePolicy | None = None,
        telemetry: Telemetry | None = None,
        store: Store | None = None,
        cache_retention: str | None = None,
        journal: Journal | None = None,
        dry_run: bool = False,
    ) -> None:
        self.model = model
        self.provider = provider
        self.tools: list[Tool] = list(tools or [])
        self.system_prompt = system_prompt
        self.max_turns = max_turns
        self.max_retries = max_retries
        self.retry_options = retry_options
        self.max_length_continues = max_length_continues
        self.max_length_stalls = max_length_stalls
        self.max_repeated_tool_calls = max_repeated_tool_calls
        self.max_loop_nudges = max_loop_nudges
        self.cwd = cwd or Path.cwd()
        self.session = session
        self.auto_compact = auto_compact
        self.compact_threshold = compact_threshold
        self.compact_keep_recent = compact_keep_recent
        self.compact_keep_tokens = compact_keep_tokens
        self.compact_max_tokens = compact_max_tokens
        self.prune = prune or PrunePolicy()
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.thinking = thinking
        self.before_tool_call: BeforeToolCall | None = None
        self.after_tool_call: AfterToolCall | None = None
        self.before_compact: Callable[[list[Message]], object] | None = None
        self.after_compact: Callable[[str], object] | None = None
        self.telemetry: Telemetry = telemetry or NoopTelemetry()
        self.store = store
        self.cache_retention = cache_retention
        self.journal = journal
        self.dry_run = dry_run
        self.operation: Operation | None = None
        self._trace_id = ""
        self._operation_span_id: str | None = None
        #: Assistant messages in the last compacted history; used to avoid
        #: compacting twice without any new model output in between.
        self._compacted_assistants: int | None = None
        #: Why the last run ended: "stop", "max_turns", "error", or "aborted".
        self.last_stop_reason: str | None = None

        if stream_fn is None and provider is None:
            raise ValueError("Agent requires either a provider or a stream_fn")
        self._stream_fn: StreamFn = stream_fn or self._provider_stream

        self._messages: list[Message] = session.messages() if session is not None else []
        self._listeners: list[Listener] = []
        self._steering: list[Message] = []
        self._follow_up: list[Message] = []
        self._pending_messages: list[Message] = []
        self._signal: AbortSignal | None = None
        self.pause = PauseController()

    def _storage(self) -> Store | None:
        """The store for operation state: the session's storage when there is one."""
        if self.session is not None:
            return self.session.storage
        return self.store

    # -- state ------------------------------------------------------------
    @property
    def messages(self) -> list[Message]:
        return list(self._messages)

    def resume(self, session: Session) -> None:
        """Load a persisted session and continue from its active branch."""
        self.session = session
        self._messages = session.messages()

    def reset(self) -> None:
        """Clear the in-memory conversation, including queued messages."""
        self._messages = []
        self._steering = []
        self._follow_up = []

    def set_messages(self, messages: list[Message]) -> None:
        self._messages = list(messages)

    async def compact(
        self,
        instructions: str | None = None,
        keep_recent: int | None = None,
        signal: AbortSignal | None = None,
        keep_tokens: int | None = None,
    ) -> bool:
        """Summarize older messages. Persists a compaction entry when possible.

        By default the retained tail is bounded by ``compact_keep_tokens``; an
        explicit ``keep_recent`` switches to a message count, which overflow
        recovery uses to shrink the tail step by step.
        """
        from tm.core.compaction import summarize_messages

        message_tail = self.compact_keep_recent if keep_recent is None else keep_recent
        if keep_tokens is None:
            keep_tokens = 0 if keep_recent is not None else self.compact_keep_tokens
        if len(self._messages) <= message_tail and keep_tokens <= 0:
            return False
        if keep_tokens > 0:
            index = token_cut_index(self._messages, keep_tokens)
        else:
            index = max(0, len(self._messages) - message_tail)
        # Never start the retained tail with a tool result: include the assistant
        # that requested it, so the provider sees a valid tool call sequence.
        while 0 < index < len(self._messages) and isinstance(
            self._messages[index], ToolResultMessage
        ):
            index -= 1
        older = self._messages[:index]
        previous_summary: str | None = None
        if (
            older
            and isinstance(older[0], UserMessage)
            and isinstance(older[0].content, str)
            and older[0].content.startswith(SUMMARY_PREFIX)
        ):
            previous_summary = older[0].content[len(SUMMARY_PREFIX) :].strip() or None
            older = older[1:]
        recent = repair_tool_messages(self._messages[index:])
        if not older:
            return False
        if self.before_compact is not None:
            await _maybe_await(self.before_compact(older))
        summary = await summarize_messages(
            self._stream_fn, self.model, older, instructions, signal, previous_summary
        )
        if not summary:
            await self._notice(_t("notice.compact_failed"), "warning")
            return False
        if self.session is not None:
            # Durable: the summary and copied-forward tail survive a restart.
            self.session.append_compaction(summary, recent)
            self._messages = self.session.messages()
        else:
            # The boundary timestamp lets usage estimates tell the stale retained
            # tail (older) apart from messages produced after this compaction.
            self._messages = [
                UserMessage(
                    content=f"{SUMMARY_PREFIX}{summary}", timestamp=now_ms()
                ),
                *recent,
            ]
        if self.after_compact is not None:
            await _maybe_await(self.after_compact(summary))
        self._compacted_assistants = self._assistant_count(self._messages)
        return True

    def _trim_oldest(self) -> bool:
        """Last resort when summarization cannot shrink enough: drop older messages.

        Keeps at least the most recent message and a valid tool sequence, so the
        next request is far smaller instead of failing outright.
        """
        if len(self._messages) <= 1:
            return False
        keep = max(1, len(self._messages) // 2)
        tail = repair_tool_messages(self._messages[-keep:])
        if not tail:
            return False
        note = f"{SUMMARY_PREFIX}(older messages dropped to fit the context)"
        if self.session is not None:
            self.session.append_compaction(note, tail)
            self._messages = self.session.messages()
        else:
            self._messages = [UserMessage(content=note), *tail]
        return True

    def _latest_assistant(self) -> AssistantMessage | None:
        for message in reversed(self._messages):
            if isinstance(message, AssistantMessage):
                return message
        return None

    def _context_overflowed(self) -> bool:
        message = self._latest_assistant()
        if message is None:
            return False
        return is_context_overflow(message, self.model.context_window)

    def _recoverable_length(self) -> bool:
        message = self._latest_assistant()
        if message is None:
            return False
        desired = self.max_tokens or self.model.max_tokens
        return is_recoverable_length(message, desired)

    async def _maybe_auto_compact(self) -> bool:
        view = self._request_view(self._messages)
        if not self._can_compact(self._messages) or not self._over_budget(view):
            return False
        estimated = estimate_context_tokens(view, self.system_prompt)
        await self._notice(_t("notice.compacting", tokens=estimated), "info")
        if await self.compact(signal=self._signal):
            return True
        # Summarization failed: dropping the older half is better than retrying
        # the same oversized prompt and re-emitting the notice on every turn.
        return self._trim_oldest()

    @staticmethod
    def _assistant_count(messages: list[Message]) -> int:
        return sum(1 for message in messages if isinstance(message, AssistantMessage))

    def _can_compact(self, messages: list[Message]) -> bool:
        """False right after a compaction that had no new assistant output since."""
        if self._compacted_assistants is None:
            return True
        return self._assistant_count(messages) > self._compacted_assistants

    def _token_budget(self) -> int:
        """Tokens that trigger compaction: the window ratio with an optional ceiling."""
        limits: list[int] = []
        if self.model.context_window > 0 and self.compact_threshold > 0:
            limits.append(int(self.model.context_window * self.compact_threshold))
        if self.compact_max_tokens > 0:
            limits.append(self.compact_max_tokens)
        return min(limits) if limits else 0

    def context_tokens(self) -> int:
        """Estimated prompt tokens for the next request.

        Built from the pruned request view, so the displayed number matches what
        is actually sent instead of counting tool output that pruning removes.
        """
        return estimate_context_tokens(
            self._request_view(self._messages), self.system_prompt
        )

    def _request_view(self, messages: list[Message]) -> list[Message]:
        """Messages sent to the model; old tool output may be rewritten here only.

        New turns are repaired too: a reasoning-only turn cut off by the output
        limit has no text and no tool calls, and providers reject it as an
        invalid assistant message.
        """
        return prune_tool_results(repair_tool_messages(messages), self.prune)

    def _over_budget(self, view: list[Message]) -> bool:
        if not self.auto_compact or len(view) <= 1:
            return False
        budget = self._token_budget()
        if budget <= 0:
            return False
        return estimate_context_tokens(view, self.system_prompt) >= budget

    async def _recover_overflow(self, attempt: int, *, allow_trim: bool = True) -> bool:
        """Persist, compact a smaller tail, and report whether the run continues."""
        if len(self._messages) <= 1:
            return False
        self._flush_messages()
        keep = max(0, self.compact_keep_recent - attempt)
        await self._notice(
            _t("notice.overflow", n=attempt, keep=keep),
            "warning",
        )
        if await self.compact(keep_recent=keep, signal=self._signal):
            return True
        # Summarization failed or was not enough: drop the oldest half only for
        # a real overflow, never for a length stop.
        return allow_trim and self._trim_oldest()

    async def _prepare_request(
        self, history: list[Message]
    ) -> tuple[list[Message], list[Message]]:
        """Check the budget before every request, including mid-turn.

        pi does the same: a single long autonomous turn can otherwise grow far
        past the threshold and only recover after an overflow error.
        """
        view = self._request_view(history)
        if not self._can_compact(history) or not self._over_budget(view):
            return history, view
        # The loop's history includes messages emitted this turn that are not in
        # the session yet; persist them before the compaction entry cuts history.
        self._messages = list(history)
        self._flush_messages()
        estimated = estimate_context_tokens(view, self.system_prompt)
        await self._notice(_t("notice.compacting", tokens=estimated), "info")
        if not await self.compact(signal=self._signal):
            # Summarization failed; shrink the prompt instead of repeating the
            # same over-budget request turn after turn.
            self._trim_oldest()
        history = list(self._messages)
        view = self._request_view(history)
        return history, view

    @property
    def is_running(self) -> bool:
        return self._signal is not None and not self._signal.aborted and self._running

    _running: bool = False

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return unsubscribe

    async def _notice(self, text: str, level: str = "info") -> None:
        await self._emit(AgentNoticeEvent(text=text, level=level))

    async def _wait_if_paused(self) -> None:
        """Block while paused, but wake immediately if the run is aborted."""
        if not self.pause.paused:
            return
        pause_task = asyncio.create_task(self.pause.wait_if_paused())
        if self._signal is None:
            await pause_task
            return
        abort_task = asyncio.create_task(self._signal.wait())
        try:
            await asyncio.wait(
                {pause_task, abort_task}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for task in (pause_task, abort_task):
                task.cancel()

    async def _emit(self, event: AgentEvent) -> None:
        if self.operation is not None and isinstance(event, TurnStartEvent):
            self.operation.set_turn(event.turn)
        if isinstance(event, MessageEndEvent):
            self._persist_message(event.message)
        if isinstance(event, AgentEndEvent):
            self._flush_messages()
        for listener in list(self._listeners):
            try:
                await listener(event)
            except Exception:  # noqa: BLE001 - an observer must not abort the run
                continue

    def _persist_message(self, message: Message) -> None:
        self._pending_messages.append(message)

    def _discard_pending(self, messages: list[Message]) -> None:
        """Remove messages from the run before they are persisted.

        A loop stop rewrites the turn it produced; anything already flushed to
        the session (a compaction mid-turn) keeps its raw copy, but the common
        case, and the next request, use the cleaned history.
        """
        if not messages:
            return
        dropped = {id(message) for message in messages}
        self._pending_messages = [
            message for message in self._pending_messages if id(message) not in dropped
        ]

    def _flush_messages(self) -> None:
        """Commit the accumulated turn messages (and usage) atomically."""
        if self.session is None or not self._pending_messages:
            return
        self.session.append_messages(self._pending_messages)
        self._pending_messages = []

    # -- queueing ---------------------------------------------------------
    def steer(self, content: str | Message) -> None:
        self._steering.extend(_normalize(content))

    def follow_up(self, content: str | Message) -> None:
        self._follow_up.extend(_normalize(content))

    def _take_steering(self) -> list[Message]:
        queued, self._steering = self._steering, []
        return queued

    def _take_follow_up(self) -> list[Message]:
        queued, self._follow_up = self._follow_up, []
        return queued

    def abort(self) -> None:
        if self._signal is not None:
            self._signal.abort()
        # A stopped run must not stay paused (it would block the next one).
        self.pause.resume()

    # -- run --------------------------------------------------------------
    async def prompt(self, content: str | Message | list[Message]) -> list[Message]:
        new_messages = _normalize(content)
        self._signal = AbortSignal()
        if self.auto_compact:
            await self._maybe_auto_compact()
        self._messages.extend(new_messages)
        if self.session is not None:
            # Persist the user turn before the request so it is durable.
            self.session.append_messages(new_messages)
        return await self._run_loop(new_messages)

    async def _run_loop(self, new_messages: list[Message]) -> list[Message]:
        if self._signal is None:
            self._signal = AbortSignal()
        self._running = True
        self.last_stop_reason = None
        options = StreamOptions(
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            thinking=self.thinking,
            signal=self._signal,
            cache_retention=self.cache_retention,
        )
        hooks = LoopHooks(
            emit=self._emit,
            execute_tools=self._execute_tools,
            take_steering=self._take_steering,
            take_follow_up=self._take_follow_up,
            pause=self._wait_if_paused,
            notice=self._notice,
            prepare=self._prepare_request,
            discard=self._discard_pending,
            is_context_overflow=lambda message: is_context_overflow(
                message, self.model.context_window
            ),
        )
        context = TelemetryContext(trace_id=uuid.uuid4().hex)
        span_id = self.telemetry.start(
            Span(
                SPAN_OPERATION,
                {
                    "model": f"{self.model.provider}/{self.model.id}",
                    "new_entries": len(new_messages),
                },
            ),
            context,
        )
        self._trace_id = context.trace_id
        self._operation_span_id = span_id or None
        child_context = TelemetryContext(
            trace_id=context.trace_id, parent_id=self._operation_span_id
        )
        session_id = self.session.id if self.session is not None else None
        storage = self._storage()
        operation = (
            Operation.accept(
                uuid.uuid4().hex[:12], storage, kind="run", session_id=session_id
            )
            if storage is not None
            else None
        )
        self.operation = operation
        status = "ok"
        recovery_attempts = 0
        length_compactions = 0
        max_recoveries = self.compact_keep_recent + 8
        try:
            while True:
                result = await agent_loop(
                    messages=repair_tool_messages(self._messages),
                    system_prompt=self.system_prompt,
                    tools=[tool.spec() for tool in self.tools],
                    model=self.model,
                    stream_fn=self._stream_fn,
                    options=options,
                    hooks=hooks,
                    max_turns=self.max_turns,
                    max_retries=self.max_retries,
                    retry_options=self.retry_options,
                    max_length_continues=self.max_length_continues,
                    max_length_stalls=self.max_length_stalls,
                    max_repeated_tool_calls=self.max_repeated_tool_calls,
                    max_loop_nudges=self.max_loop_nudges,
                    telemetry=self.telemetry,
                    context=child_context,
                )
                self._messages = result.messages
                self.last_stop_reason = result.stop_reason
                overflowed = self._context_overflowed()
                recoverable = not overflowed and self._recoverable_length()
                if recoverable and length_compactions > 0:
                    recoverable = False
                if overflowed:
                    if (
                        recovery_attempts < max_recoveries
                        and await self._recover_overflow(recovery_attempts + 1)
                    ):
                        recovery_attempts += 1
                        continue
                    break
                if (
                    result.stop_reason == "length"
                    and recoverable
                    and recovery_attempts < max_recoveries
                    and await self._recover_overflow(
                        recovery_attempts + 1, allow_trim=False
                    )
                ):
                    # Last resort for a length stop that compaction can fix
                    # (for example when the prompt was clamped to fit).
                    recovery_attempts += 1
                    length_compactions += 1
                    continue
                break
        except asyncio.CancelledError:
            status = "aborted"
            raise
        except BaseException:
            status = "error"
            raise
        finally:
            self._running = False
            self._flush_messages()
            if status == "ok":
                status = self._final_run_status()
            self.telemetry.end(span_id, context, status=status)
            if operation is not None:
                operation.settle(
                    self._terminal_status(status), message_count=len(self._messages)
                )
        return new_messages

    # -- recovery ---------------------------------------------------------
    def pending_recovery(self) -> list[OperationState]:
        """Interrupted operations for this session that recovery would reconcile."""
        storage = self._storage()
        if storage is None:
            return []
        session_id = self.session.id if self.session is not None else None
        return Operation.unsettled(storage, session_id)

    async def recover(self) -> bool:
        """Reconcile interrupted operations and continue the run.

        A replay-safe effect is re-run from the persisted intent. A non-replay-safe
        effect is surfaced as an error result without re-running, because it may or
        may not have happened. Returns True if any interrupted operation was found.
        """
        storage = self._storage()
        if storage is None:
            return False
        states = self.pending_recovery()
        if not states:
            return False
        resume = False
        for state in states:
            operation = Operation(state.operation_id, storage)
            if state.status is OperationStatus.EFFECT_PENDING and state.pending is not None:
                recovered = await self._recover_effect(state)
                if recovered is not None:
                    message, effect_status = recovered
                    self._messages.append(message)
                    self._persist_message(message)
                    resume = True
                    operation.settle(effect_status, message_count=len(self._messages))
                    continue
                # No message produced: either the result was already recorded
                # (settle completed) or the effect cannot be reconciled.
                pending = state.pending
                already = any(
                    isinstance(message, ToolResultMessage)
                    and message.tool_call_id == pending.call_id
                    for message in self._messages
                )
                operation.settle(
                    OperationStatus.COMPLETED if already else OperationStatus.FAILED,
                    message_count=len(self._messages),
                )
            else:
                operation.settle(OperationStatus.ABORTED, message_count=len(self._messages))
        if resume:
            await self._run_loop([])
        return True

    async def _recover_effect(
        self, state: OperationState
    ) -> tuple[ToolResultMessage, OperationStatus] | None:
        pending = state.pending
        assert pending is not None
        for message in self._messages:
            if (
                isinstance(message, ToolResultMessage)
                and message.tool_call_id == pending.call_id
            ):
                return None  # already settled
        tool = next((tool for tool in self.tools if tool.name == pending.tool_name), None)
        status = OperationStatus.COMPLETED
        if tool is None:
            result = text_result(
                f"Recovered: tool '{pending.tool_name}' is no longer available.",
                is_error=True,
            )
            status = OperationStatus.FAILED
        elif tool.replay_safe:
            call = ToolCall(
                id=pending.call_id,
                name=pending.tool_name,
                arguments=pending.arguments,
            )
            try:
                args = tool.parameters_model.model_validate(pending.arguments)
            except ValidationError as exc:
                result = text_result(
                    f"Recovered re-run skipped: invalid arguments ({exc})", is_error=True
                )
                status = OperationStatus.FAILED
            else:
                blocked = None
                if self.before_tool_call is not None:
                    try:
                        blocked = await _maybe_await(self.before_tool_call(call, args))
                    except Exception as exc:  # noqa: BLE001
                        blocked = BeforeToolCallResult(block=True, reason=str(exc))
                if blocked is not None and blocked.block:
                    result = text_result(blocked.reason or "Blocked", is_error=True)
                    status = OperationStatus.FAILED
                else:
                    try:
                        result = await tool.execute(
                            pending.call_id,
                            args,
                            ToolContext(
                                cwd=self.cwd,
                                session=self.session.id if self.session is not None else None,
                                journal=self.journal,
                                dry_run=self.dry_run,
                            ),
                        )
                    except Exception as exc:  # noqa: BLE001 - failures become results
                        result = text_result(
                            f"Recovered re-run failed: {exc}", is_error=True
                        )
                        status = OperationStatus.FAILED
        else:
            result = text_result(
                f"Recovered after an interruption: '{pending.tool_name}' was in flight "
                "when the process stopped and is not replay-safe, so it was not re-run. "
                "Check its effects before continuing.",
                is_error=True,
            )
            status = OperationStatus.FAILED
        message = ToolResultMessage(
            tool_call_id=pending.call_id,
            tool_name=pending.tool_name,
            content=result.content or [TextContent(text="")],
            is_error=result.is_error,
        )
        return message, status

    def _final_run_status(self) -> str:
        if self._signal is not None and self._signal.aborted:
            return "aborted"
        for message in reversed(self._messages):
            if isinstance(message, AssistantMessage):
                if message.stop_reason == "error":
                    return "error"
                if message.stop_reason == "aborted":
                    return "aborted"
                return "ok"
        return "ok"

    def _terminal_status(self, status: str) -> OperationStatus:
        if status == "error":
            return OperationStatus.FAILED
        if status == "aborted":
            return OperationStatus.ABORTED
        return OperationStatus.COMPLETED

    def _provider_stream(self, model: Model, context: Context, options: StreamOptions):
        assert self.provider is not None
        return self.provider.stream(model, context, options)

    # -- tool execution ---------------------------------------------------
    async def _execute_tools(self, calls: list[ToolCall]) -> list[ToolResultMessage]:
        tools_by_name = {tool.name: tool for tool in self.tools}
        entries: list[_Entry] = []
        for call in calls:
            tool = tools_by_name.get(call.name)
            if tool is None:
                entries.append(_Entry(call, None, None, f"Unknown tool: {call.name}"))
                continue
            try:
                args = tool.parameters_model.model_validate(call.arguments)
            except ValidationError as exc:
                entries.append(_Entry(call, tool, None, f"Invalid arguments: {exc}"))
                continue
            entries.append(_Entry(call, tool, args, None))

        sequential = any(
            entry.tool is not None and entry.tool.execution_mode == "sequential"
            for entry in entries
        )
        if sequential:
            return [await self._exec_entry(entry) for entry in entries]
        return list(await asyncio.gather(*(self._exec_entry(e) for e in entries)))

    async def _exec_entry(self, entry: _Entry) -> ToolResultMessage:
        call = entry.call
        context = TelemetryContext(
            trace_id=self._trace_id or uuid.uuid4().hex,
            parent_id=self._operation_span_id,
        )
        span_id = self.telemetry.start(
            Span(SPAN_TOOL, {"tool": call.name}),
            context,
        )
        span_status = "ok"
        try:
            return await self._exec_entry_inner(entry)
        except BaseException:
            span_status = "error"
            raise
        finally:
            self.telemetry.end(span_id, context, status=span_status)

    async def _exec_entry_inner(self, entry: _Entry) -> ToolResultMessage:
        call = entry.call
        if entry.error is not None or entry.tool is None or entry.args is None:
            result = text_result(entry.error or "Tool unavailable", is_error=True)
            await self._emit(
                ToolExecutionEndEvent(
                    tool_call_id=call.id,
                    tool_name=call.name,
                    is_error=True,
                    output=result.text(),
                )
            )
            return self._result_message(call, result)

        if self.before_tool_call is not None:
            try:
                decision = await _maybe_await(self.before_tool_call(call, entry.args))
            except Exception as exc:  # noqa: BLE001 - a hook error must not hang the run
                result = text_result(f"Permission check failed: {exc}", is_error=True)
                return self._result_message(call, result)
            if decision is not None and decision.block:
                result = text_result(decision.reason or "Blocked", is_error=True)
                return self._result_message(call, result)

        async def on_update(text: str) -> None:
            await self._emit(
                ToolExecutionUpdateEvent(
                    tool_call_id=call.id, tool_name=call.name, text=text
                )
            )

        await self._emit(
            ToolExecutionStartEvent(
                tool_call_id=call.id, tool_name=call.name, arguments=call.arguments
            )
        )
        tool_context = ToolContext(
            cwd=self.cwd,
            signal=self._signal,
            on_update=on_update,
            session=self.session.id if self.session is not None else None,
            journal=self.journal,
            dry_run=self.dry_run,
        )
        operation = self.operation
        if operation is not None:
            # Intent before the uncertain effect: if the process dies here, the
            # durable state says a tool may or may not have run.
            operation.begin_effect(
                PendingEffect(
                    tool_name=call.name,
                    call_id=call.id,
                    arguments=call.arguments,
                    replay_safe=entry.tool.replay_safe,
                ),
                turn=operation.state.turn,
            )
        try:
            result = await entry.tool.execute(call.id, entry.args, tool_context)
        except Exception as exc:  # noqa: BLE001 - tool failures become error results
            result = text_result(f"{type(exc).__name__}: {exc}", is_error=True)
        finally:
            if operation is not None:
                operation.settle_effect(message_count=len(self._messages))

        if self.after_tool_call is not None:
            result = await _maybe_await(self.after_tool_call(call, entry.args, result))

        await self._emit(
            ToolExecutionEndEvent(
                tool_call_id=call.id,
                tool_name=call.name,
                is_error=result.is_error,
                output=result.text(),
            )
        )
        return self._result_message(call, result)

    @staticmethod
    def _result_message(call: ToolCall, result: ToolResult) -> ToolResultMessage:
        return ToolResultMessage(
            tool_call_id=call.id,
            tool_name=call.name,
            content=result.content or [TextContent(text="")],
            is_error=result.is_error,
        )


__all__ = ["AfterToolCall", "Agent", "BeforeToolCall", "BeforeToolCallResult"]
