"""
Comments on a decision: the one module that lists, adds and removes them.

Every channel that writes or reads comments calls it: the web routes in app.py
(the decision page) and, in the Enterprise Edition, the MCP server
(`add_decision_comment`, `list_decision_comments`). The same rules therefore
apply everywhere:

- A comment is text of at most MAX_LENGTH characters (code points, counted on
  what was written, after line endings are normalised and the ends trimmed).
  Longer text is refused, not cut. It is sanitised as a decision's text is:
  the few formatting tags the sanitiser allows are kept, other tags are
  removed, and characters such as "&" and "<" outside them are stored as
  entities. Clients decode those entities for display and show the result as
  text, never as HTML.
- Anyone who can open the decision may comment, whatever its status
  (proposed, accepted, archived or superseded). A deleted decision cannot be
  opened, so it takes no comments.
- The author may delete their own comment; the organisation's admins and
  stewards (a provisional admin while the organisation is in its bootstrap
  state: the same rule as deleting a decision) may delete anyone's. Deleting
  is a soft delete (`deleted_at`, `deleted_by_id`). When someone deletes
  another person's comment, an audit log entry records who, which comment
  and whose it was, without the text.
- Comments cannot be edited.
- A comment is not part of the decision: adding or deleting one writes no
  decision history entry and does not change the decision's `updated_at`.
- Each comment records the channel it was written through (`channel`, with
  decision_lifecycle's channel values). Comments written before migration
  2.12.0 have none.

Like decision_lifecycle, the module adds rows and flushes; the caller commits.
It sends no notifications: no channel notifies anyone about comments.

`tests/test_decision_comments_static.py` fails when another application file
constructs `DecisionComment(`.
"""
from datetime import datetime, timezone

from sqlalchemy.orm import joinedload

from decision_lifecycle import CHANNELS, _is_steward
from models import db, AuditLog, DecisionComment, Tenant
from security import sanitize_text_field

MAX_LENGTH = 10000


class CommentError(Exception):
    """A refused comment action. `code` is stable; `message` is a sentence for people."""

    EMPTY = 'comment_empty'
    TOO_LONG = 'comment_too_long'
    INVALID = 'comment_invalid'
    NOT_PERMITTED = 'not_permitted'

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _check_channel(channel):
    if channel not in CHANNELS:
        raise ValueError(f'Unknown channel: {channel}')


def _belongs_to(decision):
    """Filters for the comments of this decision, in its organisation."""
    filters = [DecisionComment.decision_id == decision.id]
    if decision.tenant_id:
        filters.append(DecisionComment.tenant_id == decision.tenant_id)
    return filters


def visible_comments_query(decision):
    """The decision's comments that have not been deleted, with their authors loaded in the same
    query, oldest first. Callers may page it (offset, limit) or reverse it."""
    return DecisionComment.query.options(joinedload(DecisionComment.user)).filter(
        *_belongs_to(decision), DecisionComment.deleted_at.is_(None))


def visible_comments(decision):
    """Every comment of the decision that has not been deleted, oldest first, in one query."""
    return visible_comments_query(decision).order_by(
        DecisionComment.created_at.asc(), DecisionComment.id.asc()).all()


def find_comment(decision, comment_id):
    """One comment of this decision that has not been deleted, or None."""
    return DecisionComment.query.filter(
        DecisionComment.id == comment_id, *_belongs_to(decision), DecisionComment.deleted_at.is_(None)
    ).first()


def clean_body(body):
    """The text as it will be stored, or CommentError. The limit applies to what the person
    wrote, before escaping (escaping makes "<" five characters long)."""
    if body is not None and not isinstance(body, str):
        raise CommentError(CommentError.INVALID, 'A comment must be text.')
    text = (body or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not text:
        raise CommentError(CommentError.EMPTY, 'Write something before posting the comment.')
    if len(text) > MAX_LENGTH:
        raise CommentError(
            CommentError.TOO_LONG,
            f'A comment can be up to {MAX_LENGTH:,} characters; this one has {len(text):,}.')
    cleaned = (sanitize_text_field(text, max_length=None) or '').strip()
    if not cleaned:
        raise CommentError(CommentError.EMPTY, 'Write something before posting the comment.')
    return cleaned


def _tenant_id_for(decision):
    if decision.tenant_id:
        return decision.tenant_id
    tenant = Tenant.query.filter_by(domain=decision.domain).first()
    return tenant.id if tenant else None


def add_comment(decision, *, author, body, channel):
    """Add a comment by `author` (a User, or None for a comment written without an account)
    through `channel`. Returns the comment, flushed. Raises CommentError for empty or long text."""
    _check_channel(channel)
    text = clean_body(body)
    tenant_id = _tenant_id_for(decision)
    if tenant_id is None:
        raise ValueError('The decision has no organisation')
    comment = DecisionComment(
        decision_id=decision.id,
        tenant_id=tenant_id,
        user_id=author.id if author is not None else None,
        # A copy of the name for the day the account is gone (kept current by the profile's
        # name change, replaced by "Former Member" when the account is deleted)
        author_display=(author.get_full_name() or author.email) if author is not None else None,
        body=text,
        channel=channel,
    )
    db.session.add(comment)
    db.session.flush()
    return comment


def may_moderate(user, decision):
    """Whether `user` may delete anyone's comment on the decision (admins and stewards). A
    decision without a tenant_id (older rows) is judged by the organisation of its domain."""
    return _is_steward(user, _tenant_id_for(decision))


def may_delete(comment, user, decision, moderator=None):
    """Whether `user` may delete the comment: its author, or an admin or steward.
    `moderator` may be passed when it is already known (see comments_payload)."""
    if user is None:
        return False
    if comment.user_id is not None and comment.user_id == user.id:
        return True
    return may_moderate(user, decision) if moderator is None else moderator


def delete_comment(comment, *, actor, decision):
    """Soft-delete the comment as `actor`. Raises CommentError(NOT_PERMITTED) when not allowed.
    Deleting another person's comment writes an audit log entry (without the text)."""
    if not may_delete(comment, actor, decision):
        raise CommentError(
            CommentError.NOT_PERMITTED,
            "Only the person who wrote a comment, or an admin or steward, can delete it.")
    comment.deleted_at = datetime.now(timezone.utc)
    comment.deleted_by_id = actor.id
    if comment.user_id != actor.id:
        db.session.add(AuditLog(
            tenant_id=comment.tenant_id,
            actor_user_id=actor.id,
            action_type=AuditLog.ACTION_DELETE,
            target_entity='decision_comment',
            target_id=comment.id,
            details={'decision_id': comment.decision_id, 'author_user_id': comment.user_id},
        ))
    db.session.flush()


def author_name(comment):
    """The name shown for the author: the account's name, else the stored copy of it. An email
    address is shortened to the part before the "@"."""
    name = ''
    if comment.user is not None:
        name = (comment.user.get_full_name() or '').strip()
    if not name:
        name = (comment.author_display or '').strip()
    if not name and comment.user is not None:
        name = comment.user.email or ''
    if '@' in name:
        name = name.split('@', 1)[0]
    return name or 'Unknown'


def _iso(value):
    return value.isoformat() if value else None


def comment_payload(comment, viewer=None, decision=None, moderator=None):
    """A comment as the web app receives it. With a viewer, `can_delete` says whether they may
    delete it."""
    data = {
        'id': comment.id,
        'decision_id': comment.decision_id,
        'body': comment.body,
        'author': author_name(comment),
        'user_id': comment.user_id,
        'channel': comment.channel,
        'created_at': _iso(comment.created_at),
    }
    if viewer is not None and decision is not None:
        data['can_delete'] = may_delete(comment, viewer, decision, moderator=moderator)
    return data


def comments_payload(decision, viewer):
    """Every visible comment of the decision for `viewer`: one query for the comments and their
    authors, and one membership check for the whole list."""
    comments = visible_comments(decision)
    moderator = may_moderate(viewer, decision) if comments else False
    return [comment_payload(c, viewer, decision, moderator=moderator) for c in comments]
