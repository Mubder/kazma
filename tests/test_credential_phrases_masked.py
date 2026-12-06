"""Credential phrases are masked by the value's shape, in both languages.

A colon, an equals sign, or a fullwidth colon masks the next token, and
that value may sit on the next line. ``is`` / ``هي`` / ``هو``, and a label
with no separator, mask the next word when it has an underscore, a short
hyphen piece, three or more hyphen pieces, both a letter and a digit, or
four or more digits. The gap of a label's words and of a bare or copula
form is any whitespace but a line break. ``PIN`` in capitals masks after a
separator or four or more digits; ``pin`` in any case masks after a colon
or before four or more digits (``pin: X``, ``pin 4821``, ``pin=4821``), so
``turn-model pin=<model>`` stays. The Arabic PIN labels mask the next word
whatever it is. A member whose key is a credential label is the same rule,
quoted the JSON way or the Python way (``{'password': 'X'}``), its value
read past an escaped quote, and a member of JSON inside a JSON string
(``{\\"password\\": \\"X\\"}``). Every masker the census finds masks each
form (2026-12-06: ``pg_bridge`` read only token shapes, the settings
backup no Arabic key, the settings log the repr's doubled backslash).
``redact_secrets`` masks ``token: expired``; the phrase masker keeps that
unquoted form. The patterns are string literals on ``re.compile`` and
linear; a pattern built from module constants is read by the regex sweep
too.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from kazma_core.errors import (
    _ARABIC_CREDENTIAL_LABELS,
    _ARABIC_JSON_SECRET,
    _ARABIC_SECRET,
    _PROSE_SECRETS,
    _REDACT,
    _REDACT_PATHS,
    _REDACT_SECRETS,
    is_arabic_credential_label,
    redact_secrets,
    validation_error,
)
from kazma_core.security.config_mask import MASK, mask_deep
from kazma_core.security.url_credentials import mask_urls_in_text
from tests._growth import grows_faster_than_linear, stays_linear

ROOT = Path(__file__).resolve().parents[1]
_MARK = r"[\u064B-\u065F\u0670\u0640]*+"
_H = r"[^\S\r\n]"
# A hyphenated word is secret-shaped when one piece is at most three
# characters, or when it has three or more pieces. ``rotation-policy``,
# ``reset-link`` and ``سياسة-التدوير`` are two longer pieces.
_SHAPED = (
    r"(?:[^\s_]*+_[^\s]*+"
    r"|(?=[^\s]*\d)(?=[^\s]*[^\W\d_])[^\s]++"
    r"|(?=[^\s]*-)(?:[^-\s]{1,3}-[^\s]*+"
    r"|[^\s-]*+(?:-[^\s-]{4,}+)*+-[^\s-]{1,3}-[^\s]*+"
    r"|[^\s-]*+(?:-[^\s-]{4,}+)*+-[^\s-]{1,3}+(?!\S)"
    r"|[^\s-]++(?:-[^\s-]++){2,}+)"
    r"|\d{4,}+(?!\d))"
)
_PIN_LABELS = ("الرقم السري", "رمز المرور")
SECRET = "envplain-EE11"
ARABIC_SECRET = "arpw-AR99"

PHRASES = [
    f"password is {SECRET}",
    f"Password IS {SECRET}",
    f"passwd is hunter2",
    f"password {SECRET}",
    f"api_key my_token",
    f"password\uFF1A{SECRET}",
    f"token\uFF1A{SECRET}",
    f"كلمة المرور هي {ARABIC_SECRET}",
    f"كلمة السر هي {ARABIC_SECRET}",
    f"الرقم السري هو {ARABIC_SECRET}",
    f"كلمةالمرور: {ARABIC_SECRET}",
    f"رمز المرور: {ARABIC_SECRET}",
    f"رمز المرور {ARABIC_SECRET}",
    f"كلمة المرور\uFF1A{ARABIC_SECRET}",
    f"كلمة الس\u0651ر: {ARABIC_SECRET}",
    f"كلمة المرور سر١٢٣",
    f"pin: {SECRET}",
    f"Pin: {SECRET}",
    f"pin：{SECRET}",
    f"pin:\n{SECRET}",
]
CONTROLS = [
    "the password is required",
    "The secret 2024 plan",
    "api_key rotation-policy doc",
    "secret\n2. next item",
    "password 2024",
    "The password is 8 characters",
    "Reset the password on 3 machines",
    "I forgot the password yesterday.",
    "كلمة المرور لازم تكون طويلة",
    "نسيت كلمة المرور أمس.",
    "السر ٢٠٢٤ في الخطة",
    "مفتاح سري سياسة-التدوير",
    "كلمة المرور\n٢. البند التالي",
    "token: expired",
    "password reset-link sent",
    "PIN is 12",
    "PIN sunshine",
    "pin the issue to the board",
    "pin 2 items to the board",
    "pinned: true, spin: 1234",
    "pin #1234 on the issue",
    "pin code is required",
    "PIN code is 12",
    "spinning: fast",
    "SSE chat: turn-model pin=gpt-4o-2024-08-06 (not process-wide)",
    '{"model": "ab\\"cd", "tokens": 42}',
    "{'note': 'it\\'s fine', 'model': 'm'}",
    "[agent-handler] WM pin skipped: timeout",
    "[SSE] workspace pin skipped",
    "[SSE] working-memory pin skipped",
    "[voice] working-memory pin skipped",
    "SSE chat: turn-model pin=kazma-model (not process-wide)",
    "SSE chat: turn-model pin failed: boom",
    "[workspaces] could not pin the tools to the default sandbox box",
    "Pin this chat to the sidebar",
]


def _secret_of(text: str) -> str:
    for secret in (SECRET, ARABIC_SECRET, "hunter2", "my_token", "سر١٢٣"):
        if secret in text:
            return secret
    raise AssertionError(text)


def _readers(text: str):
    from kazma_core.memory.topic_summaries import _scrub
    from kazma_core.security.approval_args import redact_text

    return {
        "redact_secrets": redact_secrets(text),
        "_REDACT": _REDACT.sub("<redacted>", text),
        "validation_error": validation_error(RuntimeError(text)),
        "redact_text": redact_text(text),
        "mask_urls_in_text": mask_urls_in_text(text),
        "_scrub": _scrub(text),
        "mask_deep": str(mask_deep({"note": text})),
    }


@pytest.mark.parametrize("text", PHRASES)
def test_each_phrase_is_masked_by_every_free_text_reader(text):
    secret = _secret_of(text)
    for name, out in _readers(text).items():
        assert secret not in out, f"{name}: {out!r}"


@pytest.mark.parametrize("text", CONTROLS)
def test_an_ordinary_sentence_is_not_masked(text):
    """``token: expired`` is prose for the URL masker and a secret for the
    error redactor, which keeps ``token`` colon-only and aggressive."""
    from kazma_core.memory.topic_summaries import _scrub

    assert mask_urls_in_text(text) == text
    assert _scrub(text) == text
    assert str(mask_deep({"note": text})) == str({"note": text})
    if text == "token: expired":
        assert redact_secrets(text) == "<redacted>"
        return
    for name, out in _readers(text).items():
        assert out == text or out == str({"note": text}), f"{name}: {out!r}"


_DIGIT_AND_HYPHEN = [
    "password 123456",
    "password abc-def",
    "password is 123456",
    "password is 4821",
    "password is 2024",
    "كلمة المرور 4821",
    "كلمة المرور 1234 غير صحيحة",
    "كلمة المرور هي 4821",
    "كلمة المرور هو 4821",
    "الرقم السري هو 4821",
    "رمز المرور 9999",
    "رمز المرور شمس",
    "PIN 4821",
    "pin 4821",
    "Pin 4821",
    "pin=4821",
    "pin = 4821",
    # The review of fb805d1cf (2026-12-06), open on main too.
    "my pin is 4821",
    "PIN is 4821",
    "pin code: 4821",
    "PIN code 4821",
    "pin_code=4821",
    "pin-code: 4821",
    "db_pin: 4821",
    "PIN: Sunr1se",
    "PIN=Sunr1se",
    "secret=Sunr1se",
    "password: Sunr1se",
]
_PIECE = (
    "123456", "abc-def", "4821", "1234", "9999", "12", "2024",
    "شمس", "Sunr1se",
)


@pytest.mark.parametrize("text", _DIGIT_AND_HYPHEN)
def test_a_digit_run_a_short_hyphen_and_a_pin_are_masked(text):
    secret = next(piece for piece in _PIECE if piece in text)
    for name, out in _readers(text).items():
        assert secret not in out, f"{name}: {out!r}"


def test_a_one_digit_count_and_a_year_stay():
    """The bare year is the L3 sentence. ``is`` plus four digits is a value."""
    for text in (
        "The secret 2024 plan",
        "password 2024",
        "The password is 8 characters",
        "Reset the password on 3 machines",
        "كلمة المرور لازم تكون طويلة",
    ):
        for name, out in _readers(text).items():
            assert out == text or out == str({"note": text}), f"{name}: {out!r}"
    assert "2024" not in redact_secrets("password is 2024")
    assert "123456" not in redact_secrets("password: 123456")


_BREAKS = [
    f"password\u00A0is\u00A0{SECRET}",
    f"password\u202F{SECRET}",
    f"secret\u00A0=\u00A0{SECRET}",
    f"كلمة\u00A0المرور: {ARABIC_SECRET}",
    f"كلمة\u202Fالسر هي {ARABIC_SECRET}",
    f"رمز\u00A0المرور\u202Fهو\u202F{ARABIC_SECRET}",
]
_LINE_BREAKS = [
    f"password\nis {SECRET}",
    f"password\n{SECRET}",
    f"كلمة\nالمرور: {ARABIC_SECRET}",
    f"كلمة المرور\nهي {ARABIC_SECRET}",
    f"كلمة\rالمرور: {ARABIC_SECRET}",
]
_NEXT_LINE = [
    f"password:\n{SECRET}",
    f"secret =\n{SECRET}",
    f"password:\r\n{SECRET}",
    f"كلمة المرور:\n{ARABIC_SECRET}",
    f"كلمة السر =\n{ARABIC_SECRET}",
]
_HYPHEN_PIECES = [
    ("password long-value-here", "long-value-here"),
    ("password is correct-horse-battery-staple", "correct-horse-battery-staple"),
    ("كلمة المرور واحد-اثنان-ثلاثة", "واحد-اثنان-ثلاثة"),
    ("كلمة المرور هي واحد-اثنان-ثلاثة", "واحد-اثنان-ثلاثة"),
    ("password abc-def-ghi", "abc-def-ghi"),
]


@pytest.mark.parametrize("text", _BREAKS)
def test_a_no_break_space_between_words_is_masked_in_both_languages(text):
    secret = SECRET if SECRET in text else ARABIC_SECRET
    for name, out in _readers(text).items():
        assert secret not in out, f"{name}: {out!r}"


def test_a_no_break_space_inside_an_arabic_json_key_is_masked():
    text = '{"كلمة\u00A0المرور": "' + ARABIC_SECRET + '"}'
    assert ARABIC_SECRET not in redact_secrets(text)
    assert ARABIC_SECRET not in mask_urls_in_text(text)
    assert ARABIC_SECRET not in _REDACT.sub("<redacted>", text)


@pytest.mark.parametrize("text", _LINE_BREAKS)
def test_a_line_break_stops_the_match_in_both_languages(text):
    for name, out in _readers(text).items():
        assert out == text or out == str({"note": text}), f"{name}: {out!r}"


def test_a_line_break_before_the_separator_is_not_the_phrase():
    """The newline the separator may cross is the one after it. The summary
    scrubber's own pattern still reads ``\\s`` on both sides; this is the
    phrase rule."""
    text = f"password\n: {SECRET}"
    assert redact_secrets(text) == text
    assert mask_urls_in_text(text) == text


@pytest.mark.parametrize("text", _NEXT_LINE)
def test_a_value_on_the_line_after_a_separator_is_masked(text):
    secret = SECRET if SECRET in text else ARABIC_SECRET
    for name, out in _readers(text).items():
        assert secret not in out, f"{name}: {out!r}"


@pytest.mark.parametrize("text,piece", _HYPHEN_PIECES)
def test_a_hyphen_of_three_or_more_pieces_is_masked(text, piece):
    for name, out in _readers(text).items():
        assert piece not in out, f"{name}: {out!r}"


def test_a_json_member_is_masked_by_the_phrase_rule():
    """The log writer's masker reads the member. ``tokens`` is not a label."""
    for text in (
        '{"password": "' + SECRET + '"}',
        '{"كلمة المرور": "' + ARABIC_SECRET + '"}',
    ):
        secret = SECRET if SECRET in text else ARABIC_SECRET
        assert secret not in redact_secrets(text)
        assert secret not in mask_urls_in_text(text)
        assert secret not in _REDACT.sub("<redacted>", text)
    kept = '{"tokens": "' + SECRET + '"}'
    assert mask_urls_in_text(kept) == kept
    assert SECRET in redact_secrets(kept)


def test_every_arabic_label_masks_each_form_and_keeps_a_plain_word():
    for label in _ARABIC_CREDENTIAL_LABELS:
        assert is_arabic_credential_label(label)
        for text in (
            f"{label}: {ARABIC_SECRET}",
            f"{label}\uFF1A{ARABIC_SECRET}",
            f"{label} هي {ARABIC_SECRET}",
            f"{label} هو {ARABIC_SECRET}",
            f"{label} {ARABIC_SECRET}",
            f"{label} my_token",
        ):
            out = redact_secrets(text)
            assert ARABIC_SECRET not in out and "my_token" not in out, out
            assert ARABIC_SECRET not in mask_urls_in_text(text)
        plain = f"{label} لازم"
        if label in _PIN_LABELS:
            assert "لازم" not in redact_secrets(plain)
            assert "لازم" not in mask_urls_in_text(plain)
        else:
            assert redact_secrets(plain) == plain
            assert mask_urls_in_text(plain) == plain


def test_a_json_key_in_either_language_is_masked_by_name_and_by_text():
    for key in ("password", "رمز المرور", "كلمةالمرور", "كلمة المرور"):
        assert mask_deep({key: ARABIC_SECRET}) == {key: MASK}
        dumped = json.dumps({key: ARABIC_SECRET}, ensure_ascii=False)
        assert ARABIC_SECRET not in redact_secrets(dumped)
    assert '"tokens"' in redact_secrets('{"tokens": "envplain-EE11"}')
    assert SECRET in redact_secrets('{"tokens": "envplain-EE11"}')


def test_control_the_old_no_colon_form_over_masked():
    old = re.compile(
        r"(?i)(?:password|passwd|secret|api[_-]?key)\s+\S*[0-9_-]\S*",
    )
    for text in ("The secret 2024 plan", "api_key rotation-policy doc", "secret\n2. next item"):
        assert old.search(text), text
        assert redact_secrets(text) == text


def test_control_the_old_userinfo_pattern_grew_and_the_new_one_does_not():
    """Counted, never timed (``tests/_growth.py``): the old pattern's work
    grows sixteen-fold on four times the input, the new patterns' and
    ``mask_urls_in_text``'s four-fold. Timed, twice the input read 2.3 times
    as long on a shared CI runner, under a bar of 3 (run 47420775058), and
    2.9 times on its rerun; a wider margin only moved the bar."""
    old = re.compile(r"[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:[^@\s/'\"]+@", re.IGNORECASE)
    assert grows_faster_than_linear(old.findall, lambda n: "a" * n, 200)
    for pattern, make in (
        (_REDACT_SECRETS, lambda n: "a" * n),
        (_PROSE_SECRETS, lambda n: "password " + "a" * n),
        (_PROSE_SECRETS, lambda n: '"' + "a" * n),
        (_PROSE_SECRETS, lambda n: "pin " * (n // 4)),
        (_PROSE_SECRETS, lambda n: "ab-cd-ef-" * (n // 9)),
        (_PROSE_SECRETS, lambda n: "password ab-cd-ef " * (n // 18)),
        # The member forms of 2026-12-06: a value of backslashes, a run of
        # escaped quotes, a repr's open quote, keys over and over, PIN runs.
        (_PROSE_SECRETS, lambda n: '{"password": "' + "\\" * n),
        (_PROSE_SECRETS, lambda n: '{"password": "' + '\\"' * (n // 2)),
        (_PROSE_SECRETS, lambda n: '{\\"password\\": \\"' + "\\\\" * (n // 2)),
        (_PROSE_SECRETS, lambda n: "{'password': '" + "\\'" * (n // 2)),
        (_PROSE_SECRETS, lambda n: '"password":"\\"' * (n // 14)),
        (_PROSE_SECRETS, lambda n: "'password':'" * (n // 12)),
        (_PROSE_SECRETS, lambda n: "pin: " * (n // 5)),
        (_PROSE_SECRETS, lambda n: "pin=" + "1" * n),
        # The next-key guard and the member's stop (review of fb805d1cf).
        (_PROSE_SECRETS, lambda n: "password: " + "password" * (n // 8)),
        (_PROSE_SECRETS, lambda n: "secret: " + "db_" * (n // 3) + ":"),
        (_PROSE_SECRETS, lambda n: '"password": "' + "secret" * (n // 6)),
        (_PROSE_SECRETS, lambda n: "pin code " * (n // 9)),
        (_PROSE_SECRETS, lambda n: "secret:\n" * (n // 8)),
        (_REDACT_SECRETS, lambda n: "token: " + "token" * (n // 5)),
        (_REDACT_SECRETS, lambda n: "a://" + ":" * n),
        (_ARABIC_SECRET, lambda n: "رمز المرور: " + "كلمة" * (n // 4)),
        (_ARABIC_SECRET, lambda n: "ا" * n),
        (_ARABIC_JSON_SECRET, lambda n: '"' + "ا" * n),
        (_ARABIC_JSON_SECRET, lambda n: '"كلمة المرور": "' + "\\" * n),
        (_ARABIC_JSON_SECRET, lambda n: '\\"كلمة المرور\\": \\"' + '\\\\\\"' * (n // 4)),
    ):
        assert stays_linear(pattern.findall, make, 2000), (pattern.pattern[:40], make(20))
    for make in (
        lambda n: "a" * n,
        lambda n: "password " + "a" * n,
        lambda n: "password:" + "a" * n,
        lambda n: "password:\n" + "a" * n,
        lambda n: "-" * n,
        lambda n: "pin " * (n // 4),
        lambda n: "ab-cd-ef-" * (n // 9),
        lambda n: "password ab-cd-ef " * (n // 18),
        lambda n: '{"password": "' + '\\"' * (n // 2),
        lambda n: "'password':'" * (n // 12),
        lambda n: "pin: " * (n // 5),
    ):
        assert stays_linear(mask_urls_in_text, make, 2000), make(20)


def _marked(label: str) -> str:
    parts: list[str] = []
    for char in label:
        parts.append(_H + "++" if char.isspace() else re.escape(char) + _MARK)
    return "".join(parts)


def _over_broad(pattern: str) -> bool:
    return r"\S*[0-9_-]\S*" in pattern or "[a-z0-9+.-]*://" in pattern


def _member_value(stop: str) -> str:
    """A member's value, each escape-aware form stopping before *stop*."""
    return (
        r'(?:"(?:(?!' + stop + r')(?:[^"\\]|\\.))*+"'
        + r'|\\"(?:(?!' + stop + r')(?:[^"\\]|\\[^"\\]|\\\\(?:\\.|[^"\\])))*+\\"'
        + r"|'(?:(?!" + stop + r")(?:[^'\\]|\\.))*+'"
        + r'''|"[^"]*+"|\\"[^"]*+"|'[^']*+')'''
    )


def test_the_arabic_literal_is_every_label():
    """The patterns are built from constants the sweep reads. Each has to be
    every label of both languages, not a narrower copy: the Arabic label
    groups, the next-key guard every value carries, and the label-and-
    separator stop of a member's value."""
    from kazma_core import errors

    labels = "(?:" + "|".join(_marked(label) for label in _ARABIC_CREDENTIAL_LABELS) + ")"
    copula = "(?:" + "|".join(_marked(word) for word in ("هي", "هو")) + ")"
    pin = "(?:" + "|".join(_marked(label) for label in _PIN_LABELS) + ")"
    other = "(?:" + "|".join(
        _marked(label) for label in _ARABIC_CREDENTIAL_LABELS if label not in _PIN_LABELS
    ) + ")"
    assert (errors._AR_LABELS, errors._AR_COPULA, errors._AR_PIN_LABELS, errors._AR_OTHER_LABELS) == (
        labels, copula, pin, other)
    english = "password|passwd|secret|token(?!s)|api[_-]?key|private[_-]?key|authorization"
    keys = "(?:(?i:" + english + ")|" + errors._PIN_ANY + "|" + labels + ")"
    guard = r"(?!(?>[^\s=:\uFF1A]*?" + keys + r")[^\s=:\uFF1A]*+" + _H + r"*+[=:\uFF1A](?!\S))"
    assert errors._NOT_A_KEY == guard
    stop = ("(?:(?i:password|passwd|secret|api[_-]?key)|" + errors._PIN_ANY + "|" + labels + ")"
            + _H + r"*+[=:\uFF1A]")
    assert errors._MEMBER_VALUE == _member_value(stop)
    # A value that is already stars (the URL masker's ``password=****``) is not
    # a phrase: swallowing it would drop the key the query masker kept.
    not_stars = r"(?!\*++(?!\S))"
    any_value = (
        rf"(?:{_H}*+[=:\uFF1A]\s*+{not_stars}{guard}\S++"
        rf"|{_H}++{copula}{_H}++{guard}\S++"
        rf"|{_H}++{guard}\S++)"
    )
    shaped_value = (
        rf"(?:{_H}*+[=:\uFF1A]\s*+{not_stars}{guard}\S++"
        rf"|{_H}++{copula}{_H}++{guard}{_SHAPED}"
        rf"|{_H}++{guard}{_SHAPED})"
    )
    assert _ARABIC_SECRET.pattern == f"(?:{pin}{any_value}|{other}{shaped_value})"
    assert _ARABIC_JSON_SECRET.pattern == (
        """(?:"|')""" + labels + r"""(?:\\?"|')\s*+[:\uFF1A]\s*+""" + errors._MEMBER_VALUE
    )
    assert _PROSE_SECRETS.pattern.count(_SHAPED) == 2
    # The English member, quoted the JSON way and the Python way, reads the
    # same value as the Arabic one; every English value carries the guard.
    assert _PROSE_SECRETS.pattern.count(errors._MEMBER_VALUE) == 2
    assert _PROSE_SECRETS.pattern.count(guard) == 6
    assert _REDACT_SECRETS.pattern.count(guard) == 1
    for pattern in (_PROSE_SECRETS, _ARABIC_SECRET, _ARABIC_JSON_SECRET):
        assert "[ \\t]" not in pattern.pattern


def test_the_credential_patterns_are_literals_the_sweep_sees():
    from tests.test_regex_sweep import regex_literals

    path = ROOT / "kazma-core" / "kazma_core" / "errors.py"
    seen = {lit.pattern for lit in regex_literals([path])}
    for pattern in (_REDACT_SECRETS, _PROSE_SECRETS, _ARABIC_SECRET, _ARABIC_JSON_SECRET, _REDACT_PATHS):
        assert pattern.pattern in seen
        assert not _over_broad(pattern.pattern), pattern.pattern[:80]
    assert not any(_over_broad(pattern) for pattern in seen)


def test_a_concatenation_of_constants_is_seen_and_the_old_shape_is_broad(tmp_path):
    """The old ``_REDACT_SECRETS`` was ``re.compile("(" + _SECRET_FRAGMENTS +
    ")")``, invisible to the sweep until 2026-12-06: a pattern built from the
    module's own string constants is now read as the string it makes. One
    built by a call (a join over a generator) is still not."""
    from tests.test_regex_sweep import regex_literals

    planted = tmp_path / "planted.py"
    planted.write_text(
        "import re\n"
        "FRAG = r'\\s+\\S*[0-9_-]\\S*'\n"
        "OLD = re.compile('(?:password)' + FRAG)\n"
        "BUILT = re.compile('|'.join(w for w in ('a', 'b')))\n"
        "SEEN = re.compile(r'[a-z][a-z0-9+.-]*://[^\\s]+')\n",
        encoding="utf-8",
    )
    found = {lit.pattern for lit in regex_literals([planted], root=tmp_path)}
    assert found == {r"[a-z][a-z0-9+.-]*://[^\s]+", r"(?:password)\s+\S*[0-9_-]\S*"}
    tree = ast.parse(planted.read_text(encoding="utf-8"))
    joins = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "join"
    ]
    assert joins, "the planted join was not there to be missed"
    assert _over_broad(r"(?:password)\s+\S*[0-9_-]\S*")
    assert _over_broad(r"[a-z][a-z0-9+.-]*://[^/\s]+")
    assert not _over_broad(_REDACT_SECRETS.pattern)


# ── a member quoted any way, and every masker in the census ──────────────

#: (text, the part that must go). JSON with an escaped quote, a Python repr
#: (``logger.info("%s", cfg)``), JSON inside a JSON string (a tool's
#: ``args_json`` in a logged payload), each in both languages. Every one
#: showed its value on 6 December 2026 (review-masking-3, measured again).
_MEMBERS = [
    ('{"password": "ab\\"' + SECRET + '"}', SECRET),
    ('{"كلمة المرور": "ab\\"' + ARABIC_SECRET + '"}', ARABIC_SECRET),
    ("{'password': '" + SECRET + "'}", SECRET),
    ("{'كلمة المرور': '" + ARABIC_SECRET + "'}", ARABIC_SECRET),
    ("{'api_key': \"it's " + SECRET + "\"}", SECRET),
    ("{'db_password': 'x\\'" + SECRET + "', 'model': 'm'}", SECRET),
    ('{"args": "{\\"password\\": \\"' + SECRET + '\\"}"}', SECRET),
    ('{"args": "{\\"كلمة المرور\\": \\"' + ARABIC_SECRET + '\\"}"}', ARABIC_SECRET),
    ('{"args": "{\\"token\\": \\"a\\\\\\"' + SECRET + '\\"}"}', SECRET),
]


@pytest.mark.parametrize(("text", "secret"), _MEMBERS)
def test_a_member_quoted_any_way_is_masked_in_both_languages(text, secret):
    for name, out in _readers(text).items():
        assert secret not in out, f"{name}: {out!r}"


def test_a_member_keeps_what_follows_its_value():
    """The value ends at its own closing quote: the next member stays."""
    text = "{'password': 'ab\\'cd', 'model': 'deepseek-chat'}"
    out = mask_urls_in_text(text)
    assert "cd" not in out and "'model': 'deepseek-chat'" in out, out
    text = '{"args": "{\\"password\\": \\"a\\\\\\\\\\", \\"model\\": \\"m1\\"}"}'
    out = mask_urls_in_text(text)
    assert '\\"model\\": \\"m1\\"' in out, out


def test_control_the_old_member_value_stopped_at_the_escaped_quote():
    old = re.compile(r'''"[^"\s]*password[^"\s]*"\s*+[:：]\s*+"[^"]*+"''', re.I)
    for text, secret in _MEMBERS[:1]:
        assert secret in old.sub("****", text)
    assert SECRET in old.sub("****", "{'password': '" + SECRET + "'}")


#: (text, the part that must go). A separator's value took the next key with
#: its own separator, so the key was masked and its value shown (the review
#: of fb805d1cf, 2026-12-06; main did the same after ``PIN:`` and
#: ``secret:``). The guard refuses such a key; its own phrase masks it.
_NEXT_KEY = [
    ("db:\n  pin:\n  password: Hunt3r-Zq9\n", "Hunt3r-Zq9"),
    ("pin: password: Hunt3r-Zq9", "Hunt3r-Zq9"),
    ("pin:\n\npassword: Hunt3r-Zq9", "Hunt3r-Zq9"),
    ("PIN:\npassword: Hunt3r-Zq9", "Hunt3r-Zq9"),
    ("secret:\npassword: Hunt3r-Zq9", "Hunt3r-Zq9"),
    ("secret:\n  db_password: Hunt3r-Zq9", "Hunt3r-Zq9"),
    ('secret: {"token": "Hunt3r-Zq9"}', "Hunt3r-Zq9"),
    ("token: password: Hunt3r-Zq9", "Hunt3r-Zq9"),
    ("password api_key: Hunt3r-Zq9", "Hunt3r-Zq9"),
    (f"كلمة المرور:\nكلمة السر: {ARABIC_SECRET}", ARABIC_SECRET),
    (f"الرقم السري:\n  كلمة المرور: {ARABIC_SECRET}", ARABIC_SECRET),
    (f"رمز المرور password: {SECRET}", SECRET),
    (f"كلمة المرور:\npassword: {SECRET}", SECRET),
    (f"password:\nكلمة المرور: {ARABIC_SECRET}", ARABIC_SECRET),
]


@pytest.mark.parametrize(("text", "secret"), _NEXT_KEY)
def test_a_value_is_never_the_next_key(text, secret):
    for name, out in _readers(text).items():
        assert secret not in out, f"{name}: {out!r}"


def test_a_key_with_its_value_in_the_same_word_is_still_taken_whole():
    """The guard refuses a key only when its value comes after a blank: the
    word ``password:Hunt3r`` is the value, and so is ``password123``."""
    for text, secret in (
        ("password:Hunt3r-Zq9", "Hunt3r-Zq9"),
        ("password: password123", "password123"),
        ("secret: token:Hunt3r-Zq9", "Hunt3r-Zq9"),
        ("PIN: pin:4821x", "4821x"),
        ("كلمة السر: password:arpw", "arpw"),
    ):
        for name, out in _readers(text).items():
            assert secret not in out, f"{name}: {out!r}"


def test_control_a_value_that_takes_the_next_key_shows_its_value():
    """The value rule before the guard (main's, and fb805d1cf's)."""
    old = re.compile(r"(?i)(?:password|secret|pin)[^\S\r\n]*+[=:]\s*+(?!\*++(?!\S))\S++")
    for text, secret in _NEXT_KEY[:6]:
        assert secret in old.sub("****", text), text


def test_a_value_read_past_an_escaped_quote_stops_at_the_next_phrase():
    """``"a\\" secret: abc"`` was one value, so ``Tail9876`` after its closing
    quote was shown; the read stops before a label and its separator, and
    the first closing quote ends the value as on main."""
    text = '"password": "a\\" secret: abc"Tail9876'
    for name, out in _readers(text).items():
        assert "Tail9876" not in out and "abc" not in out, f"{name}: {out!r}"
    assert SECRET not in mask_urls_in_text('{"password": "ab\\"' + SECRET + '"}')
    unstopped = re.compile(r'"password"\s*+:\s*+"(?:[^"\\]++|\\.)*+"')
    assert unstopped.match(text).group(0).endswith('abc"')


#: URL passwords: what ``mask_urls_in_text`` hides, every redactor hides. An
#: empty user (``redis://:pw@``) passed ``redact_secrets``, ``_REDACT`` and
#: the problem report: their rule wanted a user (review of fb805d1cf).
_URLS = [
    "redis://:hunter2x@cache:6379/0",
    "postgres://u:hunter2x@db/x",
    "amqp://guest:hunter2x@rabbit:5672//",
    "mongodb+srv://app:hunter2x@cluster.example.net/db",
    "see https://user:hunter2x@example.com/p for details",
]


@pytest.mark.parametrize("url", _URLS)
def test_a_url_password_the_log_hides_every_redactor_hides(url):
    from kazma_core.support.problem_report import redacted

    assert "hunter2x" not in mask_urls_in_text(url)
    for name, out in _readers(url).items():
        assert "hunter2x" not in out, f"{name}: {out!r}"
    assert "hunter2x" not in redacted(url)


def test_control_the_old_userinfo_rule_wanted_a_user():
    old = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]{0,31}+://[^/\s:@'\"]++:[^@\s/'\"]++@")
    assert old.search(_URLS[0]) is None and old.search(_URLS[1])


#: Each form every masker in the census must hide (both languages).
_CENSUS_FORMS = [
    (f"password: {SECRET}", SECRET),
    (f"secret={SECRET}", SECRET),
    (f"password：{SECRET}", SECRET),
    (f"password is {SECRET}", SECRET),
    (f"password {SECRET}", SECRET),
    (f"PIN: {SECRET}", SECRET),
    (f"pin: {SECRET}", SECRET),
    ("pin 482193", "482193"),
    (f"كلمة المرور: {ARABIC_SECRET}", ARABIC_SECRET),
    (f"كلمة المرور：{ARABIC_SECRET}", ARABIC_SECRET),
    (f"كلمة المرور هي {ARABIC_SECRET}", ARABIC_SECRET),
    (f"كلمةالمرور: {ARABIC_SECRET}", ARABIC_SECRET),
    (f"رمز المرور {ARABIC_SECRET}", ARABIC_SECRET),
    ('{"password": "' + SECRET + '"}', SECRET),
    ('{"كلمة المرور": "' + ARABIC_SECRET + '"}', ARABIC_SECRET),
    *_MEMBERS,
    *_NEXT_KEY,
    ("my pin is 482193", "482193"),
    ("pin code: 482193", "482193"),
    ("pin_code=482193", "482193"),
    ("redis://:hunter2x@cache:6379/0", "hunter2x"),
    ('"password": "a\\" secret: abc"Tail9876', "Tail9876"),
]


def _census_leaks(probes) -> list[str]:
    leaks = []
    for masker, probe in probes.items():
        for text, secret in _CENSUS_FORMS:
            if secret in str(probe(text)):
                leaks.append(f"{masker} <- {text!r}")
    return leaks


def test_every_masker_in_the_census_masks_every_phrase_form():
    """The census of ``test_token_shapes_masked`` (every mask*/redact*/scrub*
    function found in the source) fed the phrase forms, not only token
    shapes. ``pg_bridge._redact`` read token shapes only (``password is X``
    and a fullwidth colon went out), the settings backup decided an inner
    JSON key in English only, and the settings log masked after ``repr``
    had doubled the escaped quote's backslash."""
    from tests.test_token_shapes_masked import PROBES

    leaks = _census_leaks(PROBES)
    assert not leaks, "these maskers show a credential phrase:\n  " + "\n  ".join(leaks)


def test_control_the_census_names_a_masker_that_reads_token_shapes_only():
    """The old ``pg_bridge._redact`` (an argv word without ``:/@`` through
    ``mask_tokens`` alone) is named."""
    from kazma_core.security.token_shapes import mask_tokens

    def old_redact(s: str) -> str:
        return s if len(s) <= 4 else s[:2] + "…" if any(c in s for c in ":/@") else mask_tokens(s)

    leaks = _census_leaks({"old pg_bridge._redact": old_redact})
    assert any("password is" in leak for leak in leaks), leaks
    assert any("：" in leak for leak in leaks), leaks
    assert any("رمز المرور" in leak for leak in leaks), leaks
