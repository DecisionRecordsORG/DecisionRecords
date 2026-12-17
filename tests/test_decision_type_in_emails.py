"""
The decision's type in every email about a decision: new decision, edited,
status changed and owner assigned, in the HTML part (beside the decision's
number, above its title) and in the plain-text part ("Type: ..." under the
status). Nothing is added when the decision has no type. The type is the text
the organisation's template gave it, as the web app shows it, and is escaped.
"""
import pytest

import decision_lifecycle
import notifications
from models import db, User, Tenant, TenantSettings, TenantMembership, AuthConfig, MaturityState

DOMAIN = 'types.example'
BASE = 'https://decisions.example'
TYPED = 'Supplier or material change'


@pytest.fixture
def org(session):
    tenant = Tenant(domain=DOMAIN, name='Northfield', status='active', maturity_state=MaturityState.BOOTSTRAP)
    db.session.add(tenant)
    db.session.flush()
    db.session.add(TenantSettings(tenant_id=tenant.id, decision_template_id='controlled_change'))
    db.session.add(AuthConfig(domain=DOMAIN, tenant_prefix='NFC'))
    author = User(email=f'priya@{DOMAIN}', sso_domain=DOMAIN, auth_type='local')
    author.set_name(full_name='Priya Raman')
    db.session.add(author)
    db.session.flush()
    db.session.add(TenantMembership(user_id=author.id, tenant_id=tenant.id))
    db.session.commit()
    return tenant, author


def decision(org, decision_type):
    tenant, author = org
    record = decision_lifecycle.create_decision(
        domain=DOMAIN, tenant_id=tenant.id, title='Switch the coolant supplier', context='Line 3 stops.',
        decision='Use Calder Fluids.', consequences='Costs rise.', decision_type=decision_type,
        actor=author, channel='web').decision
    db.session.commit()
    return record


def build(record, kind):
    if kind == 'owner':
        return notifications.build_owner_email(record, 'Tomas', base_url=BASE)
    return notifications.build_decision_email(record, kind, base_url=BASE, note='Agreed' if kind != 'created' else None)


KINDS = ['created', 'edited', 'status_changed', 'owner']


class TestWithAType:

    @pytest.mark.parametrize('kind', KINDS)
    def test_the_html_part_shows_the_type_beside_the_number(self, org, kind):
        _, html_content, _ = build(decision(org, TYPED), kind)
        assert f'NFC-001 &middot; <span style="font-weight: 400;">Type: {TYPED}</span>' in html_content

    @pytest.mark.parametrize('kind', KINDS)
    def test_the_text_part_has_a_type_line_under_the_status(self, org, kind):
        _, _, text = build(decision(org, TYPED), kind)
        lines = text.splitlines()
        status_at = next(index for index, line in enumerate(lines) if line.startswith('Status: '))
        assert lines[status_at + 1] == f'Type: {TYPED}'

    @pytest.mark.parametrize('kind', KINDS)
    def test_the_inbox_preview_names_the_type(self, org, kind):
        _, html_content, _ = build(decision(org, TYPED), kind)
        assert f'Status: Proposed. Type: {TYPED}.' in html_content

    def test_a_type_kept_from_an_earlier_template_is_shown_as_stored(self, org):
        record = decision(org, TYPED)
        settings = TenantSettings.query.filter_by(tenant_id=org[0].id).one()
        settings.decision_template_id = 'governance'
        db.session.commit()
        _, html_content, text = build(record, 'edited')
        assert f'Type: {TYPED}' in html_content and f'Type: {TYPED}' in text

    def test_the_type_is_escaped_and_kept_to_one_line(self, org):
        record = decision(org, TYPED)
        record.decision_type = 'Policy <script>alert(1)</script> & more\nsecond line'  # older stored data
        db.session.commit()
        _, html_content, text = build(record, 'created')
        assert '<script>' not in html_content
        assert 'Type: Policy alert(1) &amp; more second line' in html_content
        assert 'Type: Policy alert(1) & more second line' in text

    def test_a_decision_without_a_number_shows_the_type_alone(self, org):
        record = decision(org, TYPED)
        record.decision_number = None
        db.session.commit()
        _, html_content, _ = build(record, 'created')
        assert f'font-weight: 600; color: #6b7280;"><span style="font-weight: 400;">Type: {TYPED}</span></p>' \
            in html_content


class TestWithoutAType:

    @pytest.mark.parametrize('kind', KINDS)
    @pytest.mark.parametrize('empty', [None, ''])
    def test_nothing_is_added(self, org, kind, empty):
        record = decision(org, None)
        record.decision_type = empty
        db.session.commit()
        _, html_content, text = build(record, kind)
        assert 'Type:' not in html_content and 'Type:' not in text
        assert '&middot;' not in html_content
        assert '>NFC-001</p>' in html_content
