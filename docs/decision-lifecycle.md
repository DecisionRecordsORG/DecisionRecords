# Decision lifecycle and the history trail

This page describes how a decision is created, how its status changes, who may change it, what is recorded, and what is notified. It applies to every channel: the web app, the Teams tab, and in the Enterprise Edition Slack, the Teams bot, the MCP server and the AI REST API. The first part is for people who run or use Decision Records; the second part is for people who change its code.

## Statuses

| Status | Meaning |
|---|---|
| `proposed` | under discussion; the text can be changed |
| `accepted` | agreed and in effect |
| `archived` | no longer in effect, kept for reference (rejected, retired, or replaced without a link) |
| `superseded` | replaced by a newer decision that is linked to it with the relationship `supersedes` |

There is no `deprecated` status.

A new decision is created as `proposed` (the default) or `accepted`. Nothing else can be chosen at creation.

A status moves only along these steps:

| From | To |
|---|---|
| proposed | accepted, archived |
| accepted | archived, proposed (reopened) |
| archived | proposed, accepted |
| superseded, with a link | nothing: remove the link first |
| superseded, without a link | proposed, accepted, archived |

`superseded` is never chosen. A decision becomes superseded when another decision is linked to it with `supersedes` (in the web edit form, by creating a decision with that link, from Supersede on a locked decision, or with the MCP tools `supersede_decision` and `link_decisions`). While that link is there, its status cannot change. Removing the link (Undo in the web app, `unlink_decisions` in MCP, or removing the relationship in the edit form) gives it back the status it had before the link. Older data may hold more than one live supersedes link to one decision: Undo removes all of them and gives back the status recorded by the oldest, the status before the decision was first superseded. A record marked superseded without a link (older versions allowed it, and so does a link from a decision deleted before this version) behaves like an archived decision; the history entry of its next status change starts "Was superseded without a supersedes link."

Asking for the status a decision already has changes nothing and records nothing. A refusal says what the status is, what was asked for, and which statuses are allowed.

## Organisation settings

Admins set three rules on the Governance tab of Organisation settings (or with `GET/PUT /api/tenant/governance`). A provisional admin may while the organisation is in its bootstrap state. Each change is written to the audit log. An organisation that never changes them keeps the defaults.

| Setting | Values | Default |
|---|---|---|
| Who may change a decision's status (`status_change_authority`) | `members`: every member. `owner_and_stewards`: the decision's owner, admins and stewards. `stewards`: admins and stewards | `members` |
| Require a note with every status change (`status_change_note_required`) | on or off. Applies to people; AI clients always give one | off |
| Agreed decisions (`accepted_text_policy`) | `editable` or `locked` | `editable` |

"Owner" means the member chosen as the decision's owner (`owner_id`), not an external owner email address. "Admins" includes a provisional admin while the organisation is in its bootstrap state, the same check as deleting a decision.

## Who may do what

| Action | `members` | `owner_and_stewards` | `stewards` |
|---|---|---|---|
| Create a proposed decision | everyone | everyone | everyone |
| Name the owner of a new decision | everyone | admins, stewards | everyone |
| Create an accepted decision | everyone | admins, stewards | admins, stewards |
| Change a status | everyone | owner, admins, stewards | admins, stewards |
| Add or remove a supersedes link | everyone | owner of the older decision, admins, stewards | admins, stewards |
| Change the owner | everyone | the current owner, admins, stewards | admins, stewards |
| Edit title, context, decision, consequences | everyone, unless the decision is locked | same | same |

Under `owner_and_stewards` the owner may change the decision's status, so the owner is assigned by someone who has that authority anyway: when a decision is created, only an admin or a steward (or a provisional admin in a bootstrap organisation) may name its owner. For anyone else an owner they chose (the web create forms, Slack's owner picker, Teams' People Picker) is refused (403 `not_permitted`, `action: "change_owner"`), and an owner a channel fills in by itself (the Teams bot and the Teams tab make the creator the owner) is left out: the decision is created without an owner. Under `members` everyone may change the status anyway, and under `stewards` the owner gives no authority, so anyone may name an owner. Creating as accepted is judged with no owner. Changing the owner is judged on the decision before the change. So a member can neither create a decision naming themselves owner nor make themselves owner later, and then change its status. An API key or app connected by OAuth acts with exactly its user's authority. A super admin account cannot change decisions.

In the web app, opening a decision shows it as a page to read (`/<organisation>/decision/<id>`): the status, the owner, who recorded it, the three sections under the organisation's template headings, the decisions it is linked to and its history. Edit opens the form (`/<organisation>/decision/<id>/edit`); Save and Cancel return to the page without leaving the form in the browser history: one step back when the form was opened with Edit on the page, otherwise the page takes the form's place. Status changes, Undo the replacement, Reopen and Replace with a new decision are actions on the page, not in the form. Text is shown as it was typed: the server stores it escaped (`R&amp;D`), and the web app decodes the six entities it produces (`&amp; &lt; &gt; &quot; &#x27; &#39;`, one level) before showing it. The tags the server keeps in the three text fields (`p br b i u strong em ul ol li a code pre`) show as formatting on the page, in history snapshots and in locked text: `frontend/src/app/components/shared/decision-text.ts` rebuilds the text with only those elements and no attributes except an http, https or mailto `href` (with `rel="noopener noreferrer nofollow"` and `target="_blank"`), and the result is bound with `[innerHTML]` through Angular's sanitiser. Titles, list cards and search use the words without tags. The edit form shows the tags as typed and undoes only the escapes that saving puts back (`storedTextForEditing`), so text saved unchanged is stored unchanged. Link notes and history notes (change reasons) are stored as typed, so they are shown by plain interpolation and put in the form unchanged.

What a person may not do is shown before they try: Change status is offered only to people who may change the status, and the others read the server's reason in its place; the owner fields are disabled with the reason (on the create form too, from `can_set_owner`); "Accepted" is not offered at creation (`GET /api/decisions/creation-rules`); and Supersede is shown only where a decision that supersedes this one may be recorded (`can_supersede`; a decision that is already replaced must have that replacement undone first). The server checks again and its refusal is shown in words.

Leaving the form with unsaved changes asks first ("Leave without saving?", with Discard changes and Keep editing). Typed text is never replaced without the person choosing: if a save is refused because the decision was locked meanwhile, the typed text stays on the form, with a notice, until the person puts the saved text back.

## Locked decisions

With `accepted_text_policy` set to `locked`, the title, context, decision and consequences of an accepted, archived or superseded decision cannot be changed. The owner, spaces, type, relationships and comments can. To change an accepted decision's text, reopen it (change its status to proposed) or record a new decision that supersedes it. An archived or superseded decision's text cannot be changed; record a new decision instead.

## Notes

A note says why the status changed. It is optional unless the organisation requires one, and at most 500 characters. AI clients (MCP and the AI REST API) must always give one (`reason` or `note` for a status change, `notes` for `supersede_decision` and for `link_decisions` with `supersedes`, `note` for `unlink_decisions`).

## Deleting

Deleting a decision that supersedes others removes those links and gives each superseded decision back its earlier status, with a history entry ending "The superseding decision was deleted." No decision is left superseded behind a link nobody can see. A deleted decision is removed permanently 30 days later by the retention run; its retention record keeps its identifier, the counts, its status at deletion and who deleted it, and no title or text. When a super admin restores a deleted organisation, a restored decision's supersedes link stays only while its target is still superseded and no newer link supersedes it. The deletion of a whole organisation does not restore anything.

## Duplicates and retries

A create whose title (trimmed, case-insensitive) matches a decision created in the same organisation in the last 60 seconds is refused, naming the existing one; the web app asks whether to open it or create anyway (`allow_duplicate`). AI clients may send an `idempotency_key`: a repeat within 24 hours returns the decision already created with `created: false`.

## Notifications

After the change is saved, creating a decision and every status change email the decision's subscribers and post to Slack (Enterprise, when connected), whichever channel made it. Slack does not post to Slack about its own action. A status change is notified once, whatever caused it: a direct change, a supersedes link added or removed in any channel, the web Undo, or deleting the superseding decision. The members of the decision's organisation (by their membership, whatever the domain of their address) are the people emailed. A person who switched off email notifications on their profile gets no decision emails, and a person who chose to hear only about some spaces gets emails only about decisions in those spaces of that organisation (the decision's spaces at the time of the event; moving a decision sends nothing). When a decision is created with an owner, or its owner changes, the new owner gets an "assigned to you" email, whichever channel did it, unless they made the change themselves, or (outside the web app) they are not a member of the organisation. A decision created without naming a space goes into the organisation's default space (Slack and the AI REST API cannot name one), so people who chose that space hear about it; decisions created before 2026-12-17 were not moved. The MCP server always names one: `create_decision` there requires `space_id` (since 2026-12-18), and the decision is in that space only. The emails show the decision's type when it has one. Text in the HTML part of an email is shown as text: tags and comments are removed, everything else (a `<` in "x < 5", for example) is escaped. Every email, the flow that sends it and who receives it are listed in [Emails](emails.md).

## Comments

People can comment on a decision. On the decision page the comments sit under the three text sections, oldest first, each with its author, its date and, when it was not written in the web app, where it came from ("via an AI client"); the text keeps its line breaks and its stored formatting. The MCP server adds and lists comments too (`add_decision_comment`, `list_decision_comments`); Slack, Teams and the AI REST API do not handle comments.

- Anyone who can open the decision may comment, whatever its status: proposed, accepted, archived or superseded, locked or not. A deleted decision takes no comments. A super admin cannot comment.
- A comment is text of at most 10,000 characters, counted as code points on what was written (the web app counts the same way, emoji included). Longer text is refused, not cut. It is sanitised like a decision's text: the few formatting tags the sanitiser allows are kept, other tags are removed, and characters such as `&` and `<` are stored as entities. The web app shows a comment with the same renderer as the decision's text (`frontend/src/app/components/shared/decision-text.ts`, bound through Angular's own sanitiser): stored formatting as formatting, the entities as the characters they stand for, nothing else as HTML. The box for a new comment takes plain text.
- Comments cannot be edited. The author may delete their own comment; the organisation's admins and stewards (a provisional admin while the organisation is new) may delete anyone's: the same people who may delete a decision. Deleting is a soft delete (`deleted_at`, `deleted_by_id`): the comment disappears everywhere and there is no way back in the app. Deleting another person's comment writes an audit log entry (`delete`, target `decision_comment`, with the decision and the author's user id, not the text).
- A comment is not part of the decision. Adding or deleting one writes no history entry and does not change the decision's "Last changed".
- Each comment records the channel it was written through (`channel`: `web`, `mcp`, ...; migration `2.12.0`). Comments written before that have none and show no channel.
- Nobody is notified about comments, in any channel.
- Comments are in the organisation export (not deleted ones) and, for their author, in the personal data export (deleted ones too, with `deleted_at`). Account deletion keeps a person's comments and shows them as "Former Member"; the daily retention run removes them with their decision, and erasing an organisation removes them all.

`decision_comments.py` is the one module that lists, adds and deletes comments; the web routes and the MCP server call it. The model has no serialiser of its own, and `to_dict_with_history` carries no comments (so the Teams tab, which does not show them, does not receive them). `tests/test_decision_comments_static.py` fails when another application file constructs `DecisionComment(` or reads comment rows, except the exports, retention and the name update named there.

## The history trail

Every event writes one entry on the decision it happened to. Entries are never changed or deleted by the application; they are removed only with the decision itself (permanent removal after 30 days) or with the organisation.

| Field | Meaning |
|---|---|
| `event_type` | `created`, `edited`, `status_changed`, `superseded`, `supersede_undone`, `relationship_changed`, `deleted`, `restored` |
| snapshot (`title`, `context`, `decision`, `consequences`, `decision_type`, `status`) | the state before the event; for `created`, the decision as created |
| `previous_status`, `new_status` | set when the status moved |
| `changed_fields` | the fields that changed: `title`, `context`, `decision`, `consequences`, `decision_type`, `owner`, `spaces`, `relationships` |
| `change_reason` | the note |
| `changed_by` | the person, or empty for the system |
| `channel` | `web`, `slack`, `teams`, `mcp`, `api` or `system` |
| `client` | for `mcp` and `api`: the API key or OAuth connection that acted, by id; its name is looked up when read (an OAuth app is named only when it is a known app, otherwise "an AI client") |
| `related_decision` | the other decision of a supersede or link |
| `derived`, `details_recorded` | for entries written before version 2.10.0 (see below) |
| `superseded_without_link` | the status change left a superseded record that had no link |

The decision page shows the history as a compact log, newest first: each entry is two lines (what happened, for example "Proposed → Accepted", "Edited" or "Replaced by FZV-057"; then the date and who), with a mark when it has a note. Opening an entry shows the time, the channel, the note, the fields edited, the related decision and the snapshot. The latest five show first, then "Show all". `GET /api/decisions/<id>/history`, the organisation export, MCP `get_decision_history` and `GET /api/ai/decisions/<id>/history` return the fields.

Entries written before migration `2.10.0` have no stored event fields. They are worked out when read, by comparing each entry with the next one and the newest with the current record (`derived` true), and never written back. An old entry in which nothing compared changed reads "Edited (details not recorded)" (`details_recorded` false).

The trail is protected against the application, not against someone with direct database access.

## Web routes

All need a signed-in session; a super admin gets 403; a decision of another organisation, an unknown id and a deleted decision give 404.

| Route | Purpose |
|---|---|
| `POST /api/decisions` | create; `status` `proposed` or `accepted`, `allow_duplicate` |
| `GET /api/decisions/creation-rules` | the statuses the signed-in user may create with (`allowed_statuses`, `cannot_create_reasons`), whether they may name the owner (`can_set_owner`, `cannot_set_owner_reason`), and `settings` |
| `PUT /api/decisions/<id>` | edit; does not change the status (a different `status` is refused with `use_status_route`) |
| `POST /api/decisions/<id>/status` | change the status: `{"status", "note"}` |
| `POST /api/decisions/<id>/undo-supersede` | remove every supersedes link pointing at the decision and restore its status before the oldest of them: `{"note"}` |
| `GET /api/decisions/<id>/status-rules` | what the signed-in user may do (also in the decision payload as `status_rules`) |
| `DELETE /api/decisions/<id>` | delete (admins and stewards); restores what it superseded |
| `GET/PUT /api/tenant/governance` | the three settings (admins) |
| `GET /api/decisions/<id>/comments` | the comments, oldest first, each with `author` (a name, never an address), `channel`, `created_at` and `can_delete` for the signed-in user; also in the decision payload as `comments` |
| `POST /api/decisions/<id>/comments` | add a comment: `{"body"}`; refusals `comment_empty`, `comment_invalid`, `comment_too_long` (400) |
| `DELETE /api/decisions/<id>/comments/<comment_id>` | delete a comment: its author, or an admin or steward (`not_permitted`, 403); a comment of another decision or already deleted gives 404 |

Every refusal has the shape `{"error": "<sentence>", "code": "<code>", ...}`. Codes: `invalid_status`, `superseded_not_settable`, `transition_not_allowed`, `is_superseded`, `note_required`, `note_too_long`, `invalid_note`, `not_permitted` (403; with `action: "change_owner"` for an owner change), `text_locked`, `duplicate`, `not_superseded`, `use_status_route`.

`status_rules` holds: `status`, `can_change_status`, `allowed_statuses`, `cannot_change_status_reason`, `note_required`, `note_max_length`, `text_locked`, `text_locked_reason`, `superseded_by` (the decisions whose active supersedes link points here), `superseded_without_link`, `can_undo_supersede`, `can_supersede` (may record a decision that supersedes this one: false when the person lacks authority or when another decision already supersedes it), `cannot_supersede_reason` (why not, in words), `can_change_owner`, `cannot_change_owner_reason` and `settings`.

## For developers

`decision_lifecycle.py` is the one module that creates a decision, changes its status, edits it and records its deletion and restoration. Every channel calls it: the web routes and the Teams tab (`app.py`), and in the Enterprise Edition Slack, the Teams bot, the MCP server and the AI REST API. `sync_decision_relationships` in `models.py` calls it when a supersedes link is added or removed. `tests/test_decision_lifecycle_static.py` fails when any other application file constructs `ArchitectureDecision(`, assigns `.status` on a decision, constructs `DecisionHistory(` or calls `save_history(`. Two seeders are excepted by name: the test-only route `create_test_retention_backlog` in `app.py` and `ee/scripts/seed_screenshot_demo.py`.

Rules for callers:

- The module adds rows and flushes. It never commits or rolls back: the caller owns the transaction.
- It sends no notifications. Every status change it makes, whatever caused it, is queued on the session; the caller sends one notification per decision after its commit (`take_status_changes`, `notifications.notify_status_changes`). Every change of owner is queued the same way (`create_decision` with an owner, `set_owner`); after the commit the caller calls `notifications.notify_owner_changes`, which `notify_decision_event` also calls, so every channel sends the owner email from one place, once per decision, never to the person who made the change. The queue records the channel: outside the web app the owner is emailed only when they are a member of the decision's organisation (`set_owner` takes `channel`, `CHANNEL_WEB` by default). A rollback of the whole transaction empties both queues; a savepoint's rollback does not.
- `create_decision` puts the new decision in the organisation's default space unless the caller passes `in_default_space=False` because it links the spaces the person chose itself (the web route when the request names `space_ids`, an empty list meaning no space; the Teams tab and the Teams bot when a space was chosen), or passes `space_ids`: then the decision is linked to exactly those spaces, each of which must be a space of the organisation (otherwise `LifecycleError` `invalid_space` with `invalid_ids`, and nothing is written). A repeated `idempotency_key` returns the first decision before the spaces are looked at, so it adds no link. The MCP server passes the one space the client chose.
- `set_owner(decision, actor=, owner_id=, owner_email=)` assigns the owner after the caller has checked the change (`check_owner_change`, which `edit_decision` runs when `also_changed` names `owner`).
- `create_decision` takes `owner_is_default`: true when the channel filled the owner in by itself (the creator), so it is left out where the person may not name one; false (the default) when the person chose it, so it is refused there.
- It sanitises the title and texts of a new decision and of every edit as the web app does (`sanitise_title`, `sanitise_text`), so no channel can store markup. Sanitising is idempotent: text a caller already sanitised (the web route sanitises first, because it compares the result with the stored text to decide whether anything changed and whether to send the "edited" email) is stored unchanged, and a save of unchanged text writes no history entry. A text cut at the length limit never ends in half an entity or tag. Notes are sanitised by the caller.
- A refused change raises `LifecycleError` (with `code`, `message` and `details`) before anything is written.

| Function | Event written |
|---|---|
| `create_decision` | `created` (and the default-space link, and the owner email queued) |
| `change_status` | `status_changed` (nothing when the status is the same) |
| `edit_decision` | `status_changed` when the status moves, `relationship_changed` when only links change, `edited` otherwise (nothing when nothing changed) |
| `record_relationship_change` | `relationship_changed` on the decision a link starts from |
| `mark_superseded`, `undo_supersede` | `superseded`, `supersede_undone` on the older decision (called by `sync_decision_relationships`) |
| `remove_relationship` | removes one link (MCP `unlink_decisions`, the web Undo) |
| `delete_decision`, `restore_decision` | `deleted`, `restored` |

`status_rules_for(decision, user, channel)` and `creation_rules_for(user, tenant_id, channel)` say what a user may do, with the same checks the writing functions use; clients show them and never work the rules out themselves.

Each channel has a policy (`policy_for_channel`): `STRICT_POLICY` for people (web, Slack, Teams) and `STRICT_AI_CLIENT_POLICY` for AI clients (the MCP server, the AI REST API and apps connected by OAuth), which also requires a note and honours `idempotency_key`. `CURRENT_POLICY` and `AI_CLIENT_POLICY` are the rules before these were switched on and are kept only for tests. The settings live on `TenantSettings`; an organisation without a row gets the defaults.

Locks: every create locks the organisation's row (`FOR NO KEY UPDATE` on PostgreSQL) while it checks the duplicate guard and the idempotency key and takes the next number. Where that lock does nothing (SQLite), a second create with the same key is stopped by the unique index and returns the first decision. A status change, adding a supersedes link and removing one lock the decision whose status they move (`FOR UPDATE`); an edit that changes the text locks the decision it edits and judges the "locked" setting after taking the lock. The web edit route takes all its locks at once (the decision and the decisions a supersedes link it adds or removes moves). Locks are always taken in one order: the organisation row first, then decision rows by ascending id. The daily retention run clears idempotency keys older than 24 hours without moving `updated_at`.

Append-only: `before_update` and `before_delete` mapper listeners on `DecisionHistory` raise `HistoryIsAppendOnly`. The history relationship of a decision uses `passive_deletes='all'`. Bulk deletes do not pass through mapper events: the retention run's permanent removal of a decision and the erasure of an organisation remove history that way.

`history_page(decision, offset, limit)` reads one page of history and the one entry after it, and `describe_history` looks up related decisions and client names once per read, in the decision's organisation only.

Restoring a single decision is not offered; `restored` entries are written when a super admin restores a deleted organisation, with channel `system`. The super admin's deletion of an organisation writes `deleted` entries with channel `system` and no user.
