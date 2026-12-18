from __future__ import annotations

import pytest
from kazma_core.ide.service import IdeService
from kazma_core.ide.hunks import split_hunks, apply_reverse_hunk


@pytest.mark.parametrize("old,new", [("abc", "abc\n"), ("abc\n", "abc"), ("a\nb", "a\nc"), ("a\n", "")])
async def test_final_newline(old, new):
    svc = object.__new__(IdeService)
    result = await svc.diff("sample.txt", old, new)
    assert result["changed"] and result["diff"]
    hunk, = split_hunks(result["diff"])
    assert apply_reverse_hunk(new, hunk["header"], hunk["diff"].splitlines()[1:]) == old
    assert not (await svc.diff("sample.txt", new, new))["changed"]
