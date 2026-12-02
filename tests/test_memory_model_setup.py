"""Setup offers Standard or Light on every install path (the owner, 2026-12-02).

``kazma setup install`` (``--memory-model``), setup.cmd/setup.ps1
(``-MemoryModel``), setup.sh (``--memory-model``), the Windows installer's
page and the /setup guide's step each say one paragraph, in English and
Arabic: what each model costs and loses, which suits this PC and why, and
where to change it later (Settings -> Memory -> Model size). An install that
asks nothing keeps Standard unless the flag says Light; a model chosen before
is never replaced. The words are ``embedding_profiles``'; the catalog, the
installer and the scripts are held to them here.

No model is loaded, no settings store or memory database of the suite is
touched: the store, the database and the machine are stand-ins.
"""

from __future__ import annotations

import re
import sqlite3
import struct
import subprocess
import time
from pathlib import Path

import pytest
from kazma_core.memory import embedding_profiles as ep
from kazma_core.memory.embedding_profiles import Hardware, suggest_profile

from tests.test_install_modes import box  # noqa: F401 -- a fixture

ROOT = Path(__file__).resolve().parents[1]
LIGHT = "ibm-granite/granite-embedding-97m-multilingual-r2"
SMALL_PC = Hardware(ram_gb=7.8, cpu_count=8, gpu=False)
BIG_PC = Hardware(ram_gb=31.9, cpu_count=16, gpu=False)


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8-sig")


# -- the words -------------------------------------------------------------------------------------


def test_the_paragraph_says_costs_losses_the_suggestion_and_where_to_change_it_in_both_languages():
    for lang, costs, losses, later in (
        ("en", "GB of RAM", ("fewer memories", "most of all in Arabic", "unrelated"),
         "Settings → Memory → Model size"),
        ("ar", "غيغابايت من الذاكرة العشوائية", ("ذكريات أقل", "ولا سيما بالعربية", "لا صلة لها"),
         "الإعدادات ← الذاكرة ← حجم النموذج"),
    ):
        said = ep.explanation(lang, suggest_profile(SMALL_PC))
        for profile in ep.PROFILES.values():
            assert profile.label in said and f"{profile.ram_gb:g} " in said and f"{profile.disk_gb:g} " in said
        assert costs in said and all(w in said for w in losses) and later in said, said
        assert ep.CHANGE_LATER[lang] == later
        assert "7.8" in said and ep.NAMES["light"][lang] in said  # this PC's suggestion and why
        assert "{" not in said and "}" not in said, said
    assert re.search(r"[؀-ۿ]", ep.explanation("ar", suggest_profile(BIG_PC)))


@pytest.mark.parametrize("hardware, reason, said_en, said_ar", [
    (SMALL_PC, "low_ram", "It has 7.8 GB of memory, and the standard model needs about 2.4 GB", "ذاكرته 7.8 غيغابايت"),
    (Hardware(16.0, 2, False), "no_gpu_few_cores", "processor core count is 2", "عدد أنوية معالجه 2"),
    (BIG_PC, "enough", "31.9 GB of memory, enough", "وهي تكفي النموذج القياسي"),
    (Hardware(0.0, 4, None), "unknown", "could not be read", "تعذّرت قراءة"),
])
def test_the_suggestion_is_said_with_its_reason(hardware, reason, said_en, said_ar):
    suggestion = suggest_profile(hardware)
    assert suggestion["reason"] == reason
    assert said_en in ep.explanation("en", suggestion) and said_ar in ep.explanation("ar", suggestion)


def test_the_page_s_words_are_the_shared_ones():
    """The guide's paragraph and Settings' suggestion and names are one copy
    of embedding_profiles' (a word changed in one place is caught)."""
    from kazma_ui.i18n.catalog.settings import TRANSLATIONS as SETTINGS
    from kazma_ui.i18n.catalog.setup import TRANSLATIONS as SETUP

    assert SETUP["setup.memory_model_explanation"] == ep.EXPLANATION
    for reason, words in ep.SUGGESTIONS.items():
        assert SETTINGS[f"settings.embedder_suggest_{reason}"] == words, reason
    for name, words in ep.NAMES.items():
        assert SETTINGS[f"settings.embedder_profile_{name}"] == words, name
    assert SETTINGS["settings.embedder_gb"] == ep.GB  # sizes with their unit, one key
    for key in ("setup.step_memory_model", "setup.memory_model_title", "setup.memory_model_keep",
                "setup.memory_model_kept"):
        assert SETUP[key]["en"] and re.search(r"[؀-ۿ]", SETUP[key]["ar"]), key
    # The paragraph's placeholders are the ones the page fills in.
    js = _text("kazma-ui/kazma_ui/static/js/memory_model.js")
    for field in re.findall(r"\{(\w+)\}", ep.EXPLANATION["en"]):
        assert f"{field}:" in js, field
    assert set(re.findall(r"\{(\w+)\}", ep.EXPLANATION["en"])) == set(re.findall(r"\{(\w+)\}", ep.EXPLANATION["ar"]))


# -- the choice (kazma setup install) --------------------------------------------------------------


class _Profiles:
    """The module as setup sees it: the real words, a stand-in machine and store."""

    def __init__(self, *, before=None, suggestion=SMALL_PC, keep_fails=None):
        self.NAMES, self.CHANGE_LATER, self.get_profile = ep.NAMES, ep.CHANGE_LATER, ep.get_profile
        self.before, self.hardware, self.keep_fails = before, suggestion, keep_fails
        self.kept: list[str] = []

    def chosen_before(self):
        if isinstance(self.before, Exception):
            raise self.before
        return self.before

    def suggest_profile(self):
        return suggest_profile(self.hardware)

    def explanation(self, lang, suggestion=None):
        return ep.explanation(lang, suggestion)

    def keep_profile(self, name):
        if self.keep_fails:
            raise self.keep_fails
        self.kept.append(name)
        return ep.get_profile(name)


def _choose(answers=(), *, requested=None, interactive=True, **kw):
    from kazma_cli.memory_model_setup import choose_for_install

    profiles = _Profiles(**kw)
    said: list[str] = []
    asked: list[str] = []
    queue = list(answers)

    def ask(question):
        asked.append(question)
        return queue.pop(0)

    choice = choose_for_install(requested, interactive=interactive, ask=ask,
                                say=lambda text, *_: said.append(text), profiles=profiles)
    return choice, said, asked, profiles


def test_a_first_install_says_the_paragraph_and_enter_takes_the_suggestion():
    choice, said, asked, _ = _choose([""])
    assert (choice.profile, choice.model, choice.needs_writing) == ("light", LIGHT, True)
    assert ep.explanation("en", suggest_profile(SMALL_PC)) in said
    assert ep.explanation("ar", suggest_profile(SMALL_PC)) in said
    assert asked == ["Memory model, Standard or Light [Light]: "]


@pytest.mark.parametrize("answer, profile", [("standard", "standard"), ("S", "standard"), ("light", "light"),
                                             ("خفيف", "light"), ("قياسي", "standard")])
def test_a_typed_answer_in_either_language_is_taken(answer, profile):
    choice, _said, _asked, _ = _choose([answer], suggestion=BIG_PC)
    assert choice.profile == profile and choice.needs_writing


def test_another_answer_is_asked_again_in_both_languages():
    choice, said, asked, _ = _choose(["medium", ""], suggestion=BIG_PC)
    assert choice.profile == "standard" and len(asked) == 2
    assert any("Type Standard or Light" in line and "اكتب قياسي أو خفيف" in line for line in said)


def test_an_install_without_questions_keeps_standard_even_on_a_small_pc_and_says_so():
    choice, said, asked, _ = _choose(interactive=False)
    assert (choice.profile, choice.needs_writing) == ("standard", True) and asked == []
    assert ep.explanation("en", suggest_profile(SMALL_PC)) in said  # the same paragraph, the Light suggestion in it
    assert any("--memory-model light" in line and "Model size" in line for line in said)


def test_the_flag_chooses_without_a_question():
    choice, said, asked, _ = _choose(requested="light", interactive=True)
    assert (choice.profile, choice.model, choice.needs_writing) == ("light", LIGHT, True)
    assert asked == [] and said == []


@pytest.mark.parametrize("why", ["setting", "variable", "memories"])
def test_a_model_chosen_before_is_kept_and_the_flag_does_not_replace_it(why):
    before = ep.ChosenBefore("standard", "BAAI/bge-m3", why)
    choice, said, asked, _ = _choose(requested="light", before=before)
    assert (choice.profile, choice.needs_writing) == ("standard", False) and asked == []
    assert any("stays Standard" in line and "was not applied" in line and "Model size" in line for line in said)
    quiet, said_quiet, asked_quiet, _ = _choose(before=before)
    assert not quiet.needs_writing and asked_quiet == [] and said_quiet == []


def test_settings_that_cannot_be_read_leave_the_model_as_it_is():
    choice, said, asked, _ = _choose([""], before=RuntimeError("store away"))
    assert not choice.needs_writing and asked == []
    assert any("could not be read" in line for line in said)


def test_keeping_writes_the_profile_and_a_failure_is_said_not_fatal():
    from kazma_cli.memory_model_setup import MemoryModelChoice, keep

    profiles, said = _Profiles(), []
    assert keep(MemoryModelChoice("light", LIGHT, True), lambda t, *_: said.append(t), profiles) is True
    assert profiles.kept == ["light"] and LIGHT in said[-1]
    assert keep(MemoryModelChoice("light", LIGHT, False), lambda *_: None, profiles) is False
    broken = _Profiles(keep_fails=OSError("disk"))
    assert keep(MemoryModelChoice("light", LIGHT, True), lambda t, *_: said.append(t), broken) is False
    assert "was not kept" in said[-1] and "Model size" in said[-1]


# -- what "chosen before" reads, and the one write -------------------------------------------------


class _Store:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.batches: list[list] = []

    def get(self, key, default=None):
        return self.values.get(key, default)

    def batch_set(self, items):
        self.batches.append(list(items))
        for key, value, _cat in items:
            self.values[key] = value


@pytest.fixture
def stand_in(monkeypatch):
    """A settings store and a count of embedded memories that are the test's."""
    import kazma_core.config_loader as cl
    import kazma_core.config_store as cs
    from kazma_core.memory import reembed

    state = {"store": _Store(), "rows": 0}
    monkeypatch.setattr(cl, "install_yaml_section", lambda *keys: {})  # not this checkout's kazma.yaml
    monkeypatch.setattr(cs, "get_config_store", lambda: state["store"])
    monkeypatch.setattr(cs, "_config_store", None, raising=False)
    monkeypatch.setattr(reembed, "embedded_rows", lambda: state["rows"])
    for var in ("KAZMA_EMBED_MODEL", "KAZMA_VECTOR_MODEL", "KAZMA_EMBED_PROVIDER", "KAZMA_EMBED_BASE_URL",
                "KAZMA_EMBED_DIM", "KAZMA_EMBED_FLEET", "KAZMA_EMBED_API_KEY", "OPENAI_API_KEY", "VOYAGE_API_KEY",
                "NVIDIA_API_KEY", "NGC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return state


def test_a_first_install_has_chosen_nothing(stand_in):
    assert ep.chosen_before() is None


def test_a_saved_model_a_variable_or_kept_memories_each_count_as_chosen(stand_in, monkeypatch):
    import kazma_core.config_store as cs

    stand_in["store"] = _Store({"embedding.model": LIGHT, "embedding.dim": 384, "embedding.provider": "local"})
    monkeypatch.setattr(cs, "_config_store", stand_in["store"], raising=False)
    got = ep.chosen_before()
    assert got is not None and (got.profile, got.model, got.why) == ("light", LIGHT, "setting")

    stand_in["store"] = _Store()
    monkeypatch.setattr(cs, "_config_store", stand_in["store"], raising=False)
    monkeypatch.setenv("KAZMA_EMBED_MODEL", "intfloat/multilingual-e5-large")
    got = ep.chosen_before()
    assert got is not None and got.why == "variable" and got.profile == ""
    monkeypatch.delenv("KAZMA_EMBED_MODEL")

    for rows in (3, None):  # memories kept, or a database that cannot be read
        stand_in["rows"] = rows
        got = ep.chosen_before()
        assert got is not None and got.why == "memories" and got.profile == "standard", rows


def test_keep_profile_is_the_page_s_own_write(stand_in):
    ep.keep_profile("light")
    (batch,) = stand_in["store"].batches
    assert dict((k, v) for k, v, _c in batch) == {
        "embedding.provider": "local", "embedding.model": LIGHT, "embedding.dim": 384, "embedding.base_url": "",
        "embedding.api_key_env": "KAZMA_EMBED_API_KEY", "embedding.revision": ""}


def test_embedded_rows_counts_memories_made_by_any_model(tmp_path, monkeypatch):
    from kazma_core import paths
    from kazma_core.memory import reembed
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    db = tmp_path / "memory.db"
    monkeypatch.setattr(paths, "primary_memory_db", lambda: str(db))
    assert reembed.embedded_rows() == 0  # no database yet
    con = sqlite3.connect(str(db))
    ensure_primary_schema(con)
    for i, vector in enumerate((struct.pack("2f", 1, 0), None, struct.pack("2f", 0, 1))):
        con.execute("INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
                    "summary_text, tier, structural_importance, created_at, embedding, embedding_model_version) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"e{i}", "default", "s", i, "hi", "ok", "", "episodic", 1, time.time(), vector, "m"))
    con.commit()
    con.close()
    assert reembed.embedded_rows() == 2


# -- kazma setup install ---------------------------------------------------------------------------


def _install(box, **kw):  # noqa: F811 -- the fixture's name
    from kazma_cli.install import install

    from tests.test_install_modes import _machine, _options

    answers = kw.pop("answers", None)
    machine = _machine(box, answers=answers or [], interactive=answers is not None)
    return install(_options(**kw), machine), machine


def test_the_install_asks_after_the_folder_and_downloads_the_chosen_model(box, capsys):  # noqa: F811
    box.profiles.suggestion = suggest_profile(SMALL_PC)
    code, machine = _install(box, answers=["", "", "", "", ""])  # mode, port, folder, memory model, go-ahead
    assert code == 0, machine.asked
    assert machine.asked[3] == "Memory model, Standard or Light [Light]: "
    assert box.profiles.kept == "light"
    assert repr(LIGHT) in box.downloaded_model and box.embedding_checked[0] == LIGHT
    out = capsys.readouterr().out
    assert ep.explanation("ar", suggest_profile(SMALL_PC)) in out
    assert "download the memory model (IBM Granite 97M, about 0.22 GB)" in (box.home / "install.log").read_text(
        encoding="utf-8")
    # A second run is not asked again and keeps it.
    code, again = _install(box, answers=[])
    assert code == 0 and again.asked == [] and box.profiles.kept == "light"


def test_yes_keeps_standard_on_a_small_pc_and_the_flag_chooses_light(box):  # noqa: F811
    box.profiles.suggestion = suggest_profile(SMALL_PC)
    _install(box, yes=True)
    assert box.profiles.kept == "standard" and repr("BAAI/bge-m3") in box.downloaded_model


def test_the_flag_with_yes_keeps_light(box):  # noqa: F811
    _install(box, yes=True, memory_model="light")
    assert box.profiles.kept == "light" and repr(LIGHT) in box.downloaded_model


def test_a_run_that_only_reads_asks_nothing_and_keeps_nothing(box):  # noqa: F811
    _install(box, answers=[""], check=True)
    assert box.profiles.kept == ""


def test_control_without_the_choice_the_install_downloaded_bge_m3_whatever_was_chosen(box, monkeypatch):  # noqa: F811
    """Negative control: the plan before 2026-12-02 downloaded bge-m3 by name."""
    from kazma_cli import install as inst
    from kazma_core.postgres_service import Step

    monkeypatch.setattr(inst, "_memory_model_step", lambda python, model, profiles=None: Step(
        "download the meaning-search model (bge-m3, about 4 GB)",
        (python, "-c", "from kazma_core.memory.embedder import download_local_model; download_local_model()")))
    _install(box, yes=True, memory_model="light")
    assert box.profiles.kept == "light" and repr(LIGHT) not in box.downloaded_model


# -- every install path offers it ------------------------------------------------------------------


def test_every_install_path_carries_the_choice():
    ps1, sh, install_py = _text("setup.ps1"), _text("setup.sh"), _text("kazma-cli/kazma_cli/install.py")
    # kazma setup install: the flag, Standard or Light only.
    assert '"--memory-model", choices=("standard", "light")' in install_py
    # setup.cmd / setup.ps1: the parameter, checked, to the administrator window, to the install.
    assert re.search(r"\[string\]\$MemoryModel\s*=", ps1)
    assert '@("standard", "light") -notcontains $MemoryModel.ToLower()' in ps1
    elevation = ps1.split("$forward = @()", 1)[1].split("Start-Process", 1)[0]
    assert "-MemoryModel" in elevation
    assert '@("--memory-model", $MemoryModel.ToLower())' in ps1
    # setup.sh: the option, checked, and the hand-over.
    assert "--memory-model) MEMORY_MODEL=" in sh and 'case "$MEMORY_MODEL" in ""|standard|light)' in sh
    assert 'INSTALL_ARGS+=(--memory-model "$MEMORY_MODEL")' in sh
    # Both scripts say, in both languages, that it is asked.
    for name, text in (("setup.ps1", ps1), ("setup.sh", sh)):
        assert "Kazma's memory model: Standard, or Light" in text and "نموذج ذاكرة كاظمه" in text, name
    # The /setup guide's step and Settings share one picker.
    guide = _text("kazma-ui/kazma_ui/templates/setup.html")
    assert 'id="setup-step-memory-model"' in guide and "{% set mm_mode = 'setup' %}" in guide
    assert "components/memory_model.html" in guide and "/static/js/memory_model.js" in guide
    settings = _text("kazma-ui/kazma_ui/templates/settings.html")
    assert "components/memory_model.html" in settings and "/static/js/memory_model.js" in settings
    card = _text("kazma-ui/kazma_ui/templates/components/memory_model.html")
    assert 'x-text="explanation()"' in card and "memoryModelPicker()" in card


def test_setup_sh_passes_the_model_through():
    """setup.sh's own parsing and hand-over run: a mixed-case Light reaches
    ``kazma setup install`` as ``--memory-model light``; another is refused."""
    from tests._bash import find_bash

    bash = find_bash()
    if bash is None:
        pytest.skip("no bash")
    sh = _text("setup.sh")
    start = sh.index('MODE=""')
    loop = sh[start:sh.index("done\n", start) + len("done\n")]
    checks = [line for line in sh.splitlines() if "MEMORY_MODEL" in line and ("tr " in line or "case " in line)]
    handover = [line for line in sh.splitlines() if '--memory-model "$MEMORY_MODEL"' in line]
    assert len(checks) == 2 and len(handover) == 1
    script = ("set -euo pipefail\n" + loop + "\n".join(checks) + "\nINSTALL_ARGS=(-m kazma_cli setup install)\n"
              + handover[0] + "\n" + 'printf "%s|" "${INSTALL_ARGS[@]}"\n')
    out = subprocess.run([bash, "-c", script, "setup.sh", "--memory-model", "Light", "-y"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout == "-m|kazma_cli|setup|install|--memory-model|light|"
    bad = subprocess.run([bash, "-c", script, "setup.sh", "--memory-model=medium"],
                         capture_output=True, text=True, timeout=30)
    assert bad.returncode == 2 and "standard or light" in bad.stdout


# -- the Windows installer's page ------------------------------------------------------------------

ISS = "scripts/windows_installer/kazma.iss"


def installer_words(iss: str) -> dict[str, str]:
    """``MemoryWords``' texts by key, as Pascal joins them ('' is one quote)."""
    body = iss.split("function MemoryWords(const Key: String): String;", 1)[1].split("\nend;", 1)[0]
    out = {}
    for key, value in re.findall(r"Key = '([^']+)' then\s+Result :=((?:\s*'(?:[^']|'')*'\s*\+?)+)", body):
        out[key] = "".join(re.findall(r"'((?:[^']|'')*)'", value)).replace("''", "'")
    return out


def installer_rule(iss: str) -> dict[str, object]:
    """The installer's suggestion: its limits, and its four reasons in order."""
    ram = re.search(r"LightBelowRamTenths\s*=\s*(\d+);", iss)
    cores = re.search(r"LightBelowCores\s*=\s*(\d+);", iss)
    rule = iss.split("function MemoryReason(", 1)[1].split("\nend;", 1)[0]
    return {"ram_tenths": int(ram.group(1)) if ram else None, "cores": int(cores.group(1)) if cores else None,
            "reasons": re.findall(r"Result := '(\w+)'", rule)}


def installer_problems(iss: str) -> list[str]:
    """What the installer's page says or decides that the Python does not."""
    problems = []
    words = installer_words(iss)
    expected = {f"explanation.{lang}": ep.EXPLANATION[lang] for lang in ("en", "ar")}
    expected |= {f"suggestion.{r}.{lang}": w[lang] for r, w in ep.SUGGESTIONS.items() for lang in ("en", "ar")}
    expected |= {f"name.{n}.{lang}": w[lang] for n, w in ep.NAMES.items() for lang in ("en", "ar")}
    expected |= {f"gb.{lang}": ep.GB[lang] for lang in ("en", "ar")}
    problems += [f"words {k}" for k, v in expected.items() if words.get(k) != v]
    std, light = ep.PROFILES["standard"], ep.PROFILES["light"]
    for placeholder, value in (("standard_label", std.label), ("light_label", light.label)):
        if f"StringChangeEx(S, '{{{placeholder}}}', '{value}', True);" not in iss:
            problems.append(f"figure {placeholder}")
    for placeholder, size in (("standard_ram", std.ram_gb), ("standard_disk", std.disk_gb),
                              ("light_ram", light.ram_gb), ("light_disk", light.disk_gb), ("need", std.ram_gb)):
        if f"StringChangeEx(S, '{{{placeholder}}}', GbText('{size:g}', Lang), True);" not in iss:
            problems.append(f"figure {placeholder}")
    rule = installer_rule(iss)
    if rule["ram_tenths"] != round(ep.LIGHT_BELOW_RAM_GB * 10):
        problems.append("ram limit")
    if rule["cores"] != ep.LIGHT_BELOW_CORES:
        problems.append("core limit")
    if rule["reasons"] != ["unknown", "low_ram", "no_gpu_few_cores", "enough"]:
        problems.append("reasons")
    return problems


def test_the_installer_s_page_says_the_shared_words_and_suggests_by_the_same_rule():
    iss = _text(ISS)
    assert installer_problems(iss) == []
    assert (ROOT / ISS).read_bytes().startswith(b"\xef\xbb\xbf")  # Inno reads the Arabic as UTF-8 only then
    # A page after the projects folder's, skipped on an upgrade, Standard when silent.
    assert "CreateMemoryPage(WorkspacePage.ID);" in iss
    assert "(PageID = MemoryPage.ID)) and KazmaEnvironmentExists()" in iss
    assert "and not WizardSilent();" in iss
    assert "+ WorkspaceArgument() +\n    MemoryModelArgument() +" in iss.replace("\r\n", "\n")
    assert "' -MemoryModel Light'" in iss and "' -MemoryModel Standard'" in iss


@pytest.mark.parametrize("change, problem", [
    (("LightBelowRamTenths = 85;", "LightBelowRamTenths = 80;"), "ram limit"),
    (("LightBelowCores = 4;", "LightBelowCores = 2;"), "core limit"),
    (("StringChangeEx(S, '{light_ram}', GbText('1.2', Lang), True);", "StringChangeEx(S, '{light_ram}', GbText('1.0', Lang), True);"),
     "figure light_ram"),
    (("and shows more unrelated ones beside them", "and shows a few unrelated ones beside them"), "words explanation.en"),
])
def test_control_an_installer_that_drifted_from_the_python_is_found(change, problem):
    iss = _text(ISS)
    assert change[0] in iss
    assert problem in installer_problems(iss.replace(change[0], change[1], 1))


# -- the 36be7d968 review ----------------------------------------------------------------------------


def test_a_working_remote_embedder_names_no_local_model_to_look_for(stand_in, monkeypatch):
    """A remote embedder chosen before has nothing in the model cache and
    nothing to download: the install looked for nv-embed-v1 there, planned
    its download and failed the meaning-search part on every run."""
    import kazma_core.config_store as cs
    from kazma_cli import install
    from kazma_core.memory import embedder

    stand_in["store"] = _Store({"embedding.provider": "openai-compatible", "embedding.model": "nvidia/nv-embed-v1",
                                "embedding.dim": 4096, "embedding.base_url": "https://embed.example.invalid/v1",
                                "embedding.api_key_env": "KAZMA_EMBED_API_KEY"})
    monkeypatch.setattr(cs, "_config_store", stand_in["store"], raising=False)
    monkeypatch.setenv("KAZMA_EMBED_API_KEY", "demo-embed-key-for-tests")
    got = ep.chosen_before()
    assert got is not None and (got.profile, got.model, got.why) == ("", "", "setting")
    assert ep.install_model() == ""

    def looked(model):
        raise AssertionError(f"looked for {model} in the model cache")

    monkeypatch.setattr(embedder, "local_model_downloaded", looked)
    assert install._embedding_model_downloaded(got.model) is True


@pytest.mark.parametrize("block, chosen", [
    ({"provider": "local", "model": LIGHT, "dim": 384}, True),
    ({"provider": "openai-compatible", "model": "nvidia/nv-embed-v1", "dim": 4096}, True),
    ({"provider": "local", "model": "BAAI/bge-m3", "dim": 1024, "base_url": "https://x.invalid"}, False),
    ({}, False),
])
def test_kazma_yaml_s_own_embedder_counts_as_chosen(stand_in, monkeypatch, block, chosen):
    """A kazma.yaml block naming another embedder than the shipped one is the
    operator's choice: -y wrote Standard to the store, which wins over the
    file (the 36be7d968 review)."""
    import kazma_core.config_loader as cl

    monkeypatch.setattr(cl, "install_yaml_section", lambda *keys: dict(block))
    got = ep.chosen_before()
    assert (got is not None and got.why == "file") is chosen, got


def _wal_db(path: Path) -> None:
    from kazma_core.memory.schema_v2 import ensure_primary_schema

    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    ensure_primary_schema(con)
    con.execute("INSERT INTO episodes (id, tenant_id, session_id, turn_number, user_text, assistant_text, "
                "summary_text, tier, structural_importance, created_at, embedding, embedding_model_version) "
                "VALUES ('e1','default','s',1,'hi','ok','','episodic',1,?,?,'m')",
                (time.time(), struct.pack("2f", 1, 0)))
    con.commit()
    con.close()  # the last close removes -wal and -shm


@pytest.mark.parametrize("read", ["embedded_rows", "rebuild_counts", "embedding_version_counts"])
def test_the_memory_reads_go_through_the_shared_reader_and_change_nothing(tmp_path, monkeypatch, read):
    """The counts run while the server is up: they open the database through
    the shared reader (the 36be7d968 review), which reads it live (the
    7845d0254 review: an immutable read tears under a per-call writer) and
    never changes the file itself."""
    import hashlib

    from kazma_core.db import sqlite_session
    from kazma_core import paths
    from kazma_core.memory import reembed

    folder = tmp_path / "memories"
    folder.mkdir()
    db = folder / "memory.db"
    _wal_db(db)
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    monkeypatch.setattr(paths, "primary_memory_db", lambda: str(db))
    opened: list[str] = []
    real = sqlite_session.connect_read_only
    monkeypatch.setattr(sqlite_session, "connect_read_only",
                        lambda path, **kw: (opened.append(str(path)), real(path, **kw))[1])
    args = ("m", 2) if read == "rebuild_counts" else ()
    result = getattr(reembed, read)(*args)
    assert result is not None and opened == [str(db)]
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


# -- the 947b806b0 review ----------------------------------------------------------------------------


_REMOTE = {"KAZMA_EMBED_PROVIDER": "openai-compatible", "KAZMA_EMBED_BASE_URL": "https://embed.example.invalid/v1",
           "KAZMA_EMBED_API_KEY": "demo-embed-key-for-tests"}


@pytest.mark.parametrize("variables, profile, model, running", [
    # A remote embedder set only by the variables: setup asked, -y kept
    # Standard and planned bge-m3's download, and the variables still won.
    (_REMOTE, "", "", "BAAI/bge-m3 at embed.example.invalid (remote)"),  # the remote default reads as remote
    ({**_REMOTE, "KAZMA_EMBED_MODEL": "text-embedding-3-large", "KAZMA_EMBED_DIM": "3072"}, "", "",
     "text-embedding-3-large at embed.example.invalid (remote)"),
    ({"KAZMA_EMBED_FLEET": "1", "OPENAI_API_KEY": "demo-openai-key-for-tests"}, "", "",
     "text-embedding-3-small at api.openai.com (remote)"),
    ({"KAZMA_EMBED_FLEET": "yes", "VOYAGE_API_KEY": "demo-voyage-key-for-tests"}, "", "",
     "voyage-3 at api.voyageai.com (remote)"),
    ({"KAZMA_EMBED_MODEL": LIGHT, "KAZMA_EMBED_DIM": "384"}, "light", LIGHT, ep.NAMES["light"]["en"]),
    ({"KAZMA_VECTOR_MODEL": "intfloat/multilingual-e5-large"}, "", "intfloat/multilingual-e5-large",
     "intfloat/multilingual-e5-large"),
    ({"KAZMA_EMBED_DIM": "768"}, "", "BAAI/bge-m3", "BAAI/bge-m3"),
])
def test_each_embedder_variable_counts_as_chosen(stand_in, monkeypatch, variables, profile, model, running):
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    got = ep.chosen_before()
    assert got is not None and (got.profile, got.model, got.why, got.named("en")) == (profile, model, "variable",
                                                                                        running), got


@pytest.mark.parametrize("variables", [
    {"KAZMA_EMBED_PROVIDER": "local"},
    {"KAZMA_EMBED_PROVIDER": "auto"},
    {"KAZMA_EMBED_DIM": "1024"},
    {"KAZMA_EMBED_BASE_URL": "https://embed.example.invalid/v1"},  # no remote provider: nothing changes
    {"KAZMA_EMBED_FLEET": "1"},  # no key: the fleet stays local
    {"KAZMA_EMBED_DIM": "abc"},  # the embedder cannot read it and runs 1024
    {"KAZMA_EMBED_DIM": "1024.0"},
])
def test_a_variable_that_changes_nothing_is_not_a_choice(stand_in, monkeypatch, variables):
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    assert ep.chosen_before() is None


def test_a_remote_choice_plans_no_local_model_download(box):  # noqa: F811
    """The meaning-search part runs because its packages are missing; with a
    remote embedder there is no local model, and the plan downloaded bge-m3."""
    box.profiles.remote = "text-embedding-3-small"
    box.embedding_model = True  # the real check: a remote embedder has no local model to find
    assert "rag" not in box.extras  # the part runs for its packages
    code, machine = _install(box, yes=True, memory_model="light")
    assert code == 0, machine.asked
    assert box.downloaded_model == ""
    assert "download the memory model" not in (box.home / "install.log").read_text(encoding="utf-8")


def test_the_download_step_reads_the_settings_and_skips_a_remote_embedder(stand_in, monkeypatch):
    """No model named by this run: the step reads the install's own (a
    remote store names none) and plans nothing; a local one is named."""
    import kazma_core.config_store as cs
    from kazma_cli import install as inst

    stand_in["store"] = _Store({"embedding.provider": "openai-compatible", "embedding.model": "nvidia/nv-embed-v1",
                                "embedding.dim": 4096, "embedding.base_url": "https://embed.example.invalid/v1"})
    monkeypatch.setattr(cs, "_config_store", stand_in["store"], raising=False)
    monkeypatch.setenv("KAZMA_EMBED_API_KEY", "demo-embed-key-for-tests")
    assert inst._memory_model_step("python", "") is None
    stand_in["store"] = _Store({"embedding.provider": "local", "embedding.model": LIGHT, "embedding.dim": 384})
    monkeypatch.setattr(cs, "_config_store", stand_in["store"], raising=False)
    step = inst._memory_model_step("python", "")
    assert step is not None and repr(LIGHT) in step.argv[-1]


def _old_memory_model_step(python: str, model: str):
    """947b806b0's ``_memory_model_step``, as it was (its rule, run below)."""
    from kazma_core.postgres_service import Step

    call = (f"download_local_model({model!r})" if model else
            "download_local_model(install_model() or DEFAULT_MODEL)")
    imports = "from kazma_core.memory.embedder import DEFAULT_MODEL, download_local_model; " \
              "from kazma_core.memory.embedding_profiles import install_model; "
    return Step("download the memory model", (python, "-c", imports + call))


def _run_step(step, monkeypatch) -> list[str]:
    """Run a planned download step's own Python, the download and the
    settings' answer (a remote embedder: "") stood in."""
    from kazma_core.memory import embedder

    downloaded: list[str] = []
    monkeypatch.setattr(embedder, "download_local_model", downloaded.append)
    monkeypatch.setattr(ep, "install_model", lambda: "")
    exec(step.argv[-1], {})  # noqa: S102 -- the step's own command, the test's stand-ins
    return downloaded


def test_control_the_old_step_downloaded_bge_m3_for_a_remote_embedder(monkeypatch):
    """Negative control: the old step, run when the model is read at run
    time, downloaded bge-m3 for a remote embedder; the step now downloads
    nothing in that case."""
    from kazma_cli import install as inst

    assert _run_step(_old_memory_model_step("python", ""), monkeypatch) == ["BAAI/bge-m3"]

    class _NotYet:  # the rag packages come in an earlier step: the model is read when the step runs
        def install_model(self):
            raise ImportError("rag packages")

    assert _run_step(inst._memory_model_step("python", "", _NotYet()), monkeypatch) == []


def test_a_remote_embedder_kept_is_named_with_its_reason_in_both_languages(stand_in, monkeypatch):
    """The embedder the variables choose, as chosen_before reads it, kept
    over --memory-model light: named in each sentence's own language."""
    for name, value in {**_REMOTE, "KAZMA_EMBED_MODEL": "nvidia/nv-embed-v1"}.items():
        monkeypatch.setenv(name, value)
    before = ep.chosen_before()
    choice, said, asked, _ = _choose(requested="light", before=before)
    assert not choice.needs_writing and asked == []
    ar = next(line for line in said if line.startswith("يبقى"))
    assert " at " not in ar and "(remote)" not in ar, ar  # the name is built in the sentence's language
    assert "nvidia/nv-embed-v1 على embed.example.invalid (عن بُعد)" in ar and "KAZMA_EMBED_*" in ar, ar
    en = next(line for line in said if line.startswith("Kazma's memory model stays"))
    assert "stays nvidia/nv-embed-v1 at embed.example.invalid (remote) (set by" in en, en


@pytest.mark.parametrize("why", ["setting", "variable", "file", "memories"])
def test_every_reason_is_said_in_both_languages(why):
    from kazma_cli.memory_model_setup import _WHY

    assert _WHY[why]["en"] and _WHY[why]["ar"] and _WHY[why]["en"] != _WHY[why]["ar"]


@pytest.mark.parametrize("block, chosen", [
    ({"provider": "auto"}, False),
    ({"provider": ""}, False),
    ({"provider": "local", "dim": "1024.0"}, False),
    ({"provider": "local", "dim": 1024.0}, False),
    ({"provider": "auto", "model": "baai/bge-m3"}, True),  # another name than the shipped one
    ({"provider": "local", "dim": "1024.5"}, False),  # the embedder's int() fails: it runs 1024
    ({"provider": "local", "dim": "abc"}, False),
    ({"provider": "local", "dim": 768}, True),
])
def test_kazma_yaml_s_shipped_embedder_in_other_words_is_not_a_choice(stand_in, monkeypatch, block, chosen):
    import kazma_core.config_loader as cl

    monkeypatch.setattr(cl, "install_yaml_section", lambda *keys: dict(block))
    got = ep.chosen_before()
    assert (got is not None and got.why == "file") is chosen, got


def test_the_guide_says_when_the_earlier_choice_could_not_be_read():
    from kazma_ui.i18n.catalog.setup import TRANSLATIONS

    words = TRANSLATIONS["setup.memory_model_unread"]
    assert "could not read" in words["en"] and "تعذّر" in words["ar"]
    component = _text("kazma-ui/kazma_ui/templates/components/memory_model.html")
    assert 'id="memory-model-unread"' in component and "setup.memory_model_unread" in component
    assert 'x-show="beforeUnread"' in component
    js = _text("kazma-ui/kazma_ui/static/js/memory_model.js")
    assert "chosen_before.why === 'unread'" in js


# -- the ea9bc5f1b review ----------------------------------------------------------------------------


def test_settings_that_cannot_be_read_download_no_model(box, capsys):  # noqa: F811
    """A Light install whose settings are briefly unreadable got model "",
    and the step read kazma.yaml's bge-m3 (4.6 GB) in its place."""
    box.profiles.unreadable = True
    _code, _machine = _install(box, yes=True)
    assert box.downloaded_model == ""
    log = (box.home / "install.log").read_text(encoding="utf-8")
    assert "download the memory model" not in log
    out = capsys.readouterr().out
    assert "The memory model is not downloaded" in out and "لم يُنزَّل نموذج الذاكرة" in out


def test_an_unread_earlier_choice_is_said_in_both_languages():
    choice, said, _asked, _ = _choose([""], before=RuntimeError("store away"))
    assert any("تعذّرت قراءة نموذج ذاكرة كاظمه" in line for line in said), said
    assert any("could not be read" in line for line in said)
    assert choice.unread and not choice.needs_writing


def test_a_remote_embedder_saved_in_settings_without_a_model_is_a_setting(stand_in, monkeypatch):
    """Settings saved a remote provider and no model: it was told "set by
    KAZMA_EMBED_* variables", which no variable did."""
    import kazma_core.config_store as cs

    stand_in["store"] = _Store({"embedding.provider": "openai-compatible",
                                "embedding.base_url": "https://embed.example.invalid/v1"})
    monkeypatch.setattr(cs, "_config_store", stand_in["store"], raising=False)
    monkeypatch.setenv("KAZMA_EMBED_API_KEY", "demo-embed-key-for-tests")
    got = ep.chosen_before()
    assert got is not None and got.why == "setting" and got.model == "", got
    assert got.named("en") == "BAAI/bge-m3 at embed.example.invalid (remote)"
    assert got.named("ar") == "BAAI/bge-m3 على embed.example.invalid (عن بُعد)"


def test_an_unreadable_size_is_said_once_per_value(monkeypatch):
    """The page reads the embedder settings on every load: a WARNING each
    time is noise (§58). Counted on the module's own logger (a test before
    this one may have switched log capture off)."""
    import uuid

    monkeypatch.setattr(ep, "_SIZES_SAID", set(), raising=False)  # none said yet, the bound far off
    said: list[tuple] = []
    monkeypatch.setattr(ep.logger, "warning", lambda *args, **_k: said.append(args))
    value = f"bad-size-{uuid.uuid4().hex[:12]}"  # within the 40 characters the log keeps
    for _ in range(3):
        assert ep._dim_used(value, "kazma.yaml") == ep.DEFAULT_DIM
    assert len([a for a in said if value in str(a)]) == 1, said


def test_the_unreadable_sizes_said_are_bounded(monkeypatch):
    import uuid

    monkeypatch.setattr(ep, "_SIZES_SAID", {(f"k{i}", "v") for i in range(ep._SIZES_KEPT)})
    said: list[tuple] = []
    monkeypatch.setattr(ep.logger, "warning", lambda *args, **_k: said.append(args))
    value = f"bad-size-{uuid.uuid4().hex[:12]}"  # within the 40 characters the log keeps
    assert ep._dim_used(value, "kazma.yaml") == ep.DEFAULT_DIM
    assert len(ep._SIZES_SAID) == ep._SIZES_KEPT and said == []
