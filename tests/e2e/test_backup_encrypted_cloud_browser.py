"""Settings -> Backup -> "Encrypted cloud copy", in a browser, reached by the
sidebar, in English and in Arabic (2026-12-05).

The owner's path to the Spaces switch-on condition (no plain copy leaves the
machine) without losing his only off-machine copy: the copy is off and says
so; switched on with no bucket it is refused in the page's words; the S3 /
Backblaze B2 card is filled in and saved (the unencrypted zip then leaves,
and the encrypted card says so); "Test the cloud copy" lists what it found
(the bucket here answers nothing: a closed local port, no network); switched
on, the card says the next backup makes the copy in the bucket; the zip's
switch -- worded "Send an unencrypted copy (a zip) after each backup" -- is
turned off, and the card says nothing leaves unencrypted. Arabic: the same,
right to left, in Arabic.

restic and the backup passphrase are this test's (restic's presence is
answered yes: the switch asks for it, and no copy is made here).

Set ``KAZMA_TEST_SHOTS`` to a folder to keep screenshots.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_ENDPOINT = "http://127.0.0.1:1"   # a closed port on this machine: the bucket answers nothing


def _shot(page, name: str) -> None:
    folder = os.environ.get("KAZMA_TEST_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(700)
        page.locator("#backup-encrypted-cloud").screenshot(path=str(Path(folder) / f"{name}.png"))


def _open_backup(page, base: str, tab_label: str) -> None:
    """Home, then Settings by the sidebar, then the Backup tab."""
    page.goto(base + "/", wait_until="domcontentloaded")
    open_pages(page)
    page.locator("a.nav-link[href='/settings']").first.click()
    page.wait_for_function("location.pathname === '/settings'", timeout=20000)
    page.locator("nav.settings-nav button.settings-tab", has_text=tab_label).click()
    page.locator("#backup-encrypted-cloud").wait_for(state="visible", timeout=20000)
    page.locator("#encrypted-cloud-state").wait_for(state="visible", timeout=20000)


def _says(page, selector: str, words: str, timeout: int = 15000) -> None:
    """Wait until *selector*'s text holds *words*, read without the isolate
    marks that keep a bucket's name in its own direction inside a sentence."""
    page.wait_for_function(
        f"((document.querySelector({json.dumps(selector)}) || {{}}).innerText || '')"
        f".replace(/[\\u2066-\\u2069]/g, '').includes({json.dumps(words)})",
        timeout=timeout)


def _switch(page, box: str, on: bool) -> None:
    """Click a switch's slider, as a person does (the box itself is hidden)."""
    if page.locator(box).is_checked() != on:
        page.locator(f"{box} + .toggle-slider").click()
    page.wait_for_function(f"document.querySelector({json.dumps(box)}).checked === {json.dumps(on)}",
                           timeout=5000)


def _fill_the_s3_card(page) -> None:
    card = page.locator(".card-nested", has=page.locator("#offsite-name-s3"))
    card.locator("#offsite-name-s3").click()
    fields = card.locator("input.form-input")
    fields.nth(0).wait_for(state="visible", timeout=10000)
    fields.nth(0).fill("demo-access-key-id")
    fields.nth(1).fill("demo-secret-key-not-real")
    fields.nth(2).fill("kazma-backup")
    fields.nth(3).fill(_ENDPOINT)
    page.locator("#offsite-save").click()


def _state(page) -> dict:
    return page.evaluate("fetch('/api/settings/backup/encrypted-cloud').then(r => r.json())")


def _keep_a_copying_proof() -> None:
    """The kept verdict of a proof that found only copies still on their way
    (what ``restore_drill.run_cloud_drill`` keeps)."""
    import time

    from kazma_core.backup.encrypted_cloud import DRILL_KEY
    from kazma_core.config_store import get_config_store

    now = time.time()
    get_config_store().set(DRILL_KEY, {
        "at": now - 60, "finished_at": now, "running": False, "verdict": "UNVERIFIED",
        "summary": "UNVERIFIED: 46/48 checks passed", "failed": [],
        "copying": ["cloud:postgres", "cloud:wal_archive"], "only_copying": True}, category="backup")


def test_the_encrypted_cloud_copy_in_a_browser(monkeypatch, tmp_path) -> None:
    from playwright.sync_api import sync_playwright

    monkeypatch.setenv("KAZMA_RESTIC_PASSWORD", "demo-passphrase-not-real")
    errors: list[str] = []
    with unified_turn_server() as h, mock.patch(
            "kazma_core.backup.restic_repo.restic_available", return_value=True):
        h: Harness
        # A vault of this test's own: the card's secret key is kept there.
        from kazma_core.security import vault as vault_mod

        monkeypatch.setenv("KAZMA_VAULT_KEY", "e" * 64)
        monkeypatch.setattr(vault_mod, "_vault", vault_mod.SecretVault(db_path=str(tmp_path / "vault.db")))
        monkeypatch.setattr(vault_mod, "_vault_init_attempted", True)
        host = h.base.split("//", 1)[1].split(":", 1)[0]
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                pg = browser.new_context(viewport={"width": 1366, "height": 900}, locale="en-US").new_page()
                pg.on("pageerror", lambda exc: errors.append(str(exc)))
                _open_backup(pg, h.base, "Backup")
                assert pg.locator("#backup-encrypted-cloud h3").inner_text() == "Encrypted cloud copy"
                _says(pg, "#encrypted-cloud-state", "Off: no encrypted copy leaves this machine.")
                _says(pg, "#encrypted-cloud-wal", "This install has no WAL archive")
                assert pg.locator("#encrypted-cloud-plain-none").is_visible()

                # Switched on with no bucket: refused in the page's words.
                _switch(pg, "#encrypted-cloud-enabled", True)
                pg.locator("#encrypted-cloud-save").click()
                pg.locator(".toast", has_text="cannot be switched on yet: the access key is not saved").first.wait_for(
                    state="visible", timeout=10000)

                # The S3 card, saved: the unencrypted zip now leaves, and both
                # sections say so in plain words.
                _fill_the_s3_card(pg)
                pg.locator("#encrypted-cloud-plain-zip").wait_for(state="visible", timeout=15000)
                assert "Send an unencrypted copy (a zip) after each backup" in pg.locator(
                    "label.toggle-row", has=pg.locator("#offsite-enabled")).inner_text()
                assert "not encrypted" in pg.get_by_role("heading", name="Offsite Backup").inner_text()
                _says(pg, "#encrypted-cloud-bucket", "Bucket: kazma-backup/kazma-restic at 127.0.0.1:1")

                pg.locator("#encrypted-cloud-test").click()
                _says(pg, "#encrypted-cloud-test-result", "Bucket: kazma-backup/kazma-restic", timeout=60000)
                _says(pg, "#encrypted-cloud-test-result", "The secret key is saved")
                _says(pg, "#encrypted-cloud-test-result", "Kazma cannot write to the bucket: The bucket did not answer")
                said = pg.locator("#encrypted-cloud-test-result").inner_text()
                assert "URLError" not in said and "WinError" not in said and "Errno" not in said, (
                    "a sentence and a reference, never the exception's own text")
                _says(pg, "#encrypted-cloud-test-result", "Keep a copy of the backup passphrase off this machine")

                # Switching on stops the WAL archive's plain copy at once, so it
                # waits for the passphrase kept off this machine and a bucket that
                # takes a write: this one does not answer.
                _says(pg, "#encrypted-cloud-passphrase-where", "The passphrase comes from KAZMA_RESTIC_PASSWORD.")
                _switch(pg, "#encrypted-cloud-enabled", True)
                pg.locator("#encrypted-cloud-save").click()
                pg.locator(".toast", has_text="you have not confirmed a copy of the backup passphrase").first.wait_for(
                    state="visible", timeout=10000)
                _switch(pg, "#encrypted-cloud-passphrase-offsite", True)
                _switch(pg, "#encrypted-cloud-enabled", True)
                pg.locator("#encrypted-cloud-save").click()
                pg.locator(".toast", has_text="Kazma cannot write to the bucket (Test the cloud copy shows why)").first.wait_for(
                    state="visible", timeout=60000)
                assert _state(pg)["enabled"] is False and _state(pg)["passphrase_offsite"] is False, "nothing saved"

                # A bucket that answers, stood in for R2 (no network here).
                with mock.patch("kazma_core.backup.restic_repo.remote_writable", return_value=(True, "")), \
                        mock.patch("kazma_core.backup.restic_repo.repo_state", return_value=("missing", "")):
                    _switch(pg, "#encrypted-cloud-passphrase-offsite", True)
                    _switch(pg, "#encrypted-cloud-enabled", True)
                    pg.locator("#encrypted-cloud-save").click()
                    _says(pg, "#encrypted-cloud-state",
                          "On: the next backup makes Kazma's encrypted copy in kazma-backup/kazma-restic.")
                _says(pg, "#encrypted-cloud-drill-state", "Not proven yet")
                assert _state(pg)["enabled"] is True and _state(pg)["passphrase_offsite"] is True

                # A proof made right after Back Up Now, while the dump and the
                # WAL archive's first copy are on their way: said as that, not
                # as a failure (2026-12-05).
                _keep_a_copying_proof()
                _open_backup(pg, h.base, "Backup")
                _says(pg, "#encrypted-cloud-drill-state", "still being copied there: the Postgres dump and "
                      "the database's WAL archive. Prove a restore again in a few minutes.")
                assert "failed" not in pg.locator("#encrypted-cloud-drill-state").inner_text()
                assert "text-error" not in (pg.locator("#encrypted-cloud-drill-state").get_attribute("class") or "")

                # The zip off: nothing leaves this machine unencrypted.
                _switch(pg, "#offsite-enabled", False)
                pg.locator("#encrypted-cloud-plain-none").wait_for(state="visible", timeout=15000)
                pg.locator("#encrypted-cloud-plain-zip").wait_for(state="hidden", timeout=10000)  # leaves on the switch
                assert _state(pg)["plain"] == {"zip": False, "wal": False, "any": False, "provider_only": False}
                from kazma_core.backup.universal import plain_copy_configured

                assert plain_copy_configured() is False
                _shot(pg, "en-nothing-plain")

                # Arabic, right to left, by the sidebar too: from the zip on and
                # the encrypted copy off again.
                pg.evaluate(
                    "fetch('/api/settings/backup/encrypted-cloud', {method: 'PUT', headers: "
                    "{'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}, "
                    "body: JSON.stringify({enabled: false})})")
                pg.evaluate(
                    "fetch('/api/settings/backup/offsite', {method: 'PUT', headers: "
                    "{'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}, "
                    "body: JSON.stringify({provider: 's3', enabled: true})})")
                ctx = browser.new_context(viewport={"width": 1366, "height": 900})
                ctx.add_cookies([{"name": "kazma-lang", "value": "ar", "domain": host, "path": "/"}])
                ar = ctx.new_page()
                ar.on("pageerror", lambda exc: errors.append(str(exc)))
                _open_backup(ar, h.base, "النسخ الاحتياطي")
                assert ar.evaluate("document.documentElement.dir") == "rtl"
                assert ar.locator("#backup-encrypted-cloud h3").inner_text() == "نسخة سحابية مشفرة"
                _says(ar, "#encrypted-cloud-state", "متوقفة: لا تغادر هذا الجهاز أي نسخة مشفرة.")
                ar.locator("#encrypted-cloud-plain-zip").wait_for(state="visible", timeout=15000)
                _says(ar, "#encrypted-cloud-plain-zip", "ما زال غير مشفر")
                assert "أرسل نسخة غير مشفرة (ملفاً مضغوطاً) بعد كل نسخة احتياطية" in ar.locator(
                    "label.toggle-row", has=ar.locator("#offsite-enabled")).inner_text()
                assert ar.locator("#encrypted-cloud-passphrase-offsite").is_checked(), "the answer is kept"
                _says(ar, "#encrypted-cloud-passphrase-where", "كلمة المرور تأتي من KAZMA_RESTIC_PASSWORD")
                with mock.patch("kazma_core.backup.restic_repo.remote_writable", return_value=(True, "")), \
                        mock.patch("kazma_core.backup.restic_repo.repo_state", return_value=("missing", "")):
                    _switch(ar, "#encrypted-cloud-enabled", True)
                    ar.locator("#encrypted-cloud-save").click()
                    _says(ar, "#encrypted-cloud-state", "مشغّلة: تنشئ النسخة الاحتياطية التالية نسخة Kazma المشفرة")
                _switch(ar, "#offsite-enabled", False)
                ar.locator("#encrypted-cloud-plain-none").wait_for(state="visible", timeout=15000)
                _says(ar, "#encrypted-cloud-plain-none", "لا يغادر هذا الجهاز أي شيء غير مشفر.")
                _says(ar, "#encrypted-cloud-drill-state", "لكن وصول نسخة قاعدة بيانات Postgres و")
                _says(ar, "#encrypted-cloud-drill-state", "أرشيف WAL لقاعدة البيانات إليها لم يكتمل بعد")
                _shot(ar, "ar-nothing-plain")
            finally:
                browser.close()
    assert errors == [], errors
