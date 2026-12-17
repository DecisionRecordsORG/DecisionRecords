"""
How the emails about one decision event are sent (notifications.send_batch,
DecisionMailer, deliver_decision_emails).

- One SMTP connection per batch: connect, STARTTLS and sign in once, then
  every message on it.
- A failed connect or sign-in stops the batch at once; one log line with the
  count not sent and no addresses.
- A message the server refuses for good (a 5xx for the recipient or for the
  message) is skipped; the others are sent.
- A refusal of the whole session (the sender refused, 421, a 4xx such as a
  rate limit) stops the batch; the rest is counted as not sent.
- The connection is closed however the batch ends.
- A connection dropped mid-batch is reopened once; a second drop stops it.
- A time budget per batch; what is left is not sent, and that is logged.
- One sending thread per process with a bounded queue: one batch at a time,
  a full queue drops the batch with a log line, and handing a batch over never
  waits for the mail server. stop() ends the thread.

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

    def close(self):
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


@pytest.fixture
def mailers():
    """Build DecisionMailers that are stopped after the test, so no idle thread is left."""
    made = []

    def make(**options):
        mailer = DecisionMailer(**options)
        made.append(mailer)
        return mailer
    yield make
    for mailer in made:
        assert mailer.stop(5)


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


class TestRefusedSession:
    """A refusal that is about the session, not about one message, stops the batch:
    every further message would be refused too (or would make a rate limit worse)."""

    @pytest.mark.parametrize('error', [
        smtplib.SMTPSenderRefused(550, b'Sender not allowed', 'noreply@example.test'),
        smtplib.SMTPSenderRefused(451, b'Try again later', 'noreply@example.test'),
        smtplib.SMTPDataError(421, b'Service not available, closing channel'),
        smtplib.SMTPDataError(450, b'Too many messages, slow down'),
        smtplib.SMTPDataError(451, b'Rate limit exceeded'),
        smtplib.SMTPDataError(452, b'Insufficient system storage'),
        smtplib.SMTPRecipientsRefused({'member2@acme.test': (421, b'Closing channel')}),
        smtplib.SMTPRecipientsRefused({'member2@acme.test': (450, b'Rate limited')}),
        smtplib.SMTPRecipientsRefused({'member2@acme.test': (452, b'Too many recipients')}),
        smtplib.SMTPResponseException(503, b'Bad sequence of commands'),
    ], ids=lambda error: f'{type(error).__name__}-{notifications._smtp_codes(error)}')
    def test_the_batch_stops_and_the_rest_is_counted_not_sent(self, caplog, error):
        def refuse_from_the_third(to):
            if to == 'member2@acme.test':
                raise error
        FakeSMTP.on_send = refuse_from_the_third
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(10)) == 2
        assert FakeSMTP.all_sent() == ['member0@acme.test', 'member1@acme.test']
        [connection] = FakeSMTP.instances   # no reconnect, no retry
        assert connection.closed
        [line] = log_lines(caplog)
        assert 'refused the session' in line and type(error).__name__ in line
        assert '2 sent, 0 refused, 8 not sent' in line
        assert '@' not in line

    def test_the_log_line_carries_the_code(self, caplog):
        def rate_limited(to):
            raise smtplib.SMTPDataError(451, b'Rate limit exceeded for member0@acme.test')
        FakeSMTP.on_send = rate_limited
        with caplog.at_level('INFO', logger='notifications'):
            assert send_batch(SETTINGS, batch(3)) == 0
        [line] = log_lines(caplog)
        assert 'SMTPDataError 451' in line and '3 not sent' in line and '@' not in line

    @pytest.mark.parametrize('error', [
        smtplib.SMTPRecipientsRefused({'member0@acme.test': (550, b'No such user')}),
        smtplib.SMTPRecipientsRefused({'member0@acme.test': (553, b'Mailbox name not allowed')}),
        smtplib.SMTPDataError(554, b'Message rejected'),
        smtplib.SMTPDataError(552, b'Message too large'),
    ], ids=lambda error: f'{type(error).__name__}-{notifications._smtp_codes(error)}')
    def test_a_5xx_for_one_recipient_or_message_is_skipped(self, error):
        def refuse_one(to):
            if to == 'member0@acme.test':
                raise error
        FakeSMTP.on_send = refuse_one
        assert send_batch(SETTINGS, batch(4)) == 3
        assert len(FakeSMTP.instances) == 1


class TestConnectionIsClosed:

    def test_closed_after_a_normal_batch(self):
        send_batch(SETTINGS, batch(2))
        assert all(connection.closed for connection in FakeSMTP.instances)

    def test_closed_when_something_unexpected_escapes(self):
        def broken(to):
            raise ValueError('a bug while sending')
        FakeSMTP.on_send = broken
        with pytest.raises(ValueError):
            send_batch(SETTINGS, batch(3))
        [connection] = FakeSMTP.instances
        assert connection.closed

    def test_the_dropped_connection_is_closed_before_reconnecting(self):
        FakeSMTP.drop_after = 2
        assert send_batch(SETTINGS, batch(4)) == 4
        assert [connection.closed for connection in FakeSMTP.instances] == [True, True]

    def test_a_failed_sign_in_closes_the_socket(self):
        FakeSMTP.fail_login = True
        assert send_batch(SETTINGS, batch(2)) == 0
        [connection] = FakeSMTP.instances
        assert connection.closed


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

    def test_batches_are_sent_one_at_a_time(self, mailers):
        active, most = [0], [0]
        lock = threading.Lock()

        def sender(settings, messages):
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])
            time.sleep(0.02)
            with lock:
                active[0] -= 1

        mailer = mailers(queue_size=10, sender=sender)
        for _ in range(5):
            assert mailer.submit(SETTINGS, batch(2)) is True
        assert mailer.wait_until_idle(5)
        assert most[0] == 1

    def test_handing_over_never_waits_for_the_mail_server(self, mailers):
        release = threading.Event()
        mailer = mailers(queue_size=10, sender=lambda settings, messages: release.wait(5))
        started = time.monotonic()
        for _ in range(3):
            mailer.submit(SETTINGS, batch(100))
        assert time.monotonic() - started < 0.5
        release.set()
        assert mailer.wait_until_idle(5)

    def test_a_full_queue_drops_the_batch_with_a_log_line(self, caplog, mailers):
        release = threading.Event()
        started = threading.Event()

        def sender(settings, messages):
            started.set()
            release.wait(5)

        mailer = mailers(queue_size=1, sender=sender)
        with caplog.at_level('INFO', logger='notifications'):
            assert mailer.submit(SETTINGS, batch(1)) is True   # taken by the worker
            assert started.wait(5)
            assert mailer.submit(SETTINGS, batch(1)) is True   # waits in the queue
            assert mailer.submit(SETTINGS, batch(7)) is False  # queue full: dropped, at once
        release.set()
        assert mailer.wait_until_idle(5)
        assert any('Decision emails dropped' in line and '7 not sent' in line for line in log_lines(caplog))
        assert not any('@' in line for line in log_lines(caplog))

    def test_the_real_mailer_sends_over_one_connection(self, mailers):
        mailer = mailers(queue_size=5)
        mailer.submit(SETTINGS, batch(4))
        assert mailer.wait_until_idle(5)
        [connection] = FakeSMTP.instances
        assert len(connection.sent) == 4

    def test_a_forked_process_starts_its_own_worker(self, monkeypatch):
        import threading
        raised = []
        monkeypatch.setattr(threading, 'excepthook', lambda args: raised.append(args.exc_value))
        mailer = DecisionMailer(queue_size=5, sender=lambda settings, messages: None)
        mailer.submit(SETTINGS, batch(1))
        assert mailer.wait_until_idle(5)
        first, parent_queue = mailer._thread, mailer._queue
        import os
        monkeypatch.setattr(os, 'getpid', lambda: -1)
        mailer.submit(SETTINGS, batch(1))
        assert mailer.wait_until_idle(5)
        second = mailer._thread
        assert second is not first and mailer._queue is not parent_queue
        assert mailer.stop(5) and not second.is_alive()
        # The "parent's" thread still waits on the parent's queue: end it as well
        parent_queue.put(notifications._STOP_WORKER)
        first.join(5)
        assert not first.is_alive()
        # Each thread called task_done() only on the queue it serves
        assert raised == []

    def test_stop_ends_the_thread_after_the_queued_batches(self):
        handled = []
        mailer = DecisionMailer(queue_size=5, sender=lambda settings, messages: handled.append(len(messages)))
        for count in (1, 2, 3):
            mailer.submit(SETTINGS, batch(count))
        thread = mailer._thread
        assert mailer.stop(5)
        assert not thread.is_alive()
        assert handled == [1, 2, 3]

    def test_stop_without_a_thread_and_a_submit_after_stop(self):
        handled = []
        mailer = DecisionMailer(queue_size=5, sender=lambda settings, messages: handled.append(1))
        assert mailer.stop(5)              # never started: nothing to stop
        mailer.submit(SETTINGS, batch(1))
        assert mailer.stop(5)
        mailer.submit(SETTINGS, batch(1))  # starts a new thread
        assert mailer.wait_until_idle(5)
        assert mailer.stop(5)
        assert handled == [1, 1]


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
