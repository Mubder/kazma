"""Boundary-aware splitting for chat messages. Never discard a suffix."""

from __future__ import annotations


def boundary(window: str) -> int:
    """Prefer a paragraph, line or word. A single overlong word must span messages."""
    for separator in ("\n\n", "\n"):
        at = window.rfind(separator)
        if at >= len(window) // 2:
            return at + len(separator)
    for i in range(len(window) - 1, 0, -1):
        if window[i].isspace():
            return i + 1
    return len(window)


def markdown_parts(text: str, limit: int) -> list[str]:
    """Keep Discord and Slack fences balanced, including the extra delimiters in the limit."""
    if limit < 9:
        raise ValueError("A message must have room for a fenced character")
    chunks: list[str] = []
    start = 0
    prefix = ""
    while text and start < len(text):
        room = limit - len(prefix)
        if len(text) - start <= room:
            chunks.append(prefix + text[start:])
            break
        window = text[start:start + room]
        cut = boundary(window)
        if (prefix + window[:cut]).count("```") % 2 and cut + 4 > room:
            cut = boundary(window[:room - 4])
        part = prefix + window[:cut]
        open_fence = part.count("```") % 2
        chunks.append(part + ("\n```" if open_fence else ""))
        prefix = "```\n" if open_fence else ""
        start += cut
    return chunks
