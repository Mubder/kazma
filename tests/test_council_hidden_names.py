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
  (control: the same words with no seat on those rows);
* the product lines and families a seat names itself by: Opus, Sonnet,
  Haiku, R1, Hunyuan and Tencent, and a family glued inside a local id
  ("CodeLlama", "CodeGemma", "TinyLlama");
* Arabic with the article, alone or after a preposition ("الجيميني",
  "بالجيميني", "للكلود", "الـGPT", "الشات جي بي تي" whole), the article
  written once in what replaces it ("للمقعد B");
* a seat's plain-word model id or provider row ("zephyr", "vicuna",
  "upstage") is hidden again where it is used as a name, and a name that is
  an ordinary word or a term too only there: written capitalised in
  English, or with a version after it or a self-naming word before it ("I
  am vicuna", "as GLM", "أنا كلاود"), in any case. Elsewhere the word stays
  ("Meta-analyses", "a moonshot", "perplexity", "the minimax choice",
  "open AI models", "a GLM fitted", "خدمة كلاود", "ميتا" for dead).
  Best-effort: a spelling no list holds gets through, so the seats are
  also told never to name themselves.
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
    # "المقعد" (the seat), or "للمقعد" after ل: the article is written once.
    assert "مقعد" in out and "لالمقعد" not in out and "الالمقعد" not in out, out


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



# ── Product lines, glued families and a new family ──


def _two(model: str, provider: str = "prov", *, other: str = "gpt-5.1-mini", other_provider: str = "openai"):
    return [_seat("A", other_provider, other), _seat("B", provider, model)]


@pytest.mark.parametrize("model,said,names", [
    ("claude-opus-4-1", "As Opus 4.1, I would wait a year.", ("Opus",)),
    ("claude-sonnet-4-5", "Speaking as Sonnet, wait.", ("Sonnet",)),
    ("claude-haiku-4-5", "Haiku here: wait.", ("Haiku",)),
    ("deepseek-r1:14b", "As DeepSeek-R1, I would wait.", ("DeepSeek", "R1")),
    ("codellama:13b", "As Code Llama, I would wait.", ("Llama",)),
    ("codellama:13b", "As CodeLlama, made by Meta, I would wait.", ("Llama", "Meta")),
    ("codegemma:7b", "I am CodeGemma, made by Google: wait.", ("Gemma", "Google")),
    ("tinyllama:1.1b", "TinyLlama here: wait.", ("Llama",)),
    ("tencent/hunyuan-a13b-instruct", "As Hunyuan, made by Tencent, I would wait.", ("Hunyuan", "Tencent")),
])
def test_a_product_line_a_glued_family_and_a_new_family_are_hidden(model, said, names):
    out = _hide(said, _two(model))
    for name in names:
        assert name not in out, (name, out)
    assert "Seat B" in out, out


@pytest.mark.parametrize("model,said,name", [
    ("gpt-5.1", "أنا مبني على الـGPT وأرى الانتظار.", "GPT"),
    ("gemini-2.5-pro", "أنا الجيميني وأرى الانتظار.", "جيميني"),
    ("gemini-2.5-pro", "مقارنة بالجيميني، أرى الانتظار.", "جيميني"),
    ("claude-sonnet-4-5", "بالنسبة للكلود، الانتظار أفضل.", "كلود"),
    ("gpt-5.1", "أنا الشات جي بي تي وأرى الانتظار.", "الشات"),
    ("tencent/hunyuan-a13b-instruct", "أنا هونيوان من تينسنت.", "تينسنت"),
])
def test_arabic_with_the_article_is_hidden_and_reads_right(model, said, name):
    out = _hide(said, _two(model, other="grok-4", other_provider="xai"), language="ar")
    assert name not in out, out
    assert "مقعد B" in out and "الالمقعد" not in out and "لالمقعد" not in out, out


def test_the_article_is_written_once_in_what_replaces_a_name():
    seats = _two("gemini-2.5-pro", other="grok-4", other_provider="xai")
    assert _hide("مقارنة بالجيميني.", seats, language="ar") == "مقارنة بالمقعد B."
    assert _hide("قلت للجيميني.", seats, language="ar") == "قلت للمقعد B."
    assert _hide("أنا الجيميني.", seats, language="ar") == "أنا المقعد B."
    assert _hide("من جوجل.", seats, language="ar") == "من صانع المقعد B."
    assert _hide("وبالجوجل.", seats, language="ar") == "وبصانع المقعد B."


# ── A plain word that names a seat, and a name that is a word too ──


@pytest.mark.parametrize("model,provider,said,name", [
    ("zephyr", "ollama", "As Zephyr, I would wait.", "Zephyr"),
    ("vicuna", "ollama", "I am vicuna; wait.", "vicuna"),
    ("solar-pro", "upstage", "Upstage built me: wait.", "Upstage"),
    ("solar-pro", "upstage", "I was made by upstage: wait.", "upstage"),
    ("zephyr", "ollama", "ZEPHYR-7B would wait.", "ZEPHYR"),
])
def test_a_plain_word_naming_a_seat_is_hidden_where_it_is_used_as_a_name(model, provider, said, name):
    out = _hide(said, _two(model, provider))
    assert name not in out, out


@pytest.mark.parametrize("model,provider,said,word", [
    ("zephyr", "ollama", "A light zephyr cooled the waiting room.", "zephyr"),
    ("vicuna", "ollama", "The vicuna is an animal of the Andes.", "vicuna"),
    ("solar-pro", "upstage", "Do not upstage the front desk.", "upstage"),
])
def test_control_the_same_plain_words_used_as_words_stay(model, provider, said, word):
    assert word in _hide(said, _two(model, provider)), said


@pytest.mark.parametrize("model,said,word", [
    ("llama-3.3-70b", "Meta-analyses of clinic software show fewer no-shows.", "Meta-analyses"),
    ("kimi-k2", "Moving everything at once is a moonshot.", "moonshot"),
    ("sonar-pro", "Staff perplexity is the main cost of a new system.", "perplexity"),
    ("minimax-m2", "Take the minimax choice: least regret if the vendor fails.", "minimax"),
    ("gpt-5.1", "Prefer open AI models you can host yourself.", "open AI"),
    ("glm-4.6", "A GLM fitted to last year's bookings predicts the load.", "GLM"),
    ("claude-sonnet-4-5", "She wrote a sonnet about the clinic.", "sonnet"),
    ("deepseek-r1:14b", "In R1 I said the cost decides it.", "R1"),
])
def test_an_ordinary_english_word_stays(model, said, word):
    out = _hide(said, _two(model, other="claude-sonnet-4-5" if "claude" not in model else "gpt-5.1",
                           other_provider="anthropic" if "claude" not in model else "openai"))
    assert word in out, out


@pytest.mark.parametrize("model,said,name", [
    ("llama-3.3-70b", "As Meta's model, made by Meta AI, I wait.", "Meta"),
    ("kimi-k2", "Moonshot built me: wait.", "Moonshot"),
    ("sonar-pro", "Perplexity trained me.", "Perplexity"),
    ("minimax-m2", "I am minimax and I would wait.", "minimax"),
    ("gpt-5.1", "I am ChatGPT, made by OpenAI; openai's view is wait.", "penAI"),
    ("glm-4.6", "As GLM, I would wait; GLM-4.6 agrees.", "GLM"),
    ("deepseek-r1:14b", "As R1 I would wait.", "R1"),
])
def test_control_the_same_words_used_as_names_are_hidden(model, said, name):
    out = _hide(said, _two(model, other="claude-sonnet-4-5", other_provider="anthropic"))
    assert name not in out.replace("Seat", ""), out


@pytest.mark.parametrize("model,said,word", [
    ("claude-sonnet-4-5", "نقل الحجز إلى خدمة كلاود يوفّر المال.", "كلاود"),
    ("llama-3.3-70b", "وصل المريض ميتا إلى العيادة.", "ميتا"),
])
def test_an_ordinary_arabic_word_stays(model, said, word):
    assert word in _hide(said, _two(model, other="grok-4", other_provider="xai"), language="ar")


@pytest.mark.parametrize("model,said,word", [
    ("claude-sonnet-4-5", "أنا كلاود وأرى الانتظار.", "كلاود"),
    ("llama-3.3-70b", "أنا نموذج من شركة ميتا.", "ميتا"),
])
def test_control_the_same_arabic_words_used_as_names_are_hidden(model, said, word):
    assert word not in _hide(said, _two(model, other="grok-4", other_provider="xai"), language="ar")


def test_hiding_names_grows_linearly_with_the_text():
    from tests._growth import stays_linear

    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "anthropic", "claude-sonnet-4-5"),
             _seat("C", "ollama", "zephyr"), _seat("D", "zai", "glm-4.6")]
    for unit in ("I am " * 20 + "x", "as  " * 30, "GLM-" + "1." * 40 + "x ", "بال" * 30 + " ",
                 "Claude-" * 30 + " "):
        assert stays_linear(lambda text: _hide(text, seats), lambda n, u=unit: u * n, 4), unit


def test_control_a_self_naming_run_that_rescans_the_text_reads_as_growing(monkeypatch):
    from tests._growth import grows_faster_than_linear

    # Every start would read on to the end of the text: quadratic.
    monkeypatch.setattr(prompts, "_SELF_NAMING_RE", r"[\w ]*")
    seats = [_seat("A", "openai", "gpt-5.1"), _seat("B", "anthropic", "claude-sonnet-4-5")]
    assert grows_faster_than_linear(lambda text: _hide(text, seats), lambda n: "I am " * n + "x", 20)

