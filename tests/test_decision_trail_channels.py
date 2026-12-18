"""
The trail entries written through the Enterprise channels (MCP, the AI REST
API, Slack and the Teams bot), and parity between channels.

Every channel now goes through decision_lifecycle.py. The same status change
through any channel writes the same history entry apart from `channel` and
the AI client's reference; creation writes a `created` entry. The behaviour
each channel had before is otherwise unchanged (its own tests pin it).
"""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import decision_lifecycle
from tests.mcp_test_utils import mcp_space_id
from models import (
    db, User, Tenant, TenantMembership, SystemConfig, GlobalRole, MaturityState, Space,
    ArchitectureDecision, DecisionHistory, OAuthClient, OAuthGrant, SlackWorkspace, SlackUserMapping,
    TeamsWorkspace, TeamsUserMapping,
)

try:
    from ee.backend.ai import AIApiKeyService
    from ee.backend.ai.mcp.server import MCPToolHandler, OAuthCredential
    from ee.backend.slack.slack_security import encrypt_token
    from ee.backend.slack.slack_service import SlackService
    from ee.backend.teams.teams_service import TeamsService
    EE_AVAILABLE = True
except ImportError:
    EE_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not EE_AVAILABLE or os.environ.get('DECISION_RECORDS_EDITION', 'community') != 'enterprise',
    reason='Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules',
)

# What a status change from proposed to accepted records, whatever the channel
STATUS_CHANGE = {
    'event_type': 'status_changed', 'previous_status': 'proposed', 'new_status': 'accepted',
    'changed_fields': '[]', 'status': 'proposed', 'title': 'Decision 1', 'related_decision_id': None,
}


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _event(entry):
    return {
        'event_type': entry.event_type, 'previous_status': entry.previous_status, 'new_status': entry.new_status,
        'changed_fields': entry.changed_fields, 'status': entry.status, 'title': entry.title,
        'related_decision_id': entry.related_decision_id,
    }


def _make_decision(tenant, user, number=1, status='proposed'):
    decision = ArchitectureDecision(
        title=f'Decision {number}', context='Context', decision='Decided', consequences='Consequences',
        status=status, domain=tenant.domain, tenant_id=tenant.id, created_by_id=user.id, decision_number=number)
    db.session.add(decision)
    db.session.commit()
    return decision


def run(coro):
    return asyncio.run(coro)


# ============================================================================
# MCP
# ============================================================================

class TestMcpTrail:

    @pytest.fixture
    def tenant(self, session, sample_tenant):
        sample_tenant.ai_features_enabled = True
        sample_tenant.ai_external_access_enabled = True
        sample_tenant.ai_log_interactions = False
        session.commit()
        return sample_tenant

    @pytest.fixture
    def key_handler(self, session, sample_user, tenant, sample_membership):
        api_key, _ = AIApiKeyService.create_key(sample_user, tenant, 'Claude on my laptop',
                                                scopes=['read', 'search', 'write'])
        return api_key, MCPToolHandler(api_key, tenant, sample_user)

    def _oauth_handler(self, tenant, user, client_id):
        client = OAuthClient(client_id=client_id, client_name='Says it is famous', redirect_uris=[])
        db.session.add(client)
        db.session.flush()
        grant = OAuthGrant(public_id=f'grant-{client.id}', user_id=user.id, tenant_id=tenant.id,
                           oauth_client_id=client.id, resource='https://decisions.example/api/mcp',
                           scopes=['decisions:read', 'decisions:write'],
                           expires_at=datetime.now(timezone.utc) + timedelta(days=30))
        db.session.add(grant)
        db.session.commit()
        return grant, MCPToolHandler(OAuthCredential(grant), tenant, user)

    def test_status_change_parity(self, session, key_handler, sample_decision, sample_user):
        api_key, handler = key_handler
        ok, result = handler.execute_tool('update_decision_status', {'id': 'ADR-1', 'status': 'accepted',
                                                                     'reason': 'Agreed'})
        assert ok, result

        [entry] = _entries(sample_decision.id)
        assert _event(entry) == {**STATUS_CHANGE, 'title': 'Test Decision'}
        assert entry.channel == 'mcp'
        assert (entry.client_ref_kind, entry.client_ref_id) == ('api_key', api_key.id)
        assert entry.changed_by_id == sample_user.id

    def test_create_writes_a_created_entry(self, session, key_handler, sample_user):
        api_key, handler = key_handler
        ok, result = handler.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler.tenant.id),
            'title': 'Adopt feature flags', 'context': 'c', 'decision': 'd', 'consequences': 'q'})
        assert ok, result

        [entry] = _entries(result['decision']['id'])
        assert (entry.event_type, entry.new_status, entry.channel) == ('created', 'proposed', 'mcp')
        assert (entry.client_ref_kind, entry.client_ref_id) == ('api_key', api_key.id)

    def test_create_superseding_writes_superseded_on_the_older(self, session, key_handler, sample_decision):
        _, handler = key_handler
        ok, result = handler.execute_tool('create_decision', {
            'space_id': mcp_space_id(handler.tenant.id),
            'title': 'Newer', 'context': 'c', 'decision': 'd', 'consequences': 'q', 'supersedes_id': 'ADR-1'})
        assert ok, result

        older = _entries(sample_decision.id)[-1]
        assert older.event_type == 'superseded'
        assert older.related_decision_id == result['decision']['id']
        assert older.channel == 'mcp'

    def test_link_and_supersede(self, session, key_handler, tenant, sample_user, sample_decision):
        api_key, handler = key_handler
        newer = _make_decision(tenant, sample_user, number=2, status='accepted')

        ok, _ = handler.execute_tool('link_decisions', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(sample_decision.id),
            'relationship_type': 'depends_on'})
        assert ok
        link = _entries(newer.id)[-1]
        assert link.event_type == 'relationship_changed'
        assert json.loads(link.changed_fields) == ['relationships']
        assert link.related_decision_id == sample_decision.id
        assert link.change_reason.startswith('Updated relationship depends_on to ')

        ok, _ = handler.execute_tool('supersede_decision', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(sample_decision.id),
            'notes': 'Replaced'})
        assert ok
        assert [e.event_type for e in _entries(newer.id)] == ['relationship_changed', 'relationship_changed']
        superseded = _entries(sample_decision.id)[-1]
        assert (superseded.event_type, superseded.previous_status, superseded.new_status) == (
            'superseded', 'proposed', 'superseded')
        assert (superseded.client_ref_kind, superseded.client_ref_id) == ('api_key', api_key.id)

    def test_get_decision_history_returns_the_event_fields(self, session, key_handler, sample_decision):
        _, handler = key_handler
        handler.execute_tool('update_decision_status', {'id': 'ADR-1', 'status': 'accepted', 'reason': 'Agreed'})

        ok, result = handler.execute_tool('get_decision_history', {'id': 'ADR-1'})
        assert ok
        [item] = result['history']
        assert item['event_type'] == 'status_changed'
        assert (item['previous_status'], item['new_status']) == ('proposed', 'accepted')
        assert item['channel'] == 'mcp'
        assert item['client_name'] == 'Claude on my laptop'
        assert item['changed_fields'] == []
        assert item['derived'] is False

    def test_get_decision_history_derives_old_rows_across_pages(self, session, key_handler, sample_decision,
                                                                 sample_user):
        from models import save_history
        _, handler = key_handler
        save_history(sample_decision, 'Old', sample_user)
        session.flush()
        sample_decision.title = 'Renamed'
        session.commit()
        handler.execute_tool('update_decision_status', {'id': 'ADR-1', 'status': 'accepted', 'reason': 'Agreed'})

        ok, result = handler.execute_tool('get_decision_history', {'id': 'ADR-1', 'limit': 1, 'offset': 1})
        assert ok
        [old] = result['history']
        assert old['change_reason'] == 'Old'
        assert old['derived'] is True
        assert (old['event_type'], old['changed_fields']) == ('edited', ['title'])

    @pytest.mark.parametrize('client_id, shown', [
        ('https://chatgpt.com/oauth/client.json', 'ChatGPT (OpenAI)'),
        ('https://unknown.example/client.json', 'an AI client'),
    ])
    def test_oauth_apps_are_recorded_by_grant_and_named_only_when_known(
            self, session, tenant, sample_user, sample_membership, sample_decision, client_id, shown):
        grant, handler = self._oauth_handler(tenant, sample_user, client_id)
        ok, result = handler.execute_tool('update_decision_status', {'id': 'ADR-1', 'status': 'accepted',
                                                                     'reason': 'Agreed'})
        assert ok, result

        [entry] = _entries(sample_decision.id)
        assert (entry.client_ref_kind, entry.client_ref_id) == ('oauth_grant', grant.id)
        _, history = handler.execute_tool('get_decision_history', {'id': 'ADR-1'})
        assert history['history'][0]['client_name'] == shown


# ============================================================================
# AI REST API (through the real app)
# ============================================================================

class TestRestTrail:

    @pytest.fixture
    def real_app(self):
        os.environ.setdefault('FLASK_ENV', 'testing')
        import app as flask_app
        flask_app.app.config['TESTING'] = True
        with flask_app.app.app_context():
            db.create_all()
            yield flask_app.app
            db.session.remove()
            db.drop_all()

    @pytest.fixture
    def setup(self, real_app):
        for key in (SystemConfig.KEY_AI_FEATURES_ENABLED, SystemConfig.KEY_AI_MCP_SERVER_ENABLED,
                    SystemConfig.KEY_AI_EXTERNAL_API_ENABLED):
            SystemConfig.set(key, 'true')
        tenant = Tenant(domain='rest.test', name='Rest', status='active', maturity_state=MaturityState.BOOTSTRAP,
                        ai_features_enabled=True, ai_external_access_enabled=True, ai_log_interactions=False)
        db.session.add(tenant)
        db.session.flush()
        user = User(email='member@rest.test', sso_domain='rest.test', auth_type='local', email_verified=True)
        user.set_name(first_name='Mem', last_name='Ber')
        db.session.add(user)
        db.session.flush()
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=GlobalRole.USER))
        db.session.commit()
        api_key, secret = AIApiKeyService.create_key(user, tenant, 'Custom GPT', scopes=['read', 'search', 'write'])
        return {'tenant': tenant, 'user': user, 'key': api_key, 'secret': secret,
                'decision': _make_decision(tenant, user)}

    def test_status_change_parity(self, real_app, setup):
        client = real_app.test_client()
        response = client.put(f"/api/ai/decisions/{setup['decision'].id}/status",
                              json={'status': 'accepted', 'reason': 'Agreed'},
                              headers={'Authorization': f"Bearer {setup['secret']}"})
        assert response.status_code == 200, response.get_json()

        [entry] = _entries(setup['decision'].id)
        assert _event(entry) == STATUS_CHANGE
        assert entry.channel == 'api'
        assert (entry.client_ref_kind, entry.client_ref_id) == ('api_key', setup['key'].id)

    def test_create_and_history(self, real_app, setup):
        client = real_app.test_client()
        headers = {'Authorization': f"Bearer {setup['secret']}"}
        created = client.post('/api/ai/decisions', headers=headers, json={
            'title': 'Use queues', 'context': 'c', 'decision': 'd', 'consequences': 'q'}).get_json()
        decision_id = created['decision']['id']
        [entry] = _entries(decision_id)
        assert (entry.event_type, entry.channel, entry.client_ref_kind) == ('created', 'api', 'api_key')

        history = client.get(f'/api/ai/decisions/{decision_id}/history', headers=headers).get_json()
        [item] = history['history']
        assert (item['event_type'], item['channel'], item['client_name']) == ('created', 'api', 'Custom GPT')
        assert item['new_status'] == 'proposed'

        schema = client.get('/api/ai/openapi.json').get_json()
        entry_schema = schema['components']['schemas']['HistoryEntry']['properties']
        assert {'event_type', 'previous_status', 'new_status', 'changed_fields', 'channel'} <= set(entry_schema)


# ============================================================================
# Slack
# ============================================================================

class TestSlackTrail:

    @pytest.fixture
    def service(self, session, sample_user, sample_tenant, sample_membership, monkeypatch):
        from ee.backend.slack import slack_service
        monkeypatch.setattr(slack_service, 'WebClient', MagicMock())
        workspace = SlackWorkspace(
            tenant_id=sample_tenant.id, workspace_id='T-TRAIL', workspace_name='Trail',
            bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True, notifications_enabled=False,
            notify_on_create=False, notify_on_status_change=False)
        db.session.add(workspace)
        db.session.flush()
        db.session.add(SlackUserMapping(slack_workspace_id=workspace.id, slack_user_id='U1',
                                        slack_email=sample_user.email, user_id=sample_user.id,
                                        link_method='auto_email'))
        db.session.commit()
        return SlackService(workspace)

    def test_status_change_parity(self, session, service, sample_decision, sample_user):
        payload = {
            'type': 'view_submission', 'team': {'id': 'T-TRAIL'}, 'user': {'id': 'U1'},
            'view': {'callback_id': 'change_status',
                     'private_metadata': f'{sample_decision.id}:{sample_user.id}:C1',
                     'state': {'values': {'status_block': {'new_status': {'selected_option': {'value': 'accepted'}}},
                                          'note_block': {'note': {'value': 'Agreed in the channel'}}}}},
        }
        with patch('threading.Thread'):
            response = service.handle_interaction(payload)
        assert response == {'response_action': 'clear'}, response

        [entry] = _entries(sample_decision.id)
        assert _event(entry) == {**STATUS_CHANGE, 'title': 'Test Decision'}
        assert entry.channel == 'slack'
        assert entry.client_ref_kind is None
        # Step 1b: the person's note (was the fixed text 'Status changed from Slack')
        assert entry.change_reason == 'Agreed in the channel'

    def test_create_writes_a_created_entry(self, session, service, sample_user):
        payload = {
            'user': {'id': 'U1'},
            'view': {'callback_id': 'create_decision', 'private_metadata': f'{sample_user.id}:C1',
                     'state': {'values': {'title_block': {'title': {'value': 'From Slack'}}}}},
        }
        service._create_decision_from_modal(payload)

        decision = ArchitectureDecision.query.filter_by(title='From Slack').one()
        [entry] = _entries(decision.id)
        assert (entry.event_type, entry.channel, entry.new_status) == ('created', 'slack', 'proposed')
        assert decision.updated_by_id == sample_user.id


# ============================================================================
# Teams bot
# ============================================================================

MS_TENANT = '11111111-1111-1111-1111-111111111111'
OID = 'aaaaaaaa-0000-0000-0000-000000000001'


class TestTeamsTrail:

    @pytest.fixture
    def world(self, session):
        tenant = Tenant(domain='teams.example', name='Teams', status='active',
                        maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(tenant)
        db.session.flush()
        db.session.add(Space(tenant_id=tenant.id, name='General', is_default=True))
        user = User(email='alice@teams.example', sso_domain='teams.example', auth_type='teams', email_verified=True)
        user.set_name(first_name='Alice', last_name='Example')
        db.session.add(user)
        db.session.flush()
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=GlobalRole.USER))
        workspace = TeamsWorkspace(ms_tenant_id=MS_TENANT, is_active=True, tenant_id=tenant.id)
        db.session.add(workspace)
        db.session.flush()
        db.session.add(TeamsUserMapping(teams_workspace_id=workspace.id, aad_object_id=OID,
                                        aad_user_principal_name=user.email, user_id=user.id,
                                        link_method='auto_linked'))
        db.session.commit()
        service = TeamsService(workspace)

        async def capture(*args, **kwargs):
            return True
        service.send_reply = capture
        service.update_message = capture
        service.get_member_info = AsyncMock(side_effect=lambda activity: dict(activity.get('from') or {}))
        service.get_user_by_entra_id = AsyncMock(return_value={})
        service._send_creation_notification = AsyncMock(return_value=True)
        return {'tenant': tenant, 'user': user, 'service': service, 'decision': _make_decision(tenant, user)}

    @staticmethod
    def _invoke(service, data):
        return run(service.handle_invoke({
            'type': 'invoke', 'name': 'task/submit', 'id': 'activity-1', 'channelId': 'msteams',
            'serviceUrl': 'https://smba.trafficmanager.net/emea/',
            'channelData': {'tenant': {'id': MS_TENANT}},
            'conversation': {'id': 'conversation-1', 'tenantId': MS_TENANT},
            'from': {'id': '29:sender', 'name': 'Alice Example', 'aadObjectId': OID},
            'recipient': {'id': '28:bot'}, 'value': {'data': data},
        }))

    def test_status_change_parity(self, world):
        self._invoke(world['service'], {'action': 'submit_status_change', 'decision_id': world['decision'].id,
                                        'new_status': 'accepted'})

        [entry] = _entries(world['decision'].id)
        assert _event(entry) == STATUS_CHANGE
        assert entry.channel == 'teams'
        assert entry.change_reason is None
        assert entry.changed_by_id == world['user'].id

    def test_create_writes_a_created_entry(self, world):
        self._invoke(world['service'], {'action': 'submit_decision', 'title': 'From Teams', 'status': 'proposed'})

        decision = ArchitectureDecision.query.filter_by(title='From Teams').one()
        [entry] = _entries(decision.id)
        assert (entry.event_type, entry.channel) == ('created', 'teams')
        assert decision.updated_by_id is None, 'the Teams bot has always left updated_by empty'
        assert decision.decision_number == 2
