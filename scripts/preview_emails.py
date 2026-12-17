#!/usr/bin/env python3
"""Render every email the app sends, with invented data, to HTML files for review.

Uses the real builder functions in notifications.py on an in-memory SQLite
database. Sends nothing and needs no network. Writes one .html and one .txt
file per email and an index.html that shows each email at 640 px and at
phone width (375 px), plus a dark-mode rendering of two decision emails.

    python scripts/preview_emails.py               # writes to a new temporary folder
    python scripts/preview_emails.py --out DIR     # writes to DIR

Then open DIR/index.html in a browser. See docs/emails.md.
"""

from __future__ import annotations

import argparse
import html
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = 'https://decisions.example'

COOLANT_CONTEXT = (
    "Press line 3 has stopped four times since August because the coolant from our current supplier "
    "separates at the higher spindle speeds we now run for the new bracket order.\n\n"
    "Maintenance logged 31 hours of unplanned downtime in October alone. The supplier has offered a "
    "reformulated product, but it would not be qualified before the end of the first quarter, and the "
    "bracket contract carries a penalty for late delivery from February.\n\n"
    "Two alternative suppliers sent samples. Both passed the bench test; only one can deliver weekly to "
    "the Northfield site without a minimum order. The purchasing team checked both against the approved "
    "supplier list and the safety data sheets."
)
COOLANT_DECISION = (
    "Switch press line 3 to the semi-synthetic coolant from Calder Fluids from 6 January.\n"
    "Lines 1 and 2 stay on the current product until their next scheduled service, when the result on "
    "line 3 will be reviewed."
)
COOLANT_CONSEQUENCES = (
    "Coolant costs rise by about 7% per litre. The quality team must requalify the bracket finish, which "
    "takes one shift. Stores will hold two coolants for a period, so the drums need clear labels."
)
LIBRARY_CONTEXT = (
    "Visitor counts show the central library is busiest on Thursday evenings, when it closes at 17:00. "
    "Residents asked for later opening in the 2026 consultation."
)
LIBRARY_DECISION = "Open the central library until 20:00 on Thursdays for a twelve-month trial from April."
LIBRARY_CONSEQUENCES = (
    "Two additional staff hours each Thursday, met from the vacancy budget. The trial is reviewed by the "
    "Communities Committee after six months."
)


def _capture(notifications, call):
    sent = []

    def record(config, to, subject, html_content, text_content=None):
        sent.append((subject, html_content, text_content or ''))
        return True
    def batch(config, messages):  # the emails about a decision go out as one batch
        for to, subject, html_content, text_content in messages:
            record(config, to, subject, html_content, text_content)
    with patch.object(notifications, 'send_email', side_effect=record), \
            patch.object(notifications, 'deliver_decision_emails', side_effect=batch):
        call()
    return sent


def render(out_dir: Path) -> list:
    sys.path.insert(0, str(REPO_ROOT))
    os.environ['APP_BASE_URL'] = BASE
    os.environ.setdefault('DECISION_RECORDS_EDITION', 'community')

    from flask import Flask
    from models import (db, User, Subscription, Tenant, TenantMembership, TenantSettings, AuthConfig,
                        EmailConfig)
    import notifications
    import decision_lifecycle

    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///:memory:'
    app.config['SECRET_KEY'] = 'preview-only'
    db.init_app(app)

    emails = []  # (slug, heading, subject, html, text)
    with app.app_context():
        db.create_all()
        config = EmailConfig(domain='system', smtp_server='smtp.example', smtp_port=587, smtp_username='u',
                             smtp_password='p', from_email='noreply@decisions.example', enabled=True)
        northfield = Tenant(domain='northfield-components.example', name='Northfield Components')
        riverside = Tenant(domain='riverside-council.example', name='Riverside District Council')
        db.session.add_all([config, northfield, riverside])
        db.session.flush()
        db.session.add_all([
            TenantSettings(tenant_id=northfield.id, decision_template_id='controlled_change'),
            TenantSettings(tenant_id=riverside.id, decision_template_id='governance'),
            AuthConfig(domain=northfield.domain, tenant_prefix='NFC'),
            AuthConfig(domain=riverside.domain, tenant_prefix='RDC'),
        ])

        nothing = dict(notify_on_create=False, notify_on_update=False, notify_on_status_change=False)

        def person(email, name, **subscription):
            # Without a saved choice a member gets the default emails; the people
            # who act here choose none, so each email goes to one reader
            domain = email.split('@')[1]
            user = User(email=email, sso_domain=domain, auth_type='local')
            user.set_name(full_name=name)
            db.session.add(user)
            db.session.flush()
            # Decision emails go to the members of the decision's organisation
            tenant = northfield if domain == northfield.domain else riverside
            db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id))
            db.session.add(Subscription(user_id=user.id, **(subscription or nothing)))
            return user

        everything = dict(notify_on_create=True, notify_on_update=True, notify_on_status_change=True)
        priya = person('priya.raman@northfield-components.example', 'Priya Raman')
        tomas = person('tomas.lind@northfield-components.example', 'Tomas Lind')
        person('ada.okafor@northfield-components.example', 'Ada Okafor', **everything)
        gareth = person('gareth.hughes@riverside-council.example', 'Gareth Hughes')
        ana = person('ana.ferreira@riverside-council.example', 'Ana Ferreira')
        person('mina.shah@riverside-council.example', 'Mina Shah', **everything)

        db.session.commit()
        # Decisions are created and edited through decision_lifecycle, as in every channel
        coolant = decision_lifecycle.create_decision(
            domain=northfield.domain, tenant_id=northfield.id, actor=tomas, channel='web',
            title='Switch the coolant supplier for press line 3', context=COOLANT_CONTEXT[:200],
            decision=COOLANT_DECISION, consequences=COOLANT_CONSEQUENCES,
            decision_type='Supplier or material change',
            created_at=datetime(2026, 12, 2, 8, 15)).decision
        library = decision_lifecycle.create_decision(
            domain=riverside.domain, tenant_id=riverside.id, actor=gareth, channel='web',
            title='Extend central library opening hours on Thursdays', context=LIBRARY_CONTEXT,
            decision=LIBRARY_DECISION, consequences=LIBRARY_CONSEQUENCES, decision_type='Service change',
            created_at=datetime(2026, 12, 15, 10, 4)).decision
        db.session.commit()
        reason = 'Calder Fluids confirmed weekly delivery without a minimum order.'
        decision_lifecycle.edit_decision(coolant, {'context': COOLANT_CONTEXT}, actor=priya, channel='web',
                                         note=reason)
        db.session.commit()

        def add(slug, heading, built):
            emails.append((slug, heading, *built))

        def sent_one(call):
            [message] = _capture(notifications, call)
            return message

        add('decision-edited', 'Decision edited', sent_one(lambda: notifications.notify_subscribers_decision_updated(
            db, coolant, config, reason)))
        note = 'Approved at the Tuesday production meeting.'
        decision_lifecycle.change_status(coolant, 'accepted', actor=priya, channel='web', note=note)
        db.session.commit()
        add('status-changed', 'Status changed', sent_one(
            lambda: notifications.notify_subscribers_decision_updated(db, coolant, config, note, True)))
        add('decision-recorded', 'New decision', sent_one(
            lambda: notifications.notify_subscribers_new_decision(db, library, config)))
        # The owner email goes out after the commit, from every channel, through one function
        decision_lifecycle.set_owner(library, actor=gareth, owner_id=ana.id)
        db.session.commit()
        add('owner-assigned', 'Owner assigned', sent_one(lambda: notifications.notify_owner_changes(db)))
        # A decision without a type: no type line
        untyped = decision_lifecycle.create_decision(
            domain=riverside.domain, tenant_id=riverside.id, actor=gareth, channel='web',
            title='Close the Elm Street car park on market days', context='Stalls need the space.',
            decision='Close it from 06:00 to 16:00 on Saturdays.', consequences='Signs go up a week before.',
            created_at=datetime(2026, 12, 16, 9, 0)).decision
        db.session.commit()
        add('decision-recorded-no-type', 'New decision, without a type', sent_one(
            lambda: notifications.notify_subscribers_new_decision(db, untyped, config)))
        setup_url = f'{BASE}/riverside-council.example/setup?token=preview'
        add('setup-link', 'Access approved: set-up link', sent_one(lambda: notifications.send_setup_token_email(
            config, 'Ana Ferreira', 'ana.ferreira@riverside-council.example', setup_url, 48)))
        add('account-setup', 'Account set-up link', sent_one(lambda: notifications.send_account_setup_email(
            config, 'Ana Ferreira', 'ana.ferreira@riverside-council.example', setup_url, 48,
            tenant_name='Riverside District Council')))
        add('recovery', 'Account recovery', sent_one(lambda: notifications.send_account_recovery_email(
            config, 'Tomas Lind', 'tomas.lind@northfield-components.example', setup_url, 2)))
        for purpose in ('signup', 'access_request'):
            add(f'verification-{purpose}', f'Email verification ({purpose})',
                notifications.build_verification_email(f'{BASE}/api/auth/verify-email/preview', purpose))
        common = dict(support_email='support@decisions.example')
        add('welcome-first-member', 'Welcome: first member of a new organisation', notifications.build_welcome_email(
            first_name='Priya', organisation_name='Northfield Components',
            organisation_url=f'{BASE}/northfield-components.example',
            new_decision_url=f'{BASE}/northfield-components.example/decision/new',
            login_url=f'{BASE}/northfield-components.example/login',
            settings_url=f'{BASE}/northfield-components.example/admin', is_first_member=True,
            integrations=('Slack', 'Microsoft Teams'), **common))
        add('welcome-member', 'Welcome: member of an existing organisation', notifications.build_welcome_email(
            first_name='Mina', organisation_name='Riverside District Council',
            organisation_url=f'{BASE}/riverside-council.example',
            new_decision_url=f'{BASE}/riverside-council.example/decision/new', is_first_member=False, **common))
        add('signup-notice', 'Operator: new sign-up', notifications.build_signup_notification_email(
            name='Priya Raman', email='priya.raman@northfield-components.example',
            organisation_name='Northfield Components', organisation_domain='northfield-components.example',
            channel_label='Google sign-in', is_new_organisation=True, member_count=1,
            created_at_utc=datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc),
            tenants_url=f'{BASE}/superadmin/tenants'))
        with patch.object(notifications, 'default_contact_recipient', return_value='inbox@decisions.example'):
            add('feedback', 'Operator: feedback', sent_one(lambda: notifications.send_feedback_email(
                config, 'Mina Shah', 'mina.shah@riverside-council.example',
                'The committee view is useful.\nCould the export include the decision type?', True)))
            add('contact', 'Operator: contact form', sent_one(lambda: notifications.send_contact_email(
                config, 'Lars Berg', 'lars@harbour-freight.example', 'Can each depot keep its own decisions?',
                team_focus='Depot operations')))
            add('sponsorship', 'Operator: sponsorship inquiry', sent_one(
                lambda: notifications.send_sponsorship_inquiry_email(
                    config, 'Harbour Freight Cooperative', 'lars@harbour-freight.example', 'Lars Berg',
                    'Hosting', 'We would like to support the project.')))
        add('test-email', 'Administrator test email', notifications.build_test_email())

    out_dir.mkdir(parents=True, exist_ok=True)
    for slug, _, _, html_content, text_content in emails:
        (out_dir / f'{slug}.html').write_text(html_content, encoding='utf-8')
        (out_dir / f'{slug}.txt').write_text(text_content, encoding='utf-8')
    dark = []
    for slug in ('decision-edited', 'status-changed'):
        source = (out_dir / f'{slug}.html').read_text(encoding='utf-8')
        # The dark-mode rules applied unconditionally: what a client that honours
        # prefers-color-scheme shows. Gmail and Outlook recolour by their own rules instead.
        (out_dir / f'{slug}-dark.html').write_text(
            source.replace('@media (prefers-color-scheme: dark) {', '@media all {'), encoding='utf-8')
        dark.append(slug)

    def section(file_stem, heading, subject):
        return (f'<section><h2>{html.escape(heading)}</h2><p class="subject"><span>Subject</span> '
                f'{html.escape(subject)}</p><div class="frames">'
                f'<figure><iframe src="{file_stem}.html" width="640" height="1000" title="{html.escape(heading)}, 640 px"></iframe><figcaption>640 px</figcaption></figure>'
                f'<figure><iframe src="{file_stem}.html" width="375" height="1000" title="{html.escape(heading)}, 375 px"></iframe><figcaption>375 px</figcaption></figure>'
                f'<figure><a href="{file_stem.removesuffix("-dark")}.txt">Plain-text part</a></figure></div></section>')

    parts = [section(slug, heading, subject) for slug, heading, subject, _, _ in emails]
    by_slug = {slug: subject for slug, _, subject, _, _ in emails}
    parts += [section(f'{slug}-dark', f'{slug.replace("-", " ").capitalize()}, dark mode', by_slug[slug])
              for slug in dark]
    index = f"""<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8"><title>Email preview</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 32px; color: #111827; }}
section {{ border-top: 1px solid #e5e7eb; padding: 20px 0; }}
h2 {{ font-size: 18px; margin: 0 0 4px; }}
.subject {{ margin: 0 0 12px; font-size: 15px; }} .subject span {{ color: #6b7280; margin-right: 6px; }}
.frames {{ display: flex; gap: 24px; flex-wrap: wrap; align-items: flex-start; }}
figure {{ margin: 0; }} iframe {{ border: 1px solid #d1d5db; border-radius: 6px; }}
figcaption {{ font-size: 13px; color: #6b7280; }}
</style></head><body>
<h1>Email preview</h1>
<p>Rendered by scripts/preview_emails.py with invented data. Dark-mode panels apply the email's own dark rules,
as Apple Mail does; they do not show Gmail's or Outlook's inversion.</p>
{''.join(parts)}
</body></html>"""
    (out_dir / 'index.html').write_text(index, encoding='utf-8')
    return emails


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--out', help='folder to write to (default: a new temporary folder)')
    args = parser.parse_args()
    out_dir = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix='email-preview-'))
    emails = render(out_dir)
    print(f'{len(emails)} emails written. Open {out_dir / "index.html"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
