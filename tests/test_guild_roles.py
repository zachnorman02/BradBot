"""utils/guild_roles: verified/unverified roles and the verification
category are found by ID, fall back to old name settings, and upgrade
themselves to IDs on first use."""
import os
import sys
import types

import discord
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import utils.guild_roles as gr  # noqa: E402


class FakeCategory(discord.CategoryChannel):
    def __init__(self, cid, name):  # skip discord's real constructor
        self.id, self.name = cid, name


class Guild:
    def __init__(self):
        self.id = 7
        self.roles = [types.SimpleNamespace(id=1, name="verified"), types.SimpleNamespace(id=2, name="unverified"),
                      types.SimpleNamespace(id=3, name="Members")]
        self.categories = [FakeCategory(10, "verification")]
        self.text = types.SimpleNamespace(id=11, name="general")

    def get_role(self, rid):
        return next((r for r in self.roles if r.id == rid), None)

    def get_channel(self, cid):
        return next((c for c in self.categories if c.id == cid), self.text if cid == 11 else None)


@pytest.fixture
def settings(monkeypatch):
    store = {}
    monkeypatch.setattr(gr.db, "get_guild_setting", lambda gid, key, default=None: store.get((gid, key), default))
    monkeypatch.setattr(gr.db, "set_guild_setting", lambda gid, key, value: store.__setitem__((gid, key), value))
    return store


def test_legacy_name_setting_resolves_and_upgrades_to_id(settings):
    g = Guild()
    settings[(7, "verified_role_name")] = "verified"
    assert gr.get_verified_role(g).id == 1
    assert settings[(7, "verified_role_id")] == "1"


def test_defaults_work_with_no_settings_at_all(settings):
    g = Guild()
    assert gr.get_verified_role(g).id == 1 and gr.get_unverified_role(g).id == 2
    assert gr.get_verification_category(g).id == 10


def test_rename_after_upgrade_still_works(settings):
    g = Guild()
    gr.get_verified_role(g)          # upgrades to id 1
    g.roles[0].name = "✅ Verified"  # renamed in Discord
    assert gr.get_verified_role(g).id == 1


def test_saving_stores_id_and_name(settings):
    gr.set_verified_role(7, types.SimpleNamespace(id=3, name="Members"))
    assert settings[(7, "verified_role_id")] == "3" and settings[(7, "verified_role_name")] == "Members"
    assert gr.get_verified_role(Guild()).id == 3


def test_deleted_role_falls_back_then_none(settings):
    g = Guild()
    settings[(7, "verified_role_id")] = "999"   # role deleted
    settings[(7, "verified_role_name")] = "gone"
    assert gr.get_verified_role(g) is None


def test_category_id_pointing_at_a_text_channel_is_ignored(settings):
    g = Guild()
    settings[(7, "verification_category_id")] = "11"
    assert gr.get_verification_category(g).id == 10  # falls back to the name


def test_lookup_still_works_if_saving_the_id_fails(settings, monkeypatch):
    def boom(*a):
        raise RuntimeError("db down")
    monkeypatch.setattr(gr.db, "set_guild_setting", boom)
    assert gr.get_verified_role(Guild()).id == 1
