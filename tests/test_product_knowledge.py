"""Product self-knowledge + Arabic brand spelling for Kazma."""

from __future__ import annotations

from kazma_core.language_lock import language_lock_message
from kazma_core.product_knowledge import (
    ARABIC_NAME_FORBIDDEN,
    ARABIC_NAME_PRIMARY,
    ARABIC_NAME_VARIANT,
    LATIN_NAME,
    build_product_knowledge,
    enforce_arabic_brand,
    identity_line,
    knowledge_already_present,
)


class TestArabicBrand:
    def test_primary_uses_zaa_not_zay(self) -> None:
        """Brand must use ظ (U+0638), not ز (U+0632)."""
        assert "ظ" in ARABIC_NAME_PRIMARY
        assert "ز" not in ARABIC_NAME_PRIMARY
        assert ARABIC_NAME_FORBIDDEN == "كازما"
        assert "ز" in ARABIC_NAME_FORBIDDEN

    def test_knowledge_forbids_wrong_spelling(self) -> None:
        block = build_product_knowledge()
        assert ARABIC_NAME_PRIMARY in block
        assert ARABIC_NAME_VARIANT not in block
        assert ARABIC_NAME_FORBIDDEN not in block
        assert "never" in block.lower() or "Never" in block or "wrong" in block.lower()
        assert LATIN_NAME in block
        assert "HITL" in block
        assert "swarm" in block.lower() or "Swarm" in block
        assert "IDE" in block or "workspace" in block.lower()

    def test_identity_line(self) -> None:
        line = identity_line()
        assert LATIN_NAME in line
        assert ARABIC_NAME_PRIMARY in line
        assert ARABIC_NAME_FORBIDDEN not in line and ARABIC_NAME_VARIANT not in line


class TestEnforceArabicBrand:
    """The deterministic reply-boundary sanitizer (prompt rules can slip)."""

    def test_rewrites_forbidden_spelling(self) -> None:
        assert enforce_arabic_brand("أنا كازما") == f"أنا {ARABIC_NAME_PRIMARY}"
        # Multiple occurrences + correct ones untouched
        out = enforce_arabic_brand("كازما وكاظمه وكاظمة وكازما")
        assert ARABIC_NAME_FORBIDDEN not in out
        assert ARABIC_NAME_VARIANT not in out
        assert out.count(ARABIC_NAME_PRIMARY) == 4

    def test_diacritic_variants_rewritten(self) -> None:
        out = enforce_arabic_brand("كَازما تساعدك")
        assert ARABIC_NAME_FORBIDDEN not in out
        assert ARABIC_NAME_PRIMARY in out

    def test_brand_and_geographic_name_in_one_reply(self) -> None:
        assert enforce_arabic_brand("يصف كاظِمَة واحة كاظمة") == "يصف كاظمه واحة كاظمة"

    def test_code_fences_untouched(self) -> None:
        s = f"قلت كازما في النص\n\n```python\nname = 'كازما'\n```\n\nخلاص"
        out = enforce_arabic_brand(s)
        assert ARABIC_NAME_PRIMARY in out
        assert "name = 'كازما'" in out  # fenced content is data

    def test_no_arabic_is_noop(self) -> None:
        assert enforce_arabic_brand("Kazma helps you code.") == "Kazma helps you code."
        assert enforce_arabic_brand("") == ""
        assert enforce_arabic_brand(None) == ""

    def test_reply_boundaries_apply_it(self) -> None:
        """normalize_plan_fence / user_reply_text are the shared finalizers."""
        from kazma_core.agent.plan_fence import normalize_plan_fence, user_reply_text

        text = f"```plan\n- step\n```\n\nتم بواسطة كازما"
        assert ARABIC_NAME_FORBIDDEN not in normalize_plan_fence(text)
        assert ARABIC_NAME_FORBIDDEN not in user_reply_text(text)
        assert ARABIC_NAME_PRIMARY in user_reply_text(text)

    def test_knowledge_already_present(self) -> None:
        empty = "You are a helpful bot."
        assert not knowledge_already_present(empty)
        full = empty + "\n\n" + build_product_knowledge()
        assert knowledge_already_present(full)


class TestLanguageLockBrand:
    def test_arabic_lock_enforces_correct_name(self) -> None:
        msg = language_lock_message("مرحبا كيف أستخدم كاظمه؟")
        assert "ARABIC" in msg
        assert ARABIC_NAME_PRIMARY in msg
        assert ARABIC_NAME_FORBIDDEN not in msg and ARABIC_NAME_VARIANT not in msg

    def test_english_lock_uses_latin_name(self) -> None:
        msg = language_lock_message("How do I use the IDE?")
        assert "ENGLISH" in msg
        assert LATIN_NAME in msg


class TestDefaultPromptBrand:
    def test_yaml_system_prompt_has_correct_arabic(self) -> None:
        from pathlib import Path

        yaml_text = Path("kazma.yaml").read_text(encoding="utf-8")
        assert ARABIC_NAME_PRIMARY in yaml_text
        assert ARABIC_NAME_FORBIDDEN not in yaml_text and ARABIC_NAME_VARIANT not in yaml_text


# Each exception is scoped to the spelling in a particular phrase. A new
# product string on the same page must still fail. Counts prevent drift.
_ALLOWED = {
    "kazma-core/kazma_core/product_knowledge.py": [
        ('ARABIC_NAME_VARIANT = "كاظمة"', 1, "Recognise and correct legacy input"),
        ('ARABIC_NAME_FORBIDDEN = "كازما"', 1, "Recognise and correct phonetic input"),
    ],
    "kazma-core/kazma_core/config_defaults.py": [
        ("كاظمه / كاظمة — never كازما", 2, "Exact prior defaults for upgrades"),
        ("كاظمه (or كاظمة) — never كازما", 2, "Exact prior defaults for upgrades"),
    ],
    "kazma-core/kazma_core/memory/benchmark_data/dataset.json": [
        ("نصح كاظمة بأخذ", 1, "Frozen quoted memory benchmark input"),
    ],
    "scripts/memory_bench.py": [
        ("نصح كاظمة بأخذ", 1, "Source of the same benchmark input"),
    ],
}


def _wrong_names(path: str, text: str) -> list[int]:
    import re

    for phrase, count, reason in _ALLOWED.get(path, ()):
        assert reason.strip() and text.count(phrase) == count, (path, phrase)
        text = text.replace(phrase, "")
    if "ك" not in text and "ک" not in text:
        return []
    folded = re.sub(r"[\u0640\u064b-\u065f\u0670]", "", text).replace("ک", "ك")
    return [i for i, line in enumerate(folded.splitlines(), 1)
            if re.search(r"كا[زظضذ]م[هاة]", line.replace("كاظمه", ""))]


def test_arabic_product_name_in_shipped_text():
    import os
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    paths = {"README.md", "README.ar.md", "kazma.yaml", "scripts/memory_bench.py",
             "scripts/verify_documents.py", "scripts/verify_docx_rtl.py",
             "scripts/service/alert_catalog.json", "deploy/observer/src/catalog.js"}
    for source in ("docs", "kazma-ui/kazma_ui", "kazma-core/kazma_core", "kazma-cli/kazma_cli",
                   "kazma-gateway/kazma_gateway", "kazma-tui/kazma_tui", "kazma-skills/kazma_skills"):
        for directory, dirs, files in os.walk(root / source):
            dirs[:] = [d for d in dirs if d not in {"node_modules", ".docusaurus", "build", "__pycache__"}]
            for name in files:
                path = Path(directory) / name
                if path.suffix in {".py", ".json", ".js", ".ts", ".html", ".md", ".mdx", ".txt", ".yaml", ".yml"}:
                    paths.add(path.relative_to(root).as_posix())
    assert _ALLOWED.keys() <= paths
    assert {"kazma-ui/kazma_ui/i18n/catalog/common.py", "kazma-ui/kazma_ui/templates/base.html",
            "kazma-core/kazma_core/observability/alert_catalog.py", "docs/docs/guide/faq.md"} <= paths
    bad = {path: hits for path in sorted(paths)
           if (hits := _wrong_names(path, (root / path).read_text(encoding="utf-8")))}
    assert not bad, bad


def test_control_an_old_name_even_beside_a_place_name_is_caught():
    # The oasis is spelled كاظمه too, so the old spelling is caught even there.
    assert _wrong_names("README.md", "**Kazma** (كاظمة) was a coastal oasis\nتطبيق كاظمه") == [1]
    # An allowed phrase never hides an old name on another line of the same file.
    knowledge = "kazma-core/kazma_core/product_knowledge.py"
    allowed = 'ARABIC_NAME_VARIANT = "كاظمة"\nARABIC_NAME_FORBIDDEN = "كازما"'
    assert _wrong_names(knowledge, allowed + "\nتطبيق كاظمة") == [3]
    for wrong in ("كازما", "كاظمة", "كَـازْمَا", "كاظِمَة", "كاظما"):
        assert _wrong_names("catalog.py", f"كاظمه\nتطبيق {wrong}") == [2]
