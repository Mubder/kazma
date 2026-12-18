from __future__ import annotations

from datetime import UTC, datetime

import pytest
from kazma_core.cron.timing import TimingError, resolve_timing


def book(end):
    return resolve_timing(
        "FREQ=DAILY;BYHOUR=17;UNTIL=" + end, zone=UTC, now=datetime(2026, 12, 17, 18, tzinfo=UTC)
    ).first


def test_until_instant():
    assert book("20261218") == datetime(2026, 12, 18, 17, tzinfo=UTC)
    with pytest.raises(TimingError):
        book("20261218T090000Z")
    assert book("20261218T170000Z").hour == 17


@pytest.mark.parametrize("end", ["2026-12-18junk", "20261218T990099Z"])
def test_until_invalid(end):
    with pytest.raises(TimingError):
        book(end)


def test_utc_cutoff_across_local_midnight():
    from datetime import timedelta, timezone

    from kazma_core.cron.timing import next_occurrence, parse_recurrence

    rule = parse_recurrence("FREQ=DAILY;BYHOUR=1;UNTIL=20261218T220000Z")
    assert parse_recurrence(rule.describe()) == rule
    result = next_occurrence(rule, zone=timezone(timedelta(hours=3)), after=datetime(2026, 12, 18, 21, tzinfo=UTC))
    assert result == datetime(2026, 12, 18, 22, tzinfo=UTC)
