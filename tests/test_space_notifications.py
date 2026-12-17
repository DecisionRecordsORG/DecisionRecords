"""
Decision emails by space: each person chooses "All spaces" (the default) or
"Only the spaces I choose" (Subscription.space_scope, SubscriptionSpace).

1. Recipients. With chosen spaces, a decision email goes to the person only
   when the decision is in at least one of them, read at the time of the
   event. A decision in no space reaches only "All spaces" people. A decision
   in several chosen spaces is one email. The event switches still apply
   (event wanted AND space matches). A person without a Subscription row has
   "All spaces". Someone whose chosen spaces were all deleted gets none.
2. The API (GET and PUT /api/user/subscription): the space fields are added to
   the existing shape; unknown, foreign or malformed space ids are refused
   with 400; a save of the three switches leaves the space choice alone.
3. Deleting a space removes it from every choice, and the profile is told
   when nothing chosen is left (spaces_no_longer_exist).

Emails are recorded with tests/email_capture.py; nothing is sent.
"""
from unittest.mock import patch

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
GLOBEX = 'globex.test'


@pytest.fixture
def api_app():
    app_module, test_app = load_test_app(secret_key='test-secret-key-space-notifications-123')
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
    calls = []

    def record(email_config, to_email, subject, html_content, text_content=None):
        calls.append({'to': to_email, 'subject': subject})
        return True

    with capture_emails(record):
        yield calls


def organisation(domain):
    tenant = Tenant.query.filter_by(domain=domain).first()
    if tenant is None:
        tenant = Tenant(domain=domain, name=domain.split('.')[0].title(), status='active',
                        maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(tenant)
        db.session.flush()
        db.session.add(Space(tenant_id=tenant.id, name='General', is_default=True))
        db.session.commit()
    return tenant


def space(domain, name):
    tenant = organisation(domain)
    found = Space.query.filter_by(tenant_id=tenant.id, name=name).first()
    if found is None:
        found = Space(tenant_id=tenant.id, name=name, is_default=False)
        db.session.add(found)
        db.session.commit()
    return found


def member(email, role=GlobalRole.USER, spaces=None, **subscription):
    """A member. spaces: None for no row's space choice ('all'), or the spaces they chose."""
    domain = email.split('@')[1]
    tenant = organisation(domain)
    user = User(email=email, sso_domain=domain, auth_type='local', email_verified=True)
    user.set_name(full_name=email.split('@')[0].title())
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    if subscription or spaces is not None:
        row = Subscription(user_id=user.id, **subscription)
        if spaces is not None:
            row.space_scope = Subscription.SPACE_SCOPE_SELECTED
            for chosen in spaces:
                db.session.add(SubscriptionSpace(user_id=user.id, space_id=chosen.id))
        db.session.add(row)
    db.session.commit()
    return user


def decision_by(author, in_spaces=(), title='Move invoices to the new ledger'):
    tenant = organisation(author.sso_domain)
    decision = decision_lifecycle.create_decision(
        domain=author.sso_domain, tenant_id=tenant.id, title=title, context='c', decision='d',
        consequences='x', actor=author, channel='web',
        in_default_space=False).decision  # exactly the spaces named here
    for linked in in_spaces:
        db.session.add(DecisionSpace(decision_id=decision.id, space_id=linked.id))
    db.session.commit()
    return decision


def system():
    return EmailConfig.query.filter_by(domain='system').one()


def announce_new(decision):
    notifications.notify_subscribers_new_decision(db, decision, system())


def change_status(decision, actor, status='accepted'):
    decision_lifecycle.change_status(decision, status, actor=actor, channel='web', note='Agreed')
    db.session.commit()
    notifications.notify_subscribers_decision_updated(db, decision, system(), 'Agreed', True)


def announce_edit(decision, editor):
    decision.updated_by_id = editor.id
    db.session.commit()
    notifications.notify_subscribers_decision_updated(db, decision, system(), None, False)


def recipients(sent):
    return sorted(email['to'] for email in sent)


def sign_in(api_app, user):
    client = api_app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': PASSWORD})
    assert response.status_code == 200, response.data
    token = response.headers.get('X-CSRF-Token') or client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.environ_base['HTTP_X_CSRF_TOKEN'] = token
    return client


QUIET = dict(notify_on_create=False, notify_on_update=False, notify_on_status_change=False)


# ==================== 1. Recipients ====================

class TestRecipients:

    def test_all_spaces_is_the_default_and_hears_about_every_decision(self, sent):
        finance = space(ACME, 'Finance')
        author = member(f'author@{ACME}', **QUIET)
        member(f'no-row@{ACME}')
        member(f'all@{ACME}', notify_on_create=True, space_scope='all')
        member(f'legacy@{ACME}', notify_on_create=True)  # a row saved before 2.13.0: space_scope NULL
        Subscription.query.filter(Subscription.user.has(email=f'legacy@{ACME}')).update(
            {'space_scope': None}, synchronize_session=False)
        db.session.commit()

        announce_new(decision_by(author, [finance]))
        announce_new(decision_by(author, [], title='In no space'))

        assert recipients(sent) == sorted([f'all@{ACME}', f'legacy@{ACME}', f'no-row@{ACME}'] * 2)

    def test_chosen_spaces_hear_only_about_decisions_in_them(self, sent):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        author = member(f'author@{ACME}', **QUIET)
        member(f'finance@{ACME}', spaces=[finance])
        member(f'people@{ACME}', spaces=[people])

        announce_new(decision_by(author, [finance]))

        assert recipients(sent) == [f'finance@{ACME}']

    def test_an_existing_decision_in_a_chosen_space_does_not_open_the_door_to_others(self, sent):
        """The match is about this decision's spaces, not about any decision in a chosen space."""
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        author = member(f'author@{ACME}', **QUIET)
        member(f'finance@{ACME}', spaces=[finance])
        decision_by(author, [finance], title='Already in Finance')

        announce_new(decision_by(author, [people], title='In People'))
        announce_new(decision_by(author, [], title='In no space'))

        assert sent == []

    def test_a_decision_in_no_space_goes_only_to_all_spaces_people(self, sent):
        finance = space(ACME, 'Finance')
        author = member(f'author@{ACME}', **QUIET)
        member(f'finance@{ACME}', spaces=[finance])
        member(f'everyone@{ACME}')

        announce_new(decision_by(author, []))

        assert recipients(sent) == [f'everyone@{ACME}']

    def test_a_decision_in_several_chosen_spaces_is_one_email(self, sent):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        general = Space.query.filter_by(tenant_id=organisation(ACME).id, is_default=True).one()
        author = member(f'author@{ACME}', **QUIET)
        member(f'both@{ACME}', spaces=[finance, people, general])

        decision = decision_by(author, [finance, people, general])
        announce_new(decision)
        change_status(decision, author)

        assert recipients(sent) == [f'both@{ACME}', f'both@{ACME}']  # one per event, not one per space
        assert [' recorded: ' in sent[0]['subject'], ' now accepted: ' in sent[1]['subject']] == [True, True]

    def test_the_default_space_can_be_chosen_like_any_other(self, sent):
        finance = space(ACME, 'Finance')
        general = Space.query.filter_by(tenant_id=organisation(ACME).id, is_default=True).one()
        author = member(f'author@{ACME}', **QUIET)
        member(f'general@{ACME}', spaces=[general])

        announce_new(decision_by(author, [finance]))
        assert sent == []
        announce_new(decision_by(author, [general], title='In General'))
        assert recipients(sent) == [f'general@{ACME}']

    @pytest.mark.parametrize('event', ['created', 'edited', 'status_changed'])
    def test_each_event_switch_combines_with_the_space_choice(self, sent, event):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        author = member(f'author@{ACME}', **QUIET)
        editor = member(f'editor@{ACME}', **QUIET)
        switch = {'created': 'notify_on_create', 'edited': 'notify_on_update',
                  'status_changed': 'notify_on_status_change'}[event]
        wants = dict(QUIET, **{switch: True})
        member(f'wants-in-space@{ACME}', spaces=[finance], **wants)
        member(f'wants-other-space@{ACME}', spaces=[people], **wants)
        member(f'unticked-in-space@{ACME}', spaces=[finance], **QUIET)
        member(f'wants-all@{ACME}', space_scope='all', **wants)

        decision = decision_by(author, [finance])
        if event == 'created':
            announce_new(decision)
        elif event == 'edited':
            announce_edit(decision, editor)
        else:
            change_status(decision, editor)

        assert recipients(sent) == [f'wants-all@{ACME}', f'wants-in-space@{ACME}']

    def test_edits_only_people_with_chosen_spaces_get_status_changes_in_them(self, sent):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        author = member(f'author@{ACME}', **QUIET)
        member(f'edits-finance@{ACME}', spaces=[finance], **dict(QUIET, notify_on_update=True))
        member(f'edits-people@{ACME}', spaces=[people], **dict(QUIET, notify_on_update=True))

        change_status(decision_by(author, [finance]), author)

        assert recipients(sent) == [f'edits-finance@{ACME}']

    def test_a_person_without_a_row_has_all_spaces(self, sent):
        finance = space(ACME, 'Finance')
        author = member(f'author@{ACME}', **QUIET)
        member(f'pat@{ACME}')
        assert Subscription.query.filter(Subscription.user.has(email=f'pat@{ACME}')).count() == 0

        announce_new(decision_by(author, [finance]))

        assert recipients(sent) == [f'pat@{ACME}']

    def test_later_events_use_the_spaces_the_decision_is_in_at_that_time(self, sent):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        author = member(f'author@{ACME}', **QUIET)
        member(f'finance@{ACME}', spaces=[finance])
        member(f'people@{ACME}', spaces=[people])

        decision = decision_by(author, [finance])
        DecisionSpace.query.filter_by(decision_id=decision.id).delete()
        db.session.add(DecisionSpace(decision_id=decision.id, space_id=people.id))
        db.session.commit()
        change_status(decision, author)

        assert recipients(sent) == [f'people@{ACME}']

    def test_a_spaces_only_save_into_a_chosen_space_sends_nothing_for_the_move(self, api_app, sent):
        """A decision save that changes only its spaces is saved (a history entry), and nobody is
        emailed about the move, not even someone who chose the space it moved into. Their next
        email about it comes with the next event."""
        from models import DecisionHistory
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        admin = member(f'admin@{ACME}', role=GlobalRole.ADMIN, **QUIET)
        everything = dict(notify_on_create=True, notify_on_update=True, notify_on_status_change=True)
        member(f'people@{ACME}', spaces=[people], **everything)
        member(f'finance@{ACME}', spaces=[finance], **everything)
        member(f'everyone@{ACME}', **everything)
        decision = decision_by(admin, [finance])
        history_before = DecisionHistory.query.filter_by(decision_id=decision.id).count()

        response = sign_in(api_app, admin).put(f'/api/decisions/{decision.id}', json={'space_ids': [people.id]})

        assert response.status_code == 200, response.data
        db.session.rollback()
        assert [link.space_id for link in DecisionSpace.query.filter_by(decision_id=decision.id)] == [people.id]
        assert DecisionHistory.query.filter_by(decision_id=decision.id).count() == history_before + 1
        assert sent == []

        change_status(db.session.get(type(decision), decision.id), admin)
        assert recipients(sent) == [f'everyone@{ACME}', f'people@{ACME}']

    def test_moving_a_decision_between_spaces_sends_nothing(self, api_app, sent):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        admin = member(f'admin@{ACME}', role=GlobalRole.ADMIN, **QUIET)
        member(f'finance@{ACME}', spaces=[finance], **dict(QUIET, notify_on_create=True, notify_on_update=True,
                                                          notify_on_status_change=True))
        member(f'people@{ACME}', spaces=[people], **dict(QUIET, notify_on_create=True, notify_on_update=True,
                                                        notify_on_status_change=True))
        decision = decision_by(admin, [finance])
        client = sign_in(api_app, admin)

        # The spaces route, and a decision save that moves it along with a change of owner
        response = client.put(f'/api/decisions/{decision.id}/spaces', json={'space_ids': [people.id]})
        assert response.status_code == 200, response.data
        response = client.put(f'/api/decisions/{decision.id}', json={
            'space_ids': [finance.id], 'owner_email': f'admin@{ACME}'})
        assert response.status_code == 200, response.data

        db.session.rollback()
        assert [link.space_id for link in DecisionSpace.query.filter_by(decision_id=decision.id)] == [finance.id]
        # The owner email has its own rule; no subscriber is emailed about the move
        assert [email for email in sent if ' assigned to you: ' not in email['subject']] == []

    def test_someone_whose_chosen_spaces_were_all_deleted_gets_nothing(self, api_app, sent):
        finance = space(ACME, 'Finance')
        admin = member(f'admin@{ACME}', role=GlobalRole.ADMIN, **QUIET)
        member(f'finance@{ACME}', spaces=[finance])
        member(f'everyone@{ACME}')
        finance_id = finance.id

        response = sign_in(api_app, admin).delete(f'/api/spaces/{finance_id}')
        assert response.status_code == 200, response.data
        assert SubscriptionSpace.query.filter_by(space_id=finance_id).count() == 0

        announce_new(decision_by(admin, []))
        general = Space.query.filter_by(tenant_id=organisation(ACME).id, is_default=True).one()
        announce_new(decision_by(admin, [general], title='In General'))

        assert recipients(sent) == [f'everyone@{ACME}', f'everyone@{ACME}']

    def test_the_space_choice_does_not_reach_across_organisations(self, sent):
        acme_finance = space(ACME, 'Finance')
        author = member(f'author@{ACME}', **QUIET)
        member(f'chooser@{GLOBEX}', spaces=[space(GLOBEX, 'Finance')])

        announce_new(decision_by(author, [acme_finance]))

        assert sent == []

    def test_one_query_for_many_recipients(self, sent):
        """The space check is part of the recipients query, not a query per person."""
        from sqlalchemy import event
        finance = space(ACME, 'Finance')
        author = member(f'author@{ACME}', **QUIET)
        for number in range(12):
            member(f'person{number}@{ACME}', spaces=[finance] if number % 2 else None)
        decision = decision_by(author, [finance])

        statements = []

        def count(conn, cursor, statement, *args):
            if 'subscription_spaces' in statement:
                statements.append(statement)

        event.listen(db.engine, 'before_cursor_execute', count)
        try:
            announce_new(decision)
        finally:
            event.remove(db.engine, 'before_cursor_execute', count)

        assert len(sent) == 12
        assert len(statements) == 1


# ==================== 2. The API ====================

class TestApi:

    def test_a_person_without_a_row_reads_all_spaces(self, api_app):
        user = member(f'pat@{ACME}')
        body = sign_in(api_app, user).get('/api/user/subscription').get_json()
        assert (body['space_scope'], body['space_ids'], body['spaces_no_longer_exist']) == ('all', [], False)

    def test_choosing_spaces_is_saved_and_read_back(self, api_app):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        user = member(f'pat@{ACME}')
        client = sign_in(api_app, user)

        response = client.put('/api/user/subscription', json={
            'space_scope': 'selected', 'space_ids': [people.id, finance.id, finance.id]})

        assert response.status_code == 200, response.data
        body = response.get_json()
        assert body['space_scope'] == 'selected'
        assert body['space_ids'] == [finance.id, people.id]  # by name, each once
        assert body['spaces_no_longer_exist'] is False
        # the existing fields are still there, with the defaults for a new row
        assert (body['notify_on_create'], body['notify_on_update'], body['notify_on_status_change']) == (
            True, False, True)
        assert client.get('/api/user/subscription').get_json()['space_ids'] == [finance.id, people.id]

    def test_choosing_all_spaces_again_forgets_the_chosen_ones(self, api_app):
        finance = space(ACME, 'Finance')
        user = member(f'pat@{ACME}', spaces=[finance])
        client = sign_in(api_app, user)

        body = client.put('/api/user/subscription', json={'space_scope': 'all', 'space_ids': [finance.id]}).get_json()

        assert (body['space_scope'], body['space_ids']) == ('all', [])
        assert SubscriptionSpace.query.filter_by(user_id=user.id).count() == 0

    def test_saving_a_switch_leaves_the_space_choice_alone(self, api_app):
        finance = space(ACME, 'Finance')
        user = member(f'pat@{ACME}', spaces=[finance])
        client = sign_in(api_app, user)

        body = client.put('/api/user/subscription', json={
            'notify_on_create': False, 'notify_on_update': True, 'notify_on_status_change': True}).get_json()

        assert body['notify_on_create'] is False
        assert (body['space_scope'], body['space_ids']) == ('selected', [finance.id])

    @pytest.mark.parametrize('payload', [
        {'space_scope': 'some'},
        {'space_scope': None, 'space_ids': []},
        {'space_ids': [1]},
        {'space_scope': 'selected'},
        {'space_scope': 'selected', 'space_ids': []},
        {'space_scope': 'selected', 'space_ids': 'all'},
        {'space_scope': 'selected', 'space_ids': ['1']},
        {'space_scope': 'selected', 'space_ids': [True]},
        {'space_scope': 'selected', 'space_ids': [1.5]},
        {'space_scope': 'selected', 'space_ids': [None]},
    ])
    def test_malformed_space_choices_are_refused(self, api_app, payload):
        user = member(f'pat@{ACME}')
        response = sign_in(api_app, user).put('/api/user/subscription', json=payload)
        assert response.status_code == 400
        assert response.get_json()['error']
        assert Subscription.query.filter_by(user_id=user.id).count() == 0

    def test_a_space_of_another_organisation_is_refused(self, api_app):
        finance = space(ACME, 'Finance')
        foreign = space(GLOBEX, 'Secret plans')
        user = member(f'pat@{ACME}')

        response = sign_in(api_app, user).put('/api/user/subscription', json={
            'space_scope': 'selected', 'space_ids': [finance.id, foreign.id]})

        assert response.status_code == 400
        assert 'Secret plans' not in response.get_data(as_text=True)
        assert SubscriptionSpace.query.count() == 0

    def test_an_unknown_space_is_refused(self, api_app):
        user = member(f'pat@{ACME}')
        response = sign_in(api_app, user).put('/api/user/subscription', json={
            'space_scope': 'selected', 'space_ids': [987654]})
        assert response.status_code == 400
        assert SubscriptionSpace.query.count() == 0

    def test_a_refused_save_changes_nothing_else(self, api_app):
        user = member(f'pat@{ACME}', notify_on_create=True)
        response = sign_in(api_app, user).put('/api/user/subscription', json={
            'notify_on_create': False, 'space_scope': 'selected', 'space_ids': [987654]})
        assert response.status_code == 400
        db.session.expire_all()
        assert Subscription.query.filter_by(user_id=user.id).one().notify_on_create is True

    def test_a_list_longer_than_the_cap_is_refused_before_anything_is_built(self, api_app):
        user = member(f'pat@{ACME}')
        too_many = ['not-an-id'] * 501  # refused for its length, before its contents are read
        response = sign_in(api_app, user).put('/api/user/subscription', json={
            'space_scope': 'selected', 'space_ids': too_many})
        assert response.status_code == 400
        assert response.get_json()['error'] == 'Too many spaces'

    def test_a_save_that_loses_a_race_is_applied_again_on_top_of_the_winner(self, api_app):
        """The first attempt meets the row or link another save has just written (IntegrityError);
        the change is applied once more and saved."""
        import app as app_module
        from sqlalchemy.exc import IntegrityError
        finance = space(ACME, 'Finance')
        user = member(f'pat@{ACME}')
        client = sign_in(api_app, user)
        real = app_module._save_subscription
        calls = []

        def first_loses(user_id, data, scope, space_ids):
            calls.append(user_id)
            if len(calls) == 1:
                # The other save wins: it creates the row with a switch change
                db.session.add(Subscription(user_id=user_id, notify_on_update=True))
                db.session.commit()
                raise IntegrityError('INSERT INTO subscriptions', {}, Exception('UNIQUE constraint failed'))
            return real(user_id, data, scope, space_ids)

        with patch.object(app_module, '_save_subscription', side_effect=first_loses):
            response = client.put('/api/user/subscription', json={'space_scope': 'selected', 'space_ids': [finance.id]})

        assert response.status_code == 200, response.data
        assert len(calls) == 2
        body = response.get_json()
        assert (body['space_scope'], body['space_ids']) == ('selected', [finance.id])
        assert body['notify_on_update'] is True  # the winner's change is kept
        assert Subscription.query.filter_by(user_id=user.id).count() == 1

    def test_a_save_that_loses_twice_is_answered_409(self, api_app):
        import app as app_module
        from sqlalchemy.exc import IntegrityError
        finance = space(ACME, 'Finance')
        user = member(f'pat@{ACME}')
        client = sign_in(api_app, user)

        def always_loses(*args):
            raise IntegrityError('INSERT INTO subscription_spaces', {}, Exception('UNIQUE constraint failed'))

        with patch.object(app_module, '_save_subscription', side_effect=always_loses) as save:
            response = client.put('/api/user/subscription', json={'space_scope': 'selected', 'space_ids': [finance.id]})

        assert response.status_code == 409
        assert 'Reload the page and try again' in response.get_json()['error']
        assert save.call_count == 2

    def test_a_real_duplicate_link_raises_integrity_error_inside_the_save(self, api_app):
        """_save_subscription itself: a link written by someone else between its delete and its
        insert surfaces as IntegrityError (which the route retries), not as a silent duplicate."""
        import app as app_module
        from sqlalchemy.exc import IntegrityError
        finance = space(ACME, 'Finance')
        user = member(f'pat@{ACME}', spaces=[finance])

        with api_app.test_request_context():
            original_add = db.session.add

            def add_twice(obj):
                original_add(obj)
                if isinstance(obj, SubscriptionSpace):
                    original_add(SubscriptionSpace(user_id=obj.user_id, space_id=obj.space_id))

            with patch.object(db.session, 'add', side_effect=add_twice):
                with pytest.raises(IntegrityError):
                    app_module._save_subscription(user.id, {}, 'selected', [finance.id])
            db.session.rollback()
        assert SubscriptionSpace.query.filter_by(user_id=user.id).count() == 1

    def test_a_body_that_is_not_an_object_is_refused(self, api_app):
        user = member(f'pat@{ACME}')
        response = sign_in(api_app, user).put('/api/user/subscription', json=[1, 2])
        assert response.status_code == 400


# ==================== 3. Deleted spaces ====================

class TestDeletedSpaces:

    def test_a_deleted_space_disappears_from_the_choice(self, api_app):
        finance, people = space(ACME, 'Finance'), space(ACME, 'People')
        admin = member(f'admin@{ACME}', role=GlobalRole.ADMIN)
        user = member(f'pat@{ACME}', spaces=[finance, people])
        people_id = people.id

        assert sign_in(api_app, admin).delete(f'/api/spaces/{people_id}').status_code == 200

        body = sign_in(api_app, user).get('/api/user/subscription').get_json()
        assert (body['space_scope'], body['space_ids'], body['spaces_no_longer_exist']) == (
            'selected', [finance.id], False)

    def test_when_every_chosen_space_is_deleted_the_profile_is_told(self, api_app):
        finance = space(ACME, 'Finance')
        admin = member(f'admin@{ACME}', role=GlobalRole.ADMIN)
        user = member(f'pat@{ACME}', spaces=[finance])

        assert sign_in(api_app, admin).delete(f'/api/spaces/{finance.id}').status_code == 200

        body = sign_in(api_app, user).get('/api/user/subscription').get_json()
        assert (body['space_scope'], body['space_ids'], body['spaces_no_longer_exist']) == ('selected', [], True)

    def test_a_link_to_a_space_of_another_organisation_is_never_shown(self, api_app):
        """A stray link (written outside the route) is not read back as a choice."""
        foreign = space(GLOBEX, 'Secret plans')
        user = member(f'pat@{ACME}', spaces=[foreign])

        body = sign_in(api_app, user).get('/api/user/subscription').get_json()

        assert body['space_ids'] == []
        assert body['spaces_no_longer_exist'] is True

    def test_the_unique_pair_is_enforced(self, api_app):
        from sqlalchemy.exc import IntegrityError
        finance = space(ACME, 'Finance')
        user = member(f'pat@{ACME}', spaces=[finance])
        db.session.add(SubscriptionSpace(user_id=user.id, space_id=finance.id))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
