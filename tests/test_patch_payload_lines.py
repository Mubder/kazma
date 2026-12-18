from __future__ import annotations

import pytest
from kazma_core.tools.file_apply_patch import apply_unified_diff


@pytest.mark.parametrize("old,new", [("old", "++counter"), ("--old", "new"), ("--a", "++b")])
def test_payload(old, new):
    patch = f"--- a/x\n+++ b/x\n@@ -1 +1 @@\n-{old}\n+{new}\n"
    assert apply_unified_diff(old + "\n", patch) == new + "\n"
