"""
Fixes from the security review of decision integrity step 1b, through the
Enterprise channels (Slack, the Teams bot and form, the Teams tab, the MCP
server, the AI REST API). The web and module side is in
test_decision_integrity_review.py.

- Creating as accepted is judged with no owner: naming yourself owner (Slack's
  owner picker, Teams' People Picker, the Teams tab's default) gives no authority.
- Text created through every channel is sanitised, and the email it sends has
  no live markup.
- One notification per status change, whatever caused it; Slack does not post
  about its own action.
- Slack looks an owner up only in the workspace's own organisation.
- A supersedes link from a deleted decision counts nowhere in the MCP server.
"""
import json
import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import decision_lifecycle
from tests.mcp_test_utils import mcp_space_id
import notifications
from tests.email_capture import capture_emails
from models import (
    db, User, Tenant, TenantMembership, TenantSettings, SystemConfig, GlobalRole, MaturityState, Space,
    ArchitectureDecision, EmailConfig, Subscription, SlackWorkspace, SlackUserMapping, TeamsWorkspace,
    TeamsUserMapping, sync_decision_relationships,
)

try:
    from ee.backend.ai import AIApiKeyService
    from ee.backend.ai.mcp.server import MCPToolHandler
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

EMAIL_UPDATED = 'notifications.notify_subscribers_decision_updated'
SLACK_STATUS = 'ee.backend.slack.slack_service.notify_decision_status_changed'
MS_TENANT = '33333333-3333-3333-3333-333333333333'

HOSTILE = {
    'title': '<a href="https://evil.test/t">Click</a><script>alert(1)</script>',
    'context': '<script>alert("c")</script><a href="https://evil.test/c" onclick="x()">context</a>',
    'decision': '<img src=x onerror=alert(1)><a href="javascript:alert(2)">decision</a>',
    'consequences': '<<script>script>alert(3)<</script>/script>',
}


def assert_clean(decision, html_body):
    for name in ('title', 'context', 'decision', 'consequences'):
        value = getattr(decision, name)
        for marker in ('<script', 'onerror', 'onclick', 'javascript:', '<img'):
            assert marker not in value.lower(), (name, value)
    lowered = html_body.lower()
    for marker in ('<script', '<img', 'onerror', 'onclick', 'javascript:', 'evil.test'):
        assert marker not in lowered, f'{marker!r} in the email'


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


def _decision(tenant, creator, title, status='proposed'):
    decision = decision_lifecycle.create_decision(
        domain=tenant.domain, tenant_id=tenant.id, title=title, actor=creator, channel='web',
        allow_duplicate=True).decision
    db.session.commit()
    if status != 'proposed':
        decision_lifecycle.change_status(decision, status, actor=creator, channel='web')
        db.session.commit()
    return decision


def _mailbox(domain, reader_email):
    """Enable email, subscribe a reader of `domain`, and return the list emails are added to."""
    if not EmailConfig.query.filter_by(domain='system').first():
        db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                                   smtp_username='mailer', smtp_password='secret',
                                   from_email='noreply@example.test', enabled=True))
    reader = User(email=reader_email, sso_domain=domain, auth_type='local')
    reader.set_name(full_name='Reader')
    db.session.add(reader)
    db.session.flush()
    # Decision emails go to the members of the decision's organisation
    db.session.add(TenantMembership(user_id=reader.id, tenant_id=Tenant.query.filter_by(domain=domain).one().id))
    db.session.add(Subscription(user_id=reader.id, notify_on_create=True, notify_on_update=True,
                                notify_on_status_change=True))
    db.session.commit()
    return []


def _to(sent, address):
    """The emails sent to `address`. Members who never saved their preferences are
    emailed too (they have the defaults), so a test picks its reader's."""
    return [email for email in sent if email['to'].lower() == address.lower()]


def _recorder(sent):
    def record(email_config, to_email, subject, html_content, text_content=None):
        sent.append({'to': to_email, 'html': html_content, 'text': text_content})
        return True
    return capture_emails(record)


@pytest.fixture
def org(session):
    tenant = Tenant(domain='review.example', name='Review', status='active', maturity_state=MaturityState.MATURE,
                    ai_features_enabled=True, ai_external_access_enabled=True, ai_log_interactions=False)
    db.session.add(tenant)
    db.session.commit()
    db.session.add(Space(tenant_id=tenant.id, name='General', is_default=True))
    db.session.commit()
    return {
        'tenant': tenant,
        'member': _member(tenant, 'member@review.example'),
        'owner': _member(tenant, 'owner@review.example'),
        'steward': _member(tenant, 'steward@review.example', GlobalRole.STEWARD),
    }


def _mcp(org, who='member'):
    api_key, _ = AIApiKeyService.create_key(org[who], org['tenant'], f'{who} key',
                                            scopes=['read', 'search', 'write'])
    return MCPToolHandler(api_key, org['tenant'], org[who])


# ============================================================================
# Slack
# ============================================================================

@pytest.fixture
def slack(org, monkeypatch):
    from ee.backend.slack import slack_service
    monkeypatch.setattr(slack_service, 'WebClient', MagicMock())
    workspace = SlackWorkspace(
        tenant_id=org['tenant'].id, workspace_id='T-REVIEW', workspace_name='Review',
        bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True, notifications_enabled=False,
        notify_on_create=False, notify_on_status_change=False)
    db.session.add(workspace)
    db.session.flush()
    for index, who in enumerate(('member', 'owner', 'steward')):
        db.session.add(SlackUserMapping(slack_workspace_id=workspace.id, slack_user_id=f'U{index}',
                                        slack_email=org[who].email, user_id=org[who].id,
                                        link_method='auto_email'))
    db.session.commit()
    org['workspace'] = workspace
    org['service'] = SlackService(workspace)
    return org


def _slack_create(slack, status='proposed', owner_slack_id=None, who='member', **fields):
    values = {
        'title_block': {'title': {'value': fields.get('title', 'From Slack')}},
        'status_block': {'status': {'selected_option': {'value': status}}},
    }
    for name in ('context', 'decision', 'consequences'):
        if name in fields:
            values[f'{name}_block'] = {name: {'value': fields[name]}}
    if owner_slack_id:
        values['owner_block'] = {'owner': {'selected_user': owner_slack_id}}
    payload = {'user': {'id': 'U0'},
               'view': {'callback_id': 'create_decision', 'private_metadata': f"{slack[who].id}:C1",
                        'state': {'values': values}}}
    return slack['service']._create_decision_from_modal(payload)


class TestSlack:

    @pytest.mark.parametrize('authority', ['owner_and_stewards', 'stewards'])
    def test_naming_yourself_owner_does_not_let_you_create_as_accepted(self, slack, authority):
        _settings(slack['tenant'], status_change_authority=authority)
        response = _slack_create(slack, status='accepted', owner_slack_id='U0', title='Mine, accepted')
        assert response['response_action'] == 'errors'
        assert 'cannot create a decision as accepted' in response['errors']['status_block']
        assert ArchitectureDecision.query.filter_by(title='Mine, accepted').count() == 0
        # Proposed with an owner: under 'stewards' the owner gives no authority, so it is
        # fine; under 'owner_and_stewards' only an admin or a steward names the owner
        response = _slack_create(slack, owner_slack_id='U2', title='Steward owns it')
        if authority == 'stewards':
            created = ArchitectureDecision.query.filter_by(title='Steward owns it').one()
            assert created.owner_id == slack['steward'].id
        else:
            assert response['response_action'] == 'errors'
            assert 'an admin or a steward assigns the owner' in response['errors']['owner_block']
            assert ArchitectureDecision.query.filter_by(title='Steward owns it').count() == 0

    @pytest.mark.parametrize('authority', ['members', 'owner_and_stewards', 'stewards'])
    @pytest.mark.parametrize('who', ['member', 'steward'])
    @pytest.mark.parametrize('pick', [None, 'U0', 'U1'])
    def test_owner_picked_at_creation(self, slack, authority, who, pick):
        """The owner picker is the person's own choice: refused for a member under
        'owner_and_stewards', set otherwise. No pick: no owner, never refused."""
        _settings(slack['tenant'], status_change_authority=authority)
        title = f'Slack {authority} {who} {pick}'
        response = _slack_create(slack, owner_slack_id=pick, who=who, title=title)
        refused = pick is not None and authority == 'owner_and_stewards' and who == 'member'
        if refused:
            assert response['errors']['owner_block'] == decision_lifecycle.create_owner_refusal()
            assert ArchitectureDecision.query.filter_by(title=title).count() == 0
        else:
            created = ArchitectureDecision.query.filter_by(title=title).one()
            expected = {None: None, 'U0': slack['member'].id, 'U1': slack['owner'].id}[pick]
            assert created.owner_id == expected

    def test_create_is_sanitised_and_the_email_has_no_markup(self, slack):
        sent = _mailbox(slack['tenant'].domain, 'reader@review.example')
        with _recorder(sent):
            _slack_create(slack, **HOSTILE)
        decision = ArchitectureDecision.query.filter_by(tenant_id=slack['tenant'].id).one()
        [email] = _to(sent, 'reader@review.example')
        assert_clean(decision, email['html'])

    def test_owner_is_looked_up_only_in_this_organisation(self, slack):
        """An account with the picked person's address in another organisation is never the owner."""
        other = Tenant(domain='elsewhere.example', name='Elsewhere', status='active',
                       maturity_state=MaturityState.MATURE)
        db.session.add(other)
        db.session.commit()
        stranger = _member(other, 'shared@elsewhere.example')
        slack['service'].client.users_info.return_value = {
            'ok': True, 'user': {'profile': {'email': stranger.email}}}
        _slack_create(slack, owner_slack_id='U-UNLINKED', title='Owner by email')
        created = ArchitectureDecision.query.filter_by(title='Owner by email').one()
        assert created.owner_id is None
        assert created.owner_email == stranger.email

    def test_owner_found_by_email_in_this_organisation(self, slack):
        colleague = _member(slack['tenant'], 'colleague@review.example')
        slack['service'].client.users_info.return_value = {
            'ok': True, 'user': {'profile': {'email': 'Colleague@Review.example'}}}
        _slack_create(slack, owner_slack_id='U-COLLEAGUE', title='Colleague owns')
        assert ArchitectureDecision.query.filter_by(title='Colleague owns').one().owner_id == colleague.id

    def test_mapping_to_an_account_of_another_organisation_is_not_used(self, slack):
        other = Tenant(domain='mapped.example', name='Mapped', status='active',
                       maturity_state=MaturityState.MATURE)
        db.session.add(other)
        db.session.commit()
        stranger = _member(other, 'stranger@mapped.example')
        db.session.add(SlackUserMapping(slack_workspace_id=slack['workspace'].id, slack_user_id='U-STRANGER',
                                        slack_email=stranger.email, user_id=stranger.id,
                                        link_method='auto_email'))
        db.session.commit()
        slack['service'].client.users_info.return_value = {'ok': True, 'user': {'profile': {}}}
        _slack_create(slack, owner_slack_id='U-STRANGER', title='Stranger picked')
        assert ArchitectureDecision.query.filter_by(title='Stranger picked').one().owner_id is None

    def test_status_change_emails_once_and_does_not_post_to_slack(self, slack):
        decision = _decision(slack['tenant'], slack['member'], 'Slack status')
        payload = {
            'type': 'view_submission', 'team': {'id': 'T-REVIEW'}, 'user': {'id': 'U0'},
            'view': {'callback_id': 'change_status',
                     'private_metadata': f"{decision.id}:{slack['member'].id}:C1",
                     'state': {'values': {'status_block': {'new_status': {'selected_option':
                                                                         {'value': 'accepted'}}}}}},
        }
        with patch(EMAIL_UPDATED) as email, patch(SLACK_STATUS) as post, \
                patch('feature_flags.is_slack_enabled', return_value=True), patch('threading.Thread'):
            slack['service'].handle_interaction(payload)
        email.assert_called_once()
        post.assert_not_called()


# ============================================================================
# Teams bot, form and tab
# ============================================================================

@pytest.fixture
def teams(org):
    workspace = TeamsWorkspace(ms_tenant_id=MS_TENANT, is_active=True, tenant_id=org['tenant'].id)
    db.session.add(workspace)
    db.session.flush()
    org['oids'] = {}
    for index, who in enumerate(('member', 'owner', 'steward')):
        oid = f'cccccccc-0000-0000-0000-00000000000{index}'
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


def _teams_invoke(teams, data, who='member', name='task/submit'):
    import asyncio
    return asyncio.run(teams['service'].handle_invoke({
        'type': 'invoke', 'name': name, 'id': 'activity-1', 'channelId': 'msteams',
        'serviceUrl': 'https://smba.trafficmanager.net/emea/',
        'channelData': {'tenant': {'id': MS_TENANT}},
        'conversation': {'id': 'conversation-1', 'tenantId': MS_TENANT},
        'from': {'id': '29:sender', 'name': 'Someone', 'aadObjectId': teams['oids'][who]},
        'recipient': {'id': '28:bot'}, 'value': {'data': data, 'commandId': 'createDecision'},
    }))


class TestTeams:

    @pytest.mark.parametrize('name', ['task/submit', 'composeExtension/submitAction'])
    @pytest.mark.parametrize('authority', ['owner_and_stewards', 'stewards'])
    def test_picking_yourself_as_owner_does_not_let_you_create_as_accepted(self, teams, name, authority):
        _settings(teams['tenant'], status_change_authority=authority)
        data = {'action': 'submit_decision', 'title': 'Picked myself', 'status': 'accepted',
                'owner_entra_id': teams['oids']['member']}
        answer = json.dumps(_teams_invoke(teams, data, name=name))
        assert ArchitectureDecision.query.filter_by(title='Picked myself').count() == 0, answer
        assert 'cannot create a decision as accepted' in answer
        data.update(status='proposed', owner_entra_id=teams['oids']['steward'], title='Steward picked')
        answer = json.dumps(_teams_invoke(teams, data, name=name))
        if authority == 'stewards':
            assert ArchitectureDecision.query.filter_by(title='Steward picked').one().owner_id \
                == teams['steward'].id
        else:
            # Only an admin or a steward names the owner under 'owner_and_stewards'
            assert ArchitectureDecision.query.filter_by(title='Steward picked').count() == 0, answer
            assert 'an admin or a steward assigns the owner' in answer

    @pytest.mark.parametrize('name', ['task/submit', 'composeExtension/submitAction'])
    @pytest.mark.parametrize('authority', ['members', 'owner_and_stewards', 'stewards'])
    @pytest.mark.parametrize('who', ['member', 'steward'])
    def test_the_creator_is_the_owner_only_when_they_could_name_one(self, teams, name, authority, who):
        """Without a pick the bot makes the creator the owner: under 'owner_and_stewards' a
        member's decision is created without an owner instead (and without an error)."""
        _settings(teams['tenant'], status_change_authority=authority)
        title = f'No pick {authority} {who} {name}'
        answer = json.dumps(_teams_invoke(teams, {'action': 'submit_decision', 'title': title,
                                                  'status': 'proposed'}, who=who, name=name))
        created = ArchitectureDecision.query.filter_by(title=title).one()
        if authority == 'owner_and_stewards' and who == 'member':
            assert created.owner_id is None, answer
        else:
            assert created.owner_id == teams[who].id, answer

    @pytest.mark.parametrize('name', ['task/submit', 'composeExtension/submitAction'])
    @pytest.mark.parametrize('authority', ['members', 'owner_and_stewards', 'stewards'])
    @pytest.mark.parametrize('who', ['member', 'steward'])
    def test_a_picked_owner_is_the_persons_choice(self, teams, name, authority, who):
        _settings(teams['tenant'], status_change_authority=authority)
        title = f'Pick {authority} {who} {name}'
        answer = json.dumps(_teams_invoke(teams, {'action': 'submit_decision', 'title': title,
                                                  'status': 'proposed',
                                                  'owner_entra_id': teams['oids'][who]}, who=who, name=name))
        if authority == 'owner_and_stewards' and who == 'member':
            assert ArchitectureDecision.query.filter_by(title=title).count() == 0, answer
            assert 'an admin or a steward assigns the owner' in answer
        else:
            assert ArchitectureDecision.query.filter_by(title=title).one().owner_id == teams[who].id, answer

    @pytest.mark.parametrize('name', ['task/submit', 'composeExtension/submitAction'])
    def test_create_is_sanitised_and_the_email_has_no_markup(self, teams, name):
        sent = _mailbox(teams['tenant'].domain, 'reader@review.example')
        with _recorder(sent):
            _teams_invoke(teams, dict(HOSTILE, action='submit_decision', status='proposed'), name=name)
        decision = ArchitectureDecision.query.filter_by(tenant_id=teams['tenant'].id).one()
        [email] = _to(sent, 'reader@review.example')
        assert_clean(decision, email['html'])

    def test_status_change_emails_once_and_posts_to_slack(self, teams):
        decision = _decision(teams['tenant'], teams['member'], 'Teams status')
        with patch(EMAIL_UPDATED) as email, patch(SLACK_STATUS) as post, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            _teams_invoke(teams, {'action': 'submit_status_change', 'decision_id': decision.id,
                                  'new_status': 'accepted'})
        email.assert_called_once()
        post.assert_called_once()


try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, DOMAIN_A, client, real_app, tab_headers, tab_token_for, two_orgs,
    )
    TAB_FIXTURES = True
except ImportError:
    TAB_FIXTURES = False


@pytest.mark.skipif(not TAB_FIXTURES, reason='Teams tab fixtures not available')
class TestTeamsTab:

    def _post(self, client, **body):
        return client.post('/api/teams/tab/decisions', headers=tab_headers(tab_token_for(ALICE)), json=body)

    def test_create_is_sanitised_and_the_email_has_no_markup(self, client, two_orgs):
        tenant_a, _ = two_orgs
        sent = _mailbox(tenant_a.domain, f'reader@{DOMAIN_A}')
        with _recorder(sent):
            response = self._post(client, **HOSTILE)
        assert response.status_code == 201, response.get_json()
        decision = db.session.get(ArchitectureDecision, response.get_json()['decision']['id'])
        [email] = _to(sent, f'reader@{DOMAIN_A}')
        assert_clean(decision, email['html'])

    @pytest.mark.parametrize('authority', ['owner_and_stewards', 'stewards'])
    def test_being_made_owner_by_the_tab_does_not_let_you_create_as_accepted(self, client, two_orgs,
                                                                           authority):
        tenant_a, _ = two_orgs
        _settings(tenant_a, status_change_authority=authority)
        response = self._post(client, title='Tab accepted', status='accepted')
        assert response.status_code == 403 and response.get_json()['code'] == 'not_permitted'

    @pytest.mark.parametrize('authority', ['members', 'owner_and_stewards', 'stewards'])
    def test_the_creator_is_the_owner_only_when_they_could_name_one(self, client, two_orgs, authority):
        """The tab makes the creator the owner; under 'owner_and_stewards' a member's
        decision is created without one, and without an error."""
        tenant_a, _ = two_orgs
        _settings(tenant_a, status_change_authority=authority)
        response = self._post(client, title=f'Tab owner {authority}')
        assert response.status_code == 201, response.get_json()
        decision = db.session.get(ArchitectureDecision, response.get_json()['decision']['id'])
        alice = User.query.filter_by(email=ALICE).one()  # a member, not an admin or steward
        assert decision.created_by_id == alice.id
        assert decision.owner_id == (None if authority == 'owner_and_stewards' else alice.id)


# ============================================================================
# MCP server and AI REST API
# ============================================================================

class TestMcp:

    BODY = dict(HOSTILE)

    def test_create_is_sanitised_and_the_email_has_no_markup(self, org):
        sent = _mailbox(org['tenant'].domain, 'reader@review.example')
        with _recorder(sent):
            ok, result = _mcp(org).execute_tool(
                'create_decision', dict(self.BODY, space_id=mcp_space_id(org['tenant'].id)))
        assert ok, result
        decision = db.session.get(ArchitectureDecision, result['decision']['id'])
        [email] = _to(sent, 'reader@review.example')
        assert_clean(decision, email['html'])

    def test_supersede_notifies_the_older_decision_once(self, org):
        older = _decision(org['tenant'], org['member'], 'Older', 'accepted')
        newer = _decision(org['tenant'], org['member'], 'Newer')
        with patch(EMAIL_UPDATED) as email, patch(SLACK_STATUS) as post, \
                patch('feature_flags.is_slack_enabled', return_value=True):
            ok, result = _mcp(org).execute_tool('supersede_decision', {
                'source_decision_id': str(newer.id), 'target_decision_id': str(older.id),
                'notes': 'Replaced by the queue design'})
        assert ok, result
        assert [call.args[1].id for call in email.call_args_list] == [older.id]
        assert [call.args[0].id for call in post.call_args_list] == [older.id]

    def test_create_superseding_notifies_the_older_decision_once(self, org):
        older = _decision(org['tenant'], org['member'], 'Older', 'accepted')
        with patch(EMAIL_UPDATED) as email:
            ok, result = _mcp(org).execute_tool('create_decision', {
                'space_id': mcp_space_id(org['tenant'].id), 'title': 'Replacement', 'context': 'c', 'decision': 'd', 'consequences': 'q',
                'supersedes_id': str(older.id)})
        assert ok, result
        assert [call.args[1].id for call in email.call_args_list] == [older.id]

    def test_unlink_notifies_once(self, org):
        older = _decision(org['tenant'], org['member'], 'Older', 'accepted')
        newer = _decision(org['tenant'], org['member'], 'Newer')
        sync_decision_relationships(newer, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                    actor=org['member'], channel='web')
        db.session.commit()
        decision_lifecycle.discard_status_changes()
        with patch(EMAIL_UPDATED) as email:
            ok, result = _mcp(org).execute_tool('unlink_decisions', {
                'source_decision_id': str(newer.id), 'target_decision_id': str(older.id),
                'relationship_type': 'supersedes', 'note': 'Linked by mistake'})
        assert ok, result
        assert [call.args[1].id for call in email.call_args_list] == [older.id]

    def test_unlink_of_a_legacy_superseded_record_keeps_it_superseded(self, org):
        older = _decision(org['tenant'], org['member'], 'Older')
        older.status = 'superseded'  # marked without a link, before step 1b
        db.session.commit()
        newer = _decision(org['tenant'], org['member'], 'Newer')
        sync_decision_relationships(newer, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                    actor=org['member'], channel='web')
        db.session.commit()
        with patch(EMAIL_UPDATED) as email:
            ok, result = _mcp(org).execute_tool('unlink_decisions', {
                'source_decision_id': str(newer.id), 'target_decision_id': str(older.id),
                'relationship_type': 'supersedes', 'note': 'Linked by mistake'})
        assert ok, result
        assert result['target_status'] == 'superseded'
        assert 'stays superseded' in result['message']
        email.assert_not_called()

    def test_link_from_a_deleted_decision_counts_nowhere(self, org):
        older = _decision(org['tenant'], org['member'], 'Older', 'accepted')
        gone = _decision(org['tenant'], org['member'], 'Gone')
        sync_decision_relationships(gone, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                    actor=org['member'], channel='web')
        db.session.commit()
        gone.deleted_at = datetime.now(timezone.utc)  # deleted before this release: the link stayed
        db.session.commit()
        handler = _mcp(org)
        ok, result = handler.execute_tool('get_decision', {'id': str(older.id)})
        assert ok and result['incoming_relationships'] == []
        ok, result = handler.execute_tool('update_decision_status', {
            'id': str(older.id), 'status': 'accepted', 'reason': 'It was never replaced'})
        assert ok, result
        third = _decision(org['tenant'], org['member'], 'Third')
        ok, result = handler.execute_tool('supersede_decision', {
            'source_decision_id': str(third.id), 'target_decision_id': str(older.id), 'notes': 'Now it is'})
        assert ok, result


class TestRest:

    @pytest.fixture
    def rest(self):
        os.environ.setdefault('FLASK_ENV', 'testing')
        import app as flask_app
        flask_app.app.config['TESTING'] = True
        with flask_app.app.app_context():
            db.create_all()
            for key in (SystemConfig.KEY_AI_FEATURES_ENABLED, SystemConfig.KEY_AI_MCP_SERVER_ENABLED,
                        SystemConfig.KEY_AI_EXTERNAL_API_ENABLED):
                SystemConfig.set(key, 'true')
            tenant = Tenant(domain='restreview.test', name='Rest', status='active',
                            maturity_state=MaturityState.MATURE, ai_features_enabled=True,
                            ai_external_access_enabled=True, ai_log_interactions=False)
            db.session.add(tenant)
            db.session.commit()
            member = _member(tenant, 'member@restreview.test')
            _, secret = AIApiKeyService.create_key(member, tenant, 'member', scopes=['read', 'search', 'write'])
            client = flask_app.app.test_client()

            def call(method, path, **kwargs):
                return getattr(client, method)(f'/api/ai{path}', headers={'Authorization': f'Bearer {secret}'},
                                               **kwargs)
            yield {'tenant': tenant, 'member': member, 'call': call}
            db.session.remove()
            db.drop_all()

    def test_create_is_sanitised_and_the_email_has_no_markup(self, rest):
        sent = _mailbox(rest['tenant'].domain, 'reader@restreview.test')
        with _recorder(sent):
            response = rest['call']('post', '/decisions', json=dict(HOSTILE))
        assert response.status_code == 201, response.get_json()
        decision = db.session.get(ArchitectureDecision, response.get_json()['decision']['id'])
        [email] = _to(sent, 'reader@restreview.test')
        assert_clean(decision, email['html'])

    def test_status_change_notifies_once(self, rest):
        decision = _decision(rest['tenant'], rest['member'], 'Rest status')
        with patch(EMAIL_UPDATED) as email:
            response = rest['call']('put', f'/decisions/{decision.id}/status',
                                    json={'status': 'accepted', 'reason': 'Agreed'})
        assert response.status_code == 200
        email.assert_called_once()
