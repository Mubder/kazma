"""Remote request allowances per provider and per space.

The ledger counted one daily total for the whole install and one per job:
one space spending the day on one provider refused every other space and
every other provider, and the ledger could not say which. Each reservation
now also counts against its provider's and its space's day, in the same
transaction, with a limit for each (the install's day unless narrowed), and
a refusal names the allowance that ran out and says local work goes on.
"""
from __future__ import annotations

import pytest
from kazma_core import config_store
from kazma_core.spaces import scope
from kazma_core.web_acquire import accounting as ledger
from kazma_core.web_acquire.result import AcquisitionError


@pytest.fixture
def store(tmp_path, monkeypatch):
    settings = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: settings)
    monkeypatch.setenv("KAZMA_ACQUISITION_MODE", "local_first_with_remote_fallback")
    monkeypatch.setenv("KAZMA_ACQUISITION_REMOTE_PROVIDERS", "proxy,jina,firecrawl")
    yield settings
    settings.close()


def _account(provider):
    return ledger.account_fingerprint(provider, "fixture-credential")


def _reserve(provider, space=None, job="job"):
    with ledger.remote_scope(job):
        if space is None:
            return ledger.reserve(provider, _account(provider))
        with scope.as_if_enforced(), scope.bind_scope(space, "acct-" + space):
            return ledger.reserve(provider, _account(provider))


def test_one_space_spending_its_day_leaves_another_space_its_own(store, monkeypatch):
    monkeypatch.setenv("KAZMA_REMOTE_DAY_REQUESTS", "4")
    monkeypatch.setenv("KAZMA_REMOTE_SPACE_DAY_REQUESTS", "2")
    _reserve("firecrawl", "space-a", job="a1")
    _reserve("firecrawl", "space-a", job="a2")
    with pytest.raises(AcquisitionError) as refused:
        _reserve("jina", "space-a", job="a3")
    assert refused.value.code == "resource_limit"
    assert "this space" in str(refused.value) and "local" in str(refused.value).lower()
    assert _reserve("jina", "space-b", job="b1")  # another space is not refused
    evidence = ledger.snapshot()
    assert evidence["space_reserved"] == {"space-a": 2, "space-b": 1}


def test_one_provider_spending_its_day_leaves_the_others_theirs(store, monkeypatch):
    monkeypatch.setenv("KAZMA_REMOTE_DAY_REQUESTS", "4")
    monkeypatch.setenv("KAZMA_REMOTE_PROVIDER_DAY_REQUESTS", "1")
    _reserve("firecrawl", job="one")
    with pytest.raises(AcquisitionError) as refused:
        _reserve("firecrawl", job="two")
    assert "firecrawl" in str(refused.value)
    assert _reserve("jina", job="three")
    evidence = ledger.snapshot()
    assert evidence["provider_reserved"] == {"firecrawl": 1, "jina": 1}
    assert evidence["day_reserved"] == 2


def test_the_install_day_still_caps_every_space_and_provider_together(store, monkeypatch):
    """The control: scoped allowances never widen the install's day."""
    monkeypatch.setenv("KAZMA_REMOTE_DAY_REQUESTS", "2")
    _reserve("firecrawl", "space-a", job="a")
    _reserve("jina", "space-b", job="b")
    with pytest.raises(AcquisitionError) as refused:
        _reserve("proxy", "space-c", job="c")
    assert "install" in str(refused.value)


def test_a_refused_reservation_counts_nothing(store, monkeypatch):
    monkeypatch.setenv("KAZMA_REMOTE_DAY_REQUESTS", "4")
    monkeypatch.setenv("KAZMA_REMOTE_PROVIDER_DAY_REQUESTS", "1")
    _reserve("firecrawl", job="one")
    with pytest.raises(AcquisitionError):
        _reserve("firecrawl", job="two")
    evidence = ledger.snapshot()
    assert evidence["day_reserved"] == 1 and evidence["provider_reserved"] == {"firecrawl": 1}


@pytest.mark.parametrize("name", ["KAZMA_REMOTE_PROVIDER_DAY_REQUESTS", "KAZMA_REMOTE_SPACE_DAY_REQUESTS"])
@pytest.mark.parametrize("value", ["-1", "4097", "many"])
def test_a_scoped_limit_out_of_range_refuses_dispatch(store, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(AcquisitionError) as refused:
        _reserve("jina")
    assert refused.value.code == "policy_error"
