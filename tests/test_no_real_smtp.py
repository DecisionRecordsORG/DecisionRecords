"""
The guards in tests/conftest.py that keep every test away from a real mail server.

- `no_real_smtp`: smtplib.SMTP and smtplib.SMTP_SSL refuse the connection and
  the test fails at teardown, even when the code under test swallowed the error.
- `decision_mailer`: notifications.DECISION_MAILER is a DecisionMailer that only
  records batches, and it is stopped after the test.
"""
import smtplib

import pytest

import notifications
from notifications import SmtpSettings


SETTINGS = SmtpSettings('smtp.example.test', 587, True, 'mailer', 'pw', 'noreply@example.test', 'Decision Records')


class TestNoRealSmtp:

    @pytest.mark.parametrize('name', ['SMTP', 'SMTP_SSL'])
    def test_a_connection_is_refused_and_recorded(self, no_real_smtp, name):
        with pytest.raises(ConnectionRefusedError):
            getattr(smtplib, name)('smtp.example.test', 587)
        assert no_real_smtp.attempts == [name]
        no_real_smtp.attempts.clear()  # this test made the attempt on purpose

    def test_code_that_swallows_the_error_is_still_caught(self, no_real_smtp):
        """send_batch logs a failed connection and returns 0; the guard still saw it."""
        assert notifications.send_batch(SETTINGS, [('a@acme.test', 'S', '<p>x</p>', 'x')]) == 0
        assert no_real_smtp.attempts == ['SMTP']
        no_real_smtp.attempts.clear()

    def test_a_test_that_replaces_smtplib_is_not_guarded(self, no_real_smtp, monkeypatch):
        opened = []

        class Fake:
            def __init__(self, *args, **kwargs):
                opened.append(args)

            def starttls(self):
                pass

            def login(self, *args):
                pass

            def sendmail(self, *args):
                return {}

            def quit(self):
                pass

        monkeypatch.setattr(smtplib, 'SMTP', Fake)
        assert notifications.send_batch(SETTINGS, [('a@acme.test', 'S', '<p>x</p>', 'x')]) == 1
        assert opened and no_real_smtp.attempts == []

    @pytest.mark.real_smtp
    def test_the_marker_turns_the_guard_off(self):
        assert smtplib.SMTP.__name__ == 'SMTP' and isinstance(smtplib.SMTP, type)


class TestDecisionMailerInTests:

    def test_the_process_wide_mailer_only_records(self, decision_mailer):
        assert notifications.DECISION_MAILER is decision_mailer
        notifications.DECISION_MAILER.submit(SETTINGS, [('a@acme.test', 'S', '<p>x</p>', 'x')])
        assert decision_mailer.wait_until_idle(5)
        [(settings, messages)] = decision_mailer.batches
        assert settings is SETTINGS and [message[0] for message in messages] == ['a@acme.test']

    def test_each_test_gets_a_fresh_mailer(self, decision_mailer):
        assert decision_mailer.batches == []
