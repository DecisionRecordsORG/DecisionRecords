"""
Notification emails: wording, recipients and links.

The emails describe "decisions" and "decision records" for any kind of team.
They carry no "[ADR]" prefix and refer to a decision by the display ID shown
in the app.
"""
import inspect
from unittest.mock import patch

import pytest

import notifications
from tests.email_capture import capture_emails
from models import ArchitectureDecision, AuthConfig, EmailConfig, Subscription, Tenant, TenantMembership, User, db

DOMAIN = 'example.com'
OLD_WORDING = ('[ADR]', 'ADR-', 'Architecture Decision', 'architecture decision',
               'architectural decision', 'Architecture Decisions')


@pytest.fixture
def email_config(session):
    config = EmailConfig(
        domain='system', smtp_server='smtp.example.test', smtp_port=587,
        smtp_username='mailer', smtp_password='secret', from_email='noreply@example.test',
        enabled=True)
    session.add(config)
    session.commit()
    return config


def make_user(session, email, **subscription):
    """An account and its membership of the organisation of its address's domain
    (decision emails go to the members of the decision's organisation)."""
    domain = email.split('@')[1]
    tenant = Tenant.query.filter_by(domain=domain).first()
    if tenant is None:
        tenant = Tenant(domain=domain, name=domain)
        session.add(tenant)
        session.flush()
    user = User(email=email, sso_domain=domain, auth_type='local')
    user.set_name(full_name=email.split('@')[0].title())
    session.add(user)
    session.flush()
    session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id))
    if subscription:
        session.add(Subscription(user_id=user.id, **subscription))
    session.commit()
    return user


def make_decision(session, author, *, number=7, prefix='XMP', status='proposed', **extra):
    if prefix and not AuthConfig.query.filter_by(domain=DOMAIN).first():
        session.add(AuthConfig(domain=DOMAIN, tenant_prefix=prefix))
    decision = ArchitectureDecision(
        title='Raise list prices by 4%', context='Supplier costs rose.',
        decision='Raise prices from March.', consequences='Some customers may churn.',
        status=status, domain=DOMAIN, created_by_id=author.id, updated_by_id=author.id,
        decision_number=number, **extra)
    session.add(decision)
    session.commit()
    return decision


@pytest.fixture
def sent():
    """Every email handed to send_email, as dicts."""
    calls = []

    def record(email_config, to_email, subject, html_content, text_content=None):
        calls.append({'to': to_email, 'subject': subject, 'html': html_content, 'text': text_content})
        return True

    with capture_emails(record):
        yield calls


def assert_no_old_wording(message):
    for part in ('subject', 'html', 'text'):
        for phrase in OLD_WORDING:
            assert phrase not in message[part], f'{phrase!r} found in {part}'


class TestNewDecisionEmail:

    def test_subject_and_body_use_decision_wording(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        decision = make_decision(session, author)

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        assert len(sent) == 1
        message = sent[0]
        assert message['to'] == f'reader@{DOMAIN}'
        assert message['subject'] == 'XMP-007 recorded: Raise list prices by 4%'
        for body in (message['html'], message['text']):
            assert 'Author recorded a new decision' in body
        for body in (message['html'], message['text']):
            assert 'XMP-007' in body and 'Raise list prices by 4%' in body
            assert 'Supplier costs rose.' in body
            assert 'Raise prices from March.' in body
            assert 'Some customers may churn.' in body
            assert 'Proposed' in body
            assert 'Author' in body
        assert_no_old_wording(message)

    def test_creator_and_other_tenants_are_not_notified(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}', notify_on_create=True)
        make_user(session, 'reader@other.test', notify_on_create=True)
        make_user(session, f'quiet@{DOMAIN}', notify_on_create=False)
        decision = make_decision(session, author)

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        assert sent == []

    def test_nothing_is_sent_without_enabled_email(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        decision = make_decision(session, author)
        email_config.enabled = False

        notifications.notify_subscribers_new_decision(db, decision, email_config)
        notifications.notify_subscribers_new_decision(db, decision, None)

        assert sent == []


class TestDecisionUpdatedEmail:

    def test_update_subject_and_body(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_update=True)
        decision = make_decision(session, author)

        notifications.notify_subscribers_decision_updated(
            db, decision, email_config, change_reason='New supplier quote')

        assert len(sent) == 1
        message = sent[0]
        assert message['subject'] == 'XMP-007 edited: Raise list prices by 4%'
        for body in (message['html'], message['text']):
            assert 'Author edited XMP-007' in body
            assert 'Raise list prices by 4%' in body
            assert 'New supplier quote' in body
        assert_no_old_wording(message)

    def test_status_change_subject_reaches_status_subscribers(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'status@{DOMAIN}', notify_on_update=False, notify_on_status_change=True)
        make_user(session, f'neither@{DOMAIN}', notify_on_update=False, notify_on_status_change=False)
        decision = make_decision(session, author, status='accepted')

        notifications.notify_subscribers_decision_updated(db, decision, email_config, status_changed=True)

        assert [message['to'] for message in sent] == [f'status@{DOMAIN}']
        assert sent[0]['subject'] == 'XMP-007 now accepted: Raise list prices by 4%'
        assert 'Author changed XMP-007 to Accepted' in sent[0]['text']
        assert "you chose to hear when a decision's status changes" in sent[0]['text']
        assert_no_old_wording(sent[0])

    def test_plain_update_skips_status_only_subscribers_and_the_editor(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}', notify_on_update=True)
        make_user(session, f'status@{DOMAIN}', notify_on_update=False, notify_on_status_change=True)
        decision = make_decision(session, author)

        notifications.notify_subscribers_decision_updated(db, decision, email_config)

        assert sent == []


class TestDecisionOwnerEmail:

    def test_owner_email_is_sent_with_display_id_and_link(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        decision = make_decision(session, author)

        result = notifications.notify_decision_owner(
            email_config, decision, f'owner@{DOMAIN}', 'Olu Owner', 'https://app.example.test')

        assert result is True
        message = sent[0]
        assert message['to'] == f'owner@{DOMAIN}'
        assert message['subject'] == 'XMP-007 assigned to you: Raise list prices by 4%'
        link = f'https://app.example.test/{DOMAIN}/decision/{decision.id}'
        for body in (message['html'], message['text']):
            assert 'Hello Olu Owner,' in body
            assert 'Author made you the owner of XMP-007' in body
            assert 'Raise list prices by 4%' in body
            assert link in body
            assert 'you are recorded as the person who made this decision' in body
        assert_no_old_wording(message)

    def test_owner_email_without_base_url_has_no_link(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        decision = make_decision(session, author)

        notifications.notify_decision_owner(email_config, decision, f'owner@{DOMAIN}')

        assert 'Hello owner,' in sent[0]['text']
        assert 'Open the decision' not in sent[0]['text']
        assert 'href=' not in sent[0]['html']

    def test_owner_email_not_sent_without_enabled_email(self, session, sent):
        author = make_user(session, f'author@{DOMAIN}')
        decision = make_decision(session, author)

        assert notifications.notify_decision_owner(None, decision, f'owner@{DOMAIN}') is False
        assert sent == []


class TestDecisionHeading:

    def test_tenant_without_prefix_uses_fallback_display_id(self, session):
        author = make_user(session, f'author@{DOMAIN}')
        decision = make_decision(session, author, prefix=None)

        assert notifications.decision_heading(decision) == f'{decision.get_display_id()}: Raise list prices by 4%'

    def test_decision_without_a_number_uses_title_only(self, session):
        author = make_user(session, f'author@{DOMAIN}')
        decision = make_decision(session, author, number=None)

        assert notifications.decision_heading(decision) == 'Raise list prices by 4%'


class TestAccountEmailsUseProductName:

    @pytest.mark.parametrize('function_name', [
        'send_setup_token_email', 'send_account_setup_email', 'send_account_recovery_email',
        'send_feedback_email', 'send_contact_email', 'send_sponsorship_inquiry_email',
    ])
    def test_app_name_defaults_to_decision_records(self, function_name):
        function = getattr(notifications, function_name)

        assert inspect.signature(function).parameters['app_name'].default == 'Decision Records'

    def test_account_setup_email_names_the_product(self, session, email_config, sent):
        notifications.send_account_setup_email(
            email_config, 'New Comer', f'newcomer@{DOMAIN}',
            'https://app.example.test/example.com/setup?token=abc', 48, tenant_name=DOMAIN)

        message = sent[0]
        assert message['subject'] == 'Finish setting up your Decision Records account'
        assert 'https://app.example.test/example.com/setup?token=abc' in message['html']
        assert 'https://app.example.test/example.com/setup?token=abc' in message['text']
        assert_no_old_wording(message)

    def test_recovery_email_names_the_product(self, session, email_config, sent):
        notifications.send_account_recovery_email(
            email_config, 'Pat', f'pat@{DOMAIN}', 'https://app.example.test/example.com/setup?token=abc', 2)

        message = sent[0]
        assert message['subject'] == 'Reset how you sign in to Decision Records'
        assert 'https://app.example.test/example.com/setup?token=abc' in message['text']
        assert_no_old_wording(message)


class TestTextInHtmlEmails:
    """Only tag-shaped text is removed from the HTML part: comparisons stay."""

    SENTENCE = 'x < 5 and y > 3'
    ESCAPED = 'x &lt; 5 and y &gt; 3'

    def test_helper_keeps_comparisons_and_removes_tags(self):
        assert notifications._h(self.SENTENCE) == self.ESCAPED
        assert notifications._h('a<5, b>3 & c') == 'a&lt;5, b&gt;3 &amp; c'
        assert notifications._h('<a href="https://evil.test">Click</a> <!-- hidden --> me') == 'Click  me'
        assert notifications._h('<script>alert(1)</script>') == 'alert(1)'
        assert notifications._h('<!DOCTYPE html><?xml version="1.0"?>text') == 'text'
        # An escaped tag shows as text, never as live markup
        assert notifications._h('&lt;script&gt;') == '&lt;script&gt;'

    @pytest.mark.parametrize('field', ['title', 'context', 'decision', 'consequences'])
    def test_new_decision_email_keeps_the_sentence_in_each_field(self, session, email_config, sent, field):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        decision = make_decision(session, author)
        setattr(decision, field, self.SENTENCE)
        session.commit()

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        [message] = sent
        assert self.ESCAPED in message['html']
        assert self.SENTENCE in message['text']

    @pytest.mark.parametrize('field', ['title', 'context', 'decision', 'consequences', 'change_reason'])
    def test_updated_email_keeps_the_sentence_in_each_field(self, session, email_config, sent, field):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_update=True, notify_on_status_change=True)
        decision = make_decision(session, author)
        reason = None
        if field == 'change_reason':
            reason = self.SENTENCE
        else:
            setattr(decision, field, self.SENTENCE)
            session.commit()

        notifications.notify_subscribers_decision_updated(db, decision, email_config, reason, True)

        [message] = sent
        assert self.ESCAPED in message['html']

    def test_owner_email_keeps_the_sentence_in_the_title(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        decision = make_decision(session, author)
        decision.title = self.SENTENCE
        session.commit()

        notifications.notify_decision_owner(email_config, decision, f'owner@{DOMAIN}', 'Owner',
                                            'https://app.example.test')

        [message] = sent
        assert self.ESCAPED in message['html']


# ==================== The shared layout and the redesigned decision emails ====================

import re  # noqa: E402

import decision_lifecycle  # noqa: E402
from models import Tenant, TenantSettings  # noqa: E402

BASE = 'https://app.example.test'
HOSTILE = '<script>alert("x")</script> "Quoted" & \'single\''


def every_email(session, email_config, sent, monkeypatch):
    """One of each email built in notifications.py, as (name, subject, html, text)."""
    from datetime import datetime, timezone
    monkeypatch.setenv('APP_BASE_URL', BASE)
    author = make_user(session, f'author@{DOMAIN}')
    make_user(session, f'reader@{DOMAIN}', notify_on_create=True, notify_on_update=True,
              notify_on_status_change=True)
    decision = make_decision(session, author)
    notifications.notify_subscribers_new_decision(db, decision, email_config)
    notifications.notify_subscribers_decision_updated(db, decision, email_config, 'A reason')
    notifications.notify_subscribers_decision_updated(db, decision, email_config, 'A note', True)
    notifications.notify_decision_owner(email_config, decision, f'owner@{DOMAIN}', 'Olu Owner', BASE)
    notifications.send_setup_token_email(email_config, 'Pat', f'pat@{DOMAIN}', f'{BASE}/s?t=1', 48)
    notifications.send_account_setup_email(email_config, 'Pat', f'pat@{DOMAIN}', f'{BASE}/s?t=2', 48, 'Org')
    notifications.send_account_recovery_email(email_config, 'Pat', f'pat@{DOMAIN}', f'{BASE}/s?t=3', 2)
    notifications.send_feedback_email(email_config, 'Pat', f'pat@{DOMAIN}', 'Good tool', True)
    notifications.send_contact_email(email_config, 'Pat', f'pat@{DOMAIN}', 'Hello', team_focus='Plants')
    notifications.send_sponsorship_inquiry_email(email_config, 'Org', f'pat@{DOMAIN}', 'Pat', 'Hosting', 'Hi')
    emails = [(f'sent {index}', m['subject'], m['html'], m['text']) for index, m in enumerate(sent)]
    for purpose in ('signup', 'access_request', 'other'):
        emails.append((f'verification {purpose}',
                       *notifications.build_verification_email(f'{BASE}/api/auth/verify-email/tok', purpose)))
    emails.append(('test', *notifications.build_test_email()))
    for first in (True, False):
        emails.append((f'welcome {first}', *notifications.build_welcome_email(
            first_name='Pat', organisation_name='Org', organisation_url=f'{BASE}/{DOMAIN}',
            new_decision_url=f'{BASE}/{DOMAIN}/decision/new', login_url=f'{BASE}/{DOMAIN}/login',
            settings_url=f'{BASE}/{DOMAIN}/admin', is_first_member=first, integrations=('Slack',),
            support_email='help@example.test')))
    emails.append(('signup notice', *notifications.build_signup_notification_email(
        name='Pat', email=f'pat@{DOMAIN}', organisation_name='Org', organisation_domain=DOMAIN,
        channel_label='Google sign-in', is_new_organisation=True, member_count=1,
        created_at_utc=datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc), tenants_url=f'{BASE}/superadmin/tenants')))
    return emails


class TestSharedLayout:

    def test_every_email_uses_the_layout_and_keeps_a_text_part(self, session, email_config, sent, monkeypatch):
        emails = every_email(session, email_config, sent, monkeypatch)

        assert len(emails) == 17
        for name, subject, html_part, text_part in emails:
            assert html_part.startswith('<!DOCTYPE html>'), name
            assert '<html lang="en-GB">' in html_part, name
            assert '<meta name="color-scheme" content="light dark">' in html_part, name
            assert 'max-width: 600px' in html_part, name
            assert 'role="presentation"' in html_part, name
            assert html_part.count('<h1') == 1, name
            assert text_part and text_part.strip(), name
            assert '\n' not in subject and subject.strip() == subject, name

    def test_no_email_loads_anything_from_elsewhere(self, session, email_config, sent, monkeypatch):
        for name, _, html_part, _ in every_email(session, email_config, sent, monkeypatch):
            assert '<img' not in html_part and '<script' not in html_part, name
            assert '<link' not in html_part and '@import' not in html_part and 'url(' not in html_part, name
            assert 'http://' not in html_part, name
            assert re.search(r'\bsrc=', html_part) is None, name
            assert '!' not in re.sub(r'(?is)<head>.*?</head>|<!DOCTYPE[^>]*>|<!--.*?-->|&#847;', '', html_part) \
                .replace('!important', ''), name

    def test_preheader_is_hidden_and_present(self, session, email_config, sent, monkeypatch):
        for name, _, html_part, _ in every_email(session, email_config, sent, monkeypatch):
            assert 'display: none; max-height: 0; overflow: hidden; mso-hide: all' in html_part, name


class TestDecisionEmailDesign:

    def test_values_people_supplied_are_escaped(self, session, email_config, sent, monkeypatch):
        monkeypatch.setenv('APP_BASE_URL', BASE)
        author = make_user(session, f'author@{DOMAIN}')
        author.set_name(full_name=HOSTILE)
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True, notify_on_update=True)
        decision = make_decision(session, author)
        for field in ('title', 'context', 'decision', 'consequences'):
            setattr(decision, field, HOSTILE)
        session.commit()

        notifications.notify_subscribers_new_decision(db, decision, email_config)
        notifications.notify_subscribers_decision_updated(db, decision, email_config, HOSTILE)
        notifications.notify_decision_owner(email_config, decision, f'owner@{DOMAIN}', HOSTILE, BASE)

        assert len(sent) == 3
        for message in sent:
            assert '<script>' not in message['html']
            assert '&quot;Quoted&quot; &amp; &#x27;single&#x27;' in message['html']
            # The plain-text part is not HTML: it shows the words as written
            assert 'alert("x")' in message['text'] and '"Quoted" & \'single\'' in message['text']

    def test_sections_use_the_organisations_template_headings(self, session, email_config, sent):
        tenant = Tenant(domain=DOMAIN, name='Riverside Council')
        session.add(tenant)
        session.flush()
        session.add(TenantSettings(tenant_id=tenant.id, decision_template_id='governance'))
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        decision = make_decision(session, author, tenant_id=tenant.id)

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        [message] = sent
        for body in (message['html'], message['text']):
            assert 'Matter and background' in body
            assert 'Decision and reasons' in body
            assert 'Alternatives, interests and implications' in body
            assert 'Riverside Council' in body
        assert '>Context<' not in message['html'] and '>Consequences<' not in message['html']

    def test_default_template_headings_without_a_chosen_template(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        decision = make_decision(session, author)

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        assert '>Context</h2>' in sent[0]['html'] and '>Consequences</h2>' in sent[0]['html']

    def test_long_sections_are_shortened_with_a_link_to_the_rest(self, session, email_config, sent, monkeypatch):
        monkeypatch.setenv('APP_BASE_URL', BASE)
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        long_text = 'First line.\nSecond line. ' + ' '.join(f'word{index}' for index in range(400)) + ' THE-END'
        decision = make_decision(session, author)
        decision.context = long_text
        session.commit()

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        [message] = sent
        link = f'{BASE}/{DOMAIN}/decision/{decision.id}'
        assert 'THE-END' not in message['html'] and 'THE-END' not in message['text']
        assert 'First line.<br>Second line.' in message['html']
        assert f'Read the rest in Decision Records: {link}' in message['text']
        assert 'Read the rest in Decision Records</a>' in message['html']
        assert message['html'].count('Read the rest') == 1  # the short sections are whole
        preview, shortened = notifications.preview_text(long_text)
        assert shortened and preview.endswith('…') and len(preview) <= notifications.SECTION_PREVIEW_CHARS + 1

    def test_short_sections_are_whole(self):
        assert notifications.preview_text('Short.\n\nText.') == ('Short.\n\nText.', False)
        assert notifications.preview_text('<p>One</p><p>Two</p>') == ('One\nTwo', False)

    def test_button_opens_the_decision_and_footer_links_the_profile(self, session, email_config, sent, monkeypatch):
        monkeypatch.setenv('APP_BASE_URL', BASE + '/')
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_update=True)
        decision = make_decision(session, author)

        notifications.notify_subscribers_decision_updated(db, decision, email_config)

        [message] = sent
        link = f'{BASE}/{DOMAIN}/decision/{decision.id}'
        assert f'href="{link}"' in message['html'] and '>Open the decision</a>' in message['html']
        assert f'Open the decision: {link}' in message['text']
        assert f'href="{BASE}/{DOMAIN}/profile"' in message['html']
        assert 'you chose to hear when decisions are edited at example.com' in message['text']

    def test_without_an_address_there_is_no_button(self, session, email_config, sent, monkeypatch):
        monkeypatch.delenv('APP_BASE_URL', raising=False)
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        long_text = 'x ' * 700
        decision = make_decision(session, author)
        decision.context = long_text
        session.commit()

        notifications.notify_subscribers_new_decision(db, decision, email_config)

        [message] = sent
        assert 'href=' not in message['html']
        assert 'The full text is in Decision Records.' in message['text']

    def test_plain_text_carries_the_same_facts(self, session, email_config, sent, monkeypatch):
        monkeypatch.setenv('APP_BASE_URL', BASE)
        # The author chose no status emails (without a saved choice they would get one)
        author = make_user(session, f'author@{DOMAIN}', notify_on_status_change=False)
        changer = make_user(session, f'changer@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_status_change=True)
        decision = make_decision(session, author)
        decision_lifecycle.change_status(decision, 'accepted', actor=changer, channel='web',
                                         note='Agreed at the March board')
        session.commit()

        notifications.notify_subscribers_decision_updated(db, decision, email_config, 'Agreed at the March board', True)

        [message] = sent
        assert message['subject'] == 'XMP-007 now accepted: Raise list prices by 4%'
        facts = ['Changer changed XMP-007 from Proposed to Accepted', 'XMP-007', 'Raise list prices by 4%',
                 'Accepted', 'Changed by Changer', ' UTC', 'Agreed at the March board',
                 f'{BASE}/{DOMAIN}/decision/{decision.id}', 'Context', 'Supplier costs rose.',
                 'Decision', 'Raise prices from March.', 'Consequences', 'Some customers may churn.',
                 "you chose to hear when a decision's status changes"]
        for fact in facts:
            assert fact in message['text'], fact
            assert fact.replace("'", '&#x27;') in message['html'], fact

    def test_status_chip_shows_the_word_with_its_colour(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_create=True)
        for number, status in enumerate(('proposed', 'accepted', 'archived', 'superseded'), start=1):
            decision = make_decision(session, author, number=number, status=status)
            notifications.notify_subscribers_new_decision(db, decision, email_config)
        for message, status in zip(sent, ('proposed', 'accepted', 'archived', 'superseded')):
            background, colour = notifications.STATUS_CHIP_COLOURS[status]
            assert (f'class="dr-chip-{status}"' in message['html']
                    and f'color: {colour};' in message['html']
                    and f'>{status.capitalize()}</span>' in message['html'])

    def test_a_status_change_without_a_known_person_says_what_it_is_now(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_status_change=True)
        decision = make_decision(session, author, status='superseded')
        decision.updated_by_id = None
        session.commit()

        notifications.notify_subscribers_decision_updated(db, decision, email_config, None, True)

        assert sent[0]['text'].startswith('XMP-007 is now Superseded\n')

    def test_decision_without_a_number_reads_naturally(self, session, email_config, sent):
        author = make_user(session, f'author@{DOMAIN}')
        make_user(session, f'reader@{DOMAIN}', notify_on_update=True, notify_on_create=True)
        decision = make_decision(session, author, number=None)

        notifications.notify_subscribers_new_decision(db, decision, email_config)
        notifications.notify_subscribers_decision_updated(db, decision, email_config)

        assert sent[0]['subject'] == 'New decision: Raise list prices by 4%'
        assert sent[1]['subject'] == 'Decision edited: Raise list prices by 4%'
        assert sent[1]['text'].startswith('Author edited this decision\n')
