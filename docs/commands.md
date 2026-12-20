# Command Reference

This page summarizes BradBot's slash commands and right-click "Apps" context menus. For quick end-user/mod walkthroughs see `docs/user-guide.md` and `docs/mod-guide.md`.

**Who sees what.** Discord can only hide a whole top-level command, not single subcommands. `/admin` is shown only to Administrators, `/permissions` only to members with Manage Roles, and `/emoji` only to members with Manage Expressions. Everything else is listed for everyone; commands inside those groups that need more (e.g. the admin-only `/permissions conditional`) still check when run. Admins can adjust visibility per role under Server Settings → Integrations → BradBot.

## Admin (`/admin …`, Administrators)

- **panels** — `settings` (server settings menu, or `persistent: True` to post a panel), `command_toggles` (turn echo/TTS on or off for the server, same menu/panel choice).
- **config** — `counting_config` (pick the counting channel and penalty role, `next_number` to set the next expected number, or `disable`), `level_settings` (verified/unverified roles and the verification category).
- **tools** — `loadboosterroles` / `saveboosterrole` (saved booster-role data), `shiftrole` (nudge a role up/down one position), `kick_inactive_level`, `mirror` (no options lists the mirrors; `action: Add/Remove` with source and target channels changes them), `mirror_copy_existing`, `kickunverified`, `delete_role`.
- **booster** (Manage Roles) — `exclude` (stop a role from ever being treated as someone's booster role, or include it again; also purges saved data tracking it) and `list` (excluded roles and the users excluded from automatic booster roles; users are excluded with the right-click menus below).
- **ops** — `sync` (force slash-command sync; text fallback `:resync`), `command_ban` (ban/unban a user from echo or TTS), `sql` (bot owner), `auditlog`, `tasklogs` (bot owner), `refresh_cookies` (YouTube cookies for media downloads; bot owner).

**Apps (right-click a message/user):**

- **Mirror This Message** — manually mirror one message.
- **Ban Author From Command** — ban the author of a message from a specific command.
- **Restore Booster Role** / **Edit Booster Role** (Manage Roles) — admin equivalents of `/booster role restore` and `/booster role customize` for another member. Restore works even if they aren't boosting (it then recreates the role from saved data without assigning it).
- **Exclude From Booster** / **Include In Booster** — stop (or resume) automatic booster roles for a user.
- **Test Booster Role** — diagnostic for role hierarchy/positioning (bot owner only).

## Permissions (`/permissions …`, Manage Roles)

- **mute** (Administrator) — create/configure a server-wide mute role.
- **channel** (Administrator) — `access` (allow/deny one user), `restriction` (add, change or remove a role-based channel restriction in a form), `restriction_list` (the restrictions, with **Apply to current members** and a per-channel apply dropdown), `visibility` (what a user or role can/can't see).
- **role** — `set` (add/remove one role), `temp` (timed role grant, auto-removed), `schedule` (queue a future role change), `schedule_list` (the queue, with a dropdown to delete pending changes).
- **conditional** (Administrator) — role grants gated on eligibility, with blocking/deferral roles:
  - `configure <role>` — blocking/deferral roles for a conditional role.
  - `list` — every conditional role; pick one to see its eligible members and overrides, with **Edit** and **Remove** buttons.
  - `member <user> <role>` — where a member stands (has the role, eligible, override, blocking/deferral roles held), with **Grant**, **Revoke eligibility** and **Override on/off** buttons.
  - `bulk_check` — scan everyone against every conditional role (dry run by default).
- **automation** (Administrator) — `configure` / `remove` / `list` / `apply_all` — auto-role rules: when a member has any (or all) of a rule's trigger roles, add/remove roles, optionally taking added roles back once they no longer match. `configure` previews the rule in plain English before saving; `list` shows each rule as a sentence and can combine rules that do the same thing; `apply_all` checks every member (its default dry run is the read-only compliance report). If rules disagree about a role, removal wins.
- **deny** — `set` (deny or allow a user a role, in a form), `list` (entries, filterable; give both a user and a role to check one pair), `log` (attempt logging for a user+role: set, test or clear).

**Apps:** **Check Channel Access** (right-click a user) — same as `/permissions channel visibility` for that user.

## Booster (`/booster role …`)

- `restore` (recreate your role if it's missing/broken and reapply saved icon/colors), `customize` (name, colors, holographic, icon; see `docs/user-guide.md`).
- The bot owner can use both without an active boost, to test.

## Emoji (`/emoji …`, Manage Expressions)

- `upload` (from an image URL), `rename`, `remove`, and under **db** (the saved emoji/sticker catalog): `save`, `load`, `list`, `saveserver`, `delete` (bot owner).

**Apps:**

- **Copy Emoji From Message** / **Copy Emoji From Reaction** — grab an emoji used in a message or reaction.
- **Create Emoji From Attachment** — turn an attached image into a server emoji.
- **Save Emojis To Database** — save all emoji in a message to the catalog.

## Poll (`/poll …`)

- `create` (opens a form), `results` (text, bar chart or word cloud), `list` (active polls).
- `manage <poll>` — **Close/Reopen**, **Show/Hide responses** and **Refresh buttons** for one poll. For the poll's creator or anyone with Manage Messages.

## Alarm (`/alarm …`)

- `set` (opens a form for time/message/repeat/TTS), `list` (scheduled alarms, with a dropdown to cancel one or all).

## Birthday (`/birthday …`)

- `set` (your birthday; with `user`, someone else's — needs Manage Server), `clear`, `list` (everyone; or one `user`, a `month`, or an `age`).
- **channel** `set` — where announcements post (or `clear: True`).

## Convert (`/convert …`)

- `testosterone`, `temperature`, `length`, `weight`, `liquid`, `currency` (live exchange rates), `timezone`, `shoe` (men's/women's and multiple regions).

## Verify (`/verify …`)

Rules-agreement tracking:

- `settings` (Administrator) — verified role, cleanup toggles, tracked rules-message links, and **who can use `/verify check`** besides admins (empty = everyone). `show: True` displays the current setup to anyone, with a **Stop tracking** button for admins.
- `sticky_roles` (Administrator) — roles given back on verification if the member had them when they last left.
- `check <user>` — which tracked rules messages a user reacted to, with **Refresh** and an admin-only **Roles when they last left** button.
- `cleanup` (Administrator) — remove tracked rules reactions for verified and/or departed users (`dry_run` to preview).

## Settings (`/settings menu`)

- Opens a user-level settings UI.

## Utility (`/utility …`)

- `remind` (reminder, DMs you), `remind_cancel`, `timer` (visible countdown).

## Voice (`/voice …`)

- `join` / `leave` — manage the VC connection.
- `tts` — queue Polly TTS with optional `voice`, `engine`, `language`, `announce_author`, `post_text`.
- `tts_options` — every TTS option, or with `language` / `engine` / `gender` the matching voices. `debug_tts` (admin) — synthesize a test file.

## Issues (`/issues panel`)

Posts a button that opens a modal with title, description, and a submission-type dropdown:

- Bug → GitHub issue (`bug` label)
- Enhancement → GitHub issue (`enhancement` label)
- Question → GitHub Discussion (Q&A)
- General Discussion → GitHub Discussion (General)

Discussion category IDs are auto-resolved (override via `GITHUB_DISCUSSION_CATEGORY_*`).

## Link Handling (Apps only, no slash commands)

When BradBot replaces a posted link (Twitter/X, TikTok, Instagram, Reddit, etc.), use right-click on the bot's message:

- **Edit Bot Message** — edit the replacement text in a Modal (re-run through link replacement; `-# …` embed helper lines preserved).
- **Delete Bot Message** — delete it (only works if you're the original sender).

## Reactions and rules (Apps only)

- **Check Reactions** (right-click a message) — see who reacted, optionally filtered to one user or emoji.
- **Track For Rules Agreement** / **Untrack From Rules Agreement** (right-click a message) — add or remove a rules message for `/verify`.

## Standalone Slash Commands

- **/echo** — repeat a message (optional `allow_mentions`; when off, sent silently with mentions suppressed).
- **/timestamp** — generate Discord timestamps from date/time input.

Need more specifics? Read the relevant `commands/<domain>/` package in the repo.
