"""Gate: no step for ClamAV's daemon can fail an install.

The daemon only makes an upload's scan fast; clamscan scans without it. CI's
fresh Linux install of 12 Dec 2026 waited three times 300 s for a clamd that
was still waiting on its signatures, then failed the whole install and said
"documents are not scanned for malware" while they were scanned. Every step
that sets up, starts or waits for the daemon is ``Step.optional`` (tried
once; a failure is a note; the install goes on), and ``optional`` is kept
for those steps alone, so it can never hide a real failure.

The steps are enumerated from the real planner (``system_deps.install_plan``)
for every package manager, every combination of what the daemon lacks, and
the scanner working, unsure and missing. The runners' side is behavioural:
``tests/test_setup_system.py::test_a_daemon_that_never_answers_does_not_fail_setup``
and ``tests/test_install_modes.py::test_a_clamd_still_loading_never_fails_express``.
"""

from __future__ import annotations

from itertools import combinations

from kazma_core import system_deps as sd
from kazma_core.postgres_service import Platform, Step

PLATFORMS = (Platform("windows", "winget"), Platform("debian", "apt"), Platform("linux", "apt"),
             Platform("fedora", "dnf"), Platform("macos", "brew"))
DAEMON_GAPS = ("clamd config", "clamd service", "clamd stopped")
SCANNER_GAPS = ("freshclam config", "signatures", "freshclam schedule", "refresh failing", "scan fails")


def _scanner_package(step: Step) -> bool:
    """The step installs ClamAV itself (its package may bring the daemon
    with it): never optional, the scanner is what scans."""
    return any(table.get("malware") and table["malware"][0] in step.argv for table in sd.PACKAGES.values()) \
        or "Cisco.ClamAV" in step.argv


def is_daemon_step(step: Step) -> bool:
    if step.action.startswith("clamav:clamd"):
        return True
    if _scanner_package(step):
        return False
    return any("clamd" in arg.lower() or "clamav-daemon" in arg.lower() for arg in map(str, step.argv))


def violations(steps: list[Step]) -> list[str]:
    bad = []
    for step in steps:
        if is_daemon_step(step) and not step.optional:
            bad.append(f"a daemon step that can fail the install: {step.title} ({step.printable()})")
        if step.optional and not is_daemon_step(step):
            bad.append(f"optional, but not a daemon step (it would hide a failure): {step.title}")
    return bad


def _every_plan() -> list[Step]:
    steps: list[Step] = []
    gaps = [list(c) for n in range(len(DAEMON_GAPS) + 1) for c in combinations(DAEMON_GAPS, n)]
    for platform in PLATFORMS:
        steps += sd.install_plan(platform, [sd.DepState("malware", False, "not installed", ["clamav"])])
        for daemon in gaps:
            for scanner in ([], list(SCANNER_GAPS)):
                for ok in (True, None, False):
                    missing = scanner + daemon if ok is False else daemon
                    steps += sd.install_plan(platform, [sd.DepState("malware", ok, "x", missing)])
    return steps


def test_every_daemon_step_is_optional_and_only_those():
    steps = _every_plan()
    assert any(is_daemon_step(s) for s in steps), "the enumeration reaches the daemon's steps"
    assert any(s.action == "clamav:clamd-wait" for s in steps)
    assert any(not is_daemon_step(s) and s.dep == "malware" for s in steps), "and the scanner's own"
    assert violations(steps) == []


def test_a_working_scanner_without_its_daemon_still_gets_the_daemon_planned():
    """The scanner in place no longer hides the daemon from setup: its steps
    are planned from ``missing`` whatever ``ok`` says (macOS: none)."""
    for platform in PLATFORMS:
        steps = sd.install_plan(platform, [sd.DepState("malware", True, "x", ["clamd stopped"])])
        assert bool(steps) is (platform.os != "macos"), platform
        assert all(s.optional for s in steps)


def test_control_a_planted_required_daemon_step_is_caught():
    planted = [Step("start clamd now", ("sc", "start", "clamd"), dep="malware"),
               Step("wait", action="clamav:clamd-wait", dep="malware")]
    assert len(violations(planted)) == 2


def test_control_optional_cannot_hide_another_failure():
    planted = [Step("download the malware signatures now (freshclam)", action="clamav:refresh", dep="malware",
                    optional=True),
               Step("install ClamAV", ("sudo", "apt-get", "install", "-y", "clamav", "clamav-daemon"),
                    dep="malware", optional=True)]
    assert len(violations(planted)) == 2
