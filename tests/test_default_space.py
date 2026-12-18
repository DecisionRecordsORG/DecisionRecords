"""
A decision a channel creates without naming a space goes into the
organisation's default space, decided in one place:
`decision_lifecycle.create_decision` (`in_default_space`, on unless the caller
links the spaces the person chose itself).

- The web app: a request without `space_ids` gets the default space; a list,
  even an empty one (the form lets a person clear the spaces), is kept as sent.
- Slack and the AI REST API have no way to choose a space, so their decisions
  are in the default space; people who chose that space for their emails now
  hear about them. The MCP server must name a space since 2026-12-18
  (tests/test_mcp_spaces.py). The Enterprise channels, the Teams tab and
  the Teams bot are driven in tests/test_owner_email_channels.py.
- An organisation without a default space gets a decision in no space, without
  an error. Existing decisions are not moved.
"""
import pytest

import decision_lifecycle
import notifications
from tests.email_capture import capture_emails
from tests.app_test_utils import load_test_app
from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, Subscription, SubscriptionSpace,
    EmailConfig, Space, DecisionSpace,
)

PASSWORD = 'a-long-test-password'
ACME = 'acme.test'


@pytest.fixture
def api_app():
    app_module, test_app = load_test_app(secret_key='test-secret-key-default-space-12345')
    with test_app.app_context():
        db.create_all()
        app_module.init_database()
        yield test_app
        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


@pytest.fixture
def acme(api_app):
    tenant = Tenant(domain=ACME, name='Acme', status='active', maturity_state=MaturityState.BOOTSTRAP)
    db.session.add(tenant)
    db.session.flush()
    general = Space(tenant_id=tenant.id, name='General', is_default=True)
    finance = Space(tenant_id=tenant.id, name='Finance', is_default=False)
    db.session.add_all([general, finance])
    db.session.commit()
    return {'tenant': tenant, 'general': general, 'finance': finance,
            'author': member(tenant, f'author@{ACME}')}


def member(tenant, email, spaces=None):
    user = User(email=email, sso_domain=tenant.domain, auth_type='local', email_verified=True)
    user.set_name(full_name=email.split('@')[0].title())
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=GlobalRole.USER))
    if spaces is not None:
        db.session.add(Subscription(user_id=user.id, space_scope=Subscription.SPACE_SCOPE_SELECTED))
        for chosen in spaces:
            db.session.add(SubscriptionSpace(user_id=user.id, space_id=chosen.id))
    db.session.commit()
    return user


def space_ids(decision_id):
    return sorted(link.space_id for link in DecisionSpace.query.filter_by(decision_id=decision_id))


def sign_in(api_app, user):
    client = api_app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': PASSWORD})
    assert response.status_code == 200, response.data
    token = response.headers.get('X-CSRF-Token') or client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.environ_base['HTTP_X_CSRF_TOKEN'] = token
    return client


class TestLifecycle:

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_a_create_without_spaces_goes_into_the_default_space(self, acme, channel):
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=acme['tenant'].id, title=f'From {channel}', actor=acme['author'],
            channel=channel).decision
        db.session.commit()
        assert space_ids(decision.id) == [acme['general'].id]
        link = DecisionSpace.query.filter_by(decision_id=decision.id).one()
        assert link.added_by_id == acme['author'].id

    def test_a_caller_that_links_its_own_spaces_gets_none_added(self, acme):
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=acme['tenant'].id, title='T', actor=acme['author'], channel='web',
            in_default_space=False).decision
        db.session.commit()
        assert space_ids(decision.id) == []

    def test_a_decision_without_a_tenant_id_uses_the_organisation_of_its_domain(self, acme):
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=None, title='T', actor=acme['author'], channel='slack').decision
        db.session.commit()
        assert space_ids(decision.id) == [acme['general'].id]

    def test_an_organisation_without_a_default_space_gets_none_and_no_error(self, acme):
        acme['general'].is_default = False
        db.session.commit()
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=acme['tenant'].id, title='T', actor=acme['author'], channel='mcp').decision
        db.session.commit()
        assert space_ids(decision.id) == []

    def test_an_idempotent_repeat_adds_no_second_link(self, acme):
        kwargs = dict(domain=ACME, tenant_id=acme['tenant'].id, title='T', actor=acme['author'], channel='mcp',
                      idempotency_key='key-1')
        first = decision_lifecycle.create_decision(**kwargs)
        db.session.commit()
        again = decision_lifecycle.create_decision(**kwargs)
        db.session.commit()
        assert again.created is False and again.decision.id == first.decision.id
        assert space_ids(first.decision.id) == [acme['general'].id]

    def test_a_refused_create_links_nothing(self, acme):
        decision_lifecycle.create_decision(domain=ACME, tenant_id=acme['tenant'].id, title='Same',
                                           actor=acme['author'], channel='slack')
        db.session.commit()
        with pytest.raises(decision_lifecycle.LifecycleError):
            decision_lifecycle.create_decision(domain=ACME, tenant_id=acme['tenant'].id, title='same',
                                               actor=acme['author'], channel='slack')
        db.session.rollback()
        assert DecisionSpace.query.count() == 1

    def test_existing_decisions_in_no_space_are_not_moved(self, acme):
        old = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=acme['tenant'].id, title='Old', actor=acme['author'], channel='slack',
            in_default_space=False).decision
        db.session.commit()
        decision_lifecycle.create_decision(domain=ACME, tenant_id=acme['tenant'].id, title='New',
                                           actor=acme['author'], channel='slack')
        db.session.commit()
        assert space_ids(old.id) == []


class TestWeb:

    def _create(self, api_app, acme, **body):
        client = sign_in(api_app, acme['author'])
        response = client.post('/api/decisions', json=dict({'title': 'From the web'}, **body))
        assert response.status_code == 201, response.data
        return response.get_json()

    def test_without_space_ids_the_default_space(self, api_app, acme):
        created = self._create(api_app, acme)
        assert space_ids(created['id']) == [acme['general'].id]
        assert [space['id'] for space in created['spaces']] == [acme['general'].id]

    def test_an_empty_list_is_no_space(self, api_app, acme):
        created = self._create(api_app, acme, space_ids=[])
        assert space_ids(created['id']) == []

    def test_the_chosen_spaces_only(self, api_app, acme):
        created = self._create(api_app, acme, space_ids=[acme['finance'].id])
        assert space_ids(created['id']) == [acme['finance'].id]

    def test_a_space_of_another_organisation_is_refused_and_nothing_is_created(self, api_app, acme):
        other = Tenant(domain='globex.test', name='Globex', status='active')
        db.session.add(other)
        db.session.flush()
        theirs = Space(tenant_id=other.id, name='Theirs', is_default=True)
        db.session.add(theirs)
        db.session.commit()
        client = sign_in(api_app, acme['author'])
        response = client.post('/api/decisions', json={'title': 'Sneaky', 'space_ids': [theirs.id]})
        assert response.status_code == 400
        assert DecisionSpace.query.count() == 0


class TestRecipients:

    @pytest.fixture
    def sent(self, acme):
        db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                                   smtp_username='mailer', smtp_password='secret',
                                   from_email='noreply@example.test', enabled=True))
        db.session.commit()
        calls = []

        def record(email_config, to_email, subject, html_content, text_content=None):
            calls.append(to_email)
            return True

        with capture_emails(record):
            yield calls

    @pytest.mark.parametrize('channel', ['slack', 'mcp', 'api'])
    def test_someone_who_chose_the_default_space_hears_about_a_decision_from_a_channel_without_spaces(
            self, acme, sent, channel):
        general_only = member(acme['tenant'], f'general@{ACME}', spaces=[acme['general']])
        member(acme['tenant'], f'finance@{ACME}', spaces=[acme['finance']])
        decision = decision_lifecycle.create_decision(
            domain=ACME, tenant_id=acme['tenant'].id, title=f'From {channel}', actor=acme['author'],
            channel=channel).decision
        db.session.commit()

        notifications.notify_decision_event(db, decision, 'created', channel=channel)

        assert sent == [general_only.email]
