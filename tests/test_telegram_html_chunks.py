from __future__ import annotations

import pytest


@pytest.mark.parametrize("tag", ["b", "code"])
def test_telegram(tag):
    from kazma_gateway.adapters.telegram_send import chunk_message

    parts = chunk_message(f"<{tag}>" + ("مرحبا world " * 500) + f"</{tag}>", parse_mode="HTML")
    assert len(parts) > 1
    assert [(p.count(f"<{tag}>"), p.count(f"</{tag}>")) for p in parts] == [(1, 1)] * len(parts)


def test_nested_and_escaped():
    from xml.etree.ElementTree import fromstring

    from kazma_gateway.adapters.telegram_send import chunk_message

    text = "<blockquote expandable><b><code>" + ("ab&amp;😀" * 1500) + "</code></b></blockquote>"
    parts = chunk_message(text, parse_mode="HTML")
    assert len(parts) > 1
    plain = []
    for part in parts:
        assert len(part.encode("utf-16-le")) <= 8192
        tree = fromstring(part.replace(" expandable", ""))
        assert tree.find("b/code") is not None
        plain.extend(tree.itertext())
    assert "".join(plain) == "ab&😀" * 1500
