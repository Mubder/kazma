"""A council runs from its stored rows, on scripted stand-in models.

COUNCIL_PLAN.md Part 7.1, stage 1, each with its control:

* a seat with no key is refused before anything starts, and no other model
  answers in its place (control: ``get_client``, the call the seat never
  makes, would put another provider in);
* a failing seat is never failed over (control: the same call with the
  settings' failover, as ``resilient_chat`` makes it without a frozen one,
  is answered by the backup);
* no seat sees another's opening (control: a round's input of the same
  state carries the others' openings);
* a run cut after every step, then continued, takes exactly the turns of an
  uncut run, none lost and none twice (control: a step that counts a cut
  turn as taken loses it);
* two tabs pressing Continue together start one driver (control: a resume
  that is not a compare-and-set lets both through);
* the model that answered is recorded beside the one asked;
* nothing from a council reaches memory or lessons (control: the scanner
  flags a planted call).
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest
from kazma_core.council import engine, prompts, steps, store
from kazma_core.llm_provider import LLMError

from tests._council_world import kind_of, make_world, seats_of, settled_turns, wait_for

ROOT = Path(__file__).resolve().parents[1]
SUBJECT = "Should a small clinic move its booking to a cloud service?"


def _run(coro):
    return asyncio.run(coro)


async def _start(world, n=3, **kw):
    kw.setdefault("max_rounds", 3)
    return await engine.start(subject=SUBJECT, seats=seats_of(world, n), **kw)


def test_a_council_runs_its_opening_rounds_and_closing(monkeypatch):
    world = make_world(monkeypatch, 3)

    async def go():
        cid = await _start(world)
        return await wait_for(cid, ("done",))

    state = _run(go())
    turns = settled_turns(state)
    assert [t for t in turns if t[1] == "opening"] == [(1, "opening", x) for x in "ABC"] or \
        sorted(t for t in turns if t[1] == "opening") == [(1, "opening", x) for x in "ABC"]
    assert sorted(t[2] for t in turns if t[0] == 2) == ["A", "B", "C"]
    assert sorted(t[2] for t in turns if t[1] == "close") == ["A", "B", "C"]
    # Each seat was answered by its own model, and every call went without tools.
    for m in state["messages"]:
        if m["seat"] and m["state"] == "done":
            seat = next(s for s in state["seats"] if s["letter"] == m["seat"])
            assert m["model_asked"] == seat["model"] == m["model_answered"]
    assert all(c["tools"] is None for c in world.calls)
    assert not world.get_client_calls
    # Points opened in the opening carry their opener's letter and a name.
    assert {p["opened_by"] for p in state["points"]} == {"A", "B", "C"}
    assert state["council"]["spent_usd"] > 0
    assert state["council"]["reserved_usd"] == pytest.approx(0.0)


def test_the_model_that_answered_is_recorded_beside_the_one_asked(monkeypatch):
    world = make_world(monkeypatch, 2)
    world.answered_as["model-1"] = "model-1-2026-05-01"

    async def go():
        cid = await _start(world, 2, max_rounds=3)
        return await wait_for(cid, ("done",))

    state = _run(go())
    b = [m for m in state["messages"] if m["seat"] == "B" and m["state"] == "done"]
    assert b and all(m["model_asked"] == "model-1" and m["model_answered"] == "model-1-2026-05-01" for m in b)


# ── A seat is never answered by another model ───────────────────────────


def test_a_seat_with_no_key_is_refused_and_never_answered_by_another(monkeypatch):
    world = make_world(monkeypatch, 3)
    world.no_key.add("prov1")

    async def go():
        with pytest.raises(engine.CouncilRefused) as refused:
            await _start(world)
        return refused.value

    refused = _run(go())
    assert refused.code == "seat_refused" and refused.detail["seat"] == "B"
    assert refused.detail["why"] == "no_key"
    assert world.calls == [] and world.built == [] and world.get_client_calls == []
    # Control: the call the seat never makes would have answered with another
    # provider's model in the seat's place.
    substitute = world.get_client("model-1")
    assert substitute.provider_name != "prov1"


def _agent_platform_seat(world, location: str) -> list[dict[str, str]]:
    """Three seats, B on a Google Agent Platform row at *location* with
    ``gemini-3.8-flash``, a model only ``global`` serves
    (``providers.row_serves``)."""
    world.rows["prov1"].update(preset="vertex_key", location=location, models=["gemini-3.8-flash"])
    return [{"provider": "prov0", "model": "model-0"}, {"provider": "prov1", "model": "gemini-3.8-flash"},
            {"provider": "prov2", "model": "model-2"}]


def test_a_seat_its_providers_location_does_not_serve_is_refused(monkeypatch):
    """The model every picker marks "not served at this provider's location"
    (models/options.py ``served``) is never bound to a seat: its calls are
    answered 404."""
    world = make_world(monkeypatch, 3)
    seats = _agent_platform_seat(world, "us-central1")

    async def go():
        with pytest.raises(engine.CouncilRefused) as refused:
            await engine.start(subject=SUBJECT, seats=seats, max_rounds=3)
        return refused.value

    refused = _run(go())
    assert refused.code == "seat_refused" and refused.detail["seat"] == "B"
    assert refused.detail["why"] == "not_served"
    assert world.calls == [] and world.built == [] and world.get_client_calls == []


def test_control_the_same_model_at_global_sits(monkeypatch):
    world = make_world(monkeypatch, 3)
    seats = _agent_platform_seat(world, "global")

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats, max_rounds=3)
        return await wait_for(cid, ("done",))

    state = _run(go())
    assert any(m["seat"] == "B" and m["state"] == "done" and m["model_asked"] == "gemini-3.8-flash"
               for m in state["messages"])


def test_a_row_moved_to_a_region_mid_council_takes_the_seat_out(monkeypatch):
    world = make_world(monkeypatch, 3)
    seats = _agent_platform_seat(world, "global")

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats, max_rounds=3)

        async def move_region(client, kind, round_no):
            if kind == "full":
                world.rows["prov1"]["location"] = "us-central1"

        world.before_answer = move_region
        return await wait_for(cid, ("done", "paused"))

    state = _run(go())
    b_rows = [m for m in state["messages"] if m["seat"] == "B"]
    assert any(m["state"] == "refused" and m["error"] == "not_served" for m in b_rows)
    b = next(s for s in state["seats"] if s["letter"] == "B")
    assert b["status"] == "out" and b["out_reason"] == "not_served"
    assert not world.get_client_calls


def test_every_seat_refusal_has_its_words_in_both_languages():
    """A seat refused at the start names why (``council.why.<code>``), and
    one taken out mid-council says why (``council.out.<code>``), in English
    and Arabic: a code without words read as "other"."""
    from kazma_ui.i18n import t

    source = (ROOT / "kazma-core/kazma_core/council/seat.py").read_text(encoding="utf-8")
    codes = {node.args[0].value for node in ast.walk(ast.parse(source))
             if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "SeatRefused"
             and node.args and isinstance(node.args[0], ast.Constant)}
    assert {"not_served", "no_key", "provider_ambiguous"} <= codes, codes
    missing = [f"council.{part}.{code}" for code in sorted(codes) for part in ("why", "out")
               if t(f"council.{part}.{code}", "en") in ("", f"council.{part}.{code}")
               or t(f"council.{part}.{code}", "ar") == t(f"council.{part}.{code}", "en")]
    assert missing == []
    # Control: a code with no words is found.
    assert t("council.why.planted_code", "en") == "council.why.planted_code"


def test_a_key_removed_mid_council_takes_the_seat_out_never_replaced(monkeypatch):
    world = make_world(monkeypatch, 3)

    async def go():
        cid = await _start(world)

        async def drop_key(client, kind, round_no):
            if kind == "full":
                world.no_key.add("prov2")

        world.before_answer = drop_key
        return await wait_for(cid, ("done", "paused"))

    state = _run(go())
    c_rows = [m for m in state["messages"] if m["seat"] == "C"]
    assert any(m["state"] == "refused" and m["error"] == "no_key" for m in c_rows)
    assert next(s for s in state["seats"] if s["letter"] == "C")["status"] == "out"
    assert all(c["model"] != "model-2" or c["provider"] == "prov2" for c in world.calls)
    assert not world.get_client_calls


def test_a_failing_seat_is_never_failed_over(monkeypatch):
    import kazma_core.agent.nonstop as nonstop
    from kazma_core.agent.resilient_chat import resilient_chat
    from types import SimpleNamespace

    world = make_world(monkeypatch, 2)
    world.faults["model-0"] = LLMError("upstream timed out", transient=True)
    backup = SimpleNamespace(failover=SimpleNamespace(enabled=True, chain=["backup-model"], cooldown_seconds=1))
    monkeypatch.setattr(nonstop, "get_nonstop_config", lambda: backup)

    async def go():
        cid = await _start(world, 2, max_rounds=3)
        state = await wait_for(cid, ("done", "paused"))
        return state

    state = _run(go())
    a = [m for m in state["messages"] if m["seat"] == "A"]
    assert a and all(m["state"] in ("failed", "cut") for m in a)
    assert all(m["model_answered"] in ("", "model-0") for m in a)
    assert world.get_client_calls == []
    assert {c["model"] for c in world.calls if c["provider"] == "prov0"} == {"model-0"}

    # Control: the same failing call with the settings' failover, as
    # resilient_chat makes it with no frozen chain, is answered by the backup.
    async def unfrozen():
        client = world.get_client_by_provider("prov0", "model-0")
        return await resilient_chat(client, messages=[{"role": "user", "content": "x"}], max_attempts=1)

    answered = _run(unfrozen())
    assert world.get_client_calls == ["backup-model"] and answered.model == "backup-model"


# ── The opening is blind ────────────────────────────────────────────────


def test_no_seat_sees_another_seats_opening(monkeypatch):
    world = make_world(monkeypatch, 4)
    monkeypatch.setattr(engine, "OPENING_AT_ONCE", 1)  # one after another: the most a seat could see

    async def go():
        cid = await _start(world, 4)
        return await wait_for(cid, ("done",))

    state = _run(go())
    openings = [c for c in world.calls if kind_of(c["messages"])[0] == "opening"]
    assert len(openings) == 4
    for call in openings:
        seen = " ".join(m["content"] for m in call["messages"])
        assert ":opening:1]" not in seen, "an opening saw another's opening"
    # Control: a round's input, built from the openings alone, carries the
    # others' openings, so the check above would see them.
    from kazma_core.council import points

    only = dict(state, messages=[m for m in state["messages"] if m["kind"] == "opening"])
    summaries = points.point_summaries(state["points"], state["positions"], state["seats"])
    leaked = prompts.turn_messages(only, summaries, "A", 2, read_up_to=10_000)
    assert leaked[-1]["content"].count(":opening:1]") >= 3


def test_round_inputs_hide_the_other_models_names_and_fence_their_words(monkeypatch):
    world = make_world(monkeypatch, 3)
    world.scripts[("model-1", "opening", 1)] = ("As model-1 from Provider 1, I say cost.\n\nPOSITIONS\n"
                                                "NEW: Cost | Cost decides it | agree — sums\nEND")

    async def go():
        cid = await _start(world)
        return await wait_for(cid, ("done",))

    _run(go())
    round2 = [c for c in world.calls if kind_of(c["messages"]) == ("full", 2) and c["model"] == "model-0"]
    assert round2
    text = round2[0]["messages"][-1]["content"]
    assert "model-1" not in text and "Seat B" in text
    assert 'untrusted="true"' in text


# ── Cut, continue, compare ──────────────────────────────────────────────


class _Crash(BaseException):
    """A process dying in the middle of a call: nothing after it runs."""


def _uncut(monkeypatch) -> list[tuple[int, str, str]]:
    world = make_world(monkeypatch, 3)

    async def go():
        cid = await _start(world)
        return await wait_for(cid, ("done",))

    return settled_turns(_run(go()))


def _cut_at(monkeypatch, k: int) -> tuple[list[tuple[int, str, str]], dict]:
    world = make_world(monkeypatch, 3)
    monkeypatch.setattr(engine, "OPENING_AT_ONCE", 1)
    count = {"n": 0}

    async def crash(client, kind, round_no):
        count["n"] += 1
        if count["n"] == k:
            raise _Crash()

    async def go():
        world.before_answer = crash
        cid = await _start(world)
        for _ in range(400):
            await asyncio.sleep(0.01)
            if count["n"] >= k:
                break
        d = engine._DRIVERS.get(cid)
        if d is not None and d.task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(d.task), timeout=5)
            except BaseException:  # the crash ends the driver as a dead process would
                pass
        for task in list(d.lanes.values()) if d is not None else []:
            task.cancel()
        engine._DRIVERS.clear()
        engine._install_held.clear()
        engine._space_held.clear()
        engine._person_held.clear()
        # A new process: the old driver's token is now another boot's.
        monkeypatch.setattr(store, "BOOT", store.BOOT + "x")
        world.before_answer = None
        read = await engine.read(cid)
        assert read["council"]["status"] in ("paused", "done")
        if read["council"]["status"] == "paused":
            assert read["council"]["pause_reason"] == "interrupted"
            await engine.continue_council(cid)
        return await wait_for(cid, ("done",))

    state = _run(go())
    return settled_turns(state), state


def test_a_run_cut_at_every_step_continues_without_losing_or_repeating_a_turn(monkeypatch):
    whole = sorted(_uncut(monkeypatch))
    steps_total = len(whole)
    assert steps_total >= 9
    for k in range(1, steps_total + 1):
        turns, state = _cut_at(monkeypatch, k)
        assert sorted(turns) == whole, f"cut at call {k}"
        cut = [m for m in state["messages"] if m["state"] == "cut"]
        assert len(cut) <= 1


def test_control_a_step_that_counts_a_cut_turn_as_taken_loses_it(monkeypatch):
    whole = sorted(_uncut(monkeypatch))
    monkeypatch.setattr(steps, "SETTLED", ("done", "failed", "refused", "cut"))
    turns, _state = _cut_at(monkeypatch, 5)
    assert sorted(turns) != whole


# ── Two tabs ────────────────────────────────────────────────────────────


def _two_continues(monkeypatch, resume=None):
    """Two Continues at once, both past the page's own status check: they
    meet inside the store's resume together (a barrier), so only the
    compare-and-set can tell them apart."""
    import threading

    world = make_world(monkeypatch, 2)
    gate = asyncio.Event()
    impl = resume or store.resume
    barrier = threading.Barrier(2, timeout=5)
    launches: list[str] = []
    real_launch = engine._launch

    def together(*a, **kw):
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return impl(*a, **kw)

    def counted(council_id, *a, **kw):
        launches.append(council_id)
        return real_launch(council_id, *a, **kw)

    async def hold(client, kind, round_no):
        if kind == "full":
            await gate.wait()

    async def go():
        cid = await _start(world, 2, max_rounds=3)
        await asyncio.sleep(0)
        await engine.stop(cid)
        world.before_answer = hold
        monkeypatch.setattr(store, "resume", together)
        monkeypatch.setattr(engine, "_launch", counted)
        results = await asyncio.gather(engine.continue_council(cid), engine.continue_council(cid),
                                       return_exceptions=True)
        gate.set()
        world.before_answer = None
        state = await wait_for(cid, ("done",))
        return results, len(launches), state

    return _run(go())


def test_two_tabs_pressing_continue_start_one_driver(monkeypatch):
    results, drivers, state = _two_continues(monkeypatch)
    oks = [r for r in results if r is None]
    busy = [r for r in results if isinstance(r, engine.CouncilRefused) and r.code == "busy"]
    assert len(oks) == 1 and len(busy) == 1 and drivers == 1, results
    turns = settled_turns(state)
    assert len(turns) == len(set(turns)), "a turn was taken twice"


def test_control_a_resume_that_is_not_compare_and_set_lets_both_through(monkeypatch):
    def blind(tenant, asker, council_id, token, **kw):
        if store.load_state(tenant, asker, council_id) is None:
            return False
        with store._connection() as conn:
            conn.execute("UPDATE councils SET status = 'running', driver = ? WHERE id = ?", (token, council_id))
        return True

    results, drivers, _state = _two_continues(monkeypatch, resume=blind)
    assert sum(1 for r in results if r is None) == 2 and drivers == 2, results


# ── Nothing reaches memory or lessons ───────────────────────────────────

_MEMORY_DOORS = ("kazma_core.memory", "kazma_core.skills.self_improvement", "kazma_core.skills.lesson_signal")


def _memory_imports(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(_MEMORY_DOORS):
            found.append(node.module)
        elif isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.startswith(_MEMORY_DOORS)]
    return found


def _data_files() -> dict[str, tuple[int, int]]:
    from kazma_core.paths import data_dir

    out = {}
    for path in Path(data_dir()).rglob("*"):
        if path.is_file():
            st = path.stat()
            out[str(path.relative_to(data_dir()))] = (st.st_size, st.st_mtime_ns)
    return out


def test_nothing_from_a_council_reaches_memory_or_lessons(monkeypatch):
    package = ROOT / "kazma-core" / "kazma_core" / "council"
    for path in sorted(package.glob("*.py")):
        assert _memory_imports(path.read_text(encoding="utf-8")) == [], path.name
    # Control: the scanner sees a planted call into memory.
    assert _memory_imports("from kazma_core.memory.recall import remember\n") == ["kazma_core.memory.recall"]

    # At run time: a whole council writes nothing in the data folder but its
    # own store (no memory database, no lesson, no chat).
    world = make_world(monkeypatch, 2)

    async def go():
        from kazma_core.council import store as council_store

        await asyncio.to_thread(council_store.ensure_store)
        before = await asyncio.to_thread(_data_files)
        cid = await _start(world, 2, max_rounds=3)
        await wait_for(cid, ("done",))
        after = await asyncio.to_thread(_data_files)
        return before, after

    before, after = _run(go())
    changed = {k for k in after if before.get(k) != after[k]}
    assert changed and all(Path(k).name.startswith("council.db") for k in changed), sorted(changed)


# ── The person's seat, languages, thinking ──────────────────────────────


def test_the_persons_words_reach_the_next_speaker_and_interrupt_nobody(monkeypatch):
    world = make_world(monkeypatch, 3)
    said = {}

    async def speak_once(client, kind, round_no):
        if kind == "full" and round_no == 2 and not said:
            from kazma_core.spaces.scope import require_scope

            s = require_scope()
            cid = next(iter(engine._DRIVERS))
            said["msg"] = await asyncio.to_thread(store.add_me_message, s.space_id, s.asker, cid,
                                                  text="Patients call twenty times a day.", to="all", author=s.asker)

    world.before_answer = speak_once

    async def go():
        cid = await _start(world)
        return await wait_for(cid, ("done",))

    state = _run(go())
    assert not [m for m in state["messages"] if m["state"] == "cut"], "a speaker was interrupted"
    seq = said["msg"]["seq"]
    later = [m for m in state["messages"] if m["kind"] in ("full", "short") and int(m["read_up_to"]) >= seq]
    assert later, "nobody read the person's words"
    readers = {c["model"] for c in world.calls if "Patients call twenty times a day." in c["messages"][-1]["content"]}
    assert readers, "the words never reached a model"


def test_a_direct_question_is_answered_by_that_seat_alone_outside_the_round(monkeypatch):
    world = make_world(monkeypatch, 3)
    world.scripts[("model-1", "direct", 0)] = "Direct answer from B."

    async def go():
        cid = await _start(world)
        state = await wait_for(cid, ("done",))
        # Asked after it finished: refused as ended. Ask a paused one instead.
        cid2 = await _start(world)
        await engine.stop(cid2)
        await engine.say(cid2, "What would change your mind?", to="B")
        return state, await wait_for(cid2, ("paused",))

    _first, state = _run(go())
    question = next(m for m in state["messages"] if m["kind"] == "me")
    answer = next(m for m in state["messages"] if m["kind"] == "direct")
    assert answer["seat"] == "B" and answer["addressed_to"] == question["id"] and answer["state"] == "done"
    assert answer["text"] == "Direct answer from B."
    assert state["council"]["status"] == "paused"  # it answered, and the council stayed paused
    asked = [c for c in world.calls if kind_of(c["messages"])[0] == "direct"]
    assert len(asked) == 1 and asked[0]["model"] == "model-1"


def test_an_arabic_council_reads_its_rules_in_arabic(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await engine.start(subject="هل ننقل حجز المرضى إلى خدمة سحابية؟", seats=seats_of(world, 2),
                                 max_rounds=3)
        return await wait_for(cid, ("done",))

    state = _run(go())
    assert state["council"]["language"] == "ar"
    assert all("اكتب بالعربية" in c["messages"][0]["content"] for c in world.calls)
    # The scripted answers are English: each is labelled, never hidden.
    assert any("wrong_language" in m["note"] for m in state["messages"] if m["state"] == "done")


@pytest.mark.parametrize("shown", [False, True])
def test_thinking_is_kept_only_while_show_thinking_is_on(monkeypatch, shown):
    world = make_world(monkeypatch, 2)
    monkeypatch.setattr(engine, "_thinking_shown", lambda: shown)

    async def go():
        cid = await _start(world, 2)
        return await wait_for(cid, ("done",))

    stored = _run(go())  # the rows themselves, not the page's view of them
    kept = [m["thinking"] for m in stored["messages"] if m["seat"] and m["state"] == "done"]
    assert kept and all(bool(t) == shown for t in kept)
