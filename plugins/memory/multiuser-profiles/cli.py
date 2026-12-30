"""CLI helpers for the multiuser-profiles memory provider."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any


def _load_provider_module() -> Any:
    module_path = Path(__file__).with_name("__init__.py")
    spec = importlib.util.spec_from_file_location(
        "multiuser_profiles_provider", module_path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load multiuser-profiles provider module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _provider() -> Any:
    module = _load_provider_module()
    provider = module.MultiuserProfilesProvider()
    from hermes_constants import get_hermes_home

    hermes_home = get_hermes_home()
    provider.initialize("cli", hermes_home=hermes_home)
    return provider, module


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _handle(args: Any) -> None:
    provider, module = _provider()
    command = getattr(args, "multiuser_profiles_command", None)
    if command == "status":
        _print_json(
            {
                "provider": provider.name,
                "version": module.VERSION,
                "available": provider.is_available(),
                "conversation_memory": bool(provider._config.get("conversationMemory")),
                "tools": [item["name"] for item in provider.get_tool_schemas()],
                "root": str(provider._root),
                "pending": len(provider.list_pending()),
            }
        )
    elif command == "pending":
        _print_json(provider.list_pending())
    elif command == "profile":
        entity = module.Entity.parse(args.entity)
        result = provider.read_profile(entity)
        if args.json:
            _print_json(result)
        else:
            print(result["profile"])
    else:
        raise SystemExit("Usage: hermes multiuser-profiles <status|pending|profile>")


def register_cli(subparser: Any) -> None:
    subs = subparser.add_subparsers(dest="multiuser_profiles_command")

    subs.add_parser("status", help="Show provider status")
    subs.add_parser("pending", help="List pending profile writes")

    profile = subs.add_parser("profile", help="Print a profile by entity")
    profile.add_argument("entity", help="Entity: namespace/entity_type/entity_id")
    profile.add_argument(
        "--json",
        action="store_true",
        help="Print JSON metadata as well as profile content",
    )

    subparser.set_defaults(func=_handle)
