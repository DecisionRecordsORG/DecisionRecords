import os
import enum
import json
import logging
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta, timezone
from sqlalchemy import event as sa_event
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from decision_relationships import (
    build_relationship_settings_payload,
    get_effective_relationship_catalog,
    get_relationship_type_config,
    normalize_relationship_settings,
)

db = SQLAlchemy()
logger = logging.getLogger(__name__)


# ============================================================================
# ENUMS for v1.5 Governance Model
# ============================================================================

class MaturityState(enum.Enum):
    """Tenant maturity states that control admin permissions."""
    BOOTSTRAP = 'bootstrap'  # Single admin, limited powers
    MATURE = 'mature'        # Full admin capabilities

class GlobalRole(enum.Enum):
    """User roles within a tenant."""
    USER = 'user'
    PROVISIONAL_ADMIN = 'provisional_admin'
    STEWARD = 'steward'
    ADMIN = 'admin'

class VisibilityPolicy(enum.Enum):
    """Space visibility policies."""
    TENANT_VISIBLE = 'tenant_visible'  # All tenant members see decisions
    SPACE_FOCUSED = 'space_focused'    # Default view scoped to space

class RequestStatus(enum.Enum):
    """Role request status."""
    PENDING = 'pending'
    APPROVED = 'approved'
    REJECTED = 'rejected'

class RequestedRole(enum.Enum):
    """Roles that can be requested."""
    STEWARD = 'steward'
    ADMIN = 'admin'


# EE:START - AI/LLM Enums
# ============================================================================
# ENUMS for AI/LLM Integration (Enterprise Edition)
# ============================================================================

class LLMProvider(enum.Enum):
    """Supported LLM providers for AI features."""
    NONE = 'none'
    OPENAI = 'openai'
    ANTHROPIC = 'anthropic'
    AZURE_OPENAI = 'azure_openai'
    CUSTOM = 'custom'


class AIChannel(enum.Enum):
    """Channels through which AI interactions occur."""
    SLACK = 'slack'
    MCP = 'mcp'
    API = 'api'
    WEB = 'web'


class AIAction(enum.Enum):
    """Types of AI actions for logging."""
    SEARCH = 'search'
    READ = 'read'
    CREATE = 'create'
    UPDATE = 'update'
    SUMMARIZE = 'summarize'
# EE:END - AI/LLM Enums


# Default master account credentials
DEFAULT_MASTER_USERNAME = os.environ.get('MASTER_USERNAME', 'admin')
DEFAULT_MASTER_PASSWORD = os.environ.get('MASTER_PASSWORD', 'changeme')
INSECURE_DEFAULT_MASTER_PASSWORD = 'changeme'


def is_testing_environment():
    """Return True when running under the automated test harness."""
    return (
        os.environ.get('FLASK_ENV') == 'testing'
        or os.environ.get('TESTING', '').lower() in {'1', 'true', 'yes'}
    )


def get_bootstrap_master_password():
    """Return the configured bootstrap password, or None when bootstrap is disabled."""
    if is_testing_environment():
        return DEFAULT_MASTER_PASSWORD

    explicit_password = os.environ.get('MASTER_PASSWORD')
    if explicit_password and explicit_password != INSECURE_DEFAULT_MASTER_PASSWORD:
        return explicit_password

    return None


class SystemConfig(db.Model):
    """Global system configuration managed by super admin."""

    __tablename__ = 'system_config'

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), nullable=False, unique=True)
    value = db.Column(db.String(500), nullable=True)
    description = db.Column(db.String(500), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Default configuration keys
    KEY_EMAIL_VERIFICATION_REQUIRED = 'email_verification_required'
    KEY_SUPER_ADMIN_EMAIL = 'super_admin_notification_email'
    # Email the super admin notification address when an account is created
    KEY_SIGNUP_NOTIFICATIONS_ENABLED = 'signup_notifications_enabled'
    DEFAULT_SIGNUP_NOTIFICATIONS_ENABLED = True
    KEY_SUPPORT_EMAIL = 'support_email'  # Email address for contact form submissions
    KEY_SUPPORT_URL = 'support_url'  # Address of the help link's support page, or "none" to hide the link
    KEY_ADMIN_SESSION_TIMEOUT_HOURS = 'admin_session_timeout_hours'
    KEY_USER_SESSION_TIMEOUT_HOURS = 'user_session_timeout_hours'

    # Licensing configuration keys
    KEY_MAX_USERS_PER_TENANT = 'max_users_per_tenant'
    KEY_LICENSE_ACCEPTED = 'license_accepted'  # Whether BSL 1.1 license has been accepted
    KEY_LICENSE_ACCEPTED_BY = 'license_accepted_by'  # Email of who accepted
    KEY_LICENSE_ACCEPTED_AT = 'license_accepted_at'  # When license was accepted

    # Analytics configuration keys
    KEY_ANALYTICS_ENABLED = 'analytics_enabled'
    KEY_ANALYTICS_HOST = 'analytics_host'
    KEY_ANALYTICS_API_KEY = 'analytics_api_key'  # For self-hosted (fallback storage)
    KEY_ANALYTICS_PERSON_PROFILING = 'analytics_person_profiling'
    KEY_ANALYTICS_EVENT_MAPPINGS = 'analytics_event_mappings'
    KEY_ANALYTICS_EXCEPTION_CAPTURE = 'analytics_exception_capture'

    # Default values
    DEFAULT_ADMIN_SESSION_TIMEOUT = 1  # 1 hour for super admin
    DEFAULT_USER_SESSION_TIMEOUT = 8   # 8 hours for regular users
    DEFAULT_MAX_USERS_PER_TENANT = 25  # Free tier limit (0 = unlimited)
    # Where the contact, sponsorship and feedback forms are emailed until a
    # super admin saves a Contact Form Email. The address the public pages give.
    DEFAULT_SUPPORT_EMAIL = 'contact@decisionrecords.org'

    # Analytics defaults
    DEFAULT_ANALYTICS_ENABLED = False  # OFF by default (opt-in)
    DEFAULT_ANALYTICS_HOST = 'https://eu.i.posthog.com'
    DEFAULT_ANALYTICS_PERSON_PROFILING = False  # Privacy-first
    DEFAULT_ANALYTICS_EXCEPTION_CAPTURE = False  # OFF by default

    # Cloudflare security configuration keys
    KEY_CLOUDFLARE_ORIGIN_CHECK_ENABLED = 'cloudflare_origin_check_enabled'
    KEY_CLOUDFLARE_ACCESS_ENABLED = 'cloudflare_access_enabled'
    KEY_CLOUDFLARE_ACCESS_TEAM_DOMAIN = 'cloudflare_access_team_domain'
    KEY_CLOUDFLARE_ACCESS_AUD = 'cloudflare_access_aud'
    KEY_CLOUDFLARE_ACCESS_PROTECTED_PATHS = 'cloudflare_access_protected_paths'

    # Cloudflare defaults
    DEFAULT_CLOUDFLARE_ORIGIN_CHECK_ENABLED = True  # ON by default - block direct IP access
    DEFAULT_CLOUDFLARE_ACCESS_ENABLED = False  # OFF by default until configured
    DEFAULT_CLOUDFLARE_ACCESS_PROTECTED_PATHS = '/superadmin,/superadmin/*'  # Comma-separated

    # Log forwarding configuration keys (OpenTelemetry/OTLP)
    KEY_LOG_FORWARDING_ENABLED = 'log_forwarding_enabled'
    KEY_LOG_FORWARDING_ENDPOINT_URL = 'log_forwarding_endpoint_url'
    KEY_LOG_FORWARDING_AUTH_TYPE = 'log_forwarding_auth_type'
    KEY_LOG_FORWARDING_AUTH_HEADER_NAME = 'log_forwarding_auth_header_name'
    KEY_LOG_FORWARDING_API_KEY = 'log_forwarding_api_key'  # Fallback storage (prefer Key Vault)
    KEY_LOG_FORWARDING_LOG_LEVEL = 'log_forwarding_log_level'
    KEY_LOG_FORWARDING_SERVICE_NAME = 'log_forwarding_service_name'
    KEY_LOG_FORWARDING_ENVIRONMENT = 'log_forwarding_environment'
    KEY_LOG_FORWARDING_CUSTOM_HEADERS = 'log_forwarding_custom_headers'

    # Log forwarding defaults
    DEFAULT_LOG_FORWARDING_ENABLED = False
    DEFAULT_LOG_FORWARDING_AUTH_TYPE = 'api_key'  # api_key, bearer, header, none
    DEFAULT_LOG_FORWARDING_LOG_LEVEL = 'INFO'  # DEBUG, INFO, WARNING, ERROR
    DEFAULT_LOG_FORWARDING_SERVICE_NAME = 'architecture-decisions'
    DEFAULT_LOG_FORWARDING_ENVIRONMENT = 'production'

    # AI/LLM Integration configuration keys (Super Admin level)
    KEY_AI_FEATURES_ENABLED = 'ai_features_enabled'  # Master switch for all AI features
    KEY_AI_SLACK_BOT_ENABLED = 'ai_slack_bot_enabled'  # Slack natural language queries
    KEY_AI_MCP_SERVER_ENABLED = 'ai_mcp_server_enabled'  # MCP server for developer tools
    KEY_AI_EXTERNAL_API_ENABLED = 'ai_external_api_enabled'  # API for custom GPTs/agents
    KEY_AI_ASSISTED_CREATION_ENABLED = 'ai_assisted_creation_enabled'  # LLM-assisted decision creation
    KEY_AI_LLM_PROVIDER = 'ai_llm_provider'  # none, openai, anthropic, azure_openai, custom
    KEY_AI_LLM_MODEL = 'ai_llm_model'  # Model identifier (e.g., gpt-4o, claude-3-sonnet)
    KEY_AI_LLM_API_KEY_SECRET = 'ai_llm_api_key_secret'  # Key Vault secret name for LLM API key
    KEY_AI_LLM_ENDPOINT = 'ai_llm_endpoint'  # Custom endpoint URL (for Azure/custom providers)

    # AI/LLM defaults - all OFF by default (opt-in only)
    DEFAULT_AI_FEATURES_ENABLED = False
    DEFAULT_AI_SLACK_BOT_ENABLED = False
    DEFAULT_AI_MCP_SERVER_ENABLED = False
    DEFAULT_AI_EXTERNAL_API_ENABLED = False
    DEFAULT_AI_ASSISTED_CREATION_ENABLED = False
    DEFAULT_AI_LLM_PROVIDER = 'none'

    # Data retention configuration keys (automatic erasure of expired data)
    KEY_RETENTION_AUTO_RUN_ENABLED = 'retention_auto_run_enabled'
    KEY_RETENTION_LIMIT_ACCOUNTS = 'retention_limit_accounts'
    KEY_RETENTION_LIMIT_DECISIONS = 'retention_limit_decisions'
    KEY_RETENTION_LIMIT_TENANTS = 'retention_limit_tenants'
    KEY_RETENTION_BACKLOG_DAYS = 'retention_backlog_days'

    # Data retention defaults. A limit is the most items one automatic run may
    # anonymise or erase in that category; above it the run holds the category
    # back for a super admin. The reasoning is in retention.py.
    DEFAULT_RETENTION_AUTO_RUN_ENABLED = True
    DEFAULT_RETENTION_LIMIT_ACCOUNTS = 10
    DEFAULT_RETENTION_LIMIT_DECISIONS = 50
    DEFAULT_RETENTION_LIMIT_TENANTS = 1
    DEFAULT_RETENTION_BACKLOG_DAYS = 7

    @staticmethod
    def get(key, default=None):
        """Get a configuration value."""
        config = SystemConfig.query.filter_by(key=key).first()
        if config:
            return config.value
        return default

    @staticmethod
    def get_bool(key, default=False):
        """Get a configuration value as boolean."""
        value = SystemConfig.get(key)
        if value is None:
            return default
        return value.lower() in ('true', '1', 'yes', 'on')

    @staticmethod
    def get_int(key, default=0):
        """Get a configuration value as integer."""
        value = SystemConfig.get(key)
        if value is None:
            return default
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def set(key, value, description=None):
        """Set a configuration value."""
        config = SystemConfig.query.filter_by(key=key).first()
        if config:
            config.value = str(value)
            if description:
                config.description = description
        else:
            config = SystemConfig(key=key, value=str(value), description=description)
            db.session.add(config)
        db.session.commit()
        return config

    def to_dict(self):
        return {
            'id': self.id,
            'key': self.key,
            'value': self.value,
            'description': self.description,
            'updated_at': self.updated_at.isoformat()
        }


class MasterAccount(db.Model):
    """Master account for system administration with local authentication."""

    __tablename__ = 'master_accounts'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(255), nullable=True, default='System Administrator')
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    last_login = db.Column(db.DateTime, nullable=True)

    def set_password(self, password):
        """Hash and set the password."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        """Check if the provided password matches."""
        return check_password_hash(self.password_hash, password)

    def uses_insecure_default_password(self):
        """Check whether this account still uses the well-known bootstrap password."""
        return self.check_password(INSECURE_DEFAULT_MASTER_PASSWORD)

    @staticmethod
    def bootstrap_password_configured():
        """Return True when super admin bootstrap is allowed in this environment."""
        return get_bootstrap_master_password() is not None

    def to_dict(self):
        return {
            'id': self.id,
            'username': self.username,
            'name': self.name,
            'is_master': True,
            'is_admin': True,
            'created_at': self.created_at.isoformat(),
            'last_login': self.last_login.isoformat() if self.last_login else None,
        }

    @staticmethod
    def create_default_master(db_session):
        """Create the default master account if it doesn't exist."""
        existing = MasterAccount.query.filter_by(username=DEFAULT_MASTER_USERNAME).first()
        if existing:
            bootstrap_password = get_bootstrap_master_password()
            if (
                bootstrap_password
                and bootstrap_password != INSECURE_DEFAULT_MASTER_PASSWORD
                and existing.uses_insecure_default_password()
            ):
                existing.set_password(bootstrap_password)
                db_session.commit()
                logger.info("Rotated bootstrap super admin password from configured environment variable")
            return existing

        bootstrap_password = get_bootstrap_master_password()
        if not bootstrap_password:
            logger.warning(
                "MASTER_PASSWORD is not configured securely; skipping automatic super admin bootstrap"
            )
            return None

        master = MasterAccount(
            username=DEFAULT_MASTER_USERNAME,
            name='System Administrator'
        )
        master.set_password(bootstrap_password)
        db_session.add(master)

        try:
            db_session.commit()
            return master
        except IntegrityError:
            db_session.rollback()
            existing = MasterAccount.query.filter_by(username=DEFAULT_MASTER_USERNAME).first()
            if existing:
                return existing
            raise


# ============================================================================
# v1.5 GOVERNANCE MODELS
# ============================================================================

# Team size ranges offered wherever a team is asked how big it is.
# Stored as the short code; the label is what people see.
TEAM_SIZE_OPTIONS = (
    ('1-5', '1 to 5 people'),
    ('6-25', '6 to 25 people'),
    ('26-100', '26 to 100 people'),
    ('101-500', '101 to 500 people'),
    ('501+', 'More than 500 people'),
)
TEAM_SIZE_CODES = tuple(code for code, _label in TEAM_SIZE_OPTIONS)
TEAM_FOCUS_MAX_LENGTH = 200


def team_size_label(code):
    """Label for a team size code, or None for a missing or unknown code."""
    return dict(TEAM_SIZE_OPTIONS).get(code)


class Tenant(db.Model):
    """
    Tenant represents an organization/domain in the multi-tenant system.

    Key invariants:
    - A Tenant is identified by domain, not by a user
    - A Tenant always has at least one default Space
    - No tenant is ever "owned" by a user
    """
    __tablename__ = 'tenants'

    id = db.Column(db.Integer, primary_key=True)
    domain = db.Column(db.String(255), nullable=False, unique=True, index=True)
    name = db.Column(db.String(255), nullable=True)  # Display name (defaults to domain)
    status = db.Column(db.String(20), default='active')  # active, suspended
    maturity_state = db.Column(db.Enum(MaturityState), default=MaturityState.BOOTSTRAP)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    # Maturity thresholds (can be overridden by super admin)
    maturity_age_days = db.Column(db.Integer, default=14)
    maturity_user_threshold = db.Column(db.Integer, default=5)

    # Soft-delete fields for tenant deletion
    deleted_at = db.Column(db.DateTime, nullable=True)  # When tenant was soft-deleted
    deleted_by_admin = db.Column(db.String(255), nullable=True)  # Super admin who deleted (username or identifier)
    deletion_expires_at = db.Column(db.DateTime, nullable=True)  # When deletion becomes permanent (default: 30 days)

    # AI/LLM Integration settings (Tenant Admin level)
    # These only apply if Super Admin has enabled the corresponding feature globally
    ai_features_enabled = db.Column(db.Boolean, default=False)  # Master switch for tenant
    ai_slack_queries_enabled = db.Column(db.Boolean, default=False)  # Allow Slack AI queries
    ai_assisted_creation_enabled = db.Column(db.Boolean, default=False)  # Allow AI-assisted decision creation
    ai_external_access_enabled = db.Column(db.Boolean, default=False)  # Allow external AI API access
    ai_require_anonymization = db.Column(db.Boolean, default=True)  # Require PII anonymization before LLM
    ai_log_interactions = db.Column(db.Boolean, default=True)  # Log all AI interactions for audit

    # Team profile: two optional answers a tenant admin gives about the team.
    # They describe the tenant, not a person, and are removed with the tenant row.
    team_focus = db.Column(db.String(200), nullable=True)  # "What does your team make decisions about?"
    team_size = db.Column(db.String(20), nullable=True)  # One of TEAM_SIZE_CODES
    team_profile_answered_at = db.Column(db.DateTime, nullable=True)
    team_profile_answered_by_id = db.Column(
        db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True
    )

    # Industry: an optional NACE Rev. 2.1 section letter (A to V) a tenant admin
    # may choose. It only suggests a decision template. See decision_templates.py.
    industry = db.Column(db.String(8), nullable=True)

    # Relationships (defined after related models exist)
    # memberships - backref from TenantMembership
    # spaces - backref from Space
    # decisions - backref from ArchitectureDecision
    # settings - backref from TenantSettings

    def get_admin_count(self):
        """Count of full admins (not provisional)."""
        return TenantMembership.query.filter_by(
            tenant_id=self.id,
            global_role=GlobalRole.ADMIN
        ).count()

    def get_steward_count(self):
        """Count of stewards."""
        return TenantMembership.query.filter_by(
            tenant_id=self.id,
            global_role=GlobalRole.STEWARD
        ).count()

    def get_member_count(self):
        """Total member count."""
        return TenantMembership.query.filter_by(tenant_id=self.id).count()

    def compute_maturity_state(self):
        """
        Derive maturity state from current conditions.

        Exit conditions for MATURE (any one triggers):
        - 2+ ADMINs
        - 1 ADMIN + 1 STEWARD
        - User count >= threshold
        - Age >= threshold days
        """
        admin_count = self.get_admin_count()
        steward_count = self.get_steward_count()
        member_count = self.get_member_count()

        has_multi_admin = admin_count >= 2 or (admin_count >= 1 and steward_count >= 1)
        # Handle None thresholds (use defaults if not set)
        user_threshold = self.maturity_user_threshold if self.maturity_user_threshold is not None else 5
        age_days = self.maturity_age_days if self.maturity_age_days is not None else 90
        has_enough_users = member_count >= user_threshold
        # Use timezone-naive datetimes for comparison (SQLAlchemy returns naive from DB)
        created_at = self.created_at or datetime.now(timezone.utc).replace(tzinfo=None)
        is_old_enough = (datetime.now(timezone.utc).replace(tzinfo=None) - created_at).days >= age_days

        if has_multi_admin or has_enough_users or is_old_enough:
            return MaturityState.MATURE
        return MaturityState.BOOTSTRAP

    def update_maturity(self):
        """Update maturity state if conditions have changed. Returns True if changed."""
        new_state = self.compute_maturity_state()
        if new_state != self.maturity_state:
            self.maturity_state = new_state
            return True
        return False

    def is_mature(self):
        """Check if tenant has reached maturity."""
        return self.maturity_state == MaturityState.MATURE

    def has_team_profile(self):
        """True when at least one team profile question has an answer."""
        return bool(self.team_focus or self.team_size)

    def team_profile_dict(self):
        """The team profile answers, in the shape the API returns."""
        return {
            'team_focus': self.team_focus,
            'team_size': self.team_size,
            'team_size_label': team_size_label(self.team_size),
            'answered_at': self.team_profile_answered_at.isoformat() if self.team_profile_answered_at else None,
        }

    def to_dict(self):
        return {
            'id': self.id,
            'domain': self.domain,
            'name': self.name or self.domain,
            'status': self.status,
            'maturity_state': self.maturity_state.value,
            'created_at': self.created_at.isoformat(),
            'maturity_age_days': self.maturity_age_days,
            'maturity_user_threshold': self.maturity_user_threshold,
            'admin_count': self.get_admin_count(),
            'steward_count': self.get_steward_count(),
            'member_count': self.get_member_count(),
            'team_focus': self.team_focus,
            'team_size': self.team_size,
        }


class TenantMembership(db.Model):
    """
    Links users to tenants with their role.

    Key invariants:
    - A User may belong to only one Tenant per domain (enforced by unique constraint)
    - Role lives on membership, not on user
    - PROVISIONAL_ADMIN only allowed while tenant is in BOOTSTRAP state
    """
    __tablename__ = 'tenant_memberships'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)
    global_role = db.Column(db.Enum(GlobalRole), default=GlobalRole.USER)
    joined_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    # Deletion rate limiting fields
    deletion_rate_limited_at = db.Column(db.DateTime, nullable=True)  # When user was rate-limited
    deletion_count_window_start = db.Column(db.DateTime, nullable=True)  # Start of rate limit window
    deletion_count = db.Column(db.Integer, default=0)  # Number of deletions in current window

    # AI/LLM preferences (User level)
    ai_opt_out = db.Column(db.Boolean, default=False)  # User can opt out of AI features

    # Relationships
    user = db.relationship('User', backref=db.backref('memberships', lazy='dynamic'))
    tenant = db.relationship('Tenant', backref=db.backref('memberships', lazy='dynamic'))

    # Constraints
    __table_args__ = (
        db.UniqueConstraint('user_id', 'tenant_id', name='unique_user_tenant'),
    )

    @property
    def is_admin(self):
        """Backward compatibility - any admin-level role."""
        return self.global_role in [
            GlobalRole.PROVISIONAL_ADMIN,
            GlobalRole.STEWARD,
            GlobalRole.ADMIN
        ]

    @property
    def is_full_admin(self):
        """Only full admin, not provisional."""
        return self.global_role == GlobalRole.ADMIN

    @property
    def can_change_tenant_settings(self):
        """Can modify tenant configuration (full admin only)."""
        return self.global_role == GlobalRole.ADMIN

    @property
    def can_approve_requests(self):
        """Can approve/reject access requests."""
        return self.global_role in [
            GlobalRole.PROVISIONAL_ADMIN,
            GlobalRole.STEWARD,
            GlobalRole.ADMIN
        ]

    @property
    def can_promote_to_steward(self):
        """Can promote users to steward role."""
        return self.global_role in [
            GlobalRole.PROVISIONAL_ADMIN,
            GlobalRole.STEWARD,
            GlobalRole.ADMIN
        ]

    @property
    def can_promote_to_admin(self):
        """Can promote users to admin role (admin only)."""
        return self.global_role == GlobalRole.ADMIN

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'tenant_id': self.tenant_id,
            'global_role': self.global_role.value,
            'joined_at': self.joined_at.isoformat(),
            'is_admin': self.is_admin,
            'is_full_admin': self.is_full_admin,
        }


class TenantSettings(db.Model):
    """
    Tenant-specific settings. One-to-one with Tenant.
    Replaces AuthConfig for v1.5+.
    """
    __tablename__ = 'tenant_settings'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, unique=True)

    # Auth settings
    # auth_method values: 'local', 'sso', 'webauthn', 'slack_oidc'
    # - 'local': All enabled methods (password, passkey, Slack)
    # - 'sso': Only configured SSO providers
    # - 'webauthn': Passkeys only
    # - 'slack_oidc': Slack sign-in only (SSO alternative for Slack-first companies)
    auth_method = db.Column(db.String(20), default='local')
    allow_password = db.Column(db.Boolean, default=True)
    allow_passkey = db.Column(db.Boolean, default=True)
    allow_slack_oidc = db.Column(db.Boolean, default=True)  # Allow "Sign in with Slack"
    allow_google_oauth = db.Column(db.Boolean, default=True)  # Allow "Sign in with Google"
    allow_microsoft_oauth = db.Column(db.Boolean, default=True)  # Allow "Sign in with Microsoft"
    rp_name = db.Column(db.String(255), default='Decision Records')

    # Registration settings
    allow_registration = db.Column(db.Boolean, default=True)
    require_approval = db.Column(db.Boolean, default=False)

    # Display settings
    tenant_prefix = db.Column(db.String(3), unique=True, nullable=True)  # For decision IDs

    # Decision relationship settings
    decision_relationship_pack_ids = db.Column(db.Text, nullable=True)
    decision_relationship_enabled_types = db.Column(db.Text, nullable=True)
    decision_relationship_custom_types = db.Column(db.Text, nullable=True)

    # Decision template (see decision_templates.py). NULL means the tenant has
    # not chosen one and is shown the default (General) template.
    decision_template_id = db.Column(db.String(64), nullable=True)
    # Set once an admin has chosen a template or closed the notice about them
    decision_template_notice_dismissed_at = db.Column(db.DateTime, nullable=True)

    # Decision governance (see decision_lifecycle.py). NULL, as on rows that
    # existed before 2.10.0, reads as the default; an organisation without a
    # settings row gets the defaults too. Every channel enforces them.
    status_change_authority = db.Column(db.String(30), nullable=True, default='members')
    status_change_note_required = db.Column(db.Boolean, nullable=True, default=False)
    accepted_text_policy = db.Column(db.String(20), nullable=True, default='editable')

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Relationships
    tenant = db.relationship('Tenant', backref=db.backref('settings', uselist=False))

    # NOTE: No 'delete tenant' setting - that's Super Admin only

    def to_dict(self):
        result = {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'auth_method': self.auth_method,
            'allow_password': self.allow_password,
            'allow_passkey': self.allow_passkey,
            'allow_slack_oidc': self.allow_slack_oidc,
            'allow_google_oauth': self.allow_google_oauth,
            'allow_microsoft_oauth': self.allow_microsoft_oauth,
            'allow_registration': self.allow_registration,
            'require_approval': self.require_approval,
            'rp_name': self.rp_name,
            'tenant_prefix': self.tenant_prefix,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }
        result['decision_relationship_settings'] = self.get_decision_relationship_config()
        return result

    @staticmethod
    def _load_json_value(raw_value, default_value):
        if not raw_value:
            return default_value
        try:
            return json.loads(raw_value)
        except (TypeError, ValueError):
            logger.warning("Invalid tenant settings JSON, using defaults")
            return default_value

    def get_decision_relationship_config(self):
        return normalize_relationship_settings({
            'selected_pack_ids': self._load_json_value(self.decision_relationship_pack_ids, None),
            'enabled_relationship_types': self._load_json_value(self.decision_relationship_enabled_types, None),
            'custom_relationship_types': self._load_json_value(self.decision_relationship_custom_types, None),
        })

    def set_decision_relationship_config(self, config):
        normalized = normalize_relationship_settings(config)
        self.decision_relationship_pack_ids = json.dumps(normalized['selected_pack_ids'])
        self.decision_relationship_enabled_types = json.dumps(normalized['enabled_relationship_types'])
        self.decision_relationship_custom_types = json.dumps(normalized['custom_relationship_types'])
        return normalized

    def get_decision_relationship_settings_payload(self):
        return build_relationship_settings_payload(self.get_decision_relationship_config())


class Space(db.Model):
    """
    Organizational space within a tenant.

    Key invariants:
    - Every tenant has exactly one default space
    - Spaces organize, they don't isolate
    - Space deletion removes links, not decisions
    - Admins/Stewards can see ALL decisions regardless of space
    """
    __tablename__ = 'spaces'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    is_default = db.Column(db.Boolean, default=False)
    visibility_policy = db.Column(db.Enum(VisibilityPolicy), default=VisibilityPolicy.TENANT_VISIBLE)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    # Relationships
    tenant = db.relationship('Tenant', backref=db.backref('spaces', lazy='dynamic'))
    created_by = db.relationship('User', foreign_keys=[created_by_id])

    def to_dict(self):
        return {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'name': self.name,
            'description': self.description,
            'is_default': self.is_default,
            'visibility_policy': self.visibility_policy.value,
            'created_by_id': self.created_by_id,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class DecisionSpace(db.Model):
    """
    Links decisions to spaces (many-to-many).

    Key invariants:
    - A decision can be in zero or more spaces
    - Removing from space doesn't delete the decision
    """
    __tablename__ = 'decision_spaces'

    id = db.Column(db.Integer, primary_key=True)
    decision_id = db.Column(db.Integer, db.ForeignKey('architecture_decisions.id'), nullable=False)
    space_id = db.Column(db.Integer, db.ForeignKey('spaces.id'), nullable=False)
    added_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    added_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # Relationships
    space = db.relationship('Space', backref=db.backref('decision_links', lazy='dynamic', cascade='all, delete-orphan'))
    added_by = db.relationship('User', foreign_keys=[added_by_id])

    __table_args__ = (
        db.UniqueConstraint('decision_id', 'space_id', name='unique_decision_space'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'decision_id': self.decision_id,
            'space_id': self.space_id,
            'added_at': self.added_at.isoformat(),
            'added_by_id': self.added_by_id,
        }


def own_decision_space_links(*entities):
    """A query over the decision_spaces links whose space belongs to the linked
    decision's own organisation, selecting `entities` (default: the links).

    The space's organisation must own the decision's domain and, when the
    decision has a tenant_id, be that tenant. Every reader of a decision's
    spaces or of a space's decisions goes through this, so a link from a
    decision to another organisation's space is never followed. The web API,
    the Teams tab and the Teams bot refuse such a link when writing; older
    data or a direct insert could still hold one.
    """
    entities = entities or (DecisionSpace,)
    return db.session.query(*entities).select_from(DecisionSpace).join(
        Space, Space.id == DecisionSpace.space_id
    ).join(
        Tenant, Tenant.id == Space.tenant_id
    ).join(
        ArchitectureDecision, ArchitectureDecision.id == DecisionSpace.decision_id
    ).filter(
        Tenant.domain == ArchitectureDecision.domain,
        db.or_(ArchitectureDecision.tenant_id.is_(None), ArchitectureDecision.tenant_id == Space.tenant_id),
    )


class AuditLog(db.Model):
    """
    Immutable audit log for admin/steward actions.

    Key invariants:
    - Entries are immutable (no update/delete)
    - All admin/steward actions MUST generate entries
    """
    __tablename__ = 'audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)
    actor_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    action_type = db.Column(db.String(50), nullable=False)
    target_entity = db.Column(db.String(50), nullable=True)  # 'user', 'tenant_settings', etc.
    target_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    # Relationships (read-only)
    tenant = db.relationship('Tenant', backref=db.backref('audit_logs', lazy='dynamic'))
    actor = db.relationship('User', foreign_keys=[actor_user_id])

    # Action type constants
    ACTION_PROMOTE_USER = 'promote_user'
    ACTION_DEMOTE_USER = 'demote_user'
    ACTION_CHANGE_SETTING = 'change_setting'
    ACTION_APPROVE_REQUEST = 'approve_request'
    ACTION_REJECT_REQUEST = 'reject_request'
    ACTION_CREATE_SPACE = 'create_space'
    ACTION_DELETE_SPACE = 'delete_space'
    ACTION_DELETE = 'delete'  # Generic delete action (for decisions, tenants, etc.)
    ACTION_ROLE_REQUESTED = 'role_requested'
    ACTION_MATURITY_CHANGE = 'maturity_change'
    ACTION_USER_JOINED = 'user_joined'
    ACTION_USER_LEFT = 'user_left'
    ACTION_ROLE_REQUEST_CREATED = 'role_request_created'
    ACTION_ROLE_REQUEST_APPROVED = 'role_request_approved'
    ACTION_ROLE_REQUEST_REJECTED = 'role_request_rejected'
    ACTION_USER_DELETION_REQUESTED = 'user_deletion_requested'
    ACTION_USER_DELETION_CANCELLED = 'user_deletion_cancelled'
    ACTION_USER_DELETION_EXECUTED = 'user_deletion_executed'
    ACTION_USER_DATA_EXPORTED = 'user_data_exported'

    def to_dict(self):
        return {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'actor_user_id': self.actor_user_id,
            'action_type': self.action_type,
            'target_entity': self.target_entity,
            'target_id': self.target_id,
            'details': self.details,
            'created_at': self.created_at.isoformat(),
        }


class LoginHistory(db.Model):
    """
    Tracks all login attempts across the system for security monitoring.

    Records both successful and failed login attempts with metadata
    for audit trail and security analysis.
    """
    __tablename__ = 'login_history'

    # Login method constants
    METHOD_PASSWORD = 'password'
    METHOD_WEBAUTHN = 'webauthn'
    METHOD_SSO = 'sso'
    METHOD_SLACK_OIDC = 'slack_oidc'
    METHOD_GOOGLE_OAUTH = 'google_oauth'
    METHOD_MICROSOFT_OAUTH = 'microsoft_oauth'
    METHOD_TEAMS_OIDC = 'teams_oidc'
    METHOD_TEAMS_SSO = 'teams_sso'
    METHOD_MASTER = 'master'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    tenant_domain = db.Column(db.String(255), nullable=True, index=True)
    login_method = db.Column(db.String(20), nullable=False)
    ip_address = db.Column(db.String(45), nullable=True)  # IPv6 can be up to 45 chars
    user_agent = db.Column(db.String(500), nullable=True)
    success = db.Column(db.Boolean, nullable=False, default=False)
    failure_reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), index=True)

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'email': self.email,
            'tenant_domain': self.tenant_domain,
            'login_method': self.login_method,
            'ip_address': self.ip_address,
            'user_agent': self.user_agent,
            'success': self.success,
            'failure_reason': self.failure_reason,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


def log_login_attempt(email, login_method, success, user_id=None, tenant_domain=None,
                      ip_address=None, user_agent=None, failure_reason=None):
    """
    Log a login attempt to the LoginHistory table.

    Args:
        email: Email address used for login attempt
        login_method: One of LoginHistory.METHOD_* constants
        success: Whether the login was successful
        user_id: User ID if known (may be None for failed attempts)
        tenant_domain: Domain of the tenant (None for master account logins)
        ip_address: Client IP address
        user_agent: Client user agent string (truncated to 500 chars)
        failure_reason: Reason for failure if success=False

    Returns:
        The created LoginHistory entry
    """
    entry = LoginHistory(
        user_id=user_id,
        email=email,
        tenant_domain=tenant_domain,
        login_method=login_method,
        ip_address=ip_address,
        user_agent=user_agent[:500] if user_agent else None,
        success=success,
        failure_reason=failure_reason
    )
    db.session.add(entry)
    db.session.commit()
    return entry


class Inquiry(db.Model):
    """
    A message someone sent us through one of the three forms: the website
    contact form, the "Get in touch" (sponsorship) dialog or the in-app
    feedback dialog.

    The message is stored before the notification email is attempted, so it is
    kept when email is not configured or the send fails. Holds personal data:
    no IP address or user agent is recorded, the personal fields are removed
    when the sender's account is deleted, and rows are purged after
    RETENTION_DAYS by the scheduled GDPR task.
    """
    __tablename__ = 'inquiries'

    SOURCE_CONTACT = 'contact'
    SOURCE_SPONSORSHIP = 'sponsorship'
    SOURCE_FEEDBACK = 'feedback'
    SOURCES = (SOURCE_CONTACT, SOURCE_SPONSORSHIP, SOURCE_FEEDBACK)

    RETENTION_DAYS = 730  # 24 months

    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(20), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=True)
    email = db.Column(db.String(255), nullable=True, index=True)
    organisation = db.Column(db.String(200), nullable=True)
    area_of_interest = db.Column(db.String(100), nullable=True)
    message = db.Column(db.Text, nullable=True)
    team_focus = db.Column(db.String(200), nullable=True)
    team_size = db.Column(db.String(20), nullable=True)  # One of TEAM_SIZE_CODES
    contact_consent = db.Column(db.Boolean, nullable=True)  # Feedback only: may we reply?

    # The signed-in sender, when there was one
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    tenant_domain = db.Column(db.String(255), nullable=True)

    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), index=True)
    email_sent = db.Column(db.Boolean, nullable=False, default=False)  # Was the notification email sent?

    handled = db.Column(db.Boolean, nullable=False, default=False, index=True)
    handled_at = db.Column(db.DateTime, nullable=True)
    handled_by = db.Column(db.String(255), nullable=True)  # Super admin username

    # Set when the personal fields were removed because the sender's account was deleted
    redacted_at = db.Column(db.DateTime, nullable=True)

    def redact(self):
        """Remove the personal fields, keeping what kind of team wrote and when."""
        self.name = None
        self.email = None
        self.message = None
        self.user_id = None
        self.redacted_at = datetime.now(timezone.utc)

    def to_dict(self):
        return {
            'id': self.id,
            'source': self.source,
            'name': self.name,
            'email': self.email,
            'organisation': self.organisation,
            'area_of_interest': self.area_of_interest,
            'message': self.message,
            'team_focus': self.team_focus,
            'team_size': self.team_size,
            'team_size_label': team_size_label(self.team_size),
            'contact_consent': self.contact_consent,
            'user_id': self.user_id,
            'tenant_domain': self.tenant_domain,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'email_sent': bool(self.email_sent),
            'handled': bool(self.handled),
            'handled_at': self.handled_at.isoformat() if self.handled_at else None,
            'handled_by': self.handled_by,
            'redacted': self.redacted_at is not None,
            'redacted_at': self.redacted_at.isoformat() if self.redacted_at else None,
        }


def _retention_utcnow():
    """UTC without a timezone, the form every DateTime column here stores."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _retention_iso(value):
    """ISO 8601 with a Z suffix so a browser reads the stored UTC value as UTC."""
    return value.isoformat() + 'Z' if value else None


class RetentionRun(db.Model):
    """One run of the data retention routine (see retention.py).

    A row is written when a run starts and updated after every category, so
    an interrupted run still shows how far it got. Previews are not stored.
    """

    __tablename__ = 'retention_runs'

    TRIGGER_AUTOMATIC = 'automatic'
    TRIGGER_SUPER_ADMIN = 'super_admin'
    TRIGGER_CRON = 'cron'

    STATUS_RUNNING = 'running'
    STATUS_COMPLETED = 'completed'
    STATUS_HELD_BACK = 'held_back'  # finished, at least one category was held back
    STATUS_ERRORS = 'completed_with_errors'
    STATUS_INTERRUPTED = 'interrupted'  # never finished (the worker stopped mid-run)

    id = db.Column(db.Integer, primary_key=True)
    # 'auto:YYYY-MM-DD' for the automatic run of that UTC day, NULL otherwise.
    # The unique constraint is what lets only one worker claim a day's run.
    claim_key = db.Column(db.String(40), nullable=True, unique=True)
    trigger = db.Column(db.String(20), nullable=False)
    started_by = db.Column(db.String(255), nullable=True)  # super admin username
    status = db.Column(db.String(30), nullable=False, default=STATUS_RUNNING, index=True)
    started_at = db.Column(db.DateTime, nullable=False, default=_retention_utcnow, index=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    duration_ms = db.Column(db.Integer, nullable=True)
    categories = db.Column(db.JSON, nullable=True)  # the categories this run was asked to do
    results = db.Column(db.JSON, nullable=True)  # per category: status, counts, errors
    error = db.Column(db.Text, nullable=True)  # a failure outside any one category

    def to_dict(self):
        return {
            'id': self.id,
            'trigger': self.trigger,
            'started_by': self.started_by,
            'status': self.status,
            'started_at': _retention_iso(self.started_at),
            'finished_at': _retention_iso(self.finished_at),
            'duration_ms': self.duration_ms,
            'categories': self.categories or [],
            'results': self.results or {},
            'error': self.error,
        }


class RetentionErasure(db.Model):
    """What a retention run erased: kind, identifiers and counts, never content.

    Written in the same transaction as the erasure it describes, before the
    rows are deleted, so a record exists exactly when the erasure happened.
    It has no foreign key to tenants or users because it must outlive them.
    """

    __tablename__ = 'retention_erasures'

    id = db.Column(db.Integer, primary_key=True)
    run_id = db.Column(db.Integer, nullable=True, index=True)
    category = db.Column(db.String(30), nullable=False, index=True)
    entity_type = db.Column(db.String(30), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    identifier = db.Column(db.String(255), nullable=True)
    counts = db.Column(db.JSON, nullable=True)
    # For a permanently removed decision: its status when it was deleted and
    # the id of the user who deleted it (NULL when the organisation was
    # deleted by a super admin). No title or text: they may hold personal data.
    status_at_deletion = db.Column(db.String(50), nullable=True)
    deleted_by_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=_retention_utcnow, index=True)

    def to_dict(self):
        return {
            'id': self.id,
            'run_id': self.run_id,
            'category': self.category,
            'entity_type': self.entity_type,
            'entity_id': self.entity_id,
            'identifier': self.identifier,
            'counts': self.counts or {},
            'status_at_deletion': self.status_at_deletion,
            'deleted_by_id': self.deleted_by_id,
            'created_at': _retention_iso(self.created_at),
        }


# The address given to an account the Microsoft Teams bot creates for someone
# whose real address it cannot read (`teams_<id>@placeholder.local`, in
# ee/backend/teams/teams_service.py). Nothing is ever emailed to it.
PLACEHOLDER_EMAIL_SUFFIX = '@placeholder.local'


class User(db.Model):
    """User model for authenticated users via SSO, WebAuthn, or local password."""

    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, unique=True)
    name = db.Column(db.String(255), nullable=True)  # Legacy field, use first_name + last_name
    first_name = db.Column(db.String(100), nullable=True)
    last_name = db.Column(db.String(100), nullable=True)
    # Set when the person corrected their own name on the profile page. From
    # then on a sign-in through an identity provider no longer overwrites it.
    name_edited_at = db.Column(db.DateTime, nullable=True)
    password_hash = db.Column(db.String(255), nullable=True)  # For local/password authentication
    sso_subject = db.Column(db.String(255), nullable=True)  # Subject ID from SSO provider (null for local users)
    sso_domain = db.Column(db.String(255), nullable=False)  # Domain for multi-tenancy
    auth_type = db.Column(db.String(20), nullable=False, default='local')  # 'sso', 'webauthn', 'local', or 'teams'
    aad_object_id = db.Column(db.String(50), nullable=True, index=True)  # Azure AD Object ID for Teams/SSO matching
    is_admin = db.Column(db.Boolean, default=False)
    email_verified = db.Column(db.Boolean, default=False)  # Email verification status
    has_seen_admin_onboarding = db.Column(db.Boolean, default=False)  # Track if admin has seen the onboarding modal
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    last_login = db.Column(db.DateTime, nullable=True)
    # When the welcome email went out (or, for accounts that existed before
    # version 2.11.0, when the migration marked them as not needing one).
    # NULL means it is still due on the next web sign-in: see signup_emails.py.
    welcome_email_sent_at = db.Column(db.DateTime, nullable=True)

    # GDPR deletion fields
    deletion_requested_at = db.Column(db.DateTime, nullable=True)  # When user requested deletion
    deletion_scheduled_at = db.Column(db.DateTime, nullable=True)  # When deletion will execute (7 days after request)
    deleted_at = db.Column(db.DateTime, nullable=True)  # When account was actually deleted/anonymized
    is_anonymized = db.Column(db.Boolean, default=False)  # True if user data has been anonymized

    # Relationships
    decisions_created = db.relationship('ArchitectureDecision', backref='creator', lazy=True, foreign_keys='ArchitectureDecision.created_by_id')
    subscriptions = db.relationship('Subscription', backref='user', lazy=True, uselist=False)
    webauthn_credentials = db.relationship('WebAuthnCredential', backref='user', lazy=True, cascade='all, delete-orphan')

    def set_password(self, password):
        """Hash and set the password."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        """Check if the provided password matches."""
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    def has_password(self):
        """Check if user has a password set."""
        return self.password_hash is not None

    def get_full_name(self):
        """Get full name, preferring first_name + last_name over legacy name field."""
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        elif self.first_name:
            return self.first_name
        elif self.last_name:
            return self.last_name
        return self.name or ''

    def set_name(self, first_name=None, last_name=None, full_name=None):
        """Set user's name. Prefer first_name/last_name, but handle legacy full_name too."""
        if first_name is not None or last_name is not None:
            self.first_name = first_name
            self.last_name = last_name
            # Also update legacy name field for backwards compatibility
            self.name = self.get_full_name()
        elif full_name:
            # Parse full name into first and last (best effort)
            parts = full_name.strip().split(None, 1)  # Split on first whitespace
            self.first_name = parts[0] if parts else ''
            self.last_name = parts[1] if len(parts) > 1 else ''
            self.name = full_name

    # v1.5 Membership helpers
    def get_membership(self, tenant_id=None):
        """Get user's membership for a tenant. If tenant_id not specified, uses sso_domain."""
        if tenant_id:
            return TenantMembership.query.filter_by(
                user_id=self.id,
                tenant_id=tenant_id
            ).first()
        # Fallback: look up tenant by domain then get membership
        tenant = Tenant.query.filter_by(domain=self.sso_domain).first()
        if tenant:
            return TenantMembership.query.filter_by(
                user_id=self.id,
                tenant_id=tenant.id
            ).first()
        return None

    def get_role(self, tenant_id=None):
        """Get user's role in a tenant."""
        membership = self.get_membership(tenant_id)
        return membership.global_role if membership else None

    def is_admin_of(self, tenant_id=None):
        """Check if user has admin privileges (any admin-level role) in tenant."""
        membership = self.get_membership(tenant_id)
        return membership.is_admin if membership else False

    def is_full_admin_of(self, tenant_id=None):
        """Check if user is a full admin (not provisional) in tenant."""
        membership = self.get_membership(tenant_id)
        return membership.is_full_admin if membership else False

    def to_dict(self):
        return {
            'id': self.id,
            'email': self.email,
            'name': self.get_full_name(),  # Use helper for consistent name formatting
            'first_name': self.first_name,
            'last_name': self.last_name,
            'sso_domain': self.sso_domain,
            'auth_type': self.auth_type,
            'is_admin': self.is_admin,
            'email_verified': self.email_verified,
            'has_seen_admin_onboarding': self.has_seen_admin_onboarding,
            'created_at': self.created_at.isoformat(),
            'last_login': self.last_login.isoformat() if self.last_login else None,
            'has_passkey': len(self.webauthn_credentials) > 0 if self.webauthn_credentials else False,
            'has_password': self.has_password(),
            'deletion_requested_at': self.deletion_requested_at.isoformat() if self.deletion_requested_at else None,
            'deletion_scheduled_at': self.deletion_scheduled_at.isoformat() if self.deletion_scheduled_at else None,
        }


class UserConsent(db.Model):
    """
    Tracks user consent for optional processing activities (GDPR Art. 7).

    Each record represents a specific consent type for a user.
    Withdrawal must be as easy as granting — same interface, immediate effect.
    """
    __tablename__ = 'user_consents'

    # Consent type constants
    CONSENT_ANALYTICS = 'analytics'
    CONSENT_AI_PROCESSING = 'ai_processing'
    CONSENT_EMAIL_NOTIFICATIONS = 'email_notifications'

    VALID_CONSENT_TYPES = [CONSENT_ANALYTICS, CONSENT_AI_PROCESSING, CONSENT_EMAIL_NOTIFICATIONS]

    # What applies to a person who has never used the switch. Analytics is off
    # until switched on. Email notifications are on until switched off: they
    # are only ever sent for what the person subscribed to or for a decision
    # they were made the owner of, so the switch is a way to stop them all at
    # once, not a permission that has to be given first.
    #
    # AI processing is on until switched off, for the same kind of reason: it
    # governs AI tools the person connects themselves (an API key, an
    # application such as Claude) acting for them, after their organisation
    # switched AI access on. Its real state is TenantMembership.ai_opt_out,
    # which every AI access check reads; /api/user/consents reports that, and
    # a row here is only the record of the person's last use of the switch.
    DEFAULT_GRANTED = {
        CONSENT_ANALYTICS: False,
        CONSENT_AI_PROCESSING: True,
        CONSENT_EMAIL_NOTIFICATIONS: True,
    }

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    consent_type = db.Column(db.String(50), nullable=False)
    granted = db.Column(db.Boolean, nullable=False, default=False)
    granted_at = db.Column(db.DateTime, nullable=True)
    withdrawn_at = db.Column(db.DateTime, nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Relationships
    user = db.relationship('User', backref=db.backref('consents', lazy='dynamic'))

    # Unique constraint: one record per user per consent type
    __table_args__ = (
        db.UniqueConstraint('user_id', 'consent_type', name='uq_user_consent_type'),
    )

    @classmethod
    def is_granted(cls, user_id, consent_type):
        """Whether this processing is switched on for the person, defaults included."""
        if user_id is None:
            return cls.DEFAULT_GRANTED.get(consent_type, False)
        consent = cls.query.filter_by(user_id=user_id, consent_type=consent_type).first()
        if consent is None:
            return cls.DEFAULT_GRANTED.get(consent_type, False)
        return bool(consent.granted)

    @classmethod
    def user_ids_switched_off(cls, consent_type, user_ids):
        """Those of `user_ids` who switched this off themselves (a stored refusal)."""
        user_ids = [user_id for user_id in user_ids if user_id is not None]
        if not user_ids:
            return set()
        rows = cls.query.filter(
            cls.consent_type == consent_type, cls.granted.is_(False), cls.user_id.in_(user_ids)
        ).with_entities(cls.user_id).all()
        return {row[0] for row in rows}

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'consent_type': self.consent_type,
            'granted': self.granted,
            'granted_at': self.granted_at.isoformat() if self.granted_at else None,
            'withdrawn_at': self.withdrawn_at.isoformat() if self.withdrawn_at else None,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }


class SSOConfig(db.Model):
    """SSO configuration for OpenID Connect providers."""

    __tablename__ = 'sso_configs'

    id = db.Column(db.Integer, primary_key=True)
    domain = db.Column(db.String(255), nullable=False, unique=True)  # e.g., "company.com"
    provider_name = db.Column(db.String(100), nullable=False)  # e.g., "Google", "Okta", "Azure AD"
    client_id = db.Column(db.String(255), nullable=False)
    # Stored encrypted (crypto.py, the key that also protects saved SMTP
    # passwords). Read it with get_client_secret() and write it with
    # set_client_secret(): the column itself holds 'encrypted:<token>', or the
    # plain secret on an installation that has no encryption key.
    client_secret = db.Column(db.String(1024), nullable=False)
    discovery_url = db.Column(db.String(500), nullable=False)  # OpenID Connect discovery URL
    enabled = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    def set_client_secret(self, secret):
        """Store the client secret, encrypted when an encryption key is configured."""
        from crypto import encrypt_password
        self.client_secret = encrypt_password(secret)

    def get_client_secret(self):
        """The client secret for use with the identity provider.

        A value saved before encryption was introduced is returned as it is.
        None when the value is encrypted and the key is missing or wrong.
        """
        from crypto import decrypt_password
        return decrypt_password(self.client_secret)

    def to_dict(self, include_secret=False):
        data = {
            'id': self.id,
            'domain': self.domain,
            'provider_name': self.provider_name,
            'client_id': self.client_id,
            'discovery_url': self.discovery_url,
            'enabled': self.enabled,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }
        if include_secret:
            data['client_secret'] = self.get_client_secret()
        return data


class EmailConfig(db.Model):
    """Email configuration for notifications."""

    __tablename__ = 'email_configs'

    id = db.Column(db.Integer, primary_key=True)
    domain = db.Column(db.String(255), nullable=False, unique=True)  # Associated SSO domain
    smtp_server = db.Column(db.String(255), nullable=False)
    smtp_port = db.Column(db.Integer, nullable=False, default=587)
    smtp_username = db.Column(db.String(255), nullable=False)
    smtp_password = db.Column(db.String(255), nullable=False)
    from_email = db.Column(db.String(255), nullable=False)
    from_name = db.Column(db.String(255), nullable=False, default='Decision Records')
    use_tls = db.Column(db.Boolean, default=True)
    enabled = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    def to_dict(self, include_password=False):
        data = {
            'id': self.id,
            'domain': self.domain,
            'smtp_server': self.smtp_server,
            'smtp_port': self.smtp_port,
            'smtp_username': self.smtp_username,
            'from_email': self.from_email,
            'from_name': self.from_name,
            'use_tls': self.use_tls,
            'enabled': self.enabled,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }
        if include_password:
            data['smtp_password'] = self.smtp_password
        return data


class AuthConfig(db.Model):
    """Authentication configuration for a domain."""

    __tablename__ = 'auth_configs'

    id = db.Column(db.Integer, primary_key=True)
    domain = db.Column(db.String(255), nullable=False, unique=True)
    # auth_method: 'local', 'sso', 'webauthn', 'slack_oidc'
    auth_method = db.Column(db.String(20), nullable=False, default='local')
    allow_password = db.Column(db.Boolean, default=True)  # Allow password login
    allow_passkey = db.Column(db.Boolean, default=True)  # Allow passkey/WebAuthn login
    allow_slack_oidc = db.Column(db.Boolean, default=True)  # Allow "Sign in with Slack" option
    allow_google_oauth = db.Column(db.Boolean, default=True)  # Allow "Sign in with Google" option
    allow_microsoft_oauth = db.Column(db.Boolean, default=True)  # Allow "Sign in with Microsoft" option
    allow_registration = db.Column(db.Boolean, default=True)  # Allow new user registration
    require_approval = db.Column(db.Boolean, default=False)  # Require admin approval for new users to join tenant (default: auto-approve)
    rp_name = db.Column(db.String(255), nullable=False, default='Decision Records')  # Relying Party name for WebAuthn
    tenant_prefix = db.Column(db.String(3), unique=True, nullable=True)  # 3-letter prefix for decision IDs (consonants only)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Consonants only for tenant prefix (no vowels to avoid offensive words)
    CONSONANTS = 'BCDFGHJKLMNPQRSTVWXYZ'

    @staticmethod
    def generate_unique_prefix():
        """Generate a unique 3-letter prefix using consonants only."""
        import random
        max_attempts = 100
        for _ in range(max_attempts):
            prefix = ''.join(random.choices(AuthConfig.CONSONANTS, k=3))
            existing = AuthConfig.query.filter_by(tenant_prefix=prefix).first()
            if not existing:
                return prefix
        raise ValueError("Could not generate unique prefix after {} attempts".format(max_attempts))

    def to_dict(self):
        return {
            'id': self.id,
            'domain': self.domain,
            'auth_method': self.auth_method,
            'allow_password': self.allow_password,
            'allow_passkey': self.allow_passkey,
            'allow_slack_oidc': self.allow_slack_oidc,
            'allow_google_oauth': self.allow_google_oauth,
            'allow_microsoft_oauth': self.allow_microsoft_oauth,
            'allow_registration': self.allow_registration,
            'require_approval': self.require_approval,
            'rp_name': self.rp_name,
            'tenant_prefix': self.tenant_prefix,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }


class DomainApproval(db.Model):
    """Domain approval for preventing public email domains (gmail, etc)."""

    __tablename__ = 'domain_approvals'

    id = db.Column(db.Integer, primary_key=True)
    domain = db.Column(db.String(255), nullable=False, unique=True)
    status = db.Column(db.String(20), nullable=False, default='pending')  # 'pending', 'approved', 'rejected'
    requested_by_email = db.Column(db.String(255), nullable=True)  # Email of first user who tried to signup
    requested_by_name = db.Column(db.String(255), nullable=True)
    approved_by_id = db.Column(db.Integer, db.ForeignKey('master_accounts.id'), nullable=True)
    rejection_reason = db.Column(db.String(500), nullable=True)
    auto_approved = db.Column(db.Boolean, default=False)  # True if auto-approved (corporate domain)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_at = db.Column(db.DateTime, nullable=True)  # When approved/rejected

    @staticmethod
    def is_public_domain(domain):
        """Check if domain is a free/public email provider using external blocklist."""
        try:
            from free_email_domains import whitelist as free_domains
            return domain.lower() in free_domains
        except ImportError:
            # Fallback to basic list if package not installed
            basic_public = [
                'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com', 'live.com',
                'aol.com', 'icloud.com', 'mail.com', 'protonmail.com', 'proton.me'
            ]
            return domain.lower() in basic_public

    @staticmethod
    def is_disposable_domain(domain):
        """Check if domain is a disposable/temporary email provider."""
        try:
            from disposable_email_domains import blocklist as disposable_domains
            return domain.lower() in disposable_domains
        except ImportError:
            return False

    @staticmethod
    def is_blocked_domain(domain):
        """Check if domain should be blocked (public or disposable)."""
        return DomainApproval.is_public_domain(domain) or DomainApproval.is_disposable_domain(domain)

    @staticmethod
    def is_approved(domain):
        """Check if domain is approved for signup."""
        approval = DomainApproval.query.filter_by(domain=domain.lower()).first()
        return approval and approval.status == 'approved'

    @staticmethod
    def needs_approval(domain):
        """Check if domain needs approval (not yet approved)."""
        domain = domain.lower()
        approval = DomainApproval.query.filter_by(domain=domain).first()
        if not approval:
            return True  # New domain needs approval
        return approval.status == 'pending'

    def to_dict(self):
        return {
            'id': self.id,
            'domain': self.domain,
            'status': self.status,
            'requested_by_email': self.requested_by_email,
            'requested_by_name': self.requested_by_name,
            'is_public_domain': self.is_public_domain(self.domain),
            'is_disposable_domain': self.is_disposable_domain(self.domain),
            'auto_approved': self.auto_approved,
            'rejection_reason': self.rejection_reason,
            'created_at': self.created_at.isoformat(),
            'reviewed_at': self.reviewed_at.isoformat() if self.reviewed_at else None,
        }


class WebAuthnCredential(db.Model):
    """WebAuthn credentials for passwordless authentication."""

    __tablename__ = 'webauthn_credentials'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    credential_id = db.Column(db.LargeBinary, nullable=False, unique=True)  # Raw credential ID bytes
    public_key = db.Column(db.LargeBinary, nullable=False)  # COSE public key
    sign_count = db.Column(db.Integer, nullable=False, default=0)
    device_name = db.Column(db.String(255), nullable=True)  # User-friendly name for the device
    transports = db.Column(db.String(255), nullable=True)  # JSON array of transports
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    last_used_at = db.Column(db.DateTime, nullable=True)

    def to_dict(self):
        import base64
        return {
            'id': self.id,
            'credential_id': base64.urlsafe_b64encode(self.credential_id).decode('utf-8').rstrip('='),
            'device_name': self.device_name or 'Security Key',
            'created_at': self.created_at.isoformat(),
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
        }


class Subscription(db.Model):
    """A person's notification preferences: which decision emails they want.

    A person without a row has the DEFAULTS: they are emailed about new
    decisions and status changes, not about edits. The row is created when they
    first save Notification preferences on their profile. The recipients of
    decision emails are chosen in notifications.py with the same defaults
    (`Subscription.wants`), so a member who never saved anything is emailed
    exactly as the profile page shows them.

    The space choice: `space_scope` 'all' (the default; NULL on rows saved
    before 2.13.0 reads the same) means emails about decisions in any space
    and in none. 'selected' means only decisions in at least one of the
    spaces in `subscription_spaces` (SubscriptionSpace) for this person. A
    space that is deleted takes its links with it; someone whose chosen
    spaces are all gone gets no decision emails, and the profile says so
    (`spaces_no_longer_exist` in `to_dict`).
    """

    __tablename__ = 'subscriptions'

    DEFAULTS = {
        'notify_on_create': True,
        'notify_on_update': False,
        'notify_on_status_change': True,
    }

    SPACE_SCOPE_ALL = 'all'
    SPACE_SCOPE_SELECTED = 'selected'
    SPACE_SCOPES = (SPACE_SCOPE_ALL, SPACE_SCOPE_SELECTED)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    notify_on_create = db.Column(db.Boolean, default=DEFAULTS['notify_on_create'])
    notify_on_update = db.Column(db.Boolean, default=DEFAULTS['notify_on_update'])
    notify_on_status_change = db.Column(db.Boolean, default=DEFAULTS['notify_on_status_change'])
    # 'all' or 'selected'; NULL (rows from before 2.13.0) reads as 'all'
    space_scope = db.Column(db.String(20), nullable=True, default=SPACE_SCOPE_ALL)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    @property
    def scope(self):
        """'all' or 'selected', with NULL read as 'all'."""
        return self.SPACE_SCOPE_SELECTED if self.space_scope == self.SPACE_SCOPE_SELECTED else self.SPACE_SCOPE_ALL

    def to_dict(self, space_ids=None):
        """The preferences as the profile reads them. `space_ids`: the person's
        chosen spaces that still exist in their organisation (see
        `chosen_space_ids`); read here when not given."""
        if space_ids is None:
            space_ids = self.chosen_space_ids(self.user_id) if self.scope == self.SPACE_SCOPE_SELECTED else []
        return {
            'id': self.id,
            'user_id': self.user_id,
            'notify_on_create': self.notify_on_create,
            'notify_on_update': self.notify_on_update,
            'notify_on_status_change': self.notify_on_status_change,
            'space_scope': self.scope,
            'space_ids': list(space_ids),
            'spaces_no_longer_exist': self.scope == self.SPACE_SCOPE_SELECTED and not space_ids,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }

    @classmethod
    def defaults_dict(cls):
        """What someone who never saved preferences has, in the shape of `to_dict`."""
        return dict(cls.DEFAULTS, space_scope=cls.SPACE_SCOPE_ALL, space_ids=[], spaces_no_longer_exist=False)

    @staticmethod
    def chosen_space_ids(user_id):
        """Ids of the spaces this person chose that still exist and belong to the
        organisation of their sign-in domain, by space name order."""
        return [row[0] for row in db.session.query(Space.id).join(
            SubscriptionSpace, SubscriptionSpace.space_id == Space.id
        ).join(
            Tenant, Tenant.id == Space.tenant_id
        ).join(
            User, User.id == SubscriptionSpace.user_id
        ).filter(
            SubscriptionSpace.user_id == user_id,
            Tenant.domain == User.sso_domain,
        ).order_by(Space.is_default.desc(), Space.name, Space.id).all()]

    @classmethod
    def space_matches(cls, decision_id, tenant_id):
        """SQL condition, for a query outer-joined to subscriptions: the person's
        space choice covers this decision of organisation `tenant_id`. True for
        someone without a row or with 'all' (also for a decision in no space);
        with 'selected', true only when the decision is in at least one of their
        chosen spaces that is a space of that organisation. A space of another
        organisation never matches, even through a stray link."""
        chosen = db.session.query(SubscriptionSpace.id).join(
            DecisionSpace, DecisionSpace.space_id == SubscriptionSpace.space_id
        ).join(
            Space, Space.id == SubscriptionSpace.space_id
        ).filter(
            SubscriptionSpace.user_id == cls.user_id,
            DecisionSpace.decision_id == decision_id,
            Space.tenant_id == tenant_id,
        ).exists()
        return db.or_(
            cls.id.is_(None),
            db.func.coalesce(cls.space_scope, cls.SPACE_SCOPE_ALL) != cls.SPACE_SCOPE_SELECTED,
            chosen,
        )

    @classmethod
    def wants(cls, preference):
        """SQL condition, for a query outer-joined to subscriptions: the person wants
        this email. Someone without a row has the default for it.

        preference: 'notify_on_create', 'notify_on_update' or 'notify_on_status_change'.
        """
        column = getattr(cls, preference)
        if cls.DEFAULTS[preference]:
            return db.or_(cls.id.is_(None), column.is_(True))
        return db.and_(cls.id.isnot(None), column.is_(True))

    @classmethod
    def preference(cls, subscription, preference):
        """Whether `subscription` (a row, or None for someone who never saved) wants this email."""
        if subscription is None:
            return cls.DEFAULTS[preference]
        return bool(getattr(subscription, preference))


class SubscriptionSpace(db.Model):
    """A space a person chose to get decision emails about.

    Only read when their Subscription has space_scope 'selected'. One row per
    (person, space). Deleting the space or the person deletes the row: by the
    foreign keys where the database enforces them, and through the ORM
    cascade on Space (the space routes delete through the ORM) and explicit
    deletes in retention.py for erasure. A person can only choose spaces of
    their own organisation; the route checks it when the choice is saved.
    """

    __tablename__ = 'subscription_spaces'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    space_id = db.Column(db.Integer, db.ForeignKey('spaces.id', ondelete='CASCADE'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    space = db.relationship('Space', backref=db.backref(
        'subscription_links', lazy='dynamic', cascade='all, delete-orphan'))

    __table_args__ = (
        db.UniqueConstraint('user_id', 'space_id', name='uq_subscription_spaces_user_space'),
    )


# Association table for many-to-many relationship between Decisions and Infrastructure
decision_infrastructure = db.Table('decision_infrastructure',
    db.Column('decision_id', db.Integer, db.ForeignKey('architecture_decisions.id'), primary_key=True),
    db.Column('infrastructure_id', db.Integer, db.ForeignKey('it_infrastructure.id'), primary_key=True),
    db.Column('created_at', db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
)


class ITInfrastructure(db.Model):
    """IT Infrastructure items that architecture decisions can be mapped to."""

    __tablename__ = 'it_infrastructure'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    type = db.Column(db.String(50), nullable=False)  # application, network, database, server, service, api, storage, cloud, container, other
    description = db.Column(db.Text, nullable=True)
    domain = db.Column(db.String(255), nullable=False, index=True)  # Multi-tenancy
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # Relationships
    created_by = db.relationship('User', foreign_keys=[created_by_id])

    # Valid infrastructure types
    VALID_TYPES = ['application', 'network', 'database', 'server', 'service', 'api', 'storage', 'cloud', 'container', 'other']

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'type': self.type,
            'description': self.description,
            'domain': self.domain,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
            'created_by': self.created_by.to_dict() if self.created_by else None,
        }


class ArchitectureDecision(db.Model):
    """Main table for Architecture Decision Records (ADRs)."""

    __tablename__ = 'architecture_decisions'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    context = db.Column(db.Text, nullable=False)
    decision = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(50), nullable=False, default='proposed')
    consequences = db.Column(db.Text, nullable=False)
    decision_number = db.Column(db.Integer, nullable=True)  # Sequential number per tenant for display ID
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Multi-tenancy - v1.5 uses tenant_id FK, domain kept for backward compatibility during migration
    domain = db.Column(db.String(255), nullable=False, index=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=True, index=True)  # v1.5: FK to tenant (nullable during migration)

    # User tracking
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    updated_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    deleted_at = db.Column(db.DateTime, nullable=True)  # Soft delete timestamp
    deleted_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    deletion_expires_at = db.Column(db.DateTime, nullable=True)  # When soft-delete becomes permanent (default: 30 days)

    # Decision owner (the person who made the decision, may differ from creator)
    owner_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    owner_email = db.Column(db.String(255), nullable=True)  # For external owners not in system

    # Optional type, chosen from the tenant's decision template when it was set.
    # Stored as the text shown; kept as it is when the tenant changes template.
    decision_type = db.Column(db.String(100), nullable=True)

    # A key an AI client may send with a create so that a repeat returns this
    # decision instead of creating another (decision_lifecycle.py), and when it
    # was given. Unique per organisation while set.
    idempotency_key = db.Column(db.String(200), nullable=True)
    idempotency_key_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.Index(
            'uq_architecture_decisions_tenant_idempotency_key', 'tenant_id', 'idempotency_key',
            unique=True,
            sqlite_where=db.text('idempotency_key IS NOT NULL'),
            postgresql_where=db.text('idempotency_key IS NOT NULL'),
        ),
    )

    # Relationships
    updated_by = db.relationship('User', foreign_keys=[updated_by_id])
    deleted_by = db.relationship('User', foreign_keys=[deleted_by_id])
    owner = db.relationship('User', foreign_keys=[owner_id])
    # History is append-only (see the guard after DecisionHistory). 'all' keeps
    # session.delete(decision) from setting decision_id to NULL on history rows,
    # which would be an update; removing history is done with bulk deletes.
    history = db.relationship('DecisionHistory', backref='decision_record', lazy=True,
                              order_by='DecisionHistory.changed_at.desc()', passive_deletes='all')
    comments = db.relationship('DecisionComment', backref='decision_record', lazy='dynamic', cascade='all, delete-orphan')
    infrastructure = db.relationship('ITInfrastructure', secondary=decision_infrastructure, backref=db.backref('decisions', lazy='dynamic'))
    # v1.5 relationships
    tenant = db.relationship('Tenant', backref=db.backref('decisions', lazy='dynamic'))
    space_links = db.relationship('DecisionSpace', backref='decision', lazy='dynamic', cascade='all, delete-orphan')
    outgoing_relationship_links = db.relationship(
        'DecisionRelationship',
        foreign_keys='DecisionRelationship.source_decision_id',
        back_populates='source_decision',
        lazy='selectin'
    )
    incoming_relationship_links = db.relationship(
        'DecisionRelationship',
        foreign_keys='DecisionRelationship.target_decision_id',
        back_populates='target_decision',
        lazy='selectin'
    )

    # Valid status values
    VALID_STATUSES = ['proposed', 'accepted', 'archived', 'superseded']

    @property
    def spaces(self):
        """The spaces this decision is in: only spaces of its own organisation
        (`own_decision_space_links`), in the order they were linked."""
        if self.id is None:
            return []
        return own_decision_space_links(Space).filter(
            DecisionSpace.decision_id == self.id
        ).order_by(DecisionSpace.id).all()

    @property
    def active_outgoing_relationships(self):
        return sorted(
            [link for link in self.outgoing_relationship_links if link.deleted_at is None],
            key=lambda link: (link.relationship_type, link.target_decision_id, link.id or 0)
        )

    @property
    def active_incoming_relationships(self):
        # A link from a deleted decision is not active: that decision is gone
        # for everyone, and the link must not name it
        return sorted(
            [link for link in self.incoming_relationship_links if link.deleted_at is None
             and (link.source_decision is None or link.source_decision.deleted_at is None)],
            key=lambda link: (link.relationship_type, link.source_decision_id, link.id or 0)
        )

    def get_display_id(self):
        """Get the display ID in format PREFIX-NNN (e.g., GYH-034)."""
        if self.decision_number is None:
            return None
        # Get tenant prefix from AuthConfig
        auth_config = AuthConfig.query.filter_by(domain=self.domain).first()
        if auth_config and auth_config.tenant_prefix:
            return f"{auth_config.tenant_prefix}-{self.decision_number:03d}"
        return f"ADR-{self.decision_number:03d}"  # Fallback format

    @property
    def comment_count(self):
        """Count non-deleted comments attached to this decision."""
        if not self.id:
            return 0
        return self.comments.filter(DecisionComment.deleted_at == None).count()

    def to_reference_dict(self):
        return {
            'id': self.id,
            'display_id': self.get_display_id(),
            'decision_number': self.decision_number,
            'title': self.title,
            'status': self.status,
        }

    def to_dict(self, include_spaces=False, include_relationships=False):
        result = {
            'id': self.id,
            'display_id': self.get_display_id(),
            'decision_number': self.decision_number,
            'title': self.title,
            'context': self.context,
            'decision': self.decision,
            'status': self.status,
            'consequences': self.consequences,
            'decision_type': self.decision_type,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
            'domain': self.domain,
            'tenant_id': self.tenant_id,  # v1.5
            'created_by': self.creator.to_dict() if self.creator else None,
            'updated_by': self.updated_by.to_dict() if self.updated_by else None,
            'owner': self.owner.to_dict() if self.owner else None,
            'owner_id': self.owner_id,
            'owner_email': self.owner_email,
            'comment_count': self.comment_count,
            'infrastructure': [i.to_dict() for i in self.infrastructure] if self.infrastructure else [],
        }
        if include_spaces:
            result['spaces'] = [s.to_dict() for s in self.spaces]
        if include_relationships:
            relationship_config = get_tenant_relationship_config(self.tenant_id)
            result['outgoing_relationships'] = [
                relationship.to_dict(
                    direction='outgoing',
                    relationship_type_config=get_relationship_type_config(
                        relationship.relationship_type,
                        config=relationship_config
                    )
                )
                for relationship in self.active_outgoing_relationships
            ]
            result['incoming_relationships'] = [
                relationship.to_dict(
                    direction='incoming',
                    relationship_type_config=get_relationship_type_config(
                        relationship.relationship_type,
                        config=relationship_config
                    )
                )
                for relationship in self.active_incoming_relationships
            ]
        return result

    def to_dict_with_history(self):
        """The decision with its history. Comments are not included: the web decision page adds
        them through decision_comments.comments_payload, the one place that lists them."""
        import decision_lifecycle
        data = self.to_dict(include_spaces=True, include_relationships=True)
        events = decision_lifecycle.describe_history(self, self.history)
        data['history'] = [h.to_dict(events.get(h.id)) for h in self.history]
        return data


class DecisionRelationship(db.Model):
    __tablename__ = 'decision_relationships'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    source_decision_id = db.Column(db.Integer, db.ForeignKey('architecture_decisions.id'), nullable=False, index=True)
    target_decision_id = db.Column(db.Integer, db.ForeignKey('architecture_decisions.id'), nullable=False, index=True)
    relationship_type = db.Column(db.String(64), nullable=False, index=True)
    notes = db.Column(db.Text, nullable=True)
    target_previous_status = db.Column(db.String(50), nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    updated_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    deleted_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    deleted_at = db.Column(db.DateTime, nullable=True)

    tenant = db.relationship('Tenant', backref=db.backref('decision_relationships', lazy='dynamic'))
    source_decision = db.relationship(
        'ArchitectureDecision',
        foreign_keys=[source_decision_id],
        back_populates='outgoing_relationship_links'
    )
    target_decision = db.relationship(
        'ArchitectureDecision',
        foreign_keys=[target_decision_id],
        back_populates='incoming_relationship_links'
    )
    created_by = db.relationship('User', foreign_keys=[created_by_id])
    updated_by = db.relationship('User', foreign_keys=[updated_by_id])
    deleted_by = db.relationship('User', foreign_keys=[deleted_by_id])

    __table_args__ = (
        db.Index('idx_decision_relationships_source_type', 'source_decision_id', 'relationship_type'),
        db.Index('idx_decision_relationships_target_type', 'target_decision_id', 'relationship_type'),
    )

    def to_dict(self, direction='outgoing', relationship_type_config=None):
        relationship_type_config = relationship_type_config or {}
        counterpart = self.target_decision if direction == 'outgoing' else self.source_decision
        label = relationship_type_config.get('label', self.relationship_type)
        if direction == 'incoming':
            label = relationship_type_config.get('inverse_label', label)

        return {
            'id': self.id,
            'direction': direction,
            'relationship_type': self.relationship_type,
            'label': label,
            'inverse_label': relationship_type_config.get('inverse_label'),
            'description': relationship_type_config.get('description', ''),
            'notes': self.notes,
            'has_status_effect': bool(relationship_type_config.get('has_status_effect')),
            'counterpart': counterpart.to_reference_dict() if counterpart else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


def get_tenant_relationship_config(tenant_id=None):
    if not tenant_id:
        return normalize_relationship_settings(None)

    settings = TenantSettings.query.filter_by(tenant_id=tenant_id).first()
    if not settings:
        return normalize_relationship_settings(None)
    return settings.get_decision_relationship_config()


def get_tenant_relationship_catalog(tenant_id=None):
    catalog = get_effective_relationship_catalog(get_tenant_relationship_config(tenant_id))
    return {
        'packs': catalog['packs'],
        'types': catalog['types'],
        'default_selected_pack_ids': catalog.get('default_selected_pack_ids', []),
    }


def normalize_decision_relationships(requested_relationships, tenant_id=None, source_decision_id=None):
    if requested_relationships is None:
        return []

    if not isinstance(requested_relationships, list):
        raise ValueError("relationships must be a list")

    relationship_config = get_tenant_relationship_config(tenant_id)
    normalized = []
    seen_relationships = set()

    for index, raw_relationship in enumerate(requested_relationships):
        if not isinstance(raw_relationship, dict):
            raise ValueError(f"relationships[{index}] must be an object")

        relationship_type = str(raw_relationship.get('relationship_type') or '').strip()
        if not relationship_type:
            raise ValueError(f"relationships[{index}].relationship_type is required")
        if not get_relationship_type_config(relationship_type, config=relationship_config):
            raise ValueError(f"Unknown relationship type: {relationship_type}")

        raw_target_id = raw_relationship.get('target_decision_id')
        try:
            target_decision_id = int(raw_target_id)
        except (TypeError, ValueError):
            raise ValueError(f"relationships[{index}].target_decision_id must be an integer")

        if target_decision_id <= 0:
            raise ValueError(f"relationships[{index}].target_decision_id must be a positive integer")

        if source_decision_id and target_decision_id == source_decision_id:
            raise ValueError("A decision cannot be related to itself")

        notes = str(raw_relationship.get('notes') or '').strip()
        if len(notes) > 2000:
            raise ValueError("Relationship notes must be 2000 characters or fewer")

        relationship_key = (target_decision_id, relationship_type)
        if relationship_key in seen_relationships:
            raise ValueError(
                f"Duplicate relationship for target decision {target_decision_id} and type {relationship_type}"
            )

        seen_relationships.add(relationship_key)
        normalized.append({
            'target_decision_id': target_decision_id,
            'relationship_type': relationship_type,
            'notes': notes or None,
        })

    return sorted(
        normalized,
        key=lambda relationship: (
            relationship['relationship_type'],
            relationship['target_decision_id'],
            relationship['notes'] or '',
        )
    )


def decision_relationships_changed(decision, requested_relationships):
    normalized_requested = normalize_decision_relationships(
        requested_relationships,
        tenant_id=decision.tenant_id,
        source_decision_id=decision.id
    )
    normalized_existing = sorted(
        [
            {
                'target_decision_id': relationship.target_decision_id,
                'relationship_type': relationship.relationship_type,
                'notes': (relationship.notes or None),
            }
            for relationship in decision.active_outgoing_relationships
        ],
        key=lambda relationship: (
            relationship['relationship_type'],
            relationship['target_decision_id'],
            relationship['notes'] or '',
        )
    )
    return normalized_existing != normalized_requested


def _find_relationship_target(source_decision, target_decision_id):
    query = ArchitectureDecision.query.filter(
        ArchitectureDecision.id == target_decision_id,
        ArchitectureDecision.deleted_at == None
    )
    if source_decision.tenant_id:
        query = query.filter(ArchitectureDecision.tenant_id == source_decision.tenant_id)
    else:
        query = query.filter(ArchitectureDecision.domain == source_decision.domain)
    return query.first()


def _would_create_supersedes_cycle(source_decision, target_decision):
    if not source_decision.id or not target_decision.id:
        return False
    if source_decision.id == target_decision.id:
        return True

    pending_ids = [target_decision.id]
    visited_ids = set()

    while pending_ids:
        current_id = pending_ids.pop()
        if current_id in visited_ids:
            continue
        visited_ids.add(current_id)

        if current_id == source_decision.id:
            return True

        query = DecisionRelationship.query.filter(
            DecisionRelationship.source_decision_id == current_id,
            DecisionRelationship.relationship_type == 'supersedes',
            DecisionRelationship.deleted_at == None
        )
        if source_decision.tenant_id:
            query = query.filter(DecisionRelationship.tenant_id == source_decision.tenant_id)

        pending_ids.extend(link.target_decision_id for link in query.all())

    return False


def live_supersedes_links_query(target_decision_id, tenant_id=None):
    """The supersedes links that point at a decision and count: not removed, and from a
    decision that is not deleted.

    A decision soft-deleted before 2.10.0 kept its supersedes links. Such a link
    counts nowhere (status rules, `superseded_by`, the already-superseded check,
    restore counting, undo), so its target reads as a record marked superseded
    without a link.
    """
    from sqlalchemy.orm import aliased
    source = aliased(ArchitectureDecision)
    query = DecisionRelationship.query.join(
        source, DecisionRelationship.source_decision_id == source.id
    ).filter(
        DecisionRelationship.target_decision_id == target_decision_id,
        DecisionRelationship.relationship_type == 'supersedes',
        DecisionRelationship.deleted_at.is_(None),
        source.deleted_at.is_(None),
    )
    if tenant_id:
        query = query.filter(DecisionRelationship.tenant_id == tenant_id)
    return query


def lock_decisions(decisions):
    """Lock the rows of these decisions for the rest of the transaction, in ascending id order,
    and reload them (PostgreSQL SELECT ... FOR UPDATE; SQLite ignores it and serialises writes
    itself). Lock order everywhere: the organisation row first (creating a decision), then
    decision rows by ascending id, so two requests never wait on each other in a circle.
    Pending changes are flushed first so the reload loses nothing."""
    wanted = sorted({d.id for d in decisions if d is not None and d.id is not None})
    if not wanted:
        return
    db.session.flush()
    for decision_id in wanted:
        decision_lock_query(decision_id).first()


def decision_lock_query(decision_id):
    """SELECT ... FOR UPDATE on one decision, reloading it (see lock_decisions)."""
    return db.session.query(ArchitectureDecision).filter(
        ArchitectureDecision.id == decision_id
    ).populate_existing().with_for_update()


def _build_supersedes_reason(source_decision):
    display_id = source_decision.get_display_id() or (
        f"ADR-{source_decision.decision_number}" if source_decision.decision_number else f"ADR-{source_decision.id}"
    )
    return f"Superseded by {display_id}"


def _restore_superseded_target_status(relationship, actor=None, channel=None, client_ref=None, note=None,
                                      status_from=None):
    """Give the target of a supersedes link that is being removed its earlier status back,
    when no other active supersedes link points at it. Returns True when it was restored.

    The earlier status is the one `relationship` recorded, or the one `status_from` (another
    supersedes link to the same decision) recorded: undoing every link at once restores the
    status recorded by the oldest, the status before the decision was first superseded."""
    target_decision = relationship.target_decision
    if not target_decision or target_decision.deleted_at is not None:
        return False

    # Other links that still count (removed links and links from deleted decisions do not)
    other_supersedes = live_supersedes_links_query(
        target_decision.id, relationship.tenant_id
    ).filter(DecisionRelationship.id != relationship.id)
    if other_supersedes.count() > 0:
        return False

    if target_decision.status != 'superseded':
        return False

    # What it was before this link: a record already marked superseded without a
    # link stays superseded; nothing recorded (links older than the field) gives
    # 'accepted', as before, and the entry says the status was not recorded.
    import decision_lifecycle
    previous = (status_from or relationship).target_previous_status
    unrecorded = False
    if previous not in ArchitectureDecision.VALID_STATUSES:
        restored_status = 'accepted'
        unrecorded = True
    else:
        restored_status = previous

    decision_lifecycle.undo_supersede(
        target_decision,
        restored_status=restored_status,
        superseding_decision=relationship.source_decision,
        superseding_decision_id=relationship.source_decision_id,
        actor=actor,
        channel=channel,
        client_ref=client_ref,
        note=note,
        previous_status_unrecorded=unrecorded,
    )
    return True


def _supersedes_targets_moved(decision, existing_by_key, requested_by_key):
    """The decisions whose status a supersedes link added or removed by a sync moves."""
    return [
        existing_relationship.target_decision
        for relationship_key, existing_relationship in existing_by_key.items()
        if relationship_key not in requested_by_key and existing_relationship.relationship_type == 'supersedes'
    ] + [
        _find_relationship_target(decision, requested_relationship['target_decision_id'])
        for relationship_key, requested_relationship in requested_by_key.items()
        if relationship_key not in existing_by_key and requested_relationship['relationship_type'] == 'supersedes'
    ]


def supersedes_targets_of_sync(decision, normalized_requested):
    """The decisions a sync_decision_relationships(decision, normalized_requested) call would
    lock, so a caller that also locks `decision` can take every lock at once, in order."""
    requested_by_key = {
        (relationship['target_decision_id'], relationship['relationship_type']): relationship
        for relationship in normalized_requested
    }
    existing_by_key = {
        (relationship.target_decision_id, relationship.relationship_type): relationship
        for relationship in decision.active_outgoing_relationships
    }
    return _supersedes_targets_moved(decision, existing_by_key, requested_by_key)


def sync_decision_relationships(decision, requested_relationships, actor=None, channel=None, client_ref=None,
                                note=None):
    """Make the decision's outgoing relationships the requested ones.

    Adding a supersedes link marks the target superseded and removing the last
    one restores its earlier status; both go through decision_lifecycle, which
    writes the target's history entry. `channel` and `client_ref` are recorded
    on those entries. With a channel, the rules of that channel apply to adding
    or removing a supersedes link: authority over the target and, where one is
    required, a note (`note`, or for a new link its own notes); a refusal raises
    decision_lifecycle.LifecycleError before anything changes. Flushes nothing
    itself and never commits.
    """
    import decision_lifecycle

    normalized_requested = normalize_decision_relationships(
        requested_relationships,
        tenant_id=decision.tenant_id,
        source_decision_id=decision.id
    )
    requested_by_key = {
        (relationship['target_decision_id'], relationship['relationship_type']): relationship
        for relationship in normalized_requested
    }
    existing_by_key = {
        (relationship.target_decision_id, relationship.relationship_type): relationship
        for relationship in decision.active_outgoing_relationships
    }
    now = datetime.now(timezone.utc)

    # Lock the decisions whose status a supersedes link added or removed here moves,
    # so the already-superseded check and a status change cannot race
    lock_decisions(_supersedes_targets_moved(decision, existing_by_key, requested_by_key))

    # Check every supersedes link that is added or removed before changing anything
    for relationship_key, existing_relationship in existing_by_key.items():
        if relationship_key not in requested_by_key and existing_relationship.relationship_type == 'supersedes' \
                and existing_relationship.target_decision is not None:
            decision_lifecycle.check_supersedes_change(
                existing_relationship.target_decision, actor=actor, channel=channel, note=note)
    for relationship_key, requested_relationship in requested_by_key.items():
        if relationship_key in existing_by_key or requested_relationship['relationship_type'] != 'supersedes':
            continue
        target_decision = _find_relationship_target(decision, requested_relationship['target_decision_id'])
        if target_decision is not None:
            decision_lifecycle.check_supersedes_change(
                target_decision, actor=actor, channel=channel,
                note=requested_relationship.get('notes') or note)

    for relationship_key, existing_relationship in existing_by_key.items():
        if relationship_key in requested_by_key:
            updated_notes = requested_by_key[relationship_key].get('notes')
            if (existing_relationship.notes or None) != updated_notes:
                existing_relationship.notes = updated_notes
                existing_relationship.updated_by_id = actor.id if actor else existing_relationship.updated_by_id
            continue

        if existing_relationship.relationship_type == 'supersedes':
            _restore_superseded_target_status(existing_relationship, actor, channel, client_ref, note=note)

        existing_relationship.deleted_at = now
        existing_relationship.deleted_by_id = actor.id if actor else None
        existing_relationship.updated_by_id = actor.id if actor else existing_relationship.updated_by_id

    for relationship_key, requested_relationship in requested_by_key.items():
        if relationship_key in existing_by_key:
            continue

        target_decision = _find_relationship_target(decision, requested_relationship['target_decision_id'])
        if not target_decision:
            raise ValueError(f"Target decision not found: {requested_relationship['target_decision_id']}")

        target_previous_status = None
        if requested_relationship['relationship_type'] == 'supersedes':
            if _would_create_supersedes_cycle(decision, target_decision):
                raise ValueError("Supersedes relationships cannot form a cycle")

            existing_supersedes = live_supersedes_links_query(target_decision.id, decision.tenant_id)
            if existing_supersedes.count() > 0:
                raise ValueError("That decision is already superseded by another active decision")

            target_previous_status = target_decision.status
            if target_decision.status != 'superseded':
                reason = _build_supersedes_reason(decision)
                given = requested_relationship.get('notes') or note
                if given:
                    reason = decision_lifecycle._with_prefix(f'{reason}:', given)
                decision_lifecycle.mark_superseded(
                    target_decision,
                    superseding_decision=decision,
                    reason=reason,
                    actor=actor,
                    channel=channel,
                    client_ref=client_ref,
                )

        new_relationship = DecisionRelationship(
            tenant_id=decision.tenant_id,
            source_decision_id=decision.id,
            target_decision_id=target_decision.id,
            relationship_type=requested_relationship['relationship_type'],
            notes=requested_relationship.get('notes'),
            target_previous_status=target_previous_status,
            created_by_id=actor.id if actor else None,
            updated_by_id=actor.id if actor else None,
        )
        db.session.add(new_relationship)


class DecisionHistory(db.Model):
    """Table for tracking update history of Architecture Decisions."""

    __tablename__ = 'decision_history'

    id = db.Column(db.Integer, primary_key=True)
    decision_id = db.Column(db.Integer, db.ForeignKey('architecture_decisions.id'), nullable=False)

    # Snapshot of the decision at the time of change
    title = db.Column(db.String(255), nullable=False)
    context = db.Column(db.Text, nullable=False)
    decision_text = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(50), nullable=False)
    consequences = db.Column(db.Text, nullable=False)
    decision_type = db.Column(db.String(100), nullable=True)

    # Metadata about the change
    changed_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    change_reason = db.Column(db.String(500), nullable=True)
    changed_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # The event (from 2.10.0; NULL on older rows, whose values are derived when
    # read: see decision_lifecycle.describe_history). Written once, never updated.
    event_type = db.Column(db.String(30), nullable=True)
    previous_status = db.Column(db.String(50), nullable=True)
    new_status = db.Column(db.String(50), nullable=True)
    changed_fields = db.Column(db.Text, nullable=True)  # JSON list of field names
    channel = db.Column(db.String(20), nullable=True)
    # For AI clients: which credential acted, as kind ('api_key' or
    # 'oauth_grant') and id. The name is looked up when read, because key
    # names are personal data that erasure clears and this row never changes.
    client_ref_kind = db.Column(db.String(20), nullable=True)
    client_ref_id = db.Column(db.Integer, nullable=True)
    # The other decision of a supersede or relationship change. No foreign
    # key: the other decision may be erased while this history remains.
    related_decision_id = db.Column(db.Integer, nullable=True)

    # Relationships
    changed_by = db.relationship('User', foreign_keys=[changed_by_id])

    def to_dict(self, event=None):
        """The entry, with its event fields (`event` from decision_lifecycle.describe_history;
        without it, only what the row stores is given)."""
        if event is None:
            import decision_lifecycle
            event = decision_lifecycle.stored_event_fields(self)
        result = {
            'id': self.id,
            'decision_id': self.decision_id,
            'title': self.title,
            'context': self.context,
            'decision': self.decision_text,
            'status': self.status,
            'consequences': self.consequences,
            'decision_type': self.decision_type,
            'changed_at': self.changed_at.isoformat(),
            'change_reason': self.change_reason,
            'changed_by': self.changed_by.to_dict() if self.changed_by else None,
        }
        result.update(event)
        return result


class HistoryIsAppendOnly(RuntimeError):
    """Raised when code tries to change or remove a decision history row through the ORM."""


@sa_event.listens_for(DecisionHistory, 'before_update')
def _refuse_history_update(mapper, connection, target):
    raise HistoryIsAppendOnly(
        f'Decision history is append-only: entry {target.id} cannot be changed')


@sa_event.listens_for(DecisionHistory, 'before_delete')
def _refuse_history_delete(mapper, connection, target):
    # Bulk deletes (retention's permanent removal of a decision 30 days after
    # it was deleted, and the erasure of an organisation) do not pass through
    # mapper events and keep working.
    raise HistoryIsAppendOnly(
        f'Decision history is append-only: entry {target.id} cannot be deleted')


class DecisionComment(db.Model):
    """Comments attached to Architecture Decision Records."""

    __tablename__ = 'decision_comments'

    id = db.Column(db.Integer, primary_key=True)
    decision_id = db.Column(db.Integer, db.ForeignKey('architecture_decisions.id'), nullable=False, index=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    body = db.Column(db.Text, nullable=False)
    author_display = db.Column(db.String(255), nullable=True)
    # The channel it was written through, with decision_history.channel's values
    # ('web', 'mcp', ...); NULL for comments written before migration 2.12.0
    channel = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    deleted_at = db.Column(db.DateTime, nullable=True)
    deleted_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    user = db.relationship('User', foreign_keys=[user_id])
    deleted_by = db.relationship('User', foreign_keys=[deleted_by_id])
    tenant = db.relationship('Tenant', backref=db.backref('decision_comments', lazy='dynamic'))

    # No to_dict or author helper here: comments are listed and named only through
    # decision_comments.py (comment_payload, author_name), which never shows an email address.


class AccessRequest(db.Model):
    """Access requests for users wanting to join an existing tenant."""

    __tablename__ = 'access_requests'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    domain = db.Column(db.String(255), nullable=False, index=True)
    reason = db.Column(db.Text, nullable=True)  # Optional reason for requesting access
    status = db.Column(db.String(20), nullable=False, default='pending')  # pending, approved, rejected
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Admin who processed the request
    processed_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    processed_at = db.Column(db.DateTime, nullable=True)
    rejection_reason = db.Column(db.Text, nullable=True)

    # Relationships
    processed_by = db.relationship('User', foreign_keys=[processed_by_id])

    # Valid statuses
    VALID_STATUSES = ['pending', 'approved', 'rejected']

    def to_dict(self):
        return {
            'id': self.id,
            'email': self.email,
            'name': self.name,
            'domain': self.domain,
            'reason': self.reason,
            'status': self.status,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
            'processed_by': self.processed_by.to_dict() if self.processed_by else None,
            'processed_at': self.processed_at.isoformat() if self.processed_at else None,
            'rejection_reason': self.rejection_reason,
        }


class RoleRequest(db.Model):
    """Role elevation requests from users wanting steward or admin privileges."""

    __tablename__ = 'role_requests'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)
    requested_role = db.Column(db.Enum(RequestedRole), nullable=False)
    reason = db.Column(db.Text, nullable=True)  # Why they need this role
    status = db.Column(db.Enum(RequestStatus), nullable=False, default=RequestStatus.PENDING)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    rejection_reason = db.Column(db.Text, nullable=True)

    # Relationships
    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('role_requests', lazy='dynamic'))
    tenant = db.relationship('Tenant', backref=db.backref('role_requests', lazy='dynamic'))
    reviewed_by = db.relationship('User', foreign_keys=[reviewed_by_id])

    # Constraints - one pending request per user per tenant
    __table_args__ = (
        db.Index('idx_user_tenant_status', 'user_id', 'tenant_id', 'status'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'user': self.user.to_dict() if self.user else None,
            'tenant_id': self.tenant_id,
            'requested_role': self.requested_role.value,
            'reason': self.reason,
            'status': self.status.value,
            'created_at': self.created_at.isoformat(),
            'reviewed_at': self.reviewed_at.isoformat() if self.reviewed_at else None,
            'reviewed_by': self.reviewed_by.to_dict() if self.reviewed_by else None,
            'rejection_reason': self.rejection_reason,
        }


class SetupToken(db.Model):
    """Setup tokens for users to set up their credentials (passkey/password).

    Tokens are encrypted using Fernet symmetric encryption for security.
    The encrypted token contains the user_id and expiry timestamp.
    """

    __tablename__ = 'setup_tokens'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)  # Nullable for pre-user tokens
    email = db.Column(db.String(320), nullable=True)  # For tokens created before user exists
    token_hash = db.Column(db.String(255), nullable=False, unique=True, index=True)  # Hash of the token for lookup
    purpose = db.Column(db.String(20), nullable=False, default='initial_setup')  # 'initial_setup', 'account_recovery', 'admin_invite'
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    # Relationships
    user = db.relationship('User', foreign_keys=[user_id])

    # Token validity
    TOKEN_VALIDITY_HOURS = 48  # Default for admin invites
    RECOVERY_VALIDITY_HOURS = 2  # Shorter for account recovery
    VERIFICATION_VALIDITY_HOURS = 2  # For email verification

    # Valid purposes
    PURPOSE_INITIAL_SETUP = 'initial_setup'
    PURPOSE_ACCOUNT_RECOVERY = 'account_recovery'
    PURPOSE_ADMIN_INVITE = 'admin_invite'
    VALID_PURPOSES = [PURPOSE_INITIAL_SETUP, PURPOSE_ACCOUNT_RECOVERY, PURPOSE_ADMIN_INVITE]

    def is_expired(self):
        return datetime.now(timezone.utc).replace(tzinfo=None) > self.expires_at

    def is_used(self):
        return self.used_at is not None

    def is_valid(self):
        return not self.is_expired() and not self.is_used()

    @staticmethod
    def _get_encryption_key():
        """Get or generate the encryption key for setup tokens."""
        import os
        import base64
        from hashlib import sha256

        # Use app secret key as base for encryption key
        secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')
        # Derive a 32-byte key using SHA-256
        key_bytes = sha256(secret.encode()).digest()
        return base64.urlsafe_b64encode(key_bytes)

    @staticmethod
    def _encrypt_token_data(user_id: int, expires_at: datetime) -> str:
        """Encrypt user_id and expiry into a token string."""
        import json
        from cryptography.fernet import Fernet

        key = SetupToken._get_encryption_key()
        fernet = Fernet(key)

        payload = json.dumps({
            'user_id': user_id,
            'expires_at': expires_at.isoformat(),
            'created_at': datetime.now(timezone.utc).isoformat()
        })

        encrypted = fernet.encrypt(payload.encode())
        return encrypted.decode()

    @staticmethod
    def _decrypt_token_data(token: str) -> dict:
        """Decrypt token to get user_id and expiry."""
        import json
        from cryptography.fernet import Fernet, InvalidToken

        key = SetupToken._get_encryption_key()
        fernet = Fernet(key)

        try:
            decrypted = fernet.decrypt(token.encode())
            return json.loads(decrypted.decode())
        except (InvalidToken, json.JSONDecodeError):
            return None

    @staticmethod
    def _hash_token(token: str) -> str:
        """Create a hash of the token for secure storage and lookup."""
        from hashlib import sha256
        return sha256(token.encode()).hexdigest()

    @staticmethod
    def generate_token(user_id: int, expires_at: datetime) -> str:
        """Generate an encrypted secure token."""
        return SetupToken._encrypt_token_data(user_id, expires_at)

    @staticmethod
    def validate_token(token: str):
        """Validate a token and return the SetupToken record if valid."""
        # Decrypt the token to get payload
        payload = SetupToken._decrypt_token_data(token)
        if not payload:
            return None, 'Invalid token format'

        # Look up by hash
        token_hash = SetupToken._hash_token(token)
        setup_token = SetupToken.query.filter_by(token_hash=token_hash).first()

        if not setup_token:
            return None, 'Token not found or already invalidated'

        if setup_token.is_used():
            return None, 'Token has already been used'

        if setup_token.is_expired():
            return None, 'Token has expired'

        return setup_token, None

    @staticmethod
    def create_for_user(user, validity_hours=None, purpose=None):
        """Create a new setup token for a user."""
        from datetime import timedelta

        # Set default purpose
        if purpose is None:
            purpose = SetupToken.PURPOSE_INITIAL_SETUP

        # Set default validity based on purpose
        if validity_hours is None:
            if purpose == SetupToken.PURPOSE_ACCOUNT_RECOVERY:
                validity_hours = SetupToken.RECOVERY_VALIDITY_HOURS
            else:
                validity_hours = SetupToken.TOKEN_VALIDITY_HOURS

        # Invalidate any existing tokens for this user with the same purpose
        SetupToken.query.filter_by(user_id=user.id, purpose=purpose, used_at=None).update({
            'used_at': datetime.now(timezone.utc)
        })
        db.session.flush()

        expires_at = datetime.now(timezone.utc) + timedelta(hours=validity_hours)
        token_string = SetupToken.generate_token(user.id, expires_at)
        token_hash = SetupToken._hash_token(token_string)

        setup_token = SetupToken(
            user_id=user.id,
            email=user.email,
            token_hash=token_hash,
            purpose=purpose,
            expires_at=expires_at
        )
        db.session.add(setup_token)
        db.session.commit()

        # Return both the record and the actual token string
        # The token string is returned only once at creation time
        setup_token._token_string = token_string
        return setup_token

    def to_dict(self, include_token=False):
        result = {
            'id': self.id,
            'user_id': self.user_id,
            'email': self.email,
            'purpose': self.purpose,
            'expires_at': self.expires_at.isoformat(),
            'used_at': self.used_at.isoformat() if self.used_at else None,
            'created_at': self.created_at.isoformat(),
            'is_valid': self.is_valid(),
            'hours_remaining': max(0, int((self.expires_at - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds() / 3600)) if not self.is_expired() else 0,
        }
        # Only include actual token if explicitly requested (e.g., at creation time)
        if include_token and hasattr(self, '_token_string'):
            result['token'] = self._token_string
        return result


class EmailVerification(db.Model):
    """Email verification tokens for validating user email addresses."""

    __tablename__ = 'email_verifications'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    name = db.Column(db.String(255), nullable=True)  # Store name for new signups
    token = db.Column(db.String(255), nullable=False, unique=True)
    purpose = db.Column(db.String(50), nullable=False, default='signup')  # 'signup', 'login', 'access_request'
    domain = db.Column(db.String(255), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    verified_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    # For access requests, store the reason
    access_request_reason = db.Column(db.Text, nullable=True)

    def is_expired(self):
        return datetime.now(timezone.utc).replace(tzinfo=None) > self.expires_at

    def is_verified(self):
        return self.verified_at is not None

    def to_dict(self):
        return {
            'id': self.id,
            'email': self.email,
            'name': self.name,
            'purpose': self.purpose,
            'domain': self.domain,
            'expires_at': self.expires_at.isoformat(),
            'verified_at': self.verified_at.isoformat() if self.verified_at else None,
            'created_at': self.created_at.isoformat(),
        }


def save_history(decision, change_reason=None, changed_by=None):
    """Save the current state of a decision to history, without event fields.

    Kept for older callers and tests. Application code records history through
    decision_lifecycle, which writes the event fields as well; a test fails if
    any other file calls this.
    """
    history_entry = DecisionHistory(
        decision_id=decision.id,
        title=decision.title,
        context=decision.context,
        decision_text=decision.decision,
        status=decision.status,
        consequences=decision.consequences,
        decision_type=decision.decision_type,
        change_reason=change_reason,
        changed_by_id=changed_by.id if changed_by else None
    )
    db.session.add(history_entry)
    return history_entry


# EE:START - Slack Integration Models
# ============================================================================
# SLACK INTEGRATION MODELS (Enterprise Edition)
# ============================================================================

class SlackWorkspace(db.Model):
    """Slack workspace installation for a tenant."""

    __tablename__ = 'slack_workspaces'

    # Status values
    STATUS_PENDING_CLAIM = 'pending_claim'
    STATUS_ACTIVE = 'active'
    STATUS_DISCONNECTED = 'disconnected'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=True, unique=True, index=True)
    workspace_id = db.Column(db.String(50), nullable=False, unique=True, index=True)  # Slack team_id
    workspace_name = db.Column(db.String(255), nullable=True)

    # Encrypted bot token (xoxb-...)
    bot_token_encrypted = db.Column(db.Text, nullable=False)

    # Claim tracking
    status = db.Column(db.String(20), default=STATUS_PENDING_CLAIM)
    claimed_at = db.Column(db.DateTime, nullable=True)
    claimed_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # Notification settings
    default_channel_id = db.Column(db.String(50), nullable=True)
    default_channel_name = db.Column(db.String(255), nullable=True)
    notifications_enabled = db.Column(db.Boolean, default=True)
    notify_on_create = db.Column(db.Boolean, default=True)
    notify_on_status_change = db.Column(db.Boolean, default=True)

    # Status
    is_active = db.Column(db.Boolean, default=True)
    installed_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    last_activity_at = db.Column(db.DateTime, nullable=True)

    # App version tracking (for upgrade management)
    granted_scopes = db.Column(db.Text, nullable=True)  # Comma-separated list of granted OAuth scopes
    scopes_updated_at = db.Column(db.DateTime, nullable=True)  # When scopes were last updated
    app_version = db.Column(db.String(20), nullable=True)  # Version at time of install/upgrade

    # Relationships
    tenant = db.relationship('Tenant', backref=db.backref('slack_workspace', uselist=False))
    claimed_by = db.relationship('User', foreign_keys=[claimed_by_id])
    user_mappings = db.relationship('SlackUserMapping', backref='workspace', lazy='dynamic', cascade='all, delete-orphan')

    def to_dict(self, include_upgrade_info=False):
        result = {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'workspace_id': self.workspace_id,
            'workspace_name': self.workspace_name,
            'status': self.status,
            'claimed_at': self.claimed_at.isoformat() if self.claimed_at else None,
            'default_channel_id': self.default_channel_id,
            'default_channel_name': self.default_channel_name,
            'notifications_enabled': self.notifications_enabled,
            'notify_on_create': self.notify_on_create,
            'notify_on_status_change': self.notify_on_status_change,
            'is_active': self.is_active,
            'installed_at': self.installed_at.isoformat() if self.installed_at else None,
            'last_activity_at': self.last_activity_at.isoformat() if self.last_activity_at else None,
            'app_version': self.app_version,
            'granted_scopes': self.granted_scopes.split(',') if self.granted_scopes else [],
        }

        if include_upgrade_info:
            from slack_upgrade import get_upgrade_info, get_workspace_scopes
            scopes = get_workspace_scopes(self)
            result['upgrade_info'] = get_upgrade_info(scopes)

        return result


class SlackUserMapping(db.Model):
    """Maps Slack users to ADR platform users."""

    __tablename__ = 'slack_user_mappings'

    id = db.Column(db.Integer, primary_key=True)
    slack_workspace_id = db.Column(db.Integer, db.ForeignKey('slack_workspaces.id'), nullable=False, index=True)
    slack_user_id = db.Column(db.String(50), nullable=False, index=True)  # Slack user ID (U...)
    slack_email = db.Column(db.String(320), nullable=True)  # Email from Slack profile

    # Linked ADR user (nullable - may not be linked yet)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # How the user was linked
    link_method = db.Column(db.String(20), nullable=True)  # 'auto_email', 'browser_auth'

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    linked_at = db.Column(db.DateTime, nullable=True)

    # Relationships
    user = db.relationship('User', backref=db.backref('slack_mappings', lazy='dynamic'))

    # Unique constraint: one mapping per slack user per workspace
    __table_args__ = (
        db.UniqueConstraint('slack_workspace_id', 'slack_user_id', name='uq_slack_user_workspace'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'slack_workspace_id': self.slack_workspace_id,
            'slack_user_id': self.slack_user_id,
            'slack_email': self.slack_email,
            'user_id': self.user_id,
            'link_method': self.link_method,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'linked_at': self.linked_at.isoformat() if self.linked_at else None,
        }
# EE:END - Slack Integration Models


# EE:START - Microsoft Teams Integration Models
# ============================================================================
# MICROSOFT TEAMS INTEGRATION MODELS (Enterprise Edition)
# ============================================================================

class TeamsWorkspace(db.Model):
    """Microsoft Teams workspace (tenant) installation for a Decision Records tenant."""

    __tablename__ = 'teams_workspaces'

    # Status values
    STATUS_PENDING_CONSENT = 'pending_consent'
    STATUS_ACTIVE = 'active'
    STATUS_DISCONNECTED = 'disconnected'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=True, unique=True, index=True)

    # Azure AD / Microsoft 365 tenant info
    ms_tenant_id = db.Column(db.String(50), nullable=False, unique=True, index=True)  # Azure AD tenant ID (GUID)
    ms_tenant_name = db.Column(db.String(255), nullable=True)  # Display name

    # Service URL for proactive messaging (varies by region)
    service_url = db.Column(db.String(500), nullable=True)  # e.g., https://smba.trafficmanager.net/amer/

    # Bot installation info
    bot_id = db.Column(db.String(100), nullable=True)  # Bot's Azure AD app ID

    # Status tracking
    status = db.Column(db.String(20), default=STATUS_PENDING_CONSENT)
    consent_granted_at = db.Column(db.DateTime, nullable=True)
    consent_granted_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # Notification settings
    default_channel_id = db.Column(db.String(100), nullable=True)  # Teams channel ID
    default_channel_name = db.Column(db.String(255), nullable=True)
    default_team_id = db.Column(db.String(100), nullable=True)  # Parent team ID
    default_team_name = db.Column(db.String(255), nullable=True)
    notifications_enabled = db.Column(db.Boolean, default=True)
    notify_on_create = db.Column(db.Boolean, default=True)
    notify_on_status_change = db.Column(db.Boolean, default=True)

    # State
    is_active = db.Column(db.Boolean, default=True)
    installed_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    last_activity_at = db.Column(db.DateTime, nullable=True)

    # App version tracking
    app_version = db.Column(db.String(20), nullable=True)

    # Relationships
    tenant = db.relationship('Tenant', backref=db.backref('teams_workspace', uselist=False))
    consent_granted_by = db.relationship('User', foreign_keys=[consent_granted_by_id])
    user_mappings = db.relationship('TeamsUserMapping', backref='workspace', lazy='dynamic', cascade='all, delete-orphan')
    conversation_references = db.relationship('TeamsConversationReference', backref='workspace', lazy='dynamic', cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id,
            'tenant_id': self.tenant_id,
            'ms_tenant_id': self.ms_tenant_id,
            'ms_tenant_name': self.ms_tenant_name,
            'status': self.status,
            'consent_granted_at': self.consent_granted_at.isoformat() if self.consent_granted_at else None,
            'default_channel_id': self.default_channel_id,
            'default_channel_name': self.default_channel_name,
            'default_team_id': self.default_team_id,
            'default_team_name': self.default_team_name,
            'notifications_enabled': self.notifications_enabled,
            'notify_on_create': self.notify_on_create,
            'notify_on_status_change': self.notify_on_status_change,
            'is_active': self.is_active,
            'installed_at': self.installed_at.isoformat() if self.installed_at else None,
            'last_activity_at': self.last_activity_at.isoformat() if self.last_activity_at else None,
            'app_version': self.app_version,
        }


class TeamsUserMapping(db.Model):
    """Maps Teams users to Decision Records platform users."""

    __tablename__ = 'teams_user_mappings'

    id = db.Column(db.Integer, primary_key=True)
    teams_workspace_id = db.Column(db.Integer, db.ForeignKey('teams_workspaces.id'), nullable=False, index=True)

    # Azure AD user identifiers
    aad_object_id = db.Column(db.String(50), nullable=False, index=True)  # Azure AD user object ID (GUID)
    aad_user_principal_name = db.Column(db.String(320), nullable=True)  # UPN (often email)
    aad_email = db.Column(db.String(320), nullable=True)  # Email from Graph profile
    aad_display_name = db.Column(db.String(255), nullable=True)

    # Linked Decision Records user (nullable - may not be linked yet)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # How the user was linked
    link_method = db.Column(db.String(20), nullable=True)  # 'auto_email', 'auto_upn', 'browser_auth'

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    linked_at = db.Column(db.DateTime, nullable=True)

    # Relationships
    user = db.relationship('User', backref=db.backref('teams_mappings', lazy='dynamic'))

    # Unique constraint: one mapping per Teams user per workspace
    __table_args__ = (
        db.UniqueConstraint('teams_workspace_id', 'aad_object_id', name='uq_teams_user_workspace'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'teams_workspace_id': self.teams_workspace_id,
            'aad_object_id': self.aad_object_id,
            'aad_user_principal_name': self.aad_user_principal_name,
            'aad_email': self.aad_email,
            'aad_display_name': self.aad_display_name,
            'user_id': self.user_id,
            'link_method': self.link_method,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'linked_at': self.linked_at.isoformat() if self.linked_at else None,
        }


class TeamsConversationReference(db.Model):
    """Stores conversation references for proactive messaging to Teams channels."""

    __tablename__ = 'teams_conversation_references'

    id = db.Column(db.Integer, primary_key=True)
    teams_workspace_id = db.Column(db.Integer, db.ForeignKey('teams_workspaces.id'), nullable=False, index=True)

    # Conversation identifiers
    conversation_id = db.Column(db.String(500), nullable=False)  # Teams conversation ID
    channel_id = db.Column(db.String(100), nullable=True)  # Channel ID if in a channel
    team_id = db.Column(db.String(100), nullable=True)  # Team ID if in a team

    # Serialized ConversationReference object (JSON)
    # Contains: activityId, user, bot, conversation, channelId, serviceUrl
    reference_json = db.Column(db.Text, nullable=False)

    # Context type
    context_type = db.Column(db.String(20), nullable=False)  # 'channel', 'personal', 'group'

    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # Unique constraint: one reference per conversation per workspace
    __table_args__ = (
        db.UniqueConstraint('teams_workspace_id', 'conversation_id', name='uq_teams_conversation'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'teams_workspace_id': self.teams_workspace_id,
            'conversation_id': self.conversation_id,
            'channel_id': self.channel_id,
            'team_id': self.team_id,
            'context_type': self.context_type,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }
# EE:END - Microsoft Teams Integration Models


# EE:START - Blog/Content Models
class BlogPost(db.Model):
    """Blog posts for the marketing website. (Enterprise Edition)"""

    __tablename__ = 'blog_posts'

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(255), nullable=False, unique=True, index=True)  # URL-friendly slug
    title = db.Column(db.String(500), nullable=False)
    excerpt = db.Column(db.Text, nullable=False)  # Short description for list view
    author = db.Column(db.String(255), nullable=False, default='Decision Records')
    category = db.Column(db.String(100), nullable=False)  # Documentation, Startups, Enterprise, etc.
    read_time = db.Column(db.String(50), nullable=False, default='5 min read')
    image = db.Column(db.String(500), nullable=True)  # Path to hero/thumbnail image
    meta_description = db.Column(db.String(300), nullable=True)  # SEO meta description
    meta_keywords = db.Column(db.String(500), nullable=True)  # SEO keywords (comma-separated)
    published = db.Column(db.Boolean, default=True)  # Whether post is visible
    featured = db.Column(db.Boolean, default=False)  # Featured posts appear first
    publish_date = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))  # When to show as published
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    content = db.Column(db.Text, nullable=True)  # Full HTML content of the blog post

    def to_dict(self, include_content=False):
        data = {
            'id': self.id,
            'slug': self.slug,
            'title': self.title,
            'excerpt': self.excerpt,
            'author': self.author,
            'category': self.category,
            'readTime': self.read_time,
            'image': self.image,
            'metaDescription': self.meta_description,
            'metaKeywords': self.meta_keywords,
            'published': self.published,
            'featured': self.featured,
            'publishDate': self.publish_date.strftime('%B %Y') if self.publish_date else None,
            'publishDateISO': self.publish_date.isoformat() if self.publish_date else None,
            'createdAt': self.created_at.isoformat() if self.created_at else None,
            'updatedAt': self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_content:
            data['content'] = self.content
        return data
# EE:END - Blog/Content Models


# EE:START - AI/LLM Integration Models
# ============================================================================
# AI/LLM INTEGRATION MODELS (Enterprise Edition)
# ============================================================================

class AIApiKey(db.Model):
    """
    API keys for external AI tools to access decision records.

    Key security features:
    - Key is hashed (SHA256), only prefix stored for identification
    - Keys shown once on creation, never retrievable
    - Scoped to specific permissions (read, search, create)
    - Automatic expiration support
    - Immediate revocation capability
    """
    __tablename__ = 'ai_api_keys'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)

    # Key identification (the actual key is never stored, only its hash)
    key_hash = db.Column(db.String(64), nullable=False, unique=True)  # SHA256 hash
    key_prefix = db.Column(db.String(8), nullable=False)  # First 8 chars for display (e.g., "dr_abc12")

    # Metadata
    name = db.Column(db.String(100), nullable=False)  # User-provided name for the key
    description = db.Column(db.String(500), nullable=True)  # Optional description

    # Permissions (JSON array of scopes)
    # Valid scopes: read, search, create, update
    scopes = db.Column(db.JSON, default=lambda: ['read', 'search'])

    # Timestamps
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    last_used_at = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)  # None = never expires
    revoked_at = db.Column(db.DateTime, nullable=True)  # Set when key is revoked

    # Relationships
    user = db.relationship('User', backref=db.backref('ai_api_keys', lazy='dynamic'))
    tenant = db.relationship('Tenant', backref=db.backref('ai_api_keys', lazy='dynamic'))

    # Indexes for faster lookups
    __table_args__ = (
        db.Index('idx_ai_api_key_hash', 'key_hash'),
        db.Index('idx_ai_api_key_user', 'user_id'),
        db.Index('idx_ai_api_key_tenant', 'tenant_id'),
    )

    @property
    def is_valid(self):
        """Check if key is currently valid (not expired, not revoked)."""
        if self.revoked_at:
            return False
        if self.expires_at and datetime.now(timezone.utc).replace(tzinfo=None) > self.expires_at:
            return False
        return True

    @property
    def display_key(self):
        """Display-safe key representation (prefix + masked)."""
        return f"{self.key_prefix}..."

    def has_scope(self, scope):
        """Check if key has a specific scope."""
        return scope in (self.scopes or [])

    def update_last_used(self):
        """Update the last_used_at timestamp."""
        self.last_used_at = datetime.now(timezone.utc)

    def revoke(self):
        """Revoke this API key."""
        self.revoked_at = datetime.now(timezone.utc)

    def to_dict(self, include_sensitive=False):
        """Serialize to dictionary."""
        data = {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'key_prefix': self.key_prefix,
            'display_key': self.display_key,
            'scopes': self.scopes,
            'is_valid': self.is_valid,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_used_at': self.last_used_at.isoformat() if self.last_used_at else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'revoked_at': self.revoked_at.isoformat() if self.revoked_at else None,
        }
        if include_sensitive:
            data['user_id'] = self.user_id
            data['tenant_id'] = self.tenant_id
        return data


class AIInteractionLog(db.Model):
    """
    Audit log for all AI interactions with the platform.

    Captures:
    - Who initiated the interaction (user, tenant)
    - What channel was used (Slack, MCP, API, Web)
    - What action was performed (search, read, create, etc.)
    - What data was accessed (decision IDs)
    - LLM usage metrics (provider, model, tokens)
    """
    __tablename__ = 'ai_interaction_logs'

    id = db.Column(db.Integer, primary_key=True)

    # Who
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)  # Null for anonymous/API-only
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=True)
    api_key_id = db.Column(db.Integer, db.ForeignKey('ai_api_keys.id'), nullable=True)  # If via API key

    # What channel
    channel = db.Column(db.Enum(AIChannel), nullable=False)

    # What action
    action = db.Column(db.Enum(AIAction), nullable=False)

    # Query/request details (anonymized if configured)
    query_text = db.Column(db.Text, nullable=True)  # The search query or request (may be anonymized)
    query_anonymized = db.Column(db.Boolean, default=False)  # Whether query was anonymized before logging

    # What was accessed
    decision_ids = db.Column(db.JSON, nullable=True)  # Array of decision IDs accessed
    decision_count = db.Column(db.Integer, default=0)  # Number of decisions in response

    # LLM usage (if applicable)
    llm_provider = db.Column(db.String(50), nullable=True)
    llm_model = db.Column(db.String(100), nullable=True)
    tokens_input = db.Column(db.Integer, nullable=True)
    tokens_output = db.Column(db.Integer, nullable=True)

    # Performance
    duration_ms = db.Column(db.Integer, nullable=True)  # Request duration in milliseconds

    # Result
    success = db.Column(db.Boolean, default=True)
    error_message = db.Column(db.String(500), nullable=True)  # If success=False

    # Timestamp
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    # Relationships
    user = db.relationship('User', backref=db.backref('ai_interactions', lazy='dynamic'))
    tenant = db.relationship('Tenant', backref=db.backref('ai_interactions', lazy='dynamic'))
    api_key = db.relationship('AIApiKey', backref=db.backref('interactions', lazy='dynamic'))

    # Indexes for analytics queries
    __table_args__ = (
        db.Index('idx_ai_log_tenant_created', 'tenant_id', 'created_at'),
        db.Index('idx_ai_log_user_created', 'user_id', 'created_at'),
        db.Index('idx_ai_log_channel', 'channel'),
        db.Index('idx_ai_log_action', 'action'),
    )

    def to_dict(self):
        """Serialize to dictionary."""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'tenant_id': self.tenant_id,
            'channel': self.channel.value if self.channel else None,
            'action': self.action.value if self.action else None,
            'query_text': self.query_text,
            'query_anonymized': self.query_anonymized,
            'decision_ids': self.decision_ids,
            'decision_count': self.decision_count,
            'llm_provider': self.llm_provider,
            'llm_model': self.llm_model,
            'tokens_input': self.tokens_input,
            'tokens_output': self.tokens_output,
            'duration_ms': self.duration_ms,
            'success': self.success,
            'error_message': self.error_message,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }
# EE:END - AI/LLM Integration Models


# EE:START - OAuth authorization for the MCP server
# The tables are created in every edition so that one schema serves both; only
# the Enterprise Edition writes to them (ee/backend/oauth_server).

def _oauth_utcnow():
    """Naive UTC, the form every timestamp in these tables is stored in."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class OAuthClient(db.Model):
    """
    An application that asks for access on a user's behalf (an MCP client).

    A client identifies itself with the HTTPS address of a metadata document
    it publishes (a Client ID Metadata Document). A row is the validated copy
    of that document, kept until `metadata_expires_at`. Clients are public:
    there is no client secret.
    """
    __tablename__ = 'oauth_clients'

    KIND_METADATA_DOCUMENT = 'cimd'

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.String(512), nullable=False, unique=True)
    kind = db.Column(db.String(20), nullable=False, default=KIND_METADATA_DOCUMENT)
    client_name = db.Column(db.String(200), nullable=False)
    client_uri = db.Column(db.String(512), nullable=True)
    redirect_uris = db.Column(db.JSON, nullable=False, default=list)

    metadata_fetched_at = db.Column(db.DateTime, nullable=True)
    metadata_expires_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=_oauth_utcnow)
    last_used_at = db.Column(db.DateTime, nullable=True)

    # Set by a super admin to refuse an application everywhere
    disabled_at = db.Column(db.DateTime, nullable=True)
    disabled_reason = db.Column(db.String(255), nullable=True)


class OAuthGrant(db.Model):
    """
    One connection: a user allowed an application to act for them in one
    organisation, on one resource, with some scopes. Tokens belong to a grant;
    revoking the grant ends all of them.
    """
    __tablename__ = 'oauth_grants'

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(36), nullable=False, unique=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)
    oauth_client_id = db.Column(db.Integer, db.ForeignKey('oauth_clients.id'), nullable=False)

    # The protected resource the tokens are valid for (their audience)
    resource = db.Column(db.String(512), nullable=False)
    scopes = db.Column(db.JSON, nullable=False, default=list)

    created_at = db.Column(db.DateTime, nullable=False, default=_oauth_utcnow)
    last_used_at = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)  # after this the user must consent again
    revoked_at = db.Column(db.DateTime, nullable=True)
    revoked_by_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    revoke_reason = db.Column(db.String(40), nullable=True)

    user = db.relationship('User', foreign_keys=[user_id])
    tenant = db.relationship('Tenant', foreign_keys=[tenant_id])
    client = db.relationship('OAuthClient', foreign_keys=[oauth_client_id])

    __table_args__ = (
        db.Index('idx_oauth_grant_user', 'user_id'),
        db.Index('idx_oauth_grant_tenant', 'tenant_id'),
        db.Index('idx_oauth_grant_client', 'oauth_client_id'),
    )


class OAuthAuthorizationRequest(db.Model):
    """
    A request by an application for a user's consent, from the moment it
    arrives until its authorization code is exchanged. Lives for minutes.

    The row holds what the application asked for, then what the user decided,
    then the hash of the single-use authorization code.
    """
    __tablename__ = 'oauth_authorization_requests'

    DECISION_APPROVED = 'approved'
    DECISION_DENIED = 'denied'

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(64), nullable=False, unique=True)  # names the request in the consent page URL

    # What was asked. The client is known by the identifier it sent until its
    # metadata has been fetched and validated, which sets oauth_client_id.
    client_identifier = db.Column(db.String(512), nullable=False)
    oauth_client_id = db.Column(db.Integer, db.ForeignKey('oauth_clients.id'), nullable=True)
    redirect_uri = db.Column(db.String(2048), nullable=False)
    requested_scopes = db.Column(db.JSON, nullable=False, default=list)
    state = db.Column(db.Text, nullable=True)
    code_challenge = db.Column(db.String(128), nullable=False)
    resource = db.Column(db.String(512), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=_oauth_utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)

    # What the user decided
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=True)
    granted_scopes = db.Column(db.JSON, nullable=True)
    decision = db.Column(db.String(10), nullable=True)
    decided_at = db.Column(db.DateTime, nullable=True)

    # The authorization code: only its hash, used once
    code_hash = db.Column(db.String(64), nullable=True, unique=True)
    code_expires_at = db.Column(db.DateTime, nullable=True)
    code_used_at = db.Column(db.DateTime, nullable=True)
    grant_id = db.Column(db.Integer, db.ForeignKey('oauth_grants.id'), nullable=True)

    client = db.relationship('OAuthClient', foreign_keys=[oauth_client_id])
    grant = db.relationship('OAuthGrant', foreign_keys=[grant_id])

    __table_args__ = (
        db.Index('idx_oauth_request_user', 'user_id'),
        db.Index('idx_oauth_request_tenant', 'tenant_id'),
        db.Index('idx_oauth_request_expires', 'expires_at'),
    )


class OAuthToken(db.Model):
    """
    An access token or a refresh token of a grant. Only the SHA-256 hash of
    the token is stored. A refresh token is used once: using it sets
    `rotated_at`, and the tokens issued in exchange name it as their parent.
    """
    __tablename__ = 'oauth_tokens'

    KIND_ACCESS = 'access'
    KIND_REFRESH = 'refresh'

    id = db.Column(db.Integer, primary_key=True)
    grant_id = db.Column(db.Integer, db.ForeignKey('oauth_grants.id'), nullable=False)
    kind = db.Column(db.String(10), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    parent_id = db.Column(db.Integer, db.ForeignKey('oauth_tokens.id'), nullable=True)

    created_at = db.Column(db.DateTime, nullable=False, default=_oauth_utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    rotated_at = db.Column(db.DateTime, nullable=True)
    last_used_at = db.Column(db.DateTime, nullable=True)
    # Set when the token was taken back because the refresh token it was
    # issued for was presented a second time. The row stays, so that anyone
    # who then presents this token is recognised and ends the grant.
    withdrawn_at = db.Column(db.DateTime, nullable=True)
    # Set on a used refresh token when its one permitted repeat was answered
    # (a client whose first answer was lost). A further repeat ends the grant.
    repeat_answered_at = db.Column(db.DateTime, nullable=True)

    grant = db.relationship('OAuthGrant', foreign_keys=[grant_id],
                            backref=db.backref('tokens', lazy='dynamic'))

    __table_args__ = (
        db.Index('idx_oauth_token_grant', 'grant_id'),
        db.Index('idx_oauth_token_parent', 'parent_id'),
        db.Index('idx_oauth_token_expires', 'expires_at'),
    )
# EE:END - OAuth authorization for the MCP server
