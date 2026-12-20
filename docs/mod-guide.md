# BradBot – Mod Guide

Formatted to paste into Discord — each `##` section is sized to fit as its own message if you're posting this in chunks.

---

## 🔒 Channel Permissions

**`/permissions channel access`** — allow or deny one user from a specific channel.
- `channel`, `user`, `allow` (True = clear the deny, False = deny view/send/react/voice/threads)

**`/permissions channel restriction`** — a standing rule based on a role, auto-enforced going forward. Pick a channel, then a form sets the role and mode:
  - **Block** = members *with* the role can't see the channel
  - **Require** = members *without* the role can't see it
  - **Remove** = delete the rule
- `/permissions channel restriction_list` — see all rules. Its **Apply to current members** button (or the per-channel dropdown) re-applies them to everyone right now; use it after adding or editing one.

**`/permissions channel visibility`** (or right-click a user → **Apps → Check Channel Access**) — see exactly which channels a user or role can/can't see. Give it a `user` for an exact answer, or a `role` for a best-effort estimate.

---

## ✅ Rule Agreement

**`/verify settings`** (admins) — one form: the verified role, whether to clear someone's rules reactions once they're verified or leave, the rules-message links to track, and **who can use `/verify check`** besides admins (leave it empty to let everyone).

**`/verify settings show:True`** — see the current setup (anyone can). Admins get a **Stop tracking** button there to wipe the tracked messages.

**`/verify check`** — pick a user, see which rules messages they've reacted to (and whether they've agreed to all of them). Admins can press **Roles when they last left** for that member's roles at their last departure.

**`/verify cleanup`** (admins) — run the reaction cleanup now (`dry_run: True` to preview first).

Right-click a message → **Apps → Track For Rules Agreement / Untrack From Rules Agreement** to add or remove one rules message.

---

## 🧑‍⚖️ Roles

**`/permissions role set`** — add or remove one role from one member.

**`/permissions role temp`** — give a role for a limited time (e.g. `2h`, `1d`); it's removed automatically.

**`/permissions role schedule`** — queue a role add/remove for a specific future time. `/permissions role schedule_list` shows what's queued, with a dropdown to delete a pending one.

**`/permissions deny set`** — block a specific user from *ever* receiving a specific role (even if someone tries to add it), or allow it again. `/permissions deny list` to review (give it a user and a role to check one pair), `/permissions deny log` to get a channel ping whenever someone tries to give the denied role anyway.

**`/permissions mute`** — create/configure a server-wide mute role that blocks sending/reacting/speaking in every channel.

---

## Reactions

Right-click any message → **Apps** → **Check Reactions** — see who reacted (optionally filtered to one user or one emoji).
