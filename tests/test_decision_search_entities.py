"""
Searching decisions for words with `&`, `<` or `>` in them.

Decision text is stored sanitised (`R&D` as `R&amp;D`). Every channel that
searches in the database (Slack `/decision search`, the Slack AI assistant, the
Teams bot, the MCP server and the AI REST API) matches each term in the form
the text was stored in, through `decision_search`, so "R&D" finds a decision
titled "R&D". `%` and `_` are literal. Slack's "no decisions found" reply
repeats the query escaped for mrkdwn.
"""
import asyncio
import json
import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
import sqlalchemy as sa

import decision_lifecycle
import decision_search
from models import db, ArchitectureDecision, SlackWorkspace, SystemConfig, TeamsWorkspace, User

try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, DOMAIN_A, EE_TESTS_ENABLED as _TAB_EE, client, real_app, two_orgs,
    )
    from ee.backend.ai import AIApiKeyService
    from ee.backend.ai.mcp.server import handle_mcp_message
    from ee.backend.ai.slack.handlers import SlackAIHandler
    from ee.backend.slack.slack_security import encrypt_token
    from ee.backend.slack.slack_service import SlackService
    from ee.backend.teams import teams_service as teams_service_module
    from ee.backend.teams.teams_service import TeamsService
    EE_AVAILABLE = _TAB_EE
except ImportError:
    EE_AVAILABLE = False

EE_TESTS_ENABLED = EE_AVAILABLE and os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
ee_only = pytest.mark.skipif(
    not EE_TESTS_ENABLED,
    reason='Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules',
)


def _create(tenant, user, title, context='Plain context', decision='Plain decision', consequences='Plain'):
    outcome = decision_lifecycle.create_decision(
        domain=tenant.domain, tenant_id=tenant.id, title=title, context=context, decision=decision,
        consequences=consequences, actor=user, channel='web')
    db.session.commit()
    return outcome.decision


# ==================== The shared helper (core) ====================

class TestStoredForm:

    @pytest.mark.parametrize('typed, stored', [
        ('R&D', 'R&amp;D'),
        ('R&amp;D', 'R&amp;D'),
        ('a < b', 'a &lt; b'),
        ('x > y', 'x &gt; y'),
        ('<b>bold</b>', 'bold'),
        ('  padded  ', 'padded'),
        ('', ''),
        (None, ''),
    ])
    def test_the_query_is_put_in_the_form_text_is_stored_in(self, typed, stored):
        assert decision_search.stored_form(typed) == stored

    def test_both_forms_are_searched_once_each(self):
        assert decision_search.search_forms('R&D') == ['R&amp;D', 'R&D']
        assert decision_search.search_forms('plain') == ['plain']
        assert decision_search.search_forms('   ') == []

    def test_like_wildcards_are_escaped(self):
        assert decision_search.like_contains('100%_done\\') == '%100\\%\\_done\\\\%'


class TestSearching:

    @pytest.fixture
    def decisions(self, session, sample_tenant, sample_user):
        return {
            'rd': _create(sample_tenant, sample_user, 'R&D budget', context='Cost & risk, a < b'),
            'percent': _create(sample_tenant, sample_user, '100% coverage'),
            'underscore': _create(sample_tenant, sample_user, 'snake_case names'),
            'other': _create(sample_tenant, sample_user, 'Something else', consequences='x > y'),
        }

    @staticmethod
    def _titles(query):
        return sorted(d.title for d in query.all())

    def _phrase(self, text, **kwargs):
        return self._titles(decision_search.filter_by_text(ArchitectureDecision.query, text, **kwargs))

    def test_the_stored_text_is_sanitised(self, decisions):
        assert decisions['rd'].title == 'R&amp;D budget'

    @pytest.mark.parametrize('typed', ['R&D', 'r&d', 'R&amp;D', 'Cost & risk', 'a < b'])
    def test_a_query_with_entities_finds_the_decision(self, decisions, typed):
        assert self._phrase(typed) == ['R&amp;D budget']

    def test_greater_than_in_consequences(self, decisions):
        assert self._phrase('x > y') == ['Something else']
        assert self._phrase('x > y', fields=('title', 'context', 'decision')) == []

    def test_percent_and_underscore_are_literal(self, decisions):
        assert self._phrase('%') == ['100% coverage']
        assert self._phrase('_') == ['snake_case names']
        assert self._phrase('e_c') == ['snake_case names']
        assert self._phrase('0%c') == []

    def test_an_empty_query_does_not_filter(self, decisions):
        assert len(self._phrase('')) == 4
        assert len(self._phrase('   ')) == 4

    def test_every_word_must_appear(self, decisions):
        query = decision_search.filter_by_words(ArchitectureDecision.query, 'R&D risk')
        assert self._titles(query) == ['R&amp;D budget']
        query = decision_search.filter_by_words(ArchitectureDecision.query, 'R&D nothing')
        assert self._titles(query) == []

    def test_max_terms_limits_the_words(self, decisions):
        query = decision_search.filter_by_words(ArchitectureDecision.query, 'R&D nothing', max_terms=1)
        assert self._titles(query) == ['R&amp;D budget']

    def test_text_stored_before_sanitising_is_still_found(self, session, decisions):
        # An old row written raw (not through the lifecycle module)
        session.execute(sa.text("UPDATE architecture_decisions SET title = 'Legacy R&D' WHERE id = :id"),
                        {'id': decisions['other'].id})
        session.commit()
        session.expire_all()
        assert self._phrase('R&D') == ['Legacy R&D', 'R&amp;D budget']


# ==================== Enterprise channels ====================

@pytest.fixture
def ee_world(real_app, two_orgs):
    tenant_a, _ = two_orgs
    user = User.query.filter_by(email=ALICE).first()
    found = _create(tenant_a, user, 'R&D budget', context='Cost & risk, a < b')
    _create(tenant_a, user, '100 percent coverage')
    return tenant_a, user, found


@pytest.fixture
def slack_service(ee_world):
    tenant_a, user, found = ee_world
    workspace = SlackWorkspace(
        tenant_id=tenant_a.id, workspace_id='T0SEARCH', workspace_name='Acme',
        bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True)
    db.session.add(workspace)
    db.session.commit()
    with patch.object(SlackService, 'client', new_callable=PropertyMock, return_value=MagicMock()):
        yield SlackService(workspace), workspace


@ee_only
class TestChannels:

    @pytest.mark.parametrize('typed', ['R&D', 'Cost & risk', 'a < b'])
    def test_slack_decision_search(self, ee_world, slack_service, typed):
        _, user, found = ee_world
        service, _ = slack_service
        payload, _ = service._handle_search(typed, user, 'trigger')
        text = json.dumps(payload)
        assert found.get_display_id() in text
        assert 'percent coverage' not in text

    def test_slack_percent_is_literal(self, ee_world, slack_service):
        _, user, _ = ee_world
        service, _ = slack_service
        payload, _ = service._handle_search('%', user, 'trigger')
        assert payload['text'].startswith('No decisions found')

    def test_slack_no_results_reply_escapes_the_query(self, ee_world, slack_service):
        _, user, _ = ee_world
        service, _ = slack_service
        payload, _ = service._handle_search('<!channel> & zzz', user, 'trigger')
        assert payload['text'] == 'No decisions found matching "&lt;!channel&gt; &amp; zzz".'

    def test_slack_ai_assistant_search(self, ee_world, slack_service):
        tenant_a, user, found = ee_world
        _, workspace = slack_service
        handler = SlackAIHandler(workspace, tenant_a)
        start = datetime.now(timezone.utc)
        payload, _ = handler._handle_search({'keywords': ['R&D'], 'original_query': 'R&D'}, user, start, False)
        assert found.get_display_id() in json.dumps(payload)
        empty, _ = handler._handle_search({'keywords': ['zzz'], 'original_query': '<!here> zzz'}, user, start,
                                          False)
        assert '<!here>' not in empty['text'] and '&lt;!here&gt;' in empty['text']

    def test_teams_bot_search(self, ee_world):
        tenant_a, user, found = ee_world
        workspace = TeamsWorkspace.query.filter_by(tenant_id=tenant_a.id).first()
        service = TeamsService(workspace)
        seen = {}

        def capture(decisions, query):
            seen['decisions'] = decisions
            return {}

        with patch.object(teams_service_module, 'build_search_results_card', capture):
            asyncio.run(service._handle_search('R&D', user, {}))
        assert [d.id for d in seen['decisions']] == [found.id]

    @pytest.fixture
    def ai_key(self, ee_world):
        tenant_a, user, _ = ee_world
        SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_EXTERNAL_API_ENABLED, 'true')
        tenant_a.ai_features_enabled = True
        tenant_a.ai_external_access_enabled = True
        tenant_a.ai_log_interactions = False
        db.session.commit()
        _, key = AIApiKeyService.create_key(user, tenant_a, 'Search', scopes=['read', 'search'])
        return key

    @pytest.mark.parametrize('typed', ['R&D', 'R&D risk', 'a < b'])
    def test_mcp_search_decisions(self, ee_world, ai_key, typed):
        _, _, found = ee_world
        payload, _ = handle_mcp_message({
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'search_decisions', 'arguments': {'query': typed}}}, ai_key)
        result = payload['result']
        assert result.get('isError') is not True, result
        assert [d['id'] for d in result['structuredContent']['decisions']] == [found.id]

    @pytest.mark.parametrize('typed', ['R&D', 'a < b'])
    def test_ai_rest_search(self, ee_world, ai_key, client, typed):
        _, _, found = ee_world
        response = client.post('/api/ai/search', json={'query': typed}, headers={'Authorization': f'Bearer {ai_key}'})
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        assert body['count'] == 1
        assert found.get_display_id() in json.dumps(body)
