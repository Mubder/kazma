"""``kazma vault check-key`` -- whether KAZMA_VAULT_KEY is this vault's key (Spaces S1-33).

``kazma vault check-key``
    What the key opens: how many of the secrets sealed with the install's
    key it opens, how many space keys it unwraps, and whether the vault's
    key check opens. Counts only, never a value. Reads only: the vault is
    copied in one step into memory (``snapshot_into``, the file opened
    read-only) and judged there. Exit 0 when the key is the vault's (or the
    vault holds nothing sealed yet), 1 when it is not.
``kazma vault check-key --reseal [--force]``
    Seals the key check again with this key, after showing the counts and
    asking (``--yes`` does not ask): the operator's answer when the check is
    stale -- the key opens most of the vault's secrets but not its check --
    or the key is undecided (it opens some but not most). Without a clear
    majority it is refused unless ``--force`` says the operator is sure;
    never for a key that opens nothing. A Kazma that is running keeps
    refusing until it is reloaded.

Kazma refuses every vault write while the key check does not open
(``kazma_core.security.vault.VaultKeyMismatch``) and raises the alert
``security.vault_key_wrong``; this is where the operator looks next.
"""

from __future__ import annotations

import argparse
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["judge_vault_file", "run"]

#: Every line this command prints, in English and Arabic.
_WORDS: dict[str, tuple[str, str]] = {
    "no_key": ("KAZMA_VAULT_KEY is not set: there is no vault key to check.",
               "لم يُضبط KAZMA_VAULT_KEY: لا مفتاح خزنة لفحصه."),
    "no_file": ("There is no vault file at {path}.",
                "لا ملف خزنة في {path}."),
    "opens": ("This KAZMA_VAULT_KEY opens {opened} of {total} secrets sealed with the install's key.",
              "يفتح مفتاح KAZMA_VAULT_KEY هذا {opened} من {total} من الأسرار المختومة بمفتاح التثبيت."),
    "spaces": ("It unwraps {opened} of {total} space keys.",
               "ويفكّ {opened} من {total} من مفاتيح المساحات."),
    "check_opens": ("The vault's key check opens with it.",
                    "فحص مفتاح الخزنة يُفتح به."),
    "check_does_not_open": ("The vault's key check does not open with it.",
                            "فحص مفتاح الخزنة لا يُفتح به."),
    "check_absent": ("The vault has no key check yet.",
                     "لا فحص لمفتاح الخزنة بعد."),
    "proven": ("This is the vault's key.",
               "هذا مفتاح الخزنة."),
    "unknown": ("The vault holds nothing sealed yet: its first write seals the check with this key.",
                "لا تحوي الخزنة شيئاً مختوماً بعد: أول كتابة فيها تختم الفحص بهذا المفتاح."),
    "wrong": ("This is not the key the vault was written with: Kazma refuses every vault write with it. "
              "Set the right key in the .env and reload.",
              "ليس هذا المفتاح الذي كُتبت به الخزنة: ترفض كاظمه كل كتابة في الخزنة به. "
              "اضبط المفتاح الصحيح في ملف .env وأعد التحميل."),
    "stale": ("The key opens the vault's secrets but not its key check: the check may be stale. "
              "`kazma vault check-key --reseal` seals it again with this key.",
              "يفتح المفتاح أسرار الخزنة لا فحصها: قد يكون الفحص قديماً. "
              "الأمر `kazma vault check-key --reseal` يختمه من جديد بهذا المفتاح."),
    "ask": ("Seal the vault's key check again with this key? [y/N] ",
            "هل يُختم فحص مفتاح الخزنة من جديد بهذا المفتاح؟ [y/N] "),
    "resealed": ("The key check is sealed again with this key.",
                 "خُتم فحص المفتاح من جديد بهذا المفتاح."),
    "refused": ("Not sealed: this key opens nothing in the vault.",
                "لم يُختم: هذا المفتاح لا يفتح شيئاً في الخزنة."),
    "already": ("The key check already opens with this key: nothing to seal.",
                "فحص المفتاح يُفتح بهذا المفتاح أصلاً: لا شيء لختمه."),
    "kept": ("Nothing was changed.",
             "لم يتغيّر شيء."),
    "undecided": ("The key opens some of the vault's secrets but not most: Kazma cannot tell whether it is the "
                  "vault's key, so it refuses every vault write with it. If you are sure it is the right key, "
                  "`kazma vault check-key --reseal --force` seals its check; otherwise set the right key in the "
                  ".env and reload.",
                  "يفتح المفتاح بعض أسرار الخزنة لا أكثرها: لا تستطيع كاظمه أن تعرف أهو مفتاح الخزنة، فترفض كل "
                  "كتابة في الخزنة به. إن كنت متأكداً أنه المفتاح الصحيح فالأمر "
                  "`kazma vault check-key --reseal --force` يختم فحصه؛ وإلا فاضبط المفتاح الصحيح في ملف .env "
                  "وأعد التحميل."),
    "minority": ("Not sealed: this key opens some of the vault's secrets but not most. If you are sure it is "
                 "the right key, run it again with --force.",
                 "لم يُختم: هذا المفتاح يفتح بعض أسرار الخزنة لا أكثرها. إن كنت متأكداً أنه المفتاح الصحيح "
                 "فأعد الأمر مع --force."),
    "reload": ("A Kazma that is running keeps refusing vault writes until it is reloaded "
               "(kazma_guard.py --reload --when-idle).",
               "تبقى كاظمه العاملة ترفض الكتابة في الخزنة حتى يُعاد تحميلها "
               "(kazma_guard.py --reload --when-idle)."),
}


def _say(key: str, **values: Any) -> None:
    english, arabic = _WORDS[key]
    print(english.format(**values))
    print(arabic.format(**values))


def judge_vault_file(path: Path, raw_key: bytes) -> Any:
    """Judge *raw_key* against the vault file *path*, reading only: the file
    is copied in one step into memory (opened read-only, never written) and
    judged there by ``kazma_core.security.vault.judge_key``. Counts only."""
    from kazma_core.db.sqlite_snapshot import snapshot_into
    from kazma_core.security.vault import derive_vault_key, judge_key

    with closing(sqlite3.connect(":memory:")) as copy:
        snapshot_into(path, copy, read_only=True)
        salt = copy.execute("SELECT value FROM vault_meta WHERE key = 'pbkdf2_salt'").fetchone()
        if salt is None:
            raise ValueError(f"{path} has no vault salt: it is not a Kazma vault")
        return judge_key(copy, derive_vault_key(raw_key, bytes.fromhex(salt[0])))


def report(judged: Any) -> None:
    """Say what *judged* (a ``KeyJudgement``) found, in both languages."""
    _say("opens", opened=judged.opened, total=judged.total)
    if judged.space_total:
        _say("spaces", opened=judged.space_opened, total=judged.space_total)
    _say("check_" + judged.check.replace(" ", "_"))
    if judged.state == "wrong" and judged.opens_any:
        _say("stale" if judged.majority else "undecided")
    else:
        _say(judged.state)


def _reseal(path: Path, judged: Any, *, yes: bool, force: bool) -> int:
    from kazma_core.security.vault import SecretVault, VaultKeyMismatch

    if judged.check == "opens":
        _say("already")
        return 0
    if not judged.opens_any and (judged.total or judged.space_total):
        _say("refused")
        return 1
    if not judged.majority and (judged.total or judged.space_total) and not force:
        _say("minority")
        return 1
    if not yes and input(_WORDS["ask"][0] + "\n" + _WORDS["ask"][1]).strip().lower() not in ("y", "yes"):
        _say("kept")
        return 1
    vault = SecretVault(db_path=str(path))
    try:
        vault.reseal_key_check(force=force)
    except VaultKeyMismatch:
        _say("refused" if not judged.opens_any else "minority")
        return 1
    finally:
        vault.close()
    _say("resealed")
    _say("reload")
    return 0


def run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="kazma vault", description="The vault's key (counts only, never a value).")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check-key", help="What KAZMA_VAULT_KEY opens in this vault; --reseal seals its check")
    check.add_argument("--reseal", action="store_true", help="Seal the key check again with this key (asks)")
    check.add_argument("--yes", action="store_true", help="Do not ask before sealing")
    check.add_argument("--force", action="store_true",
                       help="Seal even when the key opens some of the vault's secrets but not most")
    args = parser.parse_args(argv)

    raw = os.environ.get("KAZMA_VAULT_KEY", "").encode("utf-8")
    if not raw:
        _say("no_key")
        return 1
    from kazma_core.paths import vault_db_path

    path = Path(vault_db_path())
    if not path.is_file():
        _say("no_file", path=path)
        return 1
    judged = judge_vault_file(path, raw)
    report(judged)
    if args.reseal:
        return _reseal(path, judged, yes=args.yes, force=args.force)
    return 1 if judged.state in ("wrong", "undecided") else 0
