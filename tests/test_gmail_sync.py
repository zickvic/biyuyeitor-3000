from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from app import gmail_sync as sync
from app.gmail_import import prepare
from app.supabase_store import RPCError
from test_gmail_import import context, message, OWNER, NOW
from test_supabase_store import persist

PROJECT = 'https://personal-test.supabase.co'


class MemoryStore:
    owner = OWNER
    url = PROJECT
    def __init__(self):
        self.context = context()
        self.calls = []
        self.fail = None
    def rpc(self, name, **kw):
        self.calls.append((name, kw))
        if name == 'finance_gmail_context':
            return deepcopy(self.context)
        assert name == 'finance_apply_gmail'
        if self.fail:
            raise self.fail
        assert kw['p_expected'] == self.context
        persist(self.context['snapshot'], kw['p_events'])


def fake_gmail(monkeypatch, pages, messages=None):
    service = Mock()
    api = service.users.return_value.messages.return_value
    api.list.return_value.execute.side_effect = pages
    api.get.side_effect = lambda **kw: Mock(**{'execute.return_value': {'id': kw['id']}})
    messages = messages or {}
    monkeypatch.setattr(sync, 'parse_raw', lambda raw, include_body: dict(messages.get(raw['id'], message(raw['id'])), bank='santander'))
    return service, api


def listing(ids, token=None):
    return dict(messages=[dict(id=x) for x in ids], **({'nextPageToken': token} if token else {}))


def test_config_is_explicit_and_opt_in(monkeypatch):
    for k, v in dict(GMAIL_IMPORT_USER_ID=OWNER, WEB_ALLOWED_USER_IDS=OWNER,
                     SUPABASE_URL=PROJECT, SUPABASE_SECRET_KEY='sb_secret_test').items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv('GMAIL_SYNC_ENABLED', raising=False)
    assert sync.target_from_env().owner == OWNER
    with pytest.raises(sync.SyncError, match='configuration'):
        sync.target_from_env(apply=True)
    monkeypatch.setenv('GMAIL_SYNC_ENABLED', '1')
    assert sync.target_from_env(apply=True).owner == OWNER
    monkeypatch.setenv('WEB_ALLOWED_USER_IDS', str(uuid4()))
    with pytest.raises(sync.SyncError, match='configuration'):
        sync.target_from_env(apply=True)


def test_collect_pages_skip_known_dedupe_oldest_first(monkeypatch):
    c = context()
    known = c['snapshot']['events'][0]['message_id'] if c['snapshot']['events'] else 'known'
    if not c['snapshot']['events']:
        c['snapshot']['events'].append({'message_id': known})
    service, api = fake_gmail(monkeypatch, [listing(['newest', known, 'middle'], 'p2'), listing(['middle', 'oldest'])])
    rows, stats = sync.collect(service, c, limit=2)
    assert [x['message_id'] for x in rows] == ['oldest', 'middle']
    assert stats == dict(listed=4, unseen=3, fetched=2, ignored=0, remaining=1)
    assert api.list.call_args_list[1].kwargs['pageToken'] == 'p2'
    assert 'after:' in api.list.call_args_list[0].kwargs['q']
    assert not any(c.kwargs['id'] == known for c in api.get.call_args_list)


def test_repeated_page_token_fails_without_writes(monkeypatch):
    store = MemoryStore()
    service, api = fake_gmail(monkeypatch, [listing(['x'], 'same'), listing(['y'], 'same')])
    with pytest.raises(sync.SyncError, match='pagination_failed'):
        sync.synchronize(store, lambda **kw: service, apply=True, now=NOW)
    assert [n for n, _ in store.calls] == ['finance_gmail_context']
    assert not api.get.called


def test_dry_run_no_commit_then_commit_and_replay(monkeypatch):
    store = MemoryStore()
    service, _ = fake_gmail(monkeypatch, [listing(['bank-new']), listing(['bank-new']), listing(['bank-new'])])
    preview = sync.synchronize(store, lambda **kw: service, now=NOW)
    assert preview['mode'] == 'dry_run' and preview['new_journals'] == 1
    assert [n for n, _ in store.calls] == ['finance_gmail_context']
    applied = sync.synchronize(store, lambda **kw: service, apply=True, now=NOW)
    assert applied['new_journals'] == 1
    replay = sync.synchronize(store, lambda **kw: service, apply=True, now=NOW)
    assert replay['fetched'] == replay['new_journals'] == replay['writes'] == 0
    assert sum(n == 'finance_apply_gmail' for n, _ in store.calls) == 1


def test_stale_context_no_blind_retry(monkeypatch):
    store = MemoryStore(); store.fail = RPCError('finance_apply_gmail', 409, '40001')
    service, _ = fake_gmail(monkeypatch, [listing(['bank-new'])])
    with pytest.raises(sync.SyncError, match='stale_context'):
        sync.synchronize(store, lambda **kw: service, apply=True, now=NOW)
    assert [n for n, _ in store.calls] == ['finance_gmail_context','finance_apply_gmail']


def test_gmail_authorization_failure_redacted():
    store = MemoryStore()
    def fail(**kw):
        raise RuntimeError('sensitive error detail')
    with pytest.raises(sync.SyncError, match='^gmail_authorization$'):
        sync.synchronize(store, fail, apply=True, now=NOW)
    assert len(store.calls) == 1


def test_status_is_owner_and_project_scoped_and_fresh(tmp_path, monkeypatch):
    path = tmp_path/'status.json'
    monkeypatch.setenv('GMAIL_IMPORT_USER_ID', OWNER)
    monkeypatch.setenv('GMAIL_SYNC_ENABLED', '1')
    monkeypatch.setenv('GMAIL_FALLBACK_HOURS', '4')
    assert sync.public_status(OWNER, PROJECT, path)['state'] == 'waiting'
    data = dict(owner=OWNER, project=PROJECT, state='success', last_attempt=NOW.isoformat(),
                last_success=NOW.isoformat(), counts={'new_journals':1})
    sync.write_status(data, path)
    assert sync.public_status(OWNER, PROJECT, path, NOW)['state'] == 'success'
    assert 'owner' not in sync.public_status(OWNER, PROJECT, path, NOW)
    assert sync.public_status(
        OWNER, PROJECT, path, NOW + timedelta(minutes=16)
    )['state'] == 'success'

    assert sync.public_status(
        OWNER, PROJECT, path, NOW + timedelta(hours=4)
    )['state'] == 'success'

    assert sync.public_status(
        OWNER, PROJECT, path, NOW + timedelta(hours=4, minutes=11)
    )['state'] == 'stale'
    assert sync.public_status(str(uuid4()), PROJECT, path)['state'] == 'disabled'
    assert sync.public_status(OWNER, 'https://other.supabase.co', path)['state'] == 'waiting'
    monkeypatch.setenv('GMAIL_SYNC_ENABLED','0')
    assert sync.public_status(OWNER, PROJECT, path)['state'] == 'disabled'


def test_status_preserves_success_on_failure_and_dry_run(tmp_path, monkeypatch):
    store = MemoryStore(); path = tmp_path/'status.json'
    values = dict(mode='applied', fetched=1, writes=1, new_journals=1, pending_reviews=0, remaining=0)
    monkeypatch.setattr(sync, 'synchronize', lambda *a, **kw: values)
    sync.execute(store, apply=True, path=path)
    before = path.read_text()
    sync.execute(store, apply=False, path=path)
    assert path.read_text() == before
    def fail(*a, **kw): raise sync.SyncError('gmail_authorization')
    monkeypatch.setattr(sync, 'synchronize', fail)
    with pytest.raises(sync.SyncError): sync.execute(store, apply=True, path=path)
    data = json.loads(path.read_text())
    assert data['state'] == 'error' and data['error'] == 'gmail_authorization'
    assert data['last_success'] == json.loads(before)['last_success']


def test_process_lock(tmp_path):
    path = tmp_path/'sync.lock'
    with sync.exclusive(path):
        with pytest.raises(sync.SyncError, match='already_running'):
            with sync.exclusive(path): pass
    with sync.exclusive(path): pass


def platform_message(mid, amount, description, date='04/12/2026', last4='0504'):
    m = message(mid, date, last4)
    m['body_text'] = m['body_text'].replace('COMERCIO PRUEBA',description).replace('$190.00','$'+amount)
    return m


def test_provisional_later_final_held_for_review():
    c=context()
    p=prepare(c,[platform_message('pending','79.96','UBR* PENDING.UBER.COM')],OWNER,NOW)
    assert p['new_journals']==1
    persist(c['snapshot'],p['changes'])
    p=prepare(c,[platform_message('final','86.50','UBER')],OWNER,NOW)
    assert p['new_journals']==0 and p['changes'][0]['reason']=='possible_provisional_notification'


def test_distinct_platform_without_pending_marker_can_post():
    c=context()
    p=prepare(c,[platform_message('first','79.96','UBER'),platform_message('second','86.50','UBER')],OWNER,NOW)
    assert p['new_journals']==2


def test_explicit_detailed_preview_is_read_only(monkeypatch):
    store = MemoryStore()
    service, _ = fake_gmail(monkeypatch, [listing(['bank-new'])])
    p = sync.synchronize(store, lambda **kw: service, now=NOW, details=True)
    assert p['changes'][0]['message_id'] == 'bank-new'
    assert p['before']['net_worth'] != p['after']['net_worth']
    assert len(store.calls) == 1
    with pytest.raises(ValueError, match='dry run'):
        sync.synchronize(store, apply=True, details=True)


def test_uninitialized_profile_does_not_access_gmail():
    store = MemoryStore(); store.context['snapshot']['profile'] = None
    service = Mock()
    with pytest.raises(sync.SyncError, match='profile_not_initialized'):
        sync.synchronize(store, service, apply=True, now=NOW)
    assert not service.called
    assert len(store.calls) == 1


def test_status_api_only_returns_public_status(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.web import app, owner_store
    store = MemoryStore(); store.snapshot = lambda: store.context['snapshot']
    monkeypatch.setattr(sync, 'STATUS_PATH', tmp_path/'status.json')
    monkeypatch.setenv('GMAIL_IMPORT_USER_ID', OWNER)
    monkeypatch.setenv('GMAIL_SYNC_ENABLED','1')
    sync.write_status(dict(owner=OWNER, project=PROJECT, state='success',
        last_attempt=sync.timestamp(),last_success=sync.timestamp(),counts={'new_journals':0}))
    assert TestClient(app).get('/api/status').status_code==401
    app.dependency_overrides[owner_store]=lambda:store
    try:
        r=TestClient(app).get('/api/status')
        assert r.status_code==200 and r.json()['gmail_sync']['state']=='success'
        assert 'owner' not in r.json()['gmail_sync'] and 'project' not in r.json()['gmail_sync']
    finally:
        app.dependency_overrides.pop(owner_store,None)
