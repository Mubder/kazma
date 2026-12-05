"""The refusal code of an answer, whatever the request was (2026-12-05).

The tenant middleware answers an API call's refusal with JSON (``code``) and
a page navigation's with a page (``refusal_page``), which carries the same
code as ``data-code``. Tests that drive pages and API calls alike read it
here.
"""

from __future__ import annotations

import json
import re
from typing import Any

_PAGE_CODE = re.compile(r'<main class="card" id="[^"]*" data-code="([^"]*)"')


def refused_code(answer: Any) -> str | None:
    """The JSON ``code`` of a refused API call, or the ``data-code`` of a
    refusal page; None for an answer that is neither."""
    if answer.status_code < 400:
        return None
    if answer.headers.get("content-type", "").startswith("text/html"):
        found = _PAGE_CODE.search(answer.text)
        return found.group(1) if found and found.group(1) else None
    try:
        body = json.loads(answer.text)
    except ValueError:
        return None
    return body.get("code") if isinstance(body, dict) else None
