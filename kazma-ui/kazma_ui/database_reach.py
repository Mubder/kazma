"""An entry point stops, and says why in English and Arabic, when it cannot
reach this install's database (``kazma_core.db.store_reach``)."""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)

__all__ = ["stop_without_the_database"]


def stop_without_the_database(command: str) -> None:
    """Exit with status 2 before *command* reads anything, when the install
    keeps its data in PostgreSQL and this process has no address for it."""
    from kazma_core.db.store_reach import WORDS_KEY, database_unreached

    if not database_unreached(command):
        return
    from kazma_ui.i18n import t

    try:  # a console that cannot show Arabic still shows the words, escaped
        sys.stderr.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
        logger.debug("stderr cannot be reconfigured; the words go as they are")
    print(t(WORDS_KEY, "en") + "\n" + t(WORDS_KEY, "ar"), file=sys.stderr)
    sys.exit(2)
