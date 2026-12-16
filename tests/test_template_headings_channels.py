"""
The headings of an organisation's decision template outside the web app
(Enterprise Edition for Slack, Teams, the AI REST API and the Teams tab; the
helper and the personal data export are core).

An organisation that chose a template other than the default sees that
template's headings above the three text fields in every channel, and not
Context / Decision / Consequences. An organisation that chose none sees the
default headings, as before. The field names (`context`, `decision`,
`consequences`) never change. Slack and Teams also show the decision's type
next to its status.

Nothing here talks to Slack or Microsoft: the Slack client is a stand-in and
the Teams cards are checked as JSON.
"""
import json
import os
from datetime import datetime, timezone
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

import decision_templates
from models import db, ArchitectureDecision, SlackWorkspace, SystemConfig, TenantSettings, User

try:
    from tests.test_teams_tab_auth import (  # noqa: F401  (fixtures)
        ALICE, DOMAIN_A, EE_TESTS_ENABLED as _TAB_EE, client, real_app, tab_headers,
        tab_token_for, two_orgs,
    )
    from ee.backend.slack import slack_format
    from ee.backend.slack.slack_security import encrypt_token
    from ee.backend.slack.slack_service import SlackService
    from ee.backend.ai.slack.handlers import SlackAIHandler
    from ee.backend.teams import teams_cards
    from ee.backend.teams.teams_service import TeamsService
    from ee.backend.ai import AIApiKeyService
    EE_AVAILABLE = _TAB_EE
except ImportError:
    EE_AVAILABLE = False

EE_TESTS_ENABLED = EE_AVAILABLE and os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
ee_only = pytest.mark.skipif(
    not EE_TESTS_ENABLED,
    reason='Enterprise Edition tests require DECISION_RECORDS_EDITION=enterprise and EE modules',
)

CONTROLLED = decision_templates.get_template('controlled_change')['sections']
CONTROLLED_HEADINGS = [CONTROLLED[key]['label'] for key in decision_templates.SECTION_KEYS]
DEFAULT_HEADINGS = ['Context', 'Decision', 'Consequences']
FIXED_WORDS = ('Context', 'Consequences')


def choose_template(tenant, template_id):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    settings.decision_template_id = template_id
    db.session.commit()


def acme_decision(**changes):
    decision = ArchitectureDecision.query.filter_by(domain=DOMAIN_A).first()
    for name, value in changes.items():
        setattr(decision, name, value)
    db.session.commit()
    return decision


def created_through_lifecycle(tenant, title='R&D | a < b', context='Cost & risk, a < b <!channel>',
                              decision='Go & do', consequences='x > y', decision_type=None):
    """A decision saved as every channel saves one: sanitised by decision_lifecycle."""
    import decision_lifecycle
    user = User.query.filter_by(sso_domain=tenant.domain).first()
    outcome = decision_lifecycle.create_decision(
        title=title, context=context, decision=decision, consequences=consequences,
        domain=tenant.domain, tenant_id=tenant.id, actor=user, channel='web', decision_type=decision_type)
    db.session.commit()
    return outcome.decision


def assert_escaped_once(text):
    """Slack text that shows "&", "<" and ">" once, and no live mention."""
    assert '&amp;amp;' not in text and '&amp;lt;' not in text and '&amp;gt;' not in text, text
    assert '<!channel>' not in text, text


def assert_template_headings(text):
    for label in CONTROLLED_HEADINGS:
        assert label in text, label
    for word in FIXED_WORDS:
        assert word not in text, word


def assert_default_headings(text):
    for label in DEFAULT_HEADINGS:
        assert label in text, label


# ==================== The shared helper (core) ====================

class TestSectionHeadingsHelper:

    def test_an_organisation_that_chose_nothing_gets_the_default_headings(self, session, sample_tenant):
        assert decision_templates.section_headings(tenant_id=sample_tenant.id) == {
            'context': 'Context', 'decision': 'Decision', 'consequences': 'Consequences'}

    def test_the_chosen_template_gives_its_headings_in_field_order(self, session, sample_tenant):
        session.add(TenantSettings(tenant_id=sample_tenant.id, decision_template_id='governance'))
        session.commit()

        headings = decision_templates.section_headings(tenant_id=sample_tenant.id)

        assert list(headings) == ['context', 'decision', 'consequences']
        sections = decision_templates.get_template('governance')['sections']
        assert headings == {key: sections[key]['label'] for key in headings}

    def test_a_decision_without_tenant_id_is_found_by_its_domain(self, session, sample_tenant, sample_decision):
        session.add(TenantSettings(tenant_id=sample_tenant.id, decision_template_id='investment'))
        sample_decision.tenant_id = None
        session.commit()

        headings = decision_templates.section_headings(sample_decision)

        assert headings['context'] == decision_templates.get_template('investment')['sections']['context']['label']

    def test_an_unknown_stored_template_and_an_unknown_organisation_give_the_default(self, session, sample_tenant):
        session.add(TenantSettings(tenant_id=sample_tenant.id, decision_template_id='removed-later'))
        session.commit()

        assert decision_templates.section_headings(tenant_id=sample_tenant.id)['context'] == 'Context'
        assert decision_templates.section_headings(domain='nobody.example')['context'] == 'Context'
        assert decision_templates.section_headings()['consequences'] == 'Consequences'


# ==================== Personal data export (core) ====================

class TestPersonalDataExport:

    def test_decisions_carry_the_organisations_headings_and_type(self, session, sample_tenant, sample_user,
                                                                  sample_decision):
        from data_export import build_personal_data_export
        session.add(TenantSettings(tenant_id=sample_tenant.id, decision_template_id='controlled_change'))
        sample_decision.decision_type = 'Process change'
        session.commit()

        (entry,) = build_personal_data_export(sample_user)['decisions_authored']

        assert entry['section_headings'] == dict(zip(decision_templates.SECTION_KEYS, CONTROLLED_HEADINGS))
        assert entry['decision_type'] == 'Process change'
        # The field names stay what they were
        assert (entry['context'], entry['decision'], entry['consequences']) == (
            sample_decision.context, sample_decision.decision, sample_decision.consequences)

    def test_a_default_organisation_gets_the_default_headings(self, session, sample_user, sample_decision):
        from data_export import build_personal_data_export

        (entry,) = build_personal_data_export(sample_user)['decisions_authored']

        assert list(entry['section_headings'].values()) == DEFAULT_HEADINGS
        assert entry['decision_type'] is None

    def test_a_decision_the_person_can_no_longer_open_shows_no_headings(self, session, sample_user,
                                                                         sample_decision):
        from data_export import build_personal_data_export
        sample_decision.domain = 'elsewhere.example'
        session.commit()

        (entry,) = build_personal_data_export(sample_user)['decisions_authored']

        assert entry['section_headings'] is None and entry['context'] is None


# ==================== Slack ====================

@pytest.fixture
def slack(real_app, two_orgs):
    tenant_a, _ = two_orgs
    workspace = SlackWorkspace(
        tenant_id=tenant_a.id, workspace_id='T0HEADINGS', workspace_name='Acme',
        bot_token_encrypted=encrypt_token('xoxb-test'), is_active=True, notifications_enabled=True,
        notify_on_create=True, notify_on_status_change=True, default_channel_id='C0HEADINGS')
    db.session.add(workspace)
    db.session.commit()
    fake_client = MagicMock()
    with patch.object(SlackService, 'client', new_callable=PropertyMock, return_value=fake_client):
        yield SlackService(workspace), fake_client, tenant_a


def opened_view(fake_client):
    return fake_client.views_open.call_args.kwargs['view']


@ee_only
class TestSlack:

    def test_decision_detail_uses_the_template_headings(self, slack):
        service, _, tenant = slack
        choose_template(tenant, 'controlled_change')

        blocks = service._format_decision_detail_blocks(acme_decision())

        assert_template_headings(json.dumps(blocks))

    def test_decision_detail_of_a_default_organisation_is_unchanged(self, slack):
        service, _, _ = slack

        text = json.dumps(service._format_decision_detail_blocks(acme_decision()))

        assert_default_headings(text)
        assert '*:clipboard: Context*' in text and '*:warning: Consequences*' in text

    def test_channel_notification_heads_the_preview_with_the_first_heading(self, slack):
        service, _, tenant = slack
        choose_template(tenant, 'controlled_change')

        text = json.dumps(service._format_notification_blocks(acme_decision(), 'created'))

        assert f'*{CONTROLLED_HEADINGS[0]}:*' in text
        assert 'Context' not in text

    def test_channel_notification_of_a_default_organisation_still_says_context(self, slack):
        service, _, _ = slack

        assert '*Context:*' in json.dumps(service._format_notification_blocks(acme_decision(), 'created'))

    def test_create_modal_labels_and_prompts_are_the_templates(self, slack):
        service, fake_client, tenant = slack
        choose_template(tenant, 'controlled_change')
        user = User.query.filter_by(email=ALICE).first()

        service._open_create_modal('trigger', user, 'C1')
        view = opened_view(fake_client)

        inputs = {block['block_id']: block for block in view['blocks'] if block['type'] == 'input'}
        for key in decision_templates.SECTION_KEYS:
            block = inputs[f'{key}_block']
            # The ids keep the field names, so a submitted form is read as before
            assert block['element']['action_id'] == key
            assert block['label']['text'] == CONTROLLED[key]['label']
            assert block['hint']['text'] == CONTROLLED[key]['placeholder']
            assert block['element']['placeholder']['text'] == CONTROLLED[key]['hint']
        assert_template_headings(json.dumps(view))

    def test_save_as_decision_modal_is_labelled_the_same_and_keeps_the_message(self, slack):
        service, fake_client, tenant = slack
        choose_template(tenant, 'controlled_change')
        user = User.query.filter_by(email=ALICE).first()

        with patch.object(service, 'get_or_link_user', return_value=(None, user, False)):
            service._open_save_as_decision_modal({
                'trigger_id': 'trigger', 'user': {'id': 'U1'}, 'message': {'text': 'Swap the supplier'}})
        view = opened_view(fake_client)

        context = next(block for block in view['blocks'] if block.get('block_id') == 'context_block')
        assert context['label']['text'] == CONTROLLED['context']['label']
        assert context['element']['initial_value'] == 'Swap the supplier'
        assert_template_headings(json.dumps(view))

    def test_create_modal_of_a_default_organisation_keeps_the_default_labels(self, slack):
        service, fake_client, _ = slack
        user = User.query.filter_by(email=ALICE).first()

        service._open_create_modal('trigger', user, None)

        labels = [block['label']['text'] for block in opened_view(fake_client)['blocks']
                  if block.get('block_id') in ('context_block', 'decision_block', 'consequences_block')]
        assert labels == DEFAULT_HEADINGS

    def test_the_type_is_shown_next_to_the_status(self, slack):
        service, _, _ = slack
        decision = acme_decision(decision_type='Policy')

        detail = service._format_decision_detail_blocks(decision)
        notification = service._format_notification_blocks(decision, 'created')

        assert '*Type:* Policy' in detail[1]['fields'][0]['text']
        assert '*Type:* Policy' in notification[2]['fields'][0]['text']
        assert service._type_info(decision) == ' | Type: Policy'

    def test_no_type_line_for_a_decision_without_a_type(self, slack):
        service, _, _ = slack

        decision = acme_decision(decision_type=None)

        assert 'Type' not in json.dumps(service._format_decision_detail_blocks(decision))
        assert service._type_info(decision) == ''

    def test_ai_summary_and_explanation_use_the_template_headings(self, slack):
        _, _, tenant = slack
        choose_template(tenant, 'controlled_change')
        decision = acme_decision(decision_type='Process change')
        workspace = SlackWorkspace.query.filter_by(workspace_id='T0HEADINGS').one()
        handler = SlackAIHandler(workspace, tenant)
        user = User.query.filter_by(email=ALICE).first()
        parsed = {'decision_id': decision.get_display_id(), 'original_query': 'q'}

        summary, _ = handler._handle_summarize(parsed, user, datetime.now(timezone.utc), False)
        explanation, _ = handler._handle_explain(parsed, user, datetime.now(timezone.utc), False)

        assert_template_headings(json.dumps(summary))
        assert 'Process change' in json.dumps(summary)
        text = json.dumps(explanation)
        assert CONTROLLED_HEADINGS[0] in text and CONTROLLED_HEADINGS[2] in text
        assert 'Context' not in text and 'Consequences' not in text


@ee_only
class TestSlackFormatting:

    def test_decision_text_cannot_mention_a_channel(self, real_app, two_orgs):
        decision = created_through_lifecycle(
            two_orgs[0], title='Mentions', context='Tell <!channel> and <@U123>, & &lt;!here&gt; typed out')

        (block, *_) = slack_format.section_blocks(decision)
        text = block['text']['text']

        # Sanitising at entry removed the mentions; what was typed as text stays text
        assert '<!channel>' not in text and '<@U123>' not in text and '<!here>' not in text
        assert '&amp; &lt;!here&gt; typed out' in text
        assert '&amp;amp;' not in text and '&amp;lt;' not in text

    def test_escaping_is_idempotent_and_cuts_no_entity(self):
        assert slack_format.escape_mrkdwn('Cost &amp; risk, a &lt; b') == 'Cost &amp; risk, a &lt; b'
        assert slack_format.escape_mrkdwn('Cost & risk, a < b') == 'Cost &amp; risk, a &lt; b'
        assert slack_format.escape_mrkdwn(slack_format.escape_mrkdwn('x & y')) == 'x &amp; y'
        assert slack_format.plain('R&amp;D') == 'R&D'
        assert slack_format.link_label('A | B & C') == 'A ¦ B &amp; C'
        # Stored text cut inside an entity: the cut is made on the characters
        for limit in range(1, 12):
            out = slack_format.preview('ab&amp;cd&lt;ef', limit)
            assert '&amp;amp;' not in out
            body = out[:-3] if out.endswith('...') else out
            assert body.count('&') == body.count(';'), out

    def test_every_template_fits_the_modal_limits(self, real_app, two_orgs):
        tenant_a, _ = two_orgs
        for template in decision_templates.get_decision_template_catalog()['templates']:
            choose_template(tenant_a, template['id'])
            for block in slack_format.section_inputs(tenant_a.id):
                assert len(block['element']['placeholder']['text']) <= slack_format.PLAIN_TEXT_PLACEHOLDER_MAX
                assert len(block['label']['text']) <= slack_format.INPUT_LABEL_MAX
                assert len(block['hint']['text']) <= slack_format.INPUT_HINT_MAX

    def test_a_long_text_of_escaped_characters_stays_inside_a_section(self, real_app, two_orgs):
        decision = acme_decision(context='<' * 3000, decision='&' * 3000, consequences='x' * 3000)

        for limit in (200, 500, 2500):
            for block in slack_format.section_blocks(decision, limit=limit):
                assert len(block['text']['text']) <= slack_format.SECTION_TEXT_MAX
                assert not block['text']['text'].rstrip('.').endswith('&')
        field = slack_format.section_field(decision, 'context', 1500)
        assert len(field['text']) <= slack_format.FIELD_TEXT_MAX


# ==================== Teams ====================

@ee_only
class TestTeamsCards:

    def test_decision_card_uses_the_template_headings(self, real_app, two_orgs):
        tenant_a, _ = two_orgs
        choose_template(tenant_a, 'controlled_change')

        card = teams_cards.build_decision_detail_card(acme_decision())

        assert_template_headings(json.dumps(card))
        headings = [item['text'] for item in card['body'] if item.get('weight') == 'Bolder'][1:]
        assert headings == CONTROLLED_HEADINGS

    def test_decision_card_of_a_default_organisation_is_unchanged(self, real_app, two_orgs):
        card = teams_cards.build_decision_detail_card(acme_decision())

        headings = [item['text'] for item in card['body'] if item.get('weight') == 'Bolder'][1:]
        assert headings == DEFAULT_HEADINGS

    def test_create_form_takes_the_organisations_template(self, real_app, two_orgs):
        tenant_a, _ = two_orgs
        choose_template(tenant_a, 'controlled_change')

        card = teams_cards.build_create_decision_form_card(
            prefill_context='From a message', template=TeamsService._form_template(tenant_a))

        inputs = {item['id']: item for item in card['body'] if item.get('type') == 'Input.Text'}
        for key in decision_templates.SECTION_KEYS:
            assert inputs[key]['label'] == CONTROLLED[key]['label']
            assert inputs[key]['placeholder'] == CONTROLLED[key]['placeholder']
        assert inputs['context']['value'] == 'From a message'
        assert_template_headings(json.dumps(card))

    def test_create_form_without_a_template_has_the_default_labels(self, real_app):
        card = teams_cards.build_create_decision_form_card()

        labels = [item['label'] for item in card['body']
                  if item.get('id') in decision_templates.SECTION_KEYS]
        assert labels == DEFAULT_HEADINGS

    def test_the_type_is_a_fact_after_the_status(self, real_app, two_orgs):
        decision = acme_decision(decision_type='Policy')

        detail = teams_cards.build_decision_detail_card(decision)
        notification = teams_cards.build_notification_card(decision, 'status_changed')
        listing = json.dumps(teams_cards.build_decision_list_card([decision]), ensure_ascii=False)

        assert [fact['title'] for fact in detail['body'][1]['facts']][:2] == ['Status', 'Type']
        assert {'title': 'Type', 'value': 'Policy'} in notification['body'][2]['facts']
        assert 'Accepted · Policy' in listing

    def test_no_type_fact_without_a_type(self, real_app, two_orgs):
        card = teams_cards.build_decision_detail_card(acme_decision(decision_type=None))

        assert 'Type' not in [fact['title'] for fact in card['body'][1]['facts']]


# ==================== The Teams tab ====================

@ee_only
class TestTeamsTab:

    def test_decision_answers_carry_the_headings(self, client, two_orgs):
        tenant_a, _ = two_orgs
        choose_template(tenant_a, 'controlled_change')
        decision = acme_decision()
        headers = tab_headers(tab_token_for(ALICE))

        detail = client.get(f'/api/teams/tab/decisions/{decision.id}', headers=headers).get_json()
        (listed,) = client.get('/api/teams/tab/decisions', headers=headers).get_json()

        expected = dict(zip(decision_templates.SECTION_KEYS, CONTROLLED_HEADINGS))
        assert detail['section_headings'] == expected and listed['section_headings'] == expected
        # The fields keep their names
        assert detail['context'] == 'context'

    def test_spaces_answer_carries_the_create_form_copy(self, client, two_orgs):
        tenant_a, _ = two_orgs
        choose_template(tenant_a, 'controlled_change')

        body = client.get('/api/teams/tab/spaces', headers=tab_headers(tab_token_for(ALICE))).get_json()

        assert body['spaces'][0]['name'] == f'General {DOMAIN_A}'
        assert body['sections'] == {
            key: {'label': CONTROLLED[key]['label'], 'placeholder': CONTROLLED[key]['placeholder']}
            for key in decision_templates.SECTION_KEYS}

    def test_a_default_organisation_gets_the_default_headings(self, client, two_orgs):
        decision = acme_decision()

        detail = client.get(f'/api/teams/tab/decisions/{decision.id}',
                            headers=tab_headers(tab_token_for(ALICE))).get_json()

        assert detail['section_headings'] == dict(zip(decision_templates.SECTION_KEYS, DEFAULT_HEADINGS))


# ==================== The AI REST API ====================

@pytest.fixture
def api(client, two_orgs):
    tenant_a, _ = two_orgs
    SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
    SystemConfig.set(SystemConfig.KEY_AI_EXTERNAL_API_ENABLED, 'true')
    tenant_a.ai_features_enabled = True
    tenant_a.ai_external_access_enabled = True
    tenant_a.ai_log_interactions = False
    db.session.commit()
    user = User.query.filter_by(email=ALICE).first()
    _, full_key = AIApiKeyService.create_key(user, tenant_a, 'Headings', scopes=['read', 'search', 'write'])
    return client, {'Authorization': f'Bearer {full_key}'}, tenant_a


@ee_only
class TestAIRestApi:

    def test_a_decision_carries_the_headings_and_type_beside_unchanged_fields(self, api):
        client, headers, tenant = api
        choose_template(tenant, 'controlled_change')
        decision = acme_decision(decision_type='Process change')

        body = client.get(f'/api/ai/decisions/{decision.id}', headers=headers).get_json()

        assert body['section_headings'] == dict(zip(decision_templates.SECTION_KEYS, CONTROLLED_HEADINGS))
        assert body['decision_type'] == 'Process change'
        assert (body['context'], body['decision'], body['consequences']) == ('context', 'decision', 'consequences')
        for field in ('id', 'display_id', 'decision_number', 'title', 'status', 'created_at', 'updated_at',
                      'creator', 'owner'):
            assert field in body

    def test_a_default_organisation_gets_the_default_headings(self, api):
        client, headers, _ = api

        body = client.get(f'/api/ai/decisions/{acme_decision().id}', headers=headers).get_json()

        assert body['section_headings'] == dict(zip(decision_templates.SECTION_KEYS, DEFAULT_HEADINGS))

    def test_list_and_history_carry_the_type(self, api):
        client, headers, _ = api
        decision = acme_decision(decision_type='Policy')

        listed = client.get('/api/ai/decisions', headers=headers).get_json()['decisions']

        assert listed[0]['decision_type'] == 'Policy'
        assert 'context_preview' in listed[0]
        history = client.get(f'/api/ai/decisions/{decision.id}/history', headers=headers).get_json()
        assert all('decision_type' in entry for entry in history['history'])

    def test_create_accepts_a_type_of_the_template_and_refuses_others(self, api):
        client, headers, tenant = api
        choose_template(tenant, 'controlled_change')
        allowed = decision_templates.get_decision_types('controlled_change')
        fields = {'context': 'c', 'decision': 'd', 'consequences': 'q'}

        created = client.post('/api/ai/decisions', headers=headers,
                              json={'title': 'Typed', 'decision_type': allowed[0], **fields})
        refused = client.post('/api/ai/decisions', headers=headers,
                              json={'title': 'Wrongly typed', 'decision_type': 'Not a type', **fields})

        assert created.status_code == 201, created.get_json()
        assert created.get_json()['decision']['decision_type'] == allowed[0]
        assert ArchitectureDecision.query.filter_by(title='Typed').one().decision_type == allowed[0]
        assert refused.status_code == 400
        assert refused.get_json()['code'] == 'invalid_decision_type'
        assert refused.get_json()['allowed'] == allowed
        assert ArchitectureDecision.query.filter_by(title='Wrongly typed').count() == 0

    def test_create_without_a_type_works_as_before(self, api):
        client, headers, _ = api

        response = client.post('/api/ai/decisions', headers=headers, json={
            'title': 'Untyped', 'context': 'c', 'decision': 'd', 'consequences': 'q'})

        assert response.status_code == 201
        assert response.get_json()['decision']['decision_type'] is None

    def test_openapi_describes_the_headings_without_renaming_fields(self, client):
        schemas = client.get('/api/ai/openapi.json').get_json()['components']['schemas']

        decision = schemas['Decision']['properties']
        assert {'context', 'decision', 'consequences', 'section_headings', 'decision_type'} <= set(decision)
        assert decision['section_headings']['required'] == list(decision_templates.SECTION_KEYS)
        assert schemas['CreateDecision']['required'] == ['title', 'context', 'decision', 'consequences']
        assert 'decision_type' in schemas['CreateDecision']['properties']


# ==================== MCP tool descriptions ====================

@ee_only
class TestMCPCreateDecisionDescription:

    def test_the_context_field_is_described_for_any_industry(self):
        from ee.backend.ai.mcp.tools import TOOLS
        create = next(tool for tool in TOOLS if tool['name'] == 'create_decision')
        properties = create['inputSchema']['properties']

        description = properties['context']['description']

        # The field keeps its name; its description points to the organisation's heading
        assert 'get_decision_template' in description
        for software_word in ('forces', 'architecture', 'technical'):
            assert software_word not in description.lower(), software_word
        assert set(decision_templates.SECTION_KEYS) <= set(properties)


# ==================== Slack: stored text is escaped once ====================

@ee_only
class TestSlackEscapesStoredTextOnce:
    """Text and titles are stored sanitised (& as &amp;); Slack must not escape them again."""

    def test_decision_view_and_notification(self, slack):
        service, _, tenant = slack
        decision = created_through_lifecycle(tenant)
        assert decision.context.startswith('Cost &amp; risk')  # how it is stored

        for blocks in (service._format_decision_detail_blocks(decision),
                       service._format_notification_blocks(decision, 'created')):
            text = json.dumps(blocks, ensure_ascii=False)
            assert_escaped_once(text)
            assert 'Cost &amp; risk, a &lt; b' in text
        detail = service._format_decision_detail_blocks(decision)
        # The header is plain text: the title as typed
        assert detail[0]['text']['text'].endswith('R&D | a < b')
        assert 'Go &amp; do' in json.dumps(detail) and 'x &gt; y' in json.dumps(detail)
        link = service._format_notification_blocks(decision, 'created')[1]['text']['text']
        assert link.endswith(': R&amp;D ¦ a &lt; b>*')
        assert link.count('|') == 1

    def test_lists_search_and_status_modal(self, slack):
        service, fake_client, tenant = slack
        decision = created_through_lifecycle(tenant)
        user = User.query.filter_by(email=ALICE).first()

        listing, _ = service._handle_list('', user, 'trigger')
        found, _ = service._handle_search('risk', user, 'trigger')
        service._open_change_status_modal('trigger', decision.id, user)
        status_modal = opened_view(fake_client)
        for payload in (listing, found, status_modal):
            text = json.dumps(payload, ensure_ascii=False)
            assert_escaped_once(text)
            assert 'R&amp;D | a &lt; b' in text

    def test_messages_after_creating_from_the_modal(self, slack):
        service, fake_client, tenant = slack
        user = User.query.filter_by(email=ALICE).first()
        payload = {
            'user': {'id': 'U_CREATOR'},
            'view': {
                'callback_id': 'create_decision',
                'private_metadata': f'{user.id}:C_ORIGIN',
                'state': {'values': {
                    'title_block': {'title': {'value': 'R&D | a < b'}},
                    'context_block': {'context': {'value': 'Cost & risk, a < b <!channel>'}},
                    'decision_block': {'decision': {'value': 'Go & do'}},
                    'consequences_block': {'consequences': {'value': 'x > y'}},
                    'status_block': {'status': {'selected_option': {'value': 'proposed'}}},
                    'owner_block': {'owner': {'selected_user': 'U_OWNER'}},
                }},
            },
        }
        fake_client.conversations_open.return_value = {'ok': True, 'channel': {'id': 'D_DM'}}
        fake_client.users_info.return_value = {'ok': True, 'user': {'profile': {'email': 'owner@elsewhere.test'}}}

        service._create_decision_from_modal(payload)

        posts = [call.kwargs for call in fake_client.chat_postMessage.call_args_list]
        assert len(posts) >= 3  # channel notification, confirmation, owner's message
        owner = next(post for post in posts if 'assigned as the owner' in post['text'])
        for post in posts:
            text = json.dumps(post, ensure_ascii=False)
            assert_escaped_once(text)
            assert 'R&amp;D' in text
        assert 'Cost &amp; risk, a &lt; b' in json.dumps(owner, ensure_ascii=False)

    def test_ai_summary_and_explanation(self, slack):
        _, _, tenant = slack
        decision = created_through_lifecycle(tenant)
        workspace = SlackWorkspace.query.filter_by(workspace_id='T0HEADINGS').one()
        handler = SlackAIHandler(workspace, tenant)
        user = User.query.filter_by(email=ALICE).first()
        parsed = {'decision_id': decision.get_display_id(), 'original_query': 'q'}

        summary, _ = handler._handle_summarize(parsed, user, datetime.now(timezone.utc), False)
        explanation, _ = handler._handle_explain(parsed, user, datetime.now(timezone.utc), False)

        for answer in (summary, explanation):
            text = json.dumps(answer, ensure_ascii=False)
            assert_escaped_once(text)
            assert '*R&amp;D | a &lt; b*' in text
            assert 'Cost &amp; risk, a &lt; b' in text


# ==================== One organisation's template does not reach another ====================

@ee_only
class TestTemplatesStayWithTheirOrganisation:

    @pytest.mark.parametrize('chooser', ['a', 'b'])
    def test_only_the_choosing_organisation_sees_its_headings(self, chooser, api, slack, two_orgs):
        client, ai_headers, tenant_a = api
        tenant_b = two_orgs[1]
        choose_template(tenant_a if chooser == 'a' else tenant_b, 'controlled_change')
        service, _, _ = slack  # Organisation A's Slack workspace
        decision = acme_decision()

        outputs = {
            'slack': json.dumps(service._format_decision_detail_blocks(decision)),
            'teams': json.dumps(teams_cards.build_decision_detail_card(decision)),
            'tab': json.dumps(client.get(f'/api/teams/tab/decisions/{decision.id}',
                                         headers=tab_headers(tab_token_for(ALICE))).get_json()),
            'api': json.dumps(client.get(f'/api/ai/decisions/{decision.id}', headers=ai_headers).get_json()),
        }

        for channel, text in outputs.items():
            if chooser == 'a':
                assert CONTROLLED_HEADINGS[0] in text, channel
            else:
                assert CONTROLLED_HEADINGS[0] not in text, channel
                assert 'Consequences' in text, channel


# ==================== The Teams tab reads the template once per request ====================

@ee_only
class TestTeamsTabQueries:

    def test_the_list_reads_the_organisations_settings_once(self, client, two_orgs):
        from sqlalchemy import event
        tenant_a, _ = two_orgs
        choose_template(tenant_a, 'governance')
        for number in range(2, 8):
            db.session.add(ArchitectureDecision(
                tenant_id=tenant_a.id, domain=tenant_a.domain, decision_number=number, title=f'D{number}',
                status='proposed', context='c', decision='d', consequences='q'))
        db.session.commit()
        headers = tab_headers(tab_token_for(ALICE))
        statements = []

        def record(conn, cursor, statement, *args):
            statements.append(statement)

        event.listen(db.engine, 'before_cursor_execute', record)
        try:
            listing = client.get('/api/teams/tab/decisions', headers=headers).get_json()
        finally:
            event.remove(db.engine, 'before_cursor_execute', record)

        assert len(listing) == 7
        assert all(item['section_headings']['context'] == 'Matter and background' for item in listing)
        settings_reads = [s for s in statements if 'FROM tenant_settings' in s]
        assert len(settings_reads) == 1, settings_reads
