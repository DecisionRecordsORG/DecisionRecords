"""
The "assigned to you" email, sent from one place for every channel.

decision_lifecycle queues every change of owner (a decision created with an
owner, `set_owner`); after the commit the caller hands the queue to
`notifications.notify_owner_changes`, which `notify_decision_event` also calls,
so Slack, the Teams bot, the Teams tab, the MCP server and the AI REST API send
it exactly as the web app does. The rules:

- the new owner is emailed once per decision per change, through
  deliver_decision_emails (one batch, after the commit);
- nobody is emailed about their own change: naming yourself as owner, by your
  account or by your own address in any case, sends nothing;
- a save that keeps the same owner sends nothing;
- a rolled-back change sends nothing.

The Enterprise channels themselves are driven in
tests/test_owner_email_channels.py. Nothing is sent: emails are recorded.
"""
import pytest

import decision_lifecycle
import notifications
from tests.email_capture import capture_emails
from tests.app_test_utils import load_test_app
from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, Subscription, EmailConfig, Space,
    UserConsent,
)

PASSWORD = 'a-long-test-password'
ACME = 'acme.test'
QUIET = dict(notify_on_create=False, notify_on_update=False, notify_on_status_change=False)


@pytest.fixture
def api_app():
    app_module, test_app = load_test_app(secret_key='test-secret-key-owner-email-123456')
    with test_app.app_context():
        db.create_all()
        app_module.init_database()
        yield test_app
        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


@pytest.fixture
def sent(api_app):
    db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                               smtp_username='mailer', smtp_password='secret',
                               from_email='noreply@example.test', enabled=True))
    db.session.commit()
    calls = Recorded()

    def record(email_config, to_email, subject, html_content, text_content=None):
        calls.append({'to': to_email, 'subject': subject, 'html': html_content, 'text': text_content})
        return True

    with capture_emails(record) as single:
        calls.single = single
        yield calls


class Recorded(list):
    """The recorded emails, and `single`: the stand-in for send_email (one email on its own)."""



def organisation():
    tenant = Tenant.query.filter_by(domain=ACME).first()
    if tenant is None:
        tenant = Tenant(domain=ACME, name='Acme', status='active', maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(tenant)
        db.session.flush()
        db.session.add(Space(tenant_id=tenant.id, name='General', is_default=True))
        db.session.commit()
    return tenant


def member(email, name):
    tenant = organisation()
    user = User(email=email, sso_domain=ACME, auth_type='local', email_verified=True)
    user.set_name(full_name=name)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=GlobalRole.USER))
    # Only the owner email is looked at here
    db.session.add(Subscription(user_id=user.id, **QUIET))
    db.session.commit()
    return user


@pytest.fixture
def people(sent):
    return {'priya': member(f'priya@{ACME}', 'Priya Raman'), 'tomas': member(f'tomas@{ACME}', 'Tomas Lind')}


def sign_in(api_app, user):
    client = api_app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': PASSWORD})
    assert response.status_code == 200, response.data
    token = response.headers.get('X-CSRF-Token') or client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.environ_base['HTTP_X_CSRF_TOKEN'] = token
    return client


def owner_emails(sent):
    return [email for email in sent if 'assigned to you' in email['subject'].lower()]


def create(client, **body):
    response = client.post('/api/decisions', json=dict({'title': 'Use the new ledger', 'context': 'c',
                                                        'decision': 'd', 'consequences': 'x'}, **body))
    assert response.status_code == 201, response.data
    return response.get_json()


# ==================== The web app ====================

class TestWebCreate:

    def test_naming_a_colleague_emails_them_once(self, api_app, sent, people):
        create(sign_in(api_app, people['priya']), owner_id=people['tomas'].id)

        [email] = owner_emails(sent)
        assert email['to'] == people['tomas'].email
        assert 'Priya Raman made you the owner' in email['text']
        sent.single.assert_not_called()  # handed over as a batch, after the commit

    def test_naming_yourself_sends_nothing(self, api_app, sent, people):
        create(sign_in(api_app, people['priya']), owner_id=people['priya'].id)
        assert owner_emails(sent) == []

    @pytest.mark.parametrize('address', [f'priya@{ACME}', f'Priya@{ACME.upper()}'])
    def test_naming_your_own_address_sends_nothing(self, api_app, sent, people, address):
        create(sign_in(api_app, people['priya']), owner_email=address)
        assert owner_emails(sent) == []

    def test_an_address_outside_the_organisation_is_emailed(self, api_app, sent, people):
        create(sign_in(api_app, people['priya']), owner_email='ana@partner.example')
        [email] = owner_emails(sent)
        assert email['to'] == 'ana@partner.example'
        assert 'someone at Acme named you as the owner' in email['text']

    def test_no_owner_sends_nothing(self, api_app, sent, people):
        create(sign_in(api_app, people['priya']))
        assert owner_emails(sent) == []


class TestWebEdit:

    def _decision(self, api_app, people, **owner):
        return create(sign_in(api_app, people['priya']), **owner)

    def test_changing_the_owner_emails_the_new_owner(self, api_app, sent, people):
        decision = self._decision(api_app, people)
        client = sign_in(api_app, people['priya'])
        response = client.put(f"/api/decisions/{decision['id']}", json={'owner_id': people['tomas'].id})
        assert response.status_code == 200, response.data

        [email] = owner_emails(sent)
        assert email['to'] == people['tomas'].email

    def test_saving_the_same_owner_again_sends_nothing(self, api_app, sent, people):
        decision = self._decision(api_app, people, owner_id=people['tomas'].id)
        sent.clear()
        client = sign_in(api_app, people['priya'])
        client.put(f"/api/decisions/{decision['id']}", json={'owner_id': str(people['tomas'].id),
                                                             'title': 'Use the new ledger now'})
        assert owner_emails(sent) == []

    def test_making_yourself_owner_by_account_sends_nothing(self, api_app, sent, people):
        decision = self._decision(api_app, people, owner_id=people['priya'].id)
        sent.clear()
        client = sign_in(api_app, people['tomas'])
        response = client.put(f"/api/decisions/{decision['id']}", json={'owner_id': people['tomas'].id})
        assert response.status_code == 200
        assert owner_emails(sent) == []

    @pytest.mark.parametrize('address', [f'tomas@{ACME}', f' TOMAS@{ACME} '])
    def test_making_yourself_owner_by_address_sends_nothing(self, api_app, sent, people, address):
        decision = self._decision(api_app, people)
        client = sign_in(api_app, people['tomas'])
        response = client.put(f"/api/decisions/{decision['id']}", json={'owner_email': address.strip()})
        assert response.status_code == 200, response.data
        assert owner_emails(sent) == []

    def test_a_new_address_owner_is_emailed_once_and_not_again_for_a_case_change(self, api_app, sent, people):
        decision = self._decision(api_app, people)
        client = sign_in(api_app, people['priya'])
        client.put(f"/api/decisions/{decision['id']}", json={'owner_email': 'ana@partner.example'})
        assert [email['to'] for email in owner_emails(sent)] == ['ana@partner.example']
        sent.clear()
        client.put(f"/api/decisions/{decision['id']}", json={'owner_email': 'Ana@Partner.example',
                                                             'title': 'Renamed'})
        assert owner_emails(sent) == []

    def test_an_owner_who_switched_emails_off_gets_none(self, api_app, sent, people):
        db.session.add(UserConsent(user_id=people['tomas'].id, granted=False,
                                   consent_type=UserConsent.CONSENT_EMAIL_NOTIFICATIONS))
        db.session.commit()
        decision = self._decision(api_app, people)
        sign_in(api_app, people['priya']).put(f"/api/decisions/{decision['id']}",
                                              json={'owner_id': people['tomas'].id})
        assert owner_emails(sent) == []


# ==================== The one place, for every channel ====================

class TestOnePlace:

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_a_decision_created_with_an_owner_emails_them_through_notify_decision_event(
            self, sent, people, channel):
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title=f'From {channel}', actor=people['priya'], channel=channel,
            owner_id=people['tomas'].id).decision
        db.session.commit()

        notifications.notify_decision_event(db, decision, 'created', channel=channel)

        [email] = owner_emails(sent)
        assert email['to'] == people['tomas'].email
        assert 'Priya Raman made you the owner' in email['text']

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_the_creator_as_owner_is_never_emailed(self, sent, people, channel):
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='Mine', actor=people['priya'], channel=channel,
            owner_id=people['priya'].id, owner_is_default=True).decision
        db.session.commit()
        notifications.notify_decision_event(db, decision, 'created', channel=channel)
        assert owner_emails(sent) == []

    def test_one_email_per_decision_however_often_the_owner_changed(self, sent, people):
        tenant = organisation()
        ana = member(f'ana@{ACME}', 'Ana Ferreira')
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web').decision
        decision_lifecycle.set_owner(decision, actor=people['priya'], owner_id=people['tomas'].id)
        decision_lifecycle.set_owner(decision, actor=people['priya'], owner_id=ana.id)
        db.session.commit()

        notifications.notify_owner_changes(db)

        assert [email['to'] for email in owner_emails(sent)] == [ana.email]

    def test_back_to_the_first_owner_in_one_transaction_sends_nothing(self, sent, people):
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web',
            owner_id=people['tomas'].id).decision
        db.session.commit()
        notifications.notify_owner_changes(db)
        sent.clear()

        decision_lifecycle.set_owner(decision, actor=people['priya'], owner_email='ana@partner.example')
        decision_lifecycle.set_owner(decision, actor=people['priya'], owner_id=people['tomas'].id)
        db.session.commit()
        notifications.notify_owner_changes(db)

        assert owner_emails(sent) == []

    def test_a_rolled_back_change_sends_nothing(self, sent, people):
        tenant = organisation()
        decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web',
            owner_id=people['tomas'].id)
        db.session.rollback()

        # The rollback itself empties the queue, before anything reads it
        assert decision_lifecycle.take_owner_changes() == []
        notifications.notify_owner_changes(db)
        assert owner_emails(sent) == []

    def test_a_rolled_back_change_of_a_saved_decision_is_forgotten(self, sent, people):
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web').decision
        db.session.commit()
        decision_lifecycle.set_owner(decision, actor=people['priya'], owner_id=people['tomas'].id)
        db.session.rollback()

        assert decision_lifecycle.take_owner_changes() == []

    @pytest.mark.parametrize('channel', ['slack', 'teams', 'mcp', 'api'])
    def test_outside_the_web_app_an_address_only_owner_is_not_emailed(self, sent, people, channel):
        """Slack's owner picker records a person of another company (a Slack Connect channel)
        by their address: they are not told about the decision."""
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel=channel,
            owner_email='ana@partner.example').decision
        db.session.commit()

        notifications.notify_decision_event(db, decision, 'created', channel=channel)

        assert decision.owner_email == 'ana@partner.example'  # recorded all the same
        assert owner_emails(sent) == []

    @pytest.mark.parametrize('channel', ['slack', 'teams'])
    def test_outside_the_web_app_an_account_without_a_membership_is_not_emailed(self, sent, people, channel):
        tenant = organisation()
        stranger = User(email=f'stranger@{ACME}', sso_domain=ACME, auth_type='local')
        stranger.set_name(full_name='Sam Stranger')
        db.session.add(stranger)
        db.session.commit()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel=channel,
            owner_id=stranger.id).decision
        db.session.commit()

        notifications.notify_decision_event(db, decision, 'created', channel=channel)

        assert owner_emails(sent) == []

    def test_in_the_web_app_a_typed_address_is_emailed(self, sent, people):
        tenant = organisation()
        decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web',
            owner_email='ana@partner.example')
        db.session.commit()

        notifications.notify_owner_changes(db)

        assert [email['to'] for email in owner_emails(sent)] == ['ana@partner.example']

    def test_setting_the_same_owner_queues_nothing(self, sent, people):
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web',
            owner_id=people['tomas'].id).decision
        db.session.commit()
        decision_lifecycle.take_owner_changes()

        assert decision_lifecycle.set_owner(decision, actor=people['priya'], owner_id=people['tomas'].id) is False
        assert decision_lifecycle.take_owner_changes() == []

    def test_a_deleted_decision_sends_nothing(self, sent, people):
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web',
            owner_id=people['tomas'].id).decision
        decision_lifecycle.delete_decision(decision, actor=people['priya'], channel='web')
        db.session.commit()

        notifications.notify_owner_changes(db)

        assert owner_emails(sent) == []

    def test_without_email_settings_nothing_is_sent(self, sent, people):
        EmailConfig.query.delete()
        db.session.commit()
        tenant = organisation()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='slack',
            owner_id=people['tomas'].id).decision
        db.session.commit()

        notifications.notify_decision_event(db, decision, 'created', channel='slack')

        assert sent == []

    def test_a_failure_does_not_raise(self, sent, people, monkeypatch):
        tenant = organisation()
        decision_lifecycle.create_decision(
            domain=ACME, tenant_id=tenant.id, title='T', actor=people['priya'], channel='web',
            owner_id=people['tomas'].id)
        db.session.commit()

        def broken(*args, **kwargs):
            raise RuntimeError('mail settings unreadable')
        monkeypatch.setattr(notifications, 'decision_email_config', broken)

        notifications.notify_owner_changes(db)  # does not raise

        assert owner_emails(sent) == []
