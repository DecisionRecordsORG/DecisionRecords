import html
import re
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import logging
import os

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


def _secret_store_smtp_credentials():
    """The SMTP login of the system email settings: (username, password).

    Enterprise reads them from the secret store (which falls back to the
    environment). The Community Edition has no secret store: the login is
    SMTP_USERNAME and SMTP_PASSWORD from the environment, the same values the
    super admin's System Email page checks before it saves.
    """
    try:
        from ee.backend.azure.keyvault_client import keyvault_client
    except ImportError:
        return os.environ.get('SMTP_USERNAME'), os.environ.get('SMTP_PASSWORD')
    return keyvault_client.get_smtp_credentials()


def system_email_config():
    """The email settings that send system mail, or None.

    System mail is everything that is not about a decision: verification, set-up
    and recovery links, access-request mail, the welcome and sign-up notices,
    contact, feedback and sponsorship messages. It goes out with the system
    email settings (the `domain='system'` row a super admin sets up), and never
    with an organisation's own settings, which belong to that organisation and
    send only its decision emails.

    One exception keeps a self-hosted installation with a single organisation
    working without system settings: when the installation has exactly one
    organisation (one tenant not deleted), that organisation's own settings send
    the system mail. With two or more organisations there is no such fallback.
    """
    from models import EmailConfig, Tenant

    config = EmailConfig.query.filter_by(domain='system', enabled=True).first()
    if config:
        return config
    tenants = Tenant.query.filter(Tenant.deleted_at.is_(None)).limit(2).all()
    if len(tenants) != 1:
        return None
    return EmailConfig.query.filter_by(domain=tenants[0].domain, enabled=True).first()


def log_system_email_unavailable(kind):
    """Log that a system email was not sent because no system settings exist. No addresses."""
    logger.warning(f"System email is not set up: the {kind} email was not sent")


class SmtpSettings:
    """What a connection needs, read from an EmailConfig with its login resolved.

    Built in the caller's thread, so sending needs no database (the decision
    email worker thread has none). Never logged: it holds the password.
    """
    __slots__ = ('server', 'port', 'use_tls', 'username', 'password', 'from_email', 'from_name')

    def __init__(self, server, port, use_tls, username, password, from_email, from_name):
        self.server = server
        self.port = port
        self.use_tls = use_tls
        self.username = username
        self.password = password
        self.from_email = from_email
        self.from_name = from_name

    def __repr__(self):
        return f"<SmtpSettings {self.server}:{self.port}>"


def smtp_settings(email_config):
    """SmtpSettings for an enabled EmailConfig, or None (logged) when it is missing,
    switched off or its login cannot be read."""
    if not email_config or not email_config.enabled:
        logger.warning("Email not sent: Email configuration is missing or disabled")
        return None
    from crypto import decrypt_password

    smtp_username = email_config.smtp_username
    smtp_password = email_config.smtp_password
    # If config uses Key Vault placeholders, fetch from Key Vault
    if smtp_username == 'from-keyvault' or smtp_password == 'from-keyvault':
        kv_username, kv_password = _secret_store_smtp_credentials()
        if not kv_username or not kv_password:
            logger.error("SMTP credentials not available in Key Vault")
            return None
        smtp_username, smtp_password = kv_username, kv_password
    else:
        # Decrypt the password if it's encrypted (tenant email configs)
        smtp_password = decrypt_password(smtp_password)
        if smtp_password is None:
            logger.error("Failed to decrypt SMTP password")
            return None
    return SmtpSettings(email_config.smtp_server, email_config.smtp_port, bool(email_config.use_tls),
                        smtp_username, smtp_password, email_config.from_email, email_config.from_name)


def _open_smtp(settings):
    """Connect and sign in. The timeout bounds every socket operation, so a
    stalled mail server cannot hold a thread indefinitely."""
    if settings.use_tls:
        server = smtplib.SMTP(settings.server, settings.port, timeout=SMTP_TIMEOUT_SECONDS)
    else:
        server = smtplib.SMTP_SSL(settings.server, settings.port, timeout=SMTP_TIMEOUT_SECONDS)
    try:
        if settings.use_tls:
            server.starttls()
        server.login(settings.username, settings.password)
    except BaseException:
        try:
            server.close()  # connected but not signed in: do not leave the socket open
        except Exception:
            pass
        raise
    return server


def _mime_message(settings, to_email, subject, html_content, text_content):
    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = f"{settings.from_name} <{settings.from_email}>"
    msg['To'] = to_email
    if text_content:
        msg.attach(MIMEText(text_content, 'plain'))
    msg.attach(MIMEText(html_content, 'html'))
    return msg.as_string()


def _close_quietly(server, quiet=False):
    """QUIT, or at least close the socket. `quiet` for a connection already known to be lost."""
    try:
        server.quit()
    except Exception as e:
        if not quiet:
            logger.warning(f"Closing the SMTP connection failed: {type(e).__name__}")
        try:
            server.close()
        except Exception:
            pass


def send_email(email_config, to_email, subject, html_content, text_content=None):
    """Send one email using the provided SMTP configuration, on its own connection.

    Security: SMTP passwords are stored encrypted in the database.
    This function decrypts them only at send time, and credentials
    are never logged or exposed. Emails about decisions go through
    deliver_decision_emails instead (one connection per batch).
    """
    try:
        settings = smtp_settings(email_config)
        if settings is None:
            return False
        server = _open_smtp(settings)
        server.sendmail(settings.from_email, to_email,
                        _mime_message(settings, to_email, subject, html_content, text_content))
        # The server accepted the message. Closing the connection can still
        # fail; that does not unsend it, so it is reported as sent.
        _close_quietly(server)
        logger.info(f"Email sent successfully to {to_email}")
        return True

    except Exception as e:
        logger.error(f"Failed to send email to {to_email}: {str(e)}")
        return False


# ==================== The shared email layout ====================
#
# Every email the app builds goes through render_email(): one white card about
# 600 px wide on a light grey page, the "Decision Records" wordmark above it and
# a line of fine print below it. Email clients ignore most of CSS, so the layout
# is tables with inline styles. A small <style> block in the head only refines
# it where it is understood (phones, dark mode); without it the email still
# reads correctly. Nothing is loaded from elsewhere: no web fonts, no images, no
# scripts, no external style sheets.
#
# Every value that came from a person goes through _h() (or _url() for an
# address) before it is placed in the HTML. Plain-text parts are built from the
# same facts and are not escaped.

EMAIL_LANG = 'en-GB'
EMAIL_FONT = ("-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', "
              "Arial, sans-serif")

# Brand and text colours. Navy is the one accent: the wordmark and the main button.
NAVY = '#1e3a8a'
BLUE = '#3b82f6'
GOLD = '#fbbf24'
INK = '#111827'
MUTED = '#4b5563'
FAINT = '#6b7280'
RULE = '#e5e7eb'
PAGE = '#f3f4f6'
LINK = '#1d4ed8'

# The decision statuses, with the colours the web app's decision list uses
# (text darkened where needed for contrast). A chip always shows the word.
STATUS_CHIP_COLOURS = {
    'proposed': ('#fff3e0', '#a63400'),
    'accepted': ('#e8f5e9', '#1b5e20'),
    'archived': ('#eceff1', '#455a64'),
    'superseded': ('#e3f2fd', '#0d47a1'),
}

# How much of each text section a decision email shows before "Read the rest"
SECTION_PREVIEW_CHARS = 600

_EMAIL_STYLE = f"""
    :root {{ color-scheme: light dark; supported-color-schemes: light dark; }}
    body {{ margin: 0; padding: 0; }}
    a {{ color: {LINK}; }}
    @media only screen and (max-width: 620px) {{
      .dr-outer {{ padding: 16px 8px !important; }}
      .dr-pad {{ padding: 24px 20px !important; }}
      .dr-h1 {{ font-size: 20px !important; }}
      .dr-button {{ width: 100% !important; }}
      .dr-button a {{ display: block !important; text-align: center !important; }}
    }}
    @media (prefers-color-scheme: dark) {{
      .dr-page, .dr-outer {{ background-color: #0f172a !important; }}
      .dr-card {{ background-color: #1e293b !important; border-color: #334155 !important; }}
      .dr-ink {{ color: #f1f5f9 !important; }}
      .dr-muted {{ color: #cbd5e1 !important; }}
      .dr-faint {{ color: #94a3b8 !important; }}
      .dr-brand {{ color: #bfdbfe !important; }}
      .dr-rule {{ border-color: #334155 !important; }}
      .dr-quote {{ background-color: #0f172a !important; }}
      .dr-link {{ color: #93c5fd !important; }}
      .dr-button td, .dr-button a {{ background-color: #2563eb !important; border-color: #2563eb !important; color: #ffffff !important; }}
      .dr-chip-proposed {{ background-color: #4a2a0a !important; color: #ffcc80 !important; }}
      .dr-chip-accepted {{ background-color: #12381a !important; color: #a5d6a7 !important; }}
      .dr-chip-archived {{ background-color: #2b3338 !important; color: #cfd8dc !important; }}
      .dr-chip-superseded {{ background-color: #102a4c !important; color: #90caf9 !important; }}
    }}
    [data-ogsc] .dr-page, [data-ogsc] .dr-outer {{ background-color: #0f172a !important; }}
    [data-ogsc] .dr-card {{ background-color: #1e293b !important; }}
    [data-ogsc] .dr-ink {{ color: #f1f5f9 !important; }}
    [data-ogsc] .dr-muted {{ color: #cbd5e1 !important; }}
    [data-ogsc] .dr-faint {{ color: #94a3b8 !important; }}
    [data-ogsc] .dr-brand {{ color: #bfdbfe !important; }}
    [data-ogsc] .dr-link {{ color: #93c5fd !important; }}
"""


def render_email(*, heading, body_html, preheader='', footer_html='', app_name="Decision Records",
                 lang=EMAIL_LANG):
    """The complete HTML of an email in the shared layout.

    heading: the one line that says what the email is about (plain text, escaped here).
    body_html: the card's content, built with the helpers below (already escaped).
    preheader: the line inbox lists show next to the subject (plain text, escaped here).

    Plain text means text already passed through _plain() or written here: it is
    escaped but not stripped again, so '<b>' typed as text shows as '<b>'.
    footer_html: fine print under the card (already escaped).
    """
    hidden = ''
    if preheader:
        # The filler keeps the start of the body out of the inbox preview
        hidden = (f'<div style="display: none; max-height: 0; overflow: hidden; mso-hide: all; '
                  f'font-size: 1px; line-height: 1px; color: {PAGE}; opacity: 0;">'
                  f'{_e(preheader)}{"&#847; &zwnj; &nbsp; " * 30}</div>')
    footer = (f'<tr><td class="dr-faint" style="padding: 20px 8px 0 8px; font-family: {EMAIL_FONT}; '
              f'font-size: 13px; line-height: 1.5; color: {FAINT};">{footer_html}</td></tr>'
              if footer_html else '')
    return f"""<!DOCTYPE html>
<html lang="{_url(lang)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<meta name="x-apple-disable-message-reformatting">
<title>{_e(heading)}</title>
<style>{_EMAIL_STYLE}</style>
</head>
<body class="dr-page" style="margin: 0; padding: 0; background-color: {PAGE};">
{hidden}
<table role="presentation" class="dr-outer" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color: {PAGE}; padding: 32px 12px;">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width: 600px; width: 100%;">
<tr><td class="dr-brand" style="padding: 0 8px 14px 8px; font-family: {EMAIL_FONT}; font-size: 15px; font-weight: 700; letter-spacing: 0.2px; color: {NAVY};">{_h(app_name)}</td></tr>
<tr><td class="dr-card" style="background-color: #ffffff; border: 1px solid {RULE}; border-radius: 10px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
<tr><td class="dr-pad" style="padding: 32px 36px; font-family: {EMAIL_FONT}; font-size: 16px; line-height: 1.55; color: {INK};">
<h1 class="dr-ink dr-h1" style="margin: 0 0 16px 0; font-family: {EMAIL_FONT}; font-size: 22px; line-height: 1.3; font-weight: 700; color: {INK};">{_e(heading)}</h1>
{body_html}
</td></tr>
</table>
</td></tr>
{footer}
</table>
</td></tr>
</table>
</body>
</html>
"""


def _p(content_html, *, muted=False, size=16, margin='0 0 16px 0'):
    """A paragraph. content_html is already escaped."""
    colour, cls = (MUTED, 'dr-muted') if muted else (INK, 'dr-ink')
    return (f'<p class="{cls}" style="margin: {margin}; font-size: {size}px; line-height: 1.55; '
            f'color: {colour};">{content_html}</p>')


def _link(url, label=None):
    """A link: the label (text, escaped) or else the address itself."""
    shown = _h(label) if label else _url(url)
    return (f'<a class="dr-link" href="{_url(url)}" style="color: {LINK}; text-decoration: underline;">'
            f'{shown}</a>')


def _button(url, label):
    """The email's main action: a button that works in every client (a link on a filled cell)."""
    return f"""<table role="presentation" class="dr-button" cellpadding="0" cellspacing="0" border="0" style="margin: 8px 0 24px 0;">
<tr><td bgcolor="{NAVY}" style="border-radius: 6px; background-color: {NAVY};">
<a href="{_url(url)}" style="display: inline-block; padding: 12px 22px; border: 1px solid {NAVY}; border-radius: 6px; background-color: {NAVY}; font-family: {EMAIL_FONT}; font-size: 16px; font-weight: 600; line-height: 1.2; color: #ffffff; text-decoration: none;">{_h(label)}</a>
</td></tr>
</table>"""


def _address_fallback(url):
    """The address in full, for when a button does not open."""
    return (_p('If the button does not open, copy this address into your browser:', muted=True, size=14,
               margin='0 0 6px 0')
            + f'<p class="dr-muted" style="margin: 0 0 16px 0; font-size: 13px; line-height: 1.5; color: {MUTED}; '
              f'word-break: break-all;">{_link(url)}</p>')


def _rule():
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'<tr><td class="dr-rule" style="border-top: 1px solid {RULE}; font-size: 0; line-height: 0; '
            f'height: 1px; padding: 0;">&nbsp;</td></tr></table>')


def _quote(content_html, *, label=None):
    """Words a person wrote (a note, a message), set apart. content_html is already escaped."""
    label_html = (f'<p class="dr-faint" style="margin: 0 0 4px 0; font-size: 13px; line-height: 1.4; '
                  f'color: {FAINT};">{_h(label)}</p>' if label else '')
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="margin: 0 0 20px 0;"><tr><td class="dr-quote" style="border-left: 3px solid {GOLD}; '
            f'background-color: #fafafa; padding: 12px 16px; border-radius: 0 6px 6px 0;">{label_html}'
            f'<p class="dr-ink" style="margin: 0; font-size: 15px; line-height: 1.55; color: {INK};">'
            f'{content_html}</p></td></tr></table>')


def _details(rows):
    """Label and value pairs (text, escaped here). A value may be (text, url) to link it."""
    cells = []
    for label, value in rows:
        if isinstance(value, tuple):
            shown = _link(value[1], value[0])
        else:
            shown = _h(value)
        cells.append(
            f'<tr><td class="dr-faint dr-rule" valign="top" style="padding: 8px 12px 8px 0; border-bottom: 1px solid {RULE}; '
            f'font-size: 14px; line-height: 1.45; color: {FAINT}; width: 38%;">{_h(label)}</td>'
            f'<td class="dr-ink dr-rule" valign="top" style="padding: 8px 0; border-bottom: 1px solid {RULE}; '
            f'font-size: 14px; line-height: 1.45; color: {INK}; word-break: break-word;">{shown}</td></tr>')
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'style="margin: 0 0 20px 0;">{"".join(cells)}</table>')


def _e(text):
    """Plain text (see _plain) escaped for HTML, without removing anything from it."""
    return html.escape(str(text or ''), quote=True)


def _multiline(text):
    """Plain text (see _plain) escaped for HTML, with its line breaks kept."""
    return _e(text).replace('\n', '<br>')


def status_label(status):
    return (status or '').strip().capitalize()


def _status_chip(status):
    key = (status or '').strip().lower()
    background, colour = STATUS_CHIP_COLOURS.get(key, ('#eceff1', '#37474f'))
    return (f'<span class="dr-chip-{_url(key)}" style="display: inline-block; padding: 2px 10px; '
            f'border-radius: 999px; background-color: {background}; color: {colour}; font-size: 13px; '
            f'font-weight: 600; line-height: 1.6; white-space: nowrap;">{_h(status_label(status))}</span>')


def _plain(value):
    """Stored text as plain text: line breaks from <br> and </p> kept, other tags removed."""
    if value is None:
        return ''
    text = re.sub(r'<br\s*/?>|</p\s*>', '\n', str(value), flags=re.IGNORECASE)
    text = html.unescape(_TAG.sub('', text))
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def preview_text(value, limit=SECTION_PREVIEW_CHARS):
    """(text, shortened): at most about `limit` characters, cut at a word, with '…' when cut."""
    text = _plain(value)
    if len(text) <= limit:
        return text, False
    cut = text[:limit]
    space = max(cut.rfind(' '), cut.rfind('\n'))
    if space > limit * 0.7:
        cut = cut[:space]
    return cut.rstrip(' ,.;:\n') + '…', True


def _header_text(value):
    """Text for a header line such as the subject: on one line, whatever was supplied."""
    return ' '.join(str(value or '').split())


def format_when(moment):
    """'15 December 2026 at 14:32 UTC'. A time without a zone is taken as UTC."""
    if moment is None:
        return ''
    from datetime import timezone
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return f"{moment.day} {moment.strftime('%B %Y')} at {moment.strftime('%H:%M')} UTC"


def app_base_url():
    """The web app's address for links in emails: APP_BASE_URL, else this request's host, else ''.

    Outside a request with no APP_BASE_URL there is no reliable address, and the
    emails leave their links out rather than guess one.
    """
    import os
    configured = os.environ.get('APP_BASE_URL')
    if configured:
        return configured.rstrip('/')
    try:
        from flask import has_request_context, request
        if has_request_context():
            base = request.host_url.rstrip('/')
            if not base.startswith('https://') and 'localhost' not in base and '127.0.0.1' not in base:
                base = base.replace('http://', 'https://')
            return base
    except Exception:
        pass
    return ''


# ==================== Decisions in emails ====================

def decision_heading(decision):
    """The decision as people refer to it: 'XYZ-003: Title', or the title alone.

    Uses the display ID shown in the app. A decision without a number has no
    ID anyone has seen, so only its title is used.
    """
    display_id = decision.get_display_id()
    return f"{display_id}: {decision.title}" if display_id else decision.title


def decision_url(decision, base_url=None):
    """The decision in the web app (the route /<organisation domain>/decision/<id>), or None."""
    base = (base_url if base_url is not None else app_base_url()) or ''
    base = base.rstrip('/')
    return f"{base}/{decision.domain}/decision/{decision.id}" if base else None


def profile_url(domain, base_url=None):
    base = (base_url if base_url is not None else app_base_url()) or ''
    base = base.rstrip('/')
    return f"{base}/{domain}/profile" if base and domain else None


def section_labels(decision):
    """The headings of the three text sections in the decision's organisation's template.

    (field name, heading) pairs, from decision_templates.section_headings(), the
    one helper every channel uses.
    """
    from decision_templates import section_headings
    return list(section_headings(decision).items())


def organisation_name(decision):
    try:
        from models import Tenant
        tenant = decision.tenant if decision.tenant_id else Tenant.query.filter_by(domain=decision.domain).first()
        if tenant is not None and tenant.name:
            return tenant.name
    except Exception:  # pragma: no cover
        pass
    return decision.domain


def _person_name(user):
    if user is None:
        return None
    name = getattr(user, 'name', None) or (user.get_full_name() if hasattr(user, 'get_full_name') else None)
    return _header_text(_plain(name)) or None


def _latest_status_entry(decision):
    """The history entry of the decision's latest status change, or None."""
    try:
        from models import DecisionHistory
        return (DecisionHistory.query
                .filter(DecisionHistory.decision_id == decision.id, DecisionHistory.new_status.isnot(None))
                .order_by(DecisionHistory.changed_at.desc(), DecisionHistory.id.desc())
                .first())
    except Exception:  # pragma: no cover
        return None


class DecisionEvent:
    """What happened to a decision, said once, for both parts of an email."""

    def __init__(self, decision, kind, *, note=None, base_url=None):
        self.record = decision
        self.kind = kind  # 'created', 'edited' or 'status_changed'
        self.note = _plain(note) if note else ''
        self.display_id = decision.get_display_id()
        self.reference = self.display_id or 'this decision'
        self.title_text = _plain(decision.title)
        self.status_text = status_label(decision.status)
        # The decision's type as the web app shows it (the stored text, chosen from
        # the organisation's template), or '' when it has none
        self.type_text = _header_text(_plain(getattr(decision, 'decision_type', None)))
        self.url = decision_url(decision, base_url)
        self.organisation = organisation_name(decision)
        self.previous_status = None

        if kind == 'created':
            self.actor = _person_name(decision.creator)
            self.when = decision.created_at
        elif kind == 'status_changed':
            entry = _latest_status_entry(decision)
            if entry is not None and entry.new_status == decision.status:
                self.actor = _person_name(entry.changed_by)
                self.when = entry.changed_at
                self.previous_status = status_label(entry.previous_status) or None
            else:
                self.actor = _person_name(decision.updated_by)
                self.when = decision.updated_at
        else:
            self.actor = _person_name(decision.updated_by)
            self.when = decision.updated_at

    @property
    def heading_text(self):
        """'XYZ-003: Title' in plain text, or the title alone."""
        return f"{self.display_id}: {self.title_text}" if self.display_id else self.title_text

    @property
    def lead(self):
        """The one line a person would say about it."""
        if self.kind == 'created':
            return f"{self.actor} recorded a new decision" if self.actor else "A new decision was recorded"
        if self.kind == 'status_changed':
            change = (f"from {self.previous_status} to {self.status_text}"
                      if self.previous_status and self.previous_status != self.status_text else f"to {self.status_text}")
            if self.actor:
                return f"{self.actor} changed {self.reference} {change}"
            return f"{self.reference[0].upper()}{self.reference[1:]} is now {self.status_text}"
        return f"{self.actor} edited {self.reference}" if self.actor else f"{self.reference[0].upper()}{self.reference[1:]} was edited"

    @property
    def subject(self):
        title = _header_text(self.title_text)
        if self.kind == 'created':
            what = 'recorded'
        elif self.kind == 'status_changed':
            what = f"now {self.status_text.lower()}"
        else:
            what = 'edited'
        if self.display_id:
            return f"{self.display_id} {what}: {title}"
        if self.kind == 'created':
            return f"New decision: {title}"
        return f"Decision {what}: {title}"

    def _byline_parts(self):
        verb = {'created': 'Recorded', 'status_changed': 'Changed'}.get(self.kind, 'Edited')
        who = f"{verb} by {self.actor}" if self.actor else verb
        when = f"on {format_when(self.when)}" if self.when else ''
        return (who, when) if (self.actor or self.when) else ('', '')

    @property
    def byline(self):
        """'Edited by Priya Raman on 15 December 2026 at 14:32 UTC', or '' when neither is known."""
        return ' '.join(part for part in self._byline_parts() if part)

    @property
    def byline_html(self):
        who, when = self._byline_parts()
        if not who:
            return ''
        when_html = f' <span style="white-space: nowrap;">{_e(when)}</span>' if when else ''
        return _e(who) + when_html

    @property
    def note_label(self):
        return 'Note' if self.kind == 'status_changed' else 'Reason for the change'

    @property
    def type_line(self):
        """'Type: Policy' for the plain-text part, or '' when the decision has no type."""
        return f"Type: {self.type_text}" if self.type_text else ''

    def facts_lines(self):
        """The plain-text lines under the heading: status, type, who and when."""
        lines = [f"Status: {self.status_text}"]
        if self.type_line:
            lines.append(self.type_line)
        if self.byline:
            lines.append(self.byline)
        return lines


def _decision_card_html(event):
    """The decision's id and type, title, status chip and who and when."""
    kicker = [_e(event.display_id)] if event.display_id else []
    if event.type_text:
        kicker.append(f'<span style="font-weight: 400;">Type: {_e(event.type_text)}</span>')
    id_line = (f'<p class="dr-faint" style="margin: 0 0 2px 0; font-size: 14px; line-height: 1.4; '
               f'font-weight: 600; color: {FAINT};">{" &middot; ".join(kicker)}</p>' if kicker else '')
    title = _e(event.title_text)
    byline = (f'<span class="dr-muted" style="font-size: 14px; color: {MUTED};">&nbsp; {event.byline_html}</span>'
              if event.byline else '')
    return (f'{id_line}<p class="dr-ink" style="margin: 0 0 10px 0; font-size: 19px; line-height: 1.35; '
            f'font-weight: 600; color: {INK};">{title}</p>'
            f'<p style="margin: 0 0 20px 0; line-height: 1.9;">{_status_chip(event.record.status)}{byline}</p>')


def _decision_sections(decision, url):
    """[(heading, text, shortened)] for the sections that hold text."""
    sections = []
    for key, label in section_labels(decision):
        text, shortened = preview_text(getattr(decision, key, None))
        if text:
            sections.append((label, text, shortened))
    return sections


def _sections_html(sections, url):
    parts = []
    for label, text, shortened in sections:
        more = ''
        if shortened:
            more = (f'<p class="dr-ink" style="margin: 6px 0 0 0; font-size: 15px; line-height: 1.5; color: {INK};">'
                    f'{_link(url, "Read the rest in Decision Records")}</p>' if url else
                    f'<p class="dr-faint" style="margin: 6px 0 0 0; font-size: 14px; color: {FAINT};">'
                    f'The full text is in Decision Records.</p>')
        parts.append(
            f'<h2 class="dr-ink" style="margin: 24px 0 6px 0; font-size: 16px; line-height: 1.35; font-weight: 700; '
            f'color: {INK};">{_h(label)}</h2>'
            f'<p class="dr-ink" style="margin: 0; font-size: 15px; line-height: 1.6; color: {INK};">'
            f'{_multiline(text)}</p>{more}')
    return ''.join(parts)


def _sections_text(sections, url):
    parts = []
    for label, text, shortened in sections:
        block = f"{label}\n{'-' * len(label)}\n{text}"
        if shortened:
            block += f"\n\nRead the rest in Decision Records: {url}" if url else "\n\nThe full text is in Decision Records."
        parts.append(block)
    return '\n\n'.join(parts)


SUBSCRIPTION_REASONS = {
    'created': 'you chose to hear about new decisions',
    'edited': 'you chose to hear when decisions are edited',
    'status_changed': "you chose to hear when a decision's status changes",
}


def _subscriber_footer(reason, organisation, settings_url):
    """One sentence: why this person got the email and where to change it. Returns (html, text)."""
    start = f"You received this because {reason} at {organisation}, which you can change in Notification preferences on "
    if settings_url:
        return (f"{_h(start)}{_link(settings_url, 'your profile page')}.",
                f"{start}your profile page: {settings_url}")
    return _h(start + "your profile page."), start + "your profile page."


def _preheader(event):
    """The inbox preview line: the title, the status and the type when there is one."""
    facts = f"Status: {event.status_text}." + (f" {event.type_line}." if event.type_line else '')
    return f"{event.title_text}. {facts}" if event.title_text else facts


def build_decision_email(decision, kind, *, note=None, base_url=None, reason=None):
    """A subscriber's email about a decision. Returns (subject, html, text).

    kind: 'created', 'edited' or 'status_changed'. reason: why this person gets
    it (a SUBSCRIPTION_REASONS key); defaults to `kind`.
    """
    event = DecisionEvent(decision, kind, note=note, base_url=base_url)
    sections = _decision_sections(decision, event.url)
    settings_url = profile_url(decision.domain, base_url)
    footer_html, footer_text = _subscriber_footer(
        SUBSCRIPTION_REASONS.get(reason or kind, SUBSCRIPTION_REASONS[kind]), event.organisation, settings_url)

    body = _decision_card_html(event)
    if event.note:
        body += _quote(_multiline(event.note), label=event.note_label)
    if event.url:
        body += _button(event.url, 'Open the decision')
    if sections:
        body += _rule() + _sections_html(sections, event.url)

    html_content = render_email(heading=event.lead, preheader=_preheader(event), body_html=body,
                                footer_html=footer_html)

    lines = [event.lead, '', event.heading_text, *event.facts_lines()]
    if event.note:
        lines += ['', f"{event.note_label}:", event.note]
    if event.url:
        lines += ['', f"Open the decision: {event.url}"]
    if sections:
        lines += ['', _sections_text(sections, event.url)]
    lines += ['', '--', footer_text]
    text_content = '\n'.join(lines) + '\n'
    return event.subject, html_content, text_content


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


def decision_tenant_id(decision):
    """The id of the organisation a decision belongs to: its tenant_id, or for an
    older decision without one, the organisation of its domain. None when neither."""
    if decision.tenant_id is not None:
        return decision.tenant_id
    from models import Tenant
    tenant = Tenant.query.filter_by(domain=decision.domain).first()
    return tenant.id if tenant is not None else None


def _decision_recipients(db, decision, wanted):
    """(user, subscription or None) for every member of the decision's organisation
    who wants this email by their preferences, saved or default.

    Members are the people with a membership (`tenant_memberships`) of the
    decision's organisation, whatever the domain of their address: someone
    whose membership was removed gets nothing. (A person whose access request
    is still waiting has no account. Every path that admits a person adds the
    membership, governance.ensure_own_organisation_membership, and migration
    2.14.0 added it for the accounts that had none.)
    Not anonymised, deleted or waiting for deletion, and not a Teams
    placeholder account (an address ending in PLACEHOLDER_EMAIL_SUFFIX, which
    no one reads). A member who never saved Notification preferences has no
    Subscription row and gets the defaults (`Subscription.DEFAULTS`).

    The space choice is applied here too (`Subscription.space_matches`):
    someone who chose "Only the spaces I choose" is included only when the
    decision is in at least one of those spaces that belongs to the decision's
    organisation, read now, so a decision moved between spaces is judged by
    where it is at the time of the event. A decision in no space reaches only
    people with "All spaces". A person has one set of preferences: a member of
    two organisations who chose spaces (always of their own organisation, the
    one of their sign-in domain) hears nothing about the other organisation's
    decisions. The membership is unique per person and organisation, so the
    query gives one row per person, and a decision in several chosen spaces is
    one email.
    The "Email notifications" switch and the actor are filtered by the callers.
    """
    from models import User, Subscription, TenantMembership, PLACEHOLDER_EMAIL_SUFFIX

    tenant_id = decision_tenant_id(decision)
    if tenant_id is None:
        return []
    return db.session.query(User, Subscription).join(
        TenantMembership, db.and_(TenantMembership.user_id == User.id,
                                  TenantMembership.tenant_id == tenant_id)
    ).outerjoin(
        Subscription, Subscription.user_id == User.id
    ).filter(
        User.is_anonymized.isnot(True),
        User.deleted_at.is_(None),
        User.deletion_requested_at.is_(None),
        User.email.notilike(f'%{PLACEHOLDER_EMAIL_SUFFIX}'),
        wanted,
        Subscription.space_matches(decision.id, tenant_id),
    ).order_by(User.id).all()


# ==================== Sending the emails about a decision ====================
#
# One event can have many recipients (every member who wants it). They are sent
# as one batch: one SMTP connection, signed in once, reused for every message,
# by one small worker thread per process, so a slow or unreachable mail server
# never holds a request thread and only one batch talks to it at a time.

# A batch stops after this many seconds; the rest is not sent (and is logged)
DECISION_EMAIL_BATCH_SECONDS = 60
# Batches waiting for the worker; a batch that finds the queue full is dropped
DECISION_EMAIL_QUEUE_SIZE = 50


def _smtp_codes(error):
    """The SMTP reply codes carried by an smtplib error (one per refused recipient)."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return [code for code, _ in (error.recipients or {}).values()]
    code = getattr(error, 'smtp_code', None)
    return [code] if isinstance(code, int) else []


def _refuses_one_message(error):
    """True when the server refused this one message for good and the session
    can carry on: a 5xx for the recipient (SMTPRecipientsRefused) or for the
    message (SMTPDataError). Anything else refuses the session: the sender
    refused, 421 (the server is closing), any 4xx (try later: rate limits
    450-452). Sending more on that session would only be refused again."""
    if not isinstance(error, (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError)):
        return False
    codes = _smtp_codes(error)
    return bool(codes) and all(500 <= code < 600 for code in codes)


def send_batch(settings, messages, *, budget_seconds=None, clock=None):
    """Send [(to, subject, html, text), ...] over one connection. Returns the number sent.

    - Connect and sign in once. If that fails, stop at once: nothing is sent.
    - A message the server refuses for good (a 5xx for the recipient or for
      the message) is skipped; the others are still sent.
    - A refusal of the session stops the batch: the sender refused, 421, or a
      4xx such as a rate limit (450-452). The rest is not sent.
    - If the server drops the connection mid-batch, reconnect once and go on;
      a second drop, or a failed reconnect, stops the batch.
    - After `budget_seconds` (DECISION_EMAIL_BATCH_SECONDS) the rest is not sent.
    - The connection is always closed at the end.
    Logs counts and SMTP codes only, never addresses.
    """
    import time
    budget = DECISION_EMAIL_BATCH_SECONDS if budget_seconds is None else budget_seconds
    clock = clock or time.monotonic
    total = len(messages)
    if not total:
        return 0
    started = clock()
    try:
        server = _open_smtp(settings)
    except Exception as e:
        logger.error(f"Decision emails not sent: could not connect or sign in to the mail server "
                     f"({type(e).__name__}); {total} not sent")
        return 0

    sent = refused = 0
    reconnected = False
    index = 0
    stopped = None
    try:
        while index < total:
            if clock() - started > budget:
                stopped = f"the batch took longer than {budget} seconds"
                break
            to_email, subject, html_content, text_content = messages[index]
            try:
                server.sendmail(settings.from_email, to_email,
                                _mime_message(settings, to_email, subject, html_content, text_content))
                sent += 1
                index += 1
                continue
            except smtplib.SMTPServerDisconnected as error:
                lost = type(error).__name__
            except smtplib.SMTPException as error:
                # SMTPException is an OSError, so it is caught before OSError below.
                if _refuses_one_message(error):
                    refused += 1
                    index += 1
                    continue
                codes = ', '.join(str(code) for code in _smtp_codes(error))
                stopped = (f"the mail server refused the session ({type(error).__name__}"
                           f"{' ' + codes if codes else ''})")
                break
            except OSError as error:  # a socket error or timeout: the connection is gone
                lost = type(error).__name__
            # The connection was lost: reopen it once and retry this message
            if reconnected:
                stopped = f"the mail server dropped the connection again ({lost})"
                break
            reconnected = True
            _close_quietly(server, quiet=True)
            server = None
            try:
                server = _open_smtp(settings)
            except Exception as reconnect_error:
                stopped = f"reconnecting to the mail server failed ({type(reconnect_error).__name__})"
                break
    finally:
        if server is not None:
            _close_quietly(server)

    not_sent = total - sent - refused
    if stopped:
        logger.error(f"Decision emails stopped: {stopped}; {sent} sent, {refused} refused, {not_sent} not sent")
    elif refused:
        logger.warning(f"Decision emails: {sent} of {total} sent, {refused} refused by the mail server")
    else:
        logger.info(f"Decision emails: {sent} of {total} sent")
    return sent


# Put on the queue by DecisionMailer.stop(): the worker thread ends when it reaches it
_STOP_WORKER = object()


class DecisionMailer:
    """One worker thread per process with a bounded queue of batches.

    submit() never blocks: it queues the batch, or drops it with a log line
    when the queue is full. The thread is started on first use, and again in
    a forked process (gunicorn workers), where the parent's thread does not exist.
    """

    def __init__(self, queue_size=DECISION_EMAIL_QUEUE_SIZE, sender=None):
        import queue
        import threading
        self._queue_size = queue_size
        self._queue = queue.Queue(maxsize=queue_size)
        self._lock = threading.Lock()
        self._thread = None
        self._pid = None
        self._sender = sender or send_batch

    def submit(self, settings, messages):
        import queue
        if not messages:
            return True
        self._ensure_worker()
        try:
            self._queue.put_nowait((settings, list(messages)))
            return True
        except queue.Full:
            logger.error(f"Decision emails dropped: {self._queue_size} batches are already waiting; "
                         f"{len(messages)} not sent")
            return False

    def stop(self, timeout=5):
        """End the worker thread once the batches already queued are handled.

        For tests and scripts (production lets the daemon thread end with the
        process). A later submit() starts a new thread. Returns True when the
        thread has ended within `timeout` seconds."""
        import queue
        with self._lock:
            thread, self._thread = self._thread, None
            if thread is None or not thread.is_alive() or self._pid != os.getpid():
                return True
        try:
            self._queue.put(_STOP_WORKER, timeout=timeout)
        except queue.Full:
            return False
        thread.join(timeout)
        return not thread.is_alive()

    def wait_until_idle(self, timeout=10):
        """For tests and scripts: wait until every queued batch has been handled."""
        import time
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return True

    def _ensure_worker(self):
        import threading
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and self._pid == os.getpid():
                return
            if self._pid is not None and self._pid != os.getpid():
                import queue
                self._queue = queue.Queue(maxsize=self._queue_size)  # the parent's queue is not ours
            self._pid = os.getpid()
            self._thread = threading.Thread(target=self._run, name='decision-email-sender', daemon=True)
            self._thread.start()

    def _run(self):
        # The queue this thread serves, read once: after a fork the mailer gets a
        # new queue, and this thread must not call task_done() on that one
        q = self._queue
        while True:
            item = q.get()
            if item is _STOP_WORKER:
                q.task_done()
                return
            settings, messages = item
            try:
                self._sender(settings, messages)
            except Exception as e:  # pragma: no cover - send_batch handles its own errors
                logger.error(f"Decision email batch failed: {type(e).__name__}")
            finally:
                q.task_done()


DECISION_MAILER = DecisionMailer()


def deliver_decision_emails(email_config, messages):
    """Hand one event's emails [(to, subject, html, text), ...] to the sending thread.

    Returns at once; the request never waits for the mail server. The login is
    read here, in the caller's thread. Callers must call this after the
    database commit: a batch already queued is sent even if the request then
    fails, and a rolled-back change must never be announced.
    """
    if not messages:
        return
    settings = smtp_settings(email_config)
    if settings is None:
        logger.warning(f"Decision emails not sent: no usable email settings; {len(messages)} not sent")
        return
    DECISION_MAILER.submit(settings, messages)


def _send_decision_emails(email_config, messages):
    """Every subscriber email about a decision goes through here.

    Call only after the change is committed (all callers do: the web routes,
    decision_lifecycle's queued status changes, notify_decision_event from each
    channel). The emails are not tied to the response: they are queued for
    the sending thread at once, so a later failure of the request does not hold
    back the announcement of a change that is already saved.
    """
    deliver_decision_emails(email_config, messages)


def notify_subscribers_new_decision(db, decision, email_config):
    """Email the members who want to hear about new decisions, except the creator."""
    from models import Subscription

    if not email_config or not email_config.enabled:
        return

    rows = _decision_recipients(db, decision, Subscription.wants('notify_on_create'))
    subscribers = without_notifications_switched_off([user for user, _ in rows])
    subscribers = [subscriber for subscriber in subscribers
                   if not (decision.created_by_id and subscriber.id == decision.created_by_id)]
    if not subscribers:
        return

    subject, html_content, text_content = build_decision_email(decision, 'created')
    _send_decision_emails(email_config, [
        (subscriber.email, subject, html_content, text_content) for subscriber in subscribers])


def notify_subscribers_decision_updated(db, decision, email_config, change_reason=None, status_changed=False):
    """Email the members who want to hear about an edit or a status change, except
    the person who made it (`decision.updated_by_id`)."""
    from models import Subscription

    if not email_config or not email_config.enabled:
        return

    if status_changed:
        wanted = db.or_(Subscription.wants('notify_on_update'), Subscription.wants('notify_on_status_change'))
    else:
        wanted = Subscription.wants('notify_on_update')
    rows = _decision_recipients(db, decision, wanted)
    subscription_of = {user.id: subscription for user, subscription in rows}
    subscribers = without_notifications_switched_off([user for user, _ in rows])
    # Don't notify the person who made the update
    subscribers = [subscriber for subscriber in subscribers
                   if not (decision.updated_by_id and subscriber.id == decision.updated_by_id)]
    if not subscribers:
        return

    kind = 'status_changed' if status_changed else 'edited'
    built = {}
    messages = []
    for subscriber in subscribers:
        reason = kind
        if status_changed and not Subscription.preference(subscription_of[subscriber.id], 'notify_on_status_change'):
            reason = 'edited'  # subscribed to edits only; a status change is one
        if reason not in built:
            built[reason] = build_decision_email(decision, kind, note=change_reason, reason=reason)
        subject, html_content, text_content = built[reason]
        messages.append((subscriber.email, subject, html_content, text_content))
    _send_decision_emails(email_config, messages)


def notify_decision_event(db, decision, event, note=None, channel=None):
    """Tell subscribers about a new decision or a status change, from any channel.

    The one rule for every channel (web, Slack, Teams, the MCP server and the AI
    REST API): subscribers are emailed and, when Slack is connected, the event is
    posted to Slack, except that the Slack channel does not post to Slack about
    its own action (it confirms in Slack itself). Call it after the commit.
    Never raises: the change is already saved.

    The new owner of a decision created with one (or of any decision whose owner
    was set in the same transaction) is emailed too (notify_owner_changes).

    event: 'created' or 'status_changed'.
    """
    try:
        email_config = decision_email_config(decision)
        if event == 'created':
            notify_subscribers_new_decision(db, decision, email_config)
        else:
            notify_subscribers_decision_updated(db, decision, email_config, note, True)
    except Exception as e:
        logger.warning(f"Failed to email subscribers about a decision ({event}): {e}")
    notify_owner_changes(db)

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


def build_owner_email(decision, owner_name, *, base_url=None, has_account=True, assigned_by=None):
    """The email to a person made the owner of a decision. Returns (subject, html, text).

    assigned_by: the person who made them the owner; without one, the decision's
    last editor or its creator is named."""
    event = DecisionEvent(decision, 'edited', base_url=base_url)
    assigner = (_person_name(assigned_by) if assigned_by is not None else None) or \
        _person_name(decision.updated_by) or _person_name(decision.creator)
    reference = event.display_id or 'a decision'
    lead = f"{assigner} made you the owner of {reference}" if assigner else f"You are now the owner of {reference}"
    subject = (f"{event.display_id} assigned to you: {_header_text(event.title_text)}" if event.display_id
               else f"Assigned to you: {_header_text(event.title_text)}")
    greeting = f"Hello {_header_text(owner_name)}," if owner_name else "Hello,"
    explain = ("As the owner, you are recorded as the person who made this decision. "
               "People may contact you with questions about it.")

    card_event = DecisionEvent(decision, 'created', base_url=base_url)
    body = _p(_h(greeting)) + _decision_card_html(card_event) + _p(_h(explain), muted=True, size=15)
    if event.url:
        body += _button(event.url, 'Open the decision')

    settings_url = profile_url(decision.domain, base_url) if has_account else None
    if has_account:
        sentence = (f"You received this because you were made the owner of a decision at {event.organisation}, "
                    f"and you can turn these emails off with the Email notifications switch on ")
        footer_html = _h(sentence) + (_link(settings_url, 'your profile page') + '.' if settings_url
                                      else _h('your profile page.'))
        footer_text = sentence + (f"your profile page: {settings_url}" if settings_url else "your profile page.")
    else:
        footer_text = (f"You received this because someone at {event.organisation} named you as the owner "
                       f"of a decision in Decision Records.")
        footer_html = _h(footer_text)

    html_content = render_email(heading=lead, preheader=_preheader(event),
                                body_html=body, footer_html=footer_html)
    lines = [lead, '', greeting, '', event.heading_text, *card_event.facts_lines()]
    lines += ['', explain]
    if event.url:
        lines += ['', f"Open the decision: {event.url}"]
    lines += ['', '--', footer_text]
    return subject, html_content, '\n'.join(lines) + '\n'


def decision_email_config(decision):
    """The email settings that send mail about a decision: its organisation's own,
    then the system settings, or None."""
    from models import EmailConfig
    return (EmailConfig.query.filter_by(domain=decision.domain, enabled=True).first()
            or EmailConfig.query.filter_by(domain='system', enabled=True).first())


def notify_decision_owner(email_config, decision, owner_email, owner_name=None, base_url=None,
                          assigned_by=None):
    """Email a person that they are now the owner of a decision.

    Handed to the sending thread with deliver_decision_emails, so call it after
    the commit; notify_owner_changes does, for every channel. Returns True when
    the email was handed over.

    Not sent to an owner whose account switched "Email notifications" off, is
    anonymised, deleted or waiting for deletion, or is a Teams placeholder account.
    An owner named by address alone has no account and no switch, so it is sent.
    Whether to send at all (not to the person who made the change, not to an
    address-only owner named outside the web app) is notify_owner_changes' rule.

    Args:
        email_config: Email configuration to use for sending
        decision: The ArchitectureDecision object
        owner_email: Email address of the new owner
        owner_name: Name of the owner (optional, will use email if not provided)
        base_url: Base URL for links (e.g., https://decisionrecords.org); APP_BASE_URL
            or the request's host when not given
        assigned_by: The User who made them the owner, if known
    """
    if not email_config or not email_config.enabled:
        logger.warning("Decision owner notification not sent: Email configuration is missing or disabled")
        return False

    from models import User, UserConsent, PLACEHOLDER_EMAIL_SUFFIX
    import sqlalchemy as sa
    address = (owner_email or '').strip()
    if not address or address.lower().endswith(PLACEHOLDER_EMAIL_SUFFIX):
        return False
    recipient = User.query.filter(sa.func.lower(User.email) == address.lower()).first()
    if recipient is not None and (recipient.is_anonymized or recipient.deleted_at is not None
                                  or recipient.deletion_requested_at is not None):
        return False
    if recipient and not UserConsent.is_granted(recipient.id, UserConsent.CONSENT_EMAIL_NOTIFICATIONS):
        logger.info("Decision owner notification not sent: the owner switched email notifications off")
        return False

    name = owner_name or address.split('@')[0]
    subject, html_content, text_content = build_owner_email(
        decision, name, base_url=base_url, has_account=recipient is not None, assigned_by=assigned_by)
    deliver_decision_emails(email_config, [(address, subject, html_content, text_content)])
    return True


def notify_owner_changes(db, base_url=None):
    """After the commit: email the new owner of every decision whose owner was set in
    this transaction (decision_lifecycle queues it: a create with an owner, or
    `set_owner`), once per decision, from any channel. Not sent when the owner's
    address is where it started, nor to the person who made the change, however
    they were named (as a member or by their own address). Outside the web app the
    owner is emailed only when they are a member of the decision's organisation:
    Slack's owner picker records a person of another company (a Slack Connect
    channel) by their address, and they are not told about the decision. Never raises.
    """
    import decision_lifecycle
    from models import ArchitectureDecision, TenantMembership, User

    for change in decision_lifecycle.take_owner_changes():
        try:
            decision = db.session.get(ArchitectureDecision, change.decision_id)
            if decision is None or decision.deleted_at is not None:
                continue
            address = decision_lifecycle.owner_address(decision)
            if not address or address == change.previous_address:
                continue
            actor = db.session.get(User, change.actor_id) if change.actor_id is not None else None
            if actor is not None and (decision.owner_id == actor.id
                                      or (actor.email or '').strip().lower() == address):
                continue
            owner = db.session.get(User, decision.owner_id) if decision.owner_id is not None else None
            if change.channel != decision_lifecycle.CHANNEL_WEB:
                tenant_id = decision_tenant_id(decision)
                if owner is None or tenant_id is None or TenantMembership.query.filter_by(
                        user_id=owner.id, tenant_id=tenant_id).first() is None:
                    continue  # only a member of the organisation, outside the web app
            if owner is not None:
                to_email, owner_name = owner.email, (owner.get_full_name() or None)
            else:
                to_email, owner_name = decision.owner_email.strip(), None
            notify_decision_owner(decision_email_config(decision), decision, to_email, owner_name,
                                  base_url, assigned_by=actor)
        except Exception as e:  # the change is saved; one failed email must not fail the request
            logger.warning(f"Failed to email a decision's new owner: {type(e).__name__}")


# ==================== Account emails ====================

def _link_email(*, heading, greeting_name, lines, button_label, url, expires_in_hours, ignore_line, preheader):
    """A set-up or recovery link email. Returns (html, text)."""
    greeting = f"Hello {_header_text(greeting_name)}," if greeting_name else "Hello,"
    expiry = f"The link works for {expires_in_hours} hours."
    body = _p(_h(greeting)) + ''.join(_p(_h(line)) for line in lines)
    body += _button(url, button_label)
    body += _p(_h(expiry), muted=True, size=14) + _address_fallback(url)
    html_content = render_email(heading=heading, preheader=preheader, body_html=body,
                                footer_html=_h(ignore_line))
    text_content = '\n\n'.join([heading, greeting, *lines, f"{button_label}: {url}", expiry, '--\n' + ignore_line]) + '\n'
    return html_content, text_content


def send_setup_token_email(email_config, user_name, user_email, setup_url, expires_in_hours, app_name="Decision Records"):
    """Send a setup token email to a user so they can set up their login credentials."""
    subject = f"Set up your {app_name} account"
    html_content, text_content = _link_email(
        heading="Your access was approved",
        greeting_name=user_name,
        lines=[f"Your request to use {app_name} was approved. Choose how you will sign in, "
               f"with a passkey or a password."],
        button_label="Set up your account",
        url=setup_url,
        expires_in_hours=expires_in_hours,
        ignore_line=f"If you did not ask for access to {app_name}, you can ignore this email.",
        preheader=f"Choose how you will sign in. The link works for {expires_in_hours} hours.",
    )
    return send_email(email_config, user_email, subject, html_content, text_content)


def send_account_setup_email(email_config, user_name, user_email, setup_url, expires_in_hours, tenant_name=None, app_name="Decision Records"):
    """Send an email to a new user to complete their account setup (for auto-approved signups)."""
    subject = f"Finish setting up your {app_name} account"
    org_text = f" for {tenant_name}" if tenant_name else ""
    html_content, text_content = _link_email(
        heading="Finish setting up your account",
        greeting_name=user_name,
        lines=[f"Your account{org_text} is ready. Choose how you will sign in, with a passkey or a password."],
        button_label="Finish setting up",
        url=setup_url,
        expires_in_hours=expires_in_hours,
        ignore_line=f"If you did not sign up for {app_name}, you can ignore this email.",
        preheader=f"Choose how you will sign in. The link works for {expires_in_hours} hours.",
    )
    return send_email(email_config, user_email, subject, html_content, text_content)


def send_account_recovery_email(email_config, user_name, user_email, recovery_url, expires_in_hours, app_name="Decision Records"):
    """Send an account recovery email to a user so they can reset their credentials."""
    subject = f"Reset how you sign in to {app_name}"
    html_content, text_content = _link_email(
        heading="Reset how you sign in",
        greeting_name=user_name,
        lines=[f"A reset was requested for your {app_name} account. "
               f"If it was you, set up a new passkey or password."],
        button_label="Reset sign-in",
        url=recovery_url,
        expires_in_hours=expires_in_hours,
        ignore_line=("If you did not ask for this, you can ignore this email. "
                     "Your current way of signing in stays as it is."),
        preheader=f"Set up a new passkey or password. The link works for {expires_in_hours} hours.",
    )
    return send_email(email_config, user_email, subject, html_content, text_content)


def build_verification_email(verify_url, purpose, app_name="Decision Records"):
    """The email that confirms an address. Returns (subject, html, text)."""
    if purpose == 'signup':
        subject = f'Verify your email - {app_name}'
        heading = "Confirm your email address"
        line = f"Confirm this address to finish signing up for {app_name}."
        button = "Confirm email address"
    elif purpose == 'access_request':
        subject = f'Verify your email to request access - {app_name}'
        heading = "Confirm your email address"
        line = f"Confirm this address and your request for access to {app_name} is sent."
        button = "Confirm and send the request"
    else:
        subject = f'Verify your email - {app_name}'
        heading = "Confirm your email address"
        line = "Confirm this address to continue."
        button = "Confirm email address"
    expiry = "The link works for 24 hours."
    ignore = "If you did not ask for this, you can ignore this email."
    body = _p(_h(line)) + _button(verify_url, button) + _p(_h(expiry), muted=True, size=14) + _address_fallback(verify_url)
    html_content = render_email(heading=heading, preheader=line, body_html=body, footer_html=_h(ignore))
    text_content = '\n\n'.join([heading, line, f"{button}: {verify_url}", expiry, '--\n' + ignore]) + '\n'
    return subject, html_content, text_content


def build_test_email(note="This is a test email from Decision Records."):
    """The administrator's test email. Returns (subject, html, text)."""
    subject = 'Decision Records - Test Email'
    line = "If you can read this, the email settings work."
    html_content = render_email(heading="Test email", preheader=note,
                                body_html=_p(_h(note)) + _p(_h(line), muted=True, size=15))
    return subject, html_content, f"Test email\n\n{note}\n\n{line}\n"


# ==================== Messages to the operator ====================

def default_contact_recipient():
    """Where form messages go when the caller names no recipient: the default
    of the Contact Form Email setting. One address for all three forms."""
    from models import SystemConfig
    return SystemConfig.DEFAULT_SUPPORT_EMAIL


def _operator_message(*, heading, rows, message_label, message, footer):
    """An operator's copy of a form message. rows: (label, text or (text, url)). Returns (html, text)."""
    body = _details(rows) + _quote(_multiline(_plain(message)), label=message_label)
    html_content = render_email(heading=heading, preheader=_header_text(_plain(message))[:120],
                                body_html=body, footer_html=_h(footer))
    text_rows = '\n'.join(f"{label}: {value[0] if isinstance(value, tuple) else value}" for label, value in rows)
    text_content = f"{heading}\n\n{text_rows}\n\n{message_label}:\n{message}\n\n--\n{footer}\n"
    return html_content, text_content


def _team_focus_rows(team_focus):
    """The optional "What does your team make decisions about?" answer, as a details row."""
    return [("Team decides about", team_focus)] if team_focus else []


def send_feedback_email(email_config, sender_name, sender_email, feedback_message, contact_consent=False, app_name="Decision Records", recipient_email=None):
    """Send user feedback to the feedback inbox.

    Args:
        recipient_email: Override the default support email. If None, uses default.
    """
    subject = f"[{app_name}] New Feedback from {sender_name}"
    consent_text = "Yes, okay to contact" if contact_consent else "No, do not contact"
    html_content, text_content = _operator_message(
        heading="New feedback",
        rows=[("From", sender_name), ("Email", (sender_email, f"mailto:{sender_email}")),
              ("Contact consent", consent_text)],
        message_label="Feedback message",
        message=feedback_message,
        footer=f"This feedback was submitted through the {app_name} website.",
    )
    # The Contact Form Email setting, passed in by the caller, or its default
    target_email = recipient_email or default_contact_recipient()
    return send_email(email_config, target_email, subject, html_content, text_content)


def send_contact_email(email_config, sender_name, sender_email, message, app_name="Decision Records", recipient_email=None, team_focus=None):
    """Send a "Contact Us" form message to the contact inbox.

    Args:
        recipient_email: The configured contact form address. If None, uses the default.
        team_focus: Optional answer to "What does your team make decisions about?".
    """
    subject = f"[{app_name}] Contact form message from {sender_name}"
    html_content, text_content = _operator_message(
        heading="New contact form message",
        rows=[("From", sender_name), ("Email", (sender_email, f"mailto:{sender_email}")),
              *_team_focus_rows(team_focus)],
        message_label="Message",
        message=message,
        footer=f"This message was submitted through the {app_name} website contact form.",
    )
    target_email = recipient_email or default_contact_recipient()
    return send_email(email_config, target_email, subject, html_content, text_content)


def send_sponsorship_inquiry_email(email_config, org_name, contact_email, contact_name=None,
                                    area_of_interest=None, message=None, app_name="Decision Records",
                                    team_focus=None, recipient_email=None):
    """Send a sponsorship inquiry to the Contact Form Email address (or its default)."""
    subject = f"[{app_name}] Sponsorship Inquiry from {org_name}"
    html_content, text_content = _operator_message(
        heading="New sponsorship inquiry",
        rows=[("Organisation", org_name), ("Contact email", (contact_email, f"mailto:{contact_email}")),
              ("Contact person", contact_name or "Not provided"),
              ("Area of interest", area_of_interest or "Not specified"),
              *_team_focus_rows(team_focus)],
        message_label="Message",
        message=message or "No additional message",
        footer=f"This sponsorship inquiry was submitted through the {app_name} website.",
    )
    # The Contact Form Email setting, passed in by the caller, or its default
    target_email = recipient_email or default_contact_recipient()
    return send_email(email_config, target_email, subject, html_content, text_content)


# ==================== Sign-up emails (see signup_emails.py) ====================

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
    heading = f"Welcome to {app_name}"
    greeting = f"Hello {first_name}," if first_name else "Hello,"
    help_text = (f"If you have a question, write to {support_email}." if support_email else None)
    help_html = _p(_h(help_text), muted=True, size=15, margin='16px 0 0 0') if help_text else ''

    if is_first_member:
        steps = [
            ("Record your first decision", new_decision_url,
             "Say what the situation was, what was decided and what follows from it. "
             "Save it as proposed until it is agreed."),
            ("Invite colleagues", login_url,
             "Send them your sign-in page. Anyone with an address at your organisation's domain "
             "can join from there. People waiting for your approval are listed in Settings."),
        ]
        if integrations:
            names = list(integrations)
            joined = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' or ' + names[-1]
            steps.append((f"Connect {joined}", settings_url,
                          "People can then record and find decisions where they already work. "
                          "This is in Settings."))
        count = {2: 'Two', 3: 'Three'}.get(len(steps), str(len(steps)))
        intro = (f"{organisation_name} is set up in {app_name}. From now on, this is where it "
                 f"keeps its decisions and the reasons behind them.")
        setup_line = f"{count} things to do next:"

        html_steps = ''.join(
            f'<li class="dr-ink" style="margin: 0 0 14px 0; padding-left: 4px; font-size: 16px; line-height: 1.55; color: {INK};">'
            f'<strong>{_link(url, title) if url else _h(title)}</strong><br>'
            f'<span class="dr-muted" style="font-size: 15px; color: {MUTED};">{_h(detail)}</span></li>'
            for title, url, detail in steps
        )
        body = (_p(_h(greeting)) + _p(_h(intro)) + _p(_h(setup_line), margin='0 0 10px 0')
                + f'<ol style="margin: 0; padding-left: 22px;">{html_steps}</ol>' + help_html)
        html_content = render_email(heading=heading, preheader=_plain(intro), body_html=body, app_name=app_name)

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

    intro = (f"You are now a member of {organisation_name} in {app_name}. This is where "
             f"{organisation_name} keeps its decisions and the reasons behind them.")
    how_to = ("To record one, choose New Decision. Say what the situation was, what was decided "
              "and what follows from it, and save it as proposed until it is agreed.")

    body = (_p(_h(greeting)) + _p(_h(intro))
            + _button(organisation_url, "See your organisation's decisions")
            + _p(f"{_h(how_to)} You can also start one here: {_link(new_decision_url)}") + help_html)
    html_content = render_email(heading=heading, preheader=_plain(intro), body_html=body, app_name=app_name)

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
    intro = f"Someone has created an account in {app_name}."

    body = _p(_h(intro)) + _details(rows)
    if tenants_url:
        body += _button(tenants_url, "Open the organisations list")
    html_content = render_email(heading=heading, preheader=f"{who}, {domain}", body_html=body,
                                footer_html=_h(footer), app_name=app_name)

    text_rows = '\n'.join(f"{label}: {value}" for label, value in rows)
    text_content = f"""{heading}

{intro}

{text_rows}
{chr(10) + 'Organisations: ' + tenants_url + chr(10) if tenants_url else ''}
---
{footer}
"""
    return subject, html_content, text_content
