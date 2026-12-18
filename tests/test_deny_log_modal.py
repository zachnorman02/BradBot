"""DenyLogModal 'set' must resolve the ChannelSelect value (a partial
AppCommandChannel with no permissions_for()/send()) to the real channel."""
import asyncio
import os
import sys
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.permissions.modals as modals


class _RealChannel:
    id = 21
    mention = "<#21>"

    def __init__(self):
        self.send = AsyncMock()

    def permissions_for(self, member):
        return NS(send_messages=True)


class _PartialChannel:
    """Like discord.app_commands.AppCommandChannel: no send/permissions_for."""
    id = 21
    mention = "<#21>"

    def __init__(self, real):
        self._real = real

    def resolve(self):
        return self._real

    async def fetch(self):
        return self._real


def test_set_resolves_partial_channel_and_saves():
    real = _RealChannel()
    user, role = NS(id=3, mention="<@3>", display_name="t"), NS(id=11, mention="<@&11>", name="r")
    modal = modals.DenyLogModal(user, role)
    modal.channel.component._values = [_PartialChannel(real)]
    modal.action.component._values = ["set"]
    interaction = NS(
        guild=NS(id=1, me=NS(id=99)), user=NS(id=2),
        response=NS(send_message=AsyncMock()),
    )
    with patch.object(modals.db, "get_role_deny_entry", return_value={"log_channel_id": None}), \
         patch.object(modals.db, "set_role_deny_log_channel") as save:
        asyncio.run(modal.on_submit(interaction))
    save.assert_called_once_with(1, 3, 11, 21)
    real.send.assert_awaited_once()
    assert "will be posted in" in interaction.response.send_message.call_args.args[0]
