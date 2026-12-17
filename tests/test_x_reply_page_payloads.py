"""Settings -> X never sends a body the server refuses (2026-12-17).

The owner's Save came back 422 -- shown as "[object Object],[object Object]".
``ReplyConfigBody`` (kazma_ui/x_reply_api.py) holds strict models: a job
review (``jobs.Review``: a chosen job, every limit ``draft`` or
``qualified``), approved notes (``editorial.Note``: a title, text and two
dates within a year) and subjects (``SubjectBody``: an evidence age that is
a whole number). The page could send a job limit with no job chosen, a note
with an emptied date or no text, an emptied evidence age.

Here the page's own script (settings_integrations.js, under node) loads the
settings as the server answers them, makes one edit per editable control,
and presses Save. Every body it sends must validate against
``ReplyConfigBody``; for an edit the server would refuse it must send
nothing and say why, in words. The control: the same edits validated as the
page used to send them are refused by the model.

The server's own answer to a body it cannot read is checked too: the
problems in plain words, the page's wording of the same list identical.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[1]
JS = REPO / "kazma-ui" / "kazma_ui" / "static" / "js"
JOBS = ["personal", "brand", "support", "community", "research", "official", "custom"]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

#: The server's GET /api/x/reply, as the owner's install answered it: mode
#: auto saved, no job chosen, every limit "draft", one subject, one note.
ANSWER = {
    "ok": True, "settings_revision": 4, "enabled": True, "mode": "auto",
    "ai": {"selection": "global", "provider": "", "model": ""}, "ai_options": [], "ai_roles": ["draft", "check"],
    "auto_qualification_hold": "", "auto_qualification_hold_code": "evaluation_missing",
    "summoners": ["owner"], "trigger": "", "max_replies_per_day": 5, "max_replies_per_target_per_day": 1,
    "cooldown_per_thread_s": 3600, "min_target_followers": 500, "poll_interval_s": 600,
    "summoner_policy": "allowlist", "allow_emoji_mood": True, "stance_check": True, "unmatched": "skip",
    "use_knowledge": False, "knowledge_library": "", "open_thread_marker": "", "close_thread_marker": "",
    "drafting_references": ["what-is-kazma.md"], "post_length": "full", "reply_style": {"slang": "none"},
    "editorial": {"account": "123", "notes": [{"id": "n1", "kind": "fact", "title": "Hours", "text": "Open 9-5.",
                                               "day": "2026-12-01", "through": "2026-12-31", "digest": "a" * 64}]},
    "jobs": {"account": "123", "active": "", "revision": 0, "limits": {job: "draft" for job in JOBS}, "rebind": False},
    "subjects": [{"schema_version": 2, "revision": 1, "id": "harbor", "target": "Harbor", "match": ["harbor"],
                  "view": "Open daily.", "mood": "professional", "side": "informative", "register": "",
                  "hard_lines": [], "examples": [], "aliases": [], "exclusions": [], "scope": "", "exceptions": [],
                  "allowed_moods": [], "allow_draft": True, "allow_auto": False, "evidence_policy": "required",
                  "evidence_max_age_days": 30, "required_checks": ["context", "target", "stance", "evidence", "safety"],
                  "counterexamples": [], "owner": "", "change_reason": "", "reply_style": {}, "libraries": []}],
    "live_reason_code": "auto_held", "live_reason_values": {"hold": "evaluation_missing"},
}

#: One edit per editable control: (name, JavaScript run on the page ``p``).
SENDABLE = {
    "unchanged": "",
    "enable and draft": "p.xReply.enabled = true; p.xReply.mode = 'draft';",
    "off": "p.xReply.enabled = false; p.xReply.mode = 'off';",
    "trusted handles": "p.xReplySummonersText = '@one, two';",
    "who": "p.xReply.summoner_policy = 'anyone';",
    "trigger and markers": "p.xReply.trigger = '#ask'; p.xReply.open_thread_marker = '[';"
                           " p.xReply.close_thread_marker = ']';",
    "caps typed": "p.xReply.max_replies_per_day = '7'; p.xReply.max_replies_per_target_per_day = '';"
                  " p.xReply.cooldown_per_thread_s = 60; p.xReply.min_target_followers = '0';"
                  " p.xReply.poll_interval_s = '';",
    "switches": "p.xReply.allow_emoji_mood = false; p.xReply.stance_check = false; p.xReply.unmatched = 'voice';"
                " p.xReply.use_knowledge = true; p.xReply.knowledge_library = 'kb1';",
    "references": "p.xReplyReferencesText = 'notes/a.md\\nnotes/b.md';",
    "post length": "p.xReply.post_length = 'short';",
    "voice": "p.xReply.reply_style = { language: 'ar', dialect: 'kw', length: 'short', slang: 'natural' };",
    "model": "p.xReply.ai = { selection: 'specific', provider: 'deepseek', model: 'deepseek-chat', local_only: true };"
             " p.xReplyRoleBindings.check = { selection: 'specific', provider: 'deepseek', model: 'deepseek-chat' };",
    "new subject": "p.xReplyAddSubject(); p.xReplySetTarget(p.xReply.subjects[1], 'Port');"
                   " p.xReply.subjects[1].view = 'It opens at nine.'; p.xReply.subjects[1].evidence_max_age_days = 90;"
                   " p.xReply.subjects[1].allow_auto = true;",
    "subject tones": "p.xReply.subjects[0].allowed_moods = ['friendly']; p.xReply.subjects[0]._matchText = 'harbor, port';",
    "job chosen": "p.xReply.mode = 'draft'; p.xJobActive = 'support'; p.xJobLimits.support = 'qualified';",
    "new note": "p.xAddEditorial(); Object.assign(p.xEditorial[1], { title: '  Release ', text: 'Version 2 ships. ' });",
    "note dates": "p.xEditorial[0].day = '2026-12-10'; p.xEditorial[0].through = '2027-12-09';",
    "note removed": "p.xEditorial.splice(0, 1);",
}

#: Edits the server refuses: the page sends nothing and says why.
REFUSED = {
    "job limit with no job": "p.xReply.mode = 'draft'; p.xJobLimits.support = 'qualified';",
    "note start emptied": "p.xEditorial[0].day = '';",
    "note end emptied": "p.xEditorial[0].through = '';",
    "note added empty": "p.xAddEditorial();",
    "note ends before it starts": "p.xEditorial[0].through = '2026-11-30';",
    "note longer than a year": "p.xEditorial[0].through = '2028-01-01';",
    "evidence age emptied": "p.xReply.subjects[0].evidence_max_age_days = '';",
    "evidence age a fraction": "p.xReply.subjects[0].evidence_max_age_days = 1.5;",
}

_RUNNER = r"""
'use strict';
const path = require('path');
const fs = require('fs');
const vm = require('vm');
global.window = globalThis;
global.t = key => key;
// The catalog's key stands for its words: the test reads which check spoke.
global.kazmaT = key => key;
global.KAZMA_LANG = 'en';
global.showToast = () => {};
global.kazmaConfirm = async () => true;
global.kazmaRandomId = (() => { let n = 0; return () => 'note-' + (++n); })();
global.location = { href: 'http://kazma.test/settings?tab=x' };
global.history = { state: null, replaceState() {} };
for (const name of ['error_words.js', 'settings_integrations.js']) {
  const file = path.join(process.argv[2], name);
  vm.runInThisContext(fs.readFileSync(file, 'utf8'), { filename: file });
}
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
(async () => {
  const out = {};
  for (const [name, edit] of Object.entries(cases.edits)) {
    const p = Object.assign({ xReply: { subjects: [], ai: { selection: 'global' }, reply_style: {} },
      xReplyRoleBindings: {}, xReplyOpen: null, xStatus: { verified_account_id: '123' },
      xSetupStep: '', xSetupJob: 'custom', xJobActive: '', xJobLimits: {}, xJobBaseline: '',
      xEditorial: [], xEditorialBaseline: '[]', xEditorialAccount: '', xReplyProblems: [], xReplyWarnings: [],
      xReplyPreview: { result: null }, $nextTick() {} }, global.KazmaSettingsMixins.integrations());
    p._fetch = async () => JSON.parse(JSON.stringify(cases.answer));
    p._loadList = async () => {};
    await p.loadXReply();
    let sent = null;
    global.fetch = async (url, init) => {
      sent = JSON.parse(init.body);
      return { ok: true, status: 200, json: async () => Object.assign(JSON.parse(JSON.stringify(cases.answer)),
        { settings_revision: 5, warnings: [] }) };
    };
    new Function('p', edit)(p);
    await p.saveXReply();
    out[name] = { sent, problems: Array.from(p.xReplyProblems) };
  }
  process.stdout.write(JSON.stringify(out));
})().catch(error => { console.error(error); process.exit(1); });
"""


def _run(edits: dict[str, str], tmp_path: Path) -> dict[str, dict]:
    """Each edit on a freshly loaded page, then Save: the body sent, or None."""
    runner = tmp_path / "x_reply_payloads.js"
    runner.write_text(_RUNNER, encoding="utf-8")
    run = subprocess.run(
        ["node", str(runner), str(JS)], input=json.dumps({"answer": ANSWER, "edits": edits}),
        capture_output=True, text=True, encoding="utf-8", check=False, cwd=REPO, timeout=120,
    )
    assert run.returncode == 0, run.stderr[-3000:]
    return json.loads(run.stdout)


def _refusal(body: dict) -> list[tuple]:
    from kazma_ui.x_reply_api import ReplyConfigBody

    try:
        ReplyConfigBody.model_validate(body)
    except ValidationError as exc:
        return [(err["loc"], err["type"]) for err in exc.errors()]
    return []


def test_every_body_the_page_sends_is_one_the_server_reads(tmp_path):
    results = _run(SENDABLE, tmp_path)
    for name, result in results.items():
        assert result["sent"] is not None, (name, result["problems"])
        assert not result["problems"], (name, result["problems"])
        assert _refusal(result["sent"]) == [], name
    # The edits reached the body (the test is not reading an unchanged form).
    sent = {name: result["sent"] for name, result in results.items()}
    assert sent["unchanged"].get("job_review") is None and sent["unchanged"].get("editorial_review") is None
    assert sent["job chosen"]["job_review"]["active"] == "support"
    assert sent["job chosen"]["job_review"]["limits"]["support"] == "qualified"
    notes = sent["new note"]["editorial_review"]["notes"]
    assert notes[1]["title"] == "Release" and notes[1]["text"] == "Version 2 ships."
    assert all(set(note) == {"id", "kind", "title", "text", "day", "through"} for note in notes)
    assert sent["new subject"]["subjects"][1]["evidence_max_age_days"] == 90
    assert sent["model"]["ai"]["roles"]["check"]["model"] == "deepseek-chat"


def test_a_body_the_server_refuses_is_never_sent_and_is_said(tmp_path):
    results = _run(REFUSED, tmp_path)
    for name, result in results.items():
        assert result["sent"] is None, (name, _refusal(result["sent"]))
        assert result["problems"], name
        assert all(isinstance(line, str) and "[object" not in line for line in result["problems"]), name
    said = {name: " ".join(result["problems"]) for name, result in results.items()}
    assert "settings.xt.job_choose_first" in said["job limit with no job"]
    assert "x_studio.note_needs_dates" in said["note start emptied"]
    assert "x_studio.note_needs_title" in said["note added empty"]
    assert "x_studio.note_needs_text" in said["note added empty"]
    assert "x_studio.note_dates_range" in said["note ends before it starts"]
    assert "settings.xt.subject_age_invalid" in said["evidence age emptied"]


def test_control_the_shapes_the_page_used_to_send_are_refused():
    """Negative control: each refused edit, sent as the page used to build
    it, fails ReplyConfigBody -- so the test above guards a real refusal."""
    limits = {job: "draft" for job in JOBS}
    note = {"id": "n1", "kind": "fact", "title": "Hours", "text": "Open 9-5.", "day": "2026-12-01",
            "through": "2026-12-31"}
    subject = dict(ANSWER["subjects"][0])

    def review(**change):
        return {"editorial_review": {"account": "123", "approved": True, "notes": [{**note, **change}]}}

    assert _refusal({"job_review": {"account": "123", "approved": True, "active": "",
                                    "limits": {**limits, "support": "qualified"}}})
    assert _refusal(review(day=""))
    assert _refusal(review(through=""))
    assert _refusal(review(title="", text=""))
    assert _refusal(review(through="2026-11-30"))
    assert _refusal(review(through="2028-01-01"))
    assert _refusal(review(title="  Release "))
    assert _refusal({"subjects": [{**subject, "evidence_max_age_days": ""}]})
    assert _refusal({"subjects": [{**subject, "evidence_max_age_days": 1.5}]})


_WORDER = r"""
'use strict';
const fs = require('fs');
const vm = require('vm');
const { file, catalog, detail } = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = {};
for (const lang of ['en', 'ar']) {
  const page = { KAZMA_LANG: lang };
  page.window = page;
  page.tOr = (key, fallback) => (catalog[key] ? catalog[key][lang] || catalog[key].en : fallback);
  page.kazmaT = (key, fallback, vars) => {
    let text = page.tOr(key, fallback);
    for (const k in vars || {}) text = text.split('{' + k + '}').join(String(vars[k]));
    return text;
  };
  vm.createContext(page);
  vm.runInContext(fs.readFileSync(file, 'utf8'), page, { filename: file });
  out[lang] = Array.from(page.kazmaErrorLines({ error: 'Fix these first.', detail }));
}
process.stdout.write(JSON.stringify(out));
"""


def test_the_servers_refusal_reads_in_words_as_the_page_words_it(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui.i18n import TRANSLATIONS
    from kazma_ui.x_reply_api import protected_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(protected_router)
    body = {"expected_revision": 4, "mode": "draft",
            "job_review": {"account": "123", "approved": True, "active": "", "limits": {j: "draft" for j in JOBS}},
            "editorial_review": {"account": "123", "approved": True, "notes": [
                {"id": "n1", "kind": "fact", "title": "", "text": "secret-looking text", "day": "", "through": "2026-12-31"}]},
            "subjects": [{**ANSWER["subjects"][0], "evidence_max_age_days": ""}]}
    with TestClient(app) as client:
        answer = client.put("/api/x/reply", headers={"X-Requested-With": "XMLHttpRequest"}, json=body)
    assert answer.status_code == 422
    data = answer.json()
    assert data["ok"] is False and data["code"] == "invalid_request" and data["error"] == "Fix these first."
    assert data["problems"] == [
        "Active reply job: must be one of the offered choices",
        "Approved note 1 › Title: cannot be empty",
        "Approved note 1 › Publication date: is not in the expected format",
        "Subject 1 › Maximum evidence age (days): must be a whole number",
    ]
    # The values posted are never answered back.
    assert "secret-looking" not in answer.text
    assert all(set(item) <= {"loc", "type", "msg", "ctx"} for item in data["detail"])
    # The page words the same list the same way, and in Arabic in Arabic.
    runner = tmp_path / "worder.js"
    runner.write_text(_WORDER, encoding="utf-8")
    catalog = {key: value for key, value in TRANSLATIONS.items() if key.startswith("common.answer.")}
    run = subprocess.run(["node", str(runner)], input=json.dumps({
        "file": str(JS / "error_words.js"), "catalog": catalog, "detail": data["detail"]}),
        capture_output=True, text=True, encoding="utf-8", check=False, timeout=60)
    assert run.returncode == 0, run.stderr[-3000:]
    worded = json.loads(run.stdout)
    assert worded["en"] == data["problems"]
    assert len(worded["ar"]) == 4 and worded["ar"][0] == "مهمة الردّ النشطة: يجب أن يكون أحد الخيارات المتاحة"
    assert not any(ch.isascii() and ch.isalpha() for line in worded["ar"] for ch in line), worded["ar"]


def test_control_fastapis_own_answer_is_the_list_the_page_showed_as_objects():
    """Negative control: without the route class the answer's `detail` is
    a list of objects, what the page printed as "[object Object]"."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui.x_reply_api import ReplyConfigBody

    app = FastAPI()

    @app.put("/plain")
    def plain(body: ReplyConfigBody) -> dict:
        return {"ok": True}

    with TestClient(app) as client:
        answer = client.put("/plain", json={"job_review": {"account": "123", "approved": True, "active": "",
                                                            "limits": {j: "draft" for j in JOBS}}})
    assert answer.status_code == 422
    assert isinstance(answer.json()["detail"][0], dict) and "problems" not in answer.json()
