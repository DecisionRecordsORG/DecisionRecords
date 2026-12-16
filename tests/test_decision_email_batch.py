"""
How the emails about one decision event are sent (notifications.send_batch,
DecisionMailer, deliver_decision_emails).

- One SMTP connection per batch: connect, STARTTLS and sign in once, then
  every message on it.
- A failed connect or sign-in stops the batch at once; one log line with the
  count not sent and no addresses.
- A message the server refuses (one bad address, a 5xx for one recipient) is
  skipped; the others are sent.
- A connection dropped mid-batch is reopened once; a second drop stops it.
- A time budget per batch; what is left is not sent, and that is logged.
- One sending thread per process with a bounded queue: one batch at a time,
  a full queue drops the batch with a log line, and handing a batch over never
  waits for the mail server.

A fake SMTP class stands in for smtplib. Nothing is sent.
"""
import smtplib
import threading
import time
from unittest.mock import patch

import pytest

import notifications
from notifications import DecisionMailer, SmtpSettings, send_batch


SETTINGS = SmtpSettings('smtp.example.test', 587, True, 'mailer', 'pw', 'noreply@example.test', 'Decision Records')


def batch(count):
    return [(f'member{number}@acme.test', f'Subject {number}', '<p>x</p>', 'x') for number in range(count)]


class FakeSMTP:
    """Records connections and messages; behaviour is set on the class per test."""
    instances = []
    fail_connect = False
    fail_login = False
    refuse = set()             # addresses the server refuses
    drop_after = None          # drop the connection after this many messages on one connection
    drop_every_connection = False
    on_send = None             # called with the address before each send

    def __init__(self, host, port, timeout=None):
        if FakeSMTP.fail_connect:
            raise OSError('connection refused')
        self.host, self.port, self.timeout = host, port, timeout
        self.started_tls = self.logged_in = self.closed = False
        self.sent = []
        FakeSMTP.instances.append(self)

    def starttls(self):
        self.started_tls = True

    def login(self, username, password):
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b'authentication failed')
        self.logged_in = True

    def sendmail(self, sender, to, message):
        if FakeSMTP.on_send:
            FakeSMTP.on_send(to)
        if FakeSMTP.drop_after is not None and len(self.sent) >= FakeSMTP.drop_after:
            if FakeSMTP.drop_every_connection or len(FakeSMTP.instances) == 1:
                raise smtplib.SMTPServerDisconnected('Connection unexpectedly closed')
        if to in FakeSMTP.refuse:
            raise smtplib.SMTPRecipientsRefused({to: (550, b'No such user')})
        self.sent.append(to)
        return {}

    def quit(self):
        self.closed = True

    @classmethod
    def all_sent(cls):
        return [address for instance in cls.instances for address in instance.sent]


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_connect = FakeSMTP.fail_login = False
    FakeSMTP.refuse = set()
    FakeSMTP.drop_after = None
    FakeSMTP.drop_every_connection = False
    FakeSMTP.on_send = None
    monkeypatch.setattr('smtplib.SMTP', FakeSMTP)
    monkeypatch.setattr('smtplib.SMTP_SSL', FakeSMTP)
    return FakeSMTP


def log_lines(caplog):
    return [record.getMessage() for record in caplog.records if record.name == 'notifications']


class TestOneConnection:

    def test_every_message_goes_over_one_connection_signed_in_once(self):
        assert send_batch(SETTINGS, batch(25)) == 25
        [connection] = FakeSMTP.instances
        assert connection.started_tls and connection.logged_in and connection.closed
        assert connection.timeout == notifications.SMTP_TIMEOUT_SECONDS
        assert connection.sent == [f'member{number}@acme.test' for number in range(25)]

    def test_the_count_is_logged_without_addresses(self, caplog):
        with caplog.at_level('INFO', logger='notifications'):
            send_batch(SETTINGS, batch(3))
        assert 'Decision emails: 3 of 3 sent' in log_lines(caplog)
        assert not any('@' in line for line in log_lines(caplog))

    def test_an_empty_batch_opens_no_connection(self):
        assert send_batch(SETTINGS, []) == 0
        assert FakeSMTP.instances == []


class TestConnectionFailures:

    @pytest.mark.parametrize('failure', ['fail_connect', 'fail_login'])
    def test_a_failed_connect_or_sign_in_stops_at_once(self, caplog, failure):
        setattr(FakeSMTP, failure, True)
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(30)) == 0
        assert FakeSMTP.all_sent() == []
        assert len(FakeSMTP.instances) <= 1  # tried once, not once per member
        [line] = log_lines(caplog)
        assert 'could not connect or sign in' in line and '30 not sent' in line
        assert '@' not in line

    def test_a_dropped_connection_is_reopened_once(self, caplog):
        FakeSMTP.drop_after = 4
        assert send_batch(SETTINGS, batch(10)) == 10
        assert len(FakeSMTP.instances) == 2
        assert FakeSMTP.all_sent() == [f'member{number}@acme.test' for number in range(10)]

    def test_a_second_drop_stops_the_batch(self, caplog):
        FakeSMTP.drop_after = 3
        FakeSMTP.drop_every_connection = True
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(10)) == 6
        assert len(FakeSMTP.instances) == 2
        [line] = log_lines(caplog)
        assert 'dropped the connection again' in line and '4 not sent' in line and '@' not in line

    def test_a_failed_reconnect_stops_the_batch(self, caplog):
        FakeSMTP.drop_after = 2

        def refuse_new_connections(to):
            if len(FakeSMTP.instances[0].sent) >= 2:
                FakeSMTP.fail_connect = True
        FakeSMTP.on_send = refuse_new_connections
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(5)) == 2
        [line] = log_lines(caplog)
        assert 'reconnecting to the mail server failed' in line and '3 not sent' in line


class TestRefusedRecipients:

    def test_a_refused_address_does_not_stop_the_others(self, caplog):
        FakeSMTP.refuse = {'member1@acme.test', 'member3@acme.test'}
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(5)) == 3
        assert FakeSMTP.all_sent() == ['member0@acme.test', 'member2@acme.test', 'member4@acme.test']
        assert len(FakeSMTP.instances) == 1
        assert 'Decision emails: 3 of 5 sent, 2 refused by the mail server' in log_lines(caplog)

    def test_a_5xx_for_one_message_does_not_stop_the_others(self):
        def reject_one(to):
            if to == 'member0@acme.test':
                raise smtplib.SMTPDataError(554, b'Message rejected')
        FakeSMTP.on_send = reject_one
        assert send_batch(SETTINGS, batch(3)) == 2


class TestTimeBudget:

    def test_after_the_budget_the_rest_is_not_sent(self, caplog):
        now = [0.0]

        def clock():
            return now[0]

        def slow(to):
            now[0] += 10  # each message takes ten seconds
        FakeSMTP.on_send = slow
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(20), budget_seconds=60, clock=clock) == 7
        [line] = log_lines(caplog)
        assert 'longer than 60 seconds' in line and '13 not sent' in line and '@' not in line

    def test_the_default_budget_is_sixty_seconds(self):
        assert notifications.DECISION_EMAIL_BATCH_SECONDS == 60


class TestMailer:

    def test_batches_are_sent_one_at_a_time(self):
        active, most = [0], [0]
        lock = threading.Lock()

        def sender(settings, messages):
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])
            time.sleep(0.02)
            with lock:
                active[0] -= 1

        mailer = DecisionMailer(queue_size=10, sender=sender)
        for _ in range(5):
            assert mailer.submit(SETTINGS, batch(2)) is True
        assert mailer.wait_until_idle(5)
        assert most[0] == 1

    def test_handing_over_never_waits_for_the_mail_server(self):
        release = threading.Event()
        mailer = DecisionMailer(queue_size=10, sender=lambda settings, messages: release.wait(5))
        started = time.monotonic()
        for _ in range(3):
            mailer.submit(SETTINGS, batch(100))
        assert time.monotonic() - started < 0.5
        release.set()
        assert mailer.wait_until_idle(5)

    def test_a_full_queue_drops_the_batch_with_a_log_line(self, caplog):
        release = threading.Event()
        started = threading.Event()

        def sender(settings, messages):
            started.set()
            release.wait(5)

        mailer = DecisionMailer(queue_size=1, sender=sender)
        with caplog.at_level('INFO', logger='notifications'):
            assert mailer.submit(SETTINGS, batch(1)) is True   # taken by the worker
            assert started.wait(5)
            assert mailer.submit(SETTINGS, batch(1)) is True   # waits in the queue
            assert mailer.submit(SETTINGS, batch(7)) is False  # queue full: dropped, at once
        release.set()
        assert mailer.wait_until_idle(5)
        assert any('Decision emails dropped' in line and '7 not sent' in line for line in log_lines(caplog))
        assert not any('@' in line for line in log_lines(caplog))

    def test_the_real_mailer_sends_over_one_connection(self):
        mailer = DecisionMailer(queue_size=5)
        mailer.submit(SETTINGS, batch(4))
        assert mailer.wait_until_idle(5)
        [connection] = FakeSMTP.instances
        assert len(connection.sent) == 4

    def test_a_forked_process_starts_its_own_worker(self, monkeypatch):
        mailer = DecisionMailer(queue_size=5, sender=lambda settings, messages: None)
        mailer.submit(SETTINGS, batch(1))
        assert mailer.wait_until_idle(5)
        first = mailer._thread
        import os
        monkeypatch.setattr(os, 'getpid', lambda: -1)
        mailer.submit(SETTINGS, batch(1))
        assert mailer.wait_until_idle(5)
        assert mailer._thread is not first


class TestDeliver:

    def test_the_login_is_read_in_the_caller_and_the_batch_queued(self):
        from models import EmailConfig
        config = EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                             smtp_username='mailer', smtp_password='stored', from_email='noreply@example.test',
                             from_name='Decision Records', use_tls=True, enabled=True)
        with patch('crypto.decrypt_password', return_value='pw'), \
                patch.object(notifications.DECISION_MAILER, 'submit') as submit:
            notifications.deliver_decision_emails(config, batch(2))
        settings, messages = submit.call_args.args
        assert (settings.server, settings.password) == ('smtp.example.test', 'pw')
        assert len(messages) == 2

    def test_unusable_settings_queue_nothing(self, caplog):
        from models import EmailConfig
        config = EmailConfig(domain='system', smtp_server='s', smtp_port=587, smtp_username='u',
                             smtp_password='p', from_email='f@example.test', enabled=False)
        with caplog.at_level('INFO', logger='notifications'), \
                patch.object(notifications.DECISION_MAILER, 'submit') as submit:
            notifications.deliver_decision_emails(config, batch(2))
        submit.assert_not_called()
        assert any('2 not sent' in line for line in log_lines(caplog))
