from __future__ import annotations

from tm.ai.types import (
    AssistantMessage,
    Message,
    TextContent,
    ThinkingContent,
    ToolCall,
    ToolResultMessage,
    UserMessage,
)
from tm.core.messages import (
    is_looping_text,
    repair_tool_messages,
    similar_signatures,
    strip_loop_output,
    tool_call_signature,
)


def test_orphan_tool_result_is_dropped() -> None:
    messages: list[Message] = [
        ToolResultMessage(tool_call_id="ghost", tool_name="read", content=[TextContent(text="x")]),
        UserMessage(content="hi"),
    ]
    repaired = repair_tool_messages(messages)
    assert repaired == [messages[1]]


def test_tool_call_without_result_is_trimmed() -> None:
    assistant = AssistantMessage(
        content=[TextContent(text="calling")],
        tool_calls=[ToolCall(id="t1", name="read", arguments={})],
    )
    repaired = repair_tool_messages([assistant, UserMessage(content="next")])
    kept = repaired[0]
    assert isinstance(kept, AssistantMessage)
    assert kept.tool_calls == []
    assert kept.text() == "calling"


def test_empty_assistant_is_dropped() -> None:
    user = UserMessage(content="hi")
    empty = AssistantMessage(content=[], stop_reason="error")
    repaired = repair_tool_messages([user, empty])
    assert repaired == [user]


def test_assistant_trimmed_to_empty_is_dropped() -> None:
    # a tool-only assistant whose result was compacted away must not become an
    # assistant with neither content nor tool_calls
    user = UserMessage(content="q")
    assistant = AssistantMessage(
        content=[],
        tool_calls=[ToolCall(id="t1", name="read", arguments={})],
    )
    repaired = repair_tool_messages([user, assistant])
    assert repaired == [user]


def test_valid_sequence_is_unchanged() -> None:
    messages: list[Message] = [
        UserMessage(content="q"),
        AssistantMessage(
            content=[TextContent(text="call")],
            tool_calls=[ToolCall(id="t1", name="read", arguments={})],
        ),
        ToolResultMessage(tool_call_id="t1", tool_name="read", content=[TextContent(text="data")]),
    ]
    assert repair_tool_messages(messages) == messages


def test_looping_assistant_text_is_stripped_but_tool_calls_kept() -> None:
    assistant = AssistantMessage(
        content=[TextContent(text="Let me call it.\n\n<to\n</parameter>\nread.")],
        tool_calls=[ToolCall(id="t1", name="read", arguments={})],
    )
    result = ToolResultMessage(
        tool_call_id="t1", tool_name="read", content=[TextContent(text="data")]
    )
    repaired = repair_tool_messages([assistant, result])
    kept = repaired[0]
    assert isinstance(kept, AssistantMessage)
    assert kept.text() == ""
    assert [call.id for call in kept.tool_calls] == ["t1"]
    assert repaired[1] == result


def test_looping_assistant_without_tool_calls_is_dropped() -> None:
    user = UserMessage(content="q")
    looping = AssistantMessage(
        content=[TextContent(text="Running.\n" * 20)], stop_reason="stop"
    )
    assert is_looping_text(looping.text()) is True
    assert repair_tool_messages([user, looping]) == [user]


def test_partial_results_keep_only_answered_calls() -> None:
    assistant = AssistantMessage(
        content=[TextContent(text="calling")],
        tool_calls=[
            ToolCall(id="t1", name="read", arguments={}),
            ToolCall(id="t2", name="read", arguments={}),
        ],
    )
    repaired = repair_tool_messages(
        [
            assistant,
            ToolResultMessage(tool_call_id="t1", tool_name="read", content=[TextContent(text="a")]),
        ]
    )
    kept = repaired[0]
    assert isinstance(kept, AssistantMessage)
    assert [call.id for call in kept.tool_calls] == ["t1"]


def test_strip_loop_output_drops_looping_assistant_text() -> None:
    user = UserMessage(content="q")
    looping = AssistantMessage(
        content=[TextContent(text="Running.\n" * 20)], stop_reason="stop"
    )
    kept, dropped = strip_loop_output([user, looping])
    assert kept == [user]
    assert dropped == [looping]


def test_strip_loop_output_keeps_tool_calls_and_results() -> None:
    assistant = AssistantMessage(
        content=[TextContent(text="Let me call it.\n\n<to\n</parameter>\nread.")],
        tool_calls=[ToolCall(id="t1", name="read", arguments={})],
    )
    result = ToolResultMessage(
        tool_call_id="t1", tool_name="read", content=[TextContent(text="data")]
    )
    kept, dropped = strip_loop_output([assistant, result])
    assert dropped == []
    assert kept == [assistant, result]
    assert assistant.text() == ""
    assert [call.id for call in assistant.tool_calls] == ["t1"]


def test_strip_loop_output_collapses_identical_tool_groups() -> None:
    def group(index: int) -> list[Message]:
        return [
            AssistantMessage(
                tool_calls=[
                    ToolCall(id=f"t{index}", name="echo", arguments={"text": "same"})
                ],
            ),
            ToolResultMessage(
                tool_call_id=f"t{index}",
                tool_name="echo",
                content=[TextContent(text="same")],
            ),
        ]

    messages: list[Message] = [UserMessage(content="go"), *group(1), *group(2), *group(3)]
    kept, dropped = strip_loop_output(messages)
    kept_calls = [
        call.id
        for message in kept
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls
    ]
    assert kept_calls == ["t1"]
    assert len(dropped) == 4


def test_rephrased_planning_repetition_is_a_loop() -> None:
    text = "\n".join(
        f"Let me run step {index} of the plan carefully." for index in range(12)
    )
    assert is_looping_text(text) is True


def test_normal_long_prose_is_not_a_loop() -> None:
    text = "\n".join(
        f"The module {name} handles a different part of the pipeline."
        for name in ("auth", "store", "router", "tui", "cli", "tools")
    )
    assert is_looping_text(text) is False


def test_single_line_repeated_sentences_are_a_loop() -> None:
    text = "Let me check the file. " * 10
    assert is_looping_text(text) is True


def test_reasoning_with_urls_and_separated_planning_lines_is_not_a_loop() -> None:
    lines = [
        "The online deployment now returns https://xj.showtimetech.com/ws/v1.",
        "Let me verify the client build timestamp before drawing conclusions.",
        "The domain xj.showtimetech.com appears in the app bundle and config.",
        "Let me check the admin chunk that is loaded lazily by the router.",
        "The endpoint https://xj.showtimetech.com/api/open/config is reachable.",
        "Let me verify the websocket handshake through the reverse proxy.",
        "The client still points at xj.showtimetech.com after the upgrade.",
        "Let me check whether the old package is still served by the API.",
        "The response from https://xj.showtimetech.com/admin is a 200.",
        "Let me confirm the public model library chunk is present online.",
        "The config value is ws://xj.showtimetech.com/ws/v1, not wss.",
        "Let me check the stale localStorage key before changing the code.",
        "The certificate for xj.showtimetech.com is valid until next year.",
        "Let me test the OTA flow with a fresh device identifier.",
    ]
    text = "\n".join(lines)
    assert is_looping_text(text) is False


def test_repeated_url_fragments_are_not_sentences() -> None:
    text = "\n".join(
        f"https://xj.showtimetech.com/ws/v1?attempt={index}" for index in range(8)
    )
    assert is_looping_text(text) is False


def test_normal_answer_with_repeated_code_fences_is_not_a_loop() -> None:
    text = (
        "Here is the plan.\n\n"
        "```python\ndef a():\n    return 1\n```\n\n"
        "Some explanation.\n\n"
        "```python\ndef b():\n    return 2\n```\n\n"
        "More explanation.\n\n"
        "```python\ndef c():\n    return 3\n```\n"
    )
    assert is_looping_text(text) is False


def test_repeated_lines_separated_by_prose_are_not_a_loop() -> None:
    text = (
        "The first section explains the setup.\n\n"
        "This is a shared note.\n\n"
        "The second section explains the build.\n\n"
        "This is a shared note.\n\n"
        "The third section explains the tests.\n\n"
        "This is a shared note.\n"
    )
    assert is_looping_text(text) is False


def test_separated_planning_lines_with_different_steps_are_not_a_loop() -> None:
    text = "\n".join(
        f"Let me check the {name} module before editing."
        for name in ("auth", "store", "router", "tui", "cli", "tools", "config", "session")
    )
    assert is_looping_text(text) is False


def test_normal_use_of_loop_phrases_is_not_a_loop() -> None:
    text = "\n".join(
        [
            "客户端在用户点击按钮后发出请求。",
            "服务端收到请求后发出响应。",
            "网关会把请求转发出去并发出日志。",
            "重试逻辑在失败后再次发出请求。",
            "监控系统会发出告警通知。",
            "最后客户端发出关闭连接的通知。",
            "以上流程覆盖了完整的请求生命周期。",
        ]
    )
    assert is_looping_text(text) is False


def test_alternating_repeated_block_is_a_loop() -> None:
    text = "Let me check the file.\nI will run the command.\n" * 6
    assert is_looping_text(text) is True


def test_repeated_code_lines_inside_a_fence_are_a_loop() -> None:
    text = "```python\n" + "print('x')\n" * 20 + "```\n"
    assert is_looping_text(text) is True


def test_looping_thinking_is_stripped_but_tool_calls_kept() -> None:
    assistant = AssistantMessage(
        content=[ThinkingContent(thinking="Let me check the file. " * 40)],
        tool_calls=[ToolCall(id="t1", name="read", arguments={"path": "a"})],
    )
    result = ToolResultMessage(
        tool_call_id="t1", tool_name="read", content=[TextContent(text="data")]
    )
    repaired = repair_tool_messages([assistant, result])
    kept = repaired[0]
    assert isinstance(kept, AssistantMessage)
    assert kept.thinking() == ""
    assert [call.id for call in kept.tool_calls] == ["t1"]


def test_repair_collapses_groups_that_repeat_three_times() -> None:
    messages: list[Message] = [UserMessage(content="go")]
    for index in range(1, 4):
        messages.append(
            AssistantMessage(
                tool_calls=[
                    ToolCall(id=f"t{index}", name="read", arguments={"path": "a"})
                ]
            )
        )
        messages.append(
            ToolResultMessage(
                tool_call_id=f"t{index}",
                tool_name="read",
                content=[TextContent(text="same")],
            )
        )
    repaired = repair_tool_messages(messages)
    kept_calls = [
        call
        for message in repaired
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls
    ]
    assert [call.id for call in kept_calls] == ["t1"]


def test_repair_keeps_two_identical_groups() -> None:
    messages: list[Message] = [UserMessage(content="go")]
    for index in range(1, 3):
        messages.append(
            AssistantMessage(
                tool_calls=[
                    ToolCall(id=f"t{index}", name="read", arguments={"path": "a"})
                ]
            )
        )
        messages.append(
            ToolResultMessage(
                tool_call_id=f"t{index}",
                tool_name="read",
                content=[TextContent(text="same")],
            )
        )
    assert repair_tool_messages(messages) == messages


def test_tool_call_signature_ignores_volatile_numbers() -> None:
    first = ToolCall(
        id="t1",
        name="shell",
        arguments={"command": "logcat -d > _lp10.txt"},
    )
    second = ToolCall(
        id="t2",
        name="shell",
        arguments={"command": "logcat -d > _lp11.txt"},
    )
    assert tool_call_signature(first) == tool_call_signature(second)


def test_repair_collapses_near_identical_tool_groups() -> None:
    messages: list[Message] = [UserMessage(content="go")]
    for index in range(1, 4):
        messages.append(
            AssistantMessage(
                tool_calls=[
                    ToolCall(
                        id=f"t{index}",
                        name="shell",
                        arguments={"command": f"logcat > _lp{index}.txt"},
                    )
                ]
            )
        )
        messages.append(
            ToolResultMessage(
                tool_call_id=f"t{index}",
                tool_name="shell",
                content=[TextContent(text="hits 0")],
            )
        )
    repaired = repair_tool_messages(messages)
    kept_calls = [
        call
        for message in repaired
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls
    ]
    assert [call.id for call in kept_calls] == ["t1"]


def test_similar_signatures_compares_long_text_beyond_prefix() -> None:
    prefix = "x" * 4000
    assert similar_signatures(prefix + "A" * 1000, prefix + "B" * 1000) is False


def test_similar_signatures_handles_long_repetitive_text() -> None:
    assert similar_signatures("a" * 3999 + "b", "a" * 3999 + "c") is True


def test_similar_signatures_detects_change_in_long_middle() -> None:
    first = "x" * 2000 + "A" * 200 + "x" * 2000
    second = "x" * 2000 + "B" * 200 + "x" * 2000
    assert similar_signatures(first, second) is True


def test_repair_keeps_groups_with_different_long_outputs() -> None:
    messages: list[Message] = [UserMessage(content="go")]
    prefix = "x" * 4000
    for index, tail in enumerate(("A" * 1000, "B" * 1000, "C" * 1000), start=1):
        messages.append(
            AssistantMessage(
                tool_calls=[
                    ToolCall(id=f"t{index}", name="shell", arguments={"command": "cat log"})
                ]
            )
        )
        messages.append(
            ToolResultMessage(
                tool_call_id=f"t{index}",
                tool_name="shell",
                content=[TextContent(text=prefix + tail)],
            )
        )
    repaired = repair_tool_messages(messages)
    kept_calls = [
        call
        for message in repaired
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls
    ]
    assert [call.id for call in kept_calls] == ["t1", "t2", "t3"]


def test_repair_collapses_similar_groups_with_volatile_names_and_output() -> None:
    messages: list[Message] = [UserMessage(content="go")]
    for index, suffix in enumerate("ABC", start=1):
        messages.append(
            AssistantMessage(
                tool_calls=[
                    ToolCall(
                        id=f"t{index}",
                        name="shell",
                        arguments={
                            "command": (
                                "adb.exe -s emulator-5554 pull /sdcard/ui.xml "
                                f"_ui{suffix}c.xml"
                            )
                        },
                    )
                ]
            )
        )
        messages.append(
            ToolResultMessage(
                tool_call_id=f"t{index}",
                tool_name="shell",
                content=[
                    TextContent(
                        text=(
                            "/sdcard/ui.xml: 1 file pulled, 0 skipped. "
                            f"{index}.6 MB/s (7470 bytes in 0.00{index}s)"
                        )
                    )
                ],
            )
        )
    repaired = repair_tool_messages(messages)
    kept_calls = [
        call
        for message in repaired
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls
    ]
    assert [call.id for call in kept_calls] == ["t1"]
