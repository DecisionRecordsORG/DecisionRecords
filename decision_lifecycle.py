"""
The life of a decision record: the one module that creates a decision, changes
its status, edits its text and records its deletion and restoration.

Every channel calls it: the web routes and the Teams tab in app.py, Slack, the
Teams bot, the MCP server, the AI REST API, and `sync_decision_relationships`
in models.py for the supersedes link. tests/test_decision_lifecycle_static.py
fails if any other file constructs a decision or assigns its status.

Rules for callers
-----------------
* Functions here add rows and flush. They never commit and never roll back:
  the caller owns the transaction and commits when its whole request is done.
* Notifications are not sent from here. A caller sends them after its commit,
  using what the returned `Outcome` says changed.
* Each event writes exactly one history entry on the decision it happened to,
  with the event fields (`event_type`, `previous_status`, `new_status`,
  `changed_fields`, `channel`, `client_ref_kind`/`client_ref_id`,
  `related_decision_id`). The snapshot columns keep their old meaning: the
  state before the event (for `created`, the state as created).
* Input is sanitised by the caller, as before; this module stores what it is
  given.

The stricter rules
------------------
Status transitions, required notes, who may change a status (authority),
locked text for agreed decisions, the duplicate guard and idempotency keys
are all here, switched by a `Policy`. `CURRENT_POLICY` and
`AI_CLIENT_POLICY` reproduce the rules each channel had before this module
existed, so every channel behaves as it did. `STRICT_POLICY` and
`STRICT_AI_CLIENT_POLICY` are the rules of the decision integrity design,
not yet used by any channel.

History readers
---------------
`describe_history` gives the event fields for each entry of a decision. Rows
written before 2.10.0 have no event fields: their values are derived when
read, by comparing each row with the next one (the newest with the current
record). Derived values are never written back.
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional

import sqlalchemy as sa

from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionRelationship, GlobalRole, MaturityState,
    Tenant, TenantMembership, TenantSettings,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

CHANNEL_WEB = 'web'
CHANNEL_SLACK = 'slack'
CHANNEL_TEAMS = 'teams'
CHANNEL_MCP = 'mcp'
CHANNEL_API = 'api'
CHANNEL_SYSTEM = 'system'
CHANNELS = (CHANNEL_WEB, CHANNEL_SLACK, CHANNEL_TEAMS, CHANNEL_MCP, CHANNEL_API, CHANNEL_SYSTEM)
AI_CHANNELS = (CHANNEL_MCP, CHANNEL_API)

EVENT_CREATED = 'created'
EVENT_EDITED = 'edited'
EVENT_STATUS_CHANGED = 'status_changed'
EVENT_SUPERSEDED = 'superseded'
EVENT_SUPERSEDE_UNDONE = 'supersede_undone'
EVENT_RELATIONSHIP_CHANGED = 'relationship_changed'
EVENT_DELETED = 'deleted'
EVENT_RESTORED = 'restored'
EVENT_TYPES = (
    EVENT_CREATED, EVENT_EDITED, EVENT_STATUS_CHANGED, EVENT_SUPERSEDED, EVENT_SUPERSEDE_UNDONE,
    EVENT_RELATIONSHIP_CHANGED, EVENT_DELETED, EVENT_RESTORED,
)

# The fields `changed_fields` may name, in the order they are listed
TEXT_FIELDS = ('title', 'context', 'decision', 'consequences')
EDITABLE_FIELDS = TEXT_FIELDS + ('decision_type',)
CHANGED_FIELD_NAMES = EDITABLE_FIELDS + ('owner', 'spaces', 'relationships')

CLIENT_API_KEY = 'api_key'
CLIENT_OAUTH_GRANT = 'oauth_grant'
CLIENT_KINDS = (CLIENT_API_KEY, CLIENT_OAUTH_GRANT)
UNNAMED_CLIENT = 'an AI client'

NOTE_MAX_LENGTH = 500
IDEMPOTENCY_KEY_MAX_LENGTH = 200
IDEMPOTENCY_WINDOW = timedelta(hours=24)
DUPLICATE_WINDOW_SECONDS = 60
DELETION_RETENTION_DAYS = 30

STATUSES = tuple(ArchitectureDecision.VALID_STATUSES)
SETTABLE_STATUSES = tuple(s for s in STATUSES if s != 'superseded')

# Status rules of the design (used only when a policy enforces transitions).
# 'superseded' is reached only by adding a supersedes link and left only by
# removing the last one.
TRANSITIONS = {
    'proposed': ('accepted', 'archived'),
    'accepted': ('archived', 'proposed'),
    'archived': ('proposed', 'accepted'),
    'superseded': (),
}
# A record that is superseded with no active supersedes link (the web app
# allowed setting it directly) may move like an archived one.
LEGACY_SUPERSEDED_TRANSITIONS = ('proposed', 'accepted', 'archived')

AUTHORITY_MEMBERS = 'members'
AUTHORITY_OWNER_AND_STEWARDS = 'owner_and_stewards'
AUTHORITY_STEWARDS = 'stewards'
AUTHORITY_VALUES = (AUTHORITY_MEMBERS, AUTHORITY_OWNER_AND_STEWARDS, AUTHORITY_STEWARDS)

TEXT_EDITABLE = 'editable'
TEXT_LOCKED = 'locked'
TEXT_POLICY_VALUES = (TEXT_EDITABLE, TEXT_LOCKED)
AGREED_STATUSES = ('accepted', 'superseded', 'archived')

# How older code worded the change reason of relationship changes; used to
# recognise them in rows written before 2.10.0.
SUPERSEDED_REASON_PREFIX = 'Superseded by '
SUPERSEDE_UNDONE_REASON_PREFIX = 'Restored after removing superseding relationship from '
RELATIONSHIP_REASON_PREFIX = 'Updated relationship '


@dataclass(frozen=True)
class ClientRef:
    """Which credential of an AI client acted: an API key or an OAuth grant, by id."""
    kind: str
    id: int

    def __post_init__(self):
        if self.kind not in CLIENT_KINDS:
            raise ValueError(f'Unknown client kind: {self.kind}')


@dataclass(frozen=True)
class Policy:
    """Which of the stricter rules apply to a call. Every switch off is today's behaviour.

    settable_statuses     statuses that change_status (and an edit) may set
    creatable_statuses    statuses a decision may be created with (None: any valid status)
    enforce_transitions   only the moves in TRANSITIONS; nothing moves a superseded decision
                          that has an active supersedes link
    require_note          a note for every status change and supersede undo
    use_tenant_settings   apply the organisation's settings: who may change a status
                          (status_change_authority), whether people must give a note
                          (status_change_note_required) and whether agreed text is locked
                          (accepted_text_policy)
    duplicate_guard_seconds  refuse a create whose title matches one created this many
                          seconds ago in the organisation (0: off), unless allow_duplicate
    idempotency           honour idempotency_key on create
    """
    settable_statuses: tuple = STATUSES
    creatable_statuses: Optional[tuple] = None
    enforce_transitions: bool = False
    require_note: bool = False
    use_tenant_settings: bool = False
    duplicate_guard_seconds: int = 0
    idempotency: bool = False


# Today's rules: web, Slack and Teams accept any of the four statuses.
CURRENT_POLICY = Policy()
# Today's rules for the MCP and the AI REST API: 'superseded' only through a link.
AI_CLIENT_POLICY = Policy(settable_statuses=SETTABLE_STATUSES)
# The rules of the decision integrity design (not used by any channel yet)
STRICT_POLICY = Policy(
    settable_statuses=SETTABLE_STATUSES,
    creatable_statuses=('proposed', 'accepted'),
    enforce_transitions=True,
    use_tenant_settings=True,
    duplicate_guard_seconds=DUPLICATE_WINDOW_SECONDS,
)
STRICT_AI_CLIENT_POLICY = Policy(
    settable_statuses=SETTABLE_STATUSES,
    creatable_statuses=('proposed', 'accepted'),
    enforce_transitions=True,
    require_note=True,
    use_tenant_settings=True,
    duplicate_guard_seconds=DUPLICATE_WINDOW_SECONDS,
    idempotency=True,
)


def policy_for_channel(channel: str) -> Policy:
    """The policy each channel uses now: the rules it had before this module."""
    return AI_CLIENT_POLICY if channel in AI_CHANNELS else CURRENT_POLICY


class LifecycleError(Exception):
    """A refused change. Nothing has been written. `code` says why; `message` says what to do."""

    INVALID_STATUS = 'invalid_status'
    SUPERSEDED_NOT_SETTABLE = 'superseded_not_settable'
    NOT_PERMITTED = 'not_permitted'
    TRANSITION_NOT_ALLOWED = 'transition_not_allowed'
    IS_SUPERSEDED = 'is_superseded'
    NOTE_REQUIRED = 'note_required'
    NOTE_TOO_LONG = 'note_too_long'
    DUPLICATE = 'duplicate'
    TEXT_LOCKED = 'text_locked'

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


@dataclass
class Outcome:
    """What a call did. `changed` is False when nothing was written."""
    decision: ArchitectureDecision
    changed: bool
    event_type: Optional[str] = None
    previous_status: Optional[str] = None
    status_changed: bool = False
    created: bool = False
    changed_fields: List[str] = field(default_factory=list)
    history_entry: Optional[DecisionHistory] = None


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc)


def display_id(decision) -> str:
    return decision.get_display_id() or (
        f'ADR-{decision.decision_number}' if decision.decision_number else f'ADR-{decision.id}'
    )


def _check_channel(channel):
    if channel not in CHANNELS:
        raise ValueError(f'Unknown channel: {channel}')


def _ordered_fields(names: Iterable[str]) -> List[str]:
    names = set(names)
    unknown = names - set(CHANGED_FIELD_NAMES)
    if unknown:
        raise ValueError(f'Unknown changed fields: {sorted(unknown)}')
    return [name for name in CHANGED_FIELD_NAMES if name in names]


def tenant_settings_for(decision) -> dict:
    """The organisation's governance settings, with the defaults for NULL or a missing row."""
    settings = None
    if decision.tenant_id:
        settings = TenantSettings.query.filter_by(tenant_id=decision.tenant_id).first()
    authority = getattr(settings, 'status_change_authority', None)
    text_policy = getattr(settings, 'accepted_text_policy', None)
    return {
        'status_change_authority': authority if authority in AUTHORITY_VALUES else AUTHORITY_MEMBERS,
        'status_change_note_required': bool(getattr(settings, 'status_change_note_required', None)),
        'accepted_text_policy': text_policy if text_policy in TEXT_POLICY_VALUES else TEXT_EDITABLE,
    }


def active_supersedes_links(decision) -> List[DecisionRelationship]:
    """The active supersedes links that point at `decision`."""
    if not decision.id:
        return []
    query = DecisionRelationship.query.filter(
        DecisionRelationship.target_decision_id == decision.id,
        DecisionRelationship.relationship_type == 'supersedes',
        DecisionRelationship.deleted_at.is_(None),
    )
    if decision.tenant_id:
        query = query.filter(DecisionRelationship.tenant_id == decision.tenant_id)
    return query.order_by(DecisionRelationship.id).all()


# ---------------------------------------------------------------------------
# The rules (each is a no-op unless the policy switches it on)
# ---------------------------------------------------------------------------

def _check_settable(new_status, policy: Policy):
    if new_status == 'superseded' and 'superseded' not in policy.settable_statuses:
        raise LifecycleError(
            LifecycleError.SUPERSEDED_NOT_SETTABLE,
            "The status 'superseded' cannot be set directly. A decision becomes "
            "superseded when the decision that replaces it is linked to it. To "
            "retire a decision that has no replacement, set the status 'archived'."
        )
    if not isinstance(new_status, str) or new_status not in STATUSES:
        raise LifecycleError(
            LifecycleError.INVALID_STATUS,
            f"Invalid status. Must be one of: {', '.join(policy.settable_statuses)}"
        )
    if new_status not in policy.settable_statuses:
        raise LifecycleError(
            LifecycleError.INVALID_STATUS,
            f"Invalid status. Must be one of: {', '.join(policy.settable_statuses)}"
        )


def allowed_next_statuses(decision) -> tuple:
    """The statuses the design's rules allow from the decision's current status."""
    if decision.status == 'superseded':
        return () if active_supersedes_links(decision) else LEGACY_SUPERSEDED_TRANSITIONS
    return TRANSITIONS.get(decision.status, ())


def _check_transition(decision, new_status, policy: Policy):
    if not policy.enforce_transitions:
        return
    if decision.status == 'superseded':
        links = active_supersedes_links(decision)
        if links:
            newer = links[0].source_decision
            raise LifecycleError(
                LifecycleError.IS_SUPERSEDED,
                f"{display_id(decision)} is superseded by {display_id(newer)}. "
                "Remove that link to change its status.",
                superseded_by=newer.id,
            )
    allowed = allowed_next_statuses(decision)
    if new_status not in allowed:
        raise LifecycleError(
            LifecycleError.TRANSITION_NOT_ALLOWED,
            f"{display_id(decision)} is {decision.status}; it cannot move to {new_status}. "
            f"Allowed from here: {', '.join(allowed) if allowed else 'none'}.",
            current=decision.status, requested=new_status, allowed=list(allowed),
        )


def _check_note(decision, note, policy: Policy, channel):
    if note is not None and len(note) > NOTE_MAX_LENGTH:
        raise LifecycleError(
            LifecycleError.NOTE_TOO_LONG, f'The note must be {NOTE_MAX_LENGTH} characters or fewer.')
    required = policy.require_note
    if not required and policy.use_tenant_settings and channel not in AI_CHANNELS:
        required = tenant_settings_for(decision)['status_change_note_required']
    if required and not (note or '').strip():
        raise LifecycleError(
            LifecycleError.NOTE_REQUIRED,
            'A note is required: say in a sentence why the status changes.')


def _is_steward(actor, tenant_id) -> bool:
    """Admin or steward of the organisation (a provisional admin while it is in its bootstrap
    state): the same rule as deleting a decision."""
    if actor is None or not tenant_id:
        return False
    membership = TenantMembership.query.filter_by(user_id=actor.id, tenant_id=tenant_id).first()
    if not membership:
        return False
    allowed = [GlobalRole.ADMIN, GlobalRole.STEWARD]
    tenant = db.session.get(Tenant, tenant_id)
    if tenant is not None and tenant.maturity_state == MaturityState.BOOTSTRAP:
        allowed.append(GlobalRole.PROVISIONAL_ADMIN)
    return membership.global_role in allowed


def may_change_status(decision, actor) -> bool:
    """Whether `actor` may change the decision's status under the organisation's setting."""
    authority = tenant_settings_for(decision)['status_change_authority']
    if authority == AUTHORITY_MEMBERS:
        return True
    if authority == AUTHORITY_OWNER_AND_STEWARDS and actor is not None and decision.owner_id == actor.id:
        return True
    return _is_steward(actor, decision.tenant_id)


def _check_authority(decision, actor, policy: Policy):
    if not policy.use_tenant_settings:
        return
    if not may_change_status(decision, actor):
        raise LifecycleError(
            LifecycleError.NOT_PERMITTED,
            f"You cannot change the status of {display_id(decision)}: in this organisation only "
            "the decision's owner, admins and stewards may (or admins and stewards only). "
            "Ask one of them.",
        )


def _check_text_lock(decision, text_fields_changing, policy: Policy):
    if not policy.use_tenant_settings or not text_fields_changing:
        return
    if decision.status not in AGREED_STATUSES:
        return
    if tenant_settings_for(decision)['accepted_text_policy'] != TEXT_LOCKED:
        return
    raise LifecycleError(
        LifecycleError.TEXT_LOCKED,
        f"{display_id(decision)} is {decision.status} and locked. Reopen it to change it, "
        "or record a new decision that supersedes it.",
    )


# ---------------------------------------------------------------------------
# Writing the trail
# ---------------------------------------------------------------------------

def _record(decision, event_type, *, actor, channel, client_ref=None, note=None,
            previous_status=None, new_status=None, changed_fields=None, related_decision_id=None):
    """Add one history entry: a snapshot of the decision as it is now, with the event fields."""
    _check_channel(channel)
    if event_type not in EVENT_TYPES:
        raise ValueError(f'Unknown event type: {event_type}')
    entry = DecisionHistory(
        decision_id=decision.id,
        title=decision.title,
        context=decision.context,
        decision_text=decision.decision,
        status=decision.status,
        consequences=decision.consequences,
        decision_type=decision.decision_type,
        change_reason=note,
        changed_by_id=actor.id if actor is not None else None,
        event_type=event_type,
        previous_status=previous_status,
        new_status=new_status,
        changed_fields=json.dumps(_ordered_fields(changed_fields)) if changed_fields is not None else None,
        channel=channel,
        client_ref_kind=client_ref.kind if client_ref else None,
        client_ref_id=client_ref.id if client_ref else None,
        related_decision_id=related_decision_id,
    )
    db.session.add(entry)
    return entry


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------

def next_decision_number(tenant_id, domain) -> int:
    """The next number in the organisation: one more than the highest in its tenant or domain."""
    conditions = []
    if tenant_id:
        conditions.append(ArchitectureDecision.tenant_id == tenant_id)
    if domain:
        conditions.append(ArchitectureDecision.domain == domain)
    if not conditions:
        return 1
    highest = db.session.query(sa.func.max(ArchitectureDecision.decision_number)).filter(
        sa.or_(*conditions)).scalar()
    return (highest or 0) + 1


def _lock_tenant(tenant_id):
    """Serialise creates in one organisation (PostgreSQL; SQLite locks the whole database on write)."""
    if tenant_id:
        db.session.query(Tenant.id).filter(Tenant.id == tenant_id).with_for_update().first()


def _find_by_idempotency_key(tenant_id, key, now):
    return ArchitectureDecision.query.filter(
        ArchitectureDecision.tenant_id == tenant_id,
        ArchitectureDecision.idempotency_key == key,
        ArchitectureDecision.idempotency_key_at >= (now - IDEMPOTENCY_WINDOW).replace(tzinfo=None),
    ).first()


def _find_recent_duplicate(tenant_id, domain, title, seconds, now):
    cutoff = (now - timedelta(seconds=seconds)).replace(tzinfo=None)
    query = ArchitectureDecision.query.filter(
        sa.func.lower(sa.func.trim(ArchitectureDecision.title)) == title.strip().lower(),
        ArchitectureDecision.created_at >= cutoff,
        ArchitectureDecision.deleted_at.is_(None),
    )
    if tenant_id:
        query = query.filter(ArchitectureDecision.tenant_id == tenant_id)
    else:
        query = query.filter(ArchitectureDecision.domain == domain)
    return query.order_by(ArchitectureDecision.id.desc()).first()


def create_decision(*, domain, title, actor, channel, tenant_id=None, context='', decision='',
                    consequences='', status='proposed', decision_type=None, owner_id=None,
                    owner_email=None, client_ref=None, note=None, created_at=None,
                    record_updated_by=True, idempotency_key=None, allow_duplicate=False,
                    policy: Policy = CURRENT_POLICY) -> Outcome:
    """Create a decision with the organisation's next number and a `created` history entry.

    `record_updated_by=False` leaves updated_by_id empty, as the Teams bot does.
    With `policy.idempotency`, a repeat of `idempotency_key` in the organisation within 24
    hours returns the existing decision with `created=False` and writes nothing.
    """
    _check_channel(channel)
    if policy.creatable_statuses is not None and status not in policy.creatable_statuses:
        raise LifecycleError(
            LifecycleError.INVALID_STATUS,
            f"Invalid status. Must be one of: {', '.join(policy.creatable_statuses)}")
    if not isinstance(status, str) or status not in STATUSES:
        raise LifecycleError(
            LifecycleError.INVALID_STATUS, f"Invalid status. Must be one of: {', '.join(STATUSES)}")

    now = _now()
    use_key = bool(policy.idempotency and idempotency_key)
    if use_key and len(idempotency_key) > IDEMPOTENCY_KEY_MAX_LENGTH:
        raise ValueError(f'idempotency_key must be {IDEMPOTENCY_KEY_MAX_LENGTH} characters or fewer')
    guard = policy.duplicate_guard_seconds and not allow_duplicate
    if use_key or guard:
        _lock_tenant(tenant_id)
    if use_key:
        existing = _find_by_idempotency_key(tenant_id, idempotency_key, now)
        if existing is not None:
            return Outcome(decision=existing, changed=False, created=False)
    if guard:
        duplicate = _find_recent_duplicate(tenant_id, domain, title, policy.duplicate_guard_seconds, now)
        if duplicate is not None:
            raise LifecycleError(
                LifecycleError.DUPLICATE,
                f'{display_id(duplicate)} with this title was created a moment ago. '
                'Open it, or create this one anyway.',
                existing_id=duplicate.id, existing_display_id=display_id(duplicate),
            )

    if policy.use_tenant_settings and status != 'proposed':
        probe = ArchitectureDecision(tenant_id=tenant_id, domain=domain, owner_id=owner_id)
        if not may_change_status(probe, actor):
            raise LifecycleError(
                LifecycleError.NOT_PERMITTED,
                f"You cannot create a decision as {status} in this organisation. "
                "Create it as proposed and ask the decision's owner, an admin or a steward to accept it.",
            )

    actor_id = actor.id if actor is not None else None
    record = ArchitectureDecision(
        title=title,
        context=context,
        decision=decision,
        consequences=consequences,
        status=status,
        decision_type=decision_type,
        decision_number=next_decision_number(tenant_id, domain),
        domain=domain,
        tenant_id=tenant_id,
        created_by_id=actor_id,
        updated_by_id=actor_id if record_updated_by else None,
        owner_id=owner_id,
        owner_email=owner_email,
    )
    if created_at is not None:
        record.created_at = created_at
    if use_key:
        record.idempotency_key = idempotency_key
        record.idempotency_key_at = now
    db.session.add(record)
    db.session.flush()

    entry = _record(record, EVENT_CREATED, actor=actor, channel=channel, client_ref=client_ref,
                    note=note, new_status=status)
    db.session.flush()
    return Outcome(decision=record, changed=True, event_type=EVENT_CREATED, created=True,
                   history_entry=entry)


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def change_status(decision, new_status, *, actor, channel, client_ref=None, note=None,
                  policy: Optional[Policy] = None) -> Outcome:
    """Move the decision to `new_status`, with a `status_changed` entry.

    The same status changes nothing and writes nothing. The caller must have
    looked the decision up in the actor's organisation, deleted ones excluded.
    """
    policy = policy or policy_for_channel(channel)
    _check_settable(new_status, policy)
    previous = decision.status
    if new_status == previous:
        return Outcome(decision=decision, changed=False, previous_status=previous)
    _check_transition(decision, new_status, policy)
    _check_note(decision, note, policy, channel)
    _check_authority(decision, actor, policy)

    entry = _record(decision, EVENT_STATUS_CHANGED, actor=actor, channel=channel, client_ref=client_ref,
                    note=note, previous_status=previous, new_status=new_status, changed_fields=[])
    decision.status = new_status
    if actor is not None:
        decision.updated_by_id = actor.id
    db.session.flush()
    return Outcome(decision=decision, changed=True, event_type=EVENT_STATUS_CHANGED,
                   previous_status=previous, status_changed=True, history_entry=entry)


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

def edit_decision(decision, changes: Dict[str, object], *, actor, channel, client_ref=None, note=None,
                  also_changed: Iterable[str] = (), related_decision_id=None,
                  policy: Optional[Policy] = None) -> Outcome:
    """Apply an edit and write one history entry for it.

    `changes` maps fields of EDITABLE_FIELDS, and optionally 'status', to their new
    values; a value equal to the stored one is no change. `also_changed` names
    changes the caller applies itself ('owner', 'spaces', 'relationships'), so the
    entry lists them. The entry is `status_changed` when the status moves (its
    `changed_fields` then lists any other fields too), `relationship_changed` when
    only relationships change, and `edited` otherwise. Nothing changed: nothing written.
    """
    policy = policy or policy_for_channel(channel)
    unknown = set(changes) - set(EDITABLE_FIELDS) - {'status'}
    if unknown:
        raise ValueError(f'Not editable: {sorted(unknown)}')

    changed = [name for name in EDITABLE_FIELDS if name in changes and changes[name] != getattr(decision, name)]
    previous = decision.status
    status_moves = 'status' in changes and changes['status'] != previous
    changed_fields = _ordered_fields(set(changed) | set(also_changed))
    if not changed_fields and not status_moves:
        return Outcome(decision=decision, changed=False, previous_status=previous)

    _check_text_lock(decision, [name for name in changed if name in TEXT_FIELDS], policy)
    if status_moves:
        _check_settable(changes['status'], policy)
        _check_transition(decision, changes['status'], policy)
        _check_note(decision, note, policy, channel)
        _check_authority(decision, actor, policy)

    if status_moves:
        event_type = EVENT_STATUS_CHANGED
    elif changed_fields == ['relationships']:
        event_type = EVENT_RELATIONSHIP_CHANGED
    else:
        event_type = EVENT_EDITED

    entry = _record(
        decision, event_type, actor=actor, channel=channel, client_ref=client_ref, note=note,
        previous_status=previous if status_moves else None,
        new_status=changes['status'] if status_moves else None,
        changed_fields=changed_fields,
        related_decision_id=related_decision_id,
    )
    for name in changed:
        setattr(decision, name, changes[name])
    if status_moves:
        decision.status = changes['status']
    if actor is not None:
        decision.updated_by_id = actor.id
    db.session.flush()
    return Outcome(decision=decision, changed=True, event_type=event_type, previous_status=previous,
                   status_changed=status_moves, changed_fields=changed_fields, history_entry=entry)


# ---------------------------------------------------------------------------
# Relationships and supersede
# ---------------------------------------------------------------------------

def record_relationship_change(decision, *, actor, channel, client_ref=None, note=None,
                               related_decision_id=None) -> Outcome:
    """A `relationship_changed` entry on the decision a link starts from.

    The caller changes the links (sync_decision_relationships) after this, so the
    snapshot is the state before.
    """
    entry = _record(decision, EVENT_RELATIONSHIP_CHANGED, actor=actor, channel=channel,
                    client_ref=client_ref, note=note, changed_fields=['relationships'],
                    related_decision_id=related_decision_id)
    return Outcome(decision=decision, changed=True, event_type=EVENT_RELATIONSHIP_CHANGED,
                   changed_fields=['relationships'], history_entry=entry)


def mark_superseded(decision, *, superseding_decision, reason, actor, channel, client_ref=None) -> Outcome:
    """Move `decision` to superseded because `superseding_decision` now supersedes it.

    Called by sync_decision_relationships when it adds a supersedes link.
    """
    previous = decision.status
    entry = _record(decision, EVENT_SUPERSEDED, actor=actor, channel=channel or CHANNEL_SYSTEM,
                    client_ref=client_ref, note=reason, previous_status=previous, new_status='superseded',
                    related_decision_id=superseding_decision.id)
    decision.status = 'superseded'
    if actor is not None:
        decision.updated_by_id = actor.id
    return Outcome(decision=decision, changed=True, event_type=EVENT_SUPERSEDED, previous_status=previous,
                   status_changed=True, history_entry=entry)


def undo_supersede(decision, *, restored_status, superseding_decision, superseding_decision_id,
                   actor, channel, client_ref=None, note=None) -> Outcome:
    """Restore `decision`'s earlier status because its last supersedes link was removed.

    Called by sync_decision_relationships. Without a note, the reason older code
    wrote is used, so the entry reads the same as before.
    """
    if note is None:
        source_label = (superseding_decision.get_display_id() if superseding_decision is not None else None) \
            or f'ADR-{superseding_decision_id}'
        note = f'{SUPERSEDE_UNDONE_REASON_PREFIX}{source_label}'
    previous = decision.status
    entry = _record(decision, EVENT_SUPERSEDE_UNDONE, actor=actor, channel=channel or CHANNEL_SYSTEM,
                    client_ref=client_ref, note=note, previous_status=previous, new_status=restored_status,
                    related_decision_id=superseding_decision_id)
    decision.status = restored_status
    if actor is not None:
        decision.updated_by_id = actor.id
    return Outcome(decision=decision, changed=True, event_type=EVENT_SUPERSEDE_UNDONE, previous_status=previous,
                   status_changed=True, history_entry=entry)


# ---------------------------------------------------------------------------
# Deleting and restoring
# ---------------------------------------------------------------------------

def delete_decision(decision, *, actor, channel, now=None, retention_days=DELETION_RETENTION_DAYS) -> Outcome:
    """Soft-delete: hidden now, removed permanently by the retention run after `retention_days`."""
    now = now or _now()
    entry = _record(decision, EVENT_DELETED, actor=actor, channel=channel, previous_status=decision.status)
    decision.deleted_at = now
    decision.deleted_by_id = actor.id if actor is not None else None
    decision.deletion_expires_at = now + timedelta(days=retention_days)
    return Outcome(decision=decision, changed=True, event_type=EVENT_DELETED, previous_status=decision.status,
                   history_entry=entry)


def restore_decision(decision, *, actor=None, channel=CHANNEL_SYSTEM) -> Outcome:
    """Undo a soft delete (today only the super admin's restore of an organisation does this)."""
    entry = _record(decision, EVENT_RESTORED, actor=actor, channel=channel)
    decision.deleted_at = None
    decision.deleted_by_id = None
    decision.deletion_expires_at = None
    return Outcome(decision=decision, changed=True, event_type=EVENT_RESTORED, history_entry=entry)


# ---------------------------------------------------------------------------
# Reading the trail
# ---------------------------------------------------------------------------

# Name resolvers for AI clients, by kind. The Enterprise Edition registers the
# one for OAuth grants (only known applications are named).
_client_namers: Dict[str, Callable[[int], Optional[str]]] = {}


def register_client_namer(kind: str, namer: Callable[[int], Optional[str]]) -> None:
    if kind not in CLIENT_KINDS:
        raise ValueError(f'Unknown client kind: {kind}')
    _client_namers[kind] = namer


def _api_key_name(key_id):
    from models import AIApiKey
    key = db.session.get(AIApiKey, key_id)
    return key.name if key is not None and key.name else None


register_client_namer(CLIENT_API_KEY, _api_key_name)


def client_name(kind, ref_id) -> Optional[str]:
    """The name shown for an AI client: the API key's name or a known app's, else 'an AI client'."""
    if not kind:
        return None
    namer = _client_namers.get(kind)
    name = None
    if namer is not None and ref_id is not None:
        try:
            name = namer(ref_id)
        except Exception:  # pragma: no cover - a reader must not fail on a name
            logger.warning('Could not resolve the name of %s %s', kind, ref_id)
    return name or UNNAMED_CLIENT


def _related(decision_id):
    if decision_id is None:
        return None
    other = db.session.get(ArchitectureDecision, decision_id)
    if other is None:
        return {'id': decision_id, 'display_id': None}
    return {'id': other.id, 'display_id': other.get_display_id()}


def _changed_fields_list(raw):
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, list) else None


def stored_event_fields(entry: DecisionHistory) -> dict:
    """The event fields as the row stores them (None for a row written before 2.10.0)."""
    client = None
    if entry.client_ref_kind:
        client = {'kind': entry.client_ref_kind, 'id': entry.client_ref_id,
                  'name': client_name(entry.client_ref_kind, entry.client_ref_id)}
    return {
        'event_type': entry.event_type,
        'previous_status': entry.previous_status,
        'new_status': entry.new_status,
        'changed_fields': _changed_fields_list(entry.changed_fields),
        'channel': entry.channel,
        'client': client,
        'related_decision': _related(entry.related_decision_id),
        'derived': False,
        'details_recorded': True,
    }


_SNAPSHOT_FIELDS = (
    ('title', 'title', 'title'),
    ('context', 'context', 'context'),
    ('decision', 'decision_text', 'decision'),
    ('consequences', 'consequences', 'consequences'),
    ('decision_type', 'decision_type', 'decision_type'),
)


def _state_of(item, is_history):
    """Field values of a history snapshot or of the current record, keyed by changed-field name."""
    values = {}
    for name, history_attr, decision_attr in _SNAPSHOT_FIELDS:
        values[name] = getattr(item, history_attr if is_history else decision_attr)
    values['status'] = item.status
    return values


def derive_event_fields(entry: DecisionHistory, after, after_is_history: bool) -> dict:
    """Event fields for a row written before 2.10.0, from the state that followed it.

    `after` is the next history row of the decision, or the decision itself for
    the newest row. Computed when read; never stored.
    """
    before = _state_of(entry, True)
    following = _state_of(after, after_is_history)
    changed = [name for name, _, _ in _SNAPSHOT_FIELDS if (before[name] or None) != (following[name] or None)]
    reason = entry.change_reason or ''
    status_moved = before['status'] != following['status']
    details_recorded = True
    if status_moved:
        if following['status'] == 'superseded' and reason.startswith(SUPERSEDED_REASON_PREFIX):
            event_type = EVENT_SUPERSEDED
        elif reason.startswith(SUPERSEDE_UNDONE_REASON_PREFIX):
            event_type = EVENT_SUPERSEDE_UNDONE
        else:
            event_type = EVENT_STATUS_CHANGED
    elif changed:
        event_type = EVENT_EDITED
    elif reason.startswith(RELATIONSHIP_REASON_PREFIX):
        event_type = EVENT_RELATIONSHIP_CHANGED
        changed = ['relationships']
    else:
        # "Edited (details not recorded)": owner, spaces or links may have changed
        event_type = EVENT_EDITED
        details_recorded = False
    return {
        'event_type': event_type,
        'previous_status': before['status'] if status_moved else None,
        'new_status': following['status'] if status_moved else None,
        'changed_fields': changed,
        'channel': None,
        'client': None,
        'related_decision': None,
        'derived': True,
        'details_recorded': details_recorded,
    }


def ordered_history(decision_id) -> List[DecisionHistory]:
    """A decision's history, oldest first: by time, then id."""
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(
        DecisionHistory.changed_at.asc(), DecisionHistory.id.asc()).all()


def describe_history(decision, entries: Optional[List[DecisionHistory]] = None) -> Dict[int, dict]:
    """Event fields for every history entry of `decision`, by entry id.

    Stored fields where the row has them; derived for older rows. `entries`, when
    given, must be all of the decision's entries (any order).
    """
    if entries is None:
        rows = ordered_history(decision.id)
    else:
        rows = sorted(entries, key=lambda row: (row.changed_at, row.id))
    result = {}
    for index, row in enumerate(rows):
        if row.event_type:
            result[row.id] = stored_event_fields(row)
        elif index + 1 < len(rows):
            result[row.id] = derive_event_fields(row, rows[index + 1], True)
        else:
            result[row.id] = derive_event_fields(row, decision, False)
    return result
