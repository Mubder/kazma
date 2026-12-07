"""Different X posts are not a repetition loop (2026-12-07).

The supervisor's digit-normalized signature collapsed every run of four or
more digits. An X post id is 19 digits, so four ``x_delete_post`` calls on
four posts became one signature. ``detect_tool_loop`` (window 10, 4 repeats)
then refused the next call — the re-post — without running it. The live log
at 15:47:10 UTC was ``sig=x_delete_post:{"tweet_id": "#"}``.

Paging offsets (4–14 digits) still collapse. The same post id four times
still loops.
"""

from __future__ import annotations

from kazma_core.agent.long_task import detect_tool_loop, normalized_tool_signature


def _ids() -> list[str]:
    return [str(10**18 + n) for n in range(4)]


def test_four_deletes_of_different_posts_do_not_block_the_repost() -> None:
    sigs = [
        normalized_tool_signature("x_delete_post", {"tweet_id": tweet_id})
        for tweet_id in _ids()
    ]
    sigs.append(normalized_tool_signature("x_post", {"text": "the draft again", "proposal_id": "prop_abc"}))
    assert len(set(sigs[:4])) == 4
    assert detect_tool_loop(sigs, window=10, max_repeats=4) is None


def test_the_same_post_deleted_four_times_is_still_a_loop() -> None:
    tweet_id = _ids()[0]
    sigs = [normalized_tool_signature("x_delete_post", {"tweet_id": tweet_id}) for _ in range(4)]
    assert detect_tool_loop(sigs, window=10, max_repeats=4) is not None


def test_a_paging_loop_still_collapses() -> None:
    """Negative control: the 2026-08-27 offset loop is still one signature."""
    sigs = [
        normalized_tool_signature(
            "python_exec",
            {"code": f"substr(hex(checkpoint), {40001 + 40000 * i}, 40000)"},
        )
        for i in range(4)
    ]
    assert len(set(sigs)) == 1
    assert detect_tool_loop(sigs, window=10, max_repeats=4) is not None


def test_different_x_actions_are_not_one_loop() -> None:
    tweet_id = _ids()[0]
    calls = [
        ("x_delete_post", {"tweet_id": tweet_id}),
        ("x_post", {"text": "one", "proposal_id": "prop_1"}),
        ("x_api_act", {"operation": "unrepostPost", "path": {"source_tweet_id": tweet_id}}),
        ("x_cancel_scheduled_post", {"post_id": 7}),
    ]
    sigs = [normalized_tool_signature(name, args) for name, args in calls]
    assert len(set(sigs)) == 4
    assert detect_tool_loop(sigs * 2, window=10, max_repeats=4) is None
