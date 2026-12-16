# Changelog

All notable changes to Decision Records will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Comments on the decision page

- The decision page has a Comments section under the three text sections: the comments oldest first, each with its author's name, the date and, for a comment written through an AI client, "via an AI client"; line breaks are kept and nothing is cut off. "No comments yet." when there are none, and the number of comments beside the heading
- Anyone who can open the decision can add a comment in a plain box ("Add a comment", "Post comment"), on a decision of any status. After posting, the box is empty and keeps the focus, and screen readers hear "Comment posted." A counter appears near the 10,000-character limit; an empty or too long comment is explained under the box and the text stays
- The author can delete their own comment, and admins and stewards anyone's, after a confirmation; deleting someone else's comment is recorded in the audit log. Comments cannot be edited. A super admin cannot comment
- `GET/POST /api/decisions/<id>/comments` and `DELETE /api/decisions/<id>/comments/<comment_id>` (they existed without a page) now go through one module, `decision_comments.py`, which the MCP server uses too: one limit, counted on what was written and refused rather than cut (both used to cut longer text silently, after escaping), one sanitiser, one delete rule. The list gives each comment `channel` and `can_delete`, names the author without falling back to an email address, and reads the authors in the same query instead of one query per comment. Refusals have a `code` (`comment_empty`, `comment_invalid`, `comment_too_long`, `not_permitted`)
- Each comment records where it was written (`decision_comments.channel`, added by the start-up migration `2.12.0`; older comments have none). The organisation export and the personal data export include it
- Adding or deleting a comment writes no history entry and notifies nobody
- The Teams tab's decision no longer carries the comments it never showed (`to_dict_with_history` has no comments; `DecisionComment.to_dict`, which named an author by email address when there was no name, is gone)
- Every test-only route (`/api/test/*`) is checked to answer 403 and write nothing outside `FLASK_ENV=testing`, by one test that covers each route the app registers

### The decision page: a page to read, with editing as a second step

- Opening a decision shows it as a page to read: its id and type, the title as the page heading, the status as one chip with its icon and word, the owner, who recorded it and when, and when it last changed. The three sections follow under the organisation's own template headings, set as text: line breaks and paragraphs kept, nothing cut off, nothing in a text box
- Linked decisions (each a link, with its label such as "Supersedes" or "Superseded by"), spaces, infrastructure and the history sit beside the text on a wide screen and below it on a narrow one
- A superseded decision says "This decision has been replaced" at the top and links to the decision that replaced it ("Replaced by ..."), with "Undo the replacement" for the people who may undo it (the others read who can). The decision that replaced it links back ("Replaces ..."). The undo dialog and the history use the same words ("Undo the replacement", "Replaced by", "Replacement undone"); "Superseded" remains the name of the status
- Text with `&` or `<` reads as it was typed ("R&D 5 < 6", not "R&amp;D 5 &lt; 6") on the decision page, the list (and its search), the history and linked decisions, and the edit form holds it the same way, so saving unchanged text stores it unchanged
- Edit opens the form at its own address (`/<organisation>/decision/<id>/edit`). The form has Save changes and Cancel, both of which return to the decision page; leaving with unsaved changes asks first ("Leave without saving?"). Back never opens the form again: when the form was opened with Edit on the decision page, Save and Cancel go back one step (the history stays list, then page); when it was opened directly (a link, a reload, a new tab), and after creating a decision, the page takes the form's place. Save with a missing title moves to the title field. The text boxes, the title included, grow with the text instead of cutting it off, hints wrap instead of running into the next field, the owner fields stack on a phone, a focused field is not hidden behind the Save bar, the labels have no asterisk, and the heading says "Edit decision". When the organisation has locked an agreed decision's text, the form shows the text as text and still lets the owner, type, spaces and links change
- Change status is an action on the decision page. It is offered only to people who may change the status; the others read the server's reason in its place instead of a disabled button. "Replace with a new decision" and Delete are in the page's "More actions" menu (Replace only where the server allows it; Delete for admins and stewards). The server's rules now also say that a decision already replaced by another cannot be replaced a second time until that replacement is undone (`status_rules.can_supersede` false, with `cannot_supersede_reason`); the server already refused it. When the status dialog closes without a change, the page reads the decision again, so an action that was refused is not offered again. A refused delete shows the server's explanation. A super admin account cannot open decision pages (it is sent to the super admin dashboard)
- The "View Decision" pop-up is gone: a decision card on the list, and "New" and "New decision" (now in sentence case, as is "Create your first decision"), now go to the decision's page or the new-decision form. Every decision has an address that can be shared, opened in a new tab or reached with the browser's Back button. Creating a decision uses the same form and then shows the new decision's page
- Behaviour changes: the status no longer changes from inside the form, so the question "You have unsaved changes. Save them or discard them first" before a status action is gone (leaving the form asks instead). The decision page no longer shows the organisation's domain or the time of day next to the dates (the full date and time are in the date's tooltip). Dates in the history read day, month and year with a 24-hour time
- Keyboard and screen readers: the page heading takes the focus when a decision opens, after saving, and after a status change or an undone replacement; headings run in order (the title, then the sections, then the secondary material); controls are 44 px high on touch screens

### Decision templates: the organisation's headings in every channel

- Slack, Microsoft Teams, the AI REST API, the Teams tab and the personal data export show a decision's three text fields under the headings of the organisation's decision template (for example "Change and reason / Decision and approval / Impact and follow-up") instead of Context / Decision / Consequences. An organisation that chose no template sees the same headings as before. All channels, the notification emails and the MCP server read one helper, `decision_templates.section_headings()`
- Enterprise, Slack: the create and "Save as decision" modals take their labels and prompts from the template (the short hint as the placeholder, which Slack limits to 150 characters, and the full prompt under the field); the decision view, channel notifications, the new owner's message and `/decision ai summarize` and `explain` use the headings. Mentions such as `<!channel>` are removed when a decision is saved (every channel sanitises at creation); the stored text and titles are read back to plain characters and escaped once for Slack (`&`, `<`, `>`), so "Cost & risk" shows as itself and no decision text or title can become a live mention, and a `|` in a title no longer ends a decision link early; the `explain` answer is cut to fit Slack's 3000-character limit
- Enterprise, Teams: the bot's decision card and create form (from the bot, the compose box and a message) use the template's headings and prompts; the Teams tab's decision dialog and create form too (`GET /api/teams/tab/decisions` returns `section_headings` with each decision, `GET /api/teams/tab/spaces` adds `sections`)
- Enterprise, AI REST API: full decisions carry `section_headings` and `decision_type`; list and search results and history entries carry `decision_type`; `POST /api/ai/decisions` accepts an optional `decision_type` under the web app's rule (400 `invalid_decision_type` otherwise, listing the allowed types). The OpenAPI description says which heading belongs to which field. No field is renamed or removed
- Personal data export: each decision whose text it contains carries `section_headings` and `decision_type`, as the organisation export already does
- Slack and Teams show the decision's type next to its status (decision view or card, channel notifications, decision lists, the Slack summary, the tab's decision dialog)
- The Slack and Teams create forms for an organisation without a template now show the General template's prompts, the same as the web app (they had their own older wording)

### Fixed: deleting decisions and resending a verification email no longer fail with a server error

- An administrator's or steward's second deletion within the five-minute rate-limit window failed with a server error instead of deleting the decision. The window start is stored without a time zone and was compared with a time that had one. The rule is unchanged: more than three deletions in five minutes suspends deletion for an hour
- Asking for the verification email again (`/api/auth/resend-verification`) failed with a server error whenever a pending verification existed, for the same reason

### Decision list and bulk types: filter by space

- `GET /api/decisions` now gives each decision its spaces, as `spaces: [{id, name, is_default}]` (the default space first, then by name; an empty list for a decision in no space). They are read in one query for the whole list, and only spaces of the caller's own organisation are named. The single decision (`GET /api/decisions/<id>`) still gives full space records
- The decision list's Space menu works (until now a chosen space matched nothing). It offers All spaces, No space and each space; a space shows the decisions in it, a decision in several spaces shows under each, and No space shows the decisions in none. The default space is a space like the others: it shows the decisions linked to it, not the ones in no space. The menu still appears only when the organisation has more than one space. It combines with the search, the statuses, "My decisions" and the type, and counts in "n of m decisions", "Clear filters" and the phone's Filters button
- The bulk type card (Organisation settings, Decision template) has the same Space filter beside Search, Status and Current type, so "Select all shown" can set the type of one space's decisions. Changing any filter on the card (search, status, current type or space) now unticks the decisions it hides, so "Set type" and "Clear type" act only on the decisions shown and "n selected" counts only those (before, a ticked decision hidden by a filter was still changed)

### Faster backend checks

- The backend test suites run in parallel with pytest-xdist in CI, in the Enterprise deploy pre-flight and in the private Enterprise gate: one worker per CPU, each on its own in-memory SQLite or, with `TEST_DATABASE_URL`, its own PostgreSQL database (`<name>_gw0`, ...). Tests marked `serial` (they time how long something takes) run afterwards on their own. The same tests run under the same job names
- Tests hash passwords with scrypt at a lower work factor (N=2**10, test process only); the application still uses Werkzeug's default

### Emails: one designed layout, and clearer decision emails

- Every email the app sends (decision notifications, the owner email, set-up, recovery and verification links, the welcome and sign-up emails, the administrator test email and the operator's copies of feedback, contact and sponsorship messages) uses one layout: a white card about 600 px wide with the "Decision Records" wordmark, the system font, a hidden preview line, a button for the main action, fine print below, and dark-mode colours where the client supports them. It is built from tables with inline styles and loads nothing from elsewhere. Every email keeps a plain-text part with the same facts
- Emails about a decision lead with what happened ("Priya Raman changed NFC-014 from Proposed to Accepted", "Priya Raman edited NFC-014", "Priya Raman recorded a new decision"), then the id and title, the status as a labelled chip, who and when, and the note or reason for the change as a quotation. For a status change, the person and time come from the decision's history entry for that change, so a decision superseded by another one names the person who linked it
- A button opens the decision in the web app (`/<domain>/decision/<id>`, on `APP_BASE_URL` or else the request's address). Without an address the button and links are left out
- The three sections use the organisation's template headings instead of Context, Decision and Consequences. Each shows its first 600 characters or so, cut at a word and ended with "…", followed by "Read the rest in Decision Records"; line breaks are kept. An empty section is left out
- The footer says in one sentence why the person received the email and links to the profile page, where Notification preferences and the Email notifications switch are
- Subjects put the id first: "NFC-014 recorded: …", "NFC-014 edited: …", "NFC-014 now accepted: …", "NFC-014 assigned to you: …" (before: "New decision: …", "Decision updated: …", "Decision status changed: … is now Accepted", "You've been assigned as the owner of: …"). A decision without a number keeps a word in front ("New decision: …", "Decision edited: …")
- Account emails are reworded without exclamation marks and in sentence case: "Set up your Decision Records account", "Finish setting up your Decision Records account" and "Reset how you sign in to Decision Records" (before: "Set Up Your …", "Complete Your … Account Setup", "Reset Your … Credentials"). The verification and operator emails keep their subjects. The welcome email's wording is unchanged
- The plain-text part of a decision email now reads like the HTML part: stored markup is removed and entities read as characters (before, it carried the stored text as it was, tags included)
- Who gets which email, and when, is unchanged
- `docs/emails.md` lists every email, what triggers it in each channel, who receives it and which email settings send it, and explains the layout and how to add an email. `scripts/preview_emails.py` writes every email, with invented data, to HTML files to look at in a browser

### Decision list: a tidier decision card

- The status shows once, as the chip with its icon and word. The id, which repeated the status in its colour, is now a plain grey label
- The id and the decision's type share the card's first line; the type is shortened only when it is longer than the card, and is in full in its tooltip
- Titles and previews stop at two lines (the preview no longer keeps a minimum height or ends in "..." after 150 characters)
- The facts are one line along the bottom, left to right: status, author, date. The date leaves out the year when it is this year, with the full date in its tooltip. Cards in a row are the same height with their facts on the same line
- The whole card can be reached with the keyboard: the title is a button that opens the decision, with a focus ring around the card. Hovering darkens the card's border instead of lifting it
- The "Proposed" text is a darker orange, to reach 4.5:1 contrast on its tint

### Decision list: the organisation's name and one toolbar

- The decision list's title is the organisation's name (its domain when it has none), on one line with "New Decision"; the "Decision Records / Track and manage your decision records" heading is gone
- Search and filters are one toolbar directly above the list instead of a three-row card: the search, the statuses as one segmented control (All, Proposed, Accepted, Archived, Superseded), "My decisions", the type as a menu button showing the chosen type, the number of decisions shown and "Clear filters" whenever anything narrows the list. At 1440x900 the first decisions start about 260 px higher. Below 1200 px wide the toolbar takes two rows; on a phone, the search and a "Filters" button with the number of active filters, which opens the filters below it. Controls are 44 px high on touch screens. "/" moves to the search and Escape clears it
- When no decision matches, the page says so for every filter (before, "My decisions" or a type with no match showed "No decisions yet" and offered to create the first decision), and repeats the search
- The space filter is now a menu button too. It still matches nothing, as before: the decision list's API does not return spaces yet (see `docs/TODO.md`; fixed in "Decision list and bulk types: filter by space" above)

### Sign-up emails

- A welcome email, sent once to each person at their first sign-in to the web app (with a password, a passkey, a set-up link, organisation single sign-on, or Google, Microsoft, Slack or Microsoft Teams sign-in on the web; the Teams tab and the bots start no web session). It goes only to an address someone has proven: a verified address, one that came through a set-up link, or one an identity provider vouches for. With email verification switched off, an account made from a typed address gets none. Accounts created before the upgrade, or more than 30 days before their first sign-in, get none. The first member of a new organisation reads what the product is and its next steps: record the first decision, invite colleagues and, in the Enterprise Edition, connect Slack, Microsoft Teams or (when the installation's MCP server is on) an AI assistant. Anyone joining an existing organisation reads its name, a link to it and how to record a decision. Accounts created by the Teams bot get it at their first web sign-in, not before. It goes out through the system email settings, is not covered by the profile's "Email notifications" switch, names the Contact Form Email address for questions, and is sent after the sign-in response, so it never delays or breaks a sign-in. Without system email nothing is sent and it stays due until the account is 30 days old
- An email to the super admin notification address for each new account, in every channel that creates one (sign-up with or without email verification, an access request approved by an administrator or automatically, organisation single sign-on, Google, Microsoft, Slack and Microsoft Teams sign-in, a passkey registration, the Teams bot and the Community set-up wizard). The subject says whether it is a new organisation; the body gives the name, email address, organisation, how they arrived, the number of members and the time. Above 30 new accounts in an hour, no further notices are sent that hour. On by default; the super admin switches it off with "Email me when someone signs up" under Email Configuration, or through `GET/PUT /api/system/signup-notifications`
- Startup migration `2.11.0`: adds `users.welcome_email_sent_at` and stamps every account that exists when it runs, in one transaction on PostgreSQL, so nobody who already has an account is sent a welcome. Safe to run twice
- Every email the app sends now gives up on an unresponsive mail server after 15 seconds (it waited indefinitely). A message the server accepted is reported as sent even if closing the connection then fails

### Decision integrity

One change across every channel (the web app, the Teams tab and bot, Slack, the MCP server and the AI REST API): one set of rules for creating decisions and changing their status, a complete history trail, three organisation settings, and the web pages that show them. `docs/decision-lifecycle.md` describes the rules; the organisation settings keep today's behaviour until an admin changes them.

#### Breaking changes
- Enterprise, MCP `update_decision_status` and the AI REST API `PUT /api/ai/decisions/<id>/status` require a reason (`reason`, or `note` as another name). A call without one is refused with a message that says what to pass. A status change that skips a step or touches a decision superseded behind a link is refused (409 in the REST API, with `code`, `current`, `requested` and `allowed`)
- Enterprise, MCP `supersede_decision` requires `notes`, and so does `link_decisions` with the type `supersedes`
- A new decision can only be created as `proposed` or `accepted`, in every channel (the web app, Slack and the Teams forms and tab offered `archived` and `superseded`)
- `superseded` cannot be set directly in any channel. A decision becomes superseded when the decision that replaces it is linked to it with `supersedes`; to retire a decision with no replacement, set `archived`
- `PUT /api/decisions/<id>` no longer changes the status: a `status` equal to the current one is ignored, a different one is refused (400, `code` `use_status_route`) and nothing is saved. Use the new `POST /api/decisions/<id>/status` with `{"status", "note"}`
- Enterprise: creating a decision and changing its status now email subscribers and post to Slack from the Teams bot, the Teams tab, the MCP server and the AI REST API too (before, only the web app and, for status changes, the MCP server and the AI REST API did). Slack does not post to Slack about its own action; a decision created from Slack now emails subscribers
- Under the organisation settings `owner_and_stewards` and `stewards`, changing a decision's owner (`owner_id` or `owner_email`) needs the same authority as changing its status, judged on the decision before the change: its current owner (under `owner_and_stewards`), admins and stewards may; anyone else is refused (403, `code` `not_permitted`, `action` `change_owner`) and nothing is saved. Under `members` (the default) nothing changes
- Under `owner_and_stewards` and `stewards`, creating a decision as accepted is judged without its owner: only admins and stewards (and a provisional admin of an organisation in its bootstrap state) may, in every channel. Naming yourself owner (the web form, Slack's owner picker, Teams' People Picker, the Teams tab, which makes the creator the owner) no longer lets a member create an accepted decision
- Under `owner_and_stewards`, only admins and stewards (and a provisional admin of an organisation in its bootstrap state) may name the owner (`owner_id` or `owner_email`) of a new decision, in every channel, because the owner may then change its status: a member could otherwise create a proposed decision naming themselves owner and accept it. An owner the person chose (the web create forms, Slack's owner picker, Teams' People Picker) is refused with the owner-change refusal (403, `code` `not_permitted`, `action` `change_owner`) and nothing is created; an owner the channel fills in by itself (the Teams bot and the Teams tab make the creator the owner) is left out, and the decision is created without an owner. Under `members` and `stewards` nothing changes. The check is in `decision_lifecycle.create_decision`, so no channel skips it
- Deleting a decision that supersedes others removes those supersedes links and gives each superseded decision back its earlier status, with a history entry saying the superseding decision was deleted. A later restore of the organisation by a super admin brings the deleted decision back without those links

#### Added
- The rules, in every channel. A status moves only along these steps: proposed to accepted or archived; accepted to archived, or back to proposed; archived to proposed or accepted. A decision superseded behind an active link does not move until the link is removed. A record that was marked superseded without a link (the web app allowed it) moves like an archived one, and its history entry says so. Asking for the status a decision already has changes nothing and says so. A refusal names the current status, the one asked for and the ones allowed
- Three organisation settings: who may change a status (`members`, the default; `owner_and_stewards`; `stewards`), whether people must give a note with every status change (off by default), and whether the text of agreed decisions is locked (`editable`, the default; `locked`: the title, context, decision and consequences of an accepted, archived or superseded decision cannot be edited; owner, spaces, type and relationships can). Authority covers every status change, creating a decision as accepted, adding or removing a supersedes link and changing the owner; an API key or connected app has exactly its user's authority. Admins set them on the new Governance tab of Organisation settings or through `GET/PUT /api/tenant/governance`; each change is written to the audit log
- Web app: the status is no longer a field of the edit form. "Change status" opens a dialog offering only the statuses allowed from the current one, with a note (required when the organisation says so); without authority the button is disabled and the page says who may. A superseded decision shows "Superseded by" the decision that replaced it, with a link and, for people who may, "Undo"; others are told who can undo it. A locked decision shows why, with "Reopen" and "Supersede". The owner fields are disabled, with the reason, for people who may not change the owner, and on both create forms for people who may not name it. The create form offers "Accepted" only when the server says the person may. "Supersede" is shown only to people who may record a decision that supersedes this one, and why "Reopen" is disabled is shown as text under it. When the form has unsaved changes, Change status, Undo, Reopen and Supersede first ask "You have unsaved changes. Save them or discard them first." (Save, Discard, Cancel): typed text is never replaced without the person choosing, and text that can no longer be saved because the decision was locked meanwhile stays on the page, with a notice, until they put the saved text back. A create that repeats a title asks whether to open the existing decision or create anyway. The Change History card summarises each entry (status move, fields edited, superseded by, supersede undone, the channel and AI client, the note) without expanding it
- Web API: `POST /api/decisions/<id>/status`, `POST /api/decisions/<id>/undo-supersede` (removes the supersedes link and restores the earlier status), `GET /api/decisions/<id>/status-rules`, `GET /api/decisions/creation-rules` (the statuses the signed-in user may create a decision with, and whether they may name its owner: `can_set_owner`, `cannot_set_owner_reason`) and a `status_rules` object on the decision payload saying what the signed-in user may do (including `can_change_owner` and `can_supersede`)
- A guard against double submits: a decision whose title matches one created in the same organisation in the last minute is refused, naming the existing one, unless the caller passes `allow_duplicate` (web, MCP, AI REST API); Slack and Teams show the message and do not create
- Enterprise, MCP and AI REST API: `idempotency_key` on create; a repeat within 24 hours returns the decision already created with `"created": false`. The daily retention run forgets keys older than 24 hours
- Enterprise, MCP: a 14th tool, `unlink_decisions(source_decision_id, target_decision_id, relationship_type, note)`, which removes one link; removing the last supersedes link gives the older decision its previous status back
- Decision history is a full trail: every event writes one entry on the decision it happened to, with its kind (`created`, `edited`, `status_changed`, `superseded`, `supersede_undone`, `relationship_changed`, `deleted`, `restored`), the status before and after, the names of the fields that changed, the channel (`web`, `slack`, `teams`, `mcp`, `api`, `system`), for an AI client the API key or OAuth connection that acted (its name is looked up when the history is read; an OAuth app is named only when it is a known app, otherwise "an AI client") and, for a supersede or link, the other decision. Creating a decision and deleting it are now entries too, so a new decision's history starts with one `created` entry. The decision page's history, `GET /api/decisions/<id>/history`, the organisation export, the MCP tool `get_decision_history` and `GET /api/ai/decisions/<id>/history` return the new fields. For entries written before this version they are worked out when read, by comparing each entry with the next one (`derived` is true) and never stored. See `docs/decision-lifecycle.md`
- `decision_lifecycle.py`: the one module that creates a decision, changes its status, edits it and records its deletion and restoration. The web routes, the Teams tab, Slack, the Teams bot, the MCP server, the AI REST API and the supersedes link all go through it. It holds the rules described here
- Startup migration `2.10.0`: adds empty columns for the history event fields, `architecture_decisions.idempotency_key` and `idempotency_key_at` with a unique index per organisation where a key is set, three organisation settings (`status_change_authority`, `status_change_note_required`, `accepted_text_policy`; empty reads as the default) and, on the retention erasure record, the status of a permanently removed decision at deletion and who deleted it. No existing row is changed. Safe to run twice

#### Changed
- Undo on a decision that older data left with more than one supersedes link removes every link and gives back the status the oldest link recorded (the status before the decision was first superseded); it used to give back the status recorded by the last link, which was "superseded", so the decision stayed superseded
- An edit that changes a decision's text (or status) locks the decision's row and judges the "locked" setting on its status as committed: an edit that read "proposed" could write text just after a concurrent accept. The web edit takes every row lock it needs at once, in ascending id order
- Undoing a supersede gives back exactly the status the link recorded: a record that was already marked superseded without a link when it was linked stays superseded (it used to become accepted), and the history entry says so. A link from before the earlier status was recorded still gives accepted, and the entry now says the earlier status was not recorded
- A status change is notified once, after the commit, whatever caused it: a direct change, a supersedes link added or removed in any channel (the web edit form, creating a decision that supersedes another, MCP `supersede_decision`, `link_decisions` and `unlink_decisions`), the web undo, or deleting the superseding decision. Several of these sent nothing before
- Creating a decision locks the organisation's row with `FOR NO KEY UPDATE` instead of `FOR UPDATE` on PostgreSQL; status changes and supersedes links lock the decision they move
- The Slack and Teams status dialogs offer only the statuses allowed from the current one, with a note field (required when the organisation requires one), and say why when nothing may be chosen. The Slack status change no longer records "Status changed from Slack" as its reason; the channel is recorded instead
- Every create locks the organisation's row, which also closes a race in which two simultaneous creates could get the same decision number
- MCP `get_decision_history` and the AI REST history read only the page asked for; history readers look up related decisions and AI client names once per read, and only in the decision's organisation
- Decision history can only be added to: the application refuses to change or delete a history entry through the ORM. Permanent removal of a deleted decision after 30 days and the erasure of an organisation still remove history, as before

#### Fixed
- A supersedes link from a decision that was deleted before this version kept its target stuck as superseded, with `superseded_by` naming a decision that answers 404. Such a link now counts nowhere (status rules, the already-superseded check, undo, restore counting, incoming links), so its target reads as a record marked superseded without a link and can be moved or superseded again. No data is changed
- Decisions created from Slack, the Teams bot and form, the Teams tab and the AI REST API were stored without the sanitising the web app and the MCP server apply, and the notification emails put the title and texts into their HTML part as they were. Every channel now sanitises at creation, and every HTML email (decision notifications, owner assignment, account set-up and recovery, feedback, contact and sponsorship forms) escapes the text people supplied. Plain-text parts are unchanged
- Enterprise, Slack: choosing a decision's owner in the create dialog looked the person up by email address in every organisation, so an account of another organisation with the same address could be made the owner. It now looks only in the workspace's own organisation, and a Slack user linked to an account of another organisation is not used
- Two creates with the same idempotency key at the same moment on SQLite failed with a server error on the second; it now returns the first decision
- Notification emails removed any text between a `<` and a `>`, so "x < 5 and y > 3" arrived as "x  3". Only tag-shaped text (tags, comments, declarations) is removed now; the rest is escaped and shown as written
- A rollback of a savepoint emptied the queue of status changes waiting for their notification, as a rollback of the whole transaction does. Only the whole transaction's rollback empties it now

### Added
- Organisation data export, in every edition: administrators of an organisation can download its content as one ZIP file from Organisation settings, Data export (`POST /api/tenant/export`). It holds `decisions.json` (every decision that has not been deleted, with display id, status, type, owner and creator as id and name, dates, spaces, links, comments and history), one Markdown file per decision under the organisation's template headings, `spaces.json`, `templates.json`, `members.json` (name, email address, role, date joined), `audit-log.json` and a `README.txt` that says what each file is, when and by whom it was made and what is left out. It never holds deleted decisions, removed comments, sign-in history, passwords, passkeys, API keys, tokens, set-up links, the secrets of the SSO, email, Slack or Teams settings, server logs or anything of another organisation. Only administrators of the organisation (not stewards, not super admins) may export; an organisation can be exported at most ten times an hour (429 after that), and an export of more than 100 MB of text is refused with 413 and a message to contact support. Each export is written to the audit log as `organisation_data_exported`
- Enterprise, Microsoft Teams: organisations are keyed on the Microsoft tenant ID, so a Microsoft 365 tenant that has only its `onmicrosoft.com` domain can use the Teams app, and people of one Microsoft tenant with sign-in names on several domains belong to one organisation. The first person of a new organisation administers it; the user limit applies. The rules are in `microsoft_identity.py`, which only the Enterprise routes call
- Enterprise, Microsoft Teams: when Teams cannot sign the tab in by itself, the tab says why and offers "Sign in", which opens Microsoft's sign-in page in a window (`/teams/auth-start`, `/teams/auth-end`). The tab shows who is signed in and has "Sign out", which signs out of Decision Records only
- Enterprise, Microsoft Teams: the bot sends its welcome message once when the app is installed, forgets the conversation when the app is removed, and answers a Microsoft tenant it has not seen an install event from
- Enterprise (OAuth sign-in, still switched off): Claude on the web, desktop and mobile ("Claude (Anthropic)") and ChatGPT ("ChatGPT (OpenAI)") are listed as known apps, each by the exact address of the identity document its vendor documents and publishes: `https://claude.ai/oauth/mcp-oauth-client-metadata` and `https://chatgpt.com/oauth/client.json`. They were listed from the vendors' documentation before either has connected, and are to be confirmed after the first real connection. Every other address on those hosts stays "Unverified app", including the per-connection address ChatGPT presents to a server that does not identify its issuer
- A person can correct their own name on the profile page (`PUT /api/user/profile`). The email address cannot be changed there. A name corrected this way is no longer overwritten by the name an identity provider sends at the next sign-in
- Data retention deletes four more kinds of records by age, in the daily run and on the super admin Data retention page: the log of API, MCP and AI requests after 90 days; email confirmation records and account set-up or recovery links 30 days after they expired; requests to join an organisation 90 days after they were approved or rejected (pending ones stay); API keys 90 days after they were revoked or expired (working keys stay). None of these was ever deleted before, so the first run after the upgrade removes everything that is already past its period
- Startup migration `2.9.0`: encrypts SSO client secrets that are stored as plain text, widens `sso_configs.client_secret` to 1024 characters on PostgreSQL and adds the empty column `users.name_edited_at`. Safe to run twice
- Enterprise: a super admin switch for OAuth sign-in to the MCP endpoint, "Let apps connect by signing in (OAuth)", on the MCP server page (`/superadmin/mcp`, linked from System settings). It says why it cannot be switched on (AI features or the MCP server off, or the public addresses not configured) and what switching it off does: connected apps stop until it is on again, and nothing is deleted. Still off by default
- Enterprise: on the consent page and in the connected-apps lists, an app this server lists is shown by a name people recognise with the label "Known app". An app is listed by the exact address of its identity document, never by its host or by the name it gives itself; the list started with one entry, Claude Code ("Claude Code (Anthropic)"); see the entry above for the two added since. Every other app stays "Unverified app" with its host, and the warning for an app on your own computer is shown either way
- Organisation settings, AI & API: the text of "Enable External API Access" and the "API Access" card say that the setting also governs apps that members connect by signing in
- Enterprise, with OAuth sign-in for the MCP endpoint (still switched off by default): the page on which a person allows or refuses an app that asked to connect (`/oauth/consent`), being led back to it after signing in by any method, and lists of connected apps with Disconnect, on the profile page and for administrators under Organisation settings > AI & API. In the Community Edition these are stubs and nothing is shown
- Enterprise: OAuth cannot be switched on unless the public addresses of the MCP endpoint and of the app are configured and https, so a request's Host header never decides them
- Enterprise, switched off by default: the server side of sign-in by OAuth for the MCP endpoint, as the Model Context Protocol specification describes it (authorization code with PKCE, a consent step tied to the signed-in user and one organisation, access and refresh tokens, protected resource and authorization server metadata, Client ID Metadata Documents). A super admin setting, `oauth_server_enabled`, turns it on; until then every OAuth address answers 404 and the MCP endpoint behaves exactly as before. The consent page in the web app is not part of this change
- `/.well-known/openid-configuration` (with or without a path after it) answers 404 as JSON instead of the web app's HTML page. This server is not an OpenID Provider
- The MCP endpoint limits each credential to 300 HTTP requests per minute and answers 429 with `Retry-After` beyond that (Enterprise). A batch counts as one request. The app-wide limit of 200 per minute is unchanged, so this does not change what an API key could do before
- Startup migration `2.8.0` adds two empty columns, `oauth_tokens.withdrawn_at` and `oauth_tokens.repeat_answered_at`, on SQLite and PostgreSQL
- Consent requests that nobody answered are deleted five minutes after they expire
- Responses under `/oauth/` and `/api/oauth/` are sent with `frame-ancestors 'none'` and `X-Frame-Options: DENY`, in every edition
- `TRUSTED_PROXIES`: the addresses or networks of your reverse proxies, comma-separated. `X-Forwarded-For` is believed only on connections from them and is read from the right, so a visitor cannot choose the address that is recorded. Empty by default. See "Behind a reverse proxy" in `docs/configuration.md`
- Startup migration `2.7.0` creates four empty tables for OAuth authorization of the MCP server: `oauth_clients`, `oauth_grants`, `oauth_authorization_requests` and `oauth_tokens`, on SQLite and PostgreSQL. No existing table or row is changed. The tables are created in the Community Edition too, where nothing writes to them and they stay empty; the feature that uses them is Enterprise and is not switched on by this change
- Erasing an account or an organisation deletes its rows in those tables, a person's data export gains a `connected_apps` section (empty until the feature exists), and the daily retention thread deletes OAuth rows that can no longer be used. That housekeeping does not depend on the automatic retention setting and does nothing on empty tables

### Changed
- Enterprise: "AI Processing" on the profile page shows and sets the setting that the AI access checks read, the membership's AI opt-out. It used to show off for everyone who had never touched it, while their API keys and connected applications worked. It is now on unless switched off; switching it off refuses the person's API keys on `/api/ai` and `/api/mcp`, their connected applications, and the creation of new keys and connections, with a message that says so; switching it on lets the same keys work again. No stored value changes, so no key or connection that works today stops working. `PUT /api/user/ai/preferences` is the same switch and records the choice too
- Enterprise: the usage statistics notice says what the browser does ("Usage statistics": which pages are opened and that something was clicked, never the text; a random identifier in the browser's storage; nothing sent without an answer; where to change it) and links to the privacy policy. It used to speak of "analytics cookies" and say that no personal data is shared with third parties
- Only the Teams tab pages (`/teams/*`) may be shown in a frame by Microsoft Teams, and only in the Enterprise Edition. Every other page is sent with `frame-ancestors 'self'`; until now the whole app allowed framing by `teams.microsoft.com`, `*.microsoft.com` and `*.office.com`, in every edition. The web app no longer loads the Microsoft Teams SDK on every page
- Enterprise, Microsoft sign-ins ("Sign in with Microsoft", "Sign in with Teams", the Teams tab and bot): a person is identified by Microsoft tenant ID and object ID and addressed by sign-in name. The `email` claim and the Graph profile's `mail` field are no longer used. Guest accounts and personal Microsoft accounts are refused, a Teams single sign-on token must carry the `access_as_user` scope, an account that exists in another organisation is refused instead of moved
- Enterprise, organisation settings: "Connect Teams" is a Microsoft sign-in by the administrator instead of an admin consent page. The sign-in name must be on the organisation's domain
- Enterprise, Microsoft Teams: cards and the tab say "decisions", show the organisation's own decision prefix instead of a fixed `ADR-`, and no longer mention notifications or account linking. The channel tab configuration page is removed
- The web app serves its own fonts and icon font (Inter, Plus Jakarta Sans, Roboto and Material Icons, WOFF2, with their licences, about 385 kB in all of which a visitor downloads what a page uses). It no longer loads them from Google Fonts, so a visitor's IP address is no longer sent to Google, and the Content Security Policy allows fonts and stylesheets from the app's own origin only
- SSO client secrets are encrypted at rest with the key that already protects saved SMTP passwords (`SMTP_ENCRYPTION_KEY`; in the Enterprise Edition the key in the secret store). Without a key they are stored as before. **After this migration an older version of the application cannot use the stored client secrets**: rolling back means entering each SSO client secret again. If a stored secret cannot be decrypted (the key is missing or was changed, or the secret store does not answer), SSO sign-in for that organisation stops at the start with "Single sign-on for this organisation is unavailable" (HTTP 503) and an error in the log naming the organisation, instead of failing at the identity provider; each start also logs, as an error, every organisation whose stored secret cannot be decrypted
- "Email notifications" on the profile page is now on unless a person switches it off, and switching it off stops the emails about decisions: the notifications the person subscribed to and the message sent when they are made the owner of a decision. Until now the switch was shown as off and had no effect. Account emails (verification, set-up and recovery links) are always sent
- The "Analytics" and "AI Processing" switches are shown only where the installation has the feature (not in the Community Edition)
- Enterprise: the "Analytics" switch on the profile page takes effect. Off (the default): the person's browser sends nothing to the analytics service, and the usage events and error reports the server sends are counted without a code for the person or their organisation. The notice at the bottom of the page and the switch now mean the same thing: answering the notice while signed in sets the switch, and changing the switch answers the notice in that browser. A person who never answered either is not tracked
- Enterprise: analytics events no longer carry anything a person typed. The browser sends no text or attributes of clicked elements and no query strings; the server sends the route as declared (`/api/decisions/<int:decision_id>`) instead of the requested address, drops any property a caller adds other than the response status, and reports an error by its class and location without its message
- Enterprise: disconnecting Slack deletes the workspace's records (the installation with its access token and settings, and every link between a Slack user and an account) instead of only clearing the token. The same happens when Slack reports that the app was uninstalled or its bot token revoked
- Enterprise: one request to the MCP endpoint may carry at most 50 messages in a batch. A larger batch is refused whole with HTTP 400 and a JSON-RPC "Invalid Request" error, and none of its messages runs; until now a batch could be of any size and counted once against the rate limit. This applies to API keys as well. Batches exist only in protocol revision 2025-03-26, and no client is known to send more than a handful
- Enterprise: an API key is refused on the MCP endpoint (403) while its organisation's "External AI access" setting is switched off. A key cannot be created without that setting, so this only affects an organisation that switched it off after keys were created; until now such keys kept working on the MCP endpoint, although `/api/ai` already refused them. Switching the setting back on restores them
- For rate limiting, an IPv6 visitor is counted by `/64` block instead of by single address
- Enterprise: results of the MCP server and the external AI API (`/api/ai`) name people by id and display name only. In MCP, a decision's `created_by`, `updated_by` and `owner` are now `{"id", "name"}` (they were the whole account record, including the email address and sign-in details, and `owner` was a string); `owner_email`, `tenant_id`, `domain` and the duplicate `creator` string are no longer returned. An owner who has no account is `{"id": null, "name": ...}`. Where a person has no name, the name is the part of their email address before the "@"; this also applies to `changed_by` in history, to comment authors, and to `creator` and `owner` in `/api/ai`, which stay strings. Clients that read an email address from these results must stop doing so

### Fixed
- Enterprise: the usage statistics notice, fixed to the bottom of the window, covered the last buttons of a page (Create Decision at the end of the full-page form, Delete on a decision) until it was answered. While it is shown, the page now leaves room below its content as high as the notice. A notice removed from the page before it had measured itself no longer starts measuring afterwards
- Enterprise, Microsoft Teams: "Disconnect Teams" in the organisation settings erased almost nothing and left the workspace detached from the organisation, where deleting the organisation later missed it. It now deletes the workspace, its user mappings and its conversation references. Removing the app from a chat or a team deletes the stored conversation. Once a day the retention thread erases Teams workspaces that belong to no organisation (those left by the old disconnect, and installs that never led to an organisation after 30 idle days), while automatic erasure is on
- Enterprise, Microsoft Teams: the bot wrote the first 50 characters of every message it received to the server log. It logs the command name and the message length
- Enterprise, Microsoft Teams: "Connect Teams" and the tab's sign-in window accept their state only back in the browser session (or window) that started them, and redeem Microsoft's code with the scopes the sign-in page asked for
- Enterprise, Microsoft Teams: the bot shows decisions (`list`, `search`, `view`, and the buttons of its cards) only to people with an account in the organisation, gives nobody a new account when Microsoft's conversation roster cannot be read, and no longer acts as an erased account. Recording a decision from a message works when it is the first thing anyone in a Microsoft 365 organisation does with the app
- Enterprise, Microsoft Teams: choosing an owner in the create form looked the person up in Microsoft Graph with an application token, which needs a permission consented by the customer's administrator. The owner is now taken from the people who have used the app; otherwise the creator is the owner and is told so
- Enterprise, organisation settings: "Connect Teams" took the Microsoft tenant to connect from the address of the callback, so an administrator could connect a Microsoft tenant that was not theirs. It now comes from the administrator's verified Microsoft sign-in
- Enterprise, Microsoft Teams: links in the bot's cards and in the tab led to pages that do not exist. They open the decision's page in the web app (`/{organisation}/decision/{id}`). The tab's space filter appeared and filtered nothing; the tab accepted any text as a decision's status; its dialogs were unreadable in the dark and high-contrast themes
- Enterprise: the three Slack webhook routes (commands, interactions, events) check Slack's request signature through one shared function and refuse a request whose signature is missing, wrong or more than five minutes old; the routes now have tests for each case
- Enterprise: a status change made from the Slack "Change Status" window follows the web app's rules. The decision must belong to the organisation the workspace is connected to and must not be deleted, the status must be one the decision rules allow, the person must be the linked Slack user and still a member, and the previous state is saved to the decision's history with the person's name. Subscribers are emailed as for a change made on the web
- Enterprise (OAuth sign-in, still switched off), from a second security review:
  - The installation's "Enable External API Access" setting now governs apps that sign in. With it off no organisation can be chosen on the consent page, a connected app is refused on the MCP endpoint (403) until it is back on, and the super admin page lists it among the things that stand in the way of switching OAuth on. API keys are not affected by this change
  - An app's identity document that cannot be fetched is not fetched again for a minute, whoever asks, and no more than two such fetches run at a time. Slow hosts could otherwise keep the server's workers waiting
  - When the installation-wide number of connection requests waiting for an answer is reached, a new request takes the place of the oldest one nobody has opened, instead of everyone being refused. Visitors on IPv6 are counted per /48 as well as per /64 when starting a connection
  - Any address on `claude.ai` or `chatgpt.com` was shown as a "Known app"; see the entry under Added for how apps are listed now. Claude on the web and ChatGPT were shown as "Unverified app" until the exact address each presents was listed (see Added)
  - Presenting a used authorization code again ends the connection only when it comes with the app's own redirect address and PKCE verifier. Someone who merely saw a code could disconnect its user
  - A number too large to be an organisation id in a consent decision is answered 400 instead of 500
- Enterprise (OAuth sign-in, still switched off): about one consent request in 1,600 could not be opened, because its address happened to contain `wp-` and the app's filter for scanner addresses answered 404. Request ids are hex digits now, which cannot spell any filtered pattern
- Rate limits are counted per visitor when the application runs behind a reverse proxy. The limiter counted by the address that opened the connection, which behind a proxy is the proxy for everyone, so all visitors shared one allowance (200 requests a minute for each endpoint, 5 a minute for sign-in) and one visitor could use it up for all. Set the new `TRUSTED_PROXIES` setting to your proxy's address to get one allowance per visitor. Without it nothing changes: no forwarding header is believed, which is right for an installation without a proxy
- Login history and the audit log record the same address the rate limiter uses. They used to take it from a `CF-Connecting-IP` header whoever sent it, so a visitor of a self-hosted installation could record any address they liked
- Enterprise: an API key is refused (401, as an invalid key) when its owner's account was anonymised or deleted, when the organisation was deleted, including the 30 days in which the deletion can be undone, or when the owner is no longer a member of the organisation. Until now such a key kept working on the MCP server and on `/api/ai`, and a key with the write scope could add decisions to an organisation that had been deleted. Keys of current members work as before

### Removed
- Enterprise, Microsoft Teams: the account-linking routes `/api/teams/link/initiate`, `/api/teams/link/validate` and `/api/teams/link/complete`, the page `/{organisation}/teams/link` and the link tokens they used. Nothing has issued a link token since the link-account card was removed; the routes now answer 404

## [2.3.1] - 2026-11-25

### Fixed
- `/api/mcp` answers 404 in the Community Edition. The MCP server is an Enterprise feature, and the route failed on a missing module instead of saying it is not there
- `/.well-known/oauth-protected-resource` and `/.well-known/oauth-authorization-server` (with or without a path after them) answer 404 as JSON instead of the web app's HTML page, so an MCP client that probes for OAuth gets a clear "not offered" and falls back cleanly

### Changed
- Enterprise Edition only: the `/api/mcp` transport follows Model Context Protocol revision 2026-07-28 and still serves the handshake-based revisions. It checks the `Origin` header (extra origins can be allowed with `MCP_ALLOWED_ORIGINS`), answers 405 to `GET` and `DELETE`, 401 with `WWW-Authenticate` for a missing or wrong key and 403 when the feature is switched off (these were 400). No database change

## [2.3.0] - 2026-11-24

### Added
- Decision templates. An administrator or steward can choose how decisions are presented under Organisation Settings > Decision template: General (the default, unchanged wording), Software and technology, Controlled change, Governance and committee, or Investment and approval. A template sets the three section headings and their prompts, the example titles, a list of decision types and the relationship packs it suggests. The stored fields stay `context`, `decision` and `consequences`. Changing the template changes headings and prompts only: no decision is read or rewritten, and the previous template can be chosen again at any time. See `docs/decision-templates.md`
- An optional industry answer that suggests a template. The list is the 22 sections of NACE Rev. 2.1 with their official titles (Industry sections: NACE Rev. 2.1, Eurostat, CC BY 4.0); only the section letter is stored, and it is not sent to analytics. Any template can be chosen whatever the industry
- The first-admin onboarding dialog and the Community Edition setup wizard ask the optional industry question; skipping it means General. Administrators and stewards of organisations that existed before see one dismissible notice on the decision list pointing at the settings card
- Decision type: an optional type on each decision, chosen in the decision form from the organisation's template. It is shown on the decision and its card and can be used to filter the decision list. A decision keeps its type when the organisation changes template
- Administrators and stewards can set or clear the type of existing decisions in bulk from the settings card, with filters by search, status and current type. Only the type is changed; titles, text, status and the last-updated date stay as they are, and the change is written to the audit log
- "Also switch on the suggested relationship packs" when saving a template (off by default). Packs are only added, never switched off
- `GET /api/decision-templates/catalog`, `GET`/`PUT /api/tenant/decision-template`, `POST /api/tenant/decision-template/dismiss-notice` and `POST /api/tenant/decisions/bulk-type` (at most 200 decisions per request). `POST` and `PUT /api/decisions` accept an optional `decision_type`, and decisions and their history entries are returned with it
- Startup migration `2.6.0` adds `tenants.industry`, `tenant_settings.decision_template_id`, `tenant_settings.decision_template_notice_dismissed_at`, `architecture_decisions.decision_type` and `decision_history.decision_type` on SQLite and PostgreSQL. All are empty for existing rows

## [2.2.0] - 2026-11-22

### Added
- Relationship packs for non-technical teams: People & Policy, Finance & Procurement and Product & Customer, with new relationship classes (exception to, sets precedent for, funds, approves, constrains, responds to, takes priority over). They are offered in organization settings and stay off until an administrator selects them
- Helper text under the Title, Context, Decision and Consequences fields of both decision forms
- The app has a complete icon set: `favicon.ico`, an SVG icon, an Apple touch icon, 192 and 512 pixel icons and a web manifest. It had only an SVG icon, which is hard to see on dark browser tabs
- Messages from the website contact form, the "Get in touch" dialog and the in-app feedback dialog are stored before the notification email is sent, so a message is no longer lost when email is not set up or the send fails. No IP address or user agent is stored
- `/api/contact`, `/api/sponsorship` and `/api/feedback` accept an optional `team_focus` ("What does your team make decisions about?", up to 200 characters) and an optional `team_size` code, store them with the message and include the team focus in the contact and "Get in touch" notification emails
- Super admins have an Inquiries page listing stored messages newest first, with filters by form and status, a detail view, mark as handled, and delete with confirmation. Messages that were never emailed are marked "Not emailed". The dashboard shows how many inquiries are not handled
- Team profile: the first-admin onboarding dialog asks two optional questions, "What does your team make decisions about?" and team size, and says why ("It helps us build for teams like yours"). They can be skipped, and tenant admins can answer or change them later under Organization Settings > Team profile
- Super admins see a tenant's team profile in the tenant details, and an Interest summary at the top of the Inquiries page: tenants and inquiries by team size, inquiries by form, and the distinct team focus answers as they were typed
- "Can't sign in? Get help" link for people who are stuck before they are signed in: on the Community landing page, on every step of the sign-in page (email, passkey, password, request access, request sent, recovery, resend verification), on the setup and recovery link page including its expired, used and invalid link messages, and as "Get help" on the domain approval page. It opens the public support page (`https://decisionrecords.org/support`) in a new tab, so a half-filled form is kept, and passes the topic and, when the page knows them, the email address and the organisation's email domain. Nothing else is passed
- The link is shown on the hosted service only. A self-hosted installation shows no link, so its users are not sent to the hosted service's support. The app uses a `support_url` from `/api/features` when one is reported (an http(s) address replaces the link target, any other value hides the link); the server does not report one yet
- The landing page says what went wrong when a verification link has expired or is not valid, or when a sign-in with Slack, Google or Microsoft did not complete. It was opened with `?error=...` and showed nothing
- Data retention runs by itself. Once a day the application anonymises accounts whose 7-day deletion grace period is over, erases soft-deleted decisions and tenants after 30 days, deletes login history after 90 days and stored contact messages after 24 months. No cron job, secret or other service is needed, and with several workers or containers only one of them does a day's run
- Limits on the automatic run: when more accounts (10), decisions (50) or tenants (1) are waiting than the limit, or the oldest waiting item is more than 7 days overdue, the run leaves that category alone, records how many are waiting and carries on with the rest. Super admins change the limits under Data retention
- Super admins have a Data retention page: whether the automatic run is on, what is waiting now with the list of what would be erased, a notice for each held back category with a "Run now" action that states the number of items, the limits, and the last runs with counts, errors and duration
- Every retention run and every erasure is recorded (kind, id, for a tenant its domain, and row counts; never names, email addresses or content) in the new `retention_runs` and `retention_erasures` tables
- `RETENTION_AUTO_RUN=false` and a super admin setting turn the automatic run off
- `GET /api/superadmin/retention`, `POST /api/superadmin/retention/run` and `GET`/`PUT /api/admin/settings/retention` for super admins
- `SUPPORT_URL` environment variable: a self-hosted installation can point the "Can't sign in? Get help" link at its own support page (an `http://` or `https://` address) or hide it (`none`). The server reports the choice as `support_url` in `/api/features` in both editions; the app already read it and nothing sent it. A value that is not an http(s) address hides the link and is never passed to a page
- Super admins can set the same address under Settings > Help link, in every edition. The setting wins over `SUPPORT_URL`, and clearing it goes back to the environment variable. `GET` and `POST /api/admin/settings/support` carry `support_url`
- `docs/configuration.md` and `docs/self-hosting.md` describe the help link and `SUPPORT_URL`

### Changed
- The in-app data processing page describes the messages people send us and the optional organisation details: what is stored, why, the legal basis, that they are deleted after 24 months or with the organisation, and that Decision Records is the Data Controller for them
- The default user limit per tenant is 25 instead of 5. Installations that never saved a limit follow the new default; a saved limit, including a saved 5, is kept. Super admins can still change it (0 = unlimited)
- The user limit counts every account that belongs to a tenant. Accounts admitted through access requests were not counted before, so a tenant could grow past its limit
- Notification emails say "decision" and "decision record" and drop the "[ADR]" subject prefix: "New decision: <title>", "Decision updated: <title>", "Decision status changed: <title> is now <status>". They refer to a decision by the ID shown in the app
- New email configurations and passkey settings use "Decision Records" as the default display name. On startup, a stored email from-name, passkey display name or default space description that still equals the old default is updated; names an administrator chose are kept
- Decision form placeholders, the app title and description, the landing page, the README and settings copy describe decision records for any team instead of architecture decisions. The README keeps a section on the ADR format and arc42 for software teams
- The login screen and the empty decision list use a neutral document icon
- The Core relationship pack is described as fitting any kind of decision, and the settings tab calls the packs "Relationship Packs"
- Terms of Service and Service Level Agreement pages describe a free plan for teams of up to 25 users in place of the limited preview
- `requirements.txt` pins every installed package to an exact version, including packages that are only installed as dependencies and the `gunicorn` server; the Community image no longer installs anything outside that file
- CI and the release workflow now also start the built Community image against a PostgreSQL container with a `postgresql://` `DATABASE_URL`, and require `/health` to report a connected database, before the release workflow publishes anything
- CI runs the fixture-based backend tests against PostgreSQL as well as SQLite (`TEST_DATABASE_URL`)
- The Enterprise deploy workflow starts the new image against PostgreSQL before it publishes or deploys anything, verifies the database health route after the restart, and restores the previous image automatically when the new one is not healthy
- Startup migration `2.3.0` creates the `inquiries` table and adds four team profile columns to `tenants` (`team_focus`, `team_size`, `team_profile_answered_at`, `team_profile_answered_by_id`) on existing SQLite and PostgreSQL databases. It runs by itself when the new version starts; no manual step is needed
- `/api/contact`, `/api/sponsorship` and `/api/feedback` answer 200 with the usual thank-you message once the message is stored, also when email is not configured or the send fails. They used to answer 503 or 500 and drop the message. They still answer 503 or 500 when the message could be neither stored nor emailed
- Personal data export includes the messages a user sent through the contact, "Get in touch" and feedback forms while signed in. Deleting an account removes the name, email address and message from that person's stored inquiries
- The in-app feedback dialog and the footer contact dialog say above the send button that the message is stored so it can be answered, and the team profile questions in the onboarding dialog and in organization settings carry a "How we handle your data" link. Both point to the Data Processing Addendum page (`/dpa`)
- The in-app feedback entry is called "Help and feedback" and its dialog no longer says a support ticket is created. It says "Ask for help, report a problem or tell us what you think. We read every message and reply by email unless you ask us not to." The consent box reads "You may reply to me by email" and the button "Send message"
- Terms of Service, section 6: says that messages sent to us and the optional organisation details are used to reply and to understand which kinds of teams use Decision Records, and refers to the Data Processing Agreement (linked to `/dpa`) instead of a privacy policy page that does not exist
- The data processing page gives `contact@decisionrecords.org` as its contact address, like the other legal pages
- Inquiries older than 24 months are deleted by the daily retention run, and reported as `purged_inquiries` by `/api/admin/execute-gdpr-tasks`
- `POST /api/admin/execute-gdpr-tasks` is optional now that retention runs by itself. Its authentication and the counts under `results` are unchanged. It follows the same limits as the automatic run, so it can leave a category alone, and its response adds `run_id`, `status`, `held_back` and `errors`. A JSON body `{"categories": [...]}` limits it to chosen categories
- Erasing an expired tenant now also erases its members' accounts (with their passkeys, consents, notification settings and sign-in history), its decisions with history, comments and links, its infrastructure entries, audit log, role and access requests, sign-in, SSO and email configuration, Slack and Teams connections and AI keys. The domain approval is kept without the requester's name and email, and messages its members sent lose their personal fields. Before, only memberships, settings and spaces were removed. A member who also belongs to another tenant is kept
- A soft-deleted tenant is erased only while its status is "deleted". One whose status was changed by hand is listed for review and left alone
- Anonymising an account also clears the decision owner fields that named the person, deletes their notification settings, setup links, pending email verifications and access requests, removes their Slack and Teams links, revokes their AI keys and removes the IP address from their consent records
- Soft-deleted decisions of a soft-deleted tenant are erased with the tenant, not one by one
- Startup migration `2.4.0` creates the `retention_runs` and `retention_erasures` tables on existing SQLite and PostgreSQL databases. It runs by itself when the new version starts
- Upgrading an installation where the cron job was never set up: the first automatic run deletes old login history and old stored messages and holds back overdue accounts, decisions and tenants until a super admin has looked at them. See "Data retention" in `docs/self-hosting.md`. Erasure cannot be undone, so take a database backup first
- Rejecting an access request still sends no email to the requester: the product has no rejection message
- The contact form, the Get in touch (sponsorship) form and the feedback form all send to the Contact Form Email setting, and its default is `contact@decisionrecords.org`, the address the public pages give. Before, the default was `admin@decisionrecords.org` and sponsorship messages always went to `adr-admin@decisionrecords.org`, whatever the setting. A saved Contact Form Email keeps its value
- An administrator whose role is on their membership only (for example a member promoted through a role request) is accepted by the administrator endpoints: users, access requests, sign-in, single sign-on and email settings, and the Slack and Teams settings. These endpoints looked only at an older per-account flag, so such an administrator saw the settings page and every request on it was refused. Anyone the flag admitted is still admitted. Stewards are not admitted by this change
- Startup migration `2.5.0` finishes the anonymisation of accounts deleted by earlier versions: comment author names, API key names, role requests and AI query text. It runs by itself on SQLite and PostgreSQL. Text that was matched by the person's address or name (failed sign-ins recorded by address, the requester of a domain, a name inside an audit entry) cannot be found again for those accounts, because the address and name are gone
- Anonymising an account deletes the role requests the person made and clears the text of their AI queries, keeping when and how the AI features were used

### Fixed
- On PostgreSQL the scheduled GDPR task failed with a foreign key error as soon as an expired tenant had a decision in a space, an audit log entry or a role request, or an expired decision had a relationship to another decision. The request answered 500 and everything after the failing step (tenants, login history) was skipped on every run. Each category now runs on its own and each account, decision and tenant in its own transaction, so one failure is rolled back, recorded and does not stop the rest
- Due dates are compared in UTC whatever time zone the PostgreSQL session uses. Before, on a server not set to UTC, every deadline was shifted by the session's offset, so data could be erased hours early. On such a server retention now also waits the size of the offset plus one hour past each due date, because dates written there are stored shifted
- Restoring a soft-deleted tenant (`POST /api/tenants/<domain>/restore`) always answered 500, because it tried to write an audit log entry without a user. It now restores the tenant and its decisions
- An account whose anonymised flag was empty (rows older than the column) was never picked up for anonymisation
- The cron secret is compared in constant time
- The user limit is now enforced when an account is created by Slack, Google, Microsoft or Teams sign-in, by a tenant's own SSO provider, by the Teams tab sign-in and by an emailed sign-up link. A full tenant refuses the new account with the "User limit reached" error; existing members can still sign in and the first account of a new organization is never refused
- The sign-in page and the access request list show what the user limit is when it stops an account from being added
- The email telling someone they were made a decision owner was never sent, because it failed while building the message
- Loading relationship settings no longer fails for a tenant whose custom relationship class uses the same key as a built-in class added later; the tenant's own class is used
- Community Edition could not initialise its database on a PostgreSQL server without TLS, which is the setup shown in the self-hosting guide: the start-up connection check forced `sslmode=require` whatever `DATABASE_URL` said, and `/health` stayed unhealthy. The check now uses the same connection settings as the rest of the application, so `sslmode` in `DATABASE_URL` decides
- A rate-limited request was answered with 500 "An internal server error occurred" instead of 429, and a request with the wrong HTTP method with 500 instead of 405. HTTP errors now keep their status. API paths answer `{ "error": ... }`, and a 429 says "Too many requests. Please wait a minute and try again." with a `Retry-After` header, which is what the sign-in pages and the contact and feedback forms now show
- `/api/sponsorship` answered 500 when an optional field was sent as JSON `null`, and `/api/feedback` answered 500 for `null` fields and for a body that was not JSON. All three form endpoints now treat missing, `null` and wrong-typed optional fields as not given and answer 400 for an invalid body
- End-to-end tests: the sign-in helpers typed into the server-rendered form before the app was running, lost the text when it started, and timed out on a disabled button. They now fill the form until the app has taken the values
- The first-admin onboarding dialog no longer opens on top of another dialog, such as a decision someone has started writing, and no longer takes the keyboard focus from it. It waits until that dialog is closed. Its buttons stay in view on short windows
- Enterprise Edition: Teams sign-in from the tab (`POST /api/teams/sso/validate`) failed with a server error after the token had been validated, so it never returned a tab token. It now completes
- Enterprise Edition: the Teams account-link redirect keeps its token inside one query parameter
- Signing in through an organisation's own single sign-on provider answered 500 "Authentication failed" on every installation that serves the built frontend, after the account had been created or found. The redirect after sign-in named a page that exists only without a frontend build. The person is now signed in and sent to their organisation. The super admin sign-in form had the same fault
- When an organisation is at its user limit, its own single sign-on provider now sends a newcomer to the sign-in page with the user limit message, like the other sign-in methods, instead of a bare error page
- Tests no longer depend on whether a frontend build exists in the checkout, and one group of tests runs the app with a built frontend, as production does. A test fails when a redirect names a page that exists in only one of the two configurations
- After recovering an account with a new password, the person was treated as still setting up their account for up to 30 minutes: signing in led to the profile page in setup mode instead of the organisation's decisions. Setting a password from a recovery link now ends the setup session, as setting up a passkey already did
- The answer to a validated recovery link named a page, `/<domain>/recover`, that the app does not have. Recovery and first-time setup share the setup page, and the server now names that page for both. The emailed recovery link already pointed there
- End-to-end tests: the helper that creates an account without credentials returned a setup token that was never stored, so the setup page could only be tested in its error state. It returns a working token, and a second test-only helper creates a setup or recovery link for an existing account
- Approving an access request now emails the requester their setup link when email is configured (the system email settings, or the organisation's own). The sign-in page said an email would come, and none was sent. The administrator is still shown the link, with a line saying whether the email was sent. When email is not set up or the send fails, the request is still approved and the administrator is told to pass the link on
- The sign-in page promises an email after an access request only when one can be sent. With email it says the link arrives by email on approval and that the administrator gives it if the email cannot be sent. Without email it says the administrator gives the link. `/api/auth/tenant/<domain>` reports `email_available` and the access request answer reports `approval_email`
- In the setup link dialog, "Send Email" showed the old link after sending, although sending replaces it. The dialog shows the link that works
- Dismissing the first-admin onboarding dialog was refused for an administrator, provisional administrator or steward whose role is on their membership only, so the dialog came back on every visit
- In Community Edition, `GET /api/tenant/ai/config` answered 500 each time organisation settings loaded. It answers with every AI setting off and `available: false`
- Deleting an account left the person's name or email address in the database in places that stored it as text: the author name on each of their comments, audit log details (the name, and the address when it was written in another letter case), failed sign-in attempts recorded by address, the request for the organisation's domain, Slack accounts not yet linked, stored Teams conversations, the names of their API keys, their role requests and the text of their AI queries. Anonymising an account now clears all of them. Comments stay and are attributed to "Former Member"
- A test searches every text, JSON and binary column of every table for the person after an anonymisation, and fails when a model gains a text column without a rule saying what anonymisation does with it (`retention.ACCOUNT_TEXT_RULES`)
- The personal data export now contains what the published text says it does. It had no comments and no consent records. It adds the person's own comments, their consent records, the content of the decisions they wrote and the decisions they own, the changes they made to decisions, passkey names and dates, notification settings, role requests and access requests they made, team profile answers they gave, API key names and dates, their AI queries, linked Slack and Teams accounts and their account deletion status. Existing sections keep their names and fields. Nothing about another person is included, and no password hash, passkey key, API key, key hash or sign-in link
- A test fails when a model gains a column that points at a person without a rule saying whether those rows belong in the export (`data_export.EXPORT_RULES`)
- In Community Edition the other AI endpoints (`/api/user/ai/access`, which the profile page asks on every visit, and the AI preferences, API key, statistics and log endpoints) also answered 500. The profile check answers `available: false`; the others answer 404 "AI features are not available in this edition"
- Tests: a data retention thread started by one scheduler test was never stopped and, a minute later and every minute after, ran retention queries against the shared PostgreSQL test database while other tests dropped their tables, which could end in a deadlock in an unrelated test. Every thread the scheduler starts can now be stopped, the scheduler cannot start inside a pytest run however the app is loaded, and a test that leaves a retention thread running fails itself

### Security
- Enterprise Edition: Teams tab provisioning (`POST /api/teams/tab/provision`) requires a validated Teams sign-in token, sent as `Authorization: Bearer <token>`. The user and the organisation are taken from the token's claims; the request body is no longer read. A request without a valid token is answered with 401 and creates nothing
- Enterprise Edition: a Teams sign-in token is accepted only when it was issued for this installation's Teams app (the application ID or its Application ID URI on the configured host), by the Microsoft tenant named in the token, and is within its validity period. The account is identified by the token's object ID, tenant ID and sign-in name; an email claim counts only when Microsoft marks its domain as verified
- Enterprise Edition: an organisation that has connected Teams accepts Teams tab sign-ins only from the Microsoft 365 tenant it connected
- Enterprise Edition: a Teams tab token is accepted only while its account exists and belongs to the organisation the token was issued for. Tab requests for a decision outside that organisation, or for a deleted decision, are answered with 404

## [2.1.1] - 2026-11-21

### Security
- Passkey registration now requires proof of account control: a signed-in session for the same account, or a valid setup or recovery link. Anonymous registration can only create the first account of a new organisation
- Account setup links for access requests are delivered only by email to the requester or shown to the administrator who approves the request; they are never returned in the response to the request
- Sign-in with Slack, Google, Microsoft and Teams only redirects to same-site paths afterwards

### Fixed
- Community Docker image failed at startup with `ModuleNotFoundError: No module named 'decision_relationships'` because the module was not copied into the image. `Dockerfile.community` now ships every root Python module
- Saving SMTP settings in Community Edition returned a 500 error because the encryption key lookup required a private Enterprise module. The key is now read from `SMTP_ENCRYPTION_KEY`
- `python run_local.py` crashed in a checkout without the private `ee/` modules. It now runs Community Edition when they are absent
- Release notes, README and CONTRIBUTING documented build and run commands that only worked with the private `ee/` modules or a full source checkout
- A freshly built image could not connect to PostgreSQL (`ImportError: no pq wrapper available`): unpinned SQLAlchemy resolved to 2.1, which selects the psycopg 3 driver for `postgresql://` URLs. SQLAlchemy and the PostgreSQL drivers are now pinned
- Sessions created by Teams sign-in, by setting a password from a setup link and by registering a first passkey from a setup link were cleared on the next request
- Signing in once with Slack, Google or Microsoft no longer disables passkey sign-in for an account that has a password or passkey
- First-time Teams sign-in for a new account returned a 500 error
- Decision forms no longer lose unsaved input: Esc, a backdrop click, the X and Cancel buttons all ask before discarding changes (including owner, spaces and relationships), and the full-page form asks before navigating away or unloading the page
- Any tenant member can now pick a Decision Owner; the picker uses a new tenant-scoped `GET /api/tenant/members` endpoint that returns only member ids and display names
- The delete confirmation now describes what actually happens: the decision is hidden immediately and permanently erased after 30 days, with no restore option in the app
- The contact form now sends its message: `POST /api/contact` emails the configured Contact Form Email address, and the footer shows an error and keeps the text when sending fails

### Changed
- CI and the release workflow now start the built Community image and require it to answer `/api/health` before the release workflow publishes anything
- New `scripts/check_ce_image_modules.py` check fails when a module imported by `app.py` is not shipped by `Dockerfile.community`
- In organisations that enforce single sign-on, passkey sign-in is refused for every account
- Without system email configured, an access request always waits for an administrator, who is shown the setup link to pass on

## [2.1.0] - 2026-08-09

### Added
- Configurable decision relationship packs in Community Edition, including default relationship classes for engineering, product, operations, security, and governance workflows
- ADR supersede flows that let authors mark an existing decision as overridden directly from the create and edit UI
- Relationship-aware decision detail and list views so linked, superseded, and superseding ADRs are visible without leaving the record
- MCP decision relationship tools for listing, linking, and superseding decisions programmatically

### Changed
- Shared-core decision APIs now persist relationship metadata and update decision status consistently when a supersede link is created
- Tenant settings can now store relationship pack selection and custom relationship classes for organization-specific workflows

## [2.0.28] - 2026-03-03

### Added
- GDPR Art. 17: Account deletion with 7-day grace period and anonymisation
- GDPR Art. 20: One-click personal data export (JSON)
- GDPR Art. 7: Consent management (analytics, AI processing, email notifications)
- Cookie consent banner with PostHog conditional loading
- Automated GDPR task execution endpoint (scheduled anonymisation, history cleanup, expired record purge)
- UserConsent model and automatic Community Edition database migration for consent tables
- Breach notification procedure documentation
- Data Protection Impact Assessments (AI/LLM, Analytics, Integrations)
- Sub-processor list documentation
- GDPR backend test suite (67 tests)
- GDPR E2E test suite (11 tests)

## [2.0.27]

### Added
- Open source release under BSL 1.1 license
- Community Edition with core ADR functionality
- Docker support for self-hosting
- Self-hosting documentation

### Changed
- Restructured codebase for open core model
- Enterprise features moved to separate private repository

## [1.15.0] - 2026-01-09

### Added
- Initial open source release
- Architecture Decision Records (ADR) management
- Multi-tenant support
- WebAuthn/Passkey authentication
- Generic OIDC SSO integration
- Role-based access control (Governance model)
- Spaces for organizing decisions
- Audit logging
- Email notifications
- IT Infrastructure mapping
- Docker Compose for easy self-hosting
- SQLite support for simple deployments
- PostgreSQL support for production deployments

### Security
- CSRF protection
- Input sanitization
- Rate limiting ready

---

## Version History Format

Each release includes:

### Added
New features and capabilities

### Changed
Changes to existing functionality

### Deprecated
Features that will be removed in future versions

### Removed
Features that have been removed

### Fixed
Bug fixes

### Security
Security-related changes and fixes

---

[Unreleased]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.3.1...HEAD
[2.3.1]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.1.1...v2.2.0
[2.1.1]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.0.28...v2.1.0
[2.0.28]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v2.0.27...v2.0.28
[2.0.27]: https://github.com/DecisionRecordsORG/DecisionRecords/compare/v1.15.0...v2.0.27
[1.15.0]: https://github.com/DecisionRecordsORG/DecisionRecords/releases/tag/v1.15.0
