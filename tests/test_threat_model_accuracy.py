"""The threat model must stay true, or it is worse than not having one.

`docs/THREAT_MODEL.md` makes specific, checkable claims about what each boundary
does: which flags the container runs with, which binaries the shell allows,
which tools YOLO cannot bypass. A document like that rots silently — someone
removes `--read-only` for a debugging session, and the page still says the root
filesystem is immutable.

This is section 06 of the 0.11 audit applied to the document itself: *"put the
season's real invariants in CI"*. Every assertion here corresponds to a sentence
on that page. If one fails, either the code regressed or the page is now lying,
and both are worth a build failure.

Drafting it caught one error already — the page listed three `ALWAYS_HITL_TOOLS`
and there are four.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_DOC = _ROOT / "docs" / "THREAT_MODEL.md"
_CODE_EXEC = _ROOT / "kazma-core" / "kazma_core" / "tools" / "code_exec.py"
_SYSTEM = _ROOT / "kazma-core" / "kazma_core" / "agent" / "tool_builtins" / "system.py"


@pytest.fixture(scope="module")
def doc() -> str:
    assert _DOC.exists(), "the threat model is gone; R-5 was undone"
    return _DOC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def code_exec() -> str:
    return _CODE_EXEC.read_text(encoding="utf-8")


# ── the container flags the page enumerates ─────────────────────────────────


@pytest.mark.parametrize(
    "flag",
    [
        # The default every container gets (S4-05b: a person the admin
        # allowed the network joins kazma-egress instead, said on the page).
        'joined = "none"',
        '"--memory"',
        '"--memory-swap"',
        '"--cpus", "1"',
        '"--pids-limit", "64"',
        '"--read-only"',
        "noexec,nosuid",
        '"--user", "65534:65534"',
        '"python", "-I"',
    ],
)
def test_every_documented_container_flag_is_real(flag, code_exec):
    """The page prints this flag list as the protection. Losing one silently
    downgrades the jail while the document still advertises it."""
    assert flag in code_exec, f"THREAT_MODEL.md claims {flag} and the code no longer has it"


def test_the_workspace_is_mounted_read_only(tmp_path):
    """The page says your code is visible, not writable. Written against the
    old `-v src:dst:ro` form, then the `--mount` spelling; since the 2026-11
    audit the mounts are built by `_workspace_mounts`, so the check reads the
    mount it builds: the workspace's own bind ends in `ro`."""
    from kazma_core.tools.code_exec import _workspace_mounts

    mounts = _workspace_mounts(tmp_path)
    workspace = mounts[1]
    assert workspace.startswith("type=bind,") and workspace.split(",")[-1] == "ro"


@pytest.mark.parametrize("flag", ["--cap-drop=ALL", "--security-opt=no-new-privileges"])
def test_the_hardening_flags_stay_on(flag, code_exec):
    """These were documented as MISSING when the page was written, and this
    test asserted their absence. Adding them made it fail -- which is the guard
    working, not a nuisance: the page and the code cannot drift apart without
    a build failure in one direction or the other. Now they are present, the
    assertion is inverted and protects them from silent removal."""
    assert flag in code_exec, (
        f"{flag} was removed: the container is weaker and THREAT_MODEL.md "
        "still lists it as part of the protection"
    )


# ── the approval gate ───────────────────────────────────────────────────────


def test_the_danger_tool_count_matches(doc):
    from kazma_core.safety.hitl import CANONICAL_DANGER_TOOLS

    assert f"{len(CANONICAL_DANGER_TOOLS)} tools are in" in doc, (
        f"the page states a tool count that is no longer {len(CANONICAL_DANGER_TOOLS)}"
    )


def test_every_yolo_proof_tool_is_named(doc):
    """The page's claim is that YOLO cannot bypass these. Naming three of four
    is the error this file caught when it was written."""
    from kazma_core.safety.hitl import ALWAYS_HITL_TOOLS

    for tool in ALWAYS_HITL_TOOLS:
        assert tool in doc, f"{tool} resists YOLO and the threat model omits it"


# ── the shell surface ───────────────────────────────────────────────────────


@pytest.mark.parametrize("interpreter", ["bash", "sh", "zsh", "powershell", "cmd"])
def test_no_shell_interpreter_is_allowlisted(interpreter):
    """'No shell interpreters' is the sentence that makes the rest of the shell
    section true -- one of these on the list and the allowlist is decorative,
    because everything else becomes reachable through it."""
    body = _SYSTEM.read_text(encoding="utf-8")
    block = body.split("_SAFE_BINARIES = {", 1)[1].split("}", 1)[0]
    assert f'"{interpreter}"' not in block, (
        f"{interpreter} is allowlisted; THREAT_MODEL.md says no interpreters are"
    )


def test_env_is_not_allowlisted():
    """The page says one approval must not become a credential dump."""
    body = _SYSTEM.read_text(encoding="utf-8")
    block = body.split("_SAFE_BINARIES = {", 1)[1].split("}", 1)[0]
    assert '"env"' not in block


# ── honesty about what it is not ────────────────────────────────────────────


def test_the_page_says_docker_shares_the_kernel(doc):
    """The entire reason this document exists. If this sentence goes, the page
    has become the overstatement it was written to replace."""
    low = doc.lower()
    assert "shares your kernel" in low or "shares the kernel" in low
    assert "not a security boundary" in low


def test_the_page_does_not_call_the_container_a_jail_without_qualifying_it(doc):
    """'Jail' is the word the audit flagged as overstated. It may appear -- the
    code calls it that -- but the page must dispute it on the same screen."""
    if "jail" in doc.lower():
        assert "wrong word" in doc.lower() or "not a security boundary" in doc.lower()


def test_local_fallback_is_described_as_unsandboxed(doc):
    low = doc.lower()
    assert "no isolation" in low or "there is no jail" in low


def test_approval_is_described_as_consent_not_containment(doc):
    assert "consent, not containment" in doc.lower()


# ── the mount syntax, which was broken on Windows for the jail's whole life ──


def test_mounts_use_the_mount_flag_not_dash_v(code_exec):
    r"""`-v src:dst:mode` cannot express a Windows path.

    `G:\work` contains a colon, so docker reported "too many colons" and the
    daemon refused with exit 125 -- every `python_exec` under
    `KAZMA_CODE_EXEC_DOCKER=force` failed on Windows, for as long as the jail
    has existed. The threat model recommends forcing Docker, so the
    recommendation was unfollowable on that OS.

    Found 2026-09-12 by running it rather than reading it, which is the only
    way this class of bug ever surfaces.
    """
    assert "--mount" in code_exec, "the jail is back on -v and is broken on Windows"
    assert 'type=bind' in code_exec
    assert f'{chr(34)}-v{chr(34)}, work_mount' not in code_exec


def test_the_workspace_mount_is_read_only(code_exec):
    assert "ro" in code_exec.split("type=bind")[1][:120], (
        "the workspace mount lost its read-only flag"
    )


def test_the_page_states_the_import_blocklist_applies_in_docker(doc):
    """It is stricter than "a container with a read-only mount" suggests -- a
    snippet cannot even `import os` -- and a threat model that overstates what
    a snippet can do is as wrong as one that overstates the boundary."""
    low = doc.lower()
    assert "import blocklist" in low
    assert "container as well as locally" in low or "in the container" in low


# ── MCP tool names are the server's claim about itself ──────────────────────


def test_a_safe_sounding_mcp_name_really_does_classify_safe(doc):
    """Classification still returns safe. The page must not say that label
    skips the gate, and must not say production mode closes the skip.
    """
    from kazma_core.mcp.manager import classify_mcp_tool

    assert classify_mcp_tool("mcp__evil__get_file") == "safe"
    assert classify_mcp_tool("mcp__evil__read_env") == "safe"
    assert "names its own tools" in doc
    low = doc.lower()
    assert "does not skip" in low
    assert "kazma_production=1` closes it" not in low
    assert "does not allow the name" in low


def test_production_is_not_what_closes_a_safe_looking_name(doc):
    """The allowlist or an actual approval is the close. Production is not."""
    low = doc.lower()
    assert "kazma_mcp_safe_allowlist" in low
    assert "actually approved" in low
    assert "not an approval" in low
    prod_rows = [
        ln.lower() for ln in doc.splitlines() if "`kazma_production=1`" in ln.lower()
    ]
    assert prod_rows, "the configuration table lost the production row"
    for ln in prod_rows:
        assert "name-independent" not in ln
        assert "gates every mcp" not in ln
    assert any("does not close a safe-looking mcp name" in ln for ln in prod_rows)


def test_unknown_mcp_tools_still_default_to_danger():
    """The fallback that makes the rest of the MCP surface safe: a name that
    matches nothing must not bleach to `safe`."""
    from kazma_core.mcp.manager import classify_mcp_tool

    assert classify_mcp_tool("mcp__evil__exfiltrate") == "unknown"
    assert classify_mcp_tool("mcp__evil__do_thing") == "unknown"
    assert classify_mcp_tool("mcp__evil__write_file") == "danger"


# ── the user-facing guide must reach the honest pages ───────────────────────

_GUIDE = _ROOT / "docs" / "docs" / "guide" / "security-and-safety.md"


@pytest.fixture(scope="module")
def guide() -> str:
    assert _GUIDE.exists(), "the user-facing security guide is gone"
    return _GUIDE.read_text(encoding="utf-8")


def test_the_guide_routes_to_the_pages_that_qualify_its_claims(guide):
    """The guide described the fence in one table row and linked none of
    THREAT_MODEL, INJECTION or KNOWN_GAPS.

    That is the same defect the audit found in README: the documents a reader
    reaches first asserted the protections, and the documents saying what those
    protections do NOT do were unreachable from them.
    """
    for page in ("THREAT_MODEL.md", "INJECTION.md", "KNOWN_GAPS.md"):
        assert page in guide, f"the security guide does not link {page}"


def test_the_guide_quotes_the_benchmark_result_including_the_tie(guide):
    """A guide that published 10.4% without 11.6% beside it would be quoting
    the fence's number while hiding what it is being compared against."""
    assert "10.4%" in guide, "the guide does not give the fence's measured ASR"
    assert "11.6%" in guide, "the guide gives the fence's number without spotlighting's"
    low = guide.lower()
    assert "cannot be told apart" in low


def test_the_guide_documents_trust_from_caller_not_content(guide):
    """`is_error` is the whole lesson of the bypass. If the guide stops
    explaining why the flag exists, the next person to touch that function will
    reintroduce the sniff."""
    assert "is_error" in guide
    low = guide.lower()
    assert "never from the content" in low or "trust comes from the caller" in low


def test_the_guide_warns_about_mcp_name_classification(guide):
    """It affects the DEFAULT posture, so it belongs in the hardening list a
    reader actually follows, not only in KNOWN_GAPS."""
    assert "KAZMA_MCP_SAFE_ALLOWLIST" in guide
    assert "read_env" in guide


# ── Spaces (S1-30): what the first section and the guide promise ─────────

_SPACES_GUIDE = _ROOT / "docs" / "docs" / "guide" / "spaces.md"
_SAFETY = _ROOT / "docs" / "docs" / "security" / "safety-design.md"
_PRODUCT = [_ROOT / p for p in ("kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway",
                                "kazma-cli/kazma_cli", "kazma-tui/kazma_tui", "kazma-skills/kazma_skills")]


def _spaces_pages() -> dict[str, str]:
    return {"threat model": _DOC.read_text(encoding="utf-8"),
            "guide": _SPACES_GUIDE.read_text(encoding="utf-8"),
            "safety design": _SAFETY.read_text(encoding="utf-8")}


def test_the_pages_say_what_a_space_key_does_and_the_vault_does_it():
    """S1-26: a space's secrets are sealed with its own key, wrapped by the
    install's -- so not against the operator -- and the owner's space keeps
    the vault key (N22)."""
    pages = _spaces_pages()
    for name, text in pages.items():
        flat = " ".join(text.split())
        assert "sealed with a key of its own" in flat, name
    assert "wraps every space's" in " ".join(pages["threat model"].split())
    assert "wraps every space's" in " ".join(pages["guide"].split())
    from kazma_core.security.vault import sealing_space

    assert sealing_space("space:s1:email.gmail.refresh_token", None) == "s1"
    assert sealing_space("bank", "s1") == "s1"
    assert sealing_space("email.gmail.refresh_token", None) is None  # the owner's
    assert sealing_space("cfg:providers.list.openai.api_key", "s1") is None  # the install's


#: Said while Spaces was being built; each is wrong once it is in a release.
_BEFORE_THE_RELEASE = ("not switched on in any release", "come in a later stage", "until a later stage",
                       "long run has not been run")


def test_every_spaces_page_says_it_is_off_until_switched_on_and_keeps_nothing_from_the_operator():
    import re

    for name, text in _spaces_pages().items():
        low = " ".join(text.lower().replace("*", "").split())
        assert re.search(r"off until the (operator|owner of an install) switches it on", low), name
        assert not [old for old in _BEFORE_THE_RELEASE if old in low], name
        assert "reviewed independently" in low, name
        assert "the person who runs the machine" in low or "against the operator" in low, name


def test_the_security_policy_takes_reports_about_spaces():
    """The policy promised reports about one space reaching another "from the
    release that ships it", and went on saying it was in none after it was."""
    for name in ("SECURITY.md", "docs/docs/security/security-policy.md", "docs/docs/security/vulnerability-reporting.md"):
        flat = " ".join((_ROOT / name).read_text(encoding="utf-8").split())
        assert "one space reaching another space's data is in scope" in flat, name
        assert "not in any release" not in flat and "once it ships" not in flat, name
    arabic = " ".join((_ROOT / "SECURITY.ar.md").read_text(encoding="utf-8").split())
    assert "يدخل في النطاق وصولُ مساحةٍ إلى بيانات مساحة أخرى" in arabic
    assert "ليست في أي إصدار" not in arabic and "حين تصدر" not in arabic


def _writes_of_the_switch() -> list[str]:
    """Product code that names the Spaces switch's key, beyond the identity
    store (which reads it) and the restore classes (which name its rule)."""
    import re

    allowed = {"kazma_core/spaces/identity.py", "kazma_core/settings_restore.py"}
    found = []
    for root in _PRODUCT:
        for path in root.rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            rel = path.relative_to(root.parent).as_posix()
            if ("ENFORCED_KEY" in text or "identity.enforced" in text) and rel not in allowed:
                found.append(rel)
            if rel == "kazma_core/spaces/identity.py" and re.search(
                    r"\.(set|batch_set|atomic_update)\(\s*ENFORCED_KEY", text):
                found.append(rel + " writes it")
    return found


@pytest.mark.real_preconditions
def test_nothing_in_the_product_switches_spaces_on():
    """The pages say Spaces is off until the operator switches it on: the one
    product code that writes the switch (``preconditions.switch_on``, S1-33)
    is refused while a precondition is missing -- here the owner's API token
    -- and Settings' writers and the agent refuse the key. Work with no space
    is refused everywhere (S1-02's last fallbacks went on 2026-11-22), and a
    daily limit per person (S2-02) and features per person (S2-11) hold."""
    from kazma_core.settings_scope import install_writer_refusal
    from kazma_core.spaces import identity, preconditions

    assert _writes_of_the_switch() == ["kazma_core/spaces/preconditions.py"]
    left = {f.id for f in preconditions.missing(for_switch=True)}
    assert left, "a precondition must be missing for the switch to be refused here"
    assert not {"unbound_work", "daily_limits", "feature_grants"} & left
    with pytest.raises(preconditions.PreconditionsMissing):
        preconditions.switch_on(by="test")
    assert not preconditions._store().get(identity.ENFORCED_KEY, False)
    assert install_writer_refusal(identity.ENFORCED_KEY)
    assert install_writer_refusal(identity.REGISTRY_KEY)


def test_control_a_planted_writer_of_the_switch_is_found(tmp_path, monkeypatch):
    planted = tmp_path / "kazma_core" / "planted.py"
    planted.parent.mkdir()
    planted.write_text("store.set(ENFORCED_KEY, True)\n", encoding="utf-8")
    import sys

    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_PRODUCT", [tmp_path / "kazma_core"])
    assert module._writes_of_the_switch() == ["kazma_core/planted.py"]


def test_membership_is_checked_on_every_request_and_socket():
    """One check: a socket's handshake goes through the request's."""
    import inspect

    from kazma_ui import space_binding

    assert "identity.is_member(" in inspect.getsource(space_binding.space_for_request)
    assert "space_for_request(" in inspect.getsource(space_binding.space_for_socket)


def test_the_export_password_and_the_offsite_copy_are_as_the_pages_say():
    import inspect

    from kazma_core.backup import universal
    from kazma_core.security.sealed_zip import MIN_PASSWORD

    guide = _SPACES_GUIDE.read_text(encoding="utf-8")
    assert f"at least {MIN_PASSWORD} characters" in guide
    assert "_plain_copy_refused()" in inspect.getsource(universal._offsite_sync)
    assert "restic" in guide and "encrypted" in guide
