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
* Creating or editing a decision sanitises its title and texts here, as the
  web app does, so no channel can store markup (sanitising twice changes
  nothing, so text a caller already sanitised is stored unchanged). Other
  input (notes, for example) is sanitised by the caller, as before.
* Every status change, whatever caused it, is queued on the session
  (`take_status_changes`); the caller sends one notification per decision
  after its commit. A rollback empties the queue.
* So is every change of owner (`create_decision` with an owner, `set_owner`):
  the caller sends the "assigned to you" email after its commit
  (`take_owner_changes`, `notifications.notify_owner_changes`), once per
  decision, never to the person who made the change.
* A decision a channel creates without naming its spaces goes into the
  organisation's default space (`create_decision`, `in_default_space`). A
  channel that names them passes `space_ids`; each must be a space of the
  organisation, and the decision is linked to exactly those.
* Row locks, always in this order: the organisation's row (creating a
  decision), then decision rows by ascending id (`models.lock_decisions`).

The rules
---------
Status transitions, required notes, who may change a status (authority),
locked text for agreed decisions, the duplicate guard and idempotency keys
are all here, switched by a `Policy`. Every channel uses the rules of the
decision integrity design: `policy_for_channel` gives `STRICT_POLICY` to
people (web, Slack, Teams) and `STRICT_AI_CLIENT_POLICY` to AI clients (the
MCP server, the AI REST API and apps connected by OAuth). `CURRENT_POLICY`
and `AI_CLIENT_POLICY` are the rules before step 1b, kept only so tests can
show what changed; no channel uses them.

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

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionRelationship, DecisionSpace, GlobalRole,
    MaturityState, Space, Tenant, TenantMembership, TenantSettings, User, live_supersedes_links_query,
    lock_decisions,
)
from security import sanitize_text_field, sanitize_title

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
TITLE_MAX_LENGTH = 255
TEXT_MAX_LENGTH = 50000  # the web app's limit for context, decision and consequences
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


# The rules before step 1b (no channel uses them): web, Slack and Teams
# accepted any of the four statuses; the MCP and the AI REST API all but
# 'superseded'.
CURRENT_POLICY = Policy()
AI_CLIENT_POLICY = Policy(settable_statuses=SETTABLE_STATUSES)
# The rules of the decision integrity design: people, then AI clients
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
    """The rules a channel uses: AI clients must give a note and may send an idempotency key."""
    return STRICT_AI_CLIENT_POLICY if channel in AI_CHANNELS else STRICT_POLICY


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
    INVALID_IDEMPOTENCY_KEY = 'invalid_idempotency_key'
    NOT_SUPERSEDED = 'not_superseded'
    NO_SUCH_LINK = 'no_such_link'
    INVALID_SPACE = 'invalid_space'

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
    return settings_for_tenant(decision.tenant_id)


def settings_for_tenant(tenant_id) -> dict:
    """The governance settings of the organisation `tenant_id`, with the defaults for NULL or no row."""
    settings = None
    if tenant_id:
        settings = TenantSettings.query.filter_by(tenant_id=tenant_id).first()
    authority = getattr(settings, 'status_change_authority', None)
    text_policy = getattr(settings, 'accepted_text_policy', None)
    return {
        'status_change_authority': authority if authority in AUTHORITY_VALUES else AUTHORITY_MEMBERS,
        'status_change_note_required': bool(getattr(settings, 'status_change_note_required', None)),
        'accepted_text_policy': text_policy if text_policy in TEXT_POLICY_VALUES else TEXT_EDITABLE,
    }


def active_supersedes_links(decision) -> List[DecisionRelationship]:
    """The active supersedes links that point at `decision`. A link from a deleted
    decision is not active (see models.live_supersedes_links_query)."""
    if not decision.id:
        return []
    return live_supersedes_links_query(decision.id, decision.tenant_id).order_by(
        DecisionRelationship.id).all()


# ---------------------------------------------------------------------------
# Status changes waiting for their notification
# ---------------------------------------------------------------------------

_PENDING_STATUS_CHANGES = 'decision_lifecycle_status_changes'


@dataclass
class StatusChange:
    """A decision whose status changed in this transaction: its status before the first
    change, and the note of the last one."""
    decision_id: int
    previous_status: str
    note: Optional[str] = None


def _queue_status_change(decision, previous_status, note):
    pending = db.session.info.setdefault(_PENDING_STATUS_CHANGES, {})
    if decision.id in pending:
        pending[decision.id].note = note
    else:
        pending[decision.id] = StatusChange(decision.id, previous_status, note)


def take_status_changes() -> List[StatusChange]:
    """The status changes queued since the last call, once per decision, oldest first.

    Call after the commit and notify each one whose decision is still there and whose
    status differs from where it started (a change undone in the same transaction is
    no change). The queue is emptied.
    """
    pending = db.session.info.pop(_PENDING_STATUS_CHANGES, None) or {}
    return list(pending.values())


def discard_status_changes() -> None:
    db.session.info.pop(_PENDING_STATUS_CHANGES, None)


# ---------------------------------------------------------------------------
# Owner changes waiting for their email
# ---------------------------------------------------------------------------

_PENDING_OWNER_CHANGES = 'decision_lifecycle_owner_changes'


@dataclass
class OwnerChange:
    """A decision whose owner was set in this transaction: the owner's address before
    the first change (lower case, or None), who made the last change, and the channel
    it was made in. Only an owner set in the web app may be emailed at an address that
    is not a member of the decision's organisation (notifications.notify_owner_changes):
    a person typed it there on purpose, while Slack's owner picker can name someone of
    another company in a shared channel."""
    decision_id: int
    previous_address: Optional[str]
    actor_id: Optional[int] = None
    channel: str = CHANNEL_WEB


def owner_address(decision) -> Optional[str]:
    """The address the decision's owner is reached at, in lower case, or None.

    A member chosen as owner (`owner_id`) is reached at their account's address,
    whatever `owner_email` holds; otherwise the address named as owner."""
    if decision.owner_id is not None:
        owner = db.session.get(User, decision.owner_id)
        if owner is not None and owner.email:
            return owner.email.strip().lower()
    address = (decision.owner_email or '').strip().lower()
    return address or None


def _queue_owner_change(decision, previous_address, actor, channel):
    pending = db.session.info.setdefault(_PENDING_OWNER_CHANGES, {})
    actor_id = actor.id if actor is not None else None
    if decision.id in pending:
        pending[decision.id].actor_id = actor_id
        pending[decision.id].channel = channel
    else:
        pending[decision.id] = OwnerChange(decision.id, previous_address, actor_id, channel)


def take_owner_changes() -> List[OwnerChange]:
    """The owner changes queued since the last call, once per decision, oldest first.

    Call after the commit (notifications.notify_owner_changes does): the new owner
    is emailed when the owner's address differs from where it started and is not
    the address of the person who made the change. The queue is emptied.
    """
    pending = db.session.info.pop(_PENDING_OWNER_CHANGES, None) or {}
    return list(pending.values())


def set_owner(decision, *, actor, owner_id=None, owner_email=None, channel=CHANNEL_WEB) -> bool:
    """Make `owner_id` (a member) and `owner_email` (an address) the decision's owner,
    and queue the "assigned to you" email for after the commit.

    The caller has checked that the actor may change the owner (`check_owner_change`,
    which `edit_decision` runs when 'owner' is among the changes) and that `owner_id`
    is a member of the decision's organisation. Returns whether anything changed.
    """
    if decision.owner_id == owner_id and (decision.owner_email or None) == (owner_email or None):
        return False
    previous = owner_address(decision)
    decision.owner_id = owner_id
    decision.owner_email = owner_email or None
    db.session.flush()
    _queue_owner_change(decision, previous, actor, channel)
    return True


@sa.event.listens_for(Session, 'after_soft_rollback')
def _forget_status_changes_on_rollback(session, previous_transaction):
    # A savepoint rolled back (begin_nested) leaves the outer transaction, and the
    # changes it queued, in place: only a rollback of the whole transaction forgets them
    if previous_transaction is not None and previous_transaction.nested:
        return
    session.info.pop(_PENDING_STATUS_CHANGES, None)
    session.info.pop(_PENDING_OWNER_CHANGES, None)


# ---------------------------------------------------------------------------
# The rules (each is a no-op unless the policy switches it on)
# ---------------------------------------------------------------------------

def _check_settable(new_status, policy: Policy, decision=None):
    if new_status == 'superseded' and 'superseded' not in policy.settable_statuses:
        raise LifecycleError(
            LifecycleError.SUPERSEDED_NOT_SETTABLE,
            "The status 'superseded' cannot be set directly. A decision becomes "
            "superseded when the decision that replaces it is linked to it. To "
            "retire a decision that has no replacement, set the status 'archived'."
            + (_where_from(decision) if decision is not None else ''),
            **(_status_details(decision, new_status) if decision is not None else {}),
        )
    if not isinstance(new_status, str) or new_status not in STATUSES or new_status not in policy.settable_statuses:
        raise LifecycleError(
            LifecycleError.INVALID_STATUS,
            f"Invalid status. Must be one of: {', '.join(policy.settable_statuses)}",
            **(_status_details(decision, new_status if isinstance(new_status, str) else None)
               if decision is not None else {}),
        )


def allowed_next_statuses(decision) -> tuple:
    """The statuses the rules allow from the decision's current status (authority aside)."""
    if decision.status == 'superseded':
        return () if active_supersedes_links(decision) else LEGACY_SUPERSEDED_TRANSITIONS
    return TRANSITIONS.get(decision.status, ())


def _where_from(decision) -> str:
    allowed = allowed_next_statuses(decision)
    return (f" {display_id(decision)} is {decision.status}; allowed from here: "
            f"{', '.join(allowed) if allowed else 'none'}.")


def _status_details(decision, requested) -> dict:
    return {'current': decision.status, 'requested': requested,
            'allowed': list(allowed_next_statuses(decision))}


def is_legacy_superseded(decision) -> bool:
    """Superseded with no active supersedes link: the web app allowed setting it directly."""
    return decision.status == 'superseded' and not active_supersedes_links(decision)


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
                f"Remove that link to change its status. (Requested: {new_status}; "
                "allowed from here: none.)",
                superseded_by=newer.id, superseded_by_display_id=display_id(newer),
                **_status_details(decision, new_status),
            )
    allowed = allowed_next_statuses(decision)
    if new_status not in allowed:
        raise LifecycleError(
            LifecycleError.TRANSITION_NOT_ALLOWED,
            f"{display_id(decision)} is {decision.status}; it cannot move to {new_status}. "
            f"Allowed from here: {', '.join(allowed) if allowed else 'none'}.",
            **_status_details(decision, new_status),
        )


def note_required(decision, channel, policy: Optional[Policy] = None) -> bool:
    """Whether a status change of `decision` through `channel` needs a note."""
    policy = policy or policy_for_channel(channel)
    if policy.require_note:
        return True
    if policy.use_tenant_settings and channel not in AI_CHANNELS:
        return tenant_settings_for(decision)['status_change_note_required']
    return False


def _check_note_length(note):
    if note is not None and len(note) > NOTE_MAX_LENGTH:
        raise LifecycleError(
            LifecycleError.NOTE_TOO_LONG, f'The note must be {NOTE_MAX_LENGTH} characters or fewer.')


def _check_note(decision, note, policy: Policy, channel, check_length=True):
    if check_length:
        _check_note_length(note)
    if note_required(decision, channel, policy) and not (note or '').strip():
        if channel in AI_CHANNELS:
            message = ('A note is required: say in a sentence why the status changes '
                       '(for example who agreed and when).')
        else:
            message = ('A note is required in this organisation: say in a sentence why the '
                       'status changes.')
        raise LifecycleError(LifecycleError.NOTE_REQUIRED, message)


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


def authority_refusal(decision) -> str:
    """Why someone without authority cannot change the decision's status, in words."""
    authority = tenant_settings_for(decision)['status_change_authority']
    who = ("the decision's owner, admins and stewards" if authority == AUTHORITY_OWNER_AND_STEWARDS
           else 'admins and stewards')
    return (f"You cannot change the status of {display_id(decision)}: in this organisation only "
            f"{who} may. Ask one of them.")


def owner_change_refusal(decision) -> str:
    """Why someone without authority cannot change the decision's owner, in words."""
    authority = tenant_settings_for(decision)['status_change_authority']
    who = ("the decision's owner, admins and stewards" if authority == AUTHORITY_OWNER_AND_STEWARDS
           else 'admins and stewards')
    return (f"You cannot change the owner of {display_id(decision)}: in this organisation only "
            f"{who} may. Ask one of them.")


def check_owner_change(decision, actor, channel, policy: Optional[Policy] = None):
    """Refuse a change of the decision's owner (owner_id or owner_email) by someone without
    authority over its status, judged on the decision as it is before the change.

    Under 'members' anyone may. Under the stricter settings the owner counts for
    authority, so otherwise a member could make themselves owner and then change
    the status.
    """
    policy = policy or policy_for_channel(channel)
    if not policy.use_tenant_settings:
        return
    if tenant_settings_for(decision)['status_change_authority'] == AUTHORITY_MEMBERS:
        return
    if not may_change_status(decision, actor):
        raise LifecycleError(LifecycleError.NOT_PERMITTED, owner_change_refusal(decision),
                             action='change_owner')


def _check_authority(decision, actor, policy: Policy):
    if not policy.use_tenant_settings:
        return
    if not may_change_status(decision, actor):
        raise LifecycleError(LifecycleError.NOT_PERMITTED, authority_refusal(decision))


def text_lock_reason(decision) -> Optional[str]:
    """Why the decision's text cannot be edited, or None when it can."""
    if decision.status not in AGREED_STATUSES:
        return None
    if tenant_settings_for(decision)['accepted_text_policy'] != TEXT_LOCKED:
        return None
    if decision.status == 'accepted':
        return (f"{display_id(decision)} is accepted and locked. Reopen it to change it, "
                "or record a new decision that supersedes it.")
    return (f"{display_id(decision)} is {decision.status} and locked. Its text cannot be changed; "
            "record a new decision instead.")


def _check_text_lock(decision, text_fields_changing, policy: Policy):
    if not policy.use_tenant_settings or not text_fields_changing:
        return
    reason = text_lock_reason(decision)
    if reason:
        raise LifecycleError(LifecycleError.TEXT_LOCKED, reason, fields=list(text_fields_changing))


def check_supersedes_change(target, *, actor, channel, note=None, policy: Optional[Policy] = None):
    """Refuse adding or removing a supersedes link to `target` that the rules do not allow.

    Authority is over `target`, the decision whose status the link moves. AI
    clients must give a note; people when the organisation requires one.
    """
    if channel is None:
        return
    policy = policy or policy_for_channel(channel)
    _check_authority(target, actor, policy)
    # A link's own notes may be longer than a status note; the history keeps the first 500 characters
    _check_note(target, note, policy, channel, check_length=False)


def supersede_refusal_for(decision, links, may) -> Optional[str]:
    """Why another decision cannot be recorded as replacing `decision`, or None when it can.

    A decision with a live supersedes link is already replaced: a second link is refused
    when it is added, so the rules say so beforehand. A decision marked superseded without
    a link can still be given one.
    """
    if links:
        newer = links[0].source_decision
        return (f"{display_id(decision)} is already replaced by {display_id(newer)}. "
                "Undo that replacement before another decision can replace it.")
    if not may:
        return authority_refusal(decision)
    return None


def status_rules_for(decision, actor, channel=CHANNEL_WEB) -> dict:
    """What `actor` may do with the decision's status and text, for a client to show.

    The statuses offered are the ones the rules allow from here, and none when
    the actor lacks authority. `superseded_by` lists the decisions whose active
    supersedes link points at this one.
    """
    policy = policy_for_channel(channel)
    settings = tenant_settings_for(decision)
    links = active_supersedes_links(decision)
    may = may_change_status(decision, actor) if policy.use_tenant_settings else True
    allowed = list(allowed_next_statuses(decision))
    if decision.status == 'superseded' and links:
        newer = links[0].source_decision
        reason = (f"{display_id(decision)} is superseded by {display_id(newer)}. "
                  "Remove that link to change its status.")
    elif not may:
        reason = authority_refusal(decision)
    else:
        reason = None
    lock = text_lock_reason(decision) if policy.use_tenant_settings else None
    # The owner counts for authority under the stricter settings (check_owner_change)
    may_change_owner = (not policy.use_tenant_settings
                        or settings['status_change_authority'] == AUTHORITY_MEMBERS or may)
    supersede_refusal = supersede_refusal_for(decision, links, may)
    return {
        'status': decision.status,
        'can_change_status': bool(may and allowed),
        'allowed_statuses': allowed if may else [],
        'cannot_change_status_reason': reason,
        'note_required': note_required(decision, channel, policy),
        'note_max_length': NOTE_MAX_LENGTH,
        'text_locked': lock is not None,
        'text_locked_reason': lock,
        'superseded_by': [
            {'id': link.source_decision_id, 'display_id': display_id(link.source_decision),
             'title': link.source_decision.title, 'relationship_id': link.id}
            for link in links if link.source_decision is not None
        ],
        'superseded_without_link': decision.status == 'superseded' and not links,
        'can_undo_supersede': bool(links) and may,
        # Recording a decision that supersedes this one adds a supersedes link to it, which
        # needs the same authority (check_supersedes_change) and no other live supersedes link
        # (sync_decision_relationships refuses a second one)
        'can_supersede': supersede_refusal is None,
        'cannot_supersede_reason': supersede_refusal,
        'can_change_owner': may_change_owner,
        'cannot_change_owner_reason': None if may_change_owner else owner_change_refusal(decision),
        'settings': settings,
    }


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
    """Serialise creates in one organisation: the duplicate guard, the idempotency key and the
    next decision number are read under this lock (PostgreSQL row lock; SQLite locks the whole
    database on write)."""
    if tenant_id:
        tenant_lock_query(tenant_id).first()


def tenant_lock_query(tenant_id):
    """SELECT ... FOR NO KEY UPDATE on the organisation's row (PostgreSQL): creates in one
    organisation wait for each other, while inserts that only reference the row (a
    decision's foreign key, which takes FOR KEY SHARE) are not blocked."""
    return db.session.query(Tenant.id).filter(Tenant.id == tenant_id).with_for_update(key_share=True)


def _naive(value):
    return value.replace(tzinfo=None) if value is not None and value.tzinfo is not None else value


def _find_by_idempotency_key(tenant_id, key):
    return ArchitectureDecision.query.filter(
        ArchitectureDecision.tenant_id == tenant_id,
        ArchitectureDecision.idempotency_key == key,
    ).first()


def _forget_idempotency_keys(condition) -> int:
    """Clear idempotency keys matching `condition` without moving updated_at."""
    return ArchitectureDecision.query.filter(
        ArchitectureDecision.idempotency_key.isnot(None), condition,
    ).update({
        ArchitectureDecision.idempotency_key: None,
        ArchitectureDecision.idempotency_key_at: None,
        # Named so the column's onupdate does not fire: clearing a key is not an edit
        ArchitectureDecision.updated_at: ArchitectureDecision.updated_at,
    }, synchronize_session=False)


def clear_expired_idempotency_keys(now=None) -> int:
    """Clear keys older than the 24-hour window (the daily retention run). Flushes; never commits."""
    cutoff = _naive((now or _now()) - IDEMPOTENCY_WINDOW)
    return _forget_idempotency_keys(sa.or_(
        ArchitectureDecision.idempotency_key_at.is_(None),
        ArchitectureDecision.idempotency_key_at < cutoff,
    ))


def _find_recent_duplicate(tenant_id, domain, title, seconds, now):
    cutoff = _naive(now - timedelta(seconds=seconds))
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


def may_create_with_status(status, *, actor, tenant_id, policy: Policy) -> bool:
    """Whether `actor` may create a decision with `status` (already a creatable status).

    'proposed' is open to every member. Any other status, under the stricter
    authority settings, is judged with no owner: naming yourself owner gives no
    authority to accept, so only admins and stewards (and a provisional admin of a
    bootstrap organisation) may.
    """
    if not policy.use_tenant_settings or status == 'proposed':
        return True
    if settings_for_tenant(tenant_id)['status_change_authority'] == AUTHORITY_MEMBERS:
        return True
    return _is_steward(actor, tenant_id)


def create_status_refusal(status) -> str:
    """Why someone cannot create a decision with `status`, in words."""
    return (f"You cannot create a decision as {status} in this organisation. "
            "Create it as proposed and ask an admin or a steward to accept it.")


def may_set_owner_at_creation(actor, *, tenant_id, policy: Policy) -> bool:
    """Whether `actor` may name an owner (owner_id or owner_email) when creating a decision.

    Under 'owner_and_stewards' the owner may change the decision's status, so an
    owner must be assigned by someone who has that authority anyway: an admin or a
    steward (a provisional admin of a bootstrap organisation). Otherwise a member
    could create a decision naming themselves (or a colleague) owner and then accept
    it. Under 'members' everyone may change the status anyway, and under 'stewards'
    the owner gives no authority, so anyone may name an owner.
    """
    if not policy.use_tenant_settings:
        return True
    if settings_for_tenant(tenant_id)['status_change_authority'] != AUTHORITY_OWNER_AND_STEWARDS:
        return True
    return _is_steward(actor, tenant_id)


def create_owner_refusal() -> str:
    """Why someone cannot name the owner of a new decision, in words."""
    return ("You cannot choose the owner of a new decision in this organisation: the owner may "
            "change its status, so an admin or a steward assigns the owner. Create it without an "
            "owner and ask one of them.")


def creation_rules_for(actor, *, tenant_id, channel=CHANNEL_WEB) -> dict:
    """The statuses `actor` may create a decision with in the organisation `tenant_id`, and
    whether they may name its owner, for a create form to offer. The same checks as
    create_decision. A note is never required at creation."""
    policy = policy_for_channel(channel)
    creatable = list(policy.creatable_statuses or STATUSES)
    allowed = [status for status in creatable
               if may_create_with_status(status, actor=actor, tenant_id=tenant_id, policy=policy)]
    refused = [status for status in creatable if status not in allowed]
    can_set_owner = may_set_owner_at_creation(actor, tenant_id=tenant_id, policy=policy)
    return {
        'allowed_statuses': allowed,
        'default_status': 'proposed',
        'cannot_create_reasons': {status: create_status_refusal(status) for status in refused},
        'can_set_owner': can_set_owner,
        'cannot_set_owner_reason': None if can_set_owner else create_owner_refusal(),
        'settings': settings_for_tenant(tenant_id),
    }


def create_decision(*, domain, title, actor, channel, tenant_id=None, context='', decision='',
                    consequences='', status='proposed', decision_type=None, owner_id=None,
                    owner_email=None, owner_is_default=False, client_ref=None, note=None,
                    created_at=None, record_updated_by=True, idempotency_key=None,
                    allow_duplicate=False, in_default_space=True, space_ids=None,
                    policy: Optional[Policy] = None) -> Outcome:
    """Create a decision with the organisation's next number and a `created` history entry.

    The organisation's row is locked first, so two creates at once cannot get
    the same number or both pass the duplicate guard. `record_updated_by=False`
    leaves updated_by_id empty, as the Teams bot does. With `policy.idempotency`,
    a repeat of `idempotency_key` in the organisation within 24 hours returns the
    existing decision with `created=False` and writes nothing; an older key is
    forgotten and the create goes ahead.

    The owner (`owner_id`, `owner_email`): under 'owner_and_stewards' only someone
    who may set it (may_set_owner_at_creation) names one. The caller says whether
    the person chose it (`owner_is_default=False`: refused with `not_permitted`,
    `action: "change_owner"`) or the channel filled it in on its own, such as the
    Teams bot making the creator the owner (`owner_is_default=True`: the decision is
    created without an owner). A new decision with an owner queues the "assigned to
    you" email (`take_owner_changes`); the creator is never sent one.

    Spaces: with `in_default_space` (the default) the decision is put in the
    organisation's default space, so a channel that has no way to choose a space
    (Slack, the MCP server, the AI REST API) creates it where people who chose
    spaces for their emails can hear about it. A caller that links the spaces the
    person chose itself passes False: the web app when the request names
    `space_ids` (an empty list means no space), the Teams tab and the Teams bot
    when a space was chosen.

    `space_ids` (a list of space ids) links the decision to exactly those spaces
    and nothing else; `in_default_space` is then ignored. Every id must be a
    space of this organisation, otherwise nothing is written and `INVALID_SPACE`
    is raised with the ids that are not (`invalid_ids`), whether they belong to
    another organisation or to none. A repeat of an `idempotency_key` returns the
    decision first created before the spaces are looked at, so it adds no link.
    The MCP server passes the one space the client chose.
    """
    _check_channel(channel)
    policy = policy or policy_for_channel(channel)
    # Sanitised as the web app does (idempotent, so text the caller sanitised is unchanged)
    title = sanitise_title(title)
    context = sanitise_text(context)
    decision = sanitise_text(decision)
    consequences = sanitise_text(consequences)
    if not isinstance(status, str) or status not in STATUSES or (
            policy.creatable_statuses is not None and status not in policy.creatable_statuses):
        allowed = policy.creatable_statuses or STATUSES
        raise LifecycleError(
            LifecycleError.INVALID_STATUS,
            f"Invalid status. A new decision must be one of: {', '.join(allowed)}",
            requested=status if isinstance(status, str) else None, allowed=list(allowed))

    now = _now()
    use_key = bool(policy.idempotency and idempotency_key)
    if use_key and (not isinstance(idempotency_key, str) or len(idempotency_key) > IDEMPOTENCY_KEY_MAX_LENGTH):
        raise LifecycleError(
            LifecycleError.INVALID_IDEMPOTENCY_KEY,
            f'idempotency_key must be text of {IDEMPOTENCY_KEY_MAX_LENGTH} characters or fewer.')

    _lock_tenant(tenant_id)
    if use_key:
        existing = _find_by_idempotency_key(tenant_id, idempotency_key)
        if existing is not None:
            given_at = _naive(existing.idempotency_key_at)
            if (existing.deleted_at is None and given_at is not None
                    and given_at >= _naive(now - IDEMPOTENCY_WINDOW)):
                return Outcome(decision=existing, changed=False, created=False)
            # Older than the window: forgotten, so the key can be used again
            _forget_idempotency_keys(ArchitectureDecision.id == existing.id)
            db.session.expire(existing, ['idempotency_key', 'idempotency_key_at'])
    if policy.duplicate_guard_seconds and not allow_duplicate:
        duplicate = _find_recent_duplicate(tenant_id, domain, title, policy.duplicate_guard_seconds, now)
        if duplicate is not None:
            raise LifecycleError(
                LifecycleError.DUPLICATE,
                f'{display_id(duplicate)} with this title was created a moment ago. '
                'Open it, or create this one anyway.',
                existing_id=duplicate.id, existing_display_id=display_id(duplicate),
            )

    chosen_spaces = None
    if space_ids is not None:
        chosen_spaces = _spaces_of_organisation(tenant_id, domain, space_ids)

    if not may_create_with_status(status, actor=actor, tenant_id=tenant_id, policy=policy):
        raise LifecycleError(LifecycleError.NOT_PERMITTED, create_status_refusal(status))
    if (owner_id is not None or owner_email) and not may_set_owner_at_creation(
            actor, tenant_id=tenant_id, policy=policy):
        if not owner_is_default:
            raise LifecycleError(LifecycleError.NOT_PERMITTED, create_owner_refusal(),
                                 action='change_owner')
        # Filled in by the channel, not chosen: an admin or a steward assigns it later
        owner_id = None
        owner_email = None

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
        # Where the organisation lock does nothing (SQLite), two creates with one key
        # can both pass the lookup; the unique index stops the second, which then
        # returns the first decision instead of failing.
        savepoint = db.session.begin_nested()
        try:
            db.session.add(record)
            db.session.flush()
        except IntegrityError:
            savepoint.rollback()
            existing = _find_by_idempotency_key(tenant_id, idempotency_key)
            if existing is None:
                raise
            return Outcome(decision=existing, changed=False, created=False)
        savepoint.commit()
    else:
        db.session.add(record)
        db.session.flush()

    entry = _record(record, EVENT_CREATED, actor=actor, channel=channel, client_ref=client_ref,
                    note=note, new_status=status)
    if chosen_spaces is not None:
        for space in chosen_spaces:
            db.session.add(DecisionSpace(decision_id=record.id, space_id=space.id, added_by_id=actor_id))
    elif in_default_space:
        _link_default_space(record, actor_id)
    db.session.flush()
    if record.owner_id is not None or record.owner_email:
        _queue_owner_change(record, None, actor, channel)
    return Outcome(decision=record, changed=True, event_type=EVENT_CREATED, created=True,
                   history_entry=entry)


def default_space_of(tenant_id=None, domain=None):
    """The organisation's default space (by id, or by domain for a decision without
    a tenant_id), or None when it has none."""
    if tenant_id is None and domain:
        tenant = Tenant.query.filter_by(domain=domain).first()
        tenant_id = tenant.id if tenant is not None else None
    if tenant_id is None:
        return None
    return Space.query.filter_by(tenant_id=tenant_id, is_default=True).order_by(Space.id).first()


# The largest value of an INTEGER primary key on PostgreSQL (and the most an id
# here can be); a larger one is not looked up.
MAX_ROW_ID = 2147483647


def _spaces_of_organisation(tenant_id, domain, space_ids):
    """The organisation's spaces for `space_ids`, in the order given and without
    repeats, or LifecycleError INVALID_SPACE naming the ids that are not its spaces."""
    if not isinstance(space_ids, (list, tuple)):
        raise LifecycleError(LifecycleError.INVALID_SPACE, 'space_ids must be a list of space ids.',
                             invalid_ids=[])
    wanted = []
    for space_id in space_ids:
        if not isinstance(space_id, int) or isinstance(space_id, bool):
            raise LifecycleError(LifecycleError.INVALID_SPACE, 'space_ids must be a list of space ids.',
                                 invalid_ids=[])
        if space_id not in wanted:
            wanted.append(space_id)
    if tenant_id is None and domain:
        tenant = Tenant.query.filter_by(domain=domain).first()
        tenant_id = tenant.id if tenant is not None else None
    # An id no integer column can hold is no space; looking it up would overflow the driver
    possible = [space_id for space_id in wanted if 1 <= space_id <= MAX_ROW_ID]
    found = {}
    if possible and tenant_id is not None:
        found = {space.id: space for space in Space.query.filter(
            Space.id.in_(possible), Space.tenant_id == tenant_id).all()}
    invalid = [space_id for space_id in wanted if space_id not in found]
    if invalid:
        raise LifecycleError(
            LifecycleError.INVALID_SPACE,
            f"Not a space of this organisation: {', '.join(str(i) for i in invalid)}.",
            invalid_ids=invalid)
    return [found[space_id] for space_id in wanted]


def _link_default_space(record, actor_id):
    space = default_space_of(record.tenant_id, record.domain)
    if space is not None:
        db.session.add(DecisionSpace(decision_id=record.id, space_id=space.id, added_by_id=actor_id))


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

# The start of the note on a status change out of 'superseded' when no
# supersedes link pointed at the decision (the web app allowed setting it).
LEGACY_SUPERSEDED_NOTE = 'Was superseded without a supersedes link.'


def _with_prefix(prefix, note):
    if not note:
        return prefix
    text = f'{prefix} {note}'
    return text if len(text) <= NOTE_MAX_LENGTH else text[:NOTE_MAX_LENGTH - 1] + '\u2026'


def change_status(decision, new_status, *, actor, channel, client_ref=None, note=None,
                  policy: Optional[Policy] = None) -> Outcome:
    """Move the decision to `new_status`, with a `status_changed` entry.

    The same status changes nothing and writes nothing. The caller must have
    looked the decision up in the actor's organisation, deleted ones excluded.
    Checks, in order: the note is not too long (bad input is refused even when
    nothing would change), the status may be set at all, it is not the current
    one, the actor has authority, the move is allowed from here, a required note.
    """
    policy = policy or policy_for_channel(channel)
    _check_note_length(note)
    _check_settable(new_status, policy, decision)
    if new_status != decision.status:
        lock_decisions([decision])
    previous = decision.status
    if new_status == previous:
        return Outcome(decision=decision, changed=False, previous_status=previous)
    _check_authority(decision, actor, policy)
    _check_transition(decision, new_status, policy)
    _check_note(decision, note, policy, channel)

    stored_note = note
    if previous == 'superseded' and not active_supersedes_links(decision):
        stored_note = _with_prefix(LEGACY_SUPERSEDED_NOTE, note)
    entry = _record(decision, EVENT_STATUS_CHANGED, actor=actor, channel=channel, client_ref=client_ref,
                    note=stored_note, previous_status=previous, new_status=new_status, changed_fields=[])
    decision.status = new_status
    if actor is not None:
        decision.updated_by_id = actor.id
    db.session.flush()
    _queue_status_change(decision, previous, note)
    return Outcome(decision=decision, changed=True, event_type=EVENT_STATUS_CHANGED,
                   previous_status=previous, status_changed=True, history_entry=entry)


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

def sanitise_title(value):
    """A decision title as it is stored (no tags; `&`, `<`, `>` escaped). Idempotent."""
    return sanitize_title(value or '', max_length=TITLE_MAX_LENGTH) or ''


def sanitise_text(value):
    """Context, decision or consequences as stored (the allowed tags kept). Idempotent."""
    return sanitize_text_field(value or '', max_length=TEXT_MAX_LENGTH) or ''


def _sanitised_text_changes(changes):
    sanitised = dict(changes)
    for name in TEXT_FIELDS:
        if name in sanitised and isinstance(sanitised[name], str):
            sanitised[name] = sanitise_title(sanitised[name]) if name == 'title' else sanitise_text(sanitised[name])
    return sanitised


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
    # Sanitised as on create, so no channel can store markup. Sanitising is
    # idempotent: text the caller already sanitised (the web route) is unchanged,
    # so a save of unchanged text is still no change.
    changes = _sanitised_text_changes(changes)

    # A text change (or a status move) locks the decision's row and reloads it, so the
    # lock rule below is judged on its status as committed: an edit that read
    # "proposed" cannot write text just after a concurrent accept under 'locked'.
    if ('status' in changes and changes['status'] != decision.status) or any(
            name in changes and changes[name] != getattr(decision, name) for name in TEXT_FIELDS):
        lock_decisions([decision])

    changed = [name for name in EDITABLE_FIELDS if name in changes and changes[name] != getattr(decision, name)]
    previous = decision.status
    status_moves = 'status' in changes and changes['status'] != previous
    changed_fields = _ordered_fields(set(changed) | set(also_changed))
    if not changed_fields and not status_moves:
        return Outcome(decision=decision, changed=False, previous_status=previous)

    _check_text_lock(decision, [name for name in changed if name in TEXT_FIELDS], policy)
    if 'owner' in changed_fields:
        check_owner_change(decision, actor, channel, policy)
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
        _queue_status_change(decision, previous, note)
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
    _queue_status_change(decision, previous, reason)
    return Outcome(decision=decision, changed=True, event_type=EVENT_SUPERSEDED, previous_status=previous,
                   status_changed=True, history_entry=entry)


LEGACY_SUPERSEDED_KEPT = ('It was marked superseded without a link before that link, '
                          'so it stays superseded')
PREVIOUS_STATUS_UNRECORDED = 'Its status before that link was not recorded, so it is accepted'


def undo_supersede(decision, *, restored_status, superseding_decision, superseding_decision_id,
                   actor, channel, client_ref=None, note=None, previous_status_unrecorded=False) -> Outcome:
    """Restore `decision`'s earlier status because its last supersedes link was removed.

    Called by sync_decision_relationships. Without a note, the reason older code
    wrote is used, so the entry reads the same as before; a note is added after it.
    A decision that was already marked superseded without a link when the link
    was added stays superseded, and the reason says so; so does a link that did
    not record the earlier status (the decision becomes accepted).
    """
    source_label = (superseding_decision.get_display_id() if superseding_decision is not None else None) \
        or f'ADR-{superseding_decision_id}'
    reason = f'{SUPERSEDE_UNDONE_REASON_PREFIX}{source_label}'
    extra = None
    if restored_status == 'superseded':
        extra = LEGACY_SUPERSEDED_KEPT
    elif previous_status_unrecorded:
        extra = PREVIOUS_STATUS_UNRECORDED
    if extra:
        reason = f'{reason}. {extra}'
    if note:
        reason = _with_prefix(f'{reason}:', note)
    elif extra:
        reason = f'{reason}.'
    previous = decision.status
    entry = _record(decision, EVENT_SUPERSEDE_UNDONE, actor=actor, channel=channel or CHANNEL_SYSTEM,
                    client_ref=client_ref, note=reason, previous_status=previous, new_status=restored_status,
                    related_decision_id=superseding_decision_id)
    decision.status = restored_status
    if actor is not None:
        decision.updated_by_id = actor.id
    if restored_status != previous:
        _queue_status_change(decision, previous, reason)
    return Outcome(decision=decision, changed=True, event_type=EVENT_SUPERSEDE_UNDONE, previous_status=previous,
                   status_changed=restored_status != previous, history_entry=entry)


def find_relationship(source, target, relationship_type) -> Optional[DecisionRelationship]:
    """The active link of this type from `source` to `target`, in their organisation."""
    query = DecisionRelationship.query.filter(
        DecisionRelationship.source_decision_id == source.id,
        DecisionRelationship.target_decision_id == target.id,
        DecisionRelationship.relationship_type == relationship_type,
        DecisionRelationship.deleted_at.is_(None),
    )
    if source.tenant_id:
        query = query.filter(DecisionRelationship.tenant_id == source.tenant_id)
    return query.first()


@dataclass
class UnlinkOutcome:
    """What remove_relationship did: the link, and whether the target's status was restored."""
    relationship: DecisionRelationship
    target_restored: bool
    restored_status: Optional[str] = None


def remove_relationship(relationship, *, actor, channel, client_ref=None, note=None,
                        policy: Optional[Policy] = None, restore_status_from=None) -> UnlinkOutcome:
    """Remove one relationship, with a `relationship_changed` entry on the decision it starts from.

    Removing a supersedes link needs authority over the decision it points at and,
    for AI clients (and people when the organisation says so), a note. Removing the
    last supersedes link restores that decision's earlier status, with a
    `supersede_undone` entry: the status this link recorded, or the one
    `restore_status_from` (another supersedes link to the same decision) recorded.
    """
    from models import _restore_superseded_target_status

    source = relationship.source_decision
    target = relationship.target_decision
    if note is not None and len(note) > NOTE_MAX_LENGTH:
        raise LifecycleError(
            LifecycleError.NOTE_TOO_LONG, f'The note must be {NOTE_MAX_LENGTH} characters or fewer.')
    if relationship.relationship_type == 'supersedes':
        lock_decisions([target])
        check_supersedes_change(target, actor=actor, channel=channel, note=note, policy=policy)
    target_label = display_id(target) if target is not None else f'ADR-{relationship.target_decision_id}'
    record_note = f'Removed relationship {relationship.relationship_type} to {target_label}'
    record_relationship_change(source, actor=actor, channel=channel, client_ref=client_ref,
                               note=_with_prefix(f'{record_note}:', note) if note else record_note,
                               related_decision_id=relationship.target_decision_id)
    before = target.status if target is not None else None
    restored = False
    if relationship.relationship_type == 'supersedes':
        restored = _restore_superseded_target_status(relationship, actor, channel, client_ref, note=note,
                                                     status_from=restore_status_from)
    relationship.deleted_at = _now()
    relationship.deleted_by_id = actor.id if actor is not None else None
    if actor is not None:
        relationship.updated_by_id = actor.id
        source.updated_by_id = actor.id
    db.session.flush()
    return UnlinkOutcome(relationship=relationship, target_restored=bool(restored),
                         restored_status=target.status if restored and target is not None and
                         target.status != before else None)


# ---------------------------------------------------------------------------
# Deleting and restoring
# ---------------------------------------------------------------------------

SUPERSEDING_DELETED_NOTE = 'The superseding decision was deleted.'


def delete_decision(decision, *, actor, channel, now=None, retention_days=DELETION_RETENTION_DAYS,
                    undo_supersedes=True) -> Outcome:
    """Soft-delete: hidden now, removed permanently by the retention run after `retention_days`.

    With `undo_supersedes` (a single decision deleted by a person), every decision
    this one superseded gets its earlier status back, with a `supersede_undone`
    entry saying the superseding decision was deleted, and the links are removed:
    a decision is never left superseded behind a link nobody can see. The deletion
    of a whole organisation passes False and leaves its records as they are.
    """
    from models import _restore_superseded_target_status

    now = now or _now()
    previous = decision.status
    entry = _record(decision, EVENT_DELETED, actor=actor, channel=channel, previous_status=previous)
    if undo_supersedes:
        lock_decisions([link.target_decision for link in decision.active_outgoing_relationships
                        if link.relationship_type == 'supersedes'])
        for link in list(decision.active_outgoing_relationships):
            if link.relationship_type != 'supersedes':
                continue
            _restore_superseded_target_status(link, actor, channel, None, note=SUPERSEDING_DELETED_NOTE)
            link.deleted_at = now
            link.deleted_by_id = actor.id if actor is not None else None
    decision.deleted_at = now
    decision.deleted_by_id = actor.id if actor is not None else None
    decision.deletion_expires_at = now + timedelta(days=retention_days)
    return Outcome(decision=decision, changed=True, event_type=EVENT_DELETED, previous_status=previous,
                   history_entry=entry)


def restore_decision(decision, *, actor=None, channel=CHANNEL_SYSTEM) -> Outcome:
    """Undo a soft delete (today only the super admin's restore of an organisation does this)."""
    entry = _record(decision, EVENT_RESTORED, actor=actor, channel=channel)
    decision.deleted_at = None
    decision.deleted_by_id = None
    decision.deletion_expires_at = None
    return Outcome(decision=decision, changed=True, event_type=EVENT_RESTORED, history_entry=entry)


RESTORED_LINK_DROPPED_NOTE = 'it no longer superseded that decision when the organisation was restored'


def reconcile_restored_supersedes(decisions, *, now=None) -> int:
    """After an organisation's decisions are restored, keep only the supersedes links that
    still describe their target. Returns how many links were removed.

    Deleting one decision removes its supersedes links (from 2.10.0), so those do not
    come back. A link of a decision deleted on its own before 2.10.0 was kept but
    counted nowhere while it was deleted, and its target may have moved on. The rule:
    a restored decision's supersedes link stays when its target is still superseded
    and no newer link supersedes it; otherwise the link is removed, with a
    `relationship_changed` entry on the restored decision (channel system), and the
    target's status is left as it is. Links between decisions deleted together with
    the organisation are untouched by this, as their targets are still superseded.
    """
    now = now or _now()
    removed = 0
    for source in sorted(decisions, key=lambda d: d.id):
        for link in list(source.active_outgoing_relationships):
            if link.relationship_type != 'supersedes':
                continue
            target = link.target_decision
            keep = target is not None and target.deleted_at is None and target.status == 'superseded'
            if keep:
                newest = live_supersedes_links_query(target.id, link.tenant_id).order_by(
                    DecisionRelationship.id.desc()).first()
                keep = newest is None or newest.id == link.id
            if keep:
                continue
            label = display_id(target) if target is not None else f'ADR-{link.target_decision_id}'
            record_relationship_change(
                source, actor=None, channel=CHANNEL_SYSTEM,
                note=f'Removed relationship supersedes to {label}: {RESTORED_LINK_DROPPED_NOTE}.',
                related_decision_id=link.target_decision_id)
            link.deleted_at = now
            link.deleted_by_id = None
            removed += 1
    db.session.flush()
    return removed


# ---------------------------------------------------------------------------
# Reading the trail
# ---------------------------------------------------------------------------

# Name resolvers for AI clients, by kind: namer(ref_id, tenant_id) gives the
# name, or None. The Enterprise Edition registers the one for OAuth grants
# (only known applications are named). Both look only in the organisation the
# history belongs to.
_client_namers: Dict[str, Callable[[int, Optional[int]], Optional[str]]] = {}


def register_client_namer(kind: str, namer: Callable[[int, Optional[int]], Optional[str]]) -> None:
    if kind not in CLIENT_KINDS:
        raise ValueError(f'Unknown client kind: {kind}')
    _client_namers[kind] = namer


def _api_key_name(key_id, tenant_id=None):
    from models import AIApiKey
    query = AIApiKey.query.filter(AIApiKey.id == key_id)
    if tenant_id:
        query = query.filter(AIApiKey.tenant_id == tenant_id)
    key = query.first()
    return key.name if key is not None and key.name else None


register_client_namer(CLIENT_API_KEY, _api_key_name)


def client_name(kind, ref_id, tenant_id=None) -> Optional[str]:
    """The name shown for an AI client: the API key's name or a known app's, else 'an AI client'."""
    if not kind:
        return None
    namer = _client_namers.get(kind)
    name = None
    if namer is not None and ref_id is not None:
        try:
            name = namer(ref_id, tenant_id)
        except Exception:  # pragma: no cover - a reader must not fail on a name
            logger.warning('Could not resolve the name of %s %s', kind, ref_id)
    return name or UNNAMED_CLIENT


class _Lookups:
    """Names and display IDs for one read of a history, each looked up once."""

    def __init__(self, tenant_id=None, resolve_related=True):
        self.tenant_id = tenant_id
        self.resolve_related = resolve_related
        self._clients = {}
        self._related = {}

    def client(self, kind, ref_id):
        key = (kind, ref_id)
        if key not in self._clients:
            self._clients[key] = client_name(kind, ref_id, self.tenant_id)
        return self._clients[key]

    def preload_related(self, ids):
        """Look up the display IDs of these decisions in one query (per organisation prefix)."""
        wanted = {i for i in ids if i is not None and i not in self._related}
        if not wanted or not self.resolve_related:
            return
        query = ArchitectureDecision.query.filter(ArchitectureDecision.id.in_(wanted))
        if self.tenant_id:
            query = query.filter(ArchitectureDecision.tenant_id == self.tenant_id)
        found = query.all()
        from models import AuthConfig
        prefixes = {}
        for other in found:
            if other.domain not in prefixes:
                config = AuthConfig.query.filter_by(domain=other.domain).first()
                prefixes[other.domain] = config.tenant_prefix if config and config.tenant_prefix else 'ADR'
            label = (f'{prefixes[other.domain]}-{other.decision_number:03d}'
                     if other.decision_number is not None else None)
            self._related[other.id] = {'id': other.id, 'display_id': label}
        for missing in wanted - {other.id for other in found}:
            self._related[missing] = {'id': missing, 'display_id': None}

    def related(self, decision_id):
        if decision_id is None:
            return None
        if not self.resolve_related:
            return {'id': decision_id, 'display_id': None}
        if decision_id not in self._related:
            self.preload_related([decision_id])
        return self._related[decision_id]


def _related(decision_id, tenant_id=None):
    """The other decision of an entry, looked up only in the organisation the entry belongs to."""
    return _Lookups(tenant_id).related(decision_id)


def _changed_fields_list(raw):
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, list) else None


def _tenant_of_entry(entry):
    decision = getattr(entry, 'decision_record', None)
    return decision.tenant_id if decision is not None else None


def stored_event_fields(entry: DecisionHistory, lookups: Optional[_Lookups] = None) -> dict:
    """The event fields as the row stores them (None for a row written before 2.10.0)."""
    lookups = lookups or _Lookups(_tenant_of_entry(entry))
    client = None
    if entry.client_ref_kind:
        client = {'kind': entry.client_ref_kind, 'id': entry.client_ref_id,
                  'name': lookups.client(entry.client_ref_kind, entry.client_ref_id)}
    return {
        'event_type': entry.event_type,
        'previous_status': entry.previous_status,
        'new_status': entry.new_status,
        'changed_fields': _changed_fields_list(entry.changed_fields),
        'channel': entry.channel,
        'client': client,
        'related_decision': lookups.related(entry.related_decision_id),
        'superseded_without_link': bool(
            entry.event_type == EVENT_STATUS_CHANGED and entry.previous_status == 'superseded'
            and (entry.change_reason or '').startswith(LEGACY_SUPERSEDED_NOTE)),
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
        'superseded_without_link': False,
        'derived': True,
        'details_recorded': details_recorded,
    }


def ordered_history(decision_id) -> List[DecisionHistory]:
    """A decision's history, oldest first: by time, then id."""
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(
        DecisionHistory.changed_at.asc(), DecisionHistory.id.asc()).all()


def describe_history(decision, entries: Optional[List[DecisionHistory]] = None, *,
                     newer_neighbour: Optional[DecisionHistory] = None,
                     resolve_related: bool = True) -> Dict[int, dict]:
    """Event fields for history entries of `decision`, by entry id.

    Stored fields where the row has them; derived for older rows, each compared
    with the entry after it. `entries`, when given, must be a run of the
    decision's entries with no gap (any order); the newest of them is compared
    with `newer_neighbour`, the entry right after the run, or with the decision
    itself when there is none. Without `entries`, the whole history is read.
    `resolve_related=False` leaves the related decision's display ID to the caller.
    """
    if entries is None:
        rows = ordered_history(decision.id)
    else:
        rows = sorted(entries, key=lambda row: (row.changed_at, row.id))
    lookups = _Lookups(decision.tenant_id, resolve_related=resolve_related)
    lookups.preload_related(row.related_decision_id for row in rows if row.event_type)
    result = {}
    for index, row in enumerate(rows):
        if row.event_type:
            result[row.id] = stored_event_fields(row, lookups)
        elif index + 1 < len(rows):
            result[row.id] = derive_event_fields(row, rows[index + 1], True)
        elif newer_neighbour is not None:
            result[row.id] = derive_event_fields(row, newer_neighbour, True)
        else:
            result[row.id] = derive_event_fields(row, decision, False)
    return result


def history_page(decision, *, offset: int = 0, limit: int = 20):
    """One page of a decision's history, newest first, with the event fields of each entry.

    Reads only the page and the one entry right after it in time (needed to
    derive the fields of the page's newest entry when it predates 2.10.0).
    Returns (entries, events, total).
    """
    query = DecisionHistory.query.filter_by(decision_id=decision.id)
    total = query.count()
    newest_first = query.order_by(DecisionHistory.changed_at.desc(), DecisionHistory.id.desc())
    start = max(offset - 1, 0)
    rows = newest_first.offset(start).limit(limit + (offset - start)).all()
    newer_neighbour = rows[0] if offset > 0 and rows else None
    page = rows[offset - start:]
    events = describe_history(decision, page, newer_neighbour=newer_neighbour) if page else {}
    return page, events, total
