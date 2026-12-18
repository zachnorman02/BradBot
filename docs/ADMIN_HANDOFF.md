# BradBot Admin Guide

This is a handoff guide for whoever manages this bot's configuration going forward. It covers what needs setting up, how permissions work, and the commands to run. Pin this somewhere.

## ⚠️ Before the current owner leaves

A handful of commands are locked to the **bot owner** specifically — the Discord account that owns this bot's *Application* in the Discord Developer Portal (discord.com/developers/applications), which is completely separate from any role/permission in this server. These will stop working for anyone once the current owner leaves, **unless** they add you as a team member on that Application first (Developer Portal → the app → Team), or transfer ownership outright:

- `/admin ops sql` — run a raw SQL query against the database
- `/admin ops tasklogs` — view automated task run history
- **"Test Booster Role"** (right-click a member → Apps) — test the booster role flow
- `/emoji db delete` — delete a saved emoji from the database

**Ask the current owner to add you to the bot's Application team on the Developer Portal before they go**, or these four will be permanently unusable until someone does.

Everything else below is gated by normal **Discord server permissions** (Administrator, Manage Roles, etc.) — those work for anyone with the right role in this server, regardless of who owns the bot.

## How permissions work here

Most admin commands require the **Administrator** permission in this server. A few are scoped to a narrower permission instead (Manage Roles, Manage Messages, Kick Members — noted below where relevant). A command's required permission also always has one exception built in: the bot owner (see above) can run it regardless of their permissions in this server.

You can further restrict any command (even ones with no built-in gate, like `/alarm`, which are currently open to everyone) via **Server Settings → Integrations → [this bot]** in Discord itself — that's a Discord-native override, no code involved.

---

## Permissions & Roles (`/permissions`)

The main toolkit for role-based access control.

- **`/permissions role set`** — add/remove a role from one member immediately.
- **`/permissions role temp`** — add a role temporarily (auto-removed after a duration you set).
- **`/permissions role schedule`** — pick a member, then a modal lets you schedule role adds/removes for a specific date/time with multi-role pickers. **`/permissions role schedule_list`** shows pending ones; **`schedule_delete`** opens a dropdown to cancel one.
- **`/permissions channel restriction`** — pick a channel, then a modal lets you pick a role and choose Block (members *with* the role lose access) / Require (members *without* it lose access) / Remove. Run **`restriction_apply`** afterward to enforce it on members already in the channel (it only affects future changes otherwise). **`restriction_list`** shows everything configured.
- **`/permissions conditional configure`** — set up a role that's only granted if a member doesn't hold certain "blocking" roles, and optionally delayed while they hold a "deferral" role. Run `configure` again on the same role to prefilled-edit it. **`grant`**/**`revoke`** manually mark one member eligible and attempt the grant (or walk it back); **`set_override`** force-bypasses the blocking/deferral checks entirely for one member; **`bulk_check`** re-scans everyone against all configured conditional roles at once (`dry_run` to preview first); **`list`**/**`list_eligible`**/**`list_overrides`**/**`check`** are all read-only lookups.
- **`/permissions automation configure`** — shows "New rule" plus the existing rules; pick one to open the form (give it a `trigger_role` to jump straight to that role's rule). A rule has **trigger roles**, **roles to add** and **roles to remove**, e.g. "when someone gets Verified, remove Unverified and add lvl 0". With several trigger roles, a member needs any one of them; the **Options** dropdown can change that to *all of them*, and can make the rule **take its added roles away again** once a member stops matching (only for roles nothing else hands out: manual grants get removed too). Leave Options empty for the usual behaviour. Submitting shows the rule in plain English with **Save / Edit / Cancel**; nothing is saved until Save. Editing a rule keeps the old version (disabled), so saving an exact earlier version again just switches back. **`remove`** opens a dropdown of active rules to delete. **`list`** shows what's configured, with rules that do the same thing shown as one line (e.g. the eight level rules) and a **Combine** button that turns them into one rule after a preview (members' roles come out identical). Saving a rule in `configure` that does the same thing as an existing one offers to combine them too, so each behaviour lives in one rule; **`check_all`** reports (read-only) anyone currently out of compliance with the rules; **`apply_all`** fixes them (dry run by default). When rules disagree about a role, removal wins: e.g. Verified adds lvl 0 but each level rule removes it, so levelled-up members never get lvl 0 back. Rules work by role ID, so renaming roles doesn't break them. The bot applies them on every role change and again in a nightly sweep.
- **`/permissions deny set`** — pick a member, then a modal lets you pick a role and Deny/Allow — permanently blocks (or unblocks) that member from ever receiving that specific role via any of the above, even by accident. **`log`** configures a channel to log attempted-but-denied role grants for one member+role pair. **`check`**/**`list`** are read-only.
- **`/permissions mute`** — creates/reuses a server-wide mute role and applies deny-overwrites across every channel in one shot.

## Verification / Rules Agreement (`/verify`)

Tracks which rules-announcement messages a member has reacted to, for anyone running a "react to agree" flow.

- **`/verify settings`** — one modal: which role counts as "verified," whether to auto-clear tracked reactions when someone verifies or leaves, and the list of tracked message URLs (replaces the whole list — it's prefilled with what's currently tracked, so edit in place rather than retyping everything).
- Right-click a message → Apps → **"Track For Rules Agreement"** / **"Untrack From Rules Agreement"** — faster way to add/remove a single message without opening the modal.
- **`/verify status`** — shows current config at a glance. **`/verify check <user>`** — see which tracked messages a specific member has/hasn't reacted to. **`/verify cleanup`** — one-time sweep removing tracked reactions for verified/departed members. **`/verify clear`** — wipes the tracked message list entirely (not the role/toggle settings).

## Booster Roles

Each server booster gets their own custom-colored (optionally icon'd) personal role, auto-created when they boost and auto-removed (with its config saved) when they stop — restored automatically if they boost again later.

- **`/booster customize`** (member-facing) — name, color(s)/gradient/holographic, icon.
- **`/booster restore`** (member-facing) — manually re-trigger creation/restoration if something looks off.
- Right-click a member → Apps → **"Restore Booster Role"** (recovers/recreates even for a non-boosting member, without handing them the role unless they're actually boosting or you're the bot owner) / **"Edit Booster Role"** / **"Test Booster Role"** (bot owner only) / **"Exclude From Booster"** / **"Include In Booster"** (stops/resumes *automatic* creation for one member specifically; doesn't block `/booster customize`/`restore` run manually).
- **`/admin booster exclude`** / **`include`** — same idea, but for an entire *role* rather than a member (e.g. if some other role happens to be unique-per-member and shouldn't be mistaken for a booster role). **`list`** / **`list_users`** show current exclusions.
- **Gradient/holographic colors need enough server boosts** (Discord's `ENHANCED_ROLE_COLORS` feature). If the server drops below that threshold, affected roles quietly fall back to their solid primary color instead of failing outright — and automatically get their gradient back once boosts recover (checked immediately on any boost-level change, plus a daily safety sweep). Nothing to do here, just know it's not a bug if a gradient temporarily disappears.
- **`/admin tools loadboosterroles`** — one-time bootstrap: scans the server for existing booster-created roles and loads them into tracking (useful if boosters existed before this bot did, or after restoring from a backup). **`/admin tools saveboosterrole`** — manually register one specific role as belonging to one specific user.

## Counting & Level Roles (`/config`)

- **`/config counting_config`** — pick the counting channel, then a modal sets the penalty role (given for 24h to whoever breaks the count — leave empty for no penalty) and the next expected number. **`counting_set_number`** — just correct the counter without opening the modal. Pass `disable=True` on `counting_config` to turn counting off entirely.
- **`/admin config level_settings`** — which roles count as "verified"/"unverified" (used by rules-reaction cleanup, sticky roles, and the unverified-kick sweep). Level roles themselves are handled by auto-role rules. Pass `show=True` to just view current values.

## Other Admin Tools (`/admin tools`)

- **`shiftrole`** — nudge a role up/down one position (Manage Roles).
- **`delete_role`** — pick a role, then confirm via a button (no more typing "YES") to delete it.
- **`kick_inactive_level`** — kick members holding a given level role who haven't chatted in N days (`dry_run` to preview).
- **`kickunverified`** — kick members who've held the unverified role for 30+ days (Kick Members permission; `dry_run` to preview).
- **`mirror_add`/`mirror_remove`/`mirror_list`/`mirror_copy_existing`** — set up live message mirroring from one channel to another, optionally backfilling existing messages.

## Admin Ops & Panels

- **`/admin panels settings_menu`** / **`settings_panel`** and **`commands_menu`** / **`commands_panel`** — interactive button-based UI for the settings above and per-command enable/disable toggles, either as an ephemeral menu or a persistent pinned panel in a channel.
- **`/admin ops sync`** — force-resync slash commands with Discord (useful right after a bot update if new/changed commands aren't showing up).
- **`/admin ops command_ban`/`command_unban`/`command_disable`/`command_enable`** — per-user or per-server bans/toggles for specific commands (currently: echo, TTS).
- **`/admin ops auditlog`** — queries Discord's own native server audit log (kicks/bans/etc.) with simple filter syntax. Separate from anything this bot stores itself.

## Alarms and other member-facing features

`/alarm set/list/cancel`, `/convert *`, `/poll *`, `/emoji *` (saving/loading custom emoji), `/birthday *` are all usable by regular members with no admin gate by default — restrict any of them per-command in **Server Settings → Integrations** if you want to lock them down.

---

*Generated as a handoff reference based on the bot's command set at the time of writing — commands and behavior may drift from this doc over time if the bot's code changes afterward.*
