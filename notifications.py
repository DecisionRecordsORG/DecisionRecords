import html
import re
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import logging

logger = logging.getLogger(__name__)

# Seconds an SMTP connection may wait on the server for any one operation
SMTP_TIMEOUT_SECONDS = 15

# Tag-shaped text only: an element tag (`<a href=...>`, `</p>`, `<br/>`), a
# comment, a declaration (`<!DOCTYPE ...>`) or a processing instruction. A '<'
# that does not start one, as in 'x < 5 and y > 3', is ordinary text and stays.
_TAG = re.compile(r'<!--.*?-->|</?[A-Za-z][^>]*>|<![A-Za-z\[][^>]*>|<\?[^>]*>', re.DOTALL)


def _h(value):
    """Text a person or another system supplied, safe to put in an HTML email body.

    Stored text may hold the few tags and the entities the sanitiser lets through,
    or (for records written before every channel sanitised) raw markup. Tags and
    comments are removed (a '<' or '>' that is not part of one, as in 'x < 5', is
    kept), entities read back as characters, and the result is escaped, so the
    email shows text and never live markup: '<a href=...>x</a>' becomes 'x',
    'a &amp; b' shows as 'a & b', and '&lt;script&gt;' shows as '<script>'.
    Plain-text parts are not passed through this.
    """
    if value is None:
        return ''
    text = _TAG.sub('', str(value))
    return html.escape(html.unescape(text), quote=True)


def _url(value):
    """An address for an href or an HTML body: escaped, otherwise as given."""
    return html.escape(str(value), quote=True) if value is not None else ''


def send_email(email_config, to_email, subject, html_content, text_content=None):
    """Send an email using the provided SMTP configuration.

    Security: SMTP passwords are stored encrypted in the database.
    This function decrypts them only at send time, and credentials
    are never logged or exposed.
    """
    if not email_config or not email_config.enabled:
        logger.warning("Email not sent: Email configuration is missing or disabled")
        return False

    try:
        from crypto import decrypt_password

        # Determine actual credentials to use
        smtp_username = email_config.smtp_username
        smtp_password = email_config.smtp_password

        # If config uses Key Vault placeholders, fetch from Key Vault
        if smtp_username == 'from-keyvault' or smtp_password == 'from-keyvault':
            from ee.backend.azure.keyvault_client import keyvault_client
            kv_username, kv_password = keyvault_client.get_smtp_credentials()

            if not kv_username or not kv_password:
                logger.error("SMTP credentials not available in Key Vault")
                return False

            smtp_username = kv_username
            smtp_password = kv_password
            logger.info("Using SMTP credentials from Key Vault")
        else:
            # Decrypt the password if it's encrypted (tenant email configs)
            decrypted_password = decrypt_password(smtp_password)
            if decrypted_password is None:
                logger.error("Failed to decrypt SMTP password")
                return False
            smtp_password = decrypted_password

        msg = MIMEMultipart('alternative')
        msg['Subject'] = subject
        msg['From'] = f"{email_config.from_name} <{email_config.from_email}>"
        msg['To'] = to_email

        # Add plain text version if provided
        if text_content:
            msg.attach(MIMEText(text_content, 'plain'))

        # Add HTML version
        msg.attach(MIMEText(html_content, 'html'))

        # Connect and send. The timeout bounds every socket operation, so a
        # stalled mail server cannot hold a worker thread indefinitely.
        if email_config.use_tls:
            server = smtplib.SMTP(email_config.smtp_server, email_config.smtp_port, timeout=SMTP_TIMEOUT_SECONDS)
            server.starttls()
        else:
            server = smtplib.SMTP_SSL(email_config.smtp_server, email_config.smtp_port, timeout=SMTP_TIMEOUT_SECONDS)

        server.login(smtp_username, smtp_password)
        server.sendmail(email_config.from_email, to_email, msg.as_string())

        # The server accepted the message. Closing the connection can still
        # fail; that does not unsend it, so it is reported as sent.
        try:
            server.quit()
        except Exception as e:
            logger.warning(f"Email to {to_email} was sent, but closing the SMTP connection failed: {type(e).__name__}")

        logger.info(f"Email sent successfully to {to_email}")
        return True

    except Exception as e:
        logger.error(f"Failed to send email to {to_email}: {str(e)}")
        return False


def decision_heading(decision):
    """The decision as people refer to it: 'XYZ-003: Title', or the title alone.

    Uses the display ID shown in the app. A decision without a number has no
    ID anyone has seen, so only its title is used.
    """
    display_id = decision.get_display_id()
    return f"{display_id}: {decision.title}" if display_id else decision.title


def without_notifications_switched_off(users):
    """The users who have not switched "Email notifications" off on their profile.

    The switch covers the emails about decisions: the ones a person subscribed
    to and the one sent when they are made the owner of a decision. Account
    and security mail (verification, set-up and recovery links, an answer to
    an access request) does not pass through here and is always sent.
    """
    from models import UserConsent

    users = list(users)
    switched_off = UserConsent.user_ids_switched_off(
        UserConsent.CONSENT_EMAIL_NOTIFICATIONS, [user.id for user in users])
    return [user for user in users if user.id not in switched_off]


def notify_subscribers_new_decision(db, decision, email_config):
    """Notify subscribers about a new decision."""
    from models import User, Subscription

    if not email_config or not email_config.enabled:
        return

    # Get all subscribers in the same domain who want to be notified on create
    subscribers = db.session.query(User).join(Subscription).filter(
        User.sso_domain == decision.domain,
        Subscription.notify_on_create == True
    ).all()
    subscribers = without_notifications_switched_off(subscribers)

    subject = f"New decision: {decision.title}"

    for subscriber in subscribers:
        # Don't notify the creator
        if decision.created_by_id and subscriber.id == decision.created_by_id:
            continue

        html_content = f"""
        <html>
        <body>
            <h2>New decision record</h2>
            <p><strong>{_h(decision_heading(decision))}</strong></p>
            <p><strong>Status:</strong> {_h(decision.status.capitalize())}</p>
            <p><strong>Created by:</strong> {_h(decision.creator.name if decision.creator else 'Unknown')}</p>

            <h3>Context</h3>
            <p>{_h(decision.context)}</p>

            <h3>Decision</h3>
            <p>{_h(decision.decision)}</p>

            <h3>Consequences</h3>
            <p>{_h(decision.consequences)}</p>

            <hr>
            <p><small>You are receiving this because you subscribed to new decision notifications.</small></p>
        </body>
        </html>
        """

        text_content = f"""
New decision record

{decision_heading(decision)}
Status: {decision.status.capitalize()}
Created by: {decision.creator.name if decision.creator else 'Unknown'}

Context:
{decision.context}

Decision:
{decision.decision}

Consequences:
{decision.consequences}

---
You are receiving this because you subscribed to new decision notifications.
        """

        send_email(email_config, subscriber.email, subject, html_content, text_content)


def notify_subscribers_decision_updated(db, decision, email_config, change_reason=None, status_changed=False):
    """Notify subscribers about an updated decision."""
    from models import User, Subscription

    if not email_config or not email_config.enabled:
        return

    # Build filter based on notification type
    if status_changed:
        subscribers = db.session.query(User).join(Subscription).filter(
            User.sso_domain == decision.domain,
            (Subscription.notify_on_update == True) | (Subscription.notify_on_status_change == True)
        ).all()
    else:
        subscribers = db.session.query(User).join(Subscription).filter(
            User.sso_domain == decision.domain,
            Subscription.notify_on_update == True
        ).all()
    subscribers = without_notifications_switched_off(subscribers)

    subject = f"Decision updated: {decision.title}"
    if status_changed:
        subject = f"Decision status changed: {decision.title} is now {decision.status.capitalize()}"

    for subscriber in subscribers:
        # Don't notify the person who made the update
        if decision.updated_by_id and subscriber.id == decision.updated_by_id:
            continue

        html_content = f"""
        <html>
        <body>
            <h2>Decision record updated</h2>
            <p><strong>{_h(decision_heading(decision))}</strong></p>
            <p><strong>Status:</strong> {_h(decision.status.capitalize())}</p>
            <p><strong>Updated by:</strong> {_h(decision.updated_by.name if decision.updated_by else 'Unknown')}</p>
            {f'<p><strong>Change reason:</strong> {_h(change_reason)}</p>' if change_reason else ''}

            <h3>Context</h3>
            <p>{_h(decision.context)}</p>

            <h3>Decision</h3>
            <p>{_h(decision.decision)}</p>

            <h3>Consequences</h3>
            <p>{_h(decision.consequences)}</p>

            <hr>
            <p><small>You are receiving this because you subscribed to decision update notifications.</small></p>
        </body>
        </html>
        """

        text_content = f"""
Decision record updated

{decision_heading(decision)}
Status: {decision.status.capitalize()}
Updated by: {decision.updated_by.name if decision.updated_by else 'Unknown'}
{f'Change reason: {change_reason}' if change_reason else ''}

Context:
{decision.context}

Decision:
{decision.decision}

Consequences:
{decision.consequences}

---
You are receiving this because you subscribed to decision update notifications.
        """

        send_email(email_config, subscriber.email, subject, html_content, text_content)


def notify_decision_event(db, decision, event, note=None, channel=None):
    """Tell subscribers about a new decision or a status change, from any channel.

    The one rule for every channel (web, Slack, Teams, the MCP server and the AI
    REST API): subscribers are emailed and, when Slack is connected, the event is
    posted to Slack, except that the Slack channel does not post to Slack about
    its own action (it confirms in Slack itself). Call it after the commit.
    Never raises: the change is already saved.

    event: 'created' or 'status_changed'.
    """
    from models import EmailConfig

    try:
        email_config = EmailConfig.query.filter_by(domain=decision.domain, enabled=True).first()
        if not email_config:
            email_config = EmailConfig.query.filter_by(domain='system', enabled=True).first()
        if event == 'created':
            notify_subscribers_new_decision(db, decision, email_config)
        else:
            notify_subscribers_decision_updated(db, decision, email_config, note, True)
    except Exception as e:
        logger.warning(f"Failed to email subscribers about a decision ({event}): {e}")

    if channel == 'slack':
        return
    try:
        from feature_flags import is_slack_enabled
        if is_slack_enabled():
            if event == 'created':
                from ee.backend.slack.slack_service import notify_decision_created
                notify_decision_created(decision)
            else:
                from ee.backend.slack.slack_service import notify_decision_status_changed
                notify_decision_status_changed(decision)
    except Exception as e:
        logger.warning(f"Failed to send Slack notification about a decision ({event}): {e}")


def notify_status_changes(db, channel=None):
    """After the commit: notify, once per decision, every status change queued in this
    transaction by decision_lifecycle, whatever caused it (a status change, a supersedes
    link added or removed, the superseding decision deleted), as notify_decision_event
    does. A decision back at the status it started from is not notified. Never raises.
    """
    import decision_lifecycle
    from models import ArchitectureDecision

    for change in decision_lifecycle.take_status_changes():
        try:
            decision = db.session.get(ArchitectureDecision, change.decision_id)
        except Exception as e:  # pragma: no cover - the change is saved; a lookup must not fail it
            logger.warning(f"Could not load a decision to notify about its status: {e}")
            continue
        if decision is None or decision.deleted_at is not None or decision.status == change.previous_status:
            continue
        notify_decision_event(db, decision, 'status_changed', note=change.note, channel=channel)


def notify_decision_owner(email_config, decision, owner_email, owner_name=None, base_url=None):
    """Notify a person that they've been assigned as the owner of a decision.

    Args:
        email_config: Email configuration to use for sending
        decision: The ArchitectureDecision object
        owner_email: Email address of the new owner
        owner_name: Name of the owner (optional, will use email if not provided)
        base_url: Base URL for links (e.g., https://decisionrecords.org)
    """
    if not email_config or not email_config.enabled:
        logger.warning("Decision owner notification not sent: Email configuration is missing or disabled")
        return False

    # An owner who has an account and switched "Email notifications" off is not
    # mailed. An owner named by address alone has no account and no switch.
    from models import User, UserConsent
    import sqlalchemy as sa
    recipient = User.query.filter(sa.func.lower(User.email) == (owner_email or '').strip().lower()).first()
    if recipient and not UserConsent.is_granted(recipient.id, UserConsent.CONSENT_EMAIL_NOTIFICATIONS):
        logger.info("Decision owner notification not sent: the owner switched email notifications off")
        return False

    name = owner_name or owner_email.split('@')[0]
    decision_url = f"{base_url}/{decision.domain}/decision/{decision.id}" if base_url else None
    creator_name = decision.creator.name if decision.creator else 'Unknown'

    subject = f"You've been assigned as the owner of: {decision.title}"

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">Decision owner assignment</h2>

            <p>Hi {_h(name)},</p>

            <p>You have been assigned as the <strong>decision owner</strong> for the following decision:</p>

            <div style="background-color: #f5f5f5; padding: 16px; border-radius: 8px; margin: 20px 0;">
                <h3 style="margin: 0 0 8px 0; color: #1976d2;">{_h(decision_heading(decision))}</h3>
                <p style="margin: 4px 0;"><strong>Status:</strong> {_h(decision.status.capitalize())}</p>
                <p style="margin: 4px 0;"><strong>Created by:</strong> {_h(creator_name)}</p>
            </div>

            {f'<div style="text-align: center; margin: 20px 0;"><a href="{_url(decision_url)}" style="display: inline-block; background-color: #3f51b5; color: white; padding: 12px 24px; text-decoration: none; border-radius: 6px; font-weight: bold;">View Decision</a></div>' if decision_url else ''}

            <p style="color: #666; font-size: 14px;">
                As the decision owner, you are recorded as the person who made this decision.
                People may contact you with questions about it.
            </p>

            <hr style="border: none; border-top: 1px solid #ddd; margin: 20px 0;">
            <p style="color: #999; font-size: 12px;">
                This is an automated notification from Decision Records.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
Decision owner assignment

Hi {name},

You have been assigned as the decision owner for the following decision:

{decision_heading(decision)}
Status: {decision.status.capitalize()}
Created by: {creator_name}

{f'View decision: {decision_url}' if decision_url else ''}

As the decision owner, you are recorded as the person who made this decision.
People may contact you with questions about it.

---
This is an automated notification from Decision Records.
    """

    return send_email(email_config, owner_email, subject, html_content, text_content)


def send_setup_token_email(email_config, user_name, user_email, setup_url, expires_in_hours, app_name="Decision Records"):
    """Send a setup token email to a user so they can set up their login credentials."""
    subject = f"Set Up Your {app_name} Account"

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">Welcome to {_h(app_name)}!</h2>

            <p>Hi {_h(user_name)},</p>

            <p>Your account has been approved! Please click the button below to set up your login credentials (passkey or password).</p>

            <div style="text-align: center; margin: 30px 0;">
                <a href="{_url(setup_url)}"
                   style="display: inline-block; background-color: #3f51b5; color: white; padding: 14px 28px;
                          text-decoration: none; border-radius: 6px; font-weight: bold;">
                    Set Up Your Account
                </a>
            </div>

            <p style="color: #666; font-size: 14px;">
                <strong>Important:</strong> This link will expire in <strong>{expires_in_hours} hours</strong>.
            </p>

            <p style="color: #666; font-size: 14px;">
                If the button doesn't work, copy and paste this link into your browser:
            </p>
            <p style="background-color: #f5f5f5; padding: 10px; border-radius: 4px; word-break: break-all; font-size: 13px;">
                {_url(setup_url)}
            </p>

            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">

            <p style="color: #999; font-size: 12px;">
                If you didn't request access to {_h(app_name)}, you can safely ignore this email.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
Welcome to {app_name}!

Hi {user_name},

Your account has been approved! Please use the link below to set up your login credentials (passkey or password).

Set Up Your Account:
{setup_url}

Important: This link will expire in {expires_in_hours} hours.

---
If you didn't request access to {app_name}, you can safely ignore this email.
    """

    return send_email(email_config, user_email, subject, html_content, text_content)


def send_account_setup_email(email_config, user_name, user_email, setup_url, expires_in_hours, tenant_name=None, app_name="Decision Records"):
    """Send an email to a new user to complete their account setup (for auto-approved signups)."""
    subject = f"Complete Your {app_name} Account Setup"

    org_text = f" for {tenant_name}" if tenant_name else ""

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">Complete Your Account Setup</h2>

            <p>Hi {_h(user_name)},</p>

            <p>Your account{_h(org_text)} has been created! Please click the button below to set up your login credentials (passkey or password).</p>

            <div style="text-align: center; margin: 30px 0;">
                <a href="{_url(setup_url)}"
                   style="display: inline-block; background-color: #3f51b5; color: white; padding: 14px 28px;
                          text-decoration: none; border-radius: 6px; font-weight: bold;">
                    Complete Account Setup
                </a>
            </div>

            <p style="color: #666; font-size: 14px;">
                <strong>Important:</strong> This link will expire in <strong>{expires_in_hours} hours</strong>.
            </p>

            <p style="color: #666; font-size: 14px;">
                If the button doesn't work, copy and paste this link into your browser:
            </p>
            <p style="background-color: #f5f5f5; padding: 10px; border-radius: 4px; word-break: break-all; font-size: 13px;">
                {_url(setup_url)}
            </p>

            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">

            <p style="color: #999; font-size: 12px;">
                If you didn't sign up for {_h(app_name)}, you can safely ignore this email.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
Complete Your Account Setup

Hi {user_name},

Your account{org_text} has been created! Please use the link below to set up your login credentials (passkey or password).

Complete Account Setup:
{setup_url}

Important: This link will expire in {expires_in_hours} hours.

---
If you didn't sign up for {app_name}, you can safely ignore this email.
    """

    return send_email(email_config, user_email, subject, html_content, text_content)


def send_account_recovery_email(email_config, user_name, user_email, recovery_url, expires_in_hours, app_name="Decision Records"):
    """Send an account recovery email to a user so they can reset their credentials."""
    subject = f"Reset Your {app_name} Credentials"

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">Account Recovery</h2>

            <p>Hi {_h(user_name)},</p>

            <p>We received a request to reset your login credentials for {_h(app_name)}. Click the button below to set up a new passkey or password.</p>

            <div style="text-align: center; margin: 30px 0;">
                <a href="{_url(recovery_url)}"
                   style="display: inline-block; background-color: #3f51b5; color: white; padding: 14px 28px;
                          text-decoration: none; border-radius: 6px; font-weight: bold;">
                    Reset My Credentials
                </a>
            </div>

            <p style="color: #666; font-size: 14px;">
                <strong>Important:</strong> This link will expire in <strong>{expires_in_hours} hours</strong>.
            </p>

            <p style="color: #666; font-size: 14px;">
                If the button doesn't work, copy and paste this link into your browser:
            </p>
            <p style="background-color: #f5f5f5; padding: 10px; border-radius: 4px; word-break: break-all; font-size: 13px;">
                {_url(recovery_url)}
            </p>

            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">

            <p style="color: #999; font-size: 12px;">
                If you didn't request this password reset, you can safely ignore this email. Your current credentials will remain unchanged.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
Account Recovery - {app_name}

Hi {user_name},

We received a request to reset your login credentials for {app_name}. Use the link below to set up a new passkey or password.

Reset My Credentials:
{recovery_url}

Important: This link will expire in {expires_in_hours} hours.

---
If you didn't request this password reset, you can safely ignore this email. Your current credentials will remain unchanged.
    """

    return send_email(email_config, user_email, subject, html_content, text_content)


def default_contact_recipient():
    """Where form messages go when the caller names no recipient: the default
    of the Contact Form Email setting. One address for all three forms."""
    from models import SystemConfig
    return SystemConfig.DEFAULT_SUPPORT_EMAIL


def send_feedback_email(email_config, sender_name, sender_email, feedback_message, contact_consent=False, app_name="Decision Records", recipient_email=None):
    """Send user feedback to the feedback inbox.

    Args:
        recipient_email: Override the default support email. If None, uses default.
    """
    subject = f"[{app_name}] New Feedback from {sender_name}"
    consent_text = "Yes, okay to contact" if contact_consent else "No, do not contact"
    consent_badge = "✅ Can contact" if contact_consent else "❌ Do not contact"

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">New Feedback Received</h2>

            <table style="width: 100%; border-collapse: collapse; margin: 20px 0;">
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold; width: 140px;">From:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{_h(sender_name)}</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">Email:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;"><a href="mailto:{_url(sender_email)}">{_h(sender_email)}</a></td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">Contact Consent:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{consent_badge}</td>
                </tr>
            </table>

            <h3 style="color: #555;">Feedback Message:</h3>
            <div style="background-color: #f5f5f5; padding: 20px; border-radius: 8px; border-left: 4px solid #3f51b5;">
                <p style="white-space: pre-wrap; margin: 0;">{_h(feedback_message)}</p>
            </div>

            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">

            <p style="color: #999; font-size: 12px;">
                This feedback was submitted through the {_h(app_name)} website.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
New Feedback Received - {app_name}

From: {sender_name}
Email: {sender_email}
Contact Consent: {consent_text}

Feedback Message:
{feedback_message}

---
This feedback was submitted through the {app_name} website.
    """

    # The Contact Form Email setting, passed in by the caller, or its default
    target_email = recipient_email or default_contact_recipient()
    return send_email(email_config, target_email, subject, html_content, text_content)


def _team_focus_email_parts(team_focus, label_width=None):
    """(html table row, text line) for the optional "What does your team make
    decisions about?" answer. Both are empty when there is no answer."""
    if not team_focus:
        return '', ''
    width = f" width: {label_width}px;" if label_width else ''
    html_row = f"""
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;{width}">Team decides about:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{_h(team_focus)}</td>
                </tr>"""
    return html_row, f"Team decides about: {team_focus}\n"


def send_contact_email(email_config, sender_name, sender_email, message, app_name="Decision Records", recipient_email=None, team_focus=None):
    """Send a "Contact Us" form message to the contact inbox.

    Args:
        recipient_email: The configured contact form address. If None, uses the default.
        team_focus: Optional answer to "What does your team make decisions about?".
    """
    from models import SystemConfig

    subject = f"[{app_name}] Contact form message from {sender_name}"
    team_focus_row, team_focus_line = _team_focus_email_parts(team_focus)

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">New Contact Form Message</h2>

            <table style="width: 100%; border-collapse: collapse; margin: 20px 0;">
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold; width: 140px;">From:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{_h(sender_name)}</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">Email:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;"><a href="mailto:{_url(sender_email)}">{_h(sender_email)}</a></td>
                </tr>{team_focus_row}
            </table>

            <h3 style="color: #555;">Message:</h3>
            <div style="background-color: #f5f5f5; padding: 20px; border-radius: 8px; border-left: 4px solid #3f51b5;">
                <p style="white-space: pre-wrap; margin: 0;">{_h(message)}</p>
            </div>

            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">

            <p style="color: #999; font-size: 12px;">
                This message was submitted through the {_h(app_name)} website contact form.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
New Contact Form Message - {app_name}

From: {sender_name}
Email: {sender_email}
{team_focus_line}
Message:
{message}

---
This message was submitted through the {app_name} website contact form.
    """

    target_email = recipient_email or default_contact_recipient()
    return send_email(email_config, target_email, subject, html_content, text_content)


def send_sponsorship_inquiry_email(email_config, org_name, contact_email, contact_name=None,
                                    area_of_interest=None, message=None, app_name="Decision Records",
                                    team_focus=None, recipient_email=None):
    """Send a sponsorship inquiry to the Contact Form Email address (or its default)."""
    subject = f"[{app_name}] Sponsorship Inquiry from {org_name}"
    team_focus_row, team_focus_line = _team_focus_email_parts(team_focus)

    contact_display = contact_name if contact_name else "Not provided"
    area_display = area_of_interest if area_of_interest else "Not specified"
    message_display = message if message else "No additional message"

    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
            <h2 style="color: #3f51b5;">New Sponsorship Inquiry</h2>

            <table style="width: 100%; border-collapse: collapse; margin: 20px 0;">
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold; width: 150px;">Organisation:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{_h(org_name)}</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">Contact Email:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;"><a href="mailto:{_url(contact_email)}">{_h(contact_email)}</a></td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">Contact Person:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{_h(contact_display)}</td>
                </tr>
                <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">Area of Interest:</td>
                    <td style="padding: 10px; border-bottom: 1px solid #eee;">{_h(area_display)}</td>
                </tr>{team_focus_row}
            </table>

            <h3 style="color: #555;">Message:</h3>
            <div style="background-color: #f5f5f5; padding: 20px; border-radius: 8px; border-left: 4px solid #3f51b5;">
                <p style="white-space: pre-wrap; margin: 0;">{_h(message_display)}</p>
            </div>

            <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">

            <p style="color: #999; font-size: 12px;">
                This sponsorship inquiry was submitted through the {_h(app_name)} website.
            </p>
        </div>
    </body>
    </html>
    """

    text_content = f"""
New Sponsorship Inquiry - {app_name}

Organisation: {org_name}
Contact Email: {contact_email}
Contact Person: {contact_display}
Area of Interest: {area_display}
{team_focus_line}
Message:
{message_display}

---
This sponsorship inquiry was submitted through the {app_name} website.
    """

    # The Contact Form Email setting, passed in by the caller, or its default
    target_email = recipient_email or default_contact_recipient()
    return send_email(email_config, target_email, subject, html_content, text_content)


# ==================== Sign-up emails (see signup_emails.py) ====================

_BODY_OPEN = """
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        <div style="max-width: 600px; margin: 0 auto; padding: 20px;">"""
_BODY_CLOSE = """
        </div>
    </body>
    </html>
    """


def _header_text(value):
    """Text for a header line such as the subject: on one line, whatever was supplied."""
    return ' '.join(str(value or '').split())


def _link(url, label=None):
    return f'<a href="{_url(url)}">{_h(label) if label else _url(url)}</a>'


def build_welcome_email(*, first_name, organisation_name, organisation_url, new_decision_url,
                        is_first_member, login_url=None, settings_url=None, integrations=(),
                        support_email=None, app_name="Decision Records"):
    """The welcome email, sent once after a person's first web sign-in.

    Two variants. The first member of a new organisation (its administrator)
    reads what the product is and its next steps: record the first decision,
    invite colleagues and, where the edition has any, connect an integration
    (`integrations` names them, e.g. ('Slack', 'Microsoft Teams')). Everyone
    else reads which organisation they joined, a link to it and how to record
    a decision. Returns (subject, html, text).
    """
    subject = f"Welcome to {app_name}"
    greeting = f"Hello {first_name}," if first_name else "Hello,"
    help_text = (f"If you have a question, write to {support_email}." if support_email else None)

    if is_first_member:
        steps = [
            ("Record your first decision", new_decision_url,
             "Describe the situation, what was decided and what follows from it. "
             "Save it as proposed until it is agreed."),
            ("Invite colleagues", login_url,
             f"Send them this sign-in page. People with an address at your organisation's domain "
             f"can join from there, and Settings shows anyone waiting for your approval."),
        ]
        if integrations:
            names = list(integrations)
            joined = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' or ' + names[-1]
            steps.append((f"Connect {joined}", settings_url,
                          "so people can record and find decisions where they already work. "
                          "You will find this in Settings."))
        count = {2: 'Two', 3: 'Three'}.get(len(steps), str(len(steps)))
        intro = (f"{app_name} keeps your team's decisions in one place: what was decided, "
                 f"why, and what follows from it.")
        setup_line = f"Your organisation, {organisation_name}, is ready. {count} things to do next:"

        html_steps = ''.join(
            f'<li style="margin-bottom: 12px;"><strong>{_link(url, title) if url else _h(title)}</strong><br>'
            f'{_h(detail)}</li>'
            for title, url, detail in steps
        )
        html_content = f"""{_BODY_OPEN}
            <h2 style="color: #3f51b5;">Welcome to {_h(app_name)}</h2>
            <p>{_h(greeting)}</p>
            <p>{_h(intro)}</p>
            <p>{_h(setup_line)}</p>
            <ol style="padding-left: 20px;">{html_steps}</ol>
            {f'<p style="color: #666; font-size: 14px;">{_h(help_text)}</p>' if help_text else ''}{_BODY_CLOSE}"""

        text_steps = '\n\n'.join(
            f"{index}. {title}{': ' + url if url else ''}\n   {detail}"
            for index, (title, url, detail) in enumerate(steps, start=1)
        )
        text_content = f"""Welcome to {app_name}

{greeting}

{intro}

{setup_line}

{text_steps}
{chr(10) + help_text if help_text else ''}
"""
        return subject, html_content, text_content

    intro = (f"You are now a member of {organisation_name} in {app_name}, where your team keeps "
             f"its decisions: what was decided, why, and what follows from it.")
    how_to = ("To record a decision, choose New Decision on your organisation's page, describe the "
              "situation, what was decided and what follows from it, and save it as proposed until it is agreed.")

    html_content = f"""{_BODY_OPEN}
            <h2 style="color: #3f51b5;">Welcome to {_h(app_name)}</h2>
            <p>{_h(greeting)}</p>
            <p>{_h(intro)}</p>
            <p>Your organisation's decisions: {_link(organisation_url)}</p>
            <p>{_h(how_to)} You can also start one here: {_link(new_decision_url)}</p>
            {f'<p style="color: #666; font-size: 14px;">{_h(help_text)}</p>' if help_text else ''}{_BODY_CLOSE}"""

    text_content = f"""Welcome to {app_name}

{greeting}

{intro}

Your organisation's decisions: {organisation_url}

{how_to} You can also start one here: {new_decision_url}
{chr(10) + help_text if help_text else ''}
"""
    return subject, html_content, text_content


def build_signup_notification_email(*, name, email, organisation_name, organisation_domain,
                                    channel_label, is_new_organisation, member_count, created_at_utc,
                                    tenants_url=None, app_name="Decision Records"):
    """The operator's notice that someone created an account. Returns (subject, html, text).

    Everything that came from the person who signed up (name, address,
    organisation name) is escaped in the HTML part and kept to one line in
    the subject.
    """
    who = _header_text(name) or _header_text(email)
    domain = _header_text(organisation_domain)
    if is_new_organisation:
        subject = f"New organisation: {domain} (first user {who})"
        heading = "New organisation"
    else:
        subject = f"New member of {domain}: {who}"
        heading = "New member of an existing organisation"

    when = created_at_utc.strftime('%Y-%m-%d %H:%M UTC')
    organisation = (f"{organisation_name} ({organisation_domain})"
                    if organisation_name and organisation_name != organisation_domain
                    else organisation_domain)
    rows = [
        ("Name", name or "Not given"),
        ("Email address", email),
        ("Organisation", organisation),
        ("New organisation", "Yes" if is_new_organisation else "No"),
        ("How they arrived", channel_label),
        ("Members now", str(member_count)),
        ("Time", when),
    ]
    footer = ("You get this email because \"Email me when someone signs up\" is on in the "
              "super admin email settings.")

    html_rows = ''.join(
        f'<tr><td style="padding: 8px; border-bottom: 1px solid #eee; font-weight: bold; width: 170px;">'
        f'{_h(label)}</td><td style="padding: 8px; border-bottom: 1px solid #eee;">{_h(value)}</td></tr>'
        for label, value in rows
    )
    tenants_html = (f'<p>Organisations: {_link(tenants_url)}</p>' if tenants_url else '')
    html_content = f"""{_BODY_OPEN}
            <h2 style="color: #3f51b5;">{_h(heading)}</h2>
            <p>Someone has created an account in {_h(app_name)}.</p>
            <table style="width: 100%; border-collapse: collapse; margin: 16px 0;">{html_rows}</table>
            {tenants_html}
            <p style="color: #999; font-size: 12px;">{_h(footer)}</p>{_BODY_CLOSE}"""

    text_rows = '\n'.join(f"{label}: {value}" for label, value in rows)
    text_content = f"""{heading}

Someone has created an account in {app_name}.

{text_rows}
{chr(10) + 'Organisations: ' + tenants_url + chr(10) if tenants_url else ''}
---
{footer}
"""
    return subject, html_content, text_content
