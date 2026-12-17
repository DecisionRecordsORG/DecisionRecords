"""
Who gets the emails about decisions, and when the "edited" email is sent.

1. A member who never saved Notification preferences has no Subscription row
   and gets the defaults (Subscription.DEFAULTS): new decisions and status
   changes, not edits. The profile page shows the same defaults
   (GET /api/user/subscription). A saved row, an unticked preference or the
   "Email notifications" switch still stop the emails; the actor gets none
   about their own change; members of another organisation never get any.
2. One event's emails are handed over as one batch, to the sending thread
   (tests/test_decision_email_batch.py tests how a batch is sent).
3. A web save sends "edited" only when the title or one of the three text
   sections changed; an owner-only change still emails the new owner.

Emails are recorded with tests/email_capture.py: single sends and decision
batches, at the moment the app hands them over. Nothing is sent.
"""
from unittest.mock import patch

import pytest

import decision_lifecycle
import notifications
from tests.email_capture import capture_emails
from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, Subscription, UserConsent, EmailConfig,
    ArchitectureDecision, Space, VisibilityPolicy,
)
from tests.app_test_utils import load_test_app

PASSWORD = 'a-long-test-password'
ACME = 'acme.test'
GLOBEX = 'globex.test'


@pytest.fixture
def api_app():
    app_module, test_app = load_test_app(secret_key='test-secret-key-decision-email-12345')
    with test_app.app_context():
        db.create_all()
        app_module.init_database()
        yield test_app
        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


@pytest.fixture
def sent(api_app):
    """System email settings, and every email handed to send_email."""
    db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                               smtp_username='mailer', smtp_password='secret',
                               from_email='noreply@example.test', enabled=True))
    db.session.commit()
    calls = []

    def record(email_config, to_email, subject, html_content, text_content=None):
        calls.append({'to': to_email, 'subject': subject, 'config': email_config.domain})
        return True

    with capture_emails(record):
        yield calls


def organisation(domain):
    tenant = Tenant.query.filter_by(domain=domain).first()
    if tenant is None:
        tenant = Tenant(domain=domain, name=domain.split('.')[0].title(), status='active',
                        maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(tenant)
        db.session.commit()
    return tenant


def member(email, role=GlobalRole.USER, **subscription):
    domain = email.split('@')[1]
    tenant = organisation(domain)
    user = User(email=email, sso_domain=domain, auth_type='local', email_verified=True)
    user.set_name(full_name=email.split('@')[0].title())
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    if subscription:
        db.session.add(Subscription(user_id=user.id, **subscription))
    db.session.commit()
    return user


def decision_by(author, title='Move invoices to the new ledger'):
    tenant = organisation(author.sso_domain)
    decision = decision_lifecycle.create_decision(
        domain=author.sso_domain, tenant_id=tenant.id, title=title, context='c', decision='d',
        consequences='x', actor=author, channel='web').decision
    db.session.commit()
    return decision


def change_status(decision, actor, status='accepted'):
    decision_lifecycle.change_status(decision, status, actor=actor, channel='web', note='Agreed')
    db.session.commit()
    notifications.notify_subscribers_decision_updated(db, decision, system(), 'Agreed', True)


def system():
    return EmailConfig.query.filter_by(domain='system').one()


def recipients(sent):
    return sorted(email['to'] for email in sent)


def sign_in(api_app, user):
    client = api_app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': PASSWORD})
    assert response.status_code == 200, response.data
    token = response.headers.get('X-CSRF-Token') or client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.environ_base['HTTP_X_CSRF_TOKEN'] = token
    return client


# ==================== 1. Defaults ====================

class TestDefaults:

    def test_the_defaults_are_new_decisions_and_status_changes(self):
        assert Subscription.DEFAULTS == {
            'notify_on_create': True, 'notify_on_update': False, 'notify_on_status_change': True}

    def test_profile_shows_the_defaults_before_anything_is_saved(self, api_app):
        user = member(f'pat@{ACME}')
        body = sign_in(api_app, user).get('/api/user/subscription').get_json()
        assert body == dict(Subscription.DEFAULTS, space_scope='all', space_ids=[], spaces_no_longer_exist=False)
        assert Subscription.query.count() == 0  # reading creates no row

    def test_profile_shows_a_saved_choice(self, api_app):
        user = member(f'pat@{ACME}', notify_on_create=False, notify_on_update=True, notify_on_status_change=False)
        body = sign_in(api_app, user).get('/api/user/subscription').get_json()
        assert (body['notify_on_create'], body['notify_on_update'], body['notify_on_status_change']) == (
            False, True, False)

    def test_a_member_without_a_row_is_emailed_about_a_new_decision(self, sent):
        author = member(f'author@{ACME}')
        member(f'pat@{ACME}')
        notifications.notify_subscribers_new_decision(db, decision_by(author), system())
        assert recipients(sent) == [f'pat@{ACME}']

    def test_a_member_without_a_row_is_emailed_about_a_status_change(self, sent):
        author = member(f'author@{ACME}')
        changer = member(f'changer@{ACME}')
        decision = decision_by(author)
        change_status(decision, changer)
        assert recipients(sent) == [f'author@{ACME}']
        assert ' now accepted: ' in sent[0]['subject']

    def test_a_member_without_a_row_is_not_emailed_about_an_edit(self, sent):
        author = member(f'author@{ACME}')
        editor = member(f'editor@{ACME}')
        decision = decision_by(author)
        decision.updated_by_id = editor.id
        notifications.notify_subscribers_decision_updated(db, decision, system(), None, False)
        assert sent == []

    def test_email_notifications_switched_off_stops_them(self, sent):
        author = member(f'author@{ACME}')
        quiet = member(f'quiet@{ACME}')
        db.session.add(UserConsent(user_id=quiet.id, consent_type=UserConsent.CONSENT_EMAIL_NOTIFICATIONS,
                                   granted=False))
        db.session.commit()
        decision = decision_by(author)
        notifications.notify_subscribers_new_decision(db, decision, system())
        change_status(decision, author)
        assert sent == []

    def test_an_unticked_preference_stops_that_email(self, sent):
        author = member(f'author@{ACME}')
        member(f'no-new@{ACME}', notify_on_create=False, notify_on_update=False, notify_on_status_change=True)
        member(f'no-status@{ACME}', notify_on_create=True, notify_on_update=False, notify_on_status_change=False)
        changer = member(f'changer@{ACME}', notify_on_create=False, notify_on_update=False,
                         notify_on_status_change=False)
        author_row = Subscription(user_id=author.id, notify_on_create=False, notify_on_update=False,
                                  notify_on_status_change=False)
        db.session.add(author_row)
        db.session.commit()

        decision = decision_by(author)
        notifications.notify_subscribers_new_decision(db, decision, system())
        assert recipients(sent) == [f'no-status@{ACME}']

        sent.clear()
        change_status(decision, changer)
        assert recipients(sent) == [f'no-new@{ACME}']

    def test_a_saved_row_that_asks_for_edits_gets_them(self, sent):
        author = member(f'author@{ACME}', notify_on_create=False, notify_on_update=False,
                        notify_on_status_change=False)
        editor = member(f'editor@{ACME}')
        member(f'edits@{ACME}', notify_on_create=False, notify_on_update=True, notify_on_status_change=False)
        decision = decision_by(author)
        decision.updated_by_id = editor.id
        notifications.notify_subscribers_decision_updated(db, decision, system(), None, False)
        assert recipients(sent) == [f'edits@{ACME}']

    def test_the_actor_is_not_emailed_about_their_own_change(self, sent):
        author = member(f'author@{ACME}', notify_on_create=True, notify_on_update=True,
                        notify_on_status_change=True)
        decision = decision_by(author)
        notifications.notify_subscribers_new_decision(db, decision, system())
        change_status(decision, author)
        assert sent == []

    def test_members_of_another_organisation_never_get_them(self, sent):
        author = member(f'author@{ACME}')
        member(f'pat@{GLOBEX}')
        member(f'subscribed@{GLOBEX}', notify_on_create=True, notify_on_update=True, notify_on_status_change=True)
        decision = decision_by(author)
        notifications.notify_subscribers_new_decision(db, decision, system())
        change_status(decision, author)
        assert sent == []

    def test_anonymised_and_deleted_accounts_get_nothing(self, sent):
        from datetime import datetime, timezone
        author = member(f'author@{ACME}')
        gone = member(f'gone@{ACME}')
        gone.is_anonymized = True
        deleted = member(f'deleted@{ACME}')
        deleted.deleted_at = datetime.now(timezone.utc)
        leaving = member(f'leaving@{ACME}')
        leaving.deletion_requested_at = datetime.now(timezone.utc)
        db.session.commit()
        notifications.notify_subscribers_new_decision(db, decision_by(author), system())
        assert sent == []

    def test_teams_placeholder_accounts_get_nothing(self, sent):
        from models import PLACEHOLDER_EMAIL_SUFFIX
        author = member(f'author@{ACME}')
        placeholder = member(f'pat@{ACME}')
        placeholder.email = f'teams_ab12cd34{PLACEHOLDER_EMAIL_SUFFIX}'
        upper = member(f'kim@{ACME}')
        upper.email = f'teams_ef56ab78{PLACEHOLDER_EMAIL_SUFFIX.upper()}'
        member(f'real@{ACME}', notify_on_create=True)
        db.session.commit()
        notifications.notify_subscribers_new_decision(db, decision_by(author), system())
        assert recipients(sent) == [f'real@{ACME}']

    def test_an_unverified_address_is_still_a_recipient(self, sent):
        author = member(f'author@{ACME}')
        unverified = member(f'pat@{ACME}')
        unverified.email_verified = False
        db.session.commit()
        notifications.notify_subscribers_new_decision(db, decision_by(author), system())
        assert recipients(sent) == [f'pat@{ACME}']

    def test_an_organisation_s_own_settings_still_send_its_decision_emails(self, sent):
        author = member(f'author@{ACME}')
        member(f'pat@{ACME}')
        db.session.add(EmailConfig(domain=ACME, smtp_server='smtp.acme.test', smtp_port=587,
                                   smtp_username='mailer', smtp_password='secret',
                                   from_email=f'noreply@{ACME}', enabled=True))
        db.session.commit()
        notifications.notify_decision_event(db, decision_by(author), 'created')
        assert [(email['to'], email['config']) for email in sent] == [(f'pat@{ACME}', ACME)]


# ==================== 2. After the response ====================

class TestOneBatchPerEvent:

    def test_a_large_organisation_is_one_batch_handed_over_once(self, api_app):
        db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                                   smtp_username='mailer', smtp_password='secret',
                                   from_email='noreply@example.test', enabled=True))
        db.session.commit()
        author = member(f'author@{ACME}')
        for number in range(40):
            member(f'member{number}@{ACME}')
        client = sign_in(api_app, author)

        with patch.object(notifications, 'deliver_decision_emails') as deliver, \
                patch.object(notifications, 'send_email') as single:
            response = client.post('/api/decisions', json={
                'title': 'Close the Leeds office', 'context': 'c', 'decision': 'd', 'consequences': 'x'})

        assert response.status_code == 201, response.get_json()
        deliver.assert_called_once()
        config, messages = deliver.call_args.args
        assert config.domain == 'system'
        assert len(messages) == 40
        single.assert_not_called()  # no connection per member

    def test_every_channel_reaches_members_who_never_saved(self, sent):
        """Teams, Slack, MCP and the AI REST API all call notify_decision_event."""
        author = member(f'author@{ACME}')
        member(f'pat@{ACME}')
        decision = decision_by(author)
        for channel in ('teams', 'slack', 'mcp', 'api'):
            notifications.notify_decision_event(db, decision, 'created', channel=channel)
        assert recipients(sent) == [f'pat@{ACME}'] * 4


# ==================== 3. "Edited" only for the words ====================

class TestEditedOnlyWhenTheTextChanged:

    @pytest.fixture
    def setup(self, api_app, sent):
        author = member(f'author@{ACME}', notify_on_create=False, notify_on_update=False,
                        notify_on_status_change=False)
        editor = member(f'editor@{ACME}', GlobalRole.ADMIN, notify_on_create=False, notify_on_update=False,
                        notify_on_status_change=False)
        member(f'reader@{ACME}', notify_on_create=False, notify_on_update=True, notify_on_status_change=True)
        colleague = member(f'colleague@{ACME}', notify_on_create=False, notify_on_update=False,
                           notify_on_status_change=False)
        decision = decision_by(author)
        return {'client': sign_in(api_app, editor), 'decision': decision, 'colleague': colleague,
                'sent': sent}

    def put(self, setup, **body):
        response = setup['client'].put(f"/api/decisions/{setup['decision'].id}", json=body)
        response.close()
        assert response.status_code == 200, response.get_json()
        return response

    def edited(self, setup):
        return [email['to'] for email in setup['sent'] if ' edited: ' in email['subject']]

    @pytest.mark.parametrize('field', ['title', 'context', 'decision', 'consequences'])
    def test_a_text_change_sends_it(self, setup, field):
        self.put(setup, **{field: 'New words for this part'})
        assert self.edited(setup) == [f'reader@{ACME}']

    def test_an_owner_change_alone_does_not_but_the_owner_is_told(self, setup):
        self.put(setup, owner_id=setup['colleague'].id)
        assert self.edited(setup) == []
        assert [email['to'] for email in setup['sent']] == [f'colleague@{ACME}']

    def test_a_space_change_alone_does_not(self, setup):
        # Such a save does not change the spaces at all today (docs/TODO.md, Emails);
        # this keeps the email rule in place when that is fixed
        tenant = organisation(ACME)
        space = Space(tenant_id=tenant.id, name='Finance', is_default=False,
                      visibility_policy=VisibilityPolicy.TENANT_VISIBLE)
        db.session.add(space)
        db.session.commit()
        self.put(setup, space_ids=[space.id])
        assert setup['sent'] == []

    def test_a_link_change_alone_does_not(self, setup):
        other = decision_by(User.query.filter_by(email=f'author@{ACME}').one(), title='Other decision')
        self.put(setup, relationships=[{'relationship_type': 'depends_on', 'target_decision_id': other.id}])
        assert setup['sent'] == []

    def test_saving_the_same_text_does_not(self, setup):
        decision = setup['decision']
        self.put(setup, title=decision.title, context=decision.context, decision=decision.decision,
                 consequences=decision.consequences)
        assert setup['sent'] == []
