"""Record every email the app would send, without sending any.

Single emails go through notifications.send_email; the emails about a decision
go through notifications.deliver_decision_emails as one batch per event (sent by
a worker thread on one connection). capture_emails() replaces both and calls
`record(email_config, to_email, subject, html_content, text_content)` once per
email, at the moment the app hands it over.
"""
from contextlib import contextmanager
from unittest.mock import patch

import notifications


@contextmanager
def capture_emails(record):
    def batch(email_config, messages):
        for to_email, subject, html_content, text_content in messages:
            record(email_config, to_email, subject, html_content, text_content)

    with patch.object(notifications, 'send_email', side_effect=record) as single, \
            patch.object(notifications, 'deliver_decision_emails', side_effect=batch):
        yield single
