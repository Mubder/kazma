from __future__ import annotations

import pytest
from kazma_core.tools.file_apply_patch import PatchError, apply_unified_diff


@pytest.mark.parametrize("nl", ["\n", "\r\n"])
def test_insert_positions(nl):
    patch = "@@ -0,0 +1 @@\n+first\n@@ -1,0 +3 @@\n+b\n@@ -2,0 +5 @@\n+last\n"
    assert apply_unified_diff("a" + nl + "c" + nl, patch) == nl.join(["first", "a", "b", "c", "last", ""])


@pytest.mark.parametrize("patch", ["@@ -8,0 +9 @@\n+x\n", "@@ -1,0 +2,2 @@\n+x\n", "@@ -1 +1 @@\n-wrong\n+x\n"])
def test_bad_coordinates_refused(patch):
    with pytest.raises(PatchError):
        apply_unified_diff("a\nc\n", patch)


def test_exact_location_and_missing_final_newline():
    patch = "@@ -2 +2 @@\n-a\n\\ No newline at end of file\n+b\n\\ No newline at end of file\n"
    assert apply_unified_diff("a\na", patch) == "a\nb"
