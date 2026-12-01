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

## The stricter rules (switched off)

The module holds the rules planned in the decision integrity design. Each is a switch on a `Policy`:

| Switch | Rule |
|---|---|
| `settable_statuses` | statuses that may be set directly (AI clients today: all but `superseded`) |
| `creatable_statuses` | statuses a decision may be created with |
| `enforce_transitions` | only the moves in `TRANSITIONS`; a superseded decision with an active supersedes link cannot move |
| `require_note` | a note for every status change |
| `use_tenant_settings` | the organisation's `status_change_authority`, `status_change_note_required` and `accepted_text_policy` |
| `duplicate_guard_seconds` | refuse a create whose title matches one created that many seconds ago, unless `allow_duplicate` |
| `idempotency` | a repeat of `idempotency_key` within 24 hours returns the existing decision |

`policy_for_channel` returns `CURRENT_POLICY` for people and `AI_CLIENT_POLICY` for AI clients: the rules each channel had before the module. `STRICT_POLICY` and `STRICT_AI_CLIENT_POLICY` are the design's rules and are not used by any channel yet. The organisation settings live on `tenant_settings`; an empty value, or no settings row, reads as the default (`members`, off, `editable`).
