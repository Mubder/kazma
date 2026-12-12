"""What an open dependency advisory says on the web, in the page's language.

Live, 12 Dec 2026: four orjson advisories (two of them memory-safety) were on
the Dashboard, each saying "Open Settings -> Packages to see the version that
fixes it, then update Kazma". OSV lists them with ``last_affected`` and no
``fixed`` event: no orjson release fixes them, and Settings -> Packages
listed no advisory at all. One copy of the words now serves the Dashboard's
open problems (``problems_api``) and Settings -> Packages
(``/api/system/packages``):

* a fixed version: "Fixed in 3.13.1: update Kazma to install it";
* none: "No fixed version released yet. Installed: 3.11.9", then what Kazma
  does meanwhile, from the installed dependency graph
  (:func:`kazma_core.security.advisory_watch._brought_by`): which packages
  bring it in, or that Kazma uses it directly, and that the daily check names
  the release that fixes it the day it is out; and it closes when a fixed
  version is released and installed.

Gate: ``tests/test_advisory_without_a_fix_says_so.py``.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["advisory_rows", "advisory_words"]


def advisory_words(adv: dict[str, Any], lang: str) -> dict[str, str]:
    """``state`` (fixed in what, or none released yet with the installed
    version), ``meanwhile`` ("" when a fix is released) and ``resolved``
    (when it closes) for one stored advisory, in *lang*."""
    from kazma_ui.i18n import t

    package = str(adv.get("package") or "")
    version = str(adv.get("version") or "")
    fixed = str(adv.get("fixed") or "")
    if fixed:
        return {"state": t("packages.advisory.fixed_in", lang, fixed=fixed), "meanwhile": "",
                "resolved": t("problems.resolved.advisory", lang)}
    parents = [str(p) for p in adv.get("brought_by") or () if p]
    if adv.get("direct"):
        meanwhile = t("packages.advisory.meanwhile_direct", lang, package=package)
    elif parents:
        meanwhile = t("packages.advisory.meanwhile_through", lang, package=package, parents=", ".join(parents))
    else:
        meanwhile = t("packages.advisory.meanwhile_watch", lang)
    return {"state": t("packages.advisory.no_fix", lang, version=version or "?"), "meanwhile": meanwhile,
            "resolved": t("packages.advisory.resolved_no_fix", lang)}


def advisory_rows(lang: str) -> list[dict[str, Any]]:
    """Every open advisory for Settings -> Packages: its package, installed
    version, id, summary, fixed version ("" when none) and the words above.
    Blocking (the settings store, the installed metadata): call it off the
    loop."""
    from kazma_core.security.advisory_watch import open_advisories

    rows = []
    for adv in open_advisories():
        rows.append({
            "package": str(adv.get("package") or ""), "version": str(adv.get("version") or ""),
            "id": str(adv.get("id") or ""), "summary": str(adv.get("summary") or ""),
            "fixed": str(adv.get("fixed") or ""), **advisory_words(adv, lang),
        })
    return rows
