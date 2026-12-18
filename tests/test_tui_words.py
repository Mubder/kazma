from __future__ import annotations

import logging
from string import Formatter

from kazma_tui.i18n import CATALOG

logger = logging.getLogger(__name__)


def paired(pair):
    en, ar = pair
    def fields(template):
        return sorted(name for _, name, _, _ in Formatter().parse(template) if name)
    return bool(en and ar and en != ar and fields(en) == fields(ar))


def test_terminal_catalog_pairs_and_placeholders():
    assert CATALOG
    assert not [key for key, pair in CATALOG.items() if not paired(pair)]
    assert not paired(("Open", ""))
    assert not paired(("Open {name}", "View {title}"))
