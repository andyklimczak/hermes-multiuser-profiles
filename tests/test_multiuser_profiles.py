from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def load_module():
    root = Path(__file__).resolve().parents[1]
    path = root / "plugins" / "memory" / "multiuser-profiles" / "__init__.py"
    spec = importlib.util.spec_from_file_location("multiuser_profiles_provider", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def provider(tmp_path):
    module = load_module()
    instance = module.MultiuserProfilesProvider()
    instance.initialize("test-session", hermes_home=str(tmp_path))
    return module, instance


def test_self_write_creates_profile_and_event(tmp_path):
    module, instance = provider(tmp_path)
    bob = module.Entity.from_parts("discord", "user", "100")

    result = instance.add_memory(actor=bob, target=bob, content="Bob likes donuts.")

    assert result["success"] is True
    assert result["status"] == "written"
    profile = instance.read_profile(bob)["profile"]
    assert "- Bob likes donuts." in profile
    events = (tmp_path / "multiuser-profiles" / "events.jsonl").read_text()
    assert '"profile_add"' in events


def test_third_party_write_is_pending_until_target_approves(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")

    result = instance.add_memory(
        actor=andy,
        target=bob,
        content="Bob likes donuts.",
        approval_message_id="m1",
        approval_channel_id="c1",
    )

    assert result["success"] is True
    assert result["status"] == "pending"
    assert "Bob likes donuts." not in instance.read_profile(bob)["profile"]

    pending_id = result["pending"]["id"]
    approved = instance.approve_pending(pending_id, bob)

    assert approved["success"] is True
    assert "- Bob likes donuts." in instance.read_profile(bob)["profile"]
    assert instance.list_pending() == []


def test_non_target_reaction_cannot_approve_pending_write(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    alice = module.Entity.from_parts("discord", "user", "3")
    result = instance.add_memory(
        actor=andy,
        target=bob,
        content="Bob likes donuts.",
        approval_message_id="m1",
        approval_channel_id="c1",
    )

    denied = instance.approve_pending(result["pending"]["id"], alice)

    assert denied["success"] is False
    assert "Only the target user" in denied["error"]
    assert "Bob likes donuts." not in instance.read_profile(bob)["profile"]


def test_discord_reaction_approves_only_matching_target(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    instance.add_memory(
        actor=andy,
        target=bob,
        content="Bob likes donuts.",
        approval_message_id="m1",
        approval_channel_id="c1",
    )

    ignored = instance.handle_reaction_event(
        {"user_id": "3", "message_id": "m1", "channel_id": "c1", "emoji": {"name": "✅"}}
    )
    assert ignored["success"] is False

    approved = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "m1", "channel_id": "c1", "emoji": {"name": "✅"}}
    )
    assert approved["success"] is True
    assert "- Bob likes donuts." in instance.read_profile(bob)["profile"]


def test_pending_without_bound_message_does_not_reaction_approve(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")

    result = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "m1", "channel_id": "c1", "emoji": {"name": "✅"}}
    )

    assert result["success"] is False
    assert "No pending approval matched" in result["error"]
    assert "Bob likes donuts." not in instance.read_profile(bob)["profile"]


def test_bind_approval_message_allows_target_reaction_approval(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]

    bound = instance.bind_approval_message(pending_id, "m1", "c1", "g1")
    approved = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "m1", "channel_id": "c1", "guild_id": "g1", "emoji": {"name": "✅"}}
    )

    assert bound == {
        "success": True,
        "pending_id": pending_id,
        "status": "bound",
        "approval_message_id": "m1",
        "approval_channel_id": "c1",
    }
    assert approved["success"] is True
    assert approved["status"] == "approved"
    assert "- Bob likes donuts." in instance.read_profile(bob)["profile"]


def test_bound_approval_message_allows_target_reaction_rejection(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]

    instance.bind_approval_message(pending_id, "m1", "c1")
    rejected = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "m1", "channel_id": "c1", "emoji": {"name": "❌"}}
    )

    assert rejected["success"] is True
    assert rejected["status"] == "rejected"
    assert "Bob likes donuts." not in instance.read_profile(bob)["profile"]
    assert instance.list_pending() == []


def test_bind_approval_message_is_idempotent_for_same_message(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]

    first = instance.bind_approval_message(pending_id, "m1", "c1", "g1")
    second = instance.bind_approval_message(pending_id, "m1", "c1", "g1")

    assert first["success"] is True
    assert second == first
    events = (tmp_path / "multiuser-profiles" / "events.jsonl").read_text()
    assert events.count('"approval_message_bound"') == 1


def test_bind_approval_message_missing_pending_returns_false(tmp_path):
    _module, instance = provider(tmp_path)

    result = instance.bind_approval_message("missing", "m1", "c1")

    assert result["success"] is False
    assert "Unknown pending id" in result["error"]


def test_bind_approval_message_after_approval_returns_false(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]
    instance.approve_pending(pending_id, bob)

    bound = instance.bind_approval_message(pending_id, "m1", "c1")

    assert bound["success"] is False
    assert "already approved" in bound["error"]


def test_rebinding_pending_record_logs_old_new_ids_and_new_message_approves(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]

    instance.bind_approval_message(pending_id, "old-m", "old-c", "old-g")
    rebound = instance.bind_approval_message(pending_id, "new-m", "new-c", "new-g")
    old_reaction = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "old-m", "channel_id": "old-c", "guild_id": "old-g", "emoji": {"name": "✅"}}
    )
    new_reaction = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "new-m", "channel_id": "new-c", "guild_id": "new-g", "emoji": {"name": "✅"}}
    )

    assert rebound["success"] is True
    assert old_reaction["success"] is False
    assert new_reaction["success"] is True
    assert "- Bob likes donuts." in instance.read_profile(bob)["profile"]

    events = (tmp_path / "multiuser-profiles" / "events.jsonl").read_text()
    assert '"old_approval_message_id": "old-m"' in events
    assert '"approval_message_id": "new-m"' in events


def test_rebinding_without_guild_clears_old_guild_id(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]

    instance.bind_approval_message(pending_id, "old-m", "old-c", "old-g")
    instance.bind_approval_message(pending_id, "new-m", "new-c")
    approved = instance.handle_reaction_event(
        {"user_id": "2", "message_id": "new-m", "channel_id": "new-c", "guild_id": "new-g", "emoji": {"name": "✅"}}
    )

    assert approved["success"] is True
    assert "- Bob likes donuts." in instance.read_profile(bob)["profile"]


def test_bind_approval_message_tool_call_returns_compact_json(tmp_path):
    module, instance = provider(tmp_path)
    andy = module.Entity.from_parts("discord", "user", "1")
    bob = module.Entity.from_parts("discord", "user", "2")
    result = instance.add_memory(actor=andy, target=bob, content="Bob likes donuts.")
    pending_id = result["pending"]["id"]

    raw = instance.handle_tool_call(
        "multiuser_profile_bind_approval_message",
        {
            "pending_id": pending_id,
            "approval_message_id": "m1",
            "approval_channel_id": "c1",
            "approval_guild_id": "g1",
        },
    )

    assert json.loads(raw) == {
        "success": True,
        "pending_id": pending_id,
        "status": "bound",
        "approval_message_id": "m1",
        "approval_channel_id": "c1",
    }


def test_bind_approval_message_tool_is_advertised(tmp_path):
    _module, instance = provider(tmp_path)

    schemas = {schema["name"]: schema for schema in instance.get_tools()}

    assert "multiuser_profile_bind_approval_message" in schemas
    schema = schemas["multiuser_profile_bind_approval_message"]
    assert "sent Discord message" in schema["description"]
    assert schema["parameters"]["required"] == ["pending_id", "approval_message_id", "approval_channel_id"]


def test_rejects_path_traversal_entity_ids(tmp_path):
    module, _instance = provider(tmp_path)

    try:
        module.Entity.from_parts("discord", "user", "../bad")
    except ValueError as exc:
        assert "Invalid entity_id" in str(exc) or "Unsafe entity_id" in str(exc)
    else:
        raise AssertionError("Expected unsafe entity id to be rejected")


def test_context_rendering_is_bounded_and_separates_entities(tmp_path):
    module, instance = provider(tmp_path)
    bob = module.Entity.from_parts("discord", "user", "2")
    guild = module.Entity.from_parts("discord", "guild", "99")
    instance.add_memory(actor=bob, target=bob, content="Bob likes concise answers.")
    instance.add_memory(actor=guild, target=guild, content="This guild avoids spoilers.")

    context = instance.render_context([bob, guild])

    assert "discord/user/2" in context
    assert "discord/guild/99" in context
    assert "Bob likes concise answers." in context
    assert "This guild avoids spoilers." in context


def test_tool_call_returns_json(tmp_path):
    _module, instance = provider(tmp_path)

    raw = instance.handle_tool_call(
        "multiuser_profile_add",
        {
            "actor_namespace": "discord",
            "actor_entity_type": "user",
            "actor_entity_id": "2",
            "target_namespace": "discord",
            "target_entity_type": "user",
            "target_entity_id": "2",
            "content": "Bob likes donuts.",
        },
    )

    result = json.loads(raw)
    assert result["success"] is True
    assert result["status"] == "written"
