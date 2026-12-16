"""Two emails around sign-up.

1. The welcome email, sent to a person once, after their first sign-in to the
   web app. Every web sign-in goes through auth.start_user_session(), which
   calls welcome_on_sign_in(). Whether it is still due is
   users.welcome_email_sent_at: NULL means due. The send is claimed with one
   conditional UPDATE (... WHERE welcome_email_sent_at IS NULL) and only the
   worker whose UPDATE changed the row sends, so two simultaneous sign-ins
   send one email. Accounts that existed before version 2.11.0 were stamped
   by the migration and are never welcomed.

2. The operator's notice that an account was created, sent to the super admin
   notification address unless the super admin switched it off
   (SystemConfig signup_notifications_enabled, default on). Every place that
   creates an account calls account_created() after its commit.

Both go out through the system email settings, like verification mail, and
neither depends on the person's "Email notifications" switch: they are
one-off account emails. In a request the email is sent after the response
has been handed to the server (response.call_on_close), so SMTP never
delays a sign-in or a sign-up; outside a request it is sent at once.
Nothing here raises into the caller: a failure is logged and dropped.
"""

import logging
import os
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

APP_NAME = "Decision Records"

# How an account was created, as the operator reads it
CHANNEL_LABELS = {
    'email_signup': 'Sign-up with a verified email address',
    'direct_signup': 'Direct sign-up (email verification off)',
    'access_request': 'Access request approved by an administrator',
    'access_request_auto': 'Access request approved automatically',
    'passkey': 'Passkey registration',
    'sso': 'Organisation single sign-on',
    'google': 'Google sign-in',
    'microsoft': 'Microsoft sign-in',
    'slack': 'Slack sign-in',
    'teams': 'Microsoft Teams sign-in',
    'teams_bot': 'Added by the Microsoft Teams bot',
    'setup_wizard': 'Installation set-up wizard',
}

from models import PLACEHOLDER_EMAIL_SUFFIX  # noqa: E402  (no email to Teams placeholder accounts)

# The migration that introduced the welcome email. Only accounts created after
# it was applied are ever welcomed.
WELCOME_MIGRATION_VERSION = '2.11.0'
# An account older than this is no longer welcomed (it is stamped instead)
WELCOME_MAX_ACCOUNT_AGE = timedelta(days=30)

# Operator notices: above this many accounts created in the last hour, no
# further individual notices are sent in that hour
SIGNUP_NOTICE_HOURLY_LIMIT = 30


# ==================== Shared helpers ====================

def _system_email_config():
    """System mail settings (notifications.system_email_config): never another organisation's."""
    from notifications import system_email_config
    return system_email_config()


def _base_url():
    """The app's own address for links: APP_BASE_URL, else this request's host."""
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


def _after_response(job, *args):
    """Run `job(*args)` once the response has been sent, in its own app context.

    Outside a request (a script, a test calling in directly) it runs now.
    `job` must take plain values (ids, strings), not database objects.
    """
    from flask import after_this_request, current_app, has_request_context

    if not has_request_context():
        # Runs now, on the caller's database session (it commits that session)
        _run_safely(job, *args)
        return

    app = current_app._get_current_object()

    def run_after_close():
        with app.app_context():
            _run_safely(job, *args)

    try:
        @after_this_request
        def register(response):
            if response.status_code < 400:
                response.call_on_close(run_after_close)
            return response
    except Exception as e:
        # after_this_request is refused once the response is being built
        logger.warning(f"Could not defer a sign-up email, sending it now: {type(e).__name__}")
        _run_safely(job, *args)


def _run_safely(job, *args):
    try:
        job(*args)
    except Exception as e:
        logger.error(f"Sign-up email {job.__name__} failed: {type(e).__name__}: {e}")
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass


def _organisation_of(user):
    from models import Tenant
    return Tenant.query.filter_by(domain=user.sso_domain).first()


def is_first_member(user, tenant=None):
    """Whether the person is the first member of their organisation.

    By membership order when they have one, otherwise (an account created
    before its membership, as direct sign-up does) by account order within
    the domain.
    """
    from models import TenantMembership, User

    tenant = tenant if tenant is not None else _organisation_of(user)
    if tenant is not None:
        membership = TenantMembership.query.filter_by(user_id=user.id, tenant_id=tenant.id).first()
        if membership is not None:
            return TenantMembership.query.filter(
                TenantMembership.tenant_id == tenant.id,
                TenantMembership.id < membership.id
            ).count() == 0
        if TenantMembership.query.filter_by(tenant_id=tenant.id).count() > 0:
            return False
    return User.query.filter(User.sso_domain == user.sso_domain, User.id < user.id).count() == 0


def _member_count(user, tenant):
    from models import TenantMembership, User
    if tenant is not None:
        members = TenantMembership.query.filter_by(tenant_id=tenant.id).count()
        if members:
            return members
    return User.query.filter(User.sso_domain == user.sso_domain,
                             User.is_anonymized.isnot(True)).count()


def _support_email():
    from models import SystemConfig
    return SystemConfig.get(SystemConfig.KEY_SUPPORT_EMAIL, SystemConfig.DEFAULT_SUPPORT_EMAIL) or None


def _integrations_available():
    """The integrations this edition and installation offer, as the welcome names them."""
    try:
        from feature_flags import is_slack_enabled, is_teams_enabled, is_ai_enabled
        from models import SystemConfig
    except Exception:
        return []
    names = []
    if is_slack_enabled():
        names.append('Slack')
    if is_teams_enabled():
        names.append('Microsoft Teams')
    if (is_ai_enabled()
            and SystemConfig.get_bool(SystemConfig.KEY_AI_FEATURES_ENABLED, SystemConfig.DEFAULT_AI_FEATURES_ENABLED)
            and SystemConfig.get_bool(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, SystemConfig.DEFAULT_AI_MCP_SERVER_ENABLED)):
        names.append('an AI assistant through MCP')
    return names


def _naive_utc(value):
    """A stored or computed time as naive UTC, the way the database columns hold it."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def welcomes_since():
    """When migration 2.11.0 was applied (naive UTC), or None if that cannot be read.

    Read from schema_migrations.applied_at, which the database fills with its
    CURRENT_TIMESTAMP (UTC on SQLite; the session time zone on PostgreSQL,
    UTC on the production server).
    """
    from models import db
    try:
        value = db.session.execute(
            db.text("SELECT applied_at FROM schema_migrations WHERE version = :version"),
            {'version': WELCOME_MIGRATION_VERSION}
        ).scalar()
        return _naive_utc(value)
    except Exception as e:
        db.session.rollback()
        logger.warning(f"Could not read when migration {WELCOME_MIGRATION_VERSION} was applied: {type(e).__name__}")
        return None


def welcome_window_open(user, now=None):
    """Whether the account may still be welcomed: created after migration 2.11.0
    was applied and less than 30 days ago. False when either cannot be read."""
    since = welcomes_since()
    created = _naive_utc(getattr(user, 'created_at', None))
    if since is None or created is None:
        return False
    now = _naive_utc(now or datetime.now(timezone.utc))
    return created > since and now - created < WELCOME_MAX_ACCOUNT_AGE


def address_proven(user):
    """Whether someone has shown they control the account's address.

    Proven: the address was verified (the verification link, a set-up or
    recovery link, or an administrator's approval followed by its link), or
    an identity provider vouches for it (organisation SSO, Google, Microsoft,
    Slack or Teams sign-in). Accounts made from a typed address while email
    verification is off are stamped at creation and never reach this check.
    """
    return bool(
        user.email_verified
        or user.sso_subject
        or user.aad_object_id
        or user.auth_type in ('sso', 'teams')
    )


def _usable_address(user):
    return bool(user and user.email) and not user.is_anonymized and user.deleted_at is None \
        and not user.email.endswith(PLACEHOLDER_EMAIL_SUFFIX)


# ==================== 1. The welcome email ====================

def welcome_on_sign_in(user):
    """Called by auth.start_user_session() on every web sign-in. Cheap when not due.

    Schedules the welcome for after the response when the account has never
    had one. Never raises.
    """
    try:
        if user is None or getattr(user, 'welcome_email_sent_at', None) is not None:
            return
        from flask import g, has_request_context
        if has_request_context():
            if getattr(g, '_welcome_scheduled_for', None) == user.id:
                return
            g._welcome_scheduled_for = user.id
        _after_response(send_welcome_if_due, user.id, _base_url())
    except Exception as e:
        logger.error(f"Scheduling the welcome email failed: {type(e).__name__}: {e}")


def claim_welcome(user_id):
    """Stamp the account as welcomed if nobody has. True for the one caller that stamped it."""
    from sqlalchemy import update
    from models import db, User

    result = db.session.execute(
        update(User)
        .where(User.id == user_id, User.welcome_email_sent_at.is_(None))
        .values(welcome_email_sent_at=datetime.now(timezone.utc))
        .execution_options(synchronize_session=False)
    )
    db.session.commit()
    return result.rowcount == 1


def release_welcome(user_id):
    """Undo a claim whose email could not be sent, so the next sign-in tries again."""
    from sqlalchemy import update
    from models import db, User

    db.session.execute(
        update(User).where(User.id == user_id)
        .values(welcome_email_sent_at=None)
        .execution_options(synchronize_session=False)
    )
    db.session.commit()


def send_welcome_if_due(user_id, base_url=''):
    """Send the welcome email if it is still due. Returns True if it was sent.

    Stamped without sending, so it is never considered again, when the
    account was not created after migration 2.11.0 was applied, is 30 days
    old or more, or its address is not proven. Not stamped (so it can go out
    on a later sign-in, until the account is 30 days old) when no system
    email is configured or the account has no real address. Claimed before
    sending; released again if the send fails.
    """
    from models import db, User
    from notifications import build_welcome_email, send_email

    user = db.session.get(User, user_id)
    if user is None or user.welcome_email_sent_at is not None:
        return False

    if not welcome_window_open(user):
        claim_welcome(user_id)
        logger.info(f"Welcome email for user {user_id} not sent: account predates the welcome or is 30 days old")
        return False
    if not address_proven(user):
        claim_welcome(user_id)
        logger.info(f"Welcome email for user {user_id} not sent: the address is not proven")
        return False
    if not _usable_address(user):
        return False

    email_config = _system_email_config()
    if not email_config:
        logger.info("Welcome email not sent: no system email is configured")
        return False

    if not claim_welcome(user_id):
        return False  # another sign-in got there first

    try:
        user = db.session.get(User, user_id)
        tenant = _organisation_of(user)
        domain = tenant.domain if tenant else user.sso_domain
        first = is_first_member(user, tenant)
        subject, html, text = build_welcome_email(
            first_name=user.first_name or (user.get_full_name() or '').split(' ')[0] or None,
            organisation_name=(tenant.name if tenant and tenant.name else domain),
            organisation_url=f"{base_url}/{domain}",
            new_decision_url=f"{base_url}/{domain}/decision/new",
            login_url=f"{base_url}/{domain}/login",
            settings_url=f"{base_url}/{domain}/admin",
            is_first_member=first,
            integrations=_integrations_available() if first else (),
            support_email=_support_email(),
            app_name=APP_NAME,
        )
        sent = bool(send_email(email_config, user.email, subject, html, text))
    except Exception as e:
        logger.error(f"Welcome email for user {user_id} failed: {type(e).__name__}: {e}")
        db.session.rollback()
        sent = False

    if not sent:
        release_welcome(user_id)
        return False
    logger.info(f"Welcome email sent to user {user_id}")
    return True


# ==================== 2. The operator's sign-up notice ====================

def signup_notifications_enabled():
    from models import SystemConfig
    return SystemConfig.get_bool(SystemConfig.KEY_SIGNUP_NOTIFICATIONS_ENABLED,
                                 SystemConfig.DEFAULT_SIGNUP_NOTIFICATIONS_ENABLED)


def account_created(user, channel):
    """Tell the operator that `user`'s account was just created. Call after the commit.

    `channel` is a key of CHANNEL_LABELS. Never raises.
    """
    try:
        if user is None or getattr(user, 'id', None) is None:
            return
        created_at = datetime.now(timezone.utc)
        _after_response(send_signup_notification, user.id, channel, _base_url(), created_at.isoformat())
    except Exception as e:
        logger.error(f"Scheduling the sign-up notification failed: {type(e).__name__}: {e}")


def send_signup_notification(user_id, channel, base_url='', created_at_iso=None):
    """Send the operator's notice for one new account. Returns True if it was sent."""
    from models import db, SystemConfig, User
    from notifications import build_signup_notification_email, send_email

    if not signup_notifications_enabled():
        return False
    recipient = (SystemConfig.get(SystemConfig.KEY_SUPER_ADMIN_EMAIL, default='') or '').strip()
    if not recipient:
        return False
    email_config = _system_email_config()
    if not email_config:
        from notifications import log_system_email_unavailable
        log_system_email_unavailable('sign-up notice')
        return False

    user = db.session.get(User, user_id)
    if user is None:
        return False

    hour_ago = _naive_utc(datetime.now(timezone.utc) - timedelta(hours=1))
    recent = User.query.filter(User.created_at >= hour_ago).count()
    if recent > SIGNUP_NOTICE_HOURLY_LIMIT:
        logger.warning(f"Sign-up notification for user {user_id} not sent: {recent} accounts were created "
                       f"in the last hour (more than {SIGNUP_NOTICE_HOURLY_LIMIT})")
        return False

    tenant = _organisation_of(user)
    domain = tenant.domain if tenant else user.sso_domain
    created_at = datetime.fromisoformat(created_at_iso) if created_at_iso else datetime.now(timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)

    subject, html, text = build_signup_notification_email(
        name=user.get_full_name(),
        email=user.email,
        organisation_name=(tenant.name if tenant and tenant.name else domain),
        organisation_domain=domain,
        channel_label=CHANNEL_LABELS.get(channel, channel),
        is_new_organisation=is_first_member(user, tenant),
        member_count=_member_count(user, tenant),
        created_at_utc=created_at.astimezone(timezone.utc),
        tenants_url=f"{base_url}/superadmin/tenants" if base_url else None,
        app_name=APP_NAME,
    )
    sent = bool(send_email(email_config, recipient, subject, html, text))
    if not sent:
        logger.warning(f"Sign-up notification for user {user_id} could not be sent")
    return sent
