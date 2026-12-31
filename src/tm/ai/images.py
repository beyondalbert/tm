"""Image helpers shared by tools and providers."""

from __future__ import annotations

from tm.ai.types import Content, ImageContent, TextContent

NON_VISION_USER_PLACEHOLDER = "(image omitted: model does not support images)"
NON_VISION_TOOL_PLACEHOLDER = "(tool image omitted: model does not support images)"
TOOL_IMAGE_ATTACHED_NOTE = "(image attached after the tool results)"


def detect_image_mime(data: bytes) -> str | None:
    """Return the MIME type for common image signatures, or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    return None


def replace_images_with_placeholder(
    content: list[Content], placeholder: str
) -> list[Content]:
    """Replace image blocks with a text placeholder, coalescing runs."""
    result: list[Content] = []
    previous_was_placeholder = False
    for block in content:
        if isinstance(block, ImageContent):
            if not previous_was_placeholder:
                result.append(TextContent(text=placeholder))
            previous_was_placeholder = True
            continue
        result.append(block)
        previous_was_placeholder = isinstance(block, TextContent) and block.text == placeholder
    return result


__all__ = [
    "NON_VISION_TOOL_PLACEHOLDER",
    "NON_VISION_USER_PLACEHOLDER",
    "TOOL_IMAGE_ATTACHED_NOTE",
    "detect_image_mime",
    "replace_images_with_placeholder",
]
