"""A dropdown that pages through any number of options, 25 at a time
(Discord's limit per select), with Previous/Next buttons."""
from typing import Awaitable, Callable

import discord
from discord import ui

PAGE_SIZE = 25


class PagedSelectView(ui.View):
    def __init__(self, options: list[discord.SelectOption],
                 on_pick: Callable[[discord.Interaction, str], Awaitable[None]],
                 placeholder: str, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.options = options
        self.on_pick = on_pick
        self.base_placeholder = placeholder
        self.page = 0
        self.pages = max(1, (len(options) + PAGE_SIZE - 1) // PAGE_SIZE)

        self.select = ui.Select(placeholder=placeholder, options=[discord.SelectOption(label="-")])
        self.select.callback = self._picked
        self.prev = ui.Button(label="◀ Previous", style=discord.ButtonStyle.secondary)
        self.prev.callback = self._previous
        self.next = ui.Button(label="Next ▶", style=discord.ButtonStyle.secondary)
        self.next.callback = self._next
        self.add_item(self.select)
        if self.pages > 1:
            self.add_item(self.prev)
            self.add_item(self.next)
        self._render()

    def _render(self):
        start = self.page * PAGE_SIZE
        self.select.options = self.options[start:start + PAGE_SIZE]
        suffix = f" (page {self.page + 1}/{self.pages})" if self.pages > 1 else ""
        self.select.placeholder = (self.base_placeholder + suffix)[:150]
        self.prev.disabled = self.page == 0
        self.next.disabled = self.page >= self.pages - 1

    async def _move(self, interaction: discord.Interaction, delta: int):
        self.page = min(max(self.page + delta, 0), self.pages - 1)
        self._render()
        await interaction.response.edit_message(view=self)

    async def _previous(self, interaction: discord.Interaction):
        await self._move(interaction, -1)

    async def _next(self, interaction: discord.Interaction):
        await self._move(interaction, 1)

    async def _picked(self, interaction: discord.Interaction):
        await self.on_pick(interaction, self.select.values[0])
