"""The two local embedding models Kazma offers by name: Standard and Light (2026-12).

The owner: setup offers "the one we are using right now, or a smaller one in
case their PC can't handle this one". A profile is a whole local
``embedding.*`` setting -- the model and its vector size -- and nothing more:

* the model's commit is the pin ``embedder._PINNED_REVISIONS`` holds for it
  (§21c: a model Kazma ships is loaded, downloaded and checked at one commit);
* choosing a profile writes the ordinary ``embedding.*`` keys through
  ``SettingsManager.save_embedder_settings`` (§35: no second copy of the
  config, and the Embedder page's custom model keeps working beside it);
* nothing here switches a model by itself. An install keeps the model it has
  until its operator chooses another, and then the memories are re-embedded
  (``reembed.rebuild_embeddings`` and the repair pass): until a memory is,
  meaning search cannot compare it and recall finds it by its words alone.

The figures are measured on the CPU, not taken from a model card
(``docs/plans/EMBEDDER_LIGHT_2026-12.md``, ``scripts/embedder_compare.py``):
``ram_gb`` is what a process holding only the model reaches at its peak,
the runtime included; ``disk_gb`` what downloading it puts on disk;
``rebuild_s_per_1000`` the seconds re-embedding a thousand memories took on
four threads of the measuring desktop (a slower PC takes longer).

:func:`suggest_profile` reads the machine: Light below
:data:`LIGHT_BELOW_RAM_GB` of memory, or with no graphics card the model can
use and fewer than :data:`LIGHT_BELOW_CORES` processor cores; Standard
otherwise. It says why in a reason code the setup paths put in words, in
English and in Arabic.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import sys
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from kazma_core.memory.embedder import DEFAULT_DIM, DEFAULT_MODEL, LIGHT_DIM, LIGHT_MODEL

logger = logging.getLogger(__name__)

__all__ = [
    "CHANGE_LATER",
    "EXPLANATION",
    "GB",
    "LIGHT_BELOW_CORES",
    "LIGHT_BELOW_RAM_GB",
    "NAMES",
    "PROFILES",
    "SUGGESTIONS",
    "ChosenBefore",
    "EmbeddingProfile",
    "Hardware",
    "chosen_before",
    "describe_profiles",
    "explanation",
    "get_profile",
    "install_model",
    "keep_profile",
    "profile_settings",
    "rebuild_seconds",
    "suggest_profile",
]


@dataclass(frozen=True)
class EmbeddingProfile:
    """One named local model: what it is and what it costs, measured."""

    name: str
    model: str
    dim: int
    ram_gb: float
    disk_gb: float
    rebuild_s_per_1000: float
    #: The model's short name, as setup and the page say it.
    label: str = ""


#: Standard first: the model every install has used, and the better one.
PROFILES: dict[str, EmbeddingProfile] = {
    "standard": EmbeddingProfile(
        name="standard", model=DEFAULT_MODEL, dim=DEFAULT_DIM,
        # 4.6 GB: the pinned pytorch_model.bin (2.3 GB) and the safetensors
        # copy transformers fetches beside it from the model's conversion
        # pull request (refs/pr/130), both on disk after the install.
        ram_gb=2.4, disk_gb=4.6, rebuild_s_per_1000=75.0, label="bge-m3",
    ),
    "light": EmbeddingProfile(
        name="light", model=LIGHT_MODEL, dim=LIGHT_DIM,
        ram_gb=1.2, disk_gb=0.22, rebuild_s_per_1000=11.0, label="IBM Granite 97M",
    ),
}

# -- what every setup path says (English and Arabic, equals) --------------------
#
# The owner (2026-12-02): setup offers Standard or Light on every install
# path with one paragraph: what each costs and loses, the suggestion for
# this machine and why, and where to change it later. ``kazma setup
# install`` says it before it asks; the /setup guide shows it from the
# catalog (``setup.memory_model_explanation`` and the Settings keys below,
# equal to these: tests/test_memory_model_setup.py); the Windows installer's
# page carries it in Pascal (the same test reads it there).

#: Each profile's name as people read it (the catalog's
#: ``settings.embedder_profile_<name>``).
NAMES: dict[str, dict[str, str]] = {
    "standard": {"en": "Standard (best quality)", "ar": "قياسي (أفضل جودة)"},
    "light": {"en": "Light (for smaller PCs)", "ar": "خفيف (للأجهزة الأصغر)"},
}

#: The paragraph. ``{suggestion}`` is one of :data:`SUGGESTIONS`, filled in,
#: last: what suits this PC is the last thing said before the question. A
#: size is filled in whole, with its unit (:data:`GB`): no number is glued
#: to a word that changes with it, in either language (tests/test_count_labels.py).
EXPLANATION: dict[str, str] = {
    "en": ("Memory model: Kazma remembers your conversations and finds what they are about with a model "
           "that runs on this computer. Standard ({standard_label}) finds the most, in English and in "
           "Arabic; it needs about {standard_ram} of RAM and a {standard_disk} download. Light "
           "({light_label}) needs about {light_ram} of RAM and a {light_disk} download, but it finds "
           "somewhat fewer memories, most of all in Arabic, and shows more unrelated ones beside them. "
           "You can change it later in Settings → Memory → Model size; the memories kept by then are "
           "redone with the new model. {suggestion}"),
    "ar": ("نموذج الذاكرة: يتذكّر كاظمه محادثاتك ويجد ما تدور حوله بنموذج يعمل على هذا الجهاز. القياسي "
           "({standard_label}) يجد أكثر، بالإنجليزية وبالعربية، ويحتاج نحو {standard_ram} من الذاكرة "
           "العشوائية (RAM) وتنزيل {standard_disk}. والخفيف ({light_label}) يحتاج نحو {light_ram} من "
           "الذاكرة العشوائية وتنزيل {light_disk}، لكنه يجد ذكريات أقل قليلًا، ولا سيما بالعربية، "
           "ويُظهر معها ذكريات لا صلة لها أكثر. يمكنك تغييره لاحقًا من الإعدادات ← الذاكرة ← حجم "
           "النموذج، وتُعاد حينها معالجة الذكريات المحفوظة بالنموذج الجديد. {suggestion}"),
}

#: A size with its unit (the catalog's ``settings.embedder_gb``).
GB: dict[str, str] = {"en": "{size} GB", "ar": "{size} غيغابايت"}

#: The suggestion, by :func:`suggest_profile`'s reason (the catalog's
#: ``settings.embedder_suggest_<reason>``): ``{name}`` the suggested
#: profile's name, ``{ram}`` this machine's memory and ``{need}``
#: Standard's (whole sizes, :data:`GB`), ``{cores}`` its processor cores.
SUGGESTIONS: dict[str, dict[str, str]] = {
    "low_ram": {
        "en": "Suggested for this PC: {name}. It has {ram} of memory, and the standard model needs about {need} of it.",
        "ar": "المقترح لهذا الجهاز: {name}. ذاكرته {ram}، والنموذج القياسي يحتاج منها نحو {need}.",
    },
    "no_gpu_few_cores": {
        "en": "Suggested for this PC: {name}. It has no graphics card the model can use, and its processor core count is {cores}, so the standard model would be slow here.",
        "ar": "المقترح لهذا الجهاز: {name}. لا بطاقة رسوميات فيه يستطيع النموذج استخدامها، وعدد أنوية معالجه {cores}، فسيكون النموذج القياسي بطيئًا عليه.",
    },
    "enough": {
        "en": "Suggested for this PC: {name}. It has {ram} of memory, enough for the standard model.",
        "ar": "المقترح لهذا الجهاز: {name}. ذاكرته {ram}، وهي تكفي النموذج القياسي.",
    },
    "unknown": {
        "en": "This PC's memory could not be read, so nothing is suggested: Standard is the default.",
        "ar": "تعذّرت قراءة ذاكرة هذا الجهاز، فلا اقتراح: القياسي هو الافتراضي.",
    },
}

#: Where the choice is changed later (the Settings page's own words).
CHANGE_LATER = {"en": "Settings → Memory → Model size", "ar": "الإعدادات ← الذاكرة ← حجم النموذج"}


def _gb(value: float, lang: str = "en") -> str:
    """A size as setup says it, with its unit: ``2.4 GB``, ``0.22 غيغابايت``."""
    return GB["ar" if lang == "ar" else "en"].format(size=f"{value:g}")


def _suggestion_words(suggestion: Mapping[str, Any], lang: str = "en") -> str:
    """:func:`suggest_profile`'s answer in words, in *lang* (``en`` / ``ar``)."""
    lang = "ar" if lang == "ar" else "en"
    template = SUGGESTIONS.get(str(suggestion.get("reason") or ""), SUGGESTIONS["unknown"])[lang]
    return template.format(
        name=NAMES.get(str(suggestion.get("profile") or ""), NAMES["standard"])[lang],
        ram=_gb(float(suggestion.get("ram_gb") or 0), lang),
        need=_gb(float(suggestion.get("standard_ram_gb") or PROFILES["standard"].ram_gb), lang),
        cores=int(suggestion.get("cpu_count") or 0))


def explanation(lang: str = "en", suggestion: Mapping[str, Any] | None = None) -> str:
    """The paragraph every setup path says, in *lang*, with the measured
    figures and the suggestion for *suggestion* (default: this machine's)."""
    lang = "ar" if lang == "ar" else "en"
    std, light = PROFILES["standard"], PROFILES["light"]
    return EXPLANATION[lang].format(
        standard_label=std.label, standard_ram=_gb(std.ram_gb, lang), standard_disk=_gb(std.disk_gb, lang),
        light_label=light.label, light_ram=_gb(light.ram_gb, lang), light_disk=_gb(light.disk_gb, lang),
        suggestion=_suggestion_words(suggestion if suggestion is not None else suggest_profile(), lang))

#: Below this much memory (in GB, as the machine reports it: an 8 GB PC
#: reports a little less) the standard model's share is too large a part.
LIGHT_BELOW_RAM_GB = 8.5
#: With no graphics card the model can use, the processor does all the work:
#: below this many cores it is slow, and Light is suggested.
LIGHT_BELOW_CORES = 4

#: The variable that names the key of a remote embedder (unused by a local
#: profile, written as the page writes it).
_KEY_ENV = "KAZMA_EMBED_API_KEY"


def get_profile(name: str) -> EmbeddingProfile:
    """The profile called *name*; ValueError for any other name."""
    profile = PROFILES.get(str(name or "").strip().lower())
    if profile is None:
        raise ValueError(f"Unknown embedding profile {name!r}: choose one of {', '.join(PROFILES)}.")
    return profile


def profile_settings(name: str) -> dict[str, Any]:
    """The ``embedding.*`` setting that profile *name* is, in the shape
    ``SettingsManager.save_embedder_settings`` takes (no revision: the pin
    of a model Kazma ships is applied wherever the model is loaded)."""
    profile = get_profile(name)
    return {
        "provider": "local",
        "model": profile.model,
        "dim": profile.dim,
        "base_url": "",
        "api_key_env": _KEY_ENV,
    }


def _profile_of(config: Mapping[str, Any]) -> str:
    """Which profile an embedding config is: ``"standard"``, ``"light"``, or
    ``""`` for a remote embedder or a model of the operator's own."""
    provider = str(config.get("provider") or "local").strip().lower()
    if provider not in ("local", ""):
        return ""
    model = str(config.get("model") or "").strip()
    try:
        dim = int(config.get("dim") or 0)
    except (TypeError, ValueError):
        return ""
    for profile in PROFILES.values():
        if profile.model == model and profile.dim == dim:
            return profile.name
    return ""


def rebuild_seconds(name: str, rows: int) -> int:
    """About how long re-embedding *rows* memories with profile *name* takes,
    on the measuring desktop (whole seconds, at least one for any row)."""
    if rows <= 0:
        return 0
    return max(1, round(get_profile(name).rebuild_s_per_1000 * rows / 1000))


@dataclass(frozen=True)
class ChosenBefore:
    """The memory model an install chose before setup ran again; setup keeps it."""

    #: ``"standard"``, ``"light"``, or ``""`` for a model of the operator's own.
    profile: str
    #: The local model the install loads; ``""`` with a remote embedder
    #: (nothing to download or look for in the model cache).
    model: str
    #: ``setting`` (saved in Settings or by an earlier setup), ``variable``
    #: (one of :data:`EMBED_VARIABLES`), ``file`` (kazma.yaml's own embedding
    #: block), or ``memories`` (memories already embedded).
    why: str
    #: The model the install runs, local or remote: what the install names
    #: when it keeps it (a remote one has no profile and no local model).
    running: str = ""
    #: A remote embedder: True, with the host it is sent to (``""`` unknown).
    remote: bool = False
    remote_host: str = ""

    def named(self, lang: str) -> str:
        """The model kept, as said in *lang* (``"en"`` / ``"ar"``): the
        profile's name, or the model, with where it runs when remote (built
        per language: the ea9bc5f1b review found English inside the Arabic
        sentence)."""
        if self.profile:
            return NAMES[self.profile][lang]
        model = self.running or self.model
        if not self.remote:
            return model
        if lang == "ar":
            return f"{model} على {self.remote_host} (عن بُعد)" if self.remote_host else f"{model} (عن بُعد)"
        return f"{model} at {self.remote_host} (remote)" if self.remote_host else f"{model} (remote)"


#: The environment variables that choose the embedder (``embedder.
#: _read_embedding_config`` and ``apply_hosted_fleet_defaults``). Each one that
#: changes what the install runs is a choice setup keeps (the 947b806b0
#: review: a remote embedder set only by variables was asked about again,
#: kept as Standard, and bge-m3 planned for download).
EMBED_VARIABLES = ("KAZMA_EMBED_MODEL", "KAZMA_VECTOR_MODEL", "KAZMA_EMBED_PROVIDER",
                   "KAZMA_EMBED_BASE_URL", "KAZMA_EMBED_DIM", "KAZMA_EMBED_FLEET")


def _dim_used(value: Any, where: str) -> int:
    """The size the embedder runs for a configured *value*: its own rule
    (``int(value)``, bge-m3's 1024 when that fails). A value it cannot read
    is no choice (the ea9bc5f1b review: ``"abc"`` counted as one while the
    embedder ran 1024); it is said in a WARNING."""
    if value is None or str(value).strip() == "":
        return DEFAULT_DIM
    try:
        return int(value)
    except (TypeError, ValueError):
        said = (where, str(value)[:40])
        with _SIZES_LOCK:  # once per value: the page asks on every load (§58)
            new = said not in _SIZES_SAID and len(_SIZES_SAID) < _SIZES_KEPT
            if new:
                _SIZES_SAID.add(said)
        if new:
            logger.warning("[embedding_profiles] %s's embedding size %r is not a whole number; the embedder "
                           "runs %d", where, said[1], DEFAULT_DIM)
        return DEFAULT_DIM


#: The unreadable sizes already said in a WARNING (``where``, value), at most
#: :data:`_SIZES_KEPT` of them; once that many were said, a new one is not
#: (the warning is about a configuration, which has few sizes).
_SIZES_SAID: set[tuple[str, str]] = set()
_SIZES_KEPT = 32
_SIZES_LOCK = threading.Lock()


def _local_provider(value: Any) -> bool:
    """Whether a provider name means the local embedder (``auto`` resolves to
    it unless the fleet switch picks a hosted one)."""
    return str(value or "").strip().lower() in ("", "local", "auto")


def _variables_choose(plan: Mapping[str, Any]) -> bool:
    """Whether the environment chooses the embedder the install runs: a model,
    a provider other than the local one, a size other than bge-m3's, or a
    base URL or the fleet switch that made the embedder remote."""
    env = os.environ
    if any((env.get(name) or "").strip() for name in ("KAZMA_EMBED_MODEL", "KAZMA_VECTOR_MODEL")):
        return True
    if not _local_provider(env.get("KAZMA_EMBED_PROVIDER")):
        return True
    dim = (env.get("KAZMA_EMBED_DIM") or "").strip()
    if dim and _dim_used(dim, "KAZMA_EMBED_DIM") != DEFAULT_DIM:
        return True
    remote = plan.get("kind") == "remote"
    fleet = (env.get("KAZMA_EMBED_FLEET") or "").strip().lower() in ("1", "true", "on", "yes")
    return remote and (bool((env.get("KAZMA_EMBED_BASE_URL") or "").strip()) or fleet)


def chosen_before() -> ChosenBefore | None:
    """The model this install chose already, or None on a first install.

    Chosen means: a model saved in Settings or by an earlier setup, an
    embedder the environment chooses (:data:`EMBED_VARIABLES`: a model, a
    remote provider or base URL, a size, the fleet switch), a working remote
    embedder from anywhere, a kazma.yaml embedding block other than the
    shipped one (the store would win over the operator's file), or memories
    already embedded (they were made by the model the install runs, and
    another would have to redo them: setup never switches by itself). A
    memory database that cannot be read counts as holding memories. The
    model is the local one the install loads, ``""`` with a working remote
    embedder (the 36be7d968 review: a remote model was looked for in the
    model cache and planned for download). Blocking (settings and a
    read-only database read); raises OSError or RuntimeError when the
    settings cannot be read.
    """
    from kazma_core.config_store import get_config_store
    from kazma_core.memory import embedder
    from kazma_core.memory.reembed import embedded_rows

    store = get_config_store()
    # A model saved, or a provider other than the local one (a remote
    # embedder saved in Settings with no model of its own).
    stored = bool(str(store.get("embedding.model") or "").strip()) or not _local_provider(
        store.get("embedding.provider"))
    # Decided from the plan the install runs, as the embedder decides it.
    plan = embedder._plan_embedder(embedder._read_embedding_config())
    local = plan["kind"] == "local"
    if _variables_choose(plan):
        why = "variable"
    elif stored:
        why = "setting"
    elif _yaml_names_its_own():
        why = "file"
    elif not local:
        why = "setting"  # remote with nothing above naming it: what Settings saved
    else:
        rows = embedded_rows()
        why = "memories" if rows is None or rows > 0 else ""
    if not why:
        return None
    running = {"provider": "local" if local else "remote", "model": plan["model"], "dim": plan["dim"]}
    return ChosenBefore(_profile_of(running), str(plan["model"]) if local else "", why,
                        running=str(plan["model"]), remote=not local,
                        remote_host="" if local else _remote_host(plan))


def _remote_host(plan: Mapping[str, Any]) -> str:
    """The host a remote embedder is sent to, so a remote default
    (``BAAI/bge-m3`` with no model given) never reads as the local model
    (the ea9bc5f1b review). Only the host: a base URL may carry a path or a
    key."""
    from urllib.parse import urlsplit

    try:
        return urlsplit(str(plan.get("base_url") or "")).hostname or ""
    except ValueError:
        return ""


def _yaml_names_its_own() -> bool:
    """Whether kazma.yaml's ``memory.embedding`` block names another embedder
    than the one Kazma ships with (a local bge-m3 of 1024 numbers)."""
    from kazma_core.config_loader import install_yaml_section

    block = install_yaml_section("memory", "embedding") or {}
    if not _local_provider(block.get("provider")):
        return True
    model = str(block.get("model") or DEFAULT_MODEL).strip()
    dim = _dim_used(block.get("dim"), "kazma.yaml")
    return (model, dim) != (DEFAULT_MODEL, DEFAULT_DIM)


def install_model() -> str:
    """The local model this install's server loads, the one its
    meaning-search part downloads; ``""`` with a remote embedder configured.
    Blocking (a settings read). Settings that cannot be read leave
    kazma.yaml's and the variables' model, said in a WARNING."""
    from kazma_core.config_store import get_config_store
    from kazma_core.memory import embedder

    try:
        get_config_store()  # the embedder reads the store only once it is open
    except (OSError, RuntimeError):
        logger.warning("[embedding_profiles] the settings could not be read; the model is kazma.yaml's",
                       exc_info=True)
    plan = embedder._plan_embedder(embedder._read_embedding_config())
    return str(plan["model"]) if plan["kind"] == "local" else ""


def keep_profile(name: str) -> EmbeddingProfile:
    """Keep profile *name* as this install's memory model: the ordinary
    ``embedding.*`` keys in one write (``settings_manager.write_embedder_settings``,
    the Embedder page's own). It applies at Kazma's next start. Blocking."""
    from kazma_core.config_store import get_config_store
    from kazma_core.settings_manager import write_embedder_settings

    profile = get_profile(name)
    write_embedder_settings(get_config_store(), {"profile": profile.name})
    return profile


@dataclass(frozen=True)
class Hardware:
    """What the suggestion reads: total memory, cores, and whether the
    embedder can run on a graphics card (None when it could not be told)."""

    ram_gb: float
    cpu_count: int
    gpu: bool | None


def _usable_gpu() -> bool | None:
    """Whether the embedding model would run on a graphics card here.

    Never imports torch (seconds, and half a gigabyte, for a question asked
    at setup): it asks torch only when the process has it already. Without
    it: Apple silicon's GPU serves sentence-transformers; on Linux PyPI's torch
    is built for NVIDIA cards, so a driver (``nvidia-smi``) means one is used;
    on Windows PyPI's torch is the CPU build, so a card there does not help.
    """
    torch = sys.modules.get("torch")
    if torch is not None:
        try:
            if torch.cuda.is_available():
                return True
            mps = getattr(getattr(torch, "backends", None), "mps", None)
            return bool(mps is not None and mps.is_available())
        except (RuntimeError, AttributeError, OSError):  # a torch that cannot answer: "not known"
            logger.debug("[embedding_profiles] torch could not say whether a GPU is there", exc_info=True)
            return None
    if sys.platform == "darwin":
        return platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform.startswith("linux"):
        return shutil.which("nvidia-smi") is not None
    return False


def _detect_hardware() -> Hardware:
    """This machine's memory, cores and usable GPU (no model, no network)."""
    ram_gb = 0.0
    try:
        import psutil

        ram_gb = psutil.virtual_memory().total / 1024**3
    except (ImportError, OSError, AttributeError):  # an unknown size suggests nothing from memory
        logger.warning("[embedding_profiles] the machine's memory could not be read", exc_info=True)
    return Hardware(ram_gb=round(ram_gb, 1), cpu_count=int(os.cpu_count() or 0), gpu=_usable_gpu())


def suggest_profile(hardware: Hardware | None = None) -> dict[str, Any]:
    """The profile to suggest for *hardware* (default: this machine), and why.

    ``reason`` is a code the setup paths put in words:

    * ``low_ram`` -- less than :data:`LIGHT_BELOW_RAM_GB` of memory;
    * ``no_gpu_few_cores`` -- no usable graphics card and fewer than
      :data:`LIGHT_BELOW_CORES` cores;
    * ``enough`` -- neither: the standard model fits;
    * ``unknown`` -- the memory could not be read: Standard, the default.
    """
    hw = hardware or _detect_hardware()
    if hw.ram_gb <= 0:
        choice, reason = "standard", "unknown"
    elif hw.ram_gb < LIGHT_BELOW_RAM_GB:
        choice, reason = "light", "low_ram"
    elif not hw.gpu and 0 < hw.cpu_count < LIGHT_BELOW_CORES:
        choice, reason = "light", "no_gpu_few_cores"
    else:
        choice, reason = "standard", "enough"
    return {"profile": choice, "reason": reason, **asdict(hw),
            "standard_ram_gb": PROFILES["standard"].ram_gb}


def _running_config(active: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """``embedder.get_embedder_status()["active"]`` as a config :func:`_profile_of`
    reads: the model this process runs, local or remote. None before one is built."""
    if not active or not active.get("model"):
        return None
    local = str(active.get("class") or "") == "LocalSentenceTransformerEmbedder"
    return {"provider": "local" if local else "remote", "model": active.get("model"), "dim": active.get("dim")}


def describe_profiles(config: Mapping[str, Any], rows: Mapping[str, int | None] | None = None, *,
                      active: Mapping[str, Any] | None = None,
                      downloaded: Mapping[str, bool] | None = None) -> list[dict[str, Any]]:
    """Each profile for the Embedder page: its model and measured costs, and

    * ``current``: the one this server runs now (*active*, from
      ``get_embedder_status``); the saved one before an embedder is built.
      A size saved but waiting for the restart is not "in use" (2026-12
      review: the page said it was);
    * ``saved``: the one the settings name, when that is not the one running;
    * ``rebuild_rows``: how many memories moving to it re-embeds (*rows*,
      from ``reembed.rebuild_counts``; None when unknown), and
      ``rebuild_s`` about how long on the measuring desktop;
    * ``downloaded``: whether its model is on disk already (None: not asked).
    """
    running = _profile_of(_running_config(active) or config)
    saved = _profile_of(config)
    out = []
    for profile in PROFILES.values():
        entry = asdict(profile)
        entry["current"] = profile.name == running
        entry["saved"] = profile.name == saved and saved != running
        count = (rows or {}).get(profile.name)
        entry["rebuild_rows"] = count
        entry["rebuild_s"] = rebuild_seconds(profile.name, count) if count is not None else None
        entry["downloaded"] = (downloaded or {}).get(profile.name)
        out.append(entry)
    return out
