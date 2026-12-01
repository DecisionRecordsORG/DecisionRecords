# Decision lifecycle and the history trail

`decision_lifecycle.py` is the one module that creates a decision, changes its status, edits it and records its deletion and restoration. Every channel calls it: the web routes and the Teams tab (`app.py`), and in the Enterprise Edition Slack, the Teams bot, the MCP server and the AI REST API. `sync_decision_relationships` in `models.py` calls it when a supersedes link is added or removed. `tests/test_decision_lifecycle_static.py` fails when any other application file constructs `ArchitectureDecision(`, assigns `.status` on a decision, constructs `DecisionHistory(` or calls `save_history(`. Two seeders are excepted by name: the test-only route `create_test_retention_backlog` in `app.py` and `ee/scripts/seed_screenshot_demo.py`.

## Rules for callers

- The module adds rows and flushes. It never commits or rolls back: the caller owns the transaction.
- It sends no notifications. The caller sends them after its commit, using what the returned `Outcome` says (`changed`, `status_changed`, `previous_status`).
- It stores what it is given. Input is sanitised by the caller.
- A refused change raises `LifecycleError` (with `code` and `message`) before anything is written.

| Function | Event written |
|---|---|
| `create_decision` | `created` |
| `change_status` | `status_changed` (nothing when the status is the same) |
| `edit_decision` | `status_changed` when the status moves, `relationship_changed` when only links change, `edited` otherwise (nothing when nothing changed) |
| `record_relationship_change` | `relationship_changed` on the decision a link starts from |
| `mark_superseded`, `undo_supersede` | `superseded`, `supersede_undone` on the older decision (called by `sync_decision_relationships`) |
| `delete_decision`, `restore_decision` | `deleted`, `restored` |

Restoring a single decision is not offered in the app; `restored` entries are written when a super admin restores a deleted organisation, with channel `system`. The super admin's deletion of an organisation writes `deleted` entries with channel `system` and no user.

## History entry fields

`decision_history` keeps its snapshot columns (title, context, decision, consequences, type, status), which hold the state before the event; for `created` they hold the decision as created. From migration `2.10.0` each entry also has:

| Column | Meaning |
|---|---|
| `event_type` | one of the events above |
| `previous_status`, `new_status` | set when the status moved |
| `changed_fields` | JSON list of field names: `title`, `context`, `decision`, `consequences`, `decision_type`, `owner`, `spaces`, `relationships` |
| `channel` | `web`, `slack`, `teams`, `mcp`, `api` or `system` |
| `client_ref_kind`, `client_ref_id` | for `mcp` and `api`: the API key (`api_key`) or OAuth connection (`oauth_grant`) that acted, by id |
| `related_decision_id` | the other decision of a supersede or link (no foreign key: it may be erased while this entry remains) |

The name of an AI client is looked up when the history is read, because key names are personal data that account erasure clears and history entries are never changed. An OAuth app is named only when it is a known app; otherwise the entry says "an AI client".

Readers (`describe_history`) return, for each entry: `event_type`, `previous_status`, `new_status`, `changed_fields`, `channel`, `client` (kind, id, name), `related_decision`, `derived` and `details_recorded`. Entries written before `2.10.0` have no stored event fields. Their values are derived when read, with history ordered by time and then id: each such entry is compared with the next entry, and the newest with the current record. A status move whose reason starts with "Superseded by" or "Restored after removing superseding relationship from" is read as `superseded` or `supersede_undone`; an entry whose compared fields are all equal reads as a relationship change when its reason starts with "Updated relationship", and otherwise as `edited` with `details_recorded` false. Derived values are never written back.

## Append-only

`before_update` and `before_delete` mapper listeners on `DecisionHistory` raise `HistoryIsAppendOnly`, so no application code can change or delete an entry through the ORM. The history relationship of a decision uses `passive_deletes='all'`, so deleting a decision through the ORM does not try to clear its entries' `decision_id`. Bulk deletes do not pass through mapper events: the retention run's permanent removal of a decision 30 days after it was deleted, and the erasure of an organisation, remove history as before. The retention record of a removed decision (`retention_erasures`) keeps its identifier, the counts, its status at deletion and the id of the user who deleted it, and no title or text.

The trail is protected against the application, not against someone with direct database access.

## The rules

Every channel uses them (`policy_for_channel`): `STRICT_POLICY` for people (web, Slack, Teams), `STRICT_AI_CLIENT_POLICY` for AI clients (the MCP server, the AI REST API and apps connected by OAuth). `CURRENT_POLICY` and `AI_CLIENT_POLICY` are the rules before step 1b and are kept only for tests.

| Switch | Rule |
|---|---|
| `settable_statuses` | `superseded` is never set directly: a decision becomes superseded when a supersedes link points at it |
| `creatable_statuses` | a new decision is `proposed` or `accepted` |
| `enforce_transitions` | only the moves in `TRANSITIONS`; a superseded decision with an active supersedes link cannot move |
| `require_note` | AI clients give a note for every status change, supersede and removal of a supersedes link |
| `use_tenant_settings` | the organisation's `status_change_authority`, `status_change_note_required` and `accepted_text_policy` |
| `duplicate_guard_seconds` | refuse a create whose title (trimmed, case-insensitive) matches one created in the organisation in the last 60 seconds, unless `allow_duplicate` |
| `idempotency` | AI clients: a repeat of `idempotency_key` within 24 hours returns the existing decision with `created` false |

Moves allowed (`TRANSITIONS`): proposed to accepted or archived; accepted to archived or proposed; archived to proposed or accepted. A record that is `superseded` with no active link (the web app allowed it before) moves to proposed, accepted or archived, and its entry's reason starts with "Was superseded without a supersedes link." (`superseded_without_link` in the readers). Asking for the current status changes nothing and writes nothing. A refusal (`LifecycleError`) names the current status, the one asked for and the allowed ones (`details`).

Who may change a status (`status_change_authority`): `members` (default), `owner_and_stewards` (the decision's `owner_id`, admins, stewards) or `stewards` (admins and stewards); a provisional admin counts as an admin while the organisation is in its bootstrap state, the same check as deleting a decision. It covers every status change, creating as `accepted`, adding a supersedes link (authority over the decision being superseded) and removing one. An API key or connected app has exactly its user's authority. `status_change_note_required` makes the note required for people. `accepted_text_policy` `locked` refuses edits of the title, context, decision and consequences of an accepted, superseded or archived decision; owner, spaces, type, relationships and comments stay editable. `status_rules_for(decision, user, channel)` says all of this for a client to show. Admins change the settings with `GET/PUT /api/tenant/governance`; each change is in the audit log.

Every create locks the organisation's row while it checks the duplicate guard and the idempotency key and takes the next number. The daily retention run clears idempotency keys older than 24 hours without moving `updated_at`, whatever the volume limits hold back. An idempotency key older than 24 hours that is still stored is forgotten when the same key is used again.

`remove_relationship` removes one link (MCP `unlink_decisions`, the web "Undo" on a superseded decision); removing the last supersedes link restores the earlier status. Deleting a decision that supersedes others restores each of them, with a `supersede_undone` entry ending "The superseding decision was deleted."; the deletion of a whole organisation does not.

Notifications, one rule for every channel: after the commit, creation and status change email subscribers and post to Slack (`notifications.notify_decision_event`), except that Slack does not post to Slack about its own action.

`history_page(decision, offset, limit)` reads one page of history and the one entry after it, and `describe_history` looks up related decisions and client names once per read, in the decision's organisation only.

The web routes for these rules are `POST /api/decisions/<id>/status`, `POST /api/decisions/<id>/undo-supersede`, `GET /api/decisions/<id>/status-rules` and `GET/PUT /api/tenant/governance`.
