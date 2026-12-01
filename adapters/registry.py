"""Discover trusted adapters distributed inside this package, in declared display order."""
import importlib
import pkgutil
import re
from ._base import Participant


def discover():
    found = []
    for item in pkgutil.iter_modules(importlib.import_module(__package__).__path__):
        if item.name.startswith("_") or item.name == "registry" or item.ispkg:
            continue
        adapter = getattr(importlib.import_module(f"{__package__}.{item.name}"), "ADAPTER", None)
        if not isinstance(adapter, Participant) or item.name != adapter.id or not re.fullmatch("[a-z][a-z0-9_]*", adapter.id):
            raise ValueError(f"Invalid participant registration in {item.name}")
        found.append(adapter)
    return {entry.id: entry for entry in sorted(found, key=lambda entry: (entry.order, entry.id))}


REGISTRY = discover()


def participant_info():
    return [
        {"id": a.id, "label": a.label, "color": a.color, "dark_color": a.dark_color,
         "fill": a.fill or a.color, "dark_fill": a.dark_fill or a.dark_color,
         "character": a.character, "kind": a.kind, "cli_name": a.cli_name, "usage_note": a.usage_note,
         "default_enabled": a.default_enabled, "capabilities": a.capabilities()}
        for a in REGISTRY.values()
    ]


public_registry = participant_info
