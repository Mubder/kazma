"""What the memory tidy-up treats as a secret it proposes to forget.

A fact is a secret when it holds a credential-shaped value, or names a
credential with an id-shaped value close beside the word. On the live install
(15 Dec 2026) the owner's long project note was proposed for forgetting
because it said "Capacitor appId com.kazma.HadidFitAI" and, much further on,
a dated build number: an app id is public, and a word and a value far apart
are not one secret.
"""

from __future__ import annotations

import pytest

from kazma_core.memory.tidy_graph import Fact, is_sensitive


def _fact(obj: str) -> Fact:
    return Fact("f1", "user", "noted", obj, "", "user", "")


NOTE = ("HadidFit AI identity: the fitness app is now rebranded. Repo: Mubder/hadidfitai. Capacitor appId "
        "com.kazma.HadidFitAI, appName HadidFit AI. Launched 2026-12-14, build 20261214001.")


@pytest.mark.parametrize("text", [
    NOTE,
    "I use a password manager every day, and I have lived since 2019 at 12345678 street in Kuwait City",
    "the bot id of the shop is 5012345678",
    "معرّف التطبيق com.kazma.HadidFitAI ورقم الإصدار 20261214001",
])
def test_a_public_id_or_a_far_value_is_no_secret(text: str) -> None:
    assert not is_sensitive(_fact(text))


@pytest.mark.parametrize("text", [
    "my server password is Hunter2024x",
    "the bot token is kept under app 1234567",
    "كلمة السر هي 4815162342",
    "مفتاح الخدمة: ab12cd34ef56",
])
def test_a_credential_beside_its_value_is_a_secret(text: str) -> None:
    assert is_sensitive(_fact(text))
