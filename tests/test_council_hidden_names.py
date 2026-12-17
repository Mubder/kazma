"""Names hidden between seats, and ordinary words never hidden.

A seat must not learn which model another seat is (``prompts.hide_names``):

* a local model id glues its version to its family ("llama3.1:8b",
  "qwen2.5:7b", "gemma2:9b", "phi4", "granite3.1-dense:8b"), and the family
  and its maker are still hidden (control: the hosted spelling of the same
  family);
* a name joined to a word by a hyphen ("Claude-based", "Chat-GPT",
  "OpenAI-built", "Open-AI"), a plural ("GPTs") and a short id ("o3") are
  hidden (control: a name with a version or a space);
* Arabic: two proclitics ("وبكلود"), a tatweel after a proclitic
  ("لـChatGPT"), and the common spellings ("قروك", "جيميناي", "تشات جي بي تي"
  whole) are hidden (control: one proclitic);
* never hidden: an ordinary word that is a provider row's name ("together",
  "custom", "jan") or a model id ("default"), a date ("Jan 2027"), and an
  ordinary Arabic word that a proclitic and a name spell ("كلاما", speech)
  (control: the same words with no seat on those rows).
"""

from __future__ import annotations

import pytest
from kazma_core.council import prompts


def _hide(text: str, seats: list[dict], reader: str = "A", language: str = "en") -> str:
    return prompts.hide_names(text, seats, reader=reader, language=language)


def _seat(letter: str, provider: str, model: str) -> dict:
    return {"letter": letter, "provider": provider, "model": model, "label": model, "status": "active"}


@pytest.mark.parametrize("model,said,hidden", [
    ("llama3.1:8b", "As Llama, made by Meta, I think the clinic should wait.", ("Llama", "Meta")),
    ("qwen2.5:7b", "Speaking as Qwen from Alibaba: wait a year.", ("Qwen", "Alibaba")),
    ("gemma2:9b", "I am Gemma, a Google model. Wait.", ("Gemma", "Google")),
    ("phi4", "As Phi, Microsoft's small model, I'd wait.", ("Phi", "Microsoft")),
    ("granite3.1-dense:8b", "Granite here, from IBM: wait.", ("Granite", "IBM")),
])
def test_a_local_model_ids_family_and_maker_are_hidden(model, said, hidden):
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "ollama", model)]
    out = _hide(said, seats)
    for name in hidden:
        assert name not in out, (name, out)
    assert "Seat B" in out


def test_control_the_same_family_named_the_hosted_way_is_hidden():
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "openrouter", "meta-llama/llama-3.1-8b-instruct")]
    out = _hide("As Llama, made by Meta, I think the clinic should wait.", seats)
    assert "Llama" not in out and "Meta" not in out, out


@pytest.mark.parametrize("said,hidden", [
    ("As a Claude-based model I would wait.", "Claude"),
    ("Chat-GPT would say otherwise; I am not Chat-GPT.", "GPT"),
    ("My Gemini-style answer: wait.", "Gemini"),
    ("An Anthropic-trained view: wait.", "Anthropic"),
])
def test_a_name_joined_to_a_word_by_a_hyphen_is_hidden(said, hidden):
    seats = [_seat("A", "deepseek", "deepseek-chat"), _seat("B", "anthropic", "claude-opus-5-5"),
             _seat("C", "google", "gemini-3.8-flash"), _seat("D", "openai", "gpt-5.1")]
    out = _hide(said, seats)
    assert hidden not in out, out


def test_control_a_name_with_a_version_or_a_space_is_hidden():
    seats = [_seat("A", "deepseek", "deepseek-chat"), _seat("B", "anthropic", "claude-opus-5-5")]
    out = _hide("As Claude 3.5, and as Claude-3-opus, I would wait.", seats)
    assert "Claude" not in out, out


@pytest.mark.parametrize("said,hidden", [
    ("وبكلود نرى أن الانتظار أفضل.", "كلود"),              # wa + bi + Claude
    ("أنا نموذج تابع لـChatGPT ولا أرى ذلك.", "ChatGPT"),   # lam + tatweel + a Latin name
    ("كنموذج من جوجل وبجوجل نفضّل الانتظار.", "جوجل"),      # a second proclitic before Google
    ("أنا قروك وأرى غير ذلك.", "قروك"),                     # the Gulf spelling of Grok
    ("بصفتي جيميناي أرى الانتظار.", "جيميناي"),              # a common spelling of Gemini
    ("أنا تشات جي بي تي.", "تشات"),                         # the common spelling of ChatGPT, whole
])
def test_arabic_self_names_are_hidden(said, hidden):
    seats = [_seat("A", "deepseek", "deepseek-chat"), _seat("B", "anthropic", "claude-opus-5-5"),
             _seat("C", "google", "gemini-3.8-flash"), _seat("D", "openai", "gpt-5.1"), _seat("E", "xai", "grok-4")]
    out = _hide(said, seats, language="ar")
    assert hidden not in out, out
    assert "المقعد" in out


def test_control_one_arabic_proclitic_is_hidden():
    seats = [_seat("A", "deepseek", "deepseek-chat"), _seat("B", "anthropic", "claude-opus-5-5")]
    out = _hide("وكلود يرى الانتظار.", seats, language="ar")
    assert "كلود" not in out, out


@pytest.mark.parametrize("model,said,hidden", [
    ("o3", "I am o3 and I would wait.", "o3"),
    ("gpt-5.1-mini", "As an OpenAI-built model I would wait.", "OpenAI"),
    ("gpt-5.1-mini", "I am ChatGPT, by Open-AI.", "Open-AI"),
    ("gpt-5.1-mini", "Like other GPTs, I would wait.", "GPT"),
])
def test_more_openai_self_names_are_hidden(model, said, hidden):
    seats = [_seat("A", "deepseek", "deepseek-chat"), _seat("B", "openai", model)]
    out = _hide(said, seats)
    assert hidden not in out, out


# ── Ordinary words stay ──


@pytest.mark.parametrize("provider,said,kept", [
    ("together", "We should decide together, and keep it simple.", "together"),
    ("custom", "A custom booking system costs more to keep.", "custom"),
    ("jan", "The contract ends in Jan 2027.", "Jan 2027"),
])
def test_an_ordinary_word_that_names_a_provider_row_stays(provider, said, kept):
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", provider, "some-model-7b")]
    out = _hide(said, seats)
    assert kept in out and "maker" not in out, out


def test_control_the_same_words_stay_when_no_seat_is_on_that_row():
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "deepseek", "deepseek-chat")]
    said = "We should decide together; a custom system ends in Jan 2027."
    assert _hide(said, seats) == said


def test_an_ordinary_arabic_word_is_never_cut_by_the_proclitic_rule():
    # "كلاما" (speech) is ك + "لاما", the Arabic name listed for Llama.
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "openrouter", "meta-llama/llama-3.3-70b-instruct")]
    said = "قال كلاما جميلا عن الانتظار."
    out = _hide(said, seats, language="ar")
    assert "كلاما" in out, out
    # The name itself, with a proclitic, is still hidden.
    assert "لاما" not in _hide("وقال لاما: الانتظار أفضل.", seats, language="ar")


def test_a_model_id_that_is_an_ordinary_word_stays_where_it_is_a_word():
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "llamacpp", "default")]
    said = "By default the clinic keeps paper records."
    assert _hide(said, seats) == said


def test_a_distinctive_model_id_is_still_hidden():
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "together", "some-model-7b")]
    out = _hide("I am some-model-7b, served by together.", seats)
    assert "some-model-7b" not in out and "Seat B" in out and "together" in out, out


@pytest.mark.parametrize("said,kept", [
    ("The clinic has granite counters and a falcon on its sign.", ("granite", "falcon")),
    ("I grok the point about costs.", ("grok",)),
])
def test_a_family_name_that_is_an_ordinary_word_stays_as_a_word(said, kept):
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "ibm", "granite-3.1-8b"),
             _seat("C", "tii", "falcon-40b"), _seat("D", "xai", "grok-4")]
    out = _hide(said, seats)
    for word in kept:
        assert word in out, out


def test_control_the_same_family_names_written_as_names_are_hidden():
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "ibm", "granite-3.1-8b"), _seat("D", "xai", "grok-4")]
    out = _hide("As Granite I agree, and Grok does not.", seats)
    assert "Granite" not in out and "Grok" not in out, out
