"""
Text search over decisions, done the same way in every channel that searches
in the database: Slack's `/decision search`, the Teams bot's `search`, the MCP
server's `search_decisions`, the AI REST API's search and the Slack AI
assistant. (The web app searches the decisions it has loaded, in the browser,
on the decoded text.)

Decision text is stored sanitised (`decision_lifecycle.sanitise_title` and
`sanitise_text`): `&`, `<` and `>` are stored as entities, so "R&D" is stored
as `R&amp;D`. A query compared with the stored text as typed finds nothing for
"R&D". So each search term is matched in the form the text was stored in, and
also as typed, for text stored before sanitising was introduced. The user's
`%` and `_` are literal characters, not wildcards.
"""
from typing import Iterable, List, Optional

import sqlalchemy as sa

from security import sanitize_title

ALL_TEXT_FIELDS = ('title', 'context', 'decision', 'consequences')


def stored_form(text) -> str:
    """The words as decision text stores them: tags removed, `&`, `<` and `>`
    escaped, surrounding space trimmed. Idempotent: `R&amp;D` stays `R&amp;D`."""
    if not isinstance(text, str):
        return ''
    return sanitize_title(text, max_length=None) or ''


def like_contains(term: str) -> str:
    """A LIKE pattern for `term` anywhere, with `\\`, `%` and `_` escaped (escape character `\\`)."""
    escaped = term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


def search_forms(term) -> List[str]:
    """The forms of one term to look for: as stored, and as typed when that differs."""
    if not isinstance(term, str):
        return []
    forms = []
    for form in (stored_form(term), term.strip()):
        if form and form not in forms:
            forms.append(form)
    return forms


def text_condition(term, fields: Iterable[str] = ALL_TEXT_FIELDS):
    """SQL condition: `term` appears (case-insensitively) in one of the decision's
    `fields`. None when the term has nothing to look for."""
    from models import ArchitectureDecision

    forms = search_forms(term)
    if not forms:
        return None
    return sa.or_(*(
        getattr(ArchitectureDecision, name).ilike(like_contains(form), escape='\\')
        for form in forms for name in fields
    ))


def filter_by_text(query, text, fields: Iterable[str] = ALL_TEXT_FIELDS):
    """`query` narrowed to decisions containing `text` as one phrase."""
    condition = text_condition(text, tuple(fields))
    return query if condition is None else query.filter(condition)


def filter_by_words(query, text, fields: Iterable[str] = ALL_TEXT_FIELDS, max_terms: Optional[int] = None):
    """`query` narrowed to decisions containing every word of `text` (each in any of `fields`)."""
    words = text.split() if isinstance(text, str) else []
    if max_terms is not None:
        words = words[:max_terms]
    fields = tuple(fields)
    for word in words:
        query = filter_by_text(query, word, fields)
    return query
