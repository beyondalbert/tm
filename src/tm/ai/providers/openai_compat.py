"""OpenAI Chat Completions compatible provider.

Covers OpenAI, DeepSeek, Qwen (DashScope compatible mode), Moonshot/Kimi,
Zhipu GLM, Ollama, vLLM, LM Studio, and any other OpenAI-compatible endpoint.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from tm.ai.estimate import clamp_max_tokens
from tm.ai.event_stream import EventStream
from tm.ai.images import (
    NON_VISION_TOOL_PLACEHOLDER,
    NON_VISION_USER_PLACEHOLDER,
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

if TYPE_CHECKING:
    from openai import AsyncOpenAI, Timeout

#: Map a TM thinking level to the OpenAI ``reasoning_effort`` field. "none"
#: disables reasoning on current OpenAI models; other compatible servers may
#: ignore it or report an unsupported value.
_REASONING_EFFORT = {
    "off": "none",
    "low": "low",
    "medium": "medium",
    "high": "high",
}

_FINISH_REASONS = {
    "stop": "stop",
    "length": "length",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "stop",
}


def _parse_arguments(raw: str) -> dict:
    raw = raw.strip()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            try:
                value = json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                return {}
        else:
            return {}
    return value if isinstance(value, dict) else {"value": value}


def _content_to_openai(content: str | list, *, vision: bool = True) -> Any:
    if isinstance(content, str):
        return content
    if not vision:
        content = replace_images_with_placeholder(
            list(content), NON_VISION_USER_PLACEHOLDER
        )
    parts: list[dict] = []
    for block in content:
        if isinstance(block, TextContent):
            parts.append({"type": "text", "text": block.text})
        elif isinstance(block, ImageContent):
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{block.mime_type};base64,{block.data}"},
                }
            )
    return parts


def _image_part(block: ImageContent) -> dict:
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{block.mime_type};base64,{block.data}"},
    }


def message_to_openai(message: Message, *, vision: bool = True) -> dict:
    if isinstance(message, UserMessage):
        return {
            "role": "user",
            "content": _content_to_openai(message.content, vision=vision),
        }
    if isinstance(message, AssistantMessage):
        text = message.text()
        payload: dict[str, Any] = {"role": "assistant", "content": text or None}
        if message.tool_calls:
            payload["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                }
                for call in message.tool_calls
            ]
        return payload
    if isinstance(message, ToolResultMessage):
        text = message.text()
        images = [block for block in message.content if isinstance(block, ImageContent)]
        if images and not vision:
            text = (text + "\n" if text else "") + NON_VISION_TOOL_PLACEHOLDER
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "content": text,
        }
    raise TypeError(f"Unsupported message: {message!r}")


def messages_to_openai(messages: list[Message], *, vision: bool = True) -> list[dict]:
    result: list[dict] = []
    for message in messages:
        result.append(message_to_openai(message, vision=vision))
        if isinstance(message, ToolResultMessage) and vision:
            images = [
                block for block in message.content if isinstance(block, ImageContent)
            ]
            if images:
                parts: list[dict] = [
                    {
                        "type": "text",
                        "text": (
                            f"Images from tool call {message.tool_call_id} "
                            f"({message.tool_name}):"
                        ),
                    }
                ]
                parts.extend(_image_part(block) for block in images)
                result.append({"role": "user", "content": parts})
    return result


class OpenAICompatProvider(Provider):
    def __init__(
        self,
        id: str,
        name: str,
        models: list[Model],
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        include_usage: bool = True,
        timeout: float | None = None,
        connect_timeout: float = 10.0,
        client: AsyncOpenAI | None = None,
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
        self.include_usage = include_usage
        self._client = client

    def _client_timeout(self) -> Timeout | None:
        timeout = self.timeout_or_none()
        if timeout is None:
            return None
        from openai import Timeout

        connect = min(self.connect_timeout, timeout) or timeout
        return Timeout(connect=connect, read=timeout, write=timeout, pool=timeout)

    def _get_client(self) -> AsyncOpenAI:
        if self._client is None:
            from openai import AsyncOpenAI

            # Retries belong to the agent loop, where they are reported as
            # notices; SDK-level retries would only hide the delay.
            self._client = AsyncOpenAI(
                api_key=self.api_key or "not-needed",
                base_url=self.base_url,
                timeout=self._client_timeout(),
                max_retries=0,
            )
        return self._client

    def _build_params(
        self, model: Model, context: Context, options: StreamOptions
    ) -> dict[str, Any]:
        messages: list[dict] = []
        if context.system_prompt:
            messages.append({"role": "system", "content": context.system_prompt})
        messages.extend(messages_to_openai(context.messages, vision=model.vision))

        params: dict[str, Any] = {
            "model": model.id,
            "messages": messages,
            "stream": True,
        }
        if options.temperature is not None:
            params["temperature"] = options.temperature
        if model.reasoning:
            effort = _REASONING_EFFORT.get(options.thinking or "")
            if effort is not None:
                params["reasoning_effort"] = effort
        params["max_tokens"] = clamp_max_tokens(model, context, options.max_tokens)
        if context.tools:
            params["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": spec.parameters,
                    },
                }
                for spec in context.tools
            ]
            params["tool_choice"] = options.tool_choice or "auto"
        if self.include_usage:
            params["stream_options"] = {"include_usage": True}
        return params

    @staticmethod
    def _parse_usage(raw: Any) -> Usage:
        details = getattr(raw, "prompt_tokens_details", None)
        # OpenAI-compatible APIs report prompt_tokens as the full prompt (cached
        # and uncached). Normalize input to the uncached part so input,
        # cache_read and total do not double count the cached tokens.
        prompt = getattr(raw, "prompt_tokens", 0) or 0
        cache_read = getattr(details, "cached_tokens", 0) or 0
        if not cache_read:
            cache_read = getattr(raw, "cache_read_input_tokens", 0) or 0
        output = getattr(raw, "completion_tokens", 0) or 0
        input_tokens = max(prompt - cache_read, 0)
        total = getattr(raw, "total_tokens", 0) or (input_tokens + cache_read + output)
        return Usage(
            input=input_tokens,
            output=output,
            cache_read=cache_read,
            total=total,
        )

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

    async def _open_stream(self, params: dict[str, Any]) -> AsyncIterator[Any]:
        client = self._get_client()
        raw = await client.chat.completions.create(**params)
        return raw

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
        usage: Usage | None = None
        stop_reason: str = "stop"

        def snapshot() -> AssistantMessage:
            content: list[Content] = []
            if thinking_buf:
                content.append(ThinkingContent(thinking=thinking_buf))
            if text_buf:
                content.append(TextContent(text=text_buf))
            return AssistantMessage(
                model=model.id,
                content=content,
                tool_calls=list(tool_calls.values()),
            )

        try:
            raw = await self._open_stream(self._build_params(model, context, options))
            stream.push(StartEvent(partial=snapshot()))

            async for chunk in raw:
                if signal is not None and signal.aborted:
                    stop_reason = "aborted"
                    break
                chunk_usage = getattr(chunk, "usage", None)
                if chunk_usage is not None:
                    usage = self._parse_usage(chunk_usage)

                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                choice = choices[0]
                delta = getattr(choice, "delta", None)
                if delta is not None:
                    # OpenAI-compatible servers disagree on the reasoning field:
                    # DeepSeek uses reasoning_content, others use reasoning or
                    # reasoning_text. Read all of them so thinking is not lost.
                    reasoning = None
                    for field in ("reasoning_content", "reasoning", "reasoning_text"):
                        value = getattr(delta, field, None)
                        if isinstance(value, str) and value:
                            reasoning = value
                            break
                    if reasoning:
                        thinking_buf += reasoning
                        stream.push(ThinkingDeltaEvent(partial=snapshot(), delta=reasoning))

                    content = getattr(delta, "content", None)
                    if content:
                        text_buf += content
                        stream.push(TextDeltaEvent(partial=snapshot(), delta=content))

                    for tc in getattr(delta, "tool_calls", None) or []:
                        idx = tc.index if tc.index is not None else 0
                        entry = tool_calls.get(idx)
                        if entry is None:
                            entry = ToolCall(id=tc.id or "", name="")
                            tool_calls[idx] = entry
                            tool_args[idx] = ""
                            stream.push(ToolCallStartEvent(partial=snapshot(), content_index=idx))
                        if tc.id:
                            entry.id = tc.id
                        fn = getattr(tc, "function", None)
                        if fn is not None:
                            if fn.name:
                                entry.name = fn.name
                            if fn.arguments:
                                tool_args[idx] += fn.arguments
                                stream.push(
                                    ToolCallDeltaEvent(
                                        partial=snapshot(), content_index=idx, delta=fn.arguments
                                    )
                                )

                finish = getattr(choice, "finish_reason", None)
                if finish:
                    stop_reason = _FINISH_REASONS.get(finish, "stop")

            for idx, entry in tool_calls.items():
                entry.arguments = _parse_arguments(tool_args.get(idx, ""))
                stream.push(ToolCallEndEvent(partial=snapshot(), tool_call=entry))

            if stop_reason == "tool_use" and not tool_calls:
                stop_reason = "stop"

            final = snapshot()
            final.stop_reason = stop_reason  # type: ignore[assignment]
            final.usage = usage
            stream.push(DoneEvent(partial=final, message=final))
            stream.end(final)
        except Exception as exc:  # noqa: BLE001 - provider errors are encoded as events
            error_message = AssistantMessage(
                model=model.id,
                content=[],
                stop_reason="error",
                error_message=str(exc),
            )
            stream.push(ErrorEvent(error=str(exc), message=error_message, partial=error_message))
            stream.end(error_message)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


__all__ = ["OpenAICompatProvider", "message_to_openai", "messages_to_openai"]
