"""CLI helpers for the multiuser-profiles memory provider."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any


def _load_provider_module() -> Any:
    module_path = Path(__file__).with_name("__init__.py")
    spec = importlib.util.spec_from_file_location("multiuser_profiles_provider", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load multiuser-profiles provider module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _provider() -> Any:
    module = _load_provider_module()
    provider = module.MultiuserProfilesProvider()
    hermes_home = os.environ.get("HERMES_HOME") or "."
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
                "available": provider.is_available(),
                "root": str(provider._root),
                "pending": len(provider.list_pending()),
            }
        )
    elif command == "pending":
        _print_json(provider.list_pending())
    elif command == "approve":
        approver = module.Entity.parse(args.approver)
        _print_json(provider.approve_pending(args.pending_id, approver))
    elif command == "reject":
        approver = module.Entity.parse(args.approver)
        _print_json(provider.reject_pending(args.pending_id, approver))
    elif command == "profile":
        entity = module.Entity.parse(args.entity)
        result = provider.read_profile(entity)
        if args.json:
            _print_json(result)
        else:
            print(result["profile"])
    else:
        raise SystemExit("Usage: hermes multiuser-profiles <status|pending|approve|reject|profile>")


def register_cli(subparser: Any) -> None:
    subs = subparser.add_subparsers(dest="multiuser_profiles_command")

    subs.add_parser("status", help="Show provider status")
    subs.add_parser("pending", help="List pending profile writes")

    approve = subs.add_parser("approve", help="Approve a pending profile write")
    approve.add_argument("pending_id")
    approve.add_argument("--approver", required=True, help="Approver entity: namespace/entity_type/entity_id")

    reject = subs.add_parser("reject", help="Reject a pending profile write")
    reject.add_argument("pending_id")
    reject.add_argument("--approver", required=True, help="Approver entity: namespace/entity_type/entity_id")

    profile = subs.add_parser("profile", help="Print a profile by entity")
    profile.add_argument("entity", help="Entity: namespace/entity_type/entity_id")
    profile.add_argument("--json", action="store_true", help="Print JSON metadata as well as profile content")

    subparser.set_defaults(func=_handle)
