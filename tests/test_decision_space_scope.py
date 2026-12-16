"""
A decision's spaces are always spaces of the decision's own organisation.

`ArchitectureDecision.spaces`, `GET /api/decisions/<id>/spaces`, the space
pages and the list all read the links through `models.own_decision_space_links`,
so a `decision_spaces` row linking a decision to another organisation's space
(the API refuses to make one; older data or a direct insert could hold one)
is never followed: the other organisation's space is not named, and its
decisions are not listed or counted in our space. Every write path refuses a
space id of another organisation.

The rows here are inserted directly, as the stray data would be.
"""
import io
import json
import os
import zipfile
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionSpace, MaturityState, Space, SystemConfig, Tenant, User,
    VisibilityPolicy,
)
from tests.test_api_integration import api_app, test_tenant, test_user, user_client  # noqa: F401  (fixtures)

try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, DOMAIN_A, DOMAIN_B, EE_TESTS_ENABLED as _TAB_EE, client, real_app, tab_headers, tab_token_for,
        two_orgs,
    )
    from ee.backend.ai import AIApiKeyService
    from ee.backend.ai.mcp.server import handle_mcp_message
    from ee.backend.slack.slack_security import encrypt_token
    from ee.backend.slack.slack_service import SlackService
    from models import SlackWorkspace
    EE_AVAILABLE = _TAB_EE
except ImportError:
    EE_AVAILABLE = False

EE_TESTS_ENABLED = EE_AVAILABLE and os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
ee_only = pytest.mark.skipif(
    not EE_TESTS_ENABLED,
    reason='Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules',
)

SECRET_SPACE = 'Acquisition plans'
SECRET_DECISION = 'Buy the competitor'


def _space(tenant, name, is_default=False):
    space = Space(tenant_id=tenant.id, name=name, is_default=is_default,
                  visibility_policy=VisibilityPolicy.TENANT_VISIBLE)
    db.session.add(space)
    db.session.flush()
    return space


def _decision(tenant, title, number, user=None):
    decision = ArchitectureDecision(
        title=title, context='Context', decision='Decision', consequences='Consequences',
        status='proposed', domain=tenant.domain, tenant_id=tenant.id,
        created_by_id=user.id if user else None, decision_number=number,
    )
    db.session.add(decision)
    db.session.flush()
    return decision


def _link(decision, space):
    db.session.add(DecisionSpace(decision_id=decision.id, space_id=space.id))
    db.session.flush()


@pytest.fixture
def world(api_app, test_tenant, test_user):
    """Our organisation (test_tenant) and another one, with stray links both ways."""
    finance = _space(test_tenant, 'Finance')
    other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
    db.session.add(other)
    db.session.flush()
    secret = _space(other, SECRET_SPACE)
    theirs = _decision(other, SECRET_DECISION, 1)
    _link(theirs, secret)
    mine = _decision(test_tenant, 'Mine', 1, test_user)
    _link(mine, finance)
    _link(mine, secret)        # our decision -> their space
    _link(theirs, finance)     # their decision -> our space
    db.session.commit()
    return {'finance': finance, 'secret': secret, 'mine': mine, 'theirs': theirs, 'other': other}


def _no_secret(text):
    assert SECRET_SPACE not in text, text
    assert SECRET_DECISION not in text, text


class TestReading:

    def test_the_model_property_names_only_own_spaces(self, world):
        assert [space.name for space in world['mine'].spaces] == ['Finance']
        assert [space.name for space in world['theirs'].spaces] == [SECRET_SPACE]

    def test_a_decision_without_tenant_id_is_matched_by_its_domain(self, world):
        mine = world['mine']
        mine.tenant_id = None
        db.session.commit()
        assert [space.name for space in mine.spaces] == ['Finance']

    def test_a_space_of_the_domains_organisation_but_another_tenant_id_is_not_followed(self, world):
        # tenant_id and domain disagreeing: the stricter of the two wins
        theirs = world['theirs']
        theirs.tenant_id = world['finance'].tenant_id
        db.session.commit()
        assert theirs.spaces == []

    def test_an_unsaved_decision_has_no_spaces(self, world, test_tenant):
        assert ArchitectureDecision(title='New', domain=test_tenant.domain).spaces == []

    def test_single_decision_endpoint(self, world, user_client):
        response = user_client.get(f"/api/decisions/{world['mine'].id}")
        assert response.status_code == 200
        assert [space['name'] for space in response.get_json()['spaces']] == ['Finance']
        _no_secret(response.get_data(as_text=True))

    def test_list_endpoint(self, world, user_client):
        response = user_client.get('/api/decisions')
        assert response.status_code == 200
        (item,) = response.get_json()
        assert [space['name'] for space in item['spaces']] == ['Finance']
        _no_secret(response.get_data(as_text=True))

    def test_decision_spaces_endpoint(self, world, user_client):
        response = user_client.get(f"/api/decisions/{world['mine'].id}/spaces")
        assert response.status_code == 200
        assert [space['name'] for space in response.get_json()] == ['Finance']
        _no_secret(response.get_data(as_text=True))

    def test_space_decisions_endpoint_does_not_list_another_organisations_decision(self, world, user_client):
        response = user_client.get(f"/api/spaces/{world['finance'].id}/decisions")
        assert response.status_code == 200
        assert [item['title'] for item in response.get_json()] == ['Mine']
        _no_secret(response.get_data(as_text=True))

    def test_space_decision_count_does_not_count_another_organisations_decision(self, world, user_client):
        response = user_client.get(f"/api/spaces/{world['finance'].id}")
        assert response.status_code == 200
        assert response.get_json()['decision_count'] == 1

    def test_another_organisations_space_is_not_reachable(self, world, user_client):
        assert user_client.get(f"/api/spaces/{world['secret'].id}").status_code == 404
        assert user_client.get(f"/api/spaces/{world['secret'].id}/decisions").status_code == 404

    def test_organisation_export(self, world, test_tenant, test_user):
        from organisation_export import build_organisation_export
        content, _ = build_organisation_export(test_tenant, test_user)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            files = {name: archive.read(name).decode('utf-8') for name in archive.namelist()}
        for text in files.values():
            _no_secret(text)
        (entry,) = json.loads(files['decisions.json'])['decisions']
        assert [space['name'] for space in entry['spaces']] == ['Finance']

    def test_the_other_organisations_export_does_not_name_our_decision(self, world, test_user):
        from organisation_export import build_organisation_export
        content, _ = build_organisation_export(world['other'], test_user)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            decisions = json.loads(archive.read('decisions.json'))['decisions']
        assert [entry['title'] for entry in decisions] == [SECRET_DECISION]
        assert [space['name'] for space in decisions[0]['spaces']] == [SECRET_SPACE]


class TestWriting:

    def test_put_decision_spaces_refuses_a_foreign_space(self, world, user_client):
        response = user_client.put(f"/api/decisions/{world['mine'].id}/spaces",
                                   json={'space_ids': [world['secret'].id]})
        assert response.status_code == 400
        assert 'Invalid space IDs' in response.get_json()['error']

    def test_edit_refuses_a_foreign_space(self, world, user_client):
        response = user_client.put(f"/api/decisions/{world['mine'].id}",
                                   json={'title': 'Renamed', 'space_ids': [world['secret'].id]})
        assert response.status_code == 400
        assert 'Invalid space IDs' in response.get_json()['error']
        db.session.expire_all()
        assert db.session.get(ArchitectureDecision, world['mine'].id).title == 'Mine'

    def test_create_refuses_a_foreign_space(self, world, user_client):
        response = user_client.post('/api/decisions', json={
            'title': 'New one', 'context': 'c', 'decision': 'd', 'consequences': 'e',
            'space_ids': [world['secret'].id]})
        assert response.status_code == 400
        assert ArchitectureDecision.query.filter_by(title='New one').count() == 0

    def test_a_stray_link_does_not_count_as_a_space_change(self, world, user_client):
        decision_id = world['mine'].id
        response = user_client.put(f'/api/decisions/{decision_id}',
                                   json={'title': 'Renamed', 'space_ids': [world['finance'].id]})
        assert response.status_code == 200, response.get_data(as_text=True)
        entry = DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id.desc()).first()
        assert json.loads(entry.changed_fields) == ['title']
        # Saving the spaces leaves only the organisation's own links
        assert {link.space_id for link in DecisionSpace.query.filter_by(decision_id=decision_id)} == {
            world['finance'].id}


# ==================== Enterprise channels ====================

@pytest.fixture
def ee_world(real_app, two_orgs):
    """Acme's decision linked (stray) to Globex's default space."""
    tenant_a, tenant_b = two_orgs
    acme = ArchitectureDecision.query.filter_by(domain=DOMAIN_A).first()
    globex_space = Space.query.filter_by(tenant_id=tenant_b.id).first()
    db.session.add(DecisionSpace(decision_id=acme.id, space_id=globex_space.id))
    db.session.commit()
    return tenant_a, acme, globex_space.name


@ee_only
class TestEnterpriseChannels:

    def test_teams_tab_detail_and_list(self, ee_world, client):
        tenant_a, acme, foreign_name = ee_world
        headers = tab_headers(tab_token_for(ALICE))
        detail = client.get(f'/api/teams/tab/decisions/{acme.id}', headers=headers)
        assert detail.status_code == 200
        assert detail.get_json()['spaces'] == []
        listing = client.get('/api/teams/tab/decisions', headers=headers)
        assert listing.status_code == 200
        for response in (detail, listing):
            assert foreign_name not in response.get_data(as_text=True)

    def test_slack_list_and_search(self, ee_world):
        tenant_a, acme, foreign_name = ee_world
        workspace = SlackWorkspace(
            tenant_id=tenant_a.id, workspace_id='T0SCOPE', workspace_name='Acme',
            bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True)
        db.session.add(workspace)
        db.session.commit()
        user = User.query.filter_by(email=ALICE).first()
        with patch.object(SlackService, 'client', new_callable=PropertyMock, return_value=MagicMock()):
            service = SlackService(workspace)
            listing, _ = service._handle_list('', user, 'trigger')
            found, _ = service._handle_search('Acme', user, 'trigger')
        for payload in (listing, found):
            text = json.dumps(payload)
            assert 'Acme decision' in text
            assert foreign_name not in text

    def test_ai_rest_api_and_mcp(self, ee_world, client):
        tenant_a, acme, foreign_name = ee_world
        SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_EXTERNAL_API_ENABLED, 'true')
        tenant_a.ai_features_enabled = True
        tenant_a.ai_external_access_enabled = True
        tenant_a.ai_log_interactions = False
        db.session.commit()
        user = User.query.filter_by(email=ALICE).first()
        _, key = AIApiKeyService.create_key(user, tenant_a, 'Scope', scopes=['read', 'search'])
        headers = {'Authorization': f'Bearer {key}'}

        outputs = [
            client.get(f'/api/ai/decisions/{acme.id}', headers=headers).get_data(as_text=True),
            client.post('/api/ai/search', json={'query': 'Acme'}, headers=headers).get_data(as_text=True),
        ]
        for tool, arguments in (('get_decision', {'id': str(acme.id)}), ('search_decisions', {'query': 'Acme'}),
                                ('list_decisions', {})):
            payload, _ = handle_mcp_message({
                'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                'params': {'name': tool, 'arguments': arguments}}, key)
            assert payload['result'].get('isError') is not True, payload
            outputs.append(json.dumps(payload))
        for text in outputs:
            assert 'Acme decision' in text
            assert foreign_name not in text
