"""Keep the message history valid for tool-calling providers.

Providers require that every ``tool`` result follows the assistant message that
requested it (matching ``tool_call_id``), and that every requested tool call has
a result. Compaction, branching, or an interrupted turn can break this, so the
history is repaired before it is sent.
"""

from __future__ import annotations

import difflib
import json
import re
from collections import Counter

from tm.ai.types import AssistantMessage, Message, ToolCall, ToolResultMessage
from tm.core.tool_markup import has_raw_tool_markup

_LOOP_PHRASES = (
    "dispatching",
    "emitting now",
    "ok sending",
    "让我发出",
    "现在发出",
    "发出。",
)
#: Openers of a planning sentence. A looping model re-announces the same next
#: step with slight rewording ("Let me run.", "Let me do it."), so the lines are
#: not identical but the intent repeats.
_PLAN_PREFIXES = ("let me", "let's", "i'll", "让我", "我来", "我准备")
_PLANNING_LINES = 8
_NORMALIZED_LINE_REPEATS = 3
#: A single line can repeat the same sentence many times without newlines.
#: A dot only ends a sentence when followed by whitespace or the end of the
#: text, so URLs, domains, and version numbers are not split into fragments.
_SENTENCE_SPLIT_RE = re.compile(r"(?:[!?。！？\n]+|\.(?=\s|$))")
_SENTENCE_MIN_CHARS = 12
_SENTENCE_REPEATS = 4
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

#: Tokens that vary between otherwise identical calls: sequential counters,
#: timestamps, temporary-file suffixes, UUIDs, and long hexadecimal ids.
_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{16,}\b")
_DIGITS_RE = re.compile(r"\d+")

#: Long signatures that differ only slightly (for example a changing temporary
#: filename or a transfer-speed counter) are treated as the same repeat.
_SIMILARITY_THRESHOLD = 0.92
_SIMILARITY_MIN_CHARS = 24
#: Short signatures use SequenceMatcher. Longer ones use n-gram overlap so a
#: repetitive output cannot trigger quadratic diffing on the request path.
_SIMILARITY_SEQUENCE_MAX_CHARS = 256
_SIMILARITY_NGRAM = 4
#: Bound the text compared for very long signatures. Keep both ends so a
#: changed tail is not ignored the way a plain prefix cut would ignore it.
_SIMILARITY_MAX_CHARS = 8000


def _normalized_line(line: str) -> str:
    return re.sub(r"[\s!.,;:…]+", " ", line.strip().lower()).strip()


def _normalize_text(text: str) -> str:
    text = _UUID_RE.sub("#", text)
    text = _LONG_HEX_RE.sub("#", text)
    return _DIGITS_RE.sub("#", text)


def _normalize_argument_value(value: object) -> object:
    """Replace volatile numeric tokens inside string arguments.

    Models evading repeat detection often change only an output filename
    counter or a timestamp (``_lp10.txt`` -> ``_lp11.txt``). Normalizing digits
    in strings makes those calls share one signature while leaving numeric
    schema fields and non-string arguments untouched.
    """
    if isinstance(value, str):
        return _normalize_text(value)
    if isinstance(value, list):
        return [_normalize_argument_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_argument_value(item) for key, item in value.items()}
    return value


def tool_call_signature(call: ToolCall) -> str:
    """Stable signature for a call, insensitive to volatile numeric suffixes."""
    normalized = _normalize_argument_value(call.arguments)
    return call.name + "|" + json.dumps(normalized, sort_keys=True, ensure_ascii=False)


def tool_result_signature(result: ToolResultMessage) -> str:
    """Signature for a tool result, insensitive to volatile numbers."""
    return _normalize_text(result.text())


def _sample_signature(text: str) -> str:
    if len(text) <= _SIMILARITY_MAX_CHARS:
        return text
    half = _SIMILARITY_MAX_CHARS // 2
    return text[:half] + text[-half:]


def _ngram_overlap(first: str, second: str) -> float:
    n = _SIMILARITY_NGRAM
    first_total = len(first) - n + 1
    second_total = len(second) - n + 1
    if first_total <= 0 or second_total <= 0:
        return 0.0
    first_counts = Counter(first[i : i + n] for i in range(first_total))
    second_counts = Counter(second[i : i + n] for i in range(second_total))
    shared = sum((first_counts & second_counts).values())
    return 2 * shared / (first_total + second_total)


def similar_signatures(first: str, second: str) -> bool:
    """Whether two signatures describe nearly the same call or output.

    Volatile suffixes are not always numeric (``_uiLc.xml`` -> ``_uiKc.xml``),
    so long signatures that differ only slightly also count as the same.
    """
    if first == second:
        return True
    if not first or not second:
        return False
    longest = max(len(first), len(second))
    shortest = min(len(first), len(second))
    if shortest < _SIMILARITY_MIN_CHARS or shortest / longest < 0.8:
        return False
    if longest <= _SIMILARITY_SEQUENCE_MAX_CHARS:
        matcher = difflib.SequenceMatcher(None, first, second, autojunk=False)
        if matcher.quick_ratio() < _SIMILARITY_THRESHOLD:
            return False
        return matcher.ratio() >= _SIMILARITY_THRESHOLD
    return (
        _ngram_overlap(_sample_signature(first), _sample_signature(second))
        >= _SIMILARITY_THRESHOLD
    )


def _split_prose_and_code(text: str) -> tuple[list[str], list[str]]:
    """Split non-empty lines into prose and fenced-code lines.

    Fence markers are dropped. Code is checked separately with a much higher
    repetition threshold: normal answers often contain several code blocks or
    repeated statements, which are not a loop.
    """
    prose: list[str] = []
    code: list[str] = []
    in_code = False
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if not stripped:
            continue
        if in_code:
            code.append(stripped)
        else:
            prose.append(stripped)
    return prose, code


def _has_repeated_cycle(
    keys: list[str], *, min_repeats: int, max_period: int = 1
) -> bool:
    """Whether ``keys`` contains a consecutive repeated block.

    ``period`` 1 is the same line repeated; larger periods catch a short block
    (for example two alternating lines) repeated several times. Repetition must
    be consecutive, so the same sentence appearing in unrelated parts of a long
    answer is not treated as a loop.
    """
    for period in range(1, max_period + 1):
        needed = min_repeats * period
        if len(keys) < needed:
            continue
        for start in range(0, len(keys) - needed + 1):
            block = keys[start : start + period]
            if all(
                keys[start + offset] == block[offset % period]
                for offset in range(needed)
            ):
                return True
    return False


def is_looping_text(text: str) -> bool:
    """Whether assistant text is a degenerate repetition loop.

    Detects raw tool-call markup, a consecutive run of repeated lines or
    sentences, and a run of planning sentences that only rephrase the next
    step. Such text is persisted when a run is stopped, but sending it back
    makes the model continue the same loop on the next turn. Strip it from the
    request.

    Repetition must be local and dense. Counting identical lines or sentences
    across the whole reply falsely flags normal long answers with code blocks,
    tables, or reasoning that revisits a phrase.
    """
    if not text:
        return False
    if has_raw_tool_markup(text):
        return True
    prose_lines, code_lines = _split_prose_and_code(text)
    if prose_lines:
        exact_lines = [line for line in prose_lines if len(line) >= 8]
        if _has_repeated_cycle(exact_lines, min_repeats=5):
            return True
        normalized_lines = [
            key
            for line in prose_lines
            if len(line) >= 8
            for key in (_normalized_line(line),)
            if key
        ]
        if _has_repeated_cycle(
            normalized_lines, min_repeats=_NORMALIZED_LINE_REPEATS, max_period=3
        ):
            return True
    if code_lines:
        code_keys = [
            key
            for line in code_lines
            if len(line) >= 8
            for key in (_normalized_line(line),)
            if key
        ]
        if _has_repeated_cycle(code_keys, min_repeats=8):
            return True

    prose_text = "\n".join(prose_lines)
    sentences = [
        sentence.strip()
        for sentence in _SENTENCE_SPLIT_RE.split(prose_text)
        if len(sentence.strip()) >= _SENTENCE_MIN_CHARS
        and (" " in sentence.strip() or _CJK_RE.search(sentence))
    ]
    if sentences:
        normalized_sentences = [
            key
            for sentence in sentences
            for key in (_normalize_text(_normalized_line(sentence)),)
            if key
        ]
        if _has_repeated_cycle(
            normalized_sentences,
            min_repeats=_SENTENCE_REPEATS,
            max_period=3,
        ):
            return True

    # A long reasoning trace naturally contains many "Let me check ..." lines
    # separated by other prose. Only a consecutive run of planning lines that
    # also rephrase the same step is a loop.
    planning_run = 0
    planning_key: str | None = None
    for line in prose_lines:
        if line.lower().lstrip("-*0123456789. ").startswith(_PLAN_PREFIXES):
            key = _normalize_text(_normalized_line(line))
            if planning_key is not None and similar_signatures(planning_key, key):
                planning_run += 1
            else:
                planning_run = 1
            planning_key = key
            if planning_run >= _PLANNING_LINES:
                return True
        else:
            planning_run = 0
            planning_key = None

    lowered = prose_text.lower()
    phrase_run = 0
    for line in prose_lines:
        if any(marker in line.lower() for marker in _LOOP_PHRASES):
            phrase_run += 1
            if phrase_run >= 6:
                return True
        else:
            phrase_run = 0
    for marker in _LOOP_PHRASES:
        count = lowered.count(marker)
        if count >= 6 and count * len(marker) >= len(prose_text) * 0.4:
            return True
    return False


def _message_is_looping(message: AssistantMessage) -> bool:
    return is_looping_text(message.text()) or is_looping_text(message.thinking())


def repair_tool_messages(messages: list[Message]) -> list[Message]:
    """Drop orphan tool results and trim tool calls that have no result."""
    requested = {
        call.id
        for message in messages
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls
    }
    answered = {
        message.tool_call_id
        for message in messages
        if isinstance(message, ToolResultMessage)
    }
    keep = requested & answered

    repaired: list[Message] = []
    for message in messages:
        if isinstance(message, ToolResultMessage):
            if message.tool_call_id in requested:
                repaired.append(message)
            continue
        if isinstance(message, AssistantMessage):
            if _message_is_looping(message):
                # Keep the tool calls (and their results) but remove the
                # self-reinforcing loop text from the model's context.
                message = message.model_copy(update={"content": []})
            if message.tool_calls:
                remaining = [call for call in message.tool_calls if call.id in keep]
                if len(remaining) != len(message.tool_calls):
                    message = message.model_copy(update={"tool_calls": remaining})
            if not message.tool_calls and not message.text():
                # An assistant message must have content or tool_calls; a
                # trimmed tool call, or a persisted error/abort turn, can leave
                # it empty. Drop it.
                continue
        repaired.append(message)
    return _collapse_repeated_tool_groups(repaired)


#: How many recent tool groups fuzzy similarity is checked against. A loop
#: repeats consecutively, so a small window catches it without quadratic scans.
_FUZZY_WINDOW = 4


def _cluster_tool_groups(
    messages: list[Message],
) -> tuple[dict[str, int], Counter[int]]:
    """Map each answered tool call to a similarity cluster and count clusters."""
    results = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolResultMessage)
    }
    recent: list[tuple[str, str, str, int]] = []
    exact: dict[tuple[str, str], int] = {}
    clusters: dict[str, int] = {}
    counts: Counter[int] = Counter()
    next_cluster = 0

    for message in messages:
        if not isinstance(message, AssistantMessage):
            continue
        for call in message.tool_calls:
            result = results.get(call.id)
            if result is None:
                continue
            args_sig = tool_call_signature(call)
            result_sig = tool_result_signature(result)
            key = (args_sig, result_sig)
            cluster = exact.get(key)
            if cluster is None:
                tool_name = args_sig.split("|", 1)[0]
                for rep_tool, rep_args, rep_result, rep_cluster in reversed(
                    recent[-_FUZZY_WINDOW:]
                ):
                    if rep_tool != tool_name:
                        continue
                    if similar_signatures(
                        rep_args, args_sig
                    ) and similar_signatures(rep_result, result_sig):
                        cluster = rep_cluster
                        break
                if cluster is None:
                    cluster = next_cluster
                    next_cluster += 1
                exact[key] = cluster
            clusters[call.id] = cluster
            counts[cluster] += 1
            recent.append(
                (args_sig.split("|", 1)[0], args_sig, result_sig, cluster)
            )
    return clusters, counts


def _collapse_repeated_tool_groups(messages: list[Message]) -> list[Message]:
    """Collapse near-identical tool call/result groups that repeat at least 3 times.

    Two identical calls may be legitimate (a poll, a re-read); three or more
    with the same result cannot make progress. Keep the first group only.
    """
    results = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolResultMessage)
    }
    clusters, counts = _cluster_tool_groups(messages)
    seen: set[int] = set()
    dropped: set[int] = set()
    collapsed: list[Message] = []
    for message in messages:
        if isinstance(message, ToolResultMessage):
            if id(message) not in dropped:
                collapsed.append(message)
            continue
        if isinstance(message, AssistantMessage) and message.tool_calls:
            kept: list[ToolCall] = []
            for call in message.tool_calls:
                result = results.get(call.id)
                if result is not None:
                    cluster = clusters[call.id]
                    if cluster in seen and counts[cluster] >= 3:
                        dropped.add(id(result))
                        continue
                    seen.add(cluster)
                kept.append(call)
            if len(kept) != len(message.tool_calls):
                message = message.model_copy(update={"tool_calls": kept})
            if not kept and not message.text():
                continue
        collapsed.append(message)
    return collapsed


def strip_loop_output(
    messages: list[Message], *, collapse_tool_groups: bool = True
) -> tuple[list[Message], list[Message]]:
    """Remove loop-produced output when a run stops for a loop.

    Assistant text that reads as a degenerate repetition is cleared in place, so
    the messages already queued for persistence are corrected as well; an
    assistant message left with neither text nor tool calls is dropped.
    Near-identical tool call/result groups collapse to their first occurrence,
    because repeating a call with the same arguments and the same result cannot
    make progress.

    Returns ``(kept, dropped)``. ``dropped`` holds the message objects that must
    also be discarded from the pending persistence queue.
    """
    dropped_ids: set[int] = set()

    for message in messages:
        if isinstance(message, AssistantMessage) and _message_is_looping(message):
            message.content = []
            if not message.tool_calls:
                dropped_ids.add(id(message))

    results = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolResultMessage)
    }
    clusters: dict[str, int] = {}
    if collapse_tool_groups:
        active = [message for message in messages if id(message) not in dropped_ids]
        clusters, _ = _cluster_tool_groups(active)
    seen: set[int] = set()
    for message in messages:
        if (
            not collapse_tool_groups
            or not isinstance(message, AssistantMessage)
            or id(message) in dropped_ids
        ):
            continue
        kept_calls: list[ToolCall] = []
        for call in message.tool_calls:
            result = results.get(call.id)
            if result is None:
                kept_calls.append(call)
                continue
            cluster = clusters[call.id]
            if cluster in seen:
                dropped_ids.add(id(result))
                continue
            seen.add(cluster)
            kept_calls.append(call)
        if len(kept_calls) != len(message.tool_calls):
            message.tool_calls = kept_calls
        if not message.tool_calls and not message.content:
            dropped_ids.add(id(message))

    # Dropping a duplicate call orphans its result; dropping a loop message can
    # orphan results from calls it no longer carries.
    requested = {
        call.id
        for message in messages
        if id(message) not in dropped_ids and isinstance(message, AssistantMessage)
        for call in message.tool_calls
    }
    for message in messages:
        if isinstance(message, ToolResultMessage) and message.tool_call_id not in requested:
            dropped_ids.add(id(message))

    kept = [message for message in messages if id(message) not in dropped_ids]
    dropped = [message for message in messages if id(message) in dropped_ids]
    return kept, dropped


__all__ = [
    "is_looping_text",
    "repair_tool_messages",
    "similar_signatures",
    "strip_loop_output",
    "tool_call_signature",
    "tool_result_signature",
]
