"""Every modal must fit Discord's component limits, or send_modal fails with
400 Invalid Form Body and the command shows "The application did not
respond" (e.g. /verify settings had a 237-char Label description).

Builds each Modal subclass with lightweight fakes, serializes it exactly as
it would be sent (to_components()) and checks the limits on the payload.
"""
import importlib
import inspect
import os
import pkgutil
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord  # noqa: E402
import commands  # noqa: E402

MODAL_TITLE_MAX = 45
MAX_TOP_LEVEL = 5
LIMITS = {"label": 45, "description": 100, "placeholder": 150, "custom_id": 100}
TEXT_INPUT_PLACEHOLDER_MAX = 100
OPTION_FIELD_MAX = 100
MAX_OPTIONS = 25


def _all_modal_classes():
    found = {}
    for mod in pkgutil.walk_packages(commands.__path__, "commands."):
        if not mod.name.endswith(".modals"):
            continue
        module = importlib.import_module(mod.name)
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, discord.ui.Modal) and cls is not discord.ui.Modal and cls.__module__ == module.__name__:
                found[f"{cls.__module__}.{cls.__name__}"] = cls
    return found


class _Fake:
    """Duck-types the Discord objects the modal constructors read."""

    def __init__(self, i=1):
        self.id = i
        self.name = "test-name"
        self.display_name = "Test Name"
        self.mention = f"<@{i}>"
        self.roles = []
        self.categories = []
        self.members = []
        self.guild = self
        self.color = discord.Color.default()
        self.colour = self.color
        self.content = "hello"
        self.jump_url = "https://discord.com/channels/1/2/3"
        self.attachments = []
        self.embeds = []
        self.author = self

    def get_role(self, _id):
        return None

    def get_member(self, _id):
        return None

    def get_channel(self, _id):
        return None

    def __getattr__(self, item):
        return None


def _arg_for(param):
    name = param.name.lower()
    ann = param.annotation
    if param.default is not inspect.Parameter.empty:
        return param.default
    if name.startswith("current_") and name.endswith(("_role", "_category")):
        return discord.Object(id=1)  # what RoleSelect/ChannelSelect defaults accept
    if ann in (bool,) or name.startswith(("current_remove", "is_", "allow")):
        return False
    if ann is int or name.endswith(("_id", "_count")):
        return 1
    if ann is str or name.startswith(("current_", "default_")) or name in ("question", "url", "text"):
        return "x"
    if ann is dict or name in ("existing", "config"):
        return {}
    if ann is list or name.endswith(("_ids", "_urls", "_list", "options")):
        return []
    return _Fake()


@pytest.fixture(autouse=True)
def _no_database(monkeypatch):
    """Some modals prefill from guild settings; answer "not set" offline."""
    from database import db
    monkeypatch.setattr(db, "get_guild_setting", lambda *a, **k: "")
    monkeypatch.setattr(db, "set_guild_setting", lambda *a, **k: None)


def _build(cls):
    params = list(inspect.signature(cls.__init__).parameters.values())[1:]
    args = {p.name: _arg_for(p) for p in params if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)}
    return cls(**args)


def _walk(component, path, problems):
    if isinstance(component, dict):
        ctype = component.get("type")
        for key, limit in LIMITS.items():
            value = component.get(key)
            if isinstance(value, str) and len(value) > limit:
                problems.append(f"{path}.{key}: {len(value)} chars > {limit}: {value[:50]!r}")
        if ctype == 4:  # text input
            ph = component.get("placeholder")
            if isinstance(ph, str) and len(ph) > TEXT_INPUT_PLACEHOLDER_MAX:
                problems.append(f"{path}.placeholder: {len(ph)} > {TEXT_INPUT_PLACEHOLDER_MAX}")
            value, max_len = component.get("value"), component.get("max_length")
            if isinstance(value, str) and max_len and len(value) > max_len:
                problems.append(f"{path}.value: {len(value)} > max_length {max_len}")
        if component.get("min_values") == 0 and component.get("required", True):
            problems.append(f"{path}: min_values=0 on a required component (needs required=False)")
        options = component.get("options")
        if isinstance(options, list):
            if len(options) > MAX_OPTIONS:
                problems.append(f"{path}.options: {len(options)} > {MAX_OPTIONS}")
            for i, opt in enumerate(options):
                for key in ("label", "value", "description"):
                    v = opt.get(key)
                    if isinstance(v, str) and len(v) > OPTION_FIELD_MAX:
                        problems.append(f"{path}.options[{i}].{key}: {len(v)} > {OPTION_FIELD_MAX}")
        for key in ("component", "components"):
            child = component.get(key)
            if isinstance(child, list):
                for i, c in enumerate(child):
                    _walk(c, f"{path}.{key}[{i}]", problems)
            elif isinstance(child, dict):
                _walk(child, f"{path}.{key}", problems)


MODALS = _all_modal_classes()


def test_found_modals():
    assert len(MODALS) >= 20


@pytest.mark.parametrize("qualname", sorted(MODALS))
def test_modal_fits_discord_limits(qualname):
    modal = _build(MODALS[qualname])
    problems = []
    if not modal.title or len(modal.title) > MODAL_TITLE_MAX:
        problems.append(f"title {len(modal.title or '')} chars (1..{MODAL_TITLE_MAX})")
    payload = modal.to_components()
    if not 1 <= len(payload) <= MAX_TOP_LEVEL:
        problems.append(f"{len(payload)} top-level components (1..{MAX_TOP_LEVEL})")
    for i, comp in enumerate(payload):
        _walk(comp, f"components[{i}]", problems)
    assert not problems, "\n".join(problems)
