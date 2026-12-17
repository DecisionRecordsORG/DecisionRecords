"""
v1.5 Governance Module

Implements tiered admin permissions, high-impact settings guards,
and automatic role upgrades.
"""
import logging
from datetime import datetime, timezone

import sqlalchemy as sa

from models import (
    db, Tenant, TenantMembership, TenantSettings, AuditLog,
    MaturityState, GlobalRole
)

logger = logging.getLogger(__name__)


# =============================================================================
# Membership of one's own organisation
# =============================================================================

def normalised_domain(domain):
    """A domain as it is compared when finding a person's own organisation:
    surrounding spaces removed, lower case. None for an empty value.

    The same rule as the SQL used for it (`domain_match_key`, and migration
    2.14.0): only the space character is trimmed, as SQL TRIM does on SQLite
    and PostgreSQL, not tabs or newlines. Domains are ASCII (international
    names are stored in their punycode form), where Python's lower() and SQL
    LOWER agree.
    """
    if not domain:
        return None
    return domain.strip(' ').lower() or None


def domain_match_key(column):
    """The SQL expression of normalised_domain for a domain column."""
    return sa.func.lower(sa.func.trim(column))


def ai_switched_off(user_id):
    """Whether the person switched "AI Processing" off themselves (a stored
    withdrawn `ai_processing` consent; one row per person and type)."""
    from models import UserConsent
    if user_id is None:
        return False
    return UserConsent.query.filter_by(
        user_id=user_id, consent_type=UserConsent.CONSENT_AI_PROCESSING, granted=False
    ).first() is not None


def revoke_keys_refused_without_membership(user_id, tenant_id):
    """Revoke the person's unrevoked, unexpired API keys for `tenant_id`.

    Called when a membership is created for a person who had none: every key
    they hold for that organisation was refused until now (an API key works
    only for a member, AIApiKeyService.resolve_owner), and must not start
    working without anyone deciding so. They can create a new one. Revoked
    keys are marked the way the application marks them (`revoked_at`), so
    retention deletes them later. Returns the number revoked.
    """
    # The table is part of the core models (db.create_all makes it in both
    # editions), so it is there; no existence check, which would need a
    # connection of its own outside the caller's transaction.
    from models import AIApiKey
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return AIApiKey.query.filter(
        AIApiKey.user_id == user_id,
        AIApiKey.tenant_id == tenant_id,
        AIApiKey.revoked_at.is_(None),
        sa.or_(AIApiKey.expires_at.is_(None), AIApiKey.expires_at > now),
    ).update({AIApiKey.revoked_at: now}, synchronize_session=False)


def ensure_membership(user, tenant, role=GlobalRole.USER):
    """Make `user` a member of `tenant` with `role` unless they already are one.

    An existing membership is returned as it is: its role and AI choice are
    never changed here. A new one carries the person's own "AI Processing"
    choice: a person who switched it off while they had no membership has a
    stored withdrawn consent and no membership to hold it, so the new
    membership starts with `ai_opt_out` set. Keys the person already held for
    the organisation were refused without a membership and are revoked
    (revoke_keys_refused_without_membership). The new row is added to the
    session and not committed, so it lands in the caller's transaction
    together with the account change that made the person a member. The
    caller decides the role; every path that admits an ordinary member passes
    the default.

    Returns the membership, or None when there is no user or tenant. A
    membership created by this call has `created_now` set to True.
    """
    if user is None or tenant is None:
        return None
    if user.id is None:
        db.session.flush()
    membership = TenantMembership.query.filter_by(user_id=user.id, tenant_id=tenant.id).first()
    if membership is not None:
        return membership
    membership = TenantMembership(
        user_id=user.id,
        tenant_id=tenant.id,
        global_role=role,
        joined_at=datetime.now(timezone.utc),
        ai_opt_out=ai_switched_off(user.id),
    )
    db.session.add(membership)
    # Read by callers that commit only when a row was added (the sign-in
    # repair). `membership in db.session.new` is not reliable: the key revoke
    # below autoflushes, after which the row is no longer "new".
    membership.created_now = True
    revoked = revoke_keys_refused_without_membership(user.id, tenant.id)
    if revoked:
        logger.info(f"Revoked {revoked} API key(s) of user {user.id} that were refused "
                    f"without a membership of tenant {tenant.id}")
    return membership


def own_organisation(user):
    """The tenant of the account's domain, or None.

    A tenant whose domain is exactly the account's domain is the one. Otherwise
    domains are compared trimmed of spaces and in lower case
    (normalised_domain). Deleted tenants are ignored. When two tenants match
    that way (domains differing only by case or by surrounding spaces) and
    neither is exact, there is no safe choice and None is returned. Migration
    2.14.0 applies the same rule.
    """
    domain = normalised_domain(getattr(user, 'sso_domain', None))
    if domain is None:
        return None
    exact = Tenant.query.filter(
        Tenant.domain == user.sso_domain, Tenant.deleted_at.is_(None)).first()
    if exact is not None:
        return exact
    tenants = Tenant.query.filter(
        domain_match_key(Tenant.domain) == domain,
        Tenant.deleted_at.is_(None)
    ).limit(2).all()
    if len(tenants) != 1:
        if tenants:
            logger.warning(f"User {user.id}: more than one organisation matches the domain; "
                           "no membership added")
        return None
    return tenants[0]


def may_join_own_organisation(user):
    """Whether an account may be given a membership of its own organisation
    here: not anonymised, not deleted, not waiting for deletion, and not a
    Microsoft Teams placeholder (an address ending in PLACEHOLDER_EMAIL_SUFFIX,
    which no one reads). The same accounts migration 2.14.0 leaves out. A
    person who cancels a deletion request gets the membership at their next
    sign-in (repair_own_membership_on_sign_in)."""
    from models import PLACEHOLDER_EMAIL_SUFFIX
    if user.is_anonymized or user.deleted_at is not None or user.deletion_requested_at is not None:
        return False
    return not (user.email or '').lower().endswith(PLACEHOLDER_EMAIL_SUFFIX.lower())


def repair_own_membership_on_sign_in(user):
    """Add the membership of their own organisation that a signed-in account lacks.

    Sign-in paths that do not settle the membership themselves (password,
    passkey, a set-up link, passkey registration, direct sign-up) call this.
    An account left without one (a tenant restored after migration 2.14.0, a
    path not yet known) is repaired the next time the person signs in. It
    runs after the sign-in's own commit, as a commit of its own, and never
    fails the sign-in: on any error it is undone and logged (the error class
    only), and the sign-in stands. It commits only when a membership was
    created (`created_now`).
    """
    try:
        membership = ensure_own_organisation_membership(user)
        if membership is not None and getattr(membership, 'created_now', False):
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Membership repair at sign-in failed: {type(e).__name__}")


def ensure_own_organisation_membership(user):
    """Make an admitted account an ordinary member of its own organisation.

    The own organisation is the tenant of the account's domain
    (`users.sso_domain`, compared trimmed and in lower case), if exactly one
    such tenant exists and it is not deleted (own_organisation). Used where an
    account is created or let in without going through a path that settles
    the membership itself: an access request approved by an administrator or
    automatically, the organisation's own SSO (OIDC) sign-in, email sign-up
    for an address that already has an account, password and passkey sign-in
    (repair), and the Teams bot for a person it already knows. Decision emails
    are addressed by membership (notifications._decision_recipients), so an
    account without one hears nothing.

    The role is always the ordinary member role. Nothing here makes anyone an
    administrator: an account that is an administrator by the older
    `users.is_admin` column stays one through that column (auth.is_tenant_admin).
    An account that may not join (may_join_own_organisation: anonymised,
    deleted, waiting for deletion, Teams placeholder) is left alone. An existing
    membership is kept as it is. Not committed: see ensure_membership, which
    also carries over a withdrawn AI consent and revokes keys that were
    refused.

    Returns the membership, or None when nothing was done.
    """
    if user is None or not user.sso_domain:
        return None
    if not may_join_own_organisation(user):
        return None
    tenant = own_organisation(user)
    if tenant is None:
        return None
    return ensure_membership(user, tenant)


# =============================================================================
# High-Impact Settings Guard (Phase 1.1)
# =============================================================================

HIGH_IMPACT_SETTINGS = {
    'allow_registration': {
        'restricted_value': False,
        'description': 'Disable open registration'
    },
    'require_approval': {
        'restricted_value': True,
        'description': 'Enable approval-only access'
    }
}


def can_modify_high_impact_setting(tenant, user_membership, setting_name=None, new_value=None):
    """
    Check if high-impact settings can be modified.

    High-impact settings:
    - Disable registration (allow_registration = false)
    - Enable approval-only (require_approval = true)

    Required conditions (any one):
    - Tenant is MATURE
    - 2+ ADMINs
    - 1 ADMIN + 1 STEWARD

    Args:
        tenant: Tenant object
        user_membership: TenantMembership of the acting user
        setting_name: Optional - specific setting being changed
        new_value: Optional - new value for the setting

    Returns:
        tuple: (allowed: bool, error_info: dict or None)
    """
    # Check if user has permission to change settings at all (must check this first)
    if not user_membership.can_change_tenant_settings:
        return False, {
            'error': 'Permission denied',
            'reason': 'Only full administrators can change tenant settings',
            'user_role': user_membership.global_role.value
        }

    # If this is not a high-impact setting, allow it (no governance check needed)
    if setting_name and setting_name not in HIGH_IMPACT_SETTINGS:
        return True, None

    # If setting_name is provided, check if the new_value is the restricted value
    if setting_name and setting_name in HIGH_IMPACT_SETTINGS:
        restricted_value = HIGH_IMPACT_SETTINGS[setting_name]['restricted_value']
        if new_value != restricted_value:
            # Setting is high-impact but not being set to the restricted value
            return True, None

    # Mature tenants can modify any setting
    if tenant.maturity_state == MaturityState.MATURE:
        return True, None

    # Count admins and stewards
    admin_count = TenantMembership.query.filter_by(
        tenant_id=tenant.id,
        global_role=GlobalRole.ADMIN
    ).count()

    steward_count = TenantMembership.query.filter_by(
        tenant_id=tenant.id,
        global_role=GlobalRole.STEWARD
    ).count()

    # Check governance requirements
    if admin_count >= 2:
        return True, None

    if admin_count >= 1 and steward_count >= 1:
        return True, None

    # Not allowed - return helpful message
    requirements = ['Wait for tenant to mature (age or user count)']
    if admin_count < 2:
        requirements.append(f'Add {2 - admin_count} more admin(s)')
    if admin_count >= 1 and steward_count == 0:
        requirements.append('Add a steward')

    return False, {
        'error': 'Cannot modify restrictive settings yet',
        'reason': 'Tenant governance requirements not met',
        'current_state': {
            'maturity': tenant.maturity_state.value,
            'admin_count': admin_count,
            'steward_count': steward_count,
        },
        'requirements': requirements,
        'help': 'High-impact settings require multiple admins or tenant maturity to prevent accidental lockout.'
    }


# =============================================================================
# Provisional Admin Restrictions (Phase 1.2)
# =============================================================================

PROVISIONAL_ADMIN_RESTRICTIONS = [
    ('allow_registration', False, 'Cannot disable open registration'),
    ('require_approval', True, 'Cannot enable approval-only access'),
]


def is_restricted_for_provisional_admin(setting_name, new_value, membership):
    """
    Check if a setting change is restricted for provisional admins.

    Args:
        setting_name: Name of the setting
        new_value: New value being set
        membership: TenantMembership of the acting user

    Returns:
        tuple: (is_restricted: bool, reason: str or None)
    """
    if membership.global_role != GlobalRole.PROVISIONAL_ADMIN:
        return False, None

    for (restricted_setting, restricted_value, reason) in PROVISIONAL_ADMIN_RESTRICTIONS:
        if setting_name == restricted_setting and new_value == restricted_value:
            return True, reason

    return False, None


def get_provisional_admin_restrictions(membership):
    """
    Get list of restrictions that apply to a provisional admin.

    Returns:
        list: List of restriction descriptions, or empty list if not provisional
    """
    if membership.global_role != GlobalRole.PROVISIONAL_ADMIN:
        return []

    return [reason for (_, _, reason) in PROVISIONAL_ADMIN_RESTRICTIONS]


# =============================================================================
# Automatic Role Upgrade (Phase 1.3)
# =============================================================================

def check_and_upgrade_provisional_admins(tenant, trigger_user_id=None):
    """
    Upgrade provisional admins to full admins when exit conditions are met.

    Exit conditions:
    1. A second Admin or Steward is assigned
    2. Tenant becomes MATURE (age, user count, or multi-admin)

    Args:
        tenant: Tenant to check
        trigger_user_id: User ID that triggered this check (for audit logging)

    Returns:
        list: List of user IDs that were upgraded
    """
    # Update tenant maturity first
    maturity_changed = tenant.update_maturity()

    if tenant.maturity_state == MaturityState.BOOTSTRAP:
        return []  # Still in bootstrap, no upgrades

    # Find provisional admins and upgrade them
    provisional_memberships = TenantMembership.query.filter_by(
        tenant_id=tenant.id,
        global_role=GlobalRole.PROVISIONAL_ADMIN
    ).all()

    upgraded_users = []

    for membership in provisional_memberships:
        old_role = membership.global_role
        membership.global_role = GlobalRole.ADMIN
        upgraded_users.append(membership.user_id)

        # Log the upgrade
        audit_entry = AuditLog(
            tenant_id=tenant.id,
            actor_user_id=trigger_user_id or membership.user_id,
            action_type=AuditLog.ACTION_PROMOTE_USER,
            target_entity='user',
            target_id=membership.user_id,
            details={
                'old_role': old_role.value,
                'new_role': GlobalRole.ADMIN.value,
                'trigger': 'maturity_upgrade',
                'tenant_maturity': tenant.maturity_state.value
            }
        )
        db.session.add(audit_entry)

    if upgraded_users:
        db.session.commit()

    return upgraded_users


def should_trigger_maturity_check(action, **kwargs):
    """
    Determine if an action should trigger a maturity check.

    Actions that can trigger maturity:
    - User joins tenant (user count threshold)
    - User promoted to steward/admin (multi-admin condition)

    Args:
        action: String describing the action
        **kwargs: Additional context

    Returns:
        bool: True if maturity check should run
    """
    maturity_triggers = [
        'user_joined',
        'user_promoted',
        'steward_assigned',
        'admin_assigned',
    ]
    return action in maturity_triggers


# =============================================================================
# Role Management
# =============================================================================

def can_promote_to_role(promoter_membership, target_role):
    """
    Check if a user can promote others to a specific role.

    Rules:
    - Only Admin can promote to Admin
    - Admin, Steward, Provisional Admin can promote to Steward
    - Anyone with admin privileges can demote (with restrictions)

    Args:
        promoter_membership: TenantMembership of the user doing the promotion
        target_role: GlobalRole being promoted to

    Returns:
        tuple: (allowed: bool, reason: str or None)
    """
    promoter_role = promoter_membership.global_role

    if target_role == GlobalRole.ADMIN:
        if promoter_role == GlobalRole.ADMIN:
            return True, None
        return False, 'Only full administrators can promote to admin role'

    if target_role == GlobalRole.STEWARD:
        if promoter_role in [GlobalRole.ADMIN, GlobalRole.STEWARD, GlobalRole.PROVISIONAL_ADMIN]:
            return True, None
        return False, 'Only administrators or stewards can promote to steward role'

    if target_role == GlobalRole.USER:
        # Demotion
        if promoter_membership.is_admin:
            return True, None
        return False, 'Only administrators can demote users'

    return False, 'Invalid target role'


def can_demote_user(demoter_membership, target_membership, tenant):
    """
    Check if a user can demote another user.

    Rules:
    - Steward cannot demote Admin
    - Admin cannot demote another Admin unless multi-admin conditions met
    - Cannot demote self if it would leave tenant without admin

    Args:
        demoter_membership: TenantMembership of the user doing the demotion
        target_membership: TenantMembership of the user being demoted
        tenant: Tenant object

    Returns:
        tuple: (allowed: bool, reason: str or None)
    """
    demoter_role = demoter_membership.global_role
    target_role = target_membership.global_role

    # Steward cannot demote admin
    if demoter_role == GlobalRole.STEWARD and target_role == GlobalRole.ADMIN:
        return False, 'Stewards cannot demote administrators'

    # Self-demotion check
    if demoter_membership.user_id == target_membership.user_id:
        # Check if this would leave tenant without admin
        admin_count = TenantMembership.query.filter(
            TenantMembership.tenant_id == tenant.id,
            TenantMembership.global_role.in_([GlobalRole.ADMIN, GlobalRole.PROVISIONAL_ADMIN])
        ).count()

        if admin_count <= 1:
            return False, 'Cannot demote yourself - tenant would have no administrator'

    # Admin demoting admin requires multi-admin
    if target_role == GlobalRole.ADMIN and demoter_role == GlobalRole.ADMIN:
        admin_count = TenantMembership.query.filter_by(
            tenant_id=tenant.id,
            global_role=GlobalRole.ADMIN
        ).count()

        if admin_count < 2:
            return False, 'Cannot demote another admin without multi-admin governance'

    return True, None


# =============================================================================
# Audit Logging Helpers
# =============================================================================

def log_admin_action(tenant_id, actor_user_id, action_type, target_entity=None,
                     target_id=None, details=None):
    """
    Create an audit log entry for an admin action.

    Args:
        tenant_id: ID of the tenant
        actor_user_id: ID of the user performing the action
        action_type: Type of action (use AuditLog.ACTION_* constants)
        target_entity: Type of entity affected (e.g., 'user', 'tenant_settings')
        target_id: ID of the affected entity
        details: Additional context as dict

    Returns:
        AuditLog: The created audit log entry
    """
    entry = AuditLog(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action_type=action_type,
        target_entity=target_entity,
        target_id=target_id,
        details=details
    )
    db.session.add(entry)
    return entry


def log_setting_change(tenant_id, actor_user_id, setting_name, old_value, new_value):
    """
    Log a tenant setting change.

    Args:
        tenant_id: ID of the tenant
        actor_user_id: ID of the user making the change
        setting_name: Name of the setting
        old_value: Previous value
        new_value: New value

    Returns:
        AuditLog: The created audit log entry
    """
    return log_admin_action(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action_type=AuditLog.ACTION_CHANGE_SETTING,
        target_entity='tenant_settings',
        target_id=tenant_id,
        details={
            'setting': setting_name,
            'old_value': old_value,
            'new_value': new_value
        }
    )
