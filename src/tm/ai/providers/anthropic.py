"""Anthropic Messages API provider.

Uses the official ``anthropic`` SDK, imported lazily so the rest of TM works
without the optional dependency installed.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from tm.ai.estimate import clamp_max_tokens
from tm.ai.event_stream import EventStream
from tm.ai.images import (
    NON_VISION_TOOL_PLACEHOLDER,
    NON_VISION_USER_PLACEHOLDER,
    TOOL_IMAGE_ATTACHED_NOTE,
    replace_images_with_placeholder,
)
from tm.ai.providers.base import Provider, StreamOptions
from tm.ai.types import (
    AssistantMessage,
    AssistantMessageEvent,
    Content,
    Context,
    DoneEvent,
    ErrorEvent,
    ImageContent,
    Message,
    Model,
    StartEvent,
    TextContent,
    TextDeltaEvent,
    ThinkingContent,
    ThinkingDeltaEvent,
    ToolCall,
    ToolCallDeltaEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
    ToolResultMessage,
    Usage,
    UserMessage,
)
from tm.utils.abort import AbortSignal

_STOP_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_use",
}

#: Token budgets for extended thinking. Anthropic requires at least 1024 and
#: max_tokens must be strictly larger, so the budget is capped per request.
_THINKING_BUDGETS = {"low": 1024, "medium": 4096, "high": 16384}

_TOOL_CHOICE = {
    "auto": {"type": "auto"},
    "required": {"type": "any"},
    "none": {"type": "none"},
}


def _parse_arguments(raw: str) -> dict:
    raw = raw.strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {"value": value}


def _image_block(block: ImageContent) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": block.mime_type,
            "data": block.data,
        },
    }


def _blocks_to_anthropic(content: str | list[Content], *, vision: bool = True) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if not vision:
        content = replace_images_with_placeholder(
            list(content), NON_VISION_USER_PLACEHOLDER
        )
    blocks: list[dict] = []
    for block in content:
        if isinstance(block, TextContent):
            blocks.append({"type": "text", "text": block.text})
        elif isinstance(block, ImageContent):
            blocks.append(_image_block(block))
    return blocks


def messages_to_anthropic(messages: list[Message], *, vision: bool = True) -> list[dict]:
    result: list[dict] = []
    pending_tool_results: list[dict] = []
    pending_images: list[dict] = []

    def flush_tool_results() -> None:
        if pending_tool_results:
            result.append({"role": "user", "content": list(pending_tool_results)})
            pending_tool_results.clear()
        if pending_images:
            result.append({"role": "user", "content": list(pending_images)})
            pending_images.clear()

    for message in messages:
        if isinstance(message, ToolResultMessage):
            text = message.text()
            images = [
                block for block in message.content if isinstance(block, ImageContent)
            ]
            if images and vision:
                text = (text + "\n" if text else "") + TOOL_IMAGE_ATTACHED_NOTE
                pending_images.append(
                    {
                        "type": "text",
                        "text": (
                            f"Images from tool call {message.tool_call_id} "
                            f"({message.tool_name}):"
                        ),
                    }
                )
                pending_images.extend(_image_block(block) for block in images)
            elif images:
                text = (text + "\n" if text else "") + NON_VISION_TOOL_PLACEHOLDER
            pending_tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": text,
                    "is_error": message.is_error,
                }
            )
            continue
        flush_tool_results()
        if isinstance(message, UserMessage):
            result.append(
                {
                    "role": "user",
                    "content": _blocks_to_anthropic(message.content, vision=vision),
                }
            )
        elif isinstance(message, AssistantMessage):
            blocks: list[dict] = []
            for block in message.content:
                if isinstance(block, TextContent):
                    blocks.append({"type": "text", "text": block.text})
            for call in message.tool_calls:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": call.id,
                        "name": call.name,
                        "input": call.arguments,
                    }
                )
            result.append({"role": "assistant", "content": blocks})
    flush_tool_results()
    return result


class AnthropicProvider(Provider):
    def __init__(
        self,
        id: str,
        name: str,
        models: list[Model],
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        connect_timeout: float = 10.0,
        client: Any = None,
    ) -> None:
        super().__init__(
            id,
            name,
            models,
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            connect_timeout=connect_timeout,
        )
        self._client = client

    def _client_timeout(self) -> Any:
        from anthropic import Timeout

        timeout = self.timeout_or_none()
        if timeout is None:
            return None
        connect = min(self.connect_timeout, timeout) or timeout
        return Timeout(connect=connect, read=timeout, write=timeout, pool=timeout)

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from anthropic import AsyncAnthropic
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise RuntimeError(
                    "The anthropic package is required: pip install the-machine[anthropic]"
                ) from exc

            kwargs: dict[str, Any] = {
                "api_key": self.api_key,
                "timeout": self._client_timeout(),
                # Retries live in the agent loop so they surface as notices.
                "max_retries": 0,
            }
            if self.base_url:
                kwargs["base_url"] = self.base_url
            self._client = AsyncAnthropic(**kwargs)
        return self._client

    def _build_params(
        self, model: Model, context: Context, options: StreamOptions
    ) -> dict[str, Any]:
        cache_control: dict[str, Any] | None = None
        if options.cache_retention is not None:
            cache_control = {"type": "ephemeral"}
            if options.cache_retention == "long":
                cache_control["ttl"] = "1h"

        max_tokens = clamp_max_tokens(model, context, options.max_tokens)
        params: dict[str, Any] = {
            "model": model.id,
            "max_tokens": max_tokens,
            "messages": messages_to_anthropic(context.messages, vision=model.vision),
            "stream": True,
        }
        budget = _THINKING_BUDGETS.get(options.thinking or "") if model.reasoning else None
        if budget is not None:
            budget = min(budget, max_tokens - 1)
            if budget >= 1024:
                params["thinking"] = {"type": "enabled", "budget_tokens": budget}
        if context.system_prompt:
            if cache_control is not None:
                params["system"] = [
                    {
                        "type": "text",
                        "text": context.system_prompt,
                        "cache_control": cache_control,
                    }
                ]
            else:
                params["system"] = context.system_prompt
        # Extended thinking only accepts the provider default temperature.
        if options.temperature is not None and "thinking" not in params:
            params["temperature"] = options.temperature
        if context.tools:
            tools: list[dict[str, Any]] = [
                {
                    "name": spec.name,
                    "description": spec.description,
                    "input_schema": spec.parameters,
                }
                for spec in context.tools
            ]
            if cache_control is not None:
                tools[-1] = {**tools[-1], "cache_control": cache_control}
            params["tools"] = tools
            if options.tool_choice is not None:
                params["tool_choice"] = _TOOL_CHOICE.get(
                    options.tool_choice, {"type": options.tool_choice}
                )
        return params

    def stream(
        self,
        model: Model,
        context: Context,
        options: StreamOptions | None = None,
    ) -> EventStream[AssistantMessageEvent, AssistantMessage]:
        opts = options or StreamOptions()
        stream: EventStream[AssistantMessageEvent, AssistantMessage] = EventStream()
        task = asyncio.get_running_loop().create_task(self._run(stream, model, context, opts))
        stream.attach_task(task)
        return stream

    async def _run(
        self,
        stream: EventStream[AssistantMessageEvent, AssistantMessage],
        model: Model,
        context: Context,
        options: StreamOptions,
    ) -> None:
        signal: AbortSignal | None = options.signal
        text_buf = ""
        thinking_buf = ""
        tool_calls: dict[int, ToolCall] = {}
        tool_args: dict[int, str] = {}
        usage = Usage()
        stop_reason = "stop"

        def snapshot() -> AssistantMessage:
            content: list[Content] = []
            if thinking_buf:
                content.append(ThinkingContent(thinking=thinking_buf))
            if text_buf:
                content.append(TextContent(text=text_buf))
            return AssistantMessage(
                model=model.id, content=content, tool_calls=list(tool_calls.values())
            )

        try:
            client = self._get_client()
            raw = await client.messages.create(**self._build_params(model, context, options))
            stream.push(StartEvent(partial=snapshot()))

            async for event in raw:
                if signal is not None and signal.aborted:
                    stop_reason = "aborted"
                    break
                event_type = getattr(event, "type", None)
                if event_type == "message_start":
                    message = getattr(event, "message", None)
                    input_usage = getattr(message, "usage", None)
                    if input_usage is not None:
                        usage.input = getattr(input_usage, "input_tokens", 0) or 0
                        usage.cache_read = (
                            getattr(input_usage, "cache_read_input_tokens", 0) or 0
                        )
                        usage.cache_write = (
                            getattr(input_usage, "cache_creation_input_tokens", 0) or 0
                        )
                elif event_type == "content_block_start":
                    block = getattr(event, "content_block", None)
                    if getattr(block, "type", None) == "tool_use":
                        index = getattr(event, "index", 0)
                        tool_calls[index] = ToolCall(
                            id=getattr(block, "id", "") or "", name=getattr(block, "name", "") or ""
                        )
                        tool_args[index] = ""
                        stream.push(ToolCallStartEvent(partial=snapshot(), content_index=index))
                elif event_type == "content_block_delta":
                    delta = getattr(event, "delta", None)
                    delta_type = getattr(delta, "type", None)
                    if delta_type == "text_delta":
                        text_buf += getattr(delta, "text", "") or ""
                        stream.push(
                            TextDeltaEvent(partial=snapshot(), delta=getattr(delta, "text", "") or "")
                        )
                    elif delta_type == "thinking_delta":
                        piece = getattr(delta, "thinking", "") or ""
                        thinking_buf += piece
                        stream.push(ThinkingDeltaEvent(partial=snapshot(), delta=piece))
                    elif delta_type == "input_json_delta":
                        index = getattr(event, "index", 0)
                        piece = getattr(delta, "partial_json", "") or ""
                        tool_args[index] = tool_args.get(index, "") + piece
                        stream.push(
                            ToolCallDeltaEvent(
                                partial=snapshot(), content_index=index, delta=piece
                            )
                        )
                elif event_type == "message_delta":
                    delta = getattr(event, "delta", None)
                    reason = getattr(delta, "stop_reason", None)
                    if reason:
                        stop_reason = _STOP_REASONS.get(reason, "stop")
                    out_usage = getattr(event, "usage", None)
                    if out_usage is not None:
                        usage.output = getattr(out_usage, "output_tokens", 0) or 0

            for index, call in tool_calls.items():
                call.arguments = _parse_arguments(tool_args.get(index, ""))
                stream.push(ToolCallEndEvent(partial=snapshot(), tool_call=call))

            usage.total = (
                usage.input + usage.cache_read + usage.cache_write + usage.output
            )
            final = snapshot()
            final.stop_reason = stop_reason  # type: ignore[assignment]
            final.usage = usage
            stream.push(DoneEvent(partial=final, message=final))
            stream.end(final)
        except Exception as exc:  # noqa: BLE001 - provider errors are encoded as events
            error_message = AssistantMessage(
                model=model.id, content=[], stop_reason="error", error_message=str(exc)
            )
            stream.push(ErrorEvent(error=str(exc), message=error_message, partial=error_message))
            stream.end(error_message)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


__all__ = ["AnthropicProvider", "messages_to_anthropic"]
