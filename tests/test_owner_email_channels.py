"""
The owner email and the default space through each Enterprise channel (Slack,
the Teams bot, the Teams tab, the MCP server, the AI REST API). The web app is
in tests/test_owner_email.py and tests/test_default_space.py.

Owner email ("assigned to you"): every channel hands over to the one function
(`notifications.notify_owner_changes`, through `notify_decision_event` after the
commit). A colleague chosen as owner in Slack's owner picker or Teams' People
Picker is emailed once; the creator as owner (Teams fills it in by itself;
Slack when the person picks themselves) is never emailed. A person picked in
Slack who is not a member of the organisation (Slack Connect: someone at
another company) is recorded as owner and not emailed. The MCP server and
the AI REST API cannot name an owner, so they never send one.

Default space: a decision created in Slack, through MCP or through the AI REST
API is in the organisation's default space, so someone who chose that space
for their emails hears about it. The Teams tab and the Teams bot keep their
choice: the space chosen, else the default space.

Nothing is sent: emails are recorded with tests/email_capture.py.
"""
import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock

import pytest

from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, Space, DecisionSpace, ArchitectureDecision,
    Subscription, SubscriptionSpace, EmailConfig, SystemConfig, SlackWorkspace, SlackUserMapping,
    TeamsWorkspace, TeamsUserMapping,
)
from tests.email_capture import capture_emails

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

DOMAIN = 'channels.example'
MS_TENANT = '33333333-3333-4333-8333-333333333333'


def _member(tenant, email, name, spaces=None):
    user = User(email=email, sso_domain=tenant.domain, auth_type='local', email_verified=True)
    user.set_name(full_name=name)
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=GlobalRole.USER))
    row = Subscription(user_id=user.id, notify_on_create=spaces is not None, notify_on_update=False,
                       notify_on_status_change=False)
    if spaces is not None:
        row.space_scope = Subscription.SPACE_SCOPE_SELECTED
        for chosen in spaces:
            db.session.add(SubscriptionSpace(user_id=user.id, space_id=chosen.id))
    db.session.add(row)
    db.session.commit()
    return user


def _org():
    tenant = Tenant(domain=DOMAIN, name='Channels', status='active', maturity_state=MaturityState.MATURE,
                    ai_features_enabled=True, ai_external_access_enabled=True, ai_log_interactions=False)
    db.session.add(tenant)
    db.session.flush()
    general = Space(tenant_id=tenant.id, name='General', is_default=True)
    finance = Space(tenant_id=tenant.id, name='Finance', is_default=False)
    db.session.add_all([general, finance])
    db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                               smtp_username='mailer', smtp_password='secret',
                               from_email='noreply@example.test', enabled=True))
    db.session.commit()
    org = {'tenant': tenant, 'general': general, 'finance': finance}
    org['creator'] = _member(tenant, f'creator@{DOMAIN}', 'Cara Creator')
    org['colleague'] = _member(tenant, f'colleague@{DOMAIN}', 'Colin Colleague')
    org['listener'] = _member(tenant, f'listener@{DOMAIN}', 'Lena Listener', spaces=[general])
    org['finance_only'] = _member(tenant, f'finance@{DOMAIN}', 'Fin Finance', spaces=[finance])
    return org


@pytest.fixture
def org(session):
    return _org()


@pytest.fixture
def sent(org):
    calls = []

    def record(email_config, to_email, subject, html_content, text_content=None):
        calls.append({'to': to_email, 'subject': subject, 'text': text_content})
        return True

    with capture_emails(record):
        yield calls


def owner_emails(sent):
    return [email['to'] for email in sent if 'assigned to you' in email['subject'].lower()]


def new_decision_emails(sent):
    return sorted(email['to'] for email in sent if 'assigned to you' not in email['subject'].lower())


def only_decision():
    return ArchitectureDecision.query.one()


def spaces_of(decision):
    return sorted(link.space_id for link in DecisionSpace.query.filter_by(decision_id=decision.id))


# ============================================================================
# Slack
# ============================================================================

class TestSlack:

    @pytest.fixture
    def slack(self, org, monkeypatch):
        from ee.backend.slack import slack_service
        monkeypatch.setattr(slack_service, 'WebClient', MagicMock())
        workspace = SlackWorkspace(
            tenant_id=org['tenant'].id, workspace_id='T-CHANNELS', workspace_name='Channels',
            bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True, notifications_enabled=False,
            notify_on_create=False, notify_on_status_change=False)
        db.session.add(workspace)
        db.session.flush()
        for slack_id, who in (('U0', 'creator'), ('U1', 'colleague')):
            db.session.add(SlackUserMapping(slack_workspace_id=workspace.id, slack_user_id=slack_id,
                                            slack_email=org[who].email, user_id=org[who].id,
                                            link_method='auto_email'))
        db.session.commit()
        org['service'] = SlackService(workspace)
        return org

    def _create(self, slack, owner=None):
        values = {'title_block': {'title': {'value': 'From Slack'}},
                  'status_block': {'status': {'selected_option': {'value': 'proposed'}}}}
        if owner:
            values['owner_block'] = {'owner': {'selected_user': owner}}
        payload = {'user': {'id': 'U0'},
                   'view': {'callback_id': 'create_decision', 'private_metadata': f"{slack['creator'].id}:C1",
                            'state': {'values': values}}}
        return slack['service']._create_decision_from_modal(payload)

    def test_a_colleague_picked_as_owner_is_emailed_once(self, slack, sent):
        self._create(slack, owner='U1')
        decision = only_decision()
        assert decision.owner_id == slack['colleague'].id
        assert owner_emails(sent) == [slack['colleague'].email]
        [email] = [email for email in sent if 'assigned to you' in email['subject'].lower()]
        assert 'Cara Creator made you the owner' in email['text']

    def test_a_member_picked_by_their_slack_address_is_emailed_once(self, slack, sent):
        """Not yet linked in Slack: found by the address on their Slack profile."""
        slack['service'].client.users_info.return_value = {
            'ok': True, 'user': {'profile': {'email': slack['colleague'].email.upper()}}}
        self._create(slack, owner='U9')
        assert only_decision().owner_id == slack['colleague'].id
        assert owner_emails(sent) == [slack['colleague'].email]

    def test_a_person_of_another_company_picked_as_owner_is_recorded_and_not_emailed(self, slack, sent):
        """A Slack Connect channel: the person picked has no account in the organisation."""
        slack['service'].client.users_info.return_value = {
            'ok': True, 'user': {'profile': {'email': 'guest@partner.example'}}}
        self._create(slack, owner='U9')
        decision = only_decision()
        assert decision.owner_id is None and decision.owner_email == 'guest@partner.example'
        assert owner_emails(sent) == []
        assert all(email['to'] != 'guest@partner.example' for email in sent)

    def test_picking_yourself_sends_no_owner_email(self, slack, sent):
        self._create(slack, owner='U0')
        assert only_decision().owner_id == slack['creator'].id
        assert owner_emails(sent) == []

    def test_no_owner_sends_no_owner_email(self, slack, sent):
        self._create(slack)
        assert owner_emails(sent) == []

    def test_the_decision_is_in_the_default_space_and_its_listeners_hear(self, slack, sent):
        self._create(slack)
        assert spaces_of(only_decision()) == [slack['general'].id]
        assert new_decision_emails(sent) == [slack['listener'].email]


# ============================================================================
# Teams bot
# ============================================================================

class TestTeamsBot:

    @pytest.fixture
    def teams(self, org):
        workspace = TeamsWorkspace(ms_tenant_id=MS_TENANT, is_active=True, tenant_id=org['tenant'].id)
        db.session.add(workspace)
        db.session.flush()
        org['oids'] = {}
        for index, who in enumerate(('creator', 'colleague')):
            oid = f'cccccccc-0000-4000-8000-00000000000{index}'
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

    def _submit(self, teams, **data):
        body = dict({'action': 'submit_decision', 'title': 'From Teams', 'status': 'proposed'}, **data)
        return asyncio.run(teams['service'].handle_invoke({
            'type': 'invoke', 'name': 'task/submit', 'id': 'activity-1', 'channelId': 'msteams',
            'serviceUrl': 'https://smba.trafficmanager.net/emea/',
            'channelData': {'tenant': {'id': MS_TENANT}},
            'conversation': {'id': 'conversation-1', 'tenantId': MS_TENANT},
            'from': {'id': '29:sender', 'name': 'Cara', 'aadObjectId': teams['oids']['creator']},
            'recipient': {'id': '28:bot'}, 'value': {'data': body},
        }))

    def test_a_colleague_chosen_in_the_people_picker_is_emailed_once(self, teams, sent):
        answer = self._submit(teams, owner_entra_id=teams['oids']['colleague'])
        assert 'Decision Created' in json.dumps(answer)
        assert only_decision().owner_id == teams['colleague'].id
        assert owner_emails(sent) == [teams['colleague'].email]

    def test_the_creator_made_owner_by_default_is_not_emailed(self, teams, sent):
        self._submit(teams)
        assert only_decision().owner_id == teams['creator'].id
        assert owner_emails(sent) == []

    def test_choosing_yourself_in_the_picker_sends_nothing(self, teams, sent):
        self._submit(teams, owner_entra_id=teams['oids']['creator'])
        assert owner_emails(sent) == []

    def test_without_a_chosen_space_the_default_space(self, teams, sent):
        self._submit(teams)
        assert spaces_of(only_decision()) == [teams['general'].id]
        assert new_decision_emails(sent) == [teams['listener'].email]

    def test_a_chosen_space_only(self, teams, sent):
        self._submit(teams, space_id=str(teams['finance'].id))
        assert spaces_of(only_decision()) == [teams['finance'].id]
        assert new_decision_emails(sent) == [teams['finance_only'].email]

    def test_an_unknown_space_is_refused_and_nothing_is_created(self, teams, sent):
        answer = self._submit(teams, space_id='99999')
        assert 'That space was not found' in json.dumps(answer)
        assert ArchitectureDecision.query.count() == 0 and sent == []


# ============================================================================
# Teams tab
# ============================================================================

try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, DOMAIN_A, client, real_app, tab_headers, tab_token_for, two_orgs,
    )
    TAB_FIXTURES = True
except ImportError:
    TAB_FIXTURES = False


@pytest.mark.skipif(not TAB_FIXTURES, reason='Teams tab fixtures not available')
class TestTeamsTab:

    @pytest.fixture
    def tab(self, client, two_orgs):
        tenant_a, _ = two_orgs
        general = Space.query.filter_by(tenant_id=tenant_a.id, is_default=True).one()
        finance = Space(tenant_id=tenant_a.id, name='Finance', is_default=False)
        db.session.add(finance)
        db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                                   smtp_username='mailer', smtp_password='secret',
                                   from_email='noreply@example.test', enabled=True))
        db.session.commit()
        listener = _member(tenant_a, f'listener@{DOMAIN_A}', 'Lena Listener', spaces=[general])
        calls = []

        def record(email_config, to_email, subject, html_content, text_content=None):
            calls.append({'to': to_email, 'subject': subject, 'text': text_content})
            return True

        with capture_emails(record):
            yield {'client': client, 'general': general, 'finance': finance, 'listener': listener,
                   'sent': calls}

    def _post(self, tab, **body):
        response = tab['client'].post('/api/teams/tab/decisions', headers=tab_headers(tab_token_for(ALICE)),
                                      json=dict({'title': 'From the tab'}, **body))
        assert response.status_code == 201, response.get_json()
        return db.session.get(ArchitectureDecision, response.get_json()['decision']['id'])

    def test_the_creator_is_the_owner_and_is_not_emailed(self, tab):
        decision = self._post(tab)
        assert decision.owner.email == ALICE
        assert owner_emails(tab['sent']) == []

    def test_without_a_space_the_default_space_and_its_listeners_hear(self, tab):
        decision = self._post(tab)
        assert spaces_of(decision) == [tab['general'].id]
        assert new_decision_emails(tab['sent']) == [tab['listener'].email]

    def test_a_chosen_space_only(self, tab):
        decision = self._post(tab, space_id=tab['finance'].id)
        assert spaces_of(decision) == [tab['finance'].id]
        assert new_decision_emails(tab['sent']) == []

    @pytest.mark.parametrize('space_id', [999999, 'general', True])
    def test_a_space_id_that_is_not_one_of_ours_leaves_it_in_no_space_as_before(self, tab, space_id):
        decision = self._post(tab, space_id=space_id)
        assert spaces_of(decision) == []


# ============================================================================
# MCP and the AI REST API
# ============================================================================

class TestMcp:

    def test_create_is_in_the_space_it_names_and_sends_no_owner_email(self, org, sent):
        api_key, _ = AIApiKeyService.create_key(org['creator'], org['tenant'], 'key',
                                                scopes=['read', 'search', 'write'])
        handler = MCPToolHandler(api_key, org['tenant'], org['creator'])
        # MCP must name the space (2026-12-18): the decision is in that one only
        ok, result = handler.execute_tool('create_decision', {
            'space_id': org['general'].id,
            'title': 'From MCP', 'context': 'c', 'decision': 'd', 'consequences': 'q'})
        assert ok, result
        decision = only_decision()
        assert decision.owner_id is None and decision.owner_email is None
        assert spaces_of(decision) == [org['general'].id]
        assert owner_emails(sent) == []
        assert new_decision_emails(sent) == [org['listener'].email]


class TestRest:

    @pytest.fixture
    def rest_app(self):
        os.environ.setdefault('FLASK_ENV', 'testing')
        import app as flask_app
        flask_app.app.config['TESTING'] = True
        with flask_app.app.app_context():
            db.create_all()
            yield flask_app.app
            db.session.remove()
            db.drop_all()

    @pytest.fixture
    def org(self, rest_app):
        return _org()

    @pytest.fixture
    def rest(self, org, rest_app):
        for key in (SystemConfig.KEY_AI_FEATURES_ENABLED, SystemConfig.KEY_AI_MCP_SERVER_ENABLED,
                    SystemConfig.KEY_AI_EXTERNAL_API_ENABLED):
            SystemConfig.set(key, 'true')
        _, secret = AIApiKeyService.create_key(org['creator'], org['tenant'], 'rest',
                                               scopes=['read', 'search', 'write'])
        client = rest_app.test_client()
        return lambda body: client.post('/api/ai/decisions', headers={'Authorization': f'Bearer {secret}'},
                                        json=body)

    def test_create_is_in_the_default_space_and_sends_no_owner_email(self, org, sent, rest):
        response = rest({'title': 'From REST', 'context': 'c', 'decision': 'd', 'consequences': 'q'})
        assert response.status_code == 201, response.get_json()
        decision = only_decision()
        assert spaces_of(decision) == [org['general'].id]
        assert owner_emails(sent) == []
        assert new_decision_emails(sent) == [org['listener'].email]
