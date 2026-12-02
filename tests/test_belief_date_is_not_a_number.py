"""A memory value that is not a date must not block every schedule.

2026-12-01, from the operator's chat. They asked for a weekly GitHub
follow-back report. `schedule_task(timing="every mon at 09:00")` was refused:

    the first occurrence of 'every mon at 09:00' (2026-12-07T09:00:00+03:00)
    conflicts with memory: it is not within 2 days of any stored date
    (nearest: ram_total_gb = '31.22'). Correct the stored belief first.

"31.22" is a RAM reading. dateutil parsed it as an instant, so
`parse_belief_date` returned a date, so `belief_dates` was never empty, so
"no date is within two days" became a hard denial for *every* absolute or
recurring booking. Reformatting could not help (the gate said so itself), and
the only way out it offered was deleting a true memory.

The guard is worth keeping -- it exists to stop a model inventing a date that
contradicts memory. It just must not read a measurement as a date.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from kazma_core.safety.commitment.relative_time import (
    parse_belief_date,
    validate_timing_against_memory,
)

NUMERIC_BELIEFS = [
    {"predicate": "ram_total_gb", "object": "31.22"},
    {"predicate": "alibaba_cloud_uid", "object": "5619785097518559"},
    {"predicate": "time_display_preference", "object": "kuwait_local_only_utc3"},
]


@pytest.mark.parametrize("obj", ["31.22", "5619785097518559", "kuwait_local_only_utc3"])
def test_a_measurement_or_an_id_is_not_a_date(obj):
    assert parse_belief_date(obj) is None


@pytest.mark.parametrize(
    "obj",
    [
        "2026-09-01",
        "August 10, 2026 02:48",
        "Sep 1",
        "2026-08-17 02:48 Kuwait (UTC+3)",
        "September 14, 2026 at 2:48 AM",
        "14/09/2026",
        "20260914",
    ],
)
def test_a_real_date_still_parses(obj):
    """The gate is not a licence to drop dates the guard depends on."""
    assert parse_belief_date(obj) is not None


def test_a_number_in_memory_does_not_block_a_future_booking():
    """The refusal, gone: with only non-date beliefs, nothing contradicts."""
    assert parse_belief_date("31.22") is None
    assert validate_timing_against_memory(
        "2026-12-07T09:00:00+03:00", NUMERIC_BELIEFS
    )[0] == "no_memory"


def test_the_guard_still_catches_an_invented_date():
    """The case the guard exists for is untouched by the fix."""
    now = datetime(2026, 9, 12, 2, 58, tzinfo=timezone.utc)
    stale = [{"predicate": "supergrok_heavy_reset", "object": "September 7, 2026"}]
    assert validate_timing_against_memory(
        "2026-09-13T23:18:00+00:00", stale, request_at=now
    )[0] == "conflict"


# ── the second refusal: a real date, about an unrelated subject ─────────────
#
# With the non-date readings fixed, the same booking was still refused, now
# naming renewal_date = "Oct 15, 2026" -- a true belief about something else
# entirely. A recurrence names no stored event, so it must not be compared
# against every dated belief in the tenant.


def test_a_recurrence_is_not_refused_by_an_unrelated_dated_belief():
    other = [{"predicate": "renewal_date", "object": "Oct 15, 2026"}]
    assert validate_timing_against_memory(
        "2026-12-07T09:00:00+03:00", other
    )[0] == "conflict", "the conservative default, kept for bare absolute dates"
    assert validate_timing_against_memory(
        "2026-12-07T09:00:00+03:00", other, require_subject_match=True
    )[0] == "no_memory", "a recurrence names no subject, so nothing contradicts"


def test_a_recurrence_that_names_the_subject_is_still_checked():
    """The exemption is about subjects, not about repeating things."""
    beliefs = [{"predicate": "renewal_date", "object": "Oct 15, 2026"}]
    assert validate_timing_against_memory(
        "2026-12-07T09:00:00+03:00",
        beliefs,
        user_text="check the renewal_date every monday at 09:00",
        require_subject_match=True,
    )[0] == "conflict"
