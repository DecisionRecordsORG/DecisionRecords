"""
Spaces in the MCP server (Enterprise Edition).

`list_spaces` lists the organisation's spaces; `create_decision` requires the
space the decision goes in (`space_id`) and links it to exactly that space;
`list_decisions` and `search_decisions` filter by space; every decision a tool
returns shows its spaces. Another organisation's space looks the same as a
space that does not exist.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decision_lifecycle
from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionSpace, GlobalRole, MaturityState, Space,
    Tenant, TenantMembership, User, VisibilityPolicy,
)

try:
    from ee.backend.ai import AIApiKeyService
    from ee.backend.ai.mcp.server import (
        MCPToolHandler, MCP_INSTRUCTIONS, SPACE_REQUIRED_ERROR, _initialize_result,
    )
    from ee.backend.ai.mcp.tools import get_tool_by_name
    EE_AVAILABLE = True
except ImportError:
    EE_AVAILABLE = False

EE_TESTS_ENABLED = EE_AVAILABLE and os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
pytestmark = pytest.mark.skipif(
    not EE_TESTS_ENABLED,
    reason="Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules",
)


BODY = {
    'title': 'Adopt message queues',
    'context': 'Services call each other directly.',
    'decision': 'Use a queue between them.',
    'consequences': 'One more component to run.',
}


def _space(tenant, name, description=None, is_default=False):
    space = Space(tenant_id=tenant.id, name=name, description=description, is_default=is_default,
                  visibility_policy=VisibilityPolicy.TENANT_VISIBLE)
    db.session.add(space)
    db.session.commit()
    return space


def _handler(tenant, user, scopes=('read', 'search', 'write')):
    api_key, _ = AIApiKeyService.create_key(user, tenant, 'Key', scopes=list(scopes))
    return MCPToolHandler(api_key, tenant, user)


def _ok(outcome):
    success, result = outcome
    assert success is True, result
    return result


def _refused(outcome):
    success, result = outcome
    assert success is False, result
    return result['error']


def _decision_count(tenant):
    return ArchitectureDecision.query.filter_by(tenant_id=tenant.id).count()


@pytest.fixture
def org(session):
    """An organisation with AI access, a member with a key, a default space and two more."""
    tenant = Tenant(domain='spaces.example', name='Spaces Org', status='active',
                    maturity_state=MaturityState.BOOTSTRAP)
    tenant.ai_features_enabled = True
    tenant.ai_external_access_enabled = True
    tenant.ai_log_interactions = False
    db.session.add(tenant)
    db.session.commit()
    user = User(email='member@spaces.example', sso_domain='spaces.example', auth_type='local',
                email_verified=True)
    user.set_name(first_name='Mia', last_name='Member')
    db.session.add(user)
    db.session.commit()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=GlobalRole.USER))
    db.session.commit()
    general = _space(tenant, 'General', 'Decisions that belong to no particular team.', is_default=True)
    platform = _space(tenant, 'Platform', 'Infrastructure, hosting and the build pipeline.')
    people = _space(tenant, 'People', None)
    return {
        'tenant': tenant, 'user': user, 'handler': _handler(tenant, user),
        'general': general, 'platform': platform, 'people': people,
    }


@pytest.fixture
def other_org(session):
    """A second organisation with a space of its own."""
    tenant = Tenant(domain='other.example', name='Other Org', status='active',
                    maturity_state=MaturityState.BOOTSTRAP)
    db.session.add(tenant)
    db.session.commit()
    secret = _space(tenant, 'Secret plans', 'Not for the first organisation.', is_default=True)
    return {'tenant': tenant, 'space': secret}


def _links(decision_id):
    return DecisionSpace.query.filter_by(decision_id=decision_id).all()


class TestToolDefinitions:
    def test_list_spaces_is_a_read_tool_without_arguments(self):
        tool = get_tool_by_name('list_spaces')
        assert tool is not None
        assert tool['annotations']['readOnlyHint'] is True
        assert tool['inputSchema']['properties'] == {}
        assert 'description' in tool['description']

    def test_list_spaces_needs_no_write_scope(self):
        from ee.backend.ai.mcp.server import WRITE_TOOLS
        assert 'list_spaces' not in WRITE_TOOLS

    def test_create_decision_requires_an_integer_space_id(self):
        schema = get_tool_by_name('create_decision')['inputSchema']
        assert 'space_id' in schema['required']
        assert schema['properties']['space_id']['type'] == 'integer'
        assert 'list_spaces' in get_tool_by_name('create_decision')['description']

    @pytest.mark.parametrize('name', ['list_decisions', 'search_decisions'])
    def test_list_and_search_take_an_optional_space_filter(self, name):
        schema = get_tool_by_name(name)['inputSchema']
        assert schema['properties']['space_id']['type'] == 'integer'
        assert 'space_id' not in schema.get('required', [])

    def test_instructions_tell_the_client_to_choose_a_space(self):
        assert 'list_spaces' in MCP_INSTRUCTIONS
        assert 'space_id' in MCP_INSTRUCTIONS
        assert _initialize_result({})['instructions'] == MCP_INSTRUCTIONS


class TestListSpaces:
    def test_lists_every_space_with_description_and_default_flag(self, org, other_org):
        result = _ok(org['handler'].execute_tool('list_spaces', {}))
        assert result['total'] == 3
        assert result['spaces'] == [
            {'id': org['general'].id, 'name': 'General',
             'description': 'Decisions that belong to no particular team.', 'is_default': True},
            {'id': org['people'].id, 'name': 'People', 'description': '', 'is_default': False},
            {'id': org['platform'].id, 'name': 'Platform',
             'description': 'Infrastructure, hosting and the build pipeline.', 'is_default': False},
        ]

    def test_never_shows_another_organisations_spaces(self, org, other_org):
        result = _ok(org['handler'].execute_tool('list_spaces', {}))
        assert other_org['space'].id not in {space['id'] for space in result['spaces']}
        assert 'Secret plans' not in str(result)

    def test_a_read_only_key_may_list_spaces(self, org):
        handler = _handler(org['tenant'], org['user'], scopes=('read', 'search'))
        assert _ok(handler.execute_tool('list_spaces', {}))['total'] == 3

    def test_an_organisation_without_spaces_gets_an_empty_list(self, org, other_org, session):
        user = User(email='x@other.example', sso_domain='other.example', auth_type='local', email_verified=True)
        db.session.add(user)
        db.session.commit()
        Space.query.filter_by(tenant_id=other_org['tenant'].id).delete()
        db.session.commit()
        result = _ok(_handler(other_org['tenant'], user).execute_tool('list_spaces', {}))
        assert result == {'total': 0, 'spaces': []}


class TestCreateDecisionInASpace:
    def test_creates_the_decision_in_exactly_the_chosen_space(self, org):
        result = _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=org['platform'].id)))
        assert result['created'] is True
        decision_id = result['decision']['id']
        links = _links(decision_id)
        assert [link.space_id for link in links] == [org['platform'].id]
        assert links[0].added_by_id == org['user'].id
        assert result['decision']['spaces'] == [{'id': org['platform'].id, 'name': 'Platform'}]

    def test_the_default_space_is_not_added_as_well(self, org):
        result = _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=org['people'].id)))
        assert org['general'].id not in {link.space_id for link in _links(result['decision']['id'])}

    def test_the_default_space_can_be_chosen(self, org):
        result = _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=org['general'].id)))
        assert [link.space_id for link in _links(result['decision']['id'])] == [org['general'].id]

    def test_a_space_id_given_as_a_numeric_string_is_accepted(self, org):
        result = _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=str(org['platform'].id))))
        assert [link.space_id for link in _links(result['decision']['id'])] == [org['platform'].id]

    def test_missing_space_id_is_refused_and_nothing_is_created(self, org):
        message = _refused(org['handler'].execute_tool('create_decision', dict(BODY)))
        assert message == SPACE_REQUIRED_ERROR
        assert 'list_spaces' in message
        assert _decision_count(org['tenant']) == 0

    def test_null_space_id_is_refused_as_missing(self, org):
        message = _refused(org['handler'].execute_tool('create_decision', dict(BODY, space_id=None)))
        assert message == SPACE_REQUIRED_ERROR
        assert _decision_count(org['tenant']) == 0

    @pytest.mark.parametrize('bad', ['Platform', '', 'three', 2.5, True, [1], {'id': 1}])
    def test_a_space_id_that_is_not_a_whole_number_is_refused(self, org, bad):
        message = _refused(org['handler'].execute_tool('create_decision', dict(BODY, space_id=bad)))
        assert 'space_id must be the number of one of this organization' in message
        assert 'list_spaces' in message
        assert 'Nothing was created' in message
        assert _decision_count(org['tenant']) == 0

    def test_another_organisations_space_is_refused_like_a_missing_one(self, org, other_org):
        foreign_id = other_org['space'].id
        missing_id = foreign_id + 1000
        foreign = _refused(org['handler'].execute_tool('create_decision', dict(BODY, space_id=foreign_id)))
        missing = _refused(org['handler'].execute_tool('create_decision', dict(BODY, space_id=missing_id)))
        assert foreign == (f"There is no space with id {foreign_id} in this organization, so nothing was "
                           "created. Call list_spaces and pass one of the ids it returns as space_id.")
        assert missing == foreign.replace(str(foreign_id), str(missing_id))
        assert 'Secret plans' not in foreign
        assert _decision_count(org['tenant']) == 0
        assert DecisionSpace.query.count() == 0
        assert DecisionHistory.query.count() == 0

    @pytest.mark.parametrize('bad', [0, -1, 2**31, 2**63, 10**30])
    def test_ids_no_space_can_have_are_refused_like_an_unknown_one(self, org, bad):
        # Out of the id column's range: the same answer as any unknown id, not a server error
        message = _refused(org['handler'].execute_tool('create_decision', dict(BODY, space_id=bad)))
        assert message == (f"There is no space with id {bad} in this organization, so nothing was "
                           "created. Call list_spaces and pass one of the ids it returns as space_id.")
        assert _decision_count(org['tenant']) == 0
        assert DecisionSpace.query.count() == 0

    def test_a_read_only_key_is_still_refused_for_writing(self, org):
        handler = _handler(org['tenant'], org['user'], scopes=('read', 'search'))
        message = _refused(handler.execute_tool('create_decision', dict(BODY, space_id=org['platform'].id)))
        assert 'write permission' in message

    def test_an_idempotent_retry_returns_the_decision_and_adds_no_second_link(self, org):
        args = dict(BODY, space_id=org['platform'].id, idempotency_key='retry-1')
        first = _ok(org['handler'].execute_tool('create_decision', dict(args)))
        again = _ok(org['handler'].execute_tool('create_decision', dict(args)))
        assert again['created'] is False
        assert again['decision']['id'] == first['decision']['id']
        assert [link.space_id for link in _links(first['decision']['id'])] == [org['platform'].id]
        assert again['decision']['spaces'] == [{'id': org['platform'].id, 'name': 'Platform'}]
        assert _decision_count(org['tenant']) == 1

    def test_a_retry_naming_another_space_does_not_move_or_add(self, org):
        _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=org['platform'].id, idempotency_key='retry-2')))
        again = _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=org['people'].id, idempotency_key='retry-2')))
        assert again['created'] is False
        assert [link.space_id for link in _links(again['decision']['id'])] == [org['platform'].id]

    def test_supersedes_still_works_with_a_space(self, org):
        older = _ok(org['handler'].execute_tool(
            'create_decision', dict(BODY, space_id=org['platform'].id)))['decision']
        newer = _ok(org['handler'].execute_tool('create_decision', dict(
            BODY, title='Adopt a managed queue', space_id=org['platform'].id,
            supersedes_id=str(older['id']))))
        assert newer['created'] is True
        assert db.session.get(ArchitectureDecision, older['id']).status == 'superseded'


class TestLifecycleSpaceIds:
    """decision_lifecycle.create_decision(space_ids=...), which the MCP server uses to link the chosen space."""

    def test_links_exactly_the_given_spaces(self, org):
        outcome = decision_lifecycle.create_decision(
            domain=org['tenant'].domain, tenant_id=org['tenant'].id, title='Lifecycle one',
            actor=org['user'], channel=decision_lifecycle.CHANNEL_MCP,
            space_ids=[org['people'].id, org['platform'].id, org['people'].id])
        db.session.commit()
        assert sorted(link.space_id for link in _links(outcome.decision.id)) == sorted(
            [org['people'].id, org['platform'].id])

    def test_an_empty_list_means_no_space(self, org):
        outcome = decision_lifecycle.create_decision(
            domain=org['tenant'].domain, tenant_id=org['tenant'].id, title='Lifecycle none',
            actor=org['user'], channel=decision_lifecycle.CHANNEL_MCP, space_ids=[])
        db.session.commit()
        assert _links(outcome.decision.id) == []

    def test_a_foreign_space_is_refused_before_anything_is_written(self, org, other_org):
        with pytest.raises(decision_lifecycle.LifecycleError) as caught:
            decision_lifecycle.create_decision(
                domain=org['tenant'].domain, tenant_id=org['tenant'].id, title='Lifecycle foreign',
                actor=org['user'], channel=decision_lifecycle.CHANNEL_MCP,
                space_ids=[org['platform'].id, other_org['space'].id])
        assert caught.value.code == decision_lifecycle.LifecycleError.INVALID_SPACE
        assert caught.value.details['invalid_ids'] == [other_org['space'].id]
        # Before any rollback: nothing pending, nothing flushed
        assert not db.session.new
        assert not [obj for obj in db.session.identity_map.values()
                    if isinstance(obj, (ArchitectureDecision, DecisionSpace, DecisionHistory))]
        assert ArchitectureDecision.query.filter_by(title='Lifecycle foreign').count() == 0
        assert DecisionSpace.query.count() == 0 and DecisionHistory.query.count() == 0
        db.session.rollback()
        assert _decision_count(org['tenant']) == 0

    @pytest.mark.parametrize('bad', [0, -1, 2**31, 2**63, 10**30])
    def test_an_id_no_space_can_have_is_invalid_not_an_overflow(self, org, bad):
        with pytest.raises(decision_lifecycle.LifecycleError) as caught:
            decision_lifecycle.create_decision(
                domain=org['tenant'].domain, tenant_id=org['tenant'].id, title='Lifecycle huge',
                actor=org['user'], channel=decision_lifecycle.CHANNEL_MCP,
                space_ids=[org['platform'].id, bad])
        assert caught.value.code == decision_lifecycle.LifecycleError.INVALID_SPACE
        assert caught.value.details['invalid_ids'] == [bad]
        assert not db.session.new
        db.session.rollback()
        assert _decision_count(org['tenant']) == 0

    def test_without_space_ids_the_default_space_is_still_used(self, org):
        outcome = decision_lifecycle.create_decision(
            domain=org['tenant'].domain, tenant_id=org['tenant'].id, title='Lifecycle default',
            actor=org['user'], channel=decision_lifecycle.CHANNEL_API)
        db.session.commit()
        assert [link.space_id for link in _links(outcome.decision.id)] == [org['general'].id]


@pytest.fixture
def spread(org):
    """Three decisions: one in Platform, one in People, one in both."""
    handler = org['handler']
    in_platform = _ok(handler.execute_tool('create_decision', dict(
        BODY, title='Queue for billing', space_id=org['platform'].id)))['decision']
    in_people = _ok(handler.execute_tool('create_decision', dict(
        BODY, title='Queue for hiring requests', space_id=org['people'].id)))['decision']
    in_both = _ok(handler.execute_tool('create_decision', dict(
        BODY, title='Queue for onboarding laptops', space_id=org['platform'].id)))['decision']
    db.session.add(DecisionSpace(decision_id=in_both['id'], space_id=org['people'].id))
    db.session.commit()
    return {'platform': in_platform, 'people': in_people, 'both': in_both}


class TestSpaceFilters:
    def test_list_decisions_by_space(self, org, spread):
        result = _ok(org['handler'].execute_tool('list_decisions', {'space_id': org['platform'].id}))
        assert {d['id'] for d in result['decisions']} == {spread['platform']['id'], spread['both']['id']}
        assert result['total'] == 2

    def test_search_decisions_by_space(self, org, spread):
        result = _ok(org['handler'].execute_tool(
            'search_decisions', {'query': 'queue', 'space_id': org['people'].id}))
        assert {d['id'] for d in result['decisions']} == {spread['people']['id'], spread['both']['id']}
        assert result['total'] == 2

    def test_a_space_with_no_decisions_lists_none(self, org, spread):
        result = _ok(org['handler'].execute_tool('list_decisions', {'space_id': org['general'].id}))
        assert result['decisions'] == [] and result['total'] == 0

    def test_without_the_filter_every_decision_is_listed(self, org, spread):
        assert _ok(org['handler'].execute_tool('list_decisions', {}))['total'] == 3

    def test_the_filter_combines_with_status(self, org, spread):
        result = _ok(org['handler'].execute_tool(
            'list_decisions', {'space_id': org['platform'].id, 'status': 'accepted'}))
        assert result['total'] == 0

    @pytest.mark.parametrize('tool,args', [
        ('list_decisions', {}),
        ('search_decisions', {'query': 'queue'}),
    ])
    def test_another_organisations_space_is_refused_like_a_missing_one(self, org, other_org, spread, tool, args):
        foreign_id = other_org['space'].id
        foreign = _refused(org['handler'].execute_tool(tool, dict(args, space_id=foreign_id)))
        missing = _refused(org['handler'].execute_tool(tool, dict(args, space_id=foreign_id + 1000)))
        assert foreign == (f"There is no space with id {foreign_id} in this organization. Call list_spaces "
                           "for the ids of this organization's spaces, or leave space_id out to include "
                           "every space.")
        assert missing == foreign.replace(str(foreign_id), str(foreign_id + 1000))

    @pytest.mark.parametrize('bad', [0, -1, 2**31, 2**63, 10**30])
    @pytest.mark.parametrize('tool,args', [
        ('list_decisions', {}),
        ('search_decisions', {'query': 'queue'}),
    ])
    def test_ids_no_space_can_have_are_refused_like_an_unknown_one(self, org, spread, tool, args, bad):
        message = _refused(org['handler'].execute_tool(tool, dict(args, space_id=bad)))
        assert message == (f"There is no space with id {bad} in this organization. Call list_spaces "
                           "for the ids of this organization's spaces, or leave space_id out to include "
                           "every space.")

    @pytest.mark.parametrize('tool,args', [
        ('list_decisions', {}),
        ('search_decisions', {'query': 'queue'}),
    ])
    def test_a_space_id_that_is_not_a_number_is_refused(self, org, tool, args):
        message = _refused(org['handler'].execute_tool(tool, dict(args, space_id='Platform')))
        assert 'space_id must be the number of one of this organization' in message
        assert 'Nothing was created' not in message

    def test_a_link_to_another_organisations_space_is_never_followed(self, org, other_org, spread):
        # Older data or a direct insert could hold one; it must not show up or match
        db.session.add(DecisionSpace(decision_id=spread['platform']['id'], space_id=other_org['space'].id))
        db.session.commit()
        got = _ok(org['handler'].execute_tool('get_decision', {'id': str(spread['platform']['id'])}))
        assert got['spaces'] == [{'id': org['platform'].id, 'name': 'Platform'}]


class TestSpacesInResults:
    def test_list_and_search_summaries_show_spaces(self, org, spread):
        listed = _ok(org['handler'].execute_tool('list_decisions', {}))
        by_id = {d['id']: d['spaces'] for d in listed['decisions']}
        assert by_id[spread['people']['id']] == [{'id': org['people'].id, 'name': 'People'}]
        assert by_id[spread['both']['id']] == [
            {'id': org['platform'].id, 'name': 'Platform'}, {'id': org['people'].id, 'name': 'People'}]
        found = _ok(org['handler'].execute_tool('search_decisions', {'query': 'billing'}))
        assert found['decisions'][0]['spaces'] == [{'id': org['platform'].id, 'name': 'Platform'}]

    def test_get_decision_shows_spaces_as_id_and_name(self, org, spread):
        got = _ok(org['handler'].execute_tool('get_decision', {'id': str(spread['both']['id'])}))
        assert got['spaces'] == [
            {'id': org['platform'].id, 'name': 'Platform'}, {'id': org['people'].id, 'name': 'People'}]

    def test_a_decision_in_no_space_shows_an_empty_list(self, org):
        decision = decision_lifecycle.create_decision(
            domain=org['tenant'].domain, tenant_id=org['tenant'].id, title='Nowhere',
            actor=org['user'], channel=decision_lifecycle.CHANNEL_WEB, in_default_space=False).decision
        db.session.commit()
        got = _ok(org['handler'].execute_tool('get_decision', {'id': str(decision.id)}))
        assert got['spaces'] == []
        listed = _ok(org['handler'].execute_tool('list_decisions', {}))
        assert listed['decisions'][0]['spaces'] == []

    def test_status_change_result_shows_spaces(self, org, spread):
        result = _ok(org['handler'].execute_tool('update_decision_status', {
            'id': str(spread['platform']['id']), 'status': 'accepted', 'reason': 'Agreed on Monday.'}))
        assert result['decision']['spaces'] == [{'id': org['platform'].id, 'name': 'Platform'}]
