"""Behavioral regressions from the 2026-09-30 non-meeting bug review."""

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from cortexa.api.agents import router as agent_router, update_agent
from cortexa.api.schemas import AgentUpdate
from cortexa.api.goals import strip_email_addresses
from cortexa.api.knowledge import _unique_kb_name
from cortexa.api.data import execute_data_query
from cortexa.api.schemas import DataQueryCreate
from cortexa.db.models import DataCapability, DataSource
from cortexa.data import adapter
from cortexa.memory.service import explicit_memory_candidate
from cortexa.db.models import Agent
from cortexa.web.app import serve_vue


def test_explicit_memory_fallback_preserves_provenance_and_rejects_secrets():
    source_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    item = explicit_memory_candidate('请记住：我喜欢喝乌龙茶', source_id, 'revision', user_id, '测试用户')
    assert item['content'] == '我喜欢喝乌龙茶'
    assert item['memory_kind'] == 'preference'
    assert item['source_message_id'] == source_id
    assert item['subject_id'] == user_id
    assert explicit_memory_candidate('请记住：我的密码是 abc123', source_id, 'revision', user_id, '测试用户') is None
    assert explicit_memory_candidate('请记住明天开会', source_id, 'revision', user_id, '测试用户') is None


def test_task_words_inside_email_do_not_trigger_routing():
    cleaned = strip_email_addresses('请把说明发给 admin@bugtest-调研员.com')
    assert '调研' not in cleaned
    assert '请把说明发给' in cleaned
    assert '调研' in strip_email_addresses('请调研后发给 admin@example.com')


def test_unknown_api_get_never_serves_spa():
    with pytest.raises(HTTPException) as error:
        asyncio.run(serve_vue(None, 'api/unknown/unknown'))
    assert error.value.status_code == 404


def test_agent_update_accepts_put_and_patch():
    routes = [r for r in agent_router.routes if r.path == '/agents/{agent_id}']
    methods = set().union(*(r.methods for r in routes))
    assert {'PUT', 'PATCH'} <= methods


def test_binding_only_update_keeps_published_agent_available():
    agent = Agent(id=uuid.uuid4(), workspace_id=uuid.uuid4(), name='测试', role='研究员', agent_type='llm', status='active', knowledge_base_ids=[])
    db = AsyncMock()
    db.get.return_value = agent
    asyncio.run(update_agent(agent.id, AgentUpdate(knowledge_base_ids=[uuid.uuid4()]), db))
    assert agent.status == 'active'
    asyncio.run(update_agent(agent.id, AgentUpdate(name='新名称'), db))
    assert agent.status == 'draft'


@pytest.mark.parametrize('name', [' ', '\n\t', 'bad/name'])
def test_invalid_knowledge_base_name_rejected(name):
    with pytest.raises(HTTPException) as error:
        asyncio.run(_unique_kb_name(AsyncMock(), uuid.uuid4(), None, name))
    assert error.value.status_code == 400


def test_duplicate_knowledge_base_name_rejected():
    db = AsyncMock()
    db.scalar.return_value = uuid.uuid4()
    with pytest.raises(HTTPException) as error:
        asyncio.run(_unique_kb_name(db, uuid.uuid4(), None, ' Existing '))
    assert error.value.status_code == 409


def test_manual_query_returns_rows_without_persisting_them(monkeypatch):
    from cortexa.api import data as data_api
    workspace_id, source_id = uuid.uuid4(), uuid.uuid4()
    capability = SimpleNamespace(id=uuid.uuid4(), workspace_id=workspace_id, data_source_id=source_id, query_template='SELECT 1', row_limit=10, timeout_seconds=5)
    source = SimpleNamespace(id=source_id, credential_id=None, type='postgres', config={})
    db = AsyncMock()
    db.get.side_effect = lambda model, _: capability if model is DataCapability else source if model is DataSource else None
    def add(audit):
        audit.id = uuid.uuid4()
        audit.created_at = datetime.now(timezone.utc)
    db.add = Mock(side_effect=add)
    run_query = AsyncMock(return_value={'success': True, 'data': [{'answer': 42}], 'row_count': 1, 'columns': ['answer'], 'duration_ms': 3, 'error': None})
    monkeypatch.setattr(data_api, 'execute_query', run_query)
    result = asyncio.run(execute_data_query(DataQueryCreate(data_capability_id=str(capability.id)), db, str(workspace_id)))
    assert result['data'] == [{'answer': 42}]
    assert result['output_result'] == {'row_count': 1, 'columns': ['answer']}
    assert run_query.await_args.kwargs['read_only'] is True


class FakeConnection:
    def __init__(self, reject=False, error='password authentication failed'):
        self.reject = reject
        self.error = error

    async def __aenter__(self):
        if self.reject:
            raise RuntimeError(self.error)
        return self

    async def __aexit__(self, *_):
        return False

    async def execute(self, *_):
        return SimpleNamespace(scalar=lambda: 1)


class FakeEngine:
    def __init__(self, reject=False, error='password authentication failed'):
        self.reject = reject
        self.error = error

    def connect(self):
        return FakeConnection(self.reject, self.error)

    async def dispose(self):
        pass


@pytest.mark.parametrize(
    'probe_reject,probe_error,expected,verified',
    [
        # Trust-auth database: a random password also connects, so the real
        # credential is unverifiable — a warning on a successful connection,
        # not a failure that flips the source to error and blocks sync-schema.
        (False, None, True, False),
        # Password-auth database: the probe is rejected for its password, so
        # the real credential was genuinely checked.
        (True, 'password authentication failed', True, True),
        # The probe failed for an unrelated reason: verification is impossible.
        (True, 'connection refused', False, False),
    ],
)
def test_postgres_test_connection_distinguishes_unverifiable_from_failed(
    monkeypatch, probe_reject, probe_error, expected, verified
):
    engines = [FakeEngine(), FakeEngine(probe_reject, probe_error)]
    monkeypatch.setattr(adapter, 'decrypt_dict', lambda _: {'username': 'test', 'password': 'secret'})
    monkeypatch.setattr(adapter, 'create_async_engine', lambda *_args, **_kwargs: engines.pop(0))
    result = asyncio.run(adapter.test_connection('postgres', {'host': '127.0.0.1', 'database': 'test'}, 'encrypted'))
    assert result['success'] is expected
    assert result['password_verified'] is verified
    assert not engines
