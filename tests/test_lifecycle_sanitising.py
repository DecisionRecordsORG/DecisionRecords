"""
`decision_lifecycle.edit_decision` sanitises the title and the three texts
itself, as `create_decision` does, so no channel can store markup.

Sanitising is idempotent, so text a caller already sanitised (the web route
does) is stored unchanged: `&amp;` does not become `&amp;amp;`, and a save of
unchanged text is no change (no history entry, no "edited" email).
"""
import re
import sys

import pytest

import decision_lifecycle as lifecycle
from models import db, ArchitectureDecision, DecisionHistory
from tests.test_api_integration import api_app, test_tenant, test_user, user_client  # noqa: F401  (fixtures)
from security import ALLOWED_TAGS

TAG_NAME = re.compile(r'</?([a-zA-Z][a-zA-Z0-9]*)')
CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')

SAMPLES = [
    'R&D',
    '&amp;',
    'R&amp;D',
    '&lt;b&gt;',
    '&amp;lt;',
    'x < 5 and y > 2',
    '"quoted" and \'single\'',
    '&#39;q&#39; &quot;dq&quot; &copy; &nbsp;',
    '<b>bold</b> <i>it</i> <u>u</u> <strong>s</strong> <em>e</em> <code>c</code> <pre>p</pre>',
    '<p>para</p><br><ul><li>one</li></ul><ol><li>two</li></ol>',
    '<a href="https://example.com" title="t">link</a>',
    '<a href="javascript:alert(1)" onclick="x()">bad link</a>',
    '<script>alert(1)</script>after',
    '<img src=x onerror=alert(1)>image',
    '<!-- a comment -->text',
    '  surrounding space  ',
    'a&b;c',
    '',
]


class TestSanitisingIsIdempotent:

    @pytest.mark.parametrize('text', SAMPLES)
    def test_text_sanitised_twice_is_sanitised_once(self, text):
        once = lifecycle.sanitise_text(text)
        assert lifecycle.sanitise_text(once) == once

    @pytest.mark.parametrize('text', SAMPLES)
    def test_title_sanitised_twice_is_sanitised_once(self, text):
        once = lifecycle.sanitise_title(text)
        assert lifecycle.sanitise_title(once) == once

    def test_entities_are_not_escaped_again(self):
        assert lifecycle.sanitise_text('R&D') == 'R&amp;D'
        assert lifecycle.sanitise_text('&amp;') == '&amp;'
        assert lifecycle.sanitise_text('&lt;b&gt;') == '&lt;b&gt;'
        assert lifecycle.sanitise_title('R&amp;D') == 'R&amp;D'

    def test_allowed_tags_are_kept_in_texts_and_removed_from_titles(self):
        assert lifecycle.sanitise_text('<b>bold</b> & <script>x</script>') == '<b>bold</b> &amp; x'
        assert lifecycle.sanitise_title('<b>bold</b> & <script>x</script>') == 'bold &amp; x'
        assert lifecycle.sanitise_text('<a href="https://e.com" onclick="x()">l</a>') == '<a href="https://e.com">l</a>'

    @pytest.mark.parametrize('tail', ['&D', ' <b>&', '&amp;', '<', 'R&D <i>x</i>'])
    def test_idempotent_at_the_length_limit(self, tail):
        title = 'x' * (lifecycle.TITLE_MAX_LENGTH - 2) + tail
        once = lifecycle.sanitise_title(title)
        assert len(once) <= lifecycle.TITLE_MAX_LENGTH
        assert lifecycle.sanitise_title(once) == once
        text = 'y' * (lifecycle.TEXT_MAX_LENGTH - 2) + tail
        once = lifecycle.sanitise_text(text)
        assert len(once) <= lifecycle.TEXT_MAX_LENGTH
        assert lifecycle.sanitise_text(once) == once


    def test_idempotent_on_random_markup_at_any_length_limit(self):
        """security.sanitize_string, which both sanitisers use: random markup, random limits."""
        import random
        from security import sanitize_string
        tokens = ['&', '<b>', '</b>', '<i>', 'x', ' ', '&amp;', '<', '>', '<a href="https://e.com">', '</a>',
                  '<script>', '&lt;', 'é', '<p>', '<br>', '<ul><li>', '&#39;', '"', '<!-- c -->', '&copy;',
                  '\x0c', '\x0b', '\x00', '\t', '\n', '<pre>', '<table>', '<v>', '<!>', '<b><i><u>' * 4,
                  '<ol><li><code>' * 3, '<em><strong>' * 5]
        rnd = random.Random(2026)
        for _ in range(3000):
            text = ''.join(rnd.choice(tokens) for _ in range(rnd.randint(0, 30)))
            limit = rnd.randint(1, 120)
            for html in (True, False):
                once = sanitize_string(text, max_length=limit, allow_html=html, strip_all_tags=not html)
                assert len(once) <= limit, (text, limit, html)
                again = sanitize_string(once, max_length=limit, allow_html=html, strip_all_tags=not html)
                assert again == once, (text, limit, html)
                assert set(TAG_NAME.findall(once)) <= (set(ALLOWED_TAGS) if html else set()), (text, once)
                assert not CONTROL.search(once), (text, once)

    @pytest.mark.parametrize('text, limit, prefix', [
        ('<b>x' * 3000 + 'y' * 5000, 10000, '<b>x<b>x'),
        ('<b>' * 5000 + 'x' * 20000, 10000, '<b><b><b>'),
        ('<b>' * 5000 + 'x' * 20000, 50000, '<b><b><b>'),
        ('<ul><li>a' * 3000, 10000, '<ul><li>a<ul>'),
    ], ids=['b-x-3000', 'b-5000-limit-10000', 'b-5000-limit-50000', 'nested-lists'])
    def test_many_open_tags_keep_as_much_as_fits(self, text, limit, prefix):
        from security import sanitize_string
        once = sanitize_string(text, max_length=limit, allow_html=True)
        assert once.startswith(prefix)
        # Close to the limit: the cut is the longest that fits with its closing tags
        assert limit * 0.9 <= len(once) <= limit
        assert sanitize_string(once, max_length=limit, allow_html=True) == once

    def test_a_long_text_with_many_open_tags_is_sanitised_in_bounded_time(self):
        import time
        text = '<b>x' * 50000  # 200,000 characters, 50,000 open tags
        started = time.monotonic()
        stored = lifecycle.sanitise_text(text)
        default = lifecycle.sanitize_text_field(text)
        elapsed = time.monotonic() - started
        assert len(stored) <= lifecycle.TEXT_MAX_LENGTH and stored.startswith('<b>x<b>x')
        assert len(default) <= 10000 and default.startswith('<b>x<b>x')
        assert elapsed < 60, elapsed

    @pytest.mark.parametrize('text', ['"\x0c<v><!>b', '\x0b<b>x', 'a\x00b\x1fc', '<pre><table>é', '<pre>\n\nx'])
    def test_control_characters_and_pre_newlines_are_stable(self, text):
        for sanitise in (lifecycle.sanitise_text, lifecycle.sanitise_title):
            once = sanitise(text)
            assert sanitise(once) == once, (text, once)
            assert not CONTROL.search(once)

    def test_tab_newline_and_carriage_return_are_kept(self):
        # (the HTML parser turns CRLF and CR line breaks into LF, as before)
        assert lifecycle.sanitise_text('a\tb\nc\r\nd') == 'a\tb\nc\nd'
        assert lifecycle.sanitise_title('a\tb\rc') == 'a\tb\nc'
        assert lifecycle.sanitise_text('"\x0c<v><!>b') == '"b'

    def test_a_cut_never_leaves_half_an_entity_or_tag(self):
        from security import sanitize_string
        assert sanitize_string('ab<', max_length=4, allow_html=False) == 'ab'      # 'ab&lt;' cut
        assert sanitize_string('a <b>bold</b>', max_length=6, allow_html=True) == 'a'  # '<b>b' would grow
        assert sanitize_string('a <b>bold</b>', max_length=12, allow_html=True) == 'a <b>bol</b>'


class TestEditSanitises:

    @pytest.mark.parametrize('channel', ['slack', 'teams', 'mcp', 'api', 'web'])
    def test_markup_given_by_any_channel_is_not_stored(self, session, sample_decision, sample_user, channel):
        outcome = lifecycle.edit_decision(sample_decision, {
            'title': '<script>x</script>R&D',
            'context': '<img src=x onerror=alert(1)><b>bold</b> & <i>it</i>',
            'decision': '<a href="javascript:alert(1)">l</a>',
            'consequences': 'a < b',
        }, actor=sample_user, channel=channel, note='because' if channel in ('mcp', 'api') else None)
        assert outcome.changed
        assert sample_decision.title == 'xR&amp;D'
        assert sample_decision.context == '<b>bold</b> &amp; <i>it</i>'
        assert 'javascript' not in sample_decision.decision
        assert sample_decision.consequences == 'a &lt; b'

    def test_text_already_sanitised_is_stored_as_given(self, session, sample_decision, sample_user):
        lifecycle.edit_decision(sample_decision, {'title': 'R&amp;D', 'context': '&lt;b&gt; <b>x</b>'},
                                actor=sample_user, channel='web')
        assert sample_decision.title == 'R&amp;D'
        assert sample_decision.context == '&lt;b&gt; <b>x</b>'

    @pytest.mark.parametrize('given', ['R&D', 'R&amp;D', '  R&D  '])
    def test_unchanged_text_in_either_form_is_no_change(self, session, sample_decision, sample_user, given):
        lifecycle.edit_decision(sample_decision, {'title': 'R&D', 'context': '<b>x</b> & y'},
                                actor=sample_user, channel='web')
        session.commit()
        entries = DecisionHistory.query.filter_by(decision_id=sample_decision.id).count()

        context = '<b>x</b> & y' if given != 'R&amp;D' else '<b>x</b> &amp; y'
        outcome = lifecycle.edit_decision(sample_decision, {'title': given, 'context': context},
                                          actor=sample_user, channel='slack')

        assert not outcome.changed
        assert DecisionHistory.query.filter_by(decision_id=sample_decision.id).count() == entries
        assert sample_decision.title == 'R&amp;D'

    def test_non_text_fields_are_passed_through(self, session, sample_decision, sample_user):
        outcome = lifecycle.edit_decision(sample_decision, {'decision_type': 'Policy'},
                                          actor=sample_user, channel='web')
        assert outcome.changed and sample_decision.decision_type == 'Policy'

    def test_create_and_edit_store_the_same_text(self, session, sample_tenant, sample_user, sample_decision):
        raw = {'title': '<b>R&D</b>', 'context': '<p>a & b</p><script>x</script>', 'decision': 'x > y',
               'consequences': '&amp;'}
        created = lifecycle.create_decision(domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                            actor=sample_user, channel='mcp', **raw).decision
        lifecycle.edit_decision(sample_decision, dict(raw), actor=sample_user, channel='mcp')
        for name in raw:
            assert getattr(created, name) == getattr(sample_decision, name), name


class TestWebRouteUnchangedSave:
    """The web form sends the text as typed (the stored escapes undone); saving it unchanged changes nothing."""

    @pytest.fixture
    def stored(self, api_app, test_tenant, test_user):
        decision = lifecycle.create_decision(
            domain=test_tenant.domain, tenant_id=test_tenant.id, actor=test_user, channel='web',
            title='R&D budget', context='<b>Cost</b> & risk, a < b', decision='&lt;b&gt; literal',
            consequences='x > y').decision
        db.session.commit()
        return decision

    @pytest.fixture
    def edited_emails(self, monkeypatch, api_app):
        calls = []
        monkeypatch.setattr(sys.modules['app'], 'notify_subscribers_decision_updated',
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        return calls

    def test_unchanged_save_writes_no_history_and_sends_no_email(self, stored, user_client, edited_emails):
        before = DecisionHistory.query.filter_by(decision_id=stored.id).count()
        # What the edit form sends back for the stored text (storedTextForEditing)
        response = user_client.put(f'/api/decisions/{stored.id}', json={
            'title': 'R&D budget', 'context': '<b>Cost</b> & risk, a < b', 'decision': '&lt;b&gt; literal',
            'consequences': 'x > y'})
        assert response.status_code == 200, response.get_data(as_text=True)
        assert DecisionHistory.query.filter_by(decision_id=stored.id).count() == before
        assert edited_emails == []

    def test_saving_the_stored_form_is_also_no_change(self, stored, user_client, edited_emails):
        before = DecisionHistory.query.filter_by(decision_id=stored.id).count()
        response = user_client.put(f'/api/decisions/{stored.id}', json={
            'title': stored.title, 'context': stored.context, 'decision': stored.decision,
            'consequences': stored.consequences})
        assert response.status_code == 200
        assert DecisionHistory.query.filter_by(decision_id=stored.id).count() == before
        assert edited_emails == []

    def test_a_real_change_is_stored_escaped_once_and_emailed(self, stored, user_client, edited_emails):
        response = user_client.put(f'/api/decisions/{stored.id}', json={'title': 'R&D budget & plan'})
        assert response.status_code == 200
        db.session.expire_all()
        assert db.session.get(ArchitectureDecision, stored.id).title == 'R&amp;D budget &amp; plan'
        assert response.get_json()['title'] == 'R&amp;D budget &amp; plan'
        assert len(edited_emails) == 1
