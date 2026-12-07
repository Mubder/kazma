"""A line on a delete card when the person just asked to re-add posts.

On 2026-12-07 "Remove everything and re-add them again" was read as delete
the published posts. The card adds one line when the recent messages ask to
re-add, repost or schedule, and the call deletes a published post. A false
alarm only adds the line. English and Arabic, from the note catalog.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = ["readd_delete_note"]

# English words as whole words. Arabic as a substring: the forms are short
# and take prefixes.
_ASK = re.compile(
    r"\b(?:re-?add|repost|schedule)\b|أعد الإضافة|إعادة الإضافة|اعد الاضافة|جدول|إعادة النشر",
    re.IGNORECASE,
)


def _user_lines(messages: Any, *, limit: int = 6) -> str:
    lines: list[str] = []
    if not isinstance(messages, list):
        return ""
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            lines.append(content)
        elif isinstance(content, list):
            lines.append(" ".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ))
        if len(lines) >= limit:
            break
    return "\n".join(reversed(lines))


def _deletes_published(tools: Any) -> bool:
    if not isinstance(tools, list):
        return False
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or tool.get("tool") or "")
        if name == "x_delete_post":
            return True
        if name != "x_api_act":
            continue
        operation = str((tool.get("arguments") or tool.get("args") or {}).get("operation") or "")
        if operation == "deletePosts" or (
            "DELETE" in operation.upper() and "/tweets/" in operation and "/retweets/" not in operation
        ):
            return True
    return False


def readd_delete_note(messages: Any, tools: Any) -> dict[str, str] | None:
    """The card note, or None when the recent messages do not ask to re-add
    or the call does not delete a published post."""
    if not _deletes_published(tools):
        return None
    if not _ASK.search(_user_lines(messages)):
        return None
    return {"code": "readd_deletes"}
