# Emails

Every email the app sends: what triggers it, who receives it, which email settings send it, and how to change or add one. Every statement here was checked against the code on 2026-12-17. File and function names are given so you can follow a call yourself.

All email HTML is built in `notifications.py` and sent by `notifications.send_email()`, over plain SMTP. The sign-up emails are built there too, but `signup_emails.py` decides when to send them.

## Email settings

There are two kinds of email settings, both rows of `EmailConfig`:

- **System email settings**: the row with `domain='system'`, set by the super admin (`/superadmin/email`). Its username and password are read from the secret store (`smtp_username`/`smtp_password` stored as `from-keyvault`). The Community Edition has no secret store: there they are `SMTP_USERNAME` and `SMTP_PASSWORD` from the environment (`notifications._secret_store_smtp_credentials`).
- **An organisation's own settings**: a row with the organisation's domain, set by an organisation administrator. The password is stored encrypted.

Two rules decide which one an email uses:

- **System mail** (every email that is not about a decision: verification, set-up and recovery links, access-request mail, the welcome and sign-up notices, contact, feedback and sponsorship messages, the super admin's test email) goes out with the system settings only: `notifications.system_email_config()`. An organisation's own settings never send another organisation's mail, and with two or more organisations on the installation they send no system mail at all. One exception: on an installation with **exactly one organisation** (one tenant not deleted) and no enabled system settings, that organisation's own enabled settings send the system mail, so a self-hosted single-organisation install works with only its organisation's settings. Without system settings (and outside that exception) a system email is not sent, the request does not fail, and `System email is not set up: the <kind> email was not sent` is logged, without addresses. The super admin's email page (`/superadmin/email`) then says so, from `GET /api/admin/email/system/status` (`system_mail_sent`, `source`: `system`, `organisation` or none, `organisation_count`).
- **Decision mail** (new decision, edited, status changed, owner assigned) goes out with the decision's organisation's own settings, then the system settings.

"Then" means a fallback: the first one that exists and is enabled is used.

## Every email

| Email | Subject | Received by | Triggered by | Builder | Sender | Email settings |
|---|---|---|---|---|---|---|
| New decision | `NFC-014 recorded: <title>`, or `New decision: <title>` without a number | Members who want new decisions (on unless they turned it off; see [Who gets decision emails](#who-gets-decision-emails)), not the creator | A decision is created. Web: `POST /api/decisions` (`app.py:api_create_decision`). Enterprise: Teams, Slack, MCP and the AI REST API through `notifications.notify_decision_event(..., 'created')` | `build_decision_email(kind='created')` | `notify_subscribers_new_decision` | Organisation's own, then system |
| Decision edited | `NFC-014 edited: <title>`, or `Decision edited: <title>` | Members who ticked edits (`notify_on_update`, off unless they turned it on), not the editor | A web save that changed the title or one of the three text sections: `PUT /api/decisions/<id>` (`app.py:api_update_decision`). Not sent for a save that changed only the owner, the type, the spaces or the links. No other channel edits text | `build_decision_email(kind='edited')` | `notify_subscribers_decision_updated(status_changed=False)` | Organisation's own, then system |
| Status changed | `NFC-014 now accepted: <title>`, or `Decision now accepted: <title>` | Members who want status changes (`notify_on_status_change`, on unless they turned it off) or ticked edits, not the person in `updated_by` | Any status change: a status change, a decision superseded or un-superseded, the superseding decision deleted. Every channel; see [Status changed](#status-changed-superseded-or-unlinked) | `build_decision_email(kind='status_changed')` | `notify_subscribers_decision_updated(status_changed=True)` | Organisation's own, then system |
| Owner assigned | `NFC-014 assigned to you: <title>`, or `Assigned to you: <title>` | The new owner, by account or by address alone, never the person who made the change | An owner named when a decision is created (web, Slack's owner picker, the Teams bot's People Picker) or changed on `PUT /api/decisions/<id>`: `decision_lifecycle` queues it, `notifications.notify_owner_changes` sends it after the commit. See [Owner assigned](#owner-assigned) | `build_owner_email` | `notify_owner_changes` → `notify_decision_owner` | Organisation's own, then system |
| Set-up link | `Set up your Decision Records account` | The account holder | An administrator: `POST /api/admin/users/<id>/send-setup-email` (`api_send_setup_email`). The person: `POST /api/auth/request-setup-link` (`api_request_setup_link`) | `_link_email` | `send_setup_token_email` | System mail (see [Email settings](#email-settings)) |
| Account set-up link | `Finish setting up your Decision Records account` | Someone whose access request was approved | Approved automatically: `POST /api/auth/access-request` (`api_submit_access_request`). Approved by an administrator: `POST /api/admin/access-requests/<id>/approve` (`api_approve_access_request` → `email_setup_link_after_approval`) | `_link_email` | `send_account_setup_email` | System mail (`app.py:system_email_configured`) |
| Account recovery | `Reset how you sign in to Decision Records` | The account holder | `POST /api/auth/request-recovery` (`api_request_account_recovery`) | `_link_email` | `send_account_recovery_email` | System mail |
| Email verification | `Verify your email - Decision Records`, or `Verify your email to request access - Decision Records` | The address being verified | `POST /api/auth/send-verification`, `POST /api/auth/resend-verification` → `app.py:send_verification_email` | `build_verification_email` | `send_email` | System mail |
| Welcome | `Welcome to Decision Records` | The person, once | Their first web sign-in: `auth.start_user_session` → `signup_emails.welcome_on_sign_in` | `build_welcome_email` | `signup_emails.send_welcome_if_due` | System mail |
| Sign-up notice | `New organisation: <domain> (first user <name>)` or `New member of <domain>: <name>` | The super admin notification address (`SystemConfig` `super_admin_notification_email`) | Every place that creates an account calls `signup_emails.account_created(user, channel)` | `build_signup_notification_email` | `signup_emails.send_signup_notification` | System mail |
| Feedback | `[Decision Records] New Feedback from <name>` | The Contact Form Email setting (`SystemConfig` `support_email`, default `contact@decisionrecords.org`) | `POST /api/feedback` (`_api_submit_feedback_impl`) | `_operator_message` | `send_feedback_email` | System mail (`app.py:_deliver_inquiry`) |
| Contact form | `[Decision Records] Contact form message from <name>` | The Contact Form Email setting | `POST /api/contact` (`_api_submit_contact_impl`) | `_operator_message` | `send_contact_email` | As feedback |
| Sponsorship inquiry | `[Decision Records] Sponsorship Inquiry from <organisation>` | The Contact Form Email setting | `POST /api/sponsorship` (`_api_submit_sponsorship_impl`) | `_operator_message` | `send_sponsorship_inquiry_email` | As feedback |
| Test email, organisation | `Decision Records - Test Email` | The administrator (a super admin names the address and the domain) | `POST /api/admin/email/test` (`api_test_email`) | `build_test_email` | `send_email` | That organisation's own (`send_email` refuses it when it is switched off) |
| Test email, system | `Decision Records - Test Email` | The super admin notification address | `POST /api/admin/email/system/test` (`api_test_system_email`) | `build_test_email` | `send_email` | The system settings row only, without the single-organisation exception (`send_email` refuses it when it is switched off) |

There is no separate "support" email: the "Can't sign in? Get help" link opens the page set in `SUPPORT_URL` or the Help link setting, and sends nothing.

## The flows

Unless a section says otherwise, the email is sent **inline**: in the request, after the database commit, before the response, one SMTP connection per recipient, each with a 15-second timeout (`SMTP_TIMEOUT_SECONDS`). A failed send is logged and never fails the request.

The emails about a decision (new, edited, status changed and owner assigned) are the exception. Their recipients and content are worked out by the caller, after the commit, and handed over as **one batch per event** to `notifications.deliver_decision_emails`, which reads the login (in the caller's thread) and queues the batch. Handing over never waits for the mail server, in a request or not. The owner email is a batch of one.

How a batch is sent (`notifications.send_batch`, `DecisionMailer`):

- **One sending thread per process** (`decision-email-sender`, started on first use, and again in each forked gunicorn worker) takes batches from a bounded queue (`DECISION_EMAIL_QUEUE_SIZE`, 50), one at a time. When the queue is full the new batch is dropped and `Decision emails dropped: ...; N not sent` is logged; a request is never blocked.
- **One SMTP connection per batch**: connect, STARTTLS and sign in once, then every message on that connection.
- If connecting or signing in fails, the batch stops at once (`Decision emails not sent: could not connect or sign in ...; N not sent`).
- A message the server refuses for good is skipped and the others are still sent: a 5xx for the recipient (`SMTPRecipientsRefused`) or for the message (`SMTPDataError`).
- A refusal of the session stops the batch, and the rest is logged as not sent (`Decision emails stopped: the mail server refused the session (<error> <code>); ...`): the sender refused (`SMTPSenderRefused`), 421 (the server is closing the connection), or any 4xx, such as a rate limit (450 to 452). Every further message would be refused too, and carrying on would make a rate limit worse. There is no retry.
- The connection is closed however the batch ends (a `try`/`finally`), and a connection that dropped is closed before the one reconnect.
- If the server drops the connection mid-batch, it is reopened once and the message retried; a second drop, or a failed reconnect, stops the batch.
- A batch stops after `DECISION_EMAIL_BATCH_SECONDS` (60) seconds; what is left is not sent and that is logged. A single step can still take up to the 15-second socket timeout, so a batch can run a little past the budget.
- The log gives counts only (`Decision emails: 12 of 12 sent`), never addresses.

Callers must hand a batch over only after the change is committed: once queued, it is sent even if the request then fails.

### Decision recorded

- Web: `app.py:api_create_decision` → `decision_lifecycle.create_decision` → commit → `notifications.notify_subscribers_new_decision` → `build_decision_email` → one batch through `deliver_decision_emails`. The same request then emails the owner (`notify_owner_changes`; see [Owner assigned](#owner-assigned)), posts to Slack (Enterprise, when Slack is connected) and sends `_notify_web_status_changes()` for any decision a supersedes link on the new decision changed.
- Teams tab (Enterprise): `app.py:teams_tab_create_decision` → commit → `notifications.notify_decision_event(db, decision, 'created', channel='teams')`.
- Teams bot (Enterprise): `ee/backend/teams/teams_service.py:_create_decision_from_button` and `_create_decision_from_form` → `notify_decision_event(..., 'created', channel='teams')`.
- Slack (Enterprise): `ee/backend/slack/slack_service.py:_create_decision_from_modal` → `notify_decision_event(..., 'created', channel='slack')`. The Slack post is the modal's own; `notify_decision_event` does not post again for the Slack channel.
- MCP (Enterprise): `ee/backend/ai/mcp/server.py:_create_decision` → `notify_decision_event(..., 'created', channel='mcp')`, then `notify_status_changes` for decisions it superseded.
- AI REST API (Enterprise): `ee/backend/ai/api/routes.py:api_ai_create_decision` (`POST /api/ai/decisions`) → `notify_decision_event(..., 'created', channel='api')`.

`notify_decision_event` picks the organisation's own settings, then system ones (`decision_email_config`), emails subscribers, emails the new owner of a decision created with one (`notify_owner_changes`), then posts to Slack when Slack is enabled and the channel is not Slack. It never raises.

A decision created without naming a space goes into the organisation's default space, in every channel (`decision_lifecycle.create_decision`, `in_default_space`). Slack and the AI REST API cannot name a space, so their decisions are always in the default space. The MCP server must name one: since 2026-12-18 `create_decision` requires `space_id` and the decision goes in that space only (`create_decision(space_ids=[...])`). The web app keeps the spaces the request names (`space_ids`; an empty list, which the form sends when a person clears the spaces, is no space) and uses the default space only when the request has no `space_ids`. The Teams tab and the Teams bot keep the space chosen, else the default space; the tab leaves a decision in no space when the `space_id` it is sent is not one of the organisation's spaces, as before.

Without email settings: nothing is sent and nothing is logged for subscribers.

### Decision edited

- Web only: `app.py:api_update_decision` → `decision_lifecycle.edit_decision` → commit → `notify_subscribers_decision_updated(db, decision, email_config, change_reason, status_changed)`. Editing cannot change the status (the route refuses a different status with `use_status_route`), so `status_changed` is false here and the email is the "edited" one.
- The call is made only when the save changed the title or one of the three text sections (`text_changed` in the route). A save that changed only the owner, the type, the spaces or the relationships sends no "edited" email; a new owner still gets the owner email, and a supersedes link that moved a status still sends the status email.

Without email settings: nothing is sent.

### Status changed, superseded or unlinked

`decision_lifecycle` queues every status change made in a transaction (`_queue_status_change`). After the commit the caller takes the queue (`decision_lifecycle.take_status_changes()`) and sends one email per decision whose status differs from where it started. A change undone in the same transaction sends nothing.

- Web status change: `app.py:api_change_decision_status` (`POST /api/decisions/<id>/status`) → `decision_lifecycle.change_status` → commit → `app.py:_notify_web_status_changes` → `_notify_web_status_change` → `notify_subscribers_decision_updated(..., note, True)`, then the Slack post (Enterprise).
- Web supersede or unlink through relationships: `api_create_decision` and `api_update_decision` → `sync_decision_relationships` → commit → `_notify_web_status_changes`.
- Web undo supersede: `app.py:api_undo_supersede` (`POST /api/decisions/<id>/undo-supersede`) → `decision_lifecycle.remove_relationship` → commit → `_notify_web_status_changes`.
- Web delete of a superseding decision: `app.py:api_delete_decision` → `decision_lifecycle.delete_decision` (restores the decisions it superseded) → commit → `_notify_web_status_changes`.
- Slack (Enterprise): `slack_service.py:_change_status_from_modal` → `ee/backend/ai/decision_status.py:change_decision_status(notify_slack=False, channel='slack')` → commit → `notifications.notify_status_changes(db, channel='slack')` → `notify_decision_event(..., 'status_changed')`. The email goes out; the Slack post comes from the modal's own code.
- Teams bot (Enterprise): `teams_service.py:_change_status_from_form` → `change_decision_status(channel='teams')` → `notify_status_changes(db, channel=None)` → `notify_decision_event`.
- MCP (Enterprise): `mcp/server.py:_update_decision_status` → `change_decision_status`; `_link_decisions` (supersede) and `_unlink_decisions` → `notify_status_changes(db, channel='mcp')`.
- AI REST API (Enterprise): `api/routes.py:api_ai_update_decision_status` (`PUT /api/ai/decisions/<id>/status`) → `change_decision_status`.

The email names the person and time from the decision's latest `DecisionHistory` entry with a new status (`notifications._latest_status_entry`). It does not use `decision.updated_by`, which a supersede leaves at the decision's last editor. With no person known, the email's first line reads "NFC-014 is now Superseded". The note given for the change is shown as a quotation.

Without email settings: nothing is sent.

### Owner assigned

`decision_lifecycle` queues every change of owner on the session, as it queues status changes: `create_decision` when the new decision has an owner, and `set_owner` when the web edit changes it. After the commit the caller hands the queue to `notifications.notify_owner_changes(db)`, which sends at most one email per decision: to the owner the decision has now, through `notify_decision_owner` → `build_owner_email` → `deliver_decision_emails`. A rollback empties the queue.

- Web create: `app.py:api_create_decision` → commit → `notify_owner_changes`.
- Web edit: `app.py:api_update_decision` → `decision_lifecycle.set_owner` → commit → `notify_owner_changes`.
- Slack (owner picker), the Teams bot (People Picker), the Teams tab, the MCP server and the AI REST API: `notify_decision_event(..., 'created')` calls `notify_owner_changes`. The Teams bot and the tab make the creator the owner when nobody else is chosen, and the creator is never emailed. The MCP server and the AI REST API cannot name an owner, so they send none.

Not sent:

- to the person who made the change: naming yourself, as a member or by your own address in any letter case, sends nothing (it used to send an "assigned to you" email when you typed your own address on a save);
- when the owner's address is the one the decision had before the change (a save that keeps the owner, a change of letter case, or a change undone in the same transaction);
- to an owner whose account has "Email notifications" switched off, is anonymised, deleted or waiting for deletion, or is a Teams placeholder address;
- for a decision deleted before the email is sent;
- outside the web app, to an owner who is not a member of the decision's organisation. Slack's owner picker records a person without an account in the organisation (in a Slack Connect channel, someone at another company) by the address on their Slack profile; they stay the owner but are not emailed, so the decision's title, type and status do not leave the organisation. The Teams bot's People Picker names accounts only, and an account without a membership is not emailed either. `decision_lifecycle` records the channel of each owner change (`OwnerChange.channel`) and `notify_owner_changes` applies the rule.

In the web app an owner named by address is emailed: the person typed that address on purpose. It has no account and no switch; the footer then says someone at the organisation named them. Whether to send at all (the person who made the change, the address before the change, the channel rule) is decided only in `notify_owner_changes`; `notify_decision_owner` checks the recipient's account (switch, anonymised, deleted, placeholder). The email names the person who made the change ("Priya Raman made you the owner of NFC-014").

Without email settings: not sent; a warning is logged.

### Access request, set-up, verification and recovery links

- **Access request, approved automatically**: `api_submit_access_request` creates the account and calls `send_account_setup_email` with the system mail settings. When there are none, the request waits for an administrator instead.
- **Access request, approved by an administrator**: `api_approve_access_request` → `email_setup_link_after_approval` → `send_account_setup_email`, with the system mail settings. Without them, or when the send fails, the administrator is shown the link and asked to pass it on. `GET /api/auth/tenant/<domain>` reports the same as `email_available`, and the requester is told in advance whether the link will come by email.
- **Set-up link sent by an administrator**: `api_send_setup_email` → `send_setup_token_email`. Without system settings the route answers 400 with `code: system_email_not_configured` and "Email is not set up for sign-in links on this installation, so no email was sent. Copy the set-up link and give it to the person yourself." (the dialog shows the link to copy).
- **Set-up link asked for by the person**: `api_request_setup_link` → `send_setup_token_email`. Without settings it answers with the same success message as when it sends (so the response does not reveal whether an account exists), and logs a warning.
- **Recovery**: `api_request_account_recovery` → `send_account_recovery_email`. The link lasts `SetupToken.RECOVERY_VALIDITY_HOURS`. Without settings it answers with the same success message and logs a warning.
- **Verification**: `api_send_verification` and `api_resend_verification` → `app.py:send_verification_email` → `build_verification_email` → `send_email`. Without system settings the verification record is kept; send-verification answers "Verification created but email could not be sent. Please contact an administrator.", and resend-verification gives its usual answer, which does not say whether a verification exists.

These emails are not covered by the profile's "Email notifications" switch.

### Welcome and operator sign-up notice

Both are sent **after the response** (`signup_emails._after_response`, through `response.call_on_close`), only with the system settings, and never raise into the request. Outside a request (a script or a test) they are sent at once. See the module docstring of `signup_emails.py` for the full rules.

- **Welcome**: `auth.start_user_session` → `signup_emails.welcome_on_sign_in` → after the response `send_welcome_if_due` → `build_welcome_email` → `send_email`. It is sent once per person (`users.welcome_email_sent_at`, claimed with a conditional UPDATE), only to a proven address, only to accounts created after migration `2.11.0` and less than 30 days old. Without system settings it is not sent and stays due.
- **Sign-up notice**: every account-creating path calls `signup_emails.account_created(user, channel)`:
  - in `app.py`: SSO, Slack and Google sign-in, direct and email sign-up, access requests (automatic and approved), and the set-up wizard
  - `microsoft_identity.py`: Microsoft and Teams sign-in
  - `webauthn_auth.py`: passkey registration
  - `ee/backend/teams/teams_service.py`: the Teams bot (Enterprise)

  The chain is then: after the response → `send_signup_notification` → `build_signup_notification_email` → `send_email`. It is not sent when "Email me when someone signs up" is off (`signup_notifications_enabled`), when there is no notification address or no system settings, or above 30 new accounts in the last hour.

### Contact, feedback and sponsorship messages

`POST /api/contact`, `/api/feedback` and `/api/sponsorship` store the message as an `Inquiry` first (`app.py:_store_inquiry`). Then `app.py:_deliver_inquiry` sends it inline with the system mail settings, to the Contact Form Email address.

Without settings, or when the send fails, the visitor still gets 200 and the super admin sees the message as "Not emailed" under Super Admin > Inquiries. The request fails (503, or 500) only when the message was neither stored nor emailed.

### Super admin and administrator test emails

`api_test_system_email` sends to the super admin notification address with the system settings row (it tests that row, so the single-organisation exception does not apply). `api_test_email` sends to the administrator's own address with the organisation's settings; a super admin passes the domain and the address. Both are inline and answer 404 when the settings do not exist; the system test answers 400 when no notification address is set.

## Who gets decision emails

The recipients of the new, edited and status-changed emails are chosen in `notify_subscribers_new_decision` and `notify_subscribers_decision_updated`:

1. **Members of the decision's organisation**: people with a membership (`tenant_memberships`) of the organisation the decision belongs to (`decision.tenant_id`, or for an older decision without one, the organisation of its domain), whatever the domain of their address. Someone whose membership was removed gets nothing; a person whose access request is still waiting has no account. Every path that admits a person makes them a member in the same commit as the account (`governance.ensure_own_organisation_membership`): an access request approved by an administrator or automatically, the organisation's own SSO (OIDC) sign-in, email sign-up for an address that already has an account, the Teams bot for a person it already knew; Google, Slack and Microsoft sign-in and email sign-up already did. Password and passkey sign-in, a set-up link (password or first passkey), passkey registration and direct sign-up add a missing one after their own commit, never failing the sign-in. These paths and the migration leave out the same accounts: anonymised, deleted, waiting for deletion (they get it at their next sign-in after cancelling), Teams placeholders. A domain is matched exactly first, otherwise trimmed of spaces and in lower case if exactly one organisation matches. Migration `2.14.0` gave the accounts that had none an ordinary membership (not anonymised, deleted, waiting for deletion or a Teams placeholder, and only where the domain, compared trimmed and in lower case, is that of exactly one organisation), so people admitted that way before 2026-12-17 keep receiving these emails. What else changes for a person who gains a membership: API keys work for keys they create from now on (older keys never worked and were revoked); Slack links them by email; they can request a steward or admin role; their profile shows a role; an "AI Processing off" choice is kept; member counts go up, and a very new organisation may reach "mature" sooner. Not anonymised (`is_anonymized`), deleted (`deleted_at`) or waiting for deletion (`deletion_requested_at`), and not a Microsoft Teams placeholder account (an address ending in `models.PLACEHOLDER_EMAIL_SUFFIX`, `@placeholder.local`). Whether the address was verified does not matter. Members of another organisation never are included. Until 2026-12-17 recipients were the accounts whose `User.sso_domain` was the decision's domain, so a member with another domain got nothing.
2. **Who want this email by their Notification preferences** (`notifications._decision_recipients`, `Subscription.wants`):
   - `notify_on_create`: new decision. Default **on**.
   - `notify_on_update`: edited, and also status changed. Default **off**.
   - `notify_on_status_change`: status changed. Default **on**.

   The defaults are `Subscription.DEFAULTS`. A person who never saved Notification preferences has no `Subscription` row and gets the defaults, and `GET /api/user/subscription` shows them the same defaults. Saving the preferences (`PUT /api/user/subscription`) creates the row, and from then on the row decides. So every member of an organisation gets the new-decision and status-change emails until they untick them.
3. **Whose space choice covers the decision** (`Subscription.space_matches`, part of the same query). Under the three switches on the profile, a person chooses "All spaces" or "Only the spaces I choose":
   - **All spaces** (`subscriptions.space_scope` `'all'`, the default; a person without a row, and a row saved before migration `2.13.0` with `space_scope` NULL, have it too): every decision of the organisation, in any space, in spaces created later, and in no space.
   - **Only the spaces I choose** (`'selected'`, the spaces in `subscription_spaces`): only a decision linked (`decision_spaces`) to at least one of the chosen spaces that is a space of the decision's organisation (`Subscription.space_matches(decision_id, tenant_id)`). A decision in no space does not reach them. The query gives one row per person (a membership is unique per person and organisation), so a decision in several chosen spaces is still one email.
   - **A member of two organisations** has one set of preferences (`subscriptions` is one row per person): the three switches apply to both organisations. Spaces can be chosen only in the organisation of their sign-in domain (`PUT /api/user/subscription` refuses others). With "Only the spaces I choose", they hear only about decisions of that organisation in those spaces, and nothing about the other organisation's decisions; a space of one organisation never lets another organisation's decision through, even through a stray link. With "All spaces" they hear about both.
   - The decision's spaces are read when the email is sent, so after a move the next event follows the decision's new spaces. Moving a decision between spaces sends no email of its own.
   - A deleted space is removed from every choice (the ORM cascade on `Space.subscription_links`, and `ON DELETE CASCADE` where the database enforces foreign keys). Someone whose chosen spaces have all been deleted gets **no** decision emails, not all of them; the profile tells them so (`spaces_no_longer_exist` in `GET /api/user/subscription`) and shows nothing ticked.
   - Since 2026-12-17 a decision created without naming a space is in the organisation's default space (see [Decision recorded](#decision-recorded)), so decisions from Slack and the AI REST API reach people who chose the default space. Decisions from the MCP server go in the space the client named (since 2026-12-18), and reach the people who chose that space. Decisions created before that through those channels were not moved: they are still in no space and reach only "All spaces" people, until someone adds them to a space on the web.
   - Saving: `PUT /api/user/subscription` with `space_scope` and, for `'selected'`, `space_ids` (a non-empty list of whole numbers). The list replaces the saved one. An id that is not a space of the person's own organisation, an empty list or anything that is not a list of ids is refused with 400 and nothing is saved. A list of more than 500 ids is refused for its length before it is read. A save without `space_scope` or `space_ids` leaves the choice as it is. Two saves at the same moment (a switch and a space choice, or two quick ticks) can both try to create the person's row or the same link: the route (`_save_subscription`, with the person's row locked `FOR UPDATE` on PostgreSQL) rolls the loser back and applies its change once more on top of the winner's; if that fails as well it answers 409 with "Reload the page and try again". The response (and `GET`) adds `space_scope`, `space_ids` (the chosen spaces that still exist in the person's organisation) and `spaces_no_longer_exist` to the existing fields.
   - The profile hides the Spaces part when the organisation has only its default space, unless the person already chose spaces (so they can see why they get nothing). With "Only the spaces I choose" and nothing ticked, nothing is saved and the page says what still applies ("You still get emails about Finance until you tick another space or choose all spaces.", or every space when the saved choice is all spaces). The controls stay usable while a save is on its way; a further change is sent when that save is answered.
4. **Whose profile "Email notifications" switch is on**: `notifications.without_notifications_switched_off`, the `email_notifications` consent. It defaults to on. Off stops every decision email, whatever the preferences say.
5. **Not the person who made the change**: the creator for a new decision, `decision.updated_by_id` for an edit or status change.

The same rule applies in every channel: the web app calls these functions directly, and Teams, Slack, the MCP server and the AI REST API call them through `notify_decision_event`. One query chooses every recipient of an event.

The owner email has its own rule; see [Owner assigned](#owner-assigned). Account, sign-up and form emails ignore subscriptions and the switch.

The footer of a decision email names why this person received it and links to Notification preferences on their profile, where the event switches and the space choice are. It does not name the space. A person who subscribed to edits only, and gets a status-change email because of it, is told they chose to hear about edits.

## The shared layout

Every email is one call to `notifications.render_email(heading=..., body_html=..., preheader=..., footer_html=...)`. It returns a complete HTML document:

- `lang="en-GB"`, `color-scheme` and `supported-color-schemes` meta tags, and a viewport tag.
- A hidden preheader (the inbox preview line), padded so the start of the body does not show after it.
- A grey page with a white card, a maximum of 600 px wide, and the "Decision Records" wordmark in text above it. The heading is the card's only `<h1>`.
- Fine print under the card (`footer_html`).
- A `<style>` block in the head with phone rules (narrower padding, full-width button) and dark-mode rules (`prefers-color-scheme: dark`, and `[data-ogsc]` for Outlook.com). Inline styles carry the light design on their own, so a client that drops the block still shows a readable email.

The building blocks:

| Helper | What it makes |
|---|---|
| `_p(html, muted=, size=)` | A paragraph |
| `_button(url, label)` | The main action: a link on a filled table cell, which works in every client |
| `_address_fallback(url)` | "If the button does not open…" with the address in full |
| `_link(url, label)` | An inline link |
| `_quote(html, label=)` | Words a person wrote (a note, a message), with a gold rule |
| `_details(rows)` | Label and value rows; a value `(text, url)` becomes a link |
| `_status_chip(status)` | The status word on its colour (`STATUS_CHIP_COLOURS`) |
| `_rule()` | A divider |
| `build_decision_email(decision, kind, note=, reason=)` | A whole subscriber email about a decision, with its `DecisionEvent` |

### Rules

- **Escape every value a person or another system supplied.** Use `_h(value)` for stored or typed text: it removes tags and escapes the rest. Use `_url(value)` for an address. Text that has already been through `_plain()` is escaped with `_e()` (or `_multiline()` to keep line breaks), not `_h()` again: `_h` would remove a `<b>` that the person typed as text. `render_email` treats `heading` and `preheader` as plain text and escapes them itself.
- **Keep the plain-text part.** Every email returns or sends `(subject, html, text)`, and the text part carries the same facts as the HTML part. Plain text is not escaped; decision text in it goes through `_plain()`, so markup is removed there too.
- **Load nothing from elsewhere.** No `<img>`, web fonts, external style sheets, `url(...)`, scripts or `http://` addresses. The tests check this for every email.
- **Show the decision's type** where it has one: `DecisionEvent.type_text`, the stored text the organisation's template gave it (as the web app shows it, a type kept from an earlier template too). The HTML part shows "Type: <type>" beside the decision's number, above the title; the text part has a "Type: <type>" line under "Status:"; the inbox preview ends with it. A decision without a type shows neither. Every decision email (new, edited, status changed, owner assigned) does this through `_decision_card_html` and `DecisionEvent.facts_lines`.
- **Use the organisation's template headings** for a decision's three text sections: `notifications.section_labels(decision)` reads `TenantSettings.decision_template_id` and `decision_templates.get_template()`. Do not write "Context", "Decision" or "Consequences".
- **Put the id first in subjects** (`NFC-014 edited: <title>`), and keep subjects on one line (`_header_text`).
- **Keep decision emails short.** `preview_text()` shows the first `SECTION_PREVIEW_CHARS` (600) characters of each section, cut at a word and ended with "…", then "Read the rest in Decision Records". Empty sections are left out.
- **Wording.** Write in sentence case, without exclamation marks, with the person or the organisation as the subject. The welcome email's wording was approved by the owner; restyle it, do not reword it.

### Links

- `notifications.app_base_url()` gives the web app's address: `APP_BASE_URL`, else the current request's host (with `http://` changed to `https://` except on localhost), else nothing.
- Decision link: `decision_url(decision)` = `<base>/<decision.domain>/decision/<id>`, the route `:tenant/decision/:id` in `frontend/src/app/app.routes.ts`. Profile link: `profile_url(domain)` = `<base>/<domain>/profile`.
- Without an address, the button, the "Read the rest" link and the profile link are left out. The section then says "The full text is in Decision Records." Every send today happens in a request, so an address is always there.
- `notify_decision_owner` uses the `base_url` its caller passes, then `app_base_url()`; `notify_owner_changes` passes none, so the owner email links like the other decision emails.
- The set-up, recovery and verification links are built by their routes from `request.host_url`. The welcome and sign-up notice links use `signup_emails._base_url()`, which follows the same rule as `app_base_url()`.

### Adding an email

1. Write a builder in `notifications.py` that returns `(subject, html, text)`. Build the body from the helpers above, pass it to `render_email`, and build the text part from the same values.
2. Escape as the rules say. Put any person-supplied text in the subject through `_header_text`.
3. Choose the email settings on purpose: `notifications.system_email_config()` for account and operator mail (never an organisation's own settings directly), the organisation's own then system for decision mail. Write the choice in the table above.
4. Decide whether it is sent inline or after the response (`signup_emails._after_response` shows how), and what happens without settings.
5. Add it to `tests/test_notifications.py::every_email` so the layout tests cover it. Add tests for its content and escaping.
6. Add it to `scripts/preview_emails.py`, look at it at both widths, then update this page.

## How to preview

```bash
python scripts/preview_emails.py               # writes to a new temporary folder
python scripts/preview_emails.py --out /tmp/emails
```

It renders every email with the real builders, invented `.example` organisations and an in-memory SQLite database. The decision emails show a decision type; a second new-decision email shows a decision without one, and the owner email is sent through `notify_owner_changes`, as every channel sends it. It sends nothing and needs no network. It writes one `.html` and one `.txt` per email, plus `index.html`, which shows each email at 640 px and at 375 px, and the two decision emails in dark mode. The dark-mode files apply the email's own dark rules, which is what Apple Mail and iOS Mail do; Gmail and Outlook recolour by their own inversion, which this does not show. With the repository's virtual environment on Apple silicon, run it with `arch -arm64 .venv/bin/python`.

## Tests

- `tests/test_notifications.py`:
  - every email (17 kinds) uses the layout, has a text part and a one-line subject
  - no email loads anything from elsewhere
  - the preheader is hidden
  - hostile titles, sections, notes and names are escaped
  - template headings are used, and the defaults without a chosen template
  - truncation and "Read the rest"
  - the button and the profile link, and both left out without an address
  - the text part carries the same facts as the HTML part
  - the status chips
  - the first line when no person is known, and for a decision without a number
  - subjects and recipients: the creator or editor is not notified, status-only subscribers, other domains
  - the owner email
  - account email subjects
- `tests/test_signup_emails.py`: welcome and sign-up notice content and wording (no exclamation marks in the visible text), once-only sending, who is welcomed, the switch, the hourly limit, deferral after the response.
- `tests/test_decision_integrity_review.py::TestEmailBuildersEscape`: raw stored markup and sanitised entities in decision, account and form emails.
- `tests/test_inquiries.py`: contact, feedback and sponsorship messages are stored, emailed to the configured address, and marked when not emailed.
- `tests/test_privacy_preferences.py`: the "Email notifications" switch stops decision and owner emails.
- `tests/test_system_email_settings.py`: every system email path (verification, resend, set-up link asked for and sent by an administrator, recovery, contact, feedback, sponsorship, welcome, sign-up notice, super admin test) goes through the system settings, opens no connection to another organisation's server or (with two organisations) to the organisation's own, and what each route answers without system settings; the single-organisation exception; the Community Edition's system login from the environment.
- `tests/test_decision_email_defaults.py`: members who never saved preferences get the defaults, the switch and each unticked preference stop the emails, the actor and other organisations get none, nor do anonymised or deleted accounts, accounts waiting for deletion or Teams placeholder accounts, an unverified address still does, one event is one batch, every channel reaches members without a row, and "edited" is sent only for a title or text change.
- `tests/test_space_notifications.py`: the space choice. All spaces is the default (no row, `'all'`, a NULL scope); chosen spaces hear only about decisions in them; a decision in no space reaches only All spaces people; a decision in several chosen spaces is one email per event; the default space can be chosen; each event switch combined with the space choice; edits-only people get status changes only in their spaces; later events follow the decision's current spaces; moving a decision sends nothing; deleted spaces (some, all), the profile's `spaces_no_longer_exist`; spaces of another organisation never match and are refused with 400, as are unknown ids and malformed choices; a save of the switches keeps the space choice; an earlier decision in a chosen space does not let other decisions through; the 500-id cap; a save that loses a race is applied again, and 409 after a second loss; one query for every recipient. The migration: `tests/test_migrations.py` (2.13.0).
- `tests/test_decision_email_batch.py` (a fake SMTP class): one connection per batch signed in once, a failed connect or sign-in stops at once, a 5xx for one recipient or message does not stop the others, a refused sender, 421 or 4xx stops the batch, the connection is always closed, one reconnect after a drop and a stop after a second, the time budget, one batch at a time, a full queue drops a batch without waiting, `stop()` ends the thread, counts without addresses in the log.
- `tests/test_no_real_smtp.py`: the two guards every test runs under (`tests/conftest.py`). `no_real_smtp` replaces `smtplib.SMTP` and `smtplib.SMTP_SSL` with a stand-in that refuses the connection and fails the test at teardown, even when the code swallowed the error; a test that means to talk to "a mail server" replaces smtplib itself. `decision_mailer` replaces `notifications.DECISION_MAILER` with a mailer that only records batches and stops it after the test, so no test sends from a thread that outlives it.
- Browser tests: `e2e/tests/notification-preferences.spec.ts` (the profile shows new decisions and status changes on before anything is saved, and a change is kept; the Spaces part: All spaces by default, choosing spaces is saved once one is ticked and kept after a reload, hidden with only the default space, the message when every chosen space was deleted) and `e2e/tests/superadmin-system-email-status.spec.ts` (the super admin's email page says when system mail is not being sent).
- `tests/test_access_requests.py`: the requester is emailed the set-up link, and no link goes out without email settings.
- `tests/test_account_links.py`: emailed set-up and verification links open the page or endpoint the app has.
- `tests/test_decision_trail_web.py`: a web status change notifies subscribers and Slack once.
- `tests/test_membership_backfill.py`: migration `2.14.0` (which accounts get a membership, the role, a second run) and every admitting path adds exactly one membership; a person admitted through an access request receives a decision email; the user limit is unchanged.
- `tests/test_email_recipients_membership.py`: recipients by membership: a member with another address domain, an account of the domain without a membership, a former member, a decision without a `tenant_id`, a person in two organisations (both organisations' decisions, spaces chosen in one do not reach into the other, a stray link to another organisation's space), the earlier exclusions, one recipients query.
- `tests/test_owner_email.py`: the owner email from the web (create, edit, an address outside the organisation, the switch) and through `notify_decision_event` for every channel name; naming yourself, by account or by your own address in any case, sends nothing; one email per decision; a change undone, rolled back (the queue is empty straight after the rollback) or on a deleted decision sends nothing; outside the web app an owner who is not a member is not emailed, while an address typed on the web is; no settings; a failure does not raise.
- `tests/test_owner_email_channels.py` (Enterprise): Slack's owner picker (a member picked, also by their Slack address, gets one email; a person of another company is recorded and not emailed), the Teams bot's People Picker, the Teams tab, MCP and the AI REST API: who gets the owner email, and the default space with who hears about it.
- `tests/test_decision_type_in_emails.py`: the type in the HTML and text parts and the preview of every decision email, a type from an earlier template, escaping, nothing without a type.
- `tests/test_default_space.py`: the default space for every channel name, `in_default_space=False`, no default space, an idempotent repeat, a refused create, the web app's `space_ids` (absent, empty, chosen, another organisation's), a person who chose the default space hears about a decision from Slack, MCP or the AI REST API.
- `tests/test_decision_rules_channels.py` (Enterprise): MCP, AI REST, Slack and Teams notify after a create or a status change.
- `tests/test_decision_integrity_review_channels.py` (Enterprise): a Slack status change emails once and does not post to Slack again, and a Slack-created decision's email has no markup.

## Known limits

- **Not tested in real mail clients** (Outlook desktop, Gmail web and app, Apple Mail, Outlook.com). Checked in headless Chromium at 640 px and 375 px, in light and dark mode.
- **Outlook desktop** shows the button with square corners: there is no VML fallback. It ignores `max-width`, so the card may be wider there. It does not apply the dark-mode rules.
- **Gmail** may drop the head `<style>` block in some views: the email is then shown in its light design at all widths.
- **Decision emails are queued in memory.** Batches waiting in the queue, or a batch being sent, are lost when the process stops (a deploy or restart). A batch that takes longer than 60 seconds is cut short, so a very large organisation on a slow mail server may not get every email of one event. With more than one gunicorn worker, each has its own sending thread, so the mail server can see one connection per worker at a time. There is no retry. An organisation that changes many statuses in a row sends one email per change (see `docs/TODO.md`).
- **System mail and decision mail share one mail account** when the decision's organisation has no settings of its own (the system settings send both). The provider's daily quota and rate limit apply to the total: an organisation that becomes busy can use up quota that set-up and recovery links also need.
- **Decisions created before 2026-12-17 through Slack, the MCP server or the AI REST API** are in no space, and reach only people with "All spaces". They were not moved into the default space.
- **One set of preferences per person.** A member of two organisations who chooses spaces hears nothing about the organisation whose spaces they cannot choose.
- **Two emails for one decision.** A member who has "New decisions" on and is named owner of a new decision gets both the "recorded" email and the "assigned to you" email.
- **`POST /api/decisions` without `space_ids`** puts the decision in the organisation's default space (since 2026-12-17). An API client or script that leaves the field out, and expected no space, now gets the default space; it must send `space_ids: []` for none.
- **A person picked as owner in Slack who is not a member** of the organisation is recorded as owner but not told. Someone in the organisation has to tell them, or name them on the web.
