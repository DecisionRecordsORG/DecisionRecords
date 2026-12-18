"""
The decision integrity rules through the Enterprise channels: the MCP server
(API keys and OAuth-connected apps), the AI REST API, Slack, the Teams bot and
the Teams tab (Enterprise Edition).

Each channel: the status rules and their refusals, the note (required for AI
clients; for people only when the organisation says so), each value of "who may
change a status", creating (proposed or accepted, the duplicate guard,
idempotency keys for AI clients), the new unlink_decisions tool, and the one
notification rule (email and Slack after the commit, except that Slack does not
post about its own action). Locked text (accepted_text_policy) applies to
channels that edit a decision's text, which is the web app only: none of these
channels can edit text, so it is pinned in test_decision_rules_web.py.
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
    db, User, Tenant, TenantMembership, TenantSettings, SystemConfig, GlobalRole, MaturityState, Space,
    ArchitectureDecision, DecisionHistory, DecisionRelationship, OAuthClient, OAuthGrant, SlackWorkspace,
    SlackUserMapping, TeamsWorkspace, TeamsUserMapping, sync_decision_relationships,
)

try:
    from ee.backend.ai import AIApiKeyService
    from ee.backend.ai.mcp.server import MCPToolHandler, OAuthCredential
    from ee.backend.ai.mcp.tools import get_tools, get_tool_by_name, validate_tool_input
    from ee.backend.slack.slack_security import encrypt_token
    from ee.backend.slack.slack_service import SlackService
    from ee.backend.teams.teams_service import TeamsService
    from ee.backend.teams.teams_cards import build_create_decision_form_card, build_status_change_form_card
    EE_AVAILABLE = True
except ImportError:
    EE_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not EE_AVAILABLE or os.environ.get('DECISION_RECORDS_EDITION', 'community') != 'enterprise',
    reason='Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules',
)

EMAIL_NEW = 'notifications.notify_subscribers_new_decision'
EMAIL_UPDATED = 'notifications.notify_subscribers_decision_updated'
SLACK_CREATED = 'ee.backend.slack.slack_service.notify_decision_created'
SLACK_STATUS = 'ee.backend.slack.slack_service.notify_decision_status_changed'
AUTHORITY = {
    'members': {'member', 'owner', 'steward'},
    'owner_and_stewards': {'owner', 'steward'},
    'stewards': {'steward'},
}


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()


def _member(tenant, email, role=GlobalRole.USER):
    user = User(email=email, sso_domain=tenant.domain, auth_type='local', email_verified=True)
    user.set_name(first_name=email.split('@')[0].title(), last_name='Person')
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    db.session.commit()
    return user


def _decision(tenant, creator, status='proposed', title=None, owner=None):
    outcome = decision_lifecycle.create_decision(
        domain=tenant.domain, tenant_id=tenant.id, title=title or f'Decision {datetime.now().timestamp()}',
        context='Context', decision='Decided', consequences='Consequences', actor=creator,
        channel='web', allow_duplicate=True, owner_id=owner.id if owner else None)
    db.session.commit()
    decision = outcome.decision
    if status in ('accepted', 'archived'):
        decision_lifecycle.change_status(decision, status, actor=creator, channel='web')
        db.session.commit()
    return decision


def _supersede(newer, older, actor):
    sync_decision_relationships(newer, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                actor=actor, channel='web')
    db.session.commit()


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def org(session):
    """An organisation with AI access on, a member, an owner and a steward (mature, so roles count)."""
    tenant = Tenant(domain='rules.example', name='Rules', status='active', maturity_state=MaturityState.MATURE,
                    ai_features_enabled=True, ai_external_access_enabled=True, ai_log_interactions=False)
    db.session.add(tenant)
    db.session.commit()
    db.session.add(Space(tenant_id=tenant.id, name='General', is_default=True))
    db.session.commit()
    return {
        'tenant': tenant,
        'member': _member(tenant, 'member@rules.example'),
        'owner': _member(tenant, 'owner@rules.example'),
        'steward': _member(tenant, 'steward@rules.example', GlobalRole.STEWARD),
    }


def _mcp(org, who='member'):
    api_key, _ = AIApiKeyService.create_key(org[who], org['tenant'], f'{who} key',
                                            scopes=['read', 'search', 'write'])
    return MCPToolHandler(api_key, org['tenant'], org[who])


# ============================================================================
# MCP
# ============================================================================

class TestMcpTools:

    def test_fifteen_tools_with_unlink(self):
        names = [tool['name'] for tool in get_tools()]
        assert len(names) == 15 and names[-1] == 'unlink_decisions'
        unlink = get_tool_by_name('unlink_decisions')
        assert unlink['inputSchema']['required'] == [
            'source_decision_id', 'target_decision_id', 'relationship_type', 'note']
        assert unlink['annotations']['destructiveHint'] is True
        assert unlink['annotations']['readOnlyHint'] is False

    def test_update_status_requires_a_reason_and_accepts_note(self):
        schema = get_tool_by_name('update_decision_status')['inputSchema']
        assert schema['required'] == ['id', 'status', 'reason']
        assert {'reason', 'note'} <= set(schema['properties'])

    def test_create_takes_idempotency_key_and_allow_duplicate(self):
        tool = get_tool_by_name('create_decision')
        properties = tool['inputSchema']['properties']
        assert properties['idempotency_key']['maxLength'] == 200
        assert properties['allow_duplicate']['type'] == 'boolean'
        assert 'Calling this twice creates two records' not in tool['description']
        assert 'idempotency_key' in tool['description']

    def test_supersede_needs_notes(self):
        assert 'notes' in get_tool_by_name('supersede_decision')['inputSchema']['required']

    def test_boolean_is_validated(self):
        error = validate_tool_input('create_decision', {
            'space_id': 1, 'title': 't', 'context': 'c', 'decision': 'd', 'consequences': 'q',
            'allow_duplicate': 'yes'})
        assert error == "Field 'allow_duplicate' must be true or false"

    def test_server_instructions_mention_the_rules(self):
        from ee.backend.ai.mcp.server import MCP_INSTRUCTIONS
        assert 'unlink_decisions' in MCP_INSTRUCTIONS and 'idempotency_key' in MCP_INSTRUCTIONS
        assert 'note' in MCP_INSTRUCTIONS


class TestMcpStatus:

    def test_reason_is_required(self, org):
        decision = _decision(org['tenant'], org['member'])
        ok, result = _mcp(org).execute_tool('update_decision_status', {'id': str(decision.id), 'status': 'accepted'})
        assert not ok and result['error'].startswith('A reason is required')
        assert decision.status == 'proposed' and len(_entries(decision.id)) == 1

    @pytest.mark.parametrize('reason', ['', '   '])
    def test_empty_reason_is_refused(self, org, reason):
        decision = _decision(org['tenant'], org['member'])
        ok, result = _mcp(org).execute_tool('update_decision_status', {
            'id': str(decision.id), 'status': 'accepted', 'reason': reason})
        assert not ok and result['error'].startswith('A note is required')

    def test_note_is_another_name_for_reason(self, org):
        decision = _decision(org['tenant'], org['member'])
        ok, result = _mcp(org).execute_tool('update_decision_status', {
            'id': str(decision.id), 'status': 'accepted', 'note': 'Agreed at review'})
        assert ok, result
        assert _entries(decision.id)[-1].change_reason == 'Agreed at review'

    def test_transition_refusal_names_the_statuses(self, org):
        older = _decision(org['tenant'], org['member'], 'accepted', 'Older')
        newer = _decision(org['tenant'], org['member'], 'accepted', 'Newer')
        _supersede(newer, older, org['member'])
        ok, result = _mcp(org).execute_tool('update_decision_status', {
            'id': str(older.id), 'status': 'archived', 'reason': 'r'})
        assert not ok
        assert result['error'].startswith(f'{older.get_display_id()} is superseded by {newer.get_display_id()}')
        assert 'allowed from here: none' in result['error']

    def test_legacy_superseded_moves(self, org):
        decision = _decision(org['tenant'], org['member'])
        decision_lifecycle.change_status(decision, 'superseded', actor=None, channel='web',
                                         policy=decision_lifecycle.CURRENT_POLICY)
        db.session.commit()
        ok, result = _mcp(org).execute_tool('update_decision_status', {
            'id': str(decision.id), 'status': 'archived', 'reason': 'Retired'})
        assert ok, result
        _, history = _mcp(org).execute_tool('get_decision_history', {'id': str(decision.id), 'limit': 1})
        assert history['history'][0]['superseded_without_link'] is True

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    @pytest.mark.parametrize('who', ['member', 'owner', 'steward'])
    def test_authority(self, org, authority, who):
        decision = _decision(org['tenant'], org['steward'], owner=org['owner'])
        _settings(org['tenant'], status_change_authority=authority)
        ok, result = _mcp(org, who).execute_tool('update_decision_status', {
            'id': str(decision.id), 'status': 'accepted', 'reason': 'Agreed'})
        assert ok is (who in AUTHORITY[authority]), result
        if not ok:
            assert result['error'].startswith('You cannot change the status')

    @pytest.mark.parametrize('required', [False, True])
    def test_the_people_note_setting_does_not_loosen_ai(self, org, required):
        _settings(org['tenant'], status_change_note_required=required)
        decision = _decision(org['tenant'], org['member'])
        ok, _ = _mcp(org).execute_tool('update_decision_status', {'id': str(decision.id), 'status': 'accepted',
                                                                  'reason': ''})
        assert not ok

    def test_oauth_connected_app_has_its_users_authority_and_needs_a_note(self, org):
        client = OAuthClient(client_id='https://app.example/client.json', client_name='App', redirect_uris=[])
        db.session.add(client)
        db.session.flush()
        grant = OAuthGrant(public_id='grant-rules', user_id=org['member'].id, tenant_id=org['tenant'].id,
                           oauth_client_id=client.id, resource='https://decisions.example/api/mcp',
                           scopes=['decisions:read', 'decisions:write'],
                           expires_at=datetime.now(timezone.utc) + timedelta(days=30))
        db.session.add(grant)
        db.session.commit()
        handler = MCPToolHandler(OAuthCredential(grant), org['tenant'], org['member'])
        decision = _decision(org['tenant'], org['steward'])
        ok, result = handler.execute_tool('update_decision_status', {'id': str(decision.id), 'status': 'accepted'})
        assert not ok and 'reason is required' in result['error']
        _settings(org['tenant'], status_change_authority='stewards')
        ok, result = handler.execute_tool('update_decision_status', {
            'id': str(decision.id), 'status': 'accepted', 'reason': 'r'})
        assert not ok and result['error'].startswith('You cannot change the status')

    def test_notifies_after_the_change(self, org):
        decision = _decision(org['tenant'], org['member'])
        with patch(EMAIL_UPDATED) as email, patch(SLACK_STATUS) as slack, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            _mcp(org).execute_tool('update_decision_status', {'id': str(decision.id), 'status': 'accepted',
                                                              'reason': 'Agreed'})
        email.assert_called_once()
        slack.assert_called_once()


class TestMcpCreate:

    BODY = {'title': 'Adopt queues', 'context': 'c', 'decision': 'd', 'consequences': 'q'}

    @pytest.fixture(autouse=True)
    def _in_the_default_space(self, org):
        # create_decision requires a space (2026-12-18); these tests are about other things
        self.BODY = dict(type(self).BODY, space_id=mcp_space_id(org['tenant'].id))

    def test_created_flag_and_notifications(self, org):
        with patch(EMAIL_NEW) as email, patch(SLACK_CREATED) as slack, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            ok, result = _mcp(org).execute_tool('create_decision', dict(self.BODY))
        assert ok and result['created'] is True
        email.assert_called_once()
        slack.assert_called_once()

    def test_idempotency_key_repeat(self, org):
        handler = _mcp(org)
        ok, first = handler.execute_tool('create_decision', dict(self.BODY, idempotency_key='abc'))
        with patch(EMAIL_NEW) as email:
            ok, again = handler.execute_tool('create_decision', dict(self.BODY, idempotency_key='abc'))
        assert ok and again['created'] is False
        assert again['decision']['id'] == first['decision']['id']
        assert again['message'].startswith('Not created again')
        assert ArchitectureDecision.query.filter_by(title='Adopt queues').count() == 1
        email.assert_not_called()

    def test_idempotency_key_after_24_hours_creates_a_new_record(self, org):
        handler = _mcp(org)
        _, first = handler.execute_tool('create_decision', dict(self.BODY, idempotency_key='abc'))
        stored = db.session.get(ArchitectureDecision, first['decision']['id'])
        stored.idempotency_key_at = (datetime.now(timezone.utc) - timedelta(hours=25)).replace(tzinfo=None)
        stored.created_at = stored.idempotency_key_at
        db.session.commit()
        ok, second = handler.execute_tool('create_decision', dict(self.BODY, idempotency_key='abc'))
        assert ok and second['created'] is True and second['decision']['id'] != first['decision']['id']

    def test_duplicate_guard_and_allow_duplicate(self, org):
        handler = _mcp(org)
        _, first = handler.execute_tool('create_decision', dict(self.BODY))
        ok, result = handler.execute_tool('create_decision', dict(self.BODY, title=' adopt QUEUES '))
        assert not ok
        assert result['error'].startswith(f"{first['decision']['display_id']} with this title was created")
        assert 'allow_duplicate' in result['error']
        ok, result = handler.execute_tool('create_decision', dict(self.BODY, allow_duplicate=True))
        assert ok and result['created']

    @pytest.mark.parametrize('seconds,created', [(30, False), (90, True)])
    def test_duplicate_window(self, org, seconds, created):
        handler = _mcp(org)
        _, first = handler.execute_tool('create_decision', dict(self.BODY))
        stored = db.session.get(ArchitectureDecision, first['decision']['id'])
        stored.created_at = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).replace(tzinfo=None)
        db.session.commit()
        ok, _ = handler.execute_tool('create_decision', dict(self.BODY))
        assert ok is created

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_creating_as_accepted_needs_authority(self, org, authority):
        _settings(org['tenant'], status_change_authority=authority)
        ok, result = _mcp(org).execute_tool('create_decision', dict(self.BODY, status='accepted'))
        assert ok is (authority == 'members'), result

    def test_create_superseding_records_a_note(self, org):
        older = _decision(org['tenant'], org['member'], 'accepted', 'Older')
        ok, result = _mcp(org).execute_tool('create_decision', dict(self.BODY, supersedes_id=str(older.id)))
        assert ok, result
        entry = _entries(older.id)[-1]
        assert entry.event_type == 'superseded'
        assert entry.change_reason.endswith(f"Replaced by the new decision {result['decision']['display_id']}")


class TestMcpLinks:

    def test_supersede_needs_notes(self, org):
        older = _decision(org['tenant'], org['member'], 'accepted', 'Older')
        newer = _decision(org['tenant'], org['member'], 'accepted', 'Newer')
        handler = _mcp(org)
        ok, result = handler.execute_tool('supersede_decision', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(older.id)})
        assert not ok and result['error'] == 'Missing required field: notes'
        ok, result = handler.execute_tool('link_decisions', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(older.id),
            'relationship_type': 'supersedes'})
        assert not ok and result['error'].startswith('notes is required')
        assert older.status == 'accepted'

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_supersede_needs_authority_over_the_older(self, org, authority):
        older = _decision(org['tenant'], org['steward'], 'accepted', 'Older', owner=org['owner'])
        newer = _decision(org['tenant'], org['member'], 'accepted', 'Newer')
        _settings(org['tenant'], status_change_authority=authority)
        ok, result = _mcp(org).execute_tool('supersede_decision', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(older.id), 'notes': 'Replaced'})
        assert ok is (authority == 'members'), result

    def test_unlink_the_last_supersedes_link_restores(self, org):
        older = _decision(org['tenant'], org['member'], 'accepted', 'Older')
        newer = _decision(org['tenant'], org['member'], 'accepted', 'Newer')
        handler = _mcp(org)
        handler.execute_tool('supersede_decision', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(older.id), 'notes': 'Replaced'})
        assert db.session.get(ArchitectureDecision, older.id).status == 'superseded'

        with patch(EMAIL_UPDATED) as email:
            ok, result = handler.execute_tool('unlink_decisions', {
                'source_decision_id': newer.get_display_id(), 'target_decision_id': older.get_display_id(),
                'relationship_type': 'supersedes', 'note': 'Linked by mistake'})
        assert ok, result
        assert result['target_restored'] is True
        assert (result['target_previous_status'], result['target_status']) == ('superseded', 'accepted')
        assert 'no longer superseded' in result['message']
        email.assert_called_once()
        undone = _entries(older.id)[-1]
        assert undone.event_type == 'supersede_undone' and undone.channel == 'mcp'
        assert undone.change_reason.endswith('Linked by mistake')
        assert _entries(newer.id)[-1].change_reason.startswith('Removed relationship supersedes to')

    def test_unlink_a_non_last_supersedes_link(self, org):
        older = _decision(org['tenant'], org['member'], 'accepted', 'Older')
        first = _decision(org['tenant'], org['member'], 'accepted', 'First')
        second = _decision(org['tenant'], org['member'], 'accepted', 'Second')
        _supersede(first, older, org['member'])
        db.session.add(DecisionRelationship(tenant_id=org['tenant'].id, source_decision_id=second.id,
                                            target_decision_id=older.id, relationship_type='supersedes'))
        db.session.commit()
        ok, result = _mcp(org).execute_tool('unlink_decisions', {
            'source_decision_id': str(first.id), 'target_decision_id': str(older.id),
            'relationship_type': 'supersedes', 'note': 'n'})
        assert ok and result['target_restored'] is False and result['target_status'] == 'superseded'
        assert 'stays superseded' in result['message']

    def test_unlink_another_relationship(self, org):
        a = _decision(org['tenant'], org['member'], title='A')
        b = _decision(org['tenant'], org['member'], title='B')
        handler = _mcp(org)
        handler.execute_tool('link_decisions', {'source_decision_id': str(a.id), 'target_decision_id': str(b.id),
                                                'relationship_type': 'depends_on'})
        ok, result = handler.execute_tool('unlink_decisions', {
            'source_decision_id': str(a.id), 'target_decision_id': str(b.id),
            'relationship_type': 'depends_on', 'note': 'Not related after all'})
        assert ok and result['decision']['outgoing_relationships'] == []

    def test_unlink_refusals(self, org):
        a = _decision(org['tenant'], org['member'], title='A')
        b = _decision(org['tenant'], org['member'], title='B')
        handler = _mcp(org)
        ok, result = handler.execute_tool('unlink_decisions', {
            'source_decision_id': str(a.id), 'target_decision_id': str(b.id), 'relationship_type': 'supersedes'})
        assert not ok and result['error'] == 'Missing required field: note'
        ok, result = handler.execute_tool('unlink_decisions', {
            'source_decision_id': str(a.id), 'target_decision_id': str(b.id), 'relationship_type': 'supersedes',
            'note': 'x'})
        assert not ok and result['error'].startswith('There is no supersedes link')
        ok, result = handler.execute_tool('unlink_decisions', {
            'source_decision_id': '99999', 'target_decision_id': str(b.id), 'relationship_type': 'supersedes',
            'note': 'x'})
        assert not ok and result['error'].startswith('Decision not found')

    def test_unlink_needs_write_scope(self, org):
        api_key, _ = AIApiKeyService.create_key(org['member'], org['tenant'], 'read', scopes=['read', 'search'])
        handler = MCPToolHandler(api_key, org['tenant'], org['member'])
        ok, result = handler.execute_tool('unlink_decisions', {
            'source_decision_id': '1', 'target_decision_id': '2', 'relationship_type': 'supersedes', 'note': 'x'})
        assert not ok and 'write permission' in result['error']

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_unlink_needs_authority_over_the_older(self, org, authority):
        older = _decision(org['tenant'], org['steward'], 'accepted', 'Older', owner=org['owner'])
        newer = _decision(org['tenant'], org['steward'], 'accepted', 'Newer')
        _supersede(newer, older, org['steward'])
        _settings(org['tenant'], status_change_authority=authority)
        ok, result = _mcp(org).execute_tool('unlink_decisions', {
            'source_decision_id': str(newer.id), 'target_decision_id': str(older.id),
            'relationship_type': 'supersedes', 'note': 'n'})
        assert ok is (authority == 'members'), result


class TestMcpHistoryPaging:

    def test_paging_matches_the_whole_history(self, org):
        decision = _decision(org['tenant'], org['member'])
        handler = _mcp(org)
        for index in range(6):
            target = 'accepted' if index % 2 == 0 else 'proposed'
            handler.execute_tool('update_decision_status', {'id': str(decision.id), 'status': target,
                                                            'reason': f'#{index}'})
        _, whole = handler.execute_tool('get_decision_history', {'id': str(decision.id), 'limit': 100})
        pages = []
        for offset in range(0, 7, 2):
            _, page = handler.execute_tool('get_decision_history', {'id': str(decision.id), 'limit': 2,
                                                                    'offset': offset})
            pages.extend(page['history'])
        assert pages == whole['history'] and whole['total'] == 7


# ============================================================================
# AI REST API
# ============================================================================

class TestRest:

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
    def rest(self, real_app):
        for key in (SystemConfig.KEY_AI_FEATURES_ENABLED, SystemConfig.KEY_AI_MCP_SERVER_ENABLED,
                    SystemConfig.KEY_AI_EXTERNAL_API_ENABLED):
            SystemConfig.set(key, 'true')
        tenant = Tenant(domain='rest.test', name='Rest', status='active', maturity_state=MaturityState.MATURE,
                        ai_features_enabled=True, ai_external_access_enabled=True, ai_log_interactions=False)
        db.session.add(tenant)
        db.session.commit()
        people = {'tenant': tenant, 'member': _member(tenant, 'member@rest.test'),
                  'steward': _member(tenant, 'steward@rest.test', GlobalRole.STEWARD)}
        secrets = {}
        for who in ('member', 'steward'):
            _, secrets[who] = AIApiKeyService.create_key(people[who], tenant, who, scopes=['read', 'search', 'write'])
        client = real_app.test_client()

        def call(method, path, who='member', **kwargs):
            return getattr(client, method)(f'/api/ai{path}', headers={'Authorization': f'Bearer {secrets[who]}'},
                                           **kwargs)
        people['call'] = call
        return people

    BODY = {'title': 'Use queues', 'context': 'c', 'decision': 'd', 'consequences': 'q'}

    def test_status_needs_a_reason(self, rest):
        decision = _decision(rest['tenant'], rest['member'])
        response = rest['call']('put', f'/decisions/{decision.id}/status', json={'status': 'accepted'})
        assert response.status_code == 400
        assert response.get_json()['code'] == 'note_required'
        response = rest['call']('put', f'/decisions/{decision.id}/status', json={'status': 'accepted',
                                                                                 'note': 'Agreed'})
        assert response.status_code == 200 and response.get_json()['changed'] is True
        assert _entries(decision.id)[-1].change_reason == 'Agreed'

    def test_superseded_link_refusal_is_409(self, rest):
        older = _decision(rest['tenant'], rest['member'], 'accepted', 'Older')
        newer = _decision(rest['tenant'], rest['member'], 'accepted', 'Newer')
        _supersede(newer, older, rest['member'])
        response = rest['call']('put', f'/decisions/{older.id}/status', json={'status': 'archived', 'reason': 'r'})
        assert response.status_code == 409
        body = response.get_json()
        assert body['code'] == 'is_superseded' and body['allowed'] == [] and body['current'] == 'superseded'

    def test_same_status_twice(self, rest):
        decision = _decision(rest['tenant'], rest['member'])
        for _ in range(2):
            response = rest['call']('put', f'/decisions/{decision.id}/status',
                                    json={'status': 'proposed', 'reason': 'r'})
            assert response.status_code == 200 and response.get_json()['changed'] is False
        assert len(_entries(decision.id)) == 1

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_authority(self, rest, authority):
        decision = _decision(rest['tenant'], rest['steward'])
        _settings(rest['tenant'], status_change_authority=authority)
        response = rest['call']('put', f'/decisions/{decision.id}/status', json={'status': 'accepted',
                                                                                 'reason': 'r'})
        assert response.status_code == (200 if authority == 'members' else 403)
        response = rest['call']('put', f'/decisions/{decision.id}/status', who='steward',
                                json={'status': 'archived', 'reason': 'r'})
        assert response.status_code == 200

    def test_create_idempotency_and_notification(self, rest):
        with patch(EMAIL_NEW) as email:
            first = rest['call']('post', '/decisions', json=dict(self.BODY, idempotency_key='k-1'))
            again = rest['call']('post', '/decisions', json=dict(self.BODY, idempotency_key='k-1'))
        assert first.status_code == 201 and first.get_json()['created'] is True
        assert again.status_code == 200 and again.get_json()['created'] is False
        assert again.get_json()['decision']['id'] == first.get_json()['decision']['id']
        email.assert_called_once()

    def test_create_duplicate_is_409(self, rest):
        first = rest['call']('post', '/decisions', json=dict(self.BODY)).get_json()
        response = rest['call']('post', '/decisions', json=dict(self.BODY))
        assert response.status_code == 409
        body = response.get_json()
        assert body['code'] == 'duplicate' and body['existing_id'] == first['decision']['id']
        assert rest['call']('post', '/decisions', json=dict(self.BODY, allow_duplicate=True)).status_code == 201

    @pytest.mark.parametrize('body', [{'allow_duplicate': 'yes'}, {'idempotency_key': 5},
                                      {'idempotency_key': 'k' * 201}])
    def test_create_bad_fields(self, rest, body):
        assert rest['call']('post', '/decisions', json=dict(self.BODY, **body)).status_code == 400

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_create_accepted_needs_authority(self, rest, authority):
        _settings(rest['tenant'], status_change_authority=authority)
        response = rest['call']('post', '/decisions', json=dict(self.BODY, status='accepted'))
        assert response.status_code == (201 if authority == 'members' else 403)

    def test_history_limit(self, rest):
        decision = _decision(rest['tenant'], rest['member'])
        for index in range(4):
            target = 'accepted' if index % 2 == 0 else 'proposed'
            rest['call']('put', f'/decisions/{decision.id}/status', json={'status': target, 'reason': 'r'})
        history = rest['call']('get', f'/decisions/{decision.id}/history?limit=2').get_json()['history']
        assert len(history) == 2 and history[0]['event_type'] == 'status_changed'

    def test_openapi(self, rest, real_app):
        schema = real_app.test_client().get('/api/ai/openapi.json').get_json()
        assert schema['components']['schemas']['UpdateDecisionStatus']['required'] == ['status', 'reason']
        create = schema['components']['schemas']['CreateDecision']['properties']
        assert {'idempotency_key', 'allow_duplicate'} <= set(create)
        assert '409' in schema['paths']['/decisions']['post']['responses']
        assert 'Refusal' in schema['components']['schemas']
        assert not any('unlink' in path for path in schema['paths'])


# ============================================================================
# Slack
# ============================================================================

class TestSlack:

    @pytest.fixture
    def slack(self, org, monkeypatch):
        from ee.backend.slack import slack_service
        monkeypatch.setattr(slack_service, 'WebClient', MagicMock())
        workspace = SlackWorkspace(
            tenant_id=org['tenant'].id, workspace_id='T-RULES', workspace_name='Rules',
            bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True, notifications_enabled=False,
            notify_on_create=False, notify_on_status_change=False)
        db.session.add(workspace)
        db.session.flush()
        for index, who in enumerate(('member', 'owner', 'steward')):
            db.session.add(SlackUserMapping(slack_workspace_id=workspace.id, slack_user_id=f'U{index}',
                                            slack_email=org[who].email, user_id=org[who].id,
                                            link_method='auto_email'))
        db.session.commit()
        org['service'] = SlackService(workspace)
        org['slack_ids'] = {'member': 'U0', 'owner': 'U1', 'steward': 'U2'}
        return org

    def _submit(self, slack, decision, status, who='member', note=None):
        values = {'status_block': {'new_status': {'selected_option': {'value': status}}}}
        if note is not None:
            values['note_block'] = {'note': {'value': note}}
        payload = {
            'type': 'view_submission', 'team': {'id': 'T-RULES'}, 'user': {'id': slack['slack_ids'][who]},
            'view': {'callback_id': 'change_status',
                     'private_metadata': f'{decision.id}:{slack[who].id}:C1',
                     'state': {'values': values}},
        }
        with patch('threading.Thread'):
            return slack['service'].handle_interaction(payload)

    def _opened_view(self, slack, decision, who='member'):
        slack['service'].client.views_open.reset_mock()
        slack['service']._open_change_status_modal('trigger', decision.id, slack[who], 'C1')
        return slack['service'].client.views_open.call_args.kwargs['view']

    def test_create_modal_offers_proposed_and_accepted(self, slack):
        slack['service']._open_create_modal('trigger', slack['member'], 'C1')
        view = slack['service'].client.views_open.call_args.kwargs['view']
        [status_block] = [b for b in view['blocks'] if b.get('block_id') == 'status_block']
        assert [o['value'] for o in status_block['element']['options']] == ['proposed', 'accepted']

    def test_status_modal_offers_the_allowed_statuses_and_a_note(self, slack):
        decision = _decision(slack['tenant'], slack['member'], 'accepted')
        view = self._opened_view(slack, decision)
        [status_block] = [b for b in view['blocks'] if b.get('block_id') == 'status_block']
        assert [o['value'] for o in status_block['element']['options']] == ['archived', 'proposed']
        [note_block] = [b for b in view['blocks'] if b.get('block_id') == 'note_block']
        assert note_block['optional'] is True
        _settings(slack['tenant'], status_change_note_required=True)
        view = self._opened_view(slack, decision)
        [note_block] = [b for b in view['blocks'] if b.get('block_id') == 'note_block']
        assert note_block['optional'] is False

    def test_status_modal_explains_when_nothing_may_be_chosen(self, slack):
        decision = _decision(slack['tenant'], slack['steward'])
        _settings(slack['tenant'], status_change_authority='stewards')
        view = self._opened_view(slack, decision)
        assert view['callback_id'] == 'change_status_unavailable' and 'submit' not in view
        assert 'You cannot change the status' in json.dumps(view)

    def test_change_with_a_note_and_no_slack_post_about_itself(self, slack):
        decision = _decision(slack['tenant'], slack['member'])
        with patch(EMAIL_UPDATED) as email, patch(SLACK_STATUS) as slack_post, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            response = self._submit(slack, decision, 'accepted', note='Agreed in standup')
        assert response == {'response_action': 'clear'}
        entry = _entries(decision.id)[-1]
        assert (entry.channel, entry.change_reason) == ('slack', 'Agreed in standup')
        email.assert_called_once()
        slack_post.assert_not_called()

    def test_superseded_is_refused(self, slack):
        decision = _decision(slack['tenant'], slack['member'])
        response = self._submit(slack, decision, 'superseded')
        assert response['response_action'] == 'errors'
        assert "'superseded' cannot be set directly" in response['errors']['status_block']

    @pytest.mark.parametrize('required', [False, True])
    def test_note_setting(self, slack, required):
        _settings(slack['tenant'], status_change_note_required=required)
        decision = _decision(slack['tenant'], slack['member'])
        response = self._submit(slack, decision, 'accepted')
        if required:
            assert response['response_action'] == 'errors' and 'note_block' in response['errors']
        else:
            assert response == {'response_action': 'clear'}

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    @pytest.mark.parametrize('who', ['member', 'owner', 'steward'])
    def test_authority(self, slack, authority, who):
        decision = _decision(slack['tenant'], slack['steward'], owner=slack['owner'])
        _settings(slack['tenant'], status_change_authority=authority)
        response = self._submit(slack, decision, 'accepted', who=who)
        if who in AUTHORITY[authority]:
            assert response == {'response_action': 'clear'}
        else:
            assert response['errors']['status_block'].startswith('You cannot change the status')

    def _create(self, slack, title, status='proposed'):
        payload = {
            'user': {'id': 'U0'},
            'view': {'callback_id': 'create_decision', 'private_metadata': f"{slack['member'].id}:C1",
                     'state': {'values': {
                         'title_block': {'title': {'value': title}},
                         'status_block': {'status': {'selected_option': {'value': status}}}}}},
        }
        return slack['service']._create_decision_from_modal(payload)

    def test_create_emails_subscribers_and_refuses_a_duplicate(self, slack):
        with patch(EMAIL_NEW) as email, patch(SLACK_CREATED) as slack_post, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            self._create(slack, 'From Slack')
        email.assert_called_once()
        slack_post.assert_not_called()
        response = self._create(slack, 'from slack')
        assert response['response_action'] == 'errors'
        assert 'created a moment ago' in response['errors']['title_block']
        assert ArchitectureDecision.query.filter_by(tenant_id=slack['tenant'].id).count() == 1

    def test_create_as_archived_is_refused(self, slack):
        response = self._create(slack, 'Archived one', status='archived')
        assert 'proposed, accepted' in response['errors']['status_block']

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_create_as_accepted_needs_authority(self, slack, authority):
        _settings(slack['tenant'], status_change_authority=authority)
        response = self._create(slack, 'Accepted one', status='accepted')
        created = ArchitectureDecision.query.filter_by(title='Accepted one').count()
        assert created == (1 if authority == 'members' else 0), response


# ============================================================================
# Teams bot and tab
# ============================================================================

MS_TENANT = '22222222-2222-2222-2222-222222222222'


class TestTeamsBot:

    @pytest.fixture
    def teams(self, org):
        workspace = TeamsWorkspace(ms_tenant_id=MS_TENANT, is_active=True, tenant_id=org['tenant'].id)
        db.session.add(workspace)
        db.session.flush()
        org['oids'] = {}
        for index, who in enumerate(('member', 'owner', 'steward')):
            oid = f'bbbbbbbb-0000-0000-0000-00000000000{index}'
            org['oids'][who] = oid
            db.session.add(TeamsUserMapping(teams_workspace_id=workspace.id, aad_object_id=oid,
                                            aad_user_principal_name=org[who].email, user_id=org[who].id,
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
        org['service'] = service
        return org

    def _invoke(self, teams, data, who='member', name='task/submit'):
        return run(teams['service'].handle_invoke({
            'type': 'invoke', 'name': name, 'id': 'activity-1', 'channelId': 'msteams',
            'serviceUrl': 'https://smba.trafficmanager.net/emea/',
            'channelData': {'tenant': {'id': MS_TENANT}},
            'conversation': {'id': 'conversation-1', 'tenantId': MS_TENANT},
            'from': {'id': '29:sender', 'name': 'Someone', 'aadObjectId': teams['oids'][who]},
            'recipient': {'id': '28:bot'}, 'value': {'data': data},
        }))

    def _change(self, teams, decision, status, who='member', note=None):
        data = {'action': 'submit_status_change', 'decision_id': decision.id, 'new_status': status}
        if note is not None:
            data['note'] = note
        return json.dumps(self._invoke(teams, data, who=who))

    def test_cards_offer_only_what_is_allowed(self, teams):
        create = build_create_decision_form_card()
        [status] = [item for item in create['body'] if item.get('id') == 'status']
        assert [c['value'] for c in status['choices']] == ['proposed', 'accepted']
        decision = _decision(teams['tenant'], teams['member'], 'accepted')
        card = build_status_change_form_card(decision, ['archived', 'proposed'], True)
        [choice] = [item for item in card['body'] if item.get('id') == 'new_status']
        assert [c['value'] for c in choice['choices']] == ['archived', 'proposed']
        [note] = [item for item in card['body'] if item.get('id') == 'note']
        assert note['isRequired'] is True

    def test_change_with_a_note_and_notifications(self, teams):
        decision = _decision(teams['tenant'], teams['member'])
        with patch(EMAIL_UPDATED) as email, patch(SLACK_STATUS) as slack_post, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            answer = self._change(teams, decision, 'accepted', note='Agreed')
        assert 'Status Updated' in answer
        entry = _entries(decision.id)[-1]
        assert (entry.channel, entry.change_reason, entry.new_status) == ('teams', 'Agreed', 'accepted')
        email.assert_called_once()
        slack_post.assert_called_once()

    def test_same_status_twice_writes_nothing(self, teams):
        decision = _decision(teams['tenant'], teams['member'])
        for _ in range(2):
            assert 'No Change' in self._change(teams, decision, 'proposed')
        assert len(_entries(decision.id)) == 1

    def test_superseded_is_refused(self, teams):
        decision = _decision(teams['tenant'], teams['member'])
        answer = self._change(teams, decision, 'superseded')
        assert "cannot be set directly" in answer
        assert db.session.get(ArchitectureDecision, decision.id).status == 'proposed'

    @pytest.mark.parametrize('required', [False, True])
    def test_note_setting(self, teams, required):
        _settings(teams['tenant'], status_change_note_required=required)
        decision = _decision(teams['tenant'], teams['member'])
        answer = self._change(teams, decision, 'accepted')
        assert ('A note is required' in answer) is required

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    @pytest.mark.parametrize('who', ['member', 'owner', 'steward'])
    def test_authority(self, teams, authority, who):
        decision = _decision(teams['tenant'], teams['steward'], owner=teams['owner'])
        _settings(teams['tenant'], status_change_authority=authority)
        answer = self._change(teams, decision, 'accepted', who=who)
        changed = db.session.get(ArchitectureDecision, decision.id).status == 'accepted'
        assert changed is (who in AUTHORITY[authority]), answer
        if not changed:
            assert 'You cannot change the status' in answer

    def test_create_notifies_and_refuses_a_duplicate(self, teams):
        with patch(EMAIL_NEW) as email, patch(SLACK_CREATED) as slack_post, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            self._invoke(teams, {'action': 'submit_decision', 'title': 'From Teams', 'status': 'proposed'})
        email.assert_called_once()
        slack_post.assert_called_once()
        answer = json.dumps(self._invoke(teams, {'action': 'submit_decision', 'title': 'from teams'}))
        assert 'created a moment ago' in answer
        assert ArchitectureDecision.query.filter_by(tenant_id=teams['tenant'].id).count() == 1

    @pytest.mark.parametrize('status', ['archived', 'superseded'])
    def test_create_with_another_status_is_refused(self, teams, status):
        answer = json.dumps(self._invoke(teams, {'action': 'submit_decision', 'title': 'X', 'status': status}))
        assert 'proposed, accepted' in answer
        assert ArchitectureDecision.query.filter_by(title='X').count() == 0

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_create_as_accepted_needs_authority(self, teams, authority):
        _settings(teams['tenant'], status_change_authority=authority)
        answer = json.dumps(self._invoke(
            teams, {'action': 'submit_decision', 'title': 'Accepted one', 'status': 'accepted'}))
        # The member is the owner by default in Teams; being the owner gives no
        # authority to create as accepted (security review: it used to under
        # owner_and_stewards). Only 'members' lets a member.
        expected = 1 if authority == 'members' else 0
        assert ArchitectureDecision.query.filter_by(title='Accepted one').count() == expected, answer


try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, client, real_app, tab_headers, tab_token_for, two_orgs,
    )
    TAB_FIXTURES = True
except ImportError:
    TAB_FIXTURES = False


@pytest.mark.skipif(not TAB_FIXTURES, reason='Teams tab fixtures not available')
class TestTeamsTab:

    def _post(self, client, **body):
        return client.post('/api/teams/tab/decisions', headers=tab_headers(tab_token_for(ALICE)), json=body)

    def test_duplicate_is_refused_with_the_existing_id(self, client, two_orgs):
        with patch(EMAIL_NEW) as email:
            first = self._post(client, title='From the tab')
        assert first.status_code == 201
        email.assert_called_once()
        again = self._post(client, title='from the tab')
        assert again.status_code == 409
        body = again.get_json()
        assert body['code'] == 'duplicate' and body['existing_id'] == first.get_json()['decision']['id']

    @pytest.mark.parametrize('status', ['archived', 'superseded'])
    def test_other_statuses_are_refused(self, client, two_orgs, status):
        response = self._post(client, title='Tab', status=status)
        assert response.status_code == 400 and response.get_json()['code'] == 'invalid_status'

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_creating_as_accepted(self, client, two_orgs, authority):
        tenant_a, _ = two_orgs
        _settings(tenant_a, status_change_authority=authority)
        response = self._post(client, title='Tab accepted', status='accepted')
        # The tab makes the creator (a plain member) the owner, which gives no authority
        # to create as accepted (security review: it used to under owner_and_stewards)
        assert response.status_code == (201 if authority == 'members' else 403), response.get_json()
