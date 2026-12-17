"""
Who gets the emails about a decision: the members of the decision's
organisation, by their membership (`tenant_memberships`), not by the domain of
their address (`User.sso_domain`).

- A member whose address has another domain gets them.
- Someone whose membership was removed, or who has an account of the
  organisation's domain without a membership, gets none. (Every path that
  admits a person adds the membership, and migration 2.14.0 added it for the
  accounts that had none, so an account of the domain without one is an
  exception. A person whose access request is still waiting has no account.)
- A person in two organisations has one set of preferences. They hear about
  each organisation's decisions by the same switches; the spaces they chose
  are spaces of one organisation, and only a decision of that organisation in
  one of them reaches them. A space of organisation A never lets a decision of
  organisation B through, even through a stray link.
- Every earlier exclusion stays: the person who made the change, anonymised,
  deleted and deletion-requested accounts, Teams placeholder addresses, the
  event switches and the "Email notifications" switch.
- One recipients query, however many members.

Emails are recorded with tests/email_capture.py; nothing is sent.
"""
from datetime import datetime, timezone

import pytest

import decision_lifecycle
import notifications
from tests.email_capture import capture_emails
from tests.app_test_utils import load_test_app
from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, Subscription, SubscriptionSpace,
    EmailConfig, Space, DecisionSpace, UserConsent, PLACEHOLDER_EMAIL_SUFFIX,
)

ACME = 'acme.test'
GLOBEX = 'globex.test'


@pytest.fixture
def api_app():
    app_module, test_app = load_test_app(secret_key='test-secret-key-recipients-membership')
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


def account(email, sso_domain=None, member_of=(), spaces=None, **subscription):
    """An account. member_of: the organisations (domains) it is a member of.
    spaces: None for 'All spaces', or the spaces chosen."""
    user = User(email=email, sso_domain=sso_domain or email.split('@')[1], auth_type='local',
                email_verified=True)
    user.set_name(full_name=email.split('@')[0].title())
    db.session.add(user)
    db.session.flush()
    for domain in member_of:
        db.session.add(TenantMembership(user_id=user.id, tenant_id=organisation(domain).id,
                                        global_role=GlobalRole.USER))
    if subscription or spaces is not None:
        row = Subscription(user_id=user.id, **subscription)
        if spaces is not None:
            row.space_scope = Subscription.SPACE_SCOPE_SELECTED
            for chosen in spaces:
                db.session.add(SubscriptionSpace(user_id=user.id, space_id=chosen.id))
        db.session.add(row)
    db.session.commit()
    return user


def member(email, **kwargs):
    return account(email, member_of=(email.split('@')[1],), **kwargs)


def decision_by(author, domain=None, in_spaces=None, title='Move invoices to the new ledger'):
    """A decision of `domain` (the author's by default), in the default space unless
    `in_spaces` names its spaces."""
    tenant = organisation(domain or author.sso_domain)
    decision = decision_lifecycle.create_decision(
        domain=tenant.domain, tenant_id=tenant.id, title=title, context='c', decision='d',
        consequences='x', actor=author, channel='web', in_default_space=in_spaces is None).decision
    for linked in in_spaces or ():
        db.session.add(DecisionSpace(decision_id=decision.id, space_id=linked.id))
    db.session.commit()
    return decision


def system():
    return EmailConfig.query.filter_by(domain='system').one()


def announce_new(decision):
    notifications.notify_subscribers_new_decision(db, decision, system())


def change_status(decision, actor):
    decision_lifecycle.change_status(decision, 'accepted', actor=actor, channel='web', note='Agreed')
    db.session.commit()
    notifications.notify_subscribers_decision_updated(db, decision, system(), 'Agreed', True)


def recipients(sent):
    return sorted(email['to'] for email in sent)


QUIET = dict(notify_on_create=False, notify_on_update=False, notify_on_status_change=False)


class TestMembership:

    def test_a_member_with_another_address_domain_gets_the_emails(self, sent):
        author = member(f'author@{ACME}', **QUIET)
        contractor = account('sam@contractor.example', member_of=(ACME,))
        decision = decision_by(author)

        announce_new(decision)
        change_status(decision, author)

        assert recipients(sent) == [contractor.email, contractor.email]

    def test_an_account_of_the_domain_without_a_membership_gets_none(self, sent):
        author = member(f'author@{ACME}', **QUIET)
        account(f'waiting@{ACME}')  # an access request waiting, or a membership removed
        colleague = member(f'colleague@{ACME}')

        announce_new(decision_by(author))

        assert recipients(sent) == [colleague.email]

    def test_a_former_member_gets_none(self, sent):
        author = member(f'author@{ACME}', **QUIET)
        former = member(f'former@{ACME}')
        decision = decision_by(author)
        announce_new(decision)
        assert recipients(sent) == [former.email]

        TenantMembership.query.filter_by(user_id=former.id).delete()
        db.session.commit()
        sent.clear()
        announce_new(decision_by(author, title='Second'))
        change_status(decision, author)

        assert sent == []

    def test_members_of_another_organisation_get_none(self, sent):
        author = member(f'author@{ACME}', **QUIET)
        member(f'other@{GLOBEX}')
        announce_new(decision_by(author))
        assert sent == []

    def test_a_decision_without_a_tenant_id_uses_the_organisation_of_its_domain(self, sent):
        author = member(f'author@{ACME}', **QUIET)
        colleague = member(f'colleague@{ACME}')
        decision = decision_by(author)
        decision.tenant_id = None  # an older decision, from before tenant_id
        db.session.commit()

        announce_new(decision)

        assert recipients(sent) == [colleague.email]

    def test_a_decision_of_no_known_organisation_emails_nobody(self, sent):
        author = member(f'author@{ACME}', **QUIET)
        member(f'colleague@{ACME}')
        decision = decision_by(author)
        decision.tenant_id = None
        decision.domain = 'nowhere.test'
        db.session.commit()

        announce_new(decision)

        assert sent == []


class TestTwoOrganisations:

    def test_a_member_of_two_organisations_hears_about_both(self, sent):
        acme_author = member(f'author@{ACME}', **QUIET)
        globex_author = member(f'author@{GLOBEX}', **QUIET)
        both = account(f'pat@{ACME}', member_of=(ACME, GLOBEX))

        announce_new(decision_by(acme_author))
        announce_new(decision_by(globex_author))

        assert recipients(sent) == [both.email, both.email]

    def test_spaces_chosen_in_one_organisation_do_not_reach_into_the_other(self, sent):
        finance = space(ACME, 'Finance')
        acme_author = member(f'author@{ACME}', **QUIET)
        globex_author = member(f'author@{GLOBEX}', **QUIET)
        both = account(f'pat@{ACME}', member_of=(ACME, GLOBEX), spaces=[finance])

        announce_new(decision_by(acme_author, in_spaces=[finance]))
        assert recipients(sent) == [both.email]

        sent.clear()
        announce_new(decision_by(acme_author, title='Elsewhere in Acme'))  # Acme's default space
        announce_new(decision_by(globex_author))  # Globex's default space
        assert sent == []

    def test_a_stray_link_to_a_space_of_another_organisation_does_not_match(self, sent):
        finance = space(ACME, 'Finance')
        globex_author = member(f'author@{GLOBEX}', **QUIET)
        both = account(f'pat@{ACME}', member_of=(ACME, GLOBEX), spaces=[finance])
        decision = decision_by(globex_author, in_spaces=[])
        # Older data or a direct insert: a Globex decision linked to Acme's space
        db.session.add(DecisionSpace(decision_id=decision.id, space_id=finance.id))
        db.session.commit()

        announce_new(decision)
        change_status(decision, globex_author)

        assert both.email not in recipients(sent)
        assert sent == []

    def test_one_set_of_switches_applies_to_both(self, sent):
        acme_author = member(f'author@{ACME}', **QUIET)
        globex_author = member(f'author@{GLOBEX}', **QUIET)
        account(f'pat@{ACME}', member_of=(ACME, GLOBEX), notify_on_create=False, notify_on_update=False,
                notify_on_status_change=True)

        announce_new(decision_by(acme_author))
        announce_new(decision_by(globex_author))

        assert sent == []


class TestExclusionsStay:

    @pytest.mark.parametrize('how', ['anonymised', 'deleted', 'deletion_requested', 'placeholder',
                                     'switched_off', 'unticked'])
    def test_excluded_members_get_none(self, sent, how):
        author = member(f'author@{ACME}', **QUIET)
        if how == 'placeholder':
            person = account(f'teams-user{PLACEHOLDER_EMAIL_SUFFIX}', sso_domain=ACME, member_of=(ACME,))
        elif how == 'unticked':
            person = member(f'person@{ACME}', notify_on_create=False)
        else:
            person = member(f'person@{ACME}')
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if how == 'anonymised':
            person.is_anonymized = True
        elif how == 'deleted':
            person.deleted_at = now
        elif how == 'deletion_requested':
            person.deletion_requested_at = now
        elif how == 'switched_off':
            db.session.add(UserConsent(user_id=person.id, consent_type=UserConsent.CONSENT_EMAIL_NOTIFICATIONS,
                                       granted=False))
        db.session.commit()

        announce_new(decision_by(author))

        assert sent == []

    def test_the_author_gets_none(self, sent):
        author = member(f'author@{ACME}')
        announce_new(decision_by(author))
        assert sent == []


class TestOneQuery:

    def test_one_recipients_query_for_many_members(self, sent):
        from sqlalchemy import event
        finance = space(ACME, 'Finance')
        author = member(f'author@{ACME}', **QUIET)
        for number in range(12):
            account(f'person{number}@example{number % 3}.test', member_of=(ACME,),
                    spaces=[finance] if number % 2 else None)
        decision = decision_by(author, in_spaces=[finance])

        statements = []

        def count(conn, cursor, statement, *args):
            if 'tenant_memberships' in statement:
                statements.append(statement)

        event.listen(db.engine, 'before_cursor_execute', count)
        try:
            announce_new(decision)
        finally:
            event.remove(db.engine, 'before_cursor_execute', count)

        assert len(sent) == 12
        assert len(statements) == 1
