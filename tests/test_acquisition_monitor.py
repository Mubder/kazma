"""Durable notifications are observations, never job execution or payment probes."""
import asyncio
import copy
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from kazma_core import config_store
from kazma_core.observability import ops_alerts
from kazma_core.web_acquire import monitor


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    store = config_store.ConfigStore(str(tmp_path / 'monitor.db'))
    monkeypatch.setattr(config_store, 'get_config_store', lambda: store)
    monkeypatch.setattr(monitor, '_LAUNCHED_AT', None)
    monkeypatch.setattr(monitor, 'time', SimpleNamespace(time=lambda: 1000))
    monkeypatch.setenv('KAZMA_ACQUISITION_MODE', 'local_only')
    # ``stored`` None: a snapshot that does not say which runs are stored
    # (the monitor before deleted runs were settled).
    rows = SimpleNamespace(jobs=[], balances=[], allowance=dict(recent=[], days={}, jobs={}), sent=[],
                           left_to_agent=set(), stored=None)
    monkeypatch.setattr(monitor, '_collect',
                        lambda: copy.deepcopy((rows.jobs, rows.balances, rows.allowance, rows.left_to_agent,
                                               rows.stored)))
    monkeypatch.setattr(ops_alerts, 'alert', lambda *args, **kwargs: rows.sent.append((args, kwargs)) or True)
    rows.store = store
    yield rows
    store.close()


def job(status='running', updated=1000, identity='one', sources=0):
    return dict(key='session:' + identity, status=status, stage='reading', created=1000,
                updated=updated, sources=sources, progress=['reading', sources],
                link='/research?session=' + identity, result_available=sources > 0, kind='research')


def events():
    return monitor._read()['events']


def test_completion_persists_once_with_results_and_link_across_store_reopen(fixture):
    fixture.jobs = [job()]
    assert monitor.tick(now=1000) == []
    fixture.jobs = [job('done', 1010, sources=3)]
    assert monitor.tick(now=1010)[0]['condition'] == 'done'
    fixture.store.close()  # A process restart cannot erase the durable ledger.
    assert monitor.tick(now=1015) == []
    alert = monitor.recent_alerts('ar')[0]
    assert alert['title'] == 'اكتمل البحث'
    assert alert['callback_id'] == 'link:/research?session=one'
    assert alert['dispatch'] == 'requested'
    assert '3' in alert['reason'] and 'محفوظة' in alert['reason']
    assert len(fixture.sent) == 1


def test_quick_completion_between_scans_is_not_lost_but_old_history_is_quiet(fixture):
    fixture.jobs = [job('done', 900, 'old')]
    assert monitor.tick(now=1000) == []
    fixture.jobs.append(job('done', 1001, 'quick', sources=2))
    assert [r['key'] for r in monitor.tick(now=1015)] == ['session:quick']


@pytest.mark.parametrize('status', ['partial', 'error', 'failed'])
def test_a_finished_run_is_told_once_whatever_its_fingerprint(fixture, status):
    """Live 2026-10-31: a deploy added a field to the progress fingerprint,
    and the first scan re-sent every finished run's "Partial results" and
    "Crawl failed" to Telegram."""
    fixture.jobs = [job()]
    monitor.tick(now=1000)
    fixture.jobs = [job(status, 1001, sources=1)]
    assert [r['condition'] for r in monitor.tick(now=1002)] == [status]
    fixture.jobs[0]['progress'] = fixture.jobs[0]['progress'] + [None]  # the new fingerprint field
    assert monitor.tick(now=1300) == []
    fixture.jobs[0]['updated'] = 1301  # a late write to the finished row
    fixture.jobs[0]['progress'] = ['reading', 1, 'late']
    assert monitor.tick(now=1302) == []
    assert len(fixture.sent) == 1


def test_a_finished_run_whose_status_changes_is_told_again(fixture):
    fixture.jobs = [job('interrupted', 1001)]
    monitor.tick(now=1000)
    fixture.jobs = [job()]
    monitor.tick(now=1002)
    fixture.jobs = [job('partial', 1003, sources=1)]
    assert [r['condition'] for r in monitor.tick(now=1004)] == ['partial']


@pytest.mark.parametrize('status', ['partial', 'error', 'cancelled', 'interrupted', 'failed', 'completed'])
def test_terminal_outcomes_are_distinct(fixture, status):
    fixture.jobs = [job()]
    monitor.tick(now=1000)
    fixture.jobs = [job(status, 1001)]
    row = monitor.tick(now=1002)[0]
    assert row['condition'] == status
    alert = monitor.recent_alerts()[0]
    assert alert['status'] == status
    if status in {'failed', 'error'}:
        assert alert['severity'] == 'ERROR'
    if status == 'partial':
        assert alert['severity'] == 'WARNING'
        assert 'No saved output' in alert['reason']


@pytest.mark.parametrize('completion_enabled', [True, False])
def test_heartbeat_does_not_reset_stall_clock_and_completion_resolves_warning(fixture, completion_enabled):
    monitor.save_settings(dict(monitor.settings(), notify_completed=completion_enabled))
    fixture.jobs = [job()]
    monitor.tick(now=1000)
    fixture.jobs[0]['updated'] = 1179  # Heartbeat-only writes are not progress.
    assert monitor.tick(now=1179) == []
    fixture.jobs[0]['updated'] = 1180
    assert monitor.tick(now=1180)[0]['condition'] == 'stalled'
    assert fixture.jobs[0]['status'] == 'running'  # Watchdog never fails the job.
    assert monitor.tick(now=1181) == []
    fixture.jobs = [job('done', 1182, sources=2)]
    assert len(monitor.tick(now=1182)) == int(completion_enabled)
    assert not any(r['status'] == 'stalled' for r in monitor.recent_alerts())


def test_progress_recovery_then_new_stall_and_stale_snapshot_cannot_undo_terminal(fixture):
    fixture.jobs = [job()]
    monitor.tick(now=1000)
    monitor.tick(now=1180)
    fixture.jobs = [job(updated=1181, sources=1)]
    assert monitor.tick(now=1181)[0]['condition'] == 'resumed'
    assert monitor.tick(now=1361)[0]['condition'] == 'stalled'
    fixture.jobs = [job('done', 1362, sources=1)]
    monitor.tick(now=1362)
    fixture.jobs = [job(updated=1360)]
    assert monitor.tick(now=1363) == []
    assert monitor._read()['jobs']['session:one']['status'] == 'done'


def test_fresh_credit_episode_survives_stale_unknown_and_only_fresh_recovery_resets(fixture):
    fixture.balances = [dict(provider='firecrawl', fresh=False, remaining=0)]
    assert monitor.tick(now=1000) == []
    fixture.balances[0].update(fresh=True, observed_at=1001)
    assert monitor.tick(now=1001)[0]['remaining'] == 0
    fixture.balances[0].update(fresh=False, remaining=None)
    assert monitor.tick(now=1002) == []
    fixture.balances[0].update(fresh=True, remaining=1)
    assert monitor.tick(now=1003) == []
    fixture.balances[0]['remaining'] = 101
    assert monitor.tick(now=1004) == []
    fixture.balances[0]['remaining'] = 100
    assert monitor.tick(now=1005)[0]['condition'] == 'low_credits'


@pytest.mark.parametrize(('http_status', 'condition'), [(402, 'payment_required'), (429, 'rate_limited'),
                         (401, 'provider_failed'), (403, 'provider_failed'), (503, 'provider_failed')])
def test_actual_request_failures_not_keys_trigger_provider_alerts(fixture, http_status, condition):
    fixture.allowance['recent'] = [dict(id='reserved', provider='jina', created=999, http_status=None)]
    monitor.tick(now=1000)
    fixture.allowance['recent'][0]['http_status'] = http_status
    assert monitor.tick(now=1001)[0]['condition'] == condition
    fixture.allowance['recent'].append(dict(id='second', provider='jina', created=1002, http_status=http_status))
    assert monitor.tick(now=1002) == []  # One incident, not a flood per failed URL.
    fixture.allowance['recent'].append(dict(id='recovered', provider='jina', created=1003, http_status=200))
    monitor.tick(now=1003)
    fixture.allowance['recent'].append(dict(id='third', provider='jina', created=1004, http_status=http_status))
    assert monitor.tick(now=1004)[0]['condition'] == condition
    assert 'HTTP ' + str(http_status) in monitor.recent_alerts()[-1]['reason']


def test_request_allowance_is_separate_from_credits_and_respects_remote_consent(fixture, monkeypatch):
    fixture.allowance['days'] = {'1970-01-01': dict(reserved=10, limit=10)}
    assert monitor.tick(now=1000) == []
    monkeypatch.setenv('KAZMA_ACQUISITION_MODE', 'local_first_with_remote_fallback')
    monkeypatch.setenv('KAZMA_ACQUISITION_REMOTE_PROVIDERS', 'jina')
    assert monitor.tick(now=1001)[0]['condition'] == 'allowance'
    assert 'not billed credits' in monitor.recent_alerts()[0]['title']


@pytest.mark.parametrize('accepted', [True, False, None])
def test_delivery_acknowledgement_cannot_be_overwritten_by_queued_status(fixture, monkeypatch, accepted):
    def alert(*args, on_delivery, **kwargs):
        on_delivery(accepted)  # Can arrive before alert() returns.
        return True
    monkeypatch.setattr(ops_alerts, 'alert', alert)
    fixture.jobs = [job('done', 1001)]
    monitor.tick(now=1000)
    expected = 'delivered' if accepted is True else 'failed' if accepted is False else 'uncertain'
    assert events()[0]['dispatch'] == expected
    if accepted is False:
        assert 'not delivered' in monitor.recent_alerts()[0]['reason']


def test_concurrent_conditional_writes_emit_one_notification(fixture):
    fixture.jobs = [job()]
    monitor.tick(now=1000)
    fixture.jobs = [job('done', 1001)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: monitor.tick(now=1001), range(2)))
    assert len(events()) == len(fixture.sent) == 1


def test_retention_keeps_active_stall_ahead_of_bursts_of_completion(fixture):
    fixture.jobs = [job()]
    monitor.tick(now=1000)
    monitor.tick(now=1180)
    for i in range(140):
        fixture.jobs.append(job('done', 1181 + i, str(i)))
        monitor.tick(now=1181 + i)
    assert len(events()) == 129
    assert any(r['status'] == 'stalled' for r in monitor.recent_alerts())


def test_backward_clock_fails_visibly_instead_of_resetting_deadlines(fixture):
    monitor.tick(now=1000)
    with pytest.raises(Exception, match='unavailable'):
        monitor.tick(now=900)
    assert monitor._read()['checked_at'] == 1000


@pytest.mark.parametrize('patch', [dict(enabled=1), dict(notify_completed='true'), dict(stall_seconds=True),
                                  dict(stall_seconds=29), dict(stall_seconds=3601),
                                  dict(low_credit_threshold=-1), dict(extra=True)])
def test_settings_reject_ambiguous_or_out_of_bounds_values(fixture, patch):
    with pytest.raises(ValueError):
        monitor.save_settings(dict(monitor.settings(), **patch))
    assert monitor.settings() == monitor._DEFAULTS


def test_disabling_monitoring_prevents_reads_and_notifications(fixture, monkeypatch):
    monitor.save_settings(dict(monitor.settings(), enabled=False))
    monkeypatch.setattr(monitor, '_collect', lambda: pytest.fail('Disabled monitor read jobs'))
    assert monitor.tick(now=1000) == []


def test_monitor_settings_routes_are_real_and_validate(fixture, tmp_path):
    from unittest.mock import MagicMock
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_ui.settings import create_settings_router
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), fixture.store, Jinja2Templates(directory=str(tmp_path))))
    with TestClient(app) as client:
        assert client.get('/api/settings/acquisition/monitor').json()['provider_probes'] is False
        assert client.put('/api/settings/acquisition/monitor', json={'enabled': True}).status_code == 422
        value = dict(monitor.settings(), stall_seconds=45, notify_completed=False)
        assert client.put('/api/settings/acquisition/monitor', json=value).json() == value
        assert client.get('/api/settings/acquisition/monitor').json()['settings'] == value


def test_real_local_collection_links_session_and_pipeline_without_probes(fixture, monkeypatch, tmp_path):
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs
    import httpx
    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    durable = crawl_jobs.start('fixture', 'https://fixture.example/',
        dict(mode='local_only', schema=1, workspace=str(tmp_path), output='research/reports/pipeline-fixture'),
        kind='research_pipeline')
    session = research_session.create_session('Private topic never in notification', meta={'durable_job_id': durable.job_id})
    research_session.update_session(session.id, status='done', sources=2, summary='Private body', archived=True)
    research_session.create_session('Ordinary chat', depth='chat')
    # Legacy installs can hold hundreds of chat-search rows. They are outside
    # this monitor and must not consume its research observation allowance.
    connection = research_session._conn()
    try:
        connection.executemany("INSERT INTO research_sessions (id,topic,depth,status,created_at,updated_at,meta_json) VALUES (?,?,?,'done',1,1,'{}')",
            [('legacy-chat-' + str(i), 'Private chat', 'chat') for i in range(349)])
        connection.commit()
    finally:
        connection.close()
    monkeypatch.setattr(httpx, 'Client', lambda *a, **k: pytest.fail('Provider probe'))
    monkeypatch.setattr(httpx, 'AsyncClient', lambda *a, **k: pytest.fail('Provider probe'))
    # Exercise the real collector rather than the snapshot fixture.
    collected = _REAL_COLLECT()
    assert len(collected[0]) == 1
    assert collected[0][0]['key'] == 'session:' + session.id
    assert collected[0][0]['result_available'] is True
    assert 'Private' not in str(collected)


_REAL_COLLECT = monitor._collect


def test_scheduler_is_off_under_pytest_and_shutdown_joins(fixture, monkeypatch):
    from kazma_core.memory import worker_bootstrap
    monkeypatch.setattr(monitor, '_TASK', None)
    monkeypatch.setattr(worker_bootstrap, 'background_schedulers_enabled', lambda: False)
    monitor.start()
    assert monitor._TASK is None
    async def main():
        entered = asyncio.Event()
        async def loop():
            entered.set()
            await asyncio.Future()
        monkeypatch.setattr(monitor, '_loop', loop)
        monkeypatch.setattr(worker_bootstrap, 'background_schedulers_enabled', lambda: True)
        monitor.start()
        task = monitor._TASK
        monitor.start()
        assert monitor._TASK is task
        await entered.wait()
        await monitor.stop()
        assert task.done() and monitor._TASK is None
    asyncio.run(main())


class _Checks:
    """Runs the monitor loop over a list of check outcomes on a fake clock."""

    def __init__(self, monkeypatch, outcomes, *, step=15):
        from kazma_core.observability.alerts import AlertDispatcher
        self.banners, self.resolved, self.clock = [], [], [1000.0]
        monkeypatch.setattr(monitor, 'time', SimpleNamespace(time=lambda: self.clock[0]))
        monkeypatch.setattr(monitor, '_failing_since', None, raising=False)
        monkeypatch.setattr(monitor, '_paged', False, raising=False)
        monkeypatch.setattr(AlertDispatcher, 'post_banner', lambda **kwargs: self.banners.append(kwargs))
        monkeypatch.setattr(AlertDispatcher, 'resolve_alerts_for_subsystem',
                            lambda subsystem: self.resolved.append(subsystem))
        pending = list(outcomes)

        def check():
            if pending.pop(0) == 'down':
                raise OSError('fixture database unavailable')
        monkeypatch.setattr(monitor, 'tick', check)

        async def sleep(_):
            if not pending:
                raise asyncio.CancelledError()
            self.clock[0] += step
        monkeypatch.setattr(asyncio, 'sleep', sleep)

    def run(self):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(monitor._loop())


def _keys(fixture):
    return [args[0] for args, _kwargs in fixture.sent]


def test_a_short_database_outage_pages_nobody(fixture, monkeypatch):
    """Live 2026-10-22: a 35-second Postgres restart (Docker) failed three
    checks and paged "Research/crawl monitoring unavailable" in red, with no
    word when it came back. The old loop paged on the first failed check."""
    checks = _Checks(monkeypatch, ['ok', 'down', 'down', 'down', 'ok'])
    checks.run()
    assert _keys(fixture) == [] and checks.banners == []
    assert getattr(monitor, '_failing_since', None) is None


def test_an_outage_that_lasts_pages_once_with_its_cause_and_its_recovery(fixture, monkeypatch):
    lasting = int(getattr(monitor, '_UNAVAILABLE_AFTER_S', 300) // 15) + 3
    checks = _Checks(monkeypatch, ['down'] * lasting + ['ok'])
    checks.run()
    assert _keys(fixture) == ['acquisition.monitor_unavailable', 'acquisition.monitor_recovered']
    page = fixture.sent[0][0][2]
    assert 'settings database could not be reached (OSError)' in page and 'min' in page
    assert len(checks.banners) == 1 and checks.banners[0]['subsystem'] == 'AcquisitionMonitor'
    assert fixture.sent[1][1]['severity'] == 'info' and checks.resolved


def test_a_dead_watchdog_is_visible_in_the_bell_at_once(fixture, monkeypatch):
    monkeypatch.setattr(monitor, '_LAUNCHED_AT', 900)
    assert monitor.recent_alerts()[0]['status'] == 'unavailable'


def test_broken_monitor_ledger_returns_visible_unavailability_without_breaking_other_alerts(fixture):
    fixture.store.set('acquisition.monitor', {'events': ['invalid']}, category='acquisition_monitor')
    assert monitor.recent_alerts('ar')[0]['status'] == 'unavailable'
    assert 'تعذر' in monitor.recent_alerts('ar')[0]['reason']


@pytest.mark.parametrize('same_relative_path_in_another_workspace', [False, True])
def test_standalone_result_link_never_opens_another_workspaces_same_named_report(
        fixture, monkeypatch, tmp_path, same_relative_path_in_another_workspace):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.tools import research_pipeline
    from kazma_core.web_acquire import crawl_jobs
    from kazma_ui.research_panel.routes import create_research_router
    output = 'research/reports/pipeline-saved'
    report = tmp_path / output / 'report.md'
    report.parent.mkdir(parents=True)
    report.write_text('Saved original research', encoding='utf-8')
    roots = [tmp_path]
    if same_relative_path_in_another_workspace:
        decoy = tmp_path / 'other' / output / 'report.md'
        decoy.parent.mkdir(parents=True)
        decoy.write_text('Different research', encoding='utf-8')
        roots.insert(0, tmp_path / 'other')
    monkeypatch.setattr(research_pipeline, '_candidate_report_roots', lambda: roots)
    durable = crawl_jobs.start('fixture', 'https://fixture.example/',
        dict(mode='local_only', schema=1, workspace=str(tmp_path), output=output), kind='research_pipeline')
    app = FastAPI()
    app.include_router(create_research_router())
    with TestClient(app) as client:
        result = client.get('/api/research/acquisition', params={'job_id': durable.job_id})
        assert result.status_code == 200
        link = result.json()['report_url']
        if same_relative_path_in_another_workspace:
            assert link is None
        else:
            assert client.get(link).text == 'Saved original research'


def test_an_agents_own_crawl_and_pipeline_raise_no_alert_but_a_knowledge_crawl_does(fixture, monkeypatch, tmp_path):
    """Live 2026-10-20: "Partial results -- Sources: 0" for a crawl_site a
    swarm worker ran and worked around, under its complete answer. The agent
    gets its own call's result; the owner's alerts are for work the owner
    started (a Research session, a Knowledge crawl)."""
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs
    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    options = dict(mode='local_only', schema=1, workspace=str(tmp_path), output='research/reports/pipeline-agent')
    crawl = dict(options, max_pages=5, max_depth=1, path_prefix='')
    crawl_jobs.start('agent-crawl', 'https://fixture.example/', crawl, kind='research_crawl')
    crawl_jobs.start('agent-pipeline', 'https://fixture.example/', options, kind='research_pipeline')
    kb = crawl_jobs.start('kb-library', 'https://docs.fixture.example/',
                          dict(mode='local_only', robots=False, max_pages=1, scope='tree', delay_ms=0))
    keys = [job['key'] for job in _REAL_COLLECT()[0]]
    assert keys == ['job:' + kb.job_id], keys


def test_negative_control_without_the_rule_the_agents_crawl_is_alerted(fixture, monkeypatch, tmp_path):
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs
    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    monkeypatch.setattr(monitor, '_AGENT_RUN_KINDS', frozenset())
    job = crawl_jobs.start('agent-crawl', 'https://fixture.example/',
                           dict(mode='local_only', schema=1, workspace=str(tmp_path), output='research/x',
                                max_pages=5, max_depth=1, path_prefix=''),
                           kind='research_crawl')
    assert 'job:' + job.job_id in [j['key'] for j in _REAL_COLLECT()[0]]


def _stored_partial(key, link):
    return dict(id='acquisition-stored-' + key[-4:], key=key, condition='partial', timestamp=990, link=link,
                sources=0, result_available=False, resolved=False, dispatch='delivered', provider=None,
                remaining=None, observed_at=None, http_status=None)


def test_an_alert_stored_for_an_agents_own_run_leaves_the_bell(fixture):
    """Live 2026-10-21: yesterday's "Partial results -- Sources: 0" for a
    swarm worker's crawl_site was still in the bell, raised 21 minutes before
    the rule that leaves an agent's runs to the agent was deployed."""
    agent, owner = 'job:agent-crawl-0001', 'job:kb-crawl-0002'
    fixture.store.set('acquisition.monitor', {
        'started': 900, 'checked_at': 990, 'jobs': {}, 'providers': {},
        'events': [_stored_partial(agent, '/research?job=agent-crawl-0001'),
                   _stored_partial(owner, '/knowledge?job=kb-crawl-0002')]}, category='acquisition_monitor')
    assert {a['id'] for a in monitor.recent_alerts()} >= {'acquisition-stored-0001', 'acquisition-stored-0002'}
    fixture.left_to_agent = {agent}
    monitor.tick()
    shown = {a['id'] for a in monitor.recent_alerts()}
    assert 'acquisition-stored-0001' not in shown  # the agent's run: settled
    assert 'acquisition-stored-0002' in shown  # the owner's Knowledge crawl: still shown
    assert fixture.sent == []  # settling raises nothing


def test_the_real_collect_names_the_runs_it_leaves_to_the_agent(fixture, monkeypatch, tmp_path):
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs
    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    crawl = crawl_jobs.start('agent-crawl', 'https://fixture.example/',
                             dict(mode='local_only', schema=1, workspace=str(tmp_path), output='research/x',
                                  max_pages=5, max_depth=1, path_prefix=''), kind='research_crawl')
    kb = crawl_jobs.start('kb-library', 'https://docs.fixture.example/',
                          dict(mode='local_only', robots=False, max_pages=1, scope='tree', delay_ms=0))
    jobs, _, _, left_to_agent, stored = _REAL_COLLECT()
    assert {'job:' + crawl.job_id, 'job:' + kb.job_id} <= stored
    assert left_to_agent == {'job:' + crawl.job_id}
    assert 'job:' + kb.job_id not in left_to_agent


# ── 2026-10-31: success is green, and a library's success settles its warnings ──


def crawl(status='running', updated=1000, run='r1', library='docs', sources=0, notes=None):
    return dict(key=f'job:{library}:{run}', status=status, stage='fetch', created=1000, updated=updated,
                sources=sources, progress=['fetch', sources], link=f'/knowledge?job={library}%3A{run}',
                result_available=sources > 0, kind='crawl', subject=library, notes=list(notes or []))


def test_a_completed_crawl_is_a_green_success_not_a_warning(fixture):
    """Live 2026-10-31: "Crawl completed" held the yellow problem banner."""
    fixture.jobs = [crawl()]
    monitor.tick(now=1000)
    fixture.jobs = [crawl('completed', 1001, sources=2, notes=['excluded'])]
    assert [r['condition'] for r in monitor.tick(now=1002)] == ['completed']
    shown = monitor.recent_alerts()[0]
    assert shown['severity'] == 'SUCCESS'
    assert fixture.sent[-1][1]['severity'] == 'success'
    assert 'excluded by robots.txt' in shown['reason']


@pytest.mark.parametrize('notify_completed', [True, False])
def test_a_librarys_success_settles_its_earlier_warnings_only(fixture, notify_completed):
    monitor.save_settings(dict(monitor.settings(), notify_completed=notify_completed))
    fixture.jobs = [crawl(run='r1'), crawl(run='o1', library='other')]
    monitor.tick(now=1000)
    fixture.jobs = [crawl('failed', 1001, run='r1'), crawl('partial', 1001, run='o1', library='other')]
    monitor.tick(now=1002)
    fixture.jobs = [crawl('failed', 1001, run='r1'), crawl('partial', 1001, run='o1', library='other'),
                    crawl('running', 1003, run='r2')]
    monitor.tick(now=1004)
    fixture.jobs[-1] = crawl('completed', 1005, run='r2', sources=2)
    monitor.tick(now=1006)
    open_runs = {a['callback_id'] for a in monitor.recent_alerts() if a['status'] in {'failed', 'partial'}}
    assert open_runs == {'link:/knowledge?job=other%3Ao1'}  # the other library's warning stays


def test_an_event_stored_before_subjects_is_settled_by_its_key(fixture):
    fixture.store.set('acquisition.monitor', {
        'started': 900, 'checked_at': 990, 'jobs': {}, 'providers': {},
        'events': [dict(id='acquisition-old', key='job:live_test:abc', condition='failed', timestamp=950,
                        link='/knowledge?job=x', sources=0, result_available=False, resolved=False,
                        dispatch='delivered')]}, category='acquisition_monitor')
    assert any(a['id'] == 'acquisition-old' for a in monitor.recent_alerts())
    fixture.jobs = [crawl('running', 995, run='r9', library='live_test')]
    monitor.tick(now=1000)
    fixture.jobs = [crawl('completed', 1001, run='r9', library='live_test', sources=1)]
    monitor.tick(now=1002)
    assert not any(a['id'] == 'acquisition-old' for a in monitor.recent_alerts())


def test_without_the_rule_the_old_warning_stays(fixture, monkeypatch):
    """Negative control."""
    monkeypatch.setattr(monitor, '_settle_for_success', lambda state, row: None)
    fixture.jobs = [crawl(run='r1')]
    monitor.tick(now=1000)
    fixture.jobs = [crawl('failed', 1001, run='r1')]
    monitor.tick(now=1002)
    fixture.jobs = [crawl('failed', 1001, run='r1'), crawl('completed', 1003, run='r2', sources=1)]
    monitor.tick(now=1004)
    assert any(a['status'] == 'failed' for a in monitor.recent_alerts())


def test_a_crawl_that_stored_nothing_is_a_warning_not_a_success(fixture, monkeypatch, tmp_path):
    """Robots.txt kept out every page: nothing reached the library, so not
    green -- and not red either: nothing failed (the corpus, 2026-10-31)."""
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs
    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    _library_store(tmp_path, monkeypatch).create_library('kb-empty', 'Empty')
    job = crawl_jobs.start('kb-empty', 'https://docs.fixture.example/',
                           dict(mode='local_only', robots=True, max_pages=1, scope='exact', delay_ms=0))
    job.update(lambda row: row.update(excluded=1, notes=['excluded', 'nothing_stored']))
    job.finish('completed')
    [collected] = [j for j in _REAL_COLLECT()[0] if j['key'] == 'job:' + job.job_id]
    assert collected['status'] == 'empty'
    fixture.jobs = [crawl()]
    monitor.tick(now=1000)
    fixture.jobs = [crawl('empty', 1001, notes=['excluded', 'nothing_stored'])]
    assert [r['condition'] for r in monitor.tick(now=1002)] == ['empty']
    shown = monitor.recent_alerts()[0]
    assert shown['severity'] == 'WARNING' and 'stored nothing' in shown['title']
    assert fixture.sent[-1][1]['severity'] == 'warn'


# ── 2026-11-02: an alert for a run that is no longer stored leaves the bell ──


def _failed_session_alerts(fixture, *identities):
    fixture.jobs = [job(identity=i) for i in identities]
    monitor.tick(now=1000)
    fixture.jobs = [job('error', 1001, i) for i in identities]
    assert [r['condition'] for r in monitor.tick(now=1002)] == ['error'] * len(identities)


def test_an_alert_for_a_deleted_session_leaves_the_bell(fixture):
    """Live 2026-11-02: "Research failed -- Sources: 0" stayed in the bell for
    a test session deleted after the functional audit, and "View run and
    results" answered "Session not found"."""
    _failed_session_alerts(fixture, 'gone', 'kept')
    fixture.jobs = [job('error', 1001, 'kept')]  # 'gone' was deleted
    fixture.stored = {'session:kept'}
    sent = len(fixture.sent)
    monitor.tick(now=1010)
    shown = {a['callback_id'] for a in monitor.recent_alerts()}
    assert 'link:/research?session=gone' not in shown
    assert 'link:/research?session=kept' in shown
    assert len(fixture.sent) == sent  # settling raises nothing
    assert 'session:gone' not in {r['key'] for r in events() if not r['resolved']}


def test_negative_control_without_the_stored_runs_the_alert_stays(fixture):
    """The monitor before the rule: nothing said which runs are stored."""
    _failed_session_alerts(fixture, 'gone')
    fixture.jobs = []
    fixture.stored = None
    monitor.tick(now=1010)
    assert 'link:/research?session=gone' in {a['callback_id'] for a in monitor.recent_alerts()}


def test_a_session_deleted_through_the_research_store_settles_its_alert(fixture, monkeypatch, tmp_path):
    """The real collector, after the Research page's own delete."""
    from kazma_core.tools import research_session

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    monkeypatch.setattr(monitor, '_collect', _REAL_COLLECT)
    session = research_session.create_session('A run that fails', depth='brief')
    monitor.tick(now=1000)
    research_session.update_session(session.id, status='error', stage='search', sources=0)
    raised = monitor.tick(now=1001)
    assert [r['key'] for r in raised] == ['session:' + session.id]
    assert 'link:/research?session=' + session.id in {a['callback_id'] for a in monitor.recent_alerts()}
    assert research_session.delete_session(session.id) is True
    monitor.tick(now=1010)
    assert 'link:/research?session=' + session.id not in {a['callback_id'] for a in monitor.recent_alerts()}


def test_a_page_sent_before_a_restart_is_followed_by_its_recovery_after_it(fixture, monkeypatch):
    """Live 2026-11-03 23:37Z and 11-04 10:35Z: the monitor paged during a
    Docker outage, the guard restarted Kazma before the database was back, and
    the new process -- which had paged nothing -- never said it was back."""
    lasting = int(monitor._UNAVAILABLE_AFTER_S // 15) + 3
    _Checks(monkeypatch, ['down'] * lasting).run()
    assert _keys(fixture) == ['acquisition.monitor_unavailable']
    _Checks(monkeypatch, ['ok']).run()  # a new process
    assert _keys(fixture) == ['acquisition.monitor_unavailable', 'acquisition.monitor_recovered']
    assert 'settings database could not be reached' in fixture.sent[1][0][2]
    _Checks(monkeypatch, ['ok']).run()  # settled: nothing more
    assert len(_keys(fixture)) == 2


def test_a_restart_during_the_outage_does_not_page_it_twice(fixture, monkeypatch):
    lasting = int(monitor._UNAVAILABLE_AFTER_S // 15) + 3
    _Checks(monkeypatch, ['down'] * lasting).run()
    _Checks(monkeypatch, ['down'] * lasting + ['ok']).run()
    assert _keys(fixture) == ['acquisition.monitor_unavailable', 'acquisition.monitor_recovered']


def test_without_the_mark_the_restart_swallows_the_recovery(fixture, monkeypatch):
    """Negative control: the process global alone, as before."""
    from kazma_core.observability import outage_pages

    monkeypatch.setattr(outage_pages, 'outage_page_owed', lambda key: None)
    lasting = int(monitor._UNAVAILABLE_AFTER_S // 15) + 3
    _Checks(monkeypatch, ['down'] * lasting).run()
    _Checks(monkeypatch, ['ok']).run()
    assert _keys(fixture) == ['acquisition.monitor_unavailable']


# ── 2026-11-05: a deleted library's finished crawl leaves the bell ──


def _library_store(tmp_path, monkeypatch):
    """A private Knowledge store the monitor and the lifecycle both read."""
    from kazma_core.stores import knowledge

    store = knowledge.KnowledgeStore(db_path=str(tmp_path / 'knowledge.db'))
    monkeypatch.setattr(knowledge, 'get_knowledge_store', lambda: store)
    return store


def _kb_crawl(library, status=None):
    from kazma_core.web_acquire import crawl_jobs

    job = crawl_jobs.start(library, 'https://docs.fixture.example/',
                           dict(mode='local_only', robots=False, max_pages=1, scope='tree', delay_ms=0))
    if status:
        job.finish(status)
    return job


def _interrupted_crawl_alerted(fixture, monkeypatch, tmp_path):
    from kazma_core.tools import research_session

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    monkeypatch.setattr(monitor, '_collect', _REAL_COLLECT)
    store = _library_store(tmp_path, monkeypatch)
    store.create_library('docs', 'Docs')
    job = _kb_crawl('docs')
    monitor.tick(now=1000)
    job.finish('interrupted')
    raised = monitor.tick(now=1001)
    assert [r['key'] for r in raised] == ['job:' + job.job_id]
    store.delete_library('docs')  # the journal row stays
    return job


def _alerted_jobs():
    return {a['callback_id'] for a in monitor.recent_alerts() if 'knowledge?job=' in a['callback_id']}


def test_an_interrupted_crawl_of_a_deleted_library_leaves_the_bell(fixture, monkeypatch, tmp_path):
    """Live 2026-11-05: "Run interrupted -- explicit recovery required" stayed
    in the bell for a crawl of a library the owner had deleted; the resume it
    asked for is refused for a library that is gone."""
    _interrupted_crawl_alerted(fixture, monkeypatch, tmp_path)
    sent = len(fixture.sent)
    monitor.tick(now=1010)
    assert _alerted_jobs() == set()
    assert len(fixture.sent) == sent  # settling raises nothing


def test_negative_control_without_the_library_check_the_alert_stays(fixture, monkeypatch, tmp_path):
    _interrupted_crawl_alerted(fixture, monkeypatch, tmp_path)
    monkeypatch.setattr(monitor, '_gone_libraries', lambda rows: set())
    monitor.tick(now=1010)
    assert len(_alerted_jobs()) == 1


def test_what_the_library_check_still_reports(fixture, monkeypatch, tmp_path):
    """A running crawl is reported whatever its library (the delete refuses
    while one runs), and a finished crawl of a library that exists is kept."""
    from kazma_core.tools import research_session

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    store = _library_store(tmp_path, monkeypatch)
    store.create_library('kept', 'Kept')
    running = _kb_crawl('no-such-library')
    finished = _kb_crawl('kept', 'interrupted')
    gone = _kb_crawl('also-gone', 'partial')
    stored = _REAL_COLLECT()[4]
    assert 'job:' + running.job_id in stored
    assert 'job:' + finished.job_id in stored
    assert 'job:' + gone.job_id not in stored


def test_a_store_that_cannot_answer_keeps_every_crawl_reported(fixture, monkeypatch, tmp_path, caplog):
    import logging

    from kazma_core.stores import knowledge
    from kazma_core.tools import research_session

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    monkeypatch.setattr(monitor, '_library_check_failed', False)

    def broken():
        raise OSError('knowledge.db is locked')

    monkeypatch.setattr(knowledge, 'get_knowledge_store', broken)
    job = _kb_crawl('docs', 'interrupted')
    with caplog.at_level(logging.WARNING, logger=monitor.logger.name):
        assert 'job:' + job.job_id in _REAL_COLLECT()[4]
        assert 'job:' + job.job_id in _REAL_COLLECT()[4]
    said = [r for r in caplog.records if r.name == monitor.logger.name and 'cannot tell' in r.getMessage()]
    assert len(said) == 1  # once, not every scan
    store = _library_store(tmp_path, monkeypatch)
    store.create_library('docs', 'Docs')
    with caplog.at_level(logging.WARNING, logger=monitor.logger.name):
        _REAL_COLLECT()
    assert any('checked again' in r.getMessage() for r in caplog.records if r.name == monitor.logger.name)


def _lifecycle_on(store, monkeypatch):
    from kazma_core.stores import knowledge_index

    monkeypatch.setattr(knowledge_index, 'get_knowledge_index',
                        lambda: SimpleNamespace(delete_library=store.delete_library))


def test_deleting_a_library_removes_its_finished_crawls_from_the_journal(fixture, monkeypatch, tmp_path):
    from kazma_core.stores import knowledge_lifecycle
    from kazma_core.web_acquire import crawl_jobs

    store = _library_store(tmp_path, monkeypatch)
    store.create_library('docs', 'Docs')
    store.create_library('other', 'Other')
    _lifecycle_on(store, monkeypatch)
    mine = _kb_crawl('docs', 'interrupted')
    theirs = _kb_crawl('other', 'completed')
    result = knowledge_lifecycle.delete_library('docs')
    assert result['deleted'] and result['crawl_jobs_removed'] == 1
    assert crawl_jobs.inspect_jobs(mine.job_id) is None
    assert crawl_jobs.inspect_jobs(theirs.job_id) is not None


def test_negative_control_without_the_purge_the_crawl_stays(fixture, monkeypatch, tmp_path):
    from kazma_core.stores import knowledge_lifecycle
    from kazma_core.web_acquire import crawl_jobs

    store = _library_store(tmp_path, monkeypatch)
    store.create_library('docs', 'Docs')
    _lifecycle_on(store, monkeypatch)
    monkeypatch.setattr(knowledge_lifecycle, '_forget_finished_crawls', lambda store, library_id, snapshot: None)
    job = _kb_crawl('docs', 'interrupted')
    assert knowledge_lifecycle.delete_library('docs')['pending'] == ['crawl_jobs']
    assert crawl_jobs.inspect_jobs(job.job_id) is not None


def test_a_journal_that_refuses_the_purge_does_not_fail_the_delete(fixture, monkeypatch, tmp_path, caplog):
    import logging

    from kazma_core.stores import knowledge_lifecycle
    from kazma_core.web_acquire import crawl_jobs

    store = _library_store(tmp_path, monkeypatch)
    store.create_library('docs', 'Docs')
    _lifecycle_on(store, monkeypatch)

    def refused(library_id, **kwargs):
        raise OSError('journal unavailable')

    monkeypatch.setattr(crawl_jobs, 'forget_library', refused)
    with caplog.at_level(logging.WARNING, logger=knowledge_lifecycle.logger.name):
        result = knowledge_lifecycle.delete_library('docs')
    assert result['deleted'] and result['crawl_jobs_removed'] is None
    assert any('stay in the crawl journal' in r.getMessage() for r in caplog.records)

def test_a_crawl_an_earlier_delete_left_leaves_the_journal(fixture, monkeypatch, tmp_path):
    """Live 2026-11-05: the Knowledge page offered Resume on crawls of three
    libraries deleted days before (Resume answers "no longer exists"). The
    monitor's scan takes them out of the journal; a running crawl and a crawl
    of a library that exists stay."""
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    store = _library_store(tmp_path, monkeypatch)
    store.create_library('kept', 'Kept')
    running = _kb_crawl('no-such-library')
    kept = _kb_crawl('kept', 'interrupted')
    left = _kb_crawl('deleted-earlier', 'interrupted')
    _REAL_COLLECT()
    assert crawl_jobs.inspect_jobs(left.job_id) is None
    assert crawl_jobs.inspect_jobs(kept.job_id) is not None
    assert crawl_jobs.inspect_jobs(running.job_id) is not None


def test_negative_control_without_the_scan_cleanup_the_crawl_stays(fixture, monkeypatch, tmp_path):
    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    monkeypatch.setattr(monitor, '_forget_gone_crawls', lambda gone: None)
    _library_store(tmp_path, monkeypatch)
    left = _kb_crawl('deleted-earlier', 'interrupted')
    _REAL_COLLECT()
    assert crawl_jobs.inspect_jobs(left.job_id) is not None


def test_a_journal_that_refuses_the_cleanup_keeps_the_scan_going(fixture, monkeypatch, tmp_path, caplog):
    import logging

    from kazma_core.tools import research_session
    from kazma_core.web_acquire import crawl_jobs

    monkeypatch.setattr(research_session, '_db_path', lambda: tmp_path / 'research.db')
    monkeypatch.setattr(monitor, '_forget_failed', False)
    _library_store(tmp_path, monkeypatch)
    left = _kb_crawl('deleted-earlier', 'interrupted')

    def refused(library_id, **kwargs):
        raise OSError('journal unavailable')

    monkeypatch.setattr(crawl_jobs, 'forget_library', refused)
    with caplog.at_level(logging.WARNING, logger=monitor.logger.name):
        assert 'job:' + left.job_id not in _REAL_COLLECT()[4]
        _REAL_COLLECT()
    said = [r for r in caplog.records if r.name == monitor.logger.name and 'stay in the' in r.getMessage()]
    assert len(said) == 1  # once, not every scan


def test_page_cap_alert_has_the_count_and_links_the_same_run(fixture):
    row = job('page_cap', sources=3)
    row.update(key='job:docs', link='/knowledge?job=docs', kind='crawl', subject='docs',
               action=dict(pages_left=8, next_pages=3, after=3))
    fixture.jobs = [row]
    assert monitor.tick(now=1000)[0]['condition'] == 'page_cap'
    card = monitor.recent_alerts('en')[0]
    assert '8 known pages' in card['reason'] and card['button_text'] == 'Fetch the next 3 pages'
    assert card['callback_id'] == 'link:/knowledge?job=docs'
    assert '8' in monitor.recent_alerts('ar')[0]['reason']
    assert not monitor.tick(now=1001)
    row.update(updated=1002, progress=['reading', 6], action=dict(pages_left=5, next_pages=3, after=6))
    assert monitor.tick(now=1002)[0]['condition'] == 'page_cap'
    assert events()[0]['resolved']
