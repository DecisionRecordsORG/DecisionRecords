"""
Fixes from the security review of decision integrity step 1b (Community Edition).

1. Changing a decision's owner needs authority over its status when the
   organisation's setting is stricter than 'members'; creating as accepted is
   judged with no owner.
2. Text stored at creation is sanitised by decision_lifecycle, and every HTML
   email escapes what people supplied.
3. A supersedes link from a deleted decision counts nowhere.
4. Undoing a supersede gives back exactly the status recorded before the link.
5. and 6. Row locks and the idempotency key race.
7. One notification per status change, whatever caused it.
10. 404 for another organisation's decision; the note is checked before the
    same-status no-op.

The Enterprise channels (Slack, Teams, the MCP server, the AI REST API) are in
test_decision_integrity_review_channels.py.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy.dialects import postgresql

import decision_lifecycle as lifecycle
import notifications
from tests.email_capture import capture_emails
from decision_lifecycle import LifecycleError
from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionRelationship, EmailConfig, GlobalRole, MaturityState,
    Subscription, Tenant, TenantMembership, TenantSettings, User, decision_lock_query,
    sync_decision_relationships,
)
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client, steward_user, steward_client,
)

WEB_EMAIL = 'app.notify_subscribers_decision_updated'
STRICT = ['owner_and_stewards', 'stewards']


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()


def _create(client, expect=201, **body):
    body.setdefault('title', f'Decision {datetime.now().timestamp()}')
    response = client.post('/api/decisions', json=body)
    assert response.status_code == expect, response.get_json()
    return response.get_json()


def _link(client, newer_id, older_id, note=None):
    body = {'relationships': [{'relationship_type': 'supersedes', 'target_decision_id': older_id}]}
    if note:
        body['change_reason'] = note
    response = client.put(f'/api/decisions/{newer_id}', json=body)
    assert response.status_code == 200, response.get_json()
    return response


def _decision(decision_id):
    return db.session.get(ArchitectureDecision, decision_id)


def _legacy(decision_id):
    """Mark a decision superseded with no link, as the web app allowed before step 1b."""
    decision = _decision(decision_id)
    decision.status = 'superseded'
    db.session.commit()
    return decision


def _deleted_before_this_release(decision_id):
    """Soft-delete a decision the way older code did: its links stay active."""
    decision = _decision(decision_id)
    decision.deleted_at = datetime.now(timezone.utc)
    db.session.commit()
    return decision


# ---------------------------------------------------------------------------
# 1. Owner changes and creating as accepted
# ---------------------------------------------------------------------------

class TestOwnerChangeNeedsAuthority:

    @pytest.mark.parametrize('authority', STRICT)
    def test_member_cannot_make_themselves_owner_and_then_change_the_status(
            self, admin_client, user_client, test_tenant, test_user, admin_user, authority):
        created = _create(admin_client, owner_id=admin_user.id)
        _settings(test_tenant, status_change_authority=authority)

        response = user_client.put(f"/api/decisions/{created['id']}", json={'owner_id': test_user.id})
        assert response.status_code == 403
        body = response.get_json()
        assert body['code'] == 'not_permitted' and body['action'] == 'change_owner'
        assert body['error'].startswith(f"You cannot change the owner of {created['display_id']}")
        assert _decision(created['id']).owner_id == admin_user.id
        assert len(_entries(created['id'])) == 1

        response = user_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'accepted'})
        assert response.status_code == 403
        assert _decision(created['id']).status == 'proposed'

    @pytest.mark.parametrize('authority', STRICT)
    def test_member_cannot_set_an_owner_address(self, admin_client, user_client, test_tenant, authority):
        created = _create(admin_client)
        _settings(test_tenant, status_change_authority=authority)
        response = user_client.put(f"/api/decisions/{created['id']}",
                                   json={'owner_email': 'someone@elsewhere.test'})
        assert response.status_code == 403 and response.get_json()['action'] == 'change_owner'
        assert _decision(created['id']).owner_email is None

    @pytest.mark.parametrize('authority', STRICT)
    def test_owner_that_is_resent_unchanged_is_no_change(self, admin_client, user_client, test_tenant,
                                                         admin_user, authority):
        """The edit form sends the owner on every save: the same owner is not a change,
        even as text or with the address in other case."""
        created = _create(admin_client, owner_id=admin_user.id, owner_email='Owner@Partner.test')
        decision = _decision(created['id'])
        decision.owner_email = 'Owner@Partner.test'
        db.session.commit()
        _settings(test_tenant, status_change_authority=authority)
        response = user_client.put(f"/api/decisions/{created['id']}", json={
            'title': 'Renamed by a member', 'owner_id': str(admin_user.id), 'owner_email': 'owner@partner.test'})
        assert response.status_code == 200, response.get_json()
        assert _decision(created['id']).title == 'Renamed by a member'

    def test_current_owner_may_reassign_under_owner_and_stewards(self, admin_client, user_client, test_tenant,
                                                                 test_user, admin_user):
        created = _create(admin_client, owner_id=test_user.id)
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        response = user_client.put(f"/api/decisions/{created['id']}", json={'owner_id': admin_user.id})
        assert response.status_code == 200, response.get_json()
        assert _decision(created['id']).owner_id == admin_user.id
        assert _entries(created['id'])[-1].changed_fields == '["owner"]'

    def test_owner_may_not_reassign_under_stewards(self, admin_client, user_client, test_tenant,
                                                   test_user, admin_user):
        created = _create(admin_client, owner_id=test_user.id)
        _settings(test_tenant, status_change_authority='stewards')
        response = user_client.put(f"/api/decisions/{created['id']}", json={'owner_id': admin_user.id})
        assert response.status_code == 403
        assert _decision(created['id']).owner_id == test_user.id

    @pytest.mark.parametrize('authority', STRICT)
    def test_steward_and_admin_may_reassign(self, user_client, steward_client, admin_client, test_tenant,
                                            test_user, steward_user, admin_user, authority):
        created = _create(user_client)
        _settings(test_tenant, status_change_authority=authority)
        assert steward_client.put(f"/api/decisions/{created['id']}",
                                  json={'owner_id': steward_user.id}).status_code == 200
        assert admin_client.put(f"/api/decisions/{created['id']}",
                                json={'owner_id': test_user.id}).status_code == 200
        assert _decision(created['id']).owner_id == test_user.id

    def test_under_members_anyone_may(self, admin_client, user_client, test_tenant, test_user):
        created = _create(admin_client)
        _settings(test_tenant, status_change_authority='members')
        assert user_client.put(f"/api/decisions/{created['id']}",
                               json={'owner_id': test_user.id}).status_code == 200
        assert _decision(created['id']).owner_id == test_user.id

    def test_refused_owner_change_saves_nothing_else(self, admin_client, user_client, test_tenant, test_user):
        created = _create(admin_client, title='Kept')
        _settings(test_tenant, status_change_authority='stewards')
        response = user_client.put(f"/api/decisions/{created['id']}",
                                   json={'title': 'Changed', 'owner_id': test_user.id})
        assert response.status_code == 403
        assert _decision(created['id']).title == 'Kept'


class TestCreatingAsAccepted:

    @pytest.mark.parametrize('authority', STRICT)
    def test_naming_yourself_owner_gives_no_authority(self, user_client, test_tenant, test_user, authority):
        _settings(test_tenant, status_change_authority=authority)
        body = _create(user_client, expect=403, status='accepted', owner_id=test_user.id)
        assert body['code'] == 'not_permitted'
        assert 'ask an admin or a steward' in body['error']
        assert ArchitectureDecision.query.filter_by(tenant_id=test_tenant.id).count() == 0

    @pytest.mark.parametrize('authority', STRICT)
    def test_member_may_create_proposed_and_name_an_owner_only_under_stewards(self, user_client, test_tenant,
                                                                             admin_user, authority):
        """Final review: under 'owner_and_stewards' the owner may change the status, so only an
        admin or a steward names it at creation (test_decision_owner_at_creation.py)."""
        _settings(test_tenant, status_change_authority=authority)
        if authority == 'stewards':
            created = _create(user_client, owner_id=admin_user.id)
            assert (created['status'], created['owner_id']) == ('proposed', admin_user.id)
        else:
            refused = _create(user_client, expect=403, owner_id=admin_user.id)
            assert refused['action'] == 'change_owner'
            assert _create(user_client)['status'] == 'proposed'

    @pytest.mark.parametrize('authority', STRICT)
    def test_steward_and_admin_may(self, steward_client, admin_client, test_tenant, authority):
        _settings(test_tenant, status_change_authority=authority)
        assert _create(steward_client, status='accepted')['status'] == 'accepted'
        assert _create(admin_client, status='accepted')['status'] == 'accepted'

    @pytest.mark.parametrize('authority', STRICT)
    def test_provisional_admin_of_a_bootstrap_organisation_may(self, session, authority):
        tenant = Tenant(domain='boot.example', name='Boot', status='active',
                        maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(tenant)
        db.session.commit()
        user = User(email='first@boot.example', sso_domain=tenant.domain, auth_type='local')
        user.set_name(first_name='First', last_name='Person')
        db.session.add(user)
        db.session.flush()
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id,
                                        global_role=GlobalRole.PROVISIONAL_ADMIN))
        db.session.commit()
        _settings(tenant, status_change_authority=authority)
        outcome = lifecycle.create_decision(domain=tenant.domain, tenant_id=tenant.id, title='First',
                                            status='accepted', actor=user, channel='web')
        assert outcome.decision.status == 'accepted'

    def test_under_members_anyone_may(self, user_client, test_tenant):
        _settings(test_tenant, status_change_authority='members')
        assert _create(user_client, status='accepted')['status'] == 'accepted'


# ---------------------------------------------------------------------------
# 2. Sanitising at creation and escaping in emails
# ---------------------------------------------------------------------------

HOSTILE = {
    'title': '<a href="https://evil.test/x">Click</a><script>alert(1)</script> & co',
    'context': '<script>alert("c")</script><a href="https://evil.test/c" onclick="x()">context link</a>',
    'decision': '<img src=x onerror=alert(1)><a href="javascript:alert(2)">decision</a>',
    'consequences': '<<script>script>alert(3)<</script>/script> 5 > 3',
}


def assert_no_live_markup(html_body):
    """None of the supplied markup is live (the email's own button links are not supplied)."""
    lowered = html_body.lower()
    for marker in ('<script', '<img', '<b ', 'onerror', 'onclick', 'onmouseover', 'javascript:', 'evil.test'):
        assert marker not in lowered, f'{marker!r} in the HTML body'


@pytest.fixture
def mailbox(api_app, test_tenant, admin_user):
    """An enabled email configuration, a subscriber to every event, and every email sent."""
    db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                               smtp_username='mailer', smtp_password='secret',
                               from_email='noreply@example.test', enabled=True))
    db.session.add(Subscription(user_id=admin_user.id, notify_on_create=True, notify_on_update=True,
                                notify_on_status_change=True))
    db.session.commit()
    sent = []

    def record(email_config, to_email, subject, html_content, text_content=None):
        sent.append({'to': to_email, 'subject': subject, 'html': html_content, 'text': text_content})
        return True

    with capture_emails(record):
        yield sent


class TestSanitisingAtCreation:

    def test_create_decision_stores_what_the_web_app_would(self, session, sample_tenant, sample_user):
        outcome = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                            actor=sample_user, channel='teams', **HOSTILE)
        stored = outcome.decision
        assert '<script' not in stored.title and '<a' not in stored.title
        for name in ('context', 'decision', 'consequences'):
            assert '<script' not in getattr(stored, name)
            assert 'onerror' not in getattr(stored, name) and 'onclick' not in getattr(stored, name)
            assert 'javascript:' not in getattr(stored, name)

    def test_text_the_web_app_sanitised_is_stored_unchanged(self, user_client):
        """The web route sanitises before the module does; sanitising twice changes nothing."""
        body = {'title': 'Fish & chips < 5', 'context': '<b>Bold</b> & <a href="https://ok.test">link</a>',
                'decision': 'x &lt;b&gt; y', 'consequences': '"quotes" & \'apostrophes\''}
        created = _create(user_client, **body)
        decision = _decision(created['id'])
        from security import sanitize_text_field, sanitize_title
        assert decision.title == sanitize_title(body['title'])
        for name in ('context', 'decision', 'consequences'):
            assert getattr(decision, name) == sanitize_text_field(body[name], max_length=50000)

    def test_web_create_sends_no_live_markup(self, user_client, mailbox, admin_user):
        _create(user_client, **HOSTILE)
        [email] = [email for email in mailbox if email['to'] == admin_user.email]
        assert_no_live_markup(email['html'])
        assert 'Click' in email['html'] and 'context link' in email['html']


class TestEmailBuildersEscape:

    def _decision(self, session, author, **fields):
        decision = ArchitectureDecision(
            title=fields.get('title', 'T'), context=fields.get('context', ''),
            decision=fields.get('decision', ''), consequences=fields.get('consequences', ''),
            status='proposed', domain=author.sso_domain, created_by_id=author.id, updated_by_id=author.id,
            decision_number=4)
        session.add(decision)
        session.commit()
        return decision

    @pytest.fixture
    def setup(self, session):
        config = EmailConfig(domain='system', smtp_server='s', smtp_port=587, smtp_username='u',
                             smtp_password='p', from_email='n@example.test', enabled=True)
        session.add(config)
        author = User(email='author@raw.example', sso_domain='raw.example', auth_type='local')
        author.set_name(full_name='<b onmouseover="x()">Author</b>')
        reader = User(email='reader@raw.example', sso_domain='raw.example', auth_type='local')
        reader.set_name(full_name='Reader')
        tenant = Tenant(domain='raw.example', name='Raw')
        session.add_all([author, reader, tenant])
        session.flush()
        # Decision emails go to the members of the decision's organisation
        session.add(TenantMembership(user_id=reader.id, tenant_id=tenant.id))
        session.add(Subscription(user_id=reader.id, notify_on_create=True, notify_on_update=True,
                                 notify_on_status_change=True))
        session.commit()
        return config, author

    def _sent(self):
        sent = []

        def record(email_config, to_email, subject, html_content, text_content=None):
            sent.append({'html': html_content, 'text': text_content})
            return True
        return sent, capture_emails(record)

    def test_raw_stored_text_is_escaped(self, session, setup):
        """Records written before every channel sanitised hold raw markup."""
        config, author = setup
        decision = self._decision(session, author, **HOSTILE)
        sent, patcher = self._sent()
        with patcher:
            notifications.notify_subscribers_new_decision(db, decision, config)
            notifications.notify_subscribers_decision_updated(
                db, decision, config, '<a href="https://evil.test/r">reason</a>', True)
            notifications.notify_decision_owner(config, decision, 'owner@raw.example',
                                                '<script>x</script>Owner', 'https://app.test')
        assert len(sent) == 3
        for email in sent:
            assert_no_live_markup(email['html'])
            assert 'onmouseover' not in email['html']
        # The plain-text parts are not escaped: they read as the HTML part does, with tags
        # removed and entities read as characters
        for email in sent:
            assert '&lt;' not in email['text'] and '&amp;' not in email['text']
        assert 'context link' in sent[0]['text'] and '<a href' not in sent[0]['text']
        assert 'reason' in sent[1]['text'] and 'evil.test/r' not in sent[1]['text']

    def test_sanitised_text_reads_as_text(self, session, setup):
        config, author = setup
        decision = self._decision(session, author, title='Fish &amp; chips', context='x &lt;b&gt; y')
        sent, patcher = self._sent()
        with patcher:
            notifications.notify_subscribers_new_decision(db, decision, config)
        html_body = sent[0]['html']
        assert 'Fish &amp; chips' in html_body and '&amp;amp;' not in html_body
        assert 'x &lt;b&gt; y' in html_body

    def test_form_and_account_emails_escape(self, session, setup):
        config, _ = setup
        sent, patcher = self._sent()
        evil = '<script>alert(1)</script><a href="https://evil.test">x</a>'
        with patcher, patch.object(notifications, 'default_contact_recipient', return_value='in@example.test'):
            notifications.send_setup_token_email(config, evil, 'u@example.test', 'https://app.test/s?a=1&b=2', 48)
            notifications.send_account_setup_email(config, evil, 'u@example.test', 'https://app.test/s', 48,
                                                   tenant_name=evil)
            notifications.send_account_recovery_email(config, evil, 'u@example.test', 'https://app.test/r', 2)
            notifications.send_feedback_email(config, evil, 'a@example.test', evil)
            notifications.send_contact_email(config, evil, 'a@example.test', evil, team_focus=evil)
            notifications.send_sponsorship_inquiry_email(config, evil, 'a@example.test', contact_name=evil,
                                                         area_of_interest=evil, message=evil, team_focus=evil)
        assert len(sent) == 6
        for email in sent:
            assert_no_live_markup(email['html'])
        assert 'href="https://app.test/s?a=1&amp;b=2"' in sent[0]['html']
        assert evil in sent[3]['text']


# ---------------------------------------------------------------------------
# 3. Links from deleted decisions
# ---------------------------------------------------------------------------

class TestLinksFromDeletedDecisions:

    def _stuck(self, client):
        """A decision superseded by one that was deleted before this release (link left active)."""
        older = _create(client, title='Old A')['id']
        newer = _create(client, title='New B')['id']
        with patch(WEB_EMAIL):
            _link(client, newer, older)
        _deleted_before_this_release(newer)
        return older, newer

    def test_target_reads_as_legacy_superseded(self, admin_client):
        older, newer = self._stuck(admin_client)
        rules = admin_client.get(f'/api/decisions/{older}/status-rules').get_json()
        assert rules['superseded_by'] == []
        assert rules['superseded_without_link'] is True
        assert rules['allowed_statuses'] == ['proposed', 'accepted', 'archived']
        assert rules['can_undo_supersede'] is False
        payload = admin_client.get(f'/api/decisions/{older}').get_json()
        assert payload['incoming_relationships'] == []
        assert admin_client.get(f'/api/decisions/{newer}').status_code == 404

    def test_its_status_can_be_changed(self, admin_client):
        older, _ = self._stuck(admin_client)
        with patch(WEB_EMAIL):
            response = admin_client.post(f'/api/decisions/{older}/status', json={'status': 'accepted'})
        assert response.status_code == 200, response.get_json()
        assert _entries(older)[-1].change_reason.startswith(lifecycle.LEGACY_SUPERSEDED_NOTE)

    def test_web_undo_says_there_is_no_link(self, admin_client):
        older, _ = self._stuck(admin_client)
        response = admin_client.post(f'/api/decisions/{older}/undo-supersede', json={})
        assert response.status_code == 409
        assert response.get_json()['code'] == 'not_superseded'
        assert 'without a link' in response.get_json()['error']

    def test_another_decision_may_supersede_it(self, admin_client):
        older, _ = self._stuck(admin_client)
        third = _create(admin_client, title='Third')['id']
        with patch(WEB_EMAIL):
            _link(admin_client, third, older)
        rules = admin_client.get(f'/api/decisions/{older}/status-rules').get_json()
        assert [entry['id'] for entry in rules['superseded_by']] == [third]

    def test_restore_counting_ignores_it(self, session, sample_tenant, sample_user):
        """Removing the only live link restores the target even if a deleted decision's link remains."""
        make = lambda title: lifecycle.create_decision(  # noqa: E731
            domain=sample_tenant.domain, tenant_id=sample_tenant.id, title=title, actor=sample_user,
            channel='web', allow_duplicate=True).decision
        older, gone, live = make('Older'), make('Gone'), make('Live')
        db.session.commit()
        lifecycle.change_status(older, 'accepted', actor=sample_user, channel='web')
        sync_decision_relationships(gone, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                    actor=sample_user, channel='web')
        db.session.commit()
        gone.deleted_at = datetime.now(timezone.utc)
        # A second link, as data from before the guard against two can hold
        db.session.add(DecisionRelationship(tenant_id=sample_tenant.id, source_decision_id=live.id,
                                            target_decision_id=older.id, relationship_type='supersedes',
                                            target_previous_status='accepted'))
        db.session.commit()
        link = lifecycle.find_relationship(live, older, 'supersedes')
        outcome = lifecycle.remove_relationship(link, actor=sample_user, channel='web')
        db.session.commit()
        assert outcome.target_restored and older.status == 'accepted'

    def test_organisation_delete_and_restore(self, admin_client, master_client, test_tenant):
        """Links between decisions deleted with the organisation come back; a link of a
        decision deleted on its own before this release whose target moved on does not."""
        older = _create(admin_client, title='Older')['id']
        newer = _create(admin_client, title='Newer')['id']
        stale_target = _create(admin_client, title='Stale target')['id']
        stale_source = _create(admin_client, title='Stale source')['id']
        with patch(WEB_EMAIL):
            _link(admin_client, newer, older)
            _link(admin_client, stale_source, stale_target)
        _deleted_before_this_release(stale_source)
        with patch(WEB_EMAIL):
            assert admin_client.post(f'/api/decisions/{stale_target}/status',
                                     json={'status': 'accepted'}).status_code == 200

        response = master_client.delete(f'/api/tenants/{test_tenant.domain}', json={'confirm_delete': True})
        assert response.status_code == 200, response.get_json()
        response = master_client.post(f'/api/tenants/{test_tenant.domain}/restore')
        assert response.status_code == 200, response.get_json()

        assert _decision(older).status == 'superseded'
        assert [l.source_decision_id for l in lifecycle.active_supersedes_links(_decision(older))] == [newer]
        # The stale link is removed; its target keeps the status it has
        assert _decision(stale_target).status == 'accepted'
        assert lifecycle.find_relationship(_decision(stale_source), _decision(stale_target), 'supersedes') is None
        entry = _entries(stale_source)[-1]
        assert (entry.event_type, entry.channel) == ('relationship_changed', 'system')
        assert lifecycle.RESTORED_LINK_DROPPED_NOTE in entry.change_reason


# ---------------------------------------------------------------------------
# 4. Undo gives back exactly what was recorded
# ---------------------------------------------------------------------------

class TestUndoRestoresWhatWasRecorded:

    def test_legacy_superseded_stays_superseded(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        _legacy(older)
        with patch(WEB_EMAIL):
            _link(admin_client, newer, older)
        assert _decision(older).status == 'superseded'
        with patch(WEB_EMAIL) as email:
            response = admin_client.post(f'/api/decisions/{older}/undo-supersede', json={'note': 'Wrong link'})
        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        assert body['restored_status'] == 'superseded'
        assert 'stays superseded' in body['message']
        assert _decision(older).status == 'superseded'
        entry = _entries(older)[-1]
        assert (entry.event_type, entry.previous_status, entry.new_status) == (
            'supersede_undone', 'superseded', 'superseded')
        assert lifecycle.LEGACY_SUPERSEDED_KEPT in entry.change_reason
        assert entry.change_reason.endswith(': Wrong link')
        email.assert_not_called()  # the status did not change
        rules = admin_client.get(f'/api/decisions/{older}/status-rules').get_json()
        assert rules['superseded_without_link'] is True

    def test_unrecorded_previous_status_falls_back_to_accepted_and_says_so(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        with patch(WEB_EMAIL):
            _link(admin_client, newer, older)
        link = lifecycle.active_supersedes_links(_decision(older))[0]
        link.target_previous_status = None
        db.session.commit()
        with patch(WEB_EMAIL):
            response = admin_client.post(f'/api/decisions/{older}/undo-supersede', json={})
        assert response.get_json()['restored_status'] == 'accepted'
        entry = _entries(older)[-1]
        assert lifecycle.PREVIOUS_STATUS_UNRECORDED in entry.change_reason
        assert entry.change_reason.startswith(lifecycle.SUPERSEDE_UNDONE_REASON_PREFIX)

    def test_recorded_status_comes_back(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        with patch(WEB_EMAIL):
            admin_client.post(f'/api/decisions/{older}/status', json={'status': 'archived'})
            _link(admin_client, newer, older)
            response = admin_client.post(f'/api/decisions/{older}/undo-supersede', json={})
        assert response.get_json()['restored_status'] == 'archived'
        entry = _entries(older)[-1]
        assert lifecycle.PREVIOUS_STATUS_UNRECORDED not in entry.change_reason
        assert lifecycle.LEGACY_SUPERSEDED_KEPT not in entry.change_reason


# ---------------------------------------------------------------------------
# 5. and 6. Locks and the idempotency key race
# ---------------------------------------------------------------------------

class TestLocks:

    def test_lock_statements(self, session, sample_tenant):
        tenant_sql = str(lifecycle.tenant_lock_query(sample_tenant.id).statement.compile(
            dialect=postgresql.dialect()))
        assert tenant_sql.endswith('FOR NO KEY UPDATE')
        decision_sql = str(decision_lock_query(1).statement.compile(dialect=postgresql.dialect()))
        assert decision_sql.endswith('FOR UPDATE') and 'NO KEY' not in decision_sql

    def _two(self, tenant, user):
        make = lambda title: lifecycle.create_decision(  # noqa: E731
            domain=tenant.domain, tenant_id=tenant.id, title=title, actor=user, channel='web',
            allow_duplicate=True).decision
        older, newer = make('Older'), make('Newer')
        db.session.commit()
        return older, newer

    def test_change_status_locks_the_decision(self, session, sample_tenant, sample_user):
        older, _ = self._two(sample_tenant, sample_user)
        with patch.object(lifecycle, 'lock_decisions', wraps=lifecycle.lock_decisions) as lock:
            lifecycle.change_status(older, 'accepted', actor=sample_user, channel='web')
        lock.assert_called_once_with([older])

    def test_supersede_and_unlink_lock_the_target(self, session, sample_tenant, sample_user):
        import models
        older, newer = self._two(sample_tenant, sample_user)
        with patch.object(models, 'lock_decisions', wraps=models.lock_decisions) as lock:
            sync_decision_relationships(newer, [{'relationship_type': 'supersedes',
                                                 'target_decision_id': older.id}],
                                        actor=sample_user, channel='web')
        assert lock.call_args.args[0] == [older]
        db.session.commit()
        link = lifecycle.find_relationship(newer, older, 'supersedes')
        with patch.object(lifecycle, 'lock_decisions', wraps=lifecycle.lock_decisions) as lock:
            lifecycle.remove_relationship(link, actor=sample_user, channel='web')
        lock.assert_called_once_with([older])

    def test_lock_order_organisation_then_decisions(self, session, sample_tenant, sample_user):
        """Creating with a supersedes link takes the organisation lock before the decision lock."""
        import models
        older, _ = self._two(sample_tenant, sample_user)
        order = []
        real_tenant, real_decisions = lifecycle._lock_tenant, models.lock_decisions
        with patch.object(lifecycle, '_lock_tenant', side_effect=lambda t: (order.append('tenant'),
                                                                            real_tenant(t))), \
                patch.object(models, 'lock_decisions', side_effect=lambda d: (order.append('decisions'),
                                                                              real_decisions(d))):
            created = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                                title='Newest', actor=sample_user, channel='web').decision
            sync_decision_relationships(created, [{'relationship_type': 'supersedes',
                                                   'target_decision_id': older.id}],
                                        actor=sample_user, channel='web')
        assert order == ['tenant', 'decisions']

    def test_lost_idempotency_race_returns_the_first_decision(self, session, sample_tenant, sample_user):
        """Where the organisation lock does nothing, the unique index stops a second insert
        with the same key; the create returns the first decision instead of failing."""
        first = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                          title='Keyed', actor=sample_user, channel='mcp',
                                          idempotency_key='same-key').decision
        db.session.commit()
        real_find = lifecycle._find_by_idempotency_key
        calls = []

        def miss_once(tenant_id, key):
            calls.append(key)
            return None if len(calls) == 1 else real_find(tenant_id, key)

        with patch.object(lifecycle, '_find_by_idempotency_key', side_effect=miss_once):
            outcome = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                                title='Keyed again', actor=sample_user, channel='mcp',
                                                idempotency_key='same-key')
        assert (outcome.created, outcome.decision.id) == (False, first.id)
        db.session.commit()
        assert ArchitectureDecision.query.filter_by(tenant_id=sample_tenant.id).count() == 1


# ---------------------------------------------------------------------------
# 7. One notification per status change, whatever caused it (web)
# ---------------------------------------------------------------------------

class TestOneNotificationPerStatusChange:

    def _notified(self, email):
        return [call.args[1].id for call in email.call_args_list if call.args[4] is True]

    def test_superseded_through_the_edit_form(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        with patch(WEB_EMAIL) as email:
            _link(admin_client, newer, older, note='Replaced')
        assert self._notified(email) == [older]

    def test_superseded_at_creation(self, admin_client):
        older = _create(admin_client, title='A')['id']
        with patch(WEB_EMAIL) as email:
            _create(admin_client, title='B', relationships=[
                {'relationship_type': 'supersedes', 'target_decision_id': older}])
        assert self._notified(email) == [older]

    def test_link_removed_in_the_edit_form(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        with patch(WEB_EMAIL):
            _link(admin_client, newer, older)
        with patch(WEB_EMAIL) as email:
            response = admin_client.put(f'/api/decisions/{newer}', json={'relationships': []})
        assert response.status_code == 200
        assert self._notified(email) == [older]

    def test_web_undo(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        with patch(WEB_EMAIL):
            _link(admin_client, newer, older)
        with patch(WEB_EMAIL) as email:
            admin_client.post(f'/api/decisions/{older}/undo-supersede', json={})
        assert self._notified(email) == [older]

    def test_superseding_decision_deleted(self, admin_client):
        older = _create(admin_client, title='A')['id']
        newer = _create(admin_client, title='B')['id']
        with patch(WEB_EMAIL):
            _link(admin_client, newer, older)
        with patch(WEB_EMAIL) as email:
            assert admin_client.delete(f'/api/decisions/{newer}').status_code == 200
        assert self._notified(email) == [older]
        assert _decision(older).status == 'proposed'

    def test_direct_change(self, admin_client):
        older = _create(admin_client, title='A')['id']
        with patch(WEB_EMAIL) as email:
            admin_client.post(f'/api/decisions/{older}/status', json={'status': 'accepted', 'note': 'Agreed'})
        assert self._notified(email) == [older]
        assert email.call_args.args[3] == 'Agreed'

    def test_refused_change_queues_nothing(self, admin_client, test_tenant):
        older = _create(admin_client, title='A')['id']
        _settings(test_tenant, status_change_note_required=True)
        with patch(WEB_EMAIL) as email:
            assert admin_client.post(f'/api/decisions/{older}/status',
                                     json={'status': 'accepted'}).status_code == 400
            assert admin_client.post(f'/api/decisions/{older}/status',
                                     json={'status': 'archived', 'note': 'Retired'}).status_code == 200
        assert self._notified(email) == [older]
        assert lifecycle.take_status_changes() == []

    def test_rollback_empties_the_queue(self, session, sample_tenant, sample_user):
        decision = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                             title='Q', actor=sample_user, channel='web').decision
        db.session.commit()
        lifecycle.change_status(decision, 'accepted', actor=sample_user, channel='web')
        db.session.rollback()
        assert lifecycle.take_status_changes() == []


# ---------------------------------------------------------------------------
# 10. Another organisation's decision; the note before the same-status no-op
# ---------------------------------------------------------------------------

def _foreign_superseded():
    other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
    db.session.add(other)
    db.session.commit()
    older = ArchitectureDecision(title='Foreign A', context='', decision='', consequences='',
                                 status='superseded', domain='other.org', tenant_id=other.id, decision_number=1)
    newer = ArchitectureDecision(title='Foreign B', context='', decision='', consequences='',
                                 status='proposed', domain='other.org', tenant_id=other.id, decision_number=2)
    db.session.add_all([older, newer])
    db.session.commit()
    db.session.add(DecisionRelationship(tenant_id=other.id, source_decision_id=newer.id,
                                        target_decision_id=older.id, relationship_type='supersedes',
                                        target_previous_status='accepted'))
    db.session.commit()
    return older


class TestAnotherOrganisation:

    def test_status_rules_404(self, user_client):
        older = _foreign_superseded()
        assert user_client.get(f'/api/decisions/{older.id}/status-rules').status_code == 404

    def test_undo_supersede_404_and_nothing_changes(self, user_client):
        older = _foreign_superseded()
        assert user_client.post(f'/api/decisions/{older.id}/undo-supersede', json={}).status_code == 404
        assert _decision(older.id).status == 'superseded'
        assert len(lifecycle.active_supersedes_links(_decision(older.id))) == 1


class TestNoteBeforeNoOp:

    def test_web_too_long_note_is_refused_even_for_the_same_status(self, user_client):
        created = _create(user_client)
        response = user_client.post(f"/api/decisions/{created['id']}/status",
                                    json={'status': 'proposed', 'note': 'x' * 501})
        assert response.status_code == 400 and response.get_json()['code'] == 'note_too_long'

    def test_lifecycle_too_long_note_is_refused_even_for_the_same_status(self, session, sample_tenant,
                                                                          sample_user):
        decision = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                             title='N', actor=sample_user, channel='web').decision
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, 'proposed', actor=sample_user, channel='web', note='x' * 501)
        assert refused.value.code == LifecycleError.NOTE_TOO_LONG

    def test_same_status_with_a_valid_note_is_a_no_op(self, user_client):
        created = _create(user_client)
        response = user_client.post(f"/api/decisions/{created['id']}/status",
                                    json={'status': 'proposed', 'note': 'x' * 500})
        assert response.status_code == 200 and response.get_json()['changed'] is False
