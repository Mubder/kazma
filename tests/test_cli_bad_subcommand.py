from __future__ import annotations

import pytest
from kazma_cli import main


@pytest.mark.parametrize("name", ["docs", "project", "completion"])
def test_invalid_subcommand(name):
    with pytest.raises(SystemExit) as exit_info:
        getattr(main, "_run_" + name)(["typo"])
    assert exit_info.value.code != 0
