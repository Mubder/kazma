"""Judge KAZMA_VAULT_KEY against a vault file, reading only (Spaces S1-33).

    KAZMA_VAULT_KEY=... python scripts/vault_key_judge.py <path to vault.db>

Prints counts only, never a value: how many of the rows sealed with the
install's key the key opens, how many space keys it unwraps, whether the
vault's key check opens, and the verdict the vault would reach at open
(``kazma_core.security.vault.judge_key``). The file is copied in one step
into memory (``snapshot_into``, the source opened read-only) and judged
there: the file given is never written. Run it on a scratch copy of a live
vault before a deploy that brings the key check.

Exit 0 when the key is the vault's (or the vault holds nothing sealed yet),
1 when it is not or is undecided (it opens some of the vault's secrets but
not most), 2 when it cannot judge.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    path = Path(argv[0])
    raw = os.environ.get("KAZMA_VAULT_KEY", "").encode("utf-8")
    if not raw:
        print("KAZMA_VAULT_KEY is not set in the environment.")
        return 2
    if not path.is_file():
        print(f"There is no file at {path}.")
        return 2
    from kazma_cli.vault_key import judge_vault_file

    try:
        judged = judge_vault_file(path, raw)
    except (OSError, ValueError) as exc:
        print(f"Could not judge {path}: {type(exc).__name__}")
        return 2
    print(f"install-key rows: {judged.opened} of {judged.total} open")
    print(f"space keys:       {judged.space_opened} of {judged.space_total} unwrap")
    print(f"key check:        {judged.check}")
    print(f"verdict:          {judged.state}")
    return 1 if judged.state in ("wrong", "undecided") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
