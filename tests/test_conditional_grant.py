"""Conditional-role actions behind /permissions conditional member's buttons
(formerly the grant / revoke / set_override commands). Grant marks the user
eligible itself, and keeps the override / blocking / deferral behaviour.
"""
import asyncio
import os
import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.permissions.conditional_actions as actions  # noqa: E402

ACTOR = SimpleNamespace(id=1, display_name="Actor")


def _run(coro):
    return asyncio.run(coro)


def _role(role_id, name="role"):
    return SimpleNamespace(id=role_id, name=name, mention=f"<@&{role_id}>")


def _guild(roles_by_id):
    return SimpleNamespace(id=1, get_role=lambda rid: roles_by_id.get(rid), get_member=lambda uid: None)


def _cfg(blocking=(), deferral=()):
    return {"blocking_role_ids": list(blocking), "deferral_role_ids": list(deferral)}


def test_grant_errors_when_role_not_configured():
    user = SimpleNamespace(id=20, mention="<@20>", roles=[])
    with patch.object(actions.db, "get_conditional_role_config", return_value=None), \
         patch.object(actions.db, "mark_conditional_role_eligible") as mark_mock:
        out = _run(actions.grant(_guild({}), user, _role(10), ACTOR))
    assert "not configured" in out
    mark_mock.assert_not_called()


def test_grant_with_active_override_force_adds_without_marking_eligible():
    user = SimpleNamespace(id=20, mention="<@20>", roles=[], add_roles=AsyncMock())
    with patch.object(actions.db, "get_conditional_role_config", return_value=_cfg()), \
         patch.object(actions.db, "has_conditional_role_override", return_value=True), \
         patch.object(actions.db, "unmark_conditional_role_eligible") as unmark_mock, \
         patch.object(actions.db, "mark_conditional_role_eligible") as mark_mock:
        out = _run(actions.grant(_guild({}), user, _role(10), ACTOR))
    user.add_roles.assert_awaited_once()
    unmark_mock.assert_called_once()
    mark_mock.assert_not_called()
    assert "Override active" in out


def test_grant_marks_eligible_even_when_blocked():
    blocking = _role(99)
    user = SimpleNamespace(id=20, mention="<@20>", roles=[blocking], add_roles=AsyncMock())
    with patch.object(actions.db, "get_conditional_role_config", return_value=_cfg(blocking=[99])), \
         patch.object(actions.db, "has_conditional_role_override", return_value=False), \
         patch.object(actions.db, "mark_conditional_role_eligible") as mark_mock:
        out = _run(actions.grant(_guild({99: blocking}), user, _role(10), ACTOR))
    mark_mock.assert_called_once()
    user.add_roles.assert_not_awaited()
    assert "blocking role" in out and "<@&99>" in out


def test_grant_defers_when_user_has_deferral_role():
    deferral = _role(55, "Pending")
    user = SimpleNamespace(id=20, mention="<@20>", roles=[deferral], add_roles=AsyncMock())
    with patch.object(actions.db, "get_conditional_role_config", return_value=_cfg(deferral=[55])), \
         patch.object(actions.db, "has_conditional_role_override", return_value=False), \
         patch.object(actions.db, "mark_conditional_role_eligible") as mark_mock:
        out = _run(actions.grant(_guild({55: deferral}), user, _role(10), ACTOR))
    user.add_roles.assert_not_awaited()
    assert mark_mock.call_count == 2 and "deferred" in out.lower() and "Pending" in out


def test_grant_succeeds_and_adds_role_when_clear():
    user = SimpleNamespace(id=20, mention="<@20>", roles=[], add_roles=AsyncMock())
    with patch.object(actions.db, "get_conditional_role_config", return_value=_cfg()), \
         patch.object(actions.db, "has_conditional_role_override", return_value=False), \
         patch.object(actions.db, "mark_conditional_role_eligible") as mark_mock:
        out = _run(actions.grant(_guild({}), user, _role(10), ACTOR))
    user.add_roles.assert_awaited_once()
    assert mark_mock.call_count == 2 and out.startswith("✅")


def test_override_on_assigns_and_unmarks_off_just_disables():
    role = _role(10)
    user = SimpleNamespace(id=20, mention="<@20>", roles=[], add_roles=AsyncMock())
    with patch.object(actions.db, "set_conditional_role_override") as set_mock, \
         patch.object(actions.db, "unmark_conditional_role_eligible") as unmark_mock:
        on = _run(actions.set_override(_guild({}), user, role, True, ACTOR))
        off = _run(actions.set_override(_guild({}), user, role, False, ACTOR))
    assert [c.args[3] for c in set_mock.call_args_list] == [True, False]
    user.add_roles.assert_awaited_once()
    unmark_mock.assert_called_once()
    assert "Role assigned" in on and "disabled" in off


def test_member_status_reports_blocking_and_override():
    blocking = _role(99)
    role = _role(10)
    user = SimpleNamespace(id=20, mention="<@20>", roles=[blocking])
    with patch.object(actions.db, "get_conditional_role_config", return_value=_cfg(blocking=[99])), \
         patch.object(actions.db, "has_conditional_role_override", return_value=True), \
         patch.object(actions.db, "is_conditional_role_eligible", return_value=False):
        text, override = actions.member_status(_guild({99: blocking}), user, role)
    assert override is True and "Override (ignores blocking/deferral): on" in text and "<@&99>" in text


# --- the member panel -----------------------------------------------------------

def test_member_panel_buttons_refresh_the_status(monkeypatch):
    import discord
    from commands.permissions import views
    role = _role(10)
    user = SimpleNamespace(id=20, mention="<@20>", roles=[], add_roles=AsyncMock())
    guild = _guild({})
    calls = []
    monkeypatch.setattr(actions, "grant", lambda g, u, r, a: asyncio.sleep(0, result="✅ granted"))
    monkeypatch.setattr(actions, "member_status", lambda g, u, r: (calls.append(1) or "STATUS", True))
    edits = []

    async def flow():
        view = views.ConditionalMemberView(guild, user, role, override_on=False)
        assert view.override.label == "Turn override on"
        it = SimpleNamespace(user=ACTOR, response=SimpleNamespace(defer=AsyncMock()),
                             edit_original_response=AsyncMock(side_effect=lambda **k: edits.append(k)))
        await view.grant.callback(it)
    _run(flow())
    assert edits[0]["content"] == "STATUS\n\n✅ granted"
    assert edits[0]["view"].override.label == "Turn override off"  # rebuilt from fresh status
