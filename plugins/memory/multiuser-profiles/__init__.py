"""Local multi-entity profile memory provider for Hermes Agent.

This provider is intentionally simple: it stores durable profile notes in local
Markdown files, keeps append-only JSONL audit logs, and enforces scoped writes
so one user cannot silently modify another user's profile.
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # Hermes runtime
    from agent.memory_provider import MemoryProvider
except Exception:  # Standalone tests outside Hermes source
    class MemoryProvider:  # type: ignore[no-redef]
        pass


ENTITY_TYPES = {"user", "guild", "channel", "assistant", "group"}
ENTITY_PART_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
DISCORD_MENTION_RE = re.compile(r"<@!?([0-9]{5,32})>")
POSITIVE_REACTIONS = {"✅", "☑️", "👍", "+1", "yes", "y"}
NEGATIVE_REACTIONS = {"❌", "✖️", "👎", "-1", "no", "n"}
SECTION_START = "<!-- multiuser-profiles:start -->"
SECTION_END = "<!-- multiuser-profiles:end -->"


DEFAULT_CONFIG: dict[str, Any] = {
    "root": None,
    "maxInjectedChars": 4000,
    "maxMentionedUsers": 5,
    "captureMode": "explicit_plus_high_confidence",
    "thirdPartyWritePolicy": "approval",
    "approvalMode": "discord_reaction_when_available",
    "publicSlashCommands": False,
    "privateByDefault": True,
    "ownerIds": [],
}


@dataclass(frozen=True)
class Entity:
    namespace: str
    entity_type: str
    entity_id: str

    @classmethod
    def from_parts(cls, namespace: str, entity_type: str, entity_id: str) -> "Entity":
        entity = cls(namespace=namespace, entity_type=entity_type, entity_id=entity_id)
        entity.validate()
        return entity

    @classmethod
    def from_dict(cls, value: dict[str, Any], prefix: str = "") -> "Entity":
        return cls.from_parts(
            str(value[f"{prefix}namespace"]),
            str(value[f"{prefix}entity_type"]),
            str(value[f"{prefix}entity_id"]),
        )

    @classmethod
    def parse(cls, value: str) -> "Entity":
        parts = value.split("/", 2)
        if len(parts) != 3:
            raise ValueError("Entity must be formatted as namespace/entity_type/entity_id")
        return cls.from_parts(parts[0], parts[1], parts[2])

    def validate(self) -> None:
        if self.entity_type not in ENTITY_TYPES:
            raise ValueError(f"Unsupported entity_type: {self.entity_type}")
        for label, part in (
            ("namespace", self.namespace),
            ("entity_type", self.entity_type),
            ("entity_id", self.entity_id),
        ):
            if not ENTITY_PART_RE.match(part):
                raise ValueError(f"Invalid {label}: {part!r}")
            if ".." in part or "/" in part or "\\" in part:
                raise ValueError(f"Unsafe {label}: {part!r}")

    @property
    def key(self) -> str:
        return f"{self.namespace}/{self.entity_type}/{self.entity_id}"

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class MultiuserProfilesProvider(MemoryProvider):
    """Hermes memory provider backed by local Markdown profiles."""

    @property
    def name(self) -> str:
        return "multiuser-profiles"

    def __init__(self) -> None:
        self._session_id = ""
        self._hermes_home: Path | None = None
        self._root: Path | None = None
        self._config: dict[str, Any] = DEFAULT_CONFIG.copy()
        self._lock = threading.RLock()

    def is_available(self) -> bool:
        """Local files only; no network or credentials required."""
        return True

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        self._session_id = session_id
        hermes_home = kwargs.get("hermes_home") or os.environ.get("HERMES_HOME") or "."
        self._hermes_home = Path(str(hermes_home)).expanduser().resolve()
        self._root = self._resolve_root()
        self._ensure_storage()

    def get_config_schema(self) -> list[dict[str, Any]]:
        # Keep `hermes memory setup` fast. Advanced options live in config.json.
        return []

    def save_config(self, values: dict[str, Any], hermes_home: str) -> None:
        root = Path(hermes_home).expanduser().resolve() / "multiuser-profiles"
        root.mkdir(parents=True, exist_ok=True)
        config = DEFAULT_CONFIG.copy()
        config.update(values)
        if config.get("root") is None:
            config["root"] = str(root)
        (root / "config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        entity_props = {
            "namespace": {"type": "string", "description": "Platform namespace, e.g. discord"},
            "entity_type": {
                "type": "string",
                "enum": sorted(ENTITY_TYPES),
                "description": "Entity type to read or mutate",
            },
            "entity_id": {"type": "string", "description": "Stable platform/runtime ID"},
        }
        actor_target_props = {
            "actor_namespace": {"type": "string"},
            "actor_entity_type": {"type": "string", "enum": sorted(ENTITY_TYPES)},
            "actor_entity_id": {"type": "string"},
            "target_namespace": {"type": "string"},
            "target_entity_type": {"type": "string", "enum": sorted(ENTITY_TYPES)},
            "target_entity_id": {"type": "string"},
        }
        return [
            {
                "name": "multiuser_profile_read",
                "description": "Read a scoped local profile for one namespaced entity.",
                "parameters": {
                    "type": "object",
                    "properties": entity_props,
                    "required": ["namespace", "entity_type", "entity_id"],
                },
            },
            {
                "name": "multiuser_profile_add",
                "description": (
                    "Add a durable memory entry. Self-writes apply immediately; "
                    "third-party writes create pending approval unless force is allowed."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        **actor_target_props,
                        "content": {"type": "string", "description": "Compact profile entry"},
                        "source_message": {"type": "string"},
                        "approval_message_id": {"type": "string"},
                        "approval_channel_id": {"type": "string"},
                        "approval_guild_id": {"type": "string"},
                        "force": {"type": "boolean", "default": False},
                    },
                    "required": [
                        "actor_namespace",
                        "actor_entity_type",
                        "actor_entity_id",
                        "target_namespace",
                        "target_entity_type",
                        "target_entity_id",
                        "content",
                    ],
                },
            },
            {
                "name": "multiuser_profile_replace",
                "description": "Replace text in the actor's own profile or an admin-approved target profile.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        **actor_target_props,
                        "old_text": {"type": "string"},
                        "content": {"type": "string"},
                        "force": {"type": "boolean", "default": False},
                    },
                    "required": [
                        "actor_namespace",
                        "actor_entity_type",
                        "actor_entity_id",
                        "target_namespace",
                        "target_entity_type",
                        "target_entity_id",
                        "old_text",
                        "content",
                    ],
                },
            },
            {
                "name": "multiuser_profile_remove",
                "description": "Remove matching text from the actor's own profile or an admin-approved target profile.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        **actor_target_props,
                        "old_text": {"type": "string"},
                        "force": {"type": "boolean", "default": False},
                    },
                    "required": [
                        "actor_namespace",
                        "actor_entity_type",
                        "actor_entity_id",
                        "target_namespace",
                        "target_entity_type",
                        "target_entity_id",
                        "old_text",
                    ],
                },
            },
            {
                "name": "multiuser_profile_pending",
                "description": "List pending profile writes waiting for target-user or owner approval.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "namespace": {"type": "string"},
                        "entity_type": {"type": "string", "enum": sorted(ENTITY_TYPES)},
                        "entity_id": {"type": "string"},
                    },
                },
            },
            {
                "name": "multiuser_profile_bind_approval_message",
                "description": (
                    "Bind a pending third-party memory approval to a sent Discord message "
                    "so ✅ / ❌ reactions can approve/reject it."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pending_id": {"type": "string"},
                        "approval_message_id": {"type": "string"},
                        "approval_channel_id": {"type": "string"},
                        "approval_guild_id": {"type": "string"},
                    },
                    "required": ["pending_id", "approval_message_id", "approval_channel_id"],
                },
            },
            {
                "name": "multiuser_profile_approve",
                "description": "Approve a pending write. Only the target user or configured owners may approve.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pending_id": {"type": "string"},
                        **entity_props,
                    },
                    "required": ["pending_id", "namespace", "entity_type", "entity_id"],
                },
            },
            {
                "name": "multiuser_profile_reject",
                "description": "Reject a pending write. Only the target user or configured owners may reject.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "pending_id": {"type": "string"},
                        **entity_props,
                    },
                    "required": ["pending_id", "namespace", "entity_type", "entity_id"],
                },
            },
        ]

    def get_tools(self) -> list[dict[str, Any]]:
        """Compatibility alias for Hermes builds that ask providers for tools."""
        return self.get_tool_schemas()

    def handle_tool_call(self, tool_name: str, args: dict[str, Any], **kwargs: Any) -> str:
        try:
            if tool_name == "multiuser_profile_read":
                entity = Entity.from_dict(args)
                result = self.read_profile(entity)
            elif tool_name == "multiuser_profile_add":
                result = self.add_memory(
                    actor=self._actor(args),
                    target=self._target(args),
                    content=str(args["content"]),
                    source_message=str(args.get("source_message", "")),
                    force=bool(args.get("force", False)),
                    approval_message_id=args.get("approval_message_id"),
                    approval_channel_id=args.get("approval_channel_id"),
                    approval_guild_id=args.get("approval_guild_id"),
                )
            elif tool_name == "multiuser_profile_replace":
                result = self.replace_memory(
                    actor=self._actor(args),
                    target=self._target(args),
                    old_text=str(args["old_text"]),
                    content=str(args["content"]),
                    force=bool(args.get("force", False)),
                )
            elif tool_name == "multiuser_profile_remove":
                result = self.remove_memory(
                    actor=self._actor(args),
                    target=self._target(args),
                    old_text=str(args["old_text"]),
                    force=bool(args.get("force", False)),
                )
            elif tool_name == "multiuser_profile_pending":
                entity = Entity.from_dict(args) if {"namespace", "entity_type", "entity_id"} <= set(args) else None
                result = {"success": True, "pending": self.list_pending(entity)}
            elif tool_name == "multiuser_profile_bind_approval_message":
                result = self.bind_approval_message(
                    pending_id=str(args["pending_id"]),
                    approval_message_id=str(args["approval_message_id"]),
                    approval_channel_id=str(args["approval_channel_id"]),
                    approval_guild_id=args.get("approval_guild_id"),
                )
            elif tool_name == "multiuser_profile_approve":
                result = self.approve_pending(str(args["pending_id"]), Entity.from_dict(args))
            elif tool_name == "multiuser_profile_reject":
                result = self.reject_pending(str(args["pending_id"]), Entity.from_dict(args))
            else:
                result = {"success": False, "error": f"Unknown tool: {tool_name}"}
        except Exception as exc:
            result = {"success": False, "error": str(exc)}
        return json.dumps(result, ensure_ascii=False)

    def system_prompt_block(self) -> str:
        return (
            "MULTIUSER PROFILES\n"
            "Local scoped profiles are available through multiuser_profile_* tools. "
            "Use them for durable, explicit, high-confidence user preferences and corrections. "
            "Users may directly update only their own user profile unless configured as owners. "
            "Claims about another user must be staged for that target user's approval. "
            "Do not quote private profile notes unless directly relevant."
        )

    def prefetch(self, query: str, *, session_id: str = "", **kwargs: Any) -> str:
        entities = self.resolve_context_entities(query=query, metadata=kwargs)
        return self.render_context(entities)

    def queue_prefetch(self, query: str) -> None:
        return None

    def sync_turn(self, user: str, assistant: str, *, session_id: str = "", messages: Any = None) -> None:
        # Keep the Hermes sync contract non-blocking. The provider relies on
        # foreground tools for writes until Hermes exposes platform metadata.
        return None

    def on_session_end(self, messages: Any) -> None:
        return None

    def on_pre_compress(self, messages: Any) -> None:
        return None

    def on_memory_write(self, action: str, target: str, content: str) -> None:
        self._append_event(
            {
                "event": "built_in_memory_write_observed",
                "action": action,
                "target": target,
                "content": content,
            }
        )

    def shutdown(self) -> None:
        return None

    def read_profile(self, entity: Entity) -> dict[str, Any]:
        path = self._profile_path(entity)
        return {
            "success": True,
            "entity": entity.to_dict(),
            "profile": path.read_text(encoding="utf-8") if path.exists() else "",
            "path": str(path),
        }

    def add_memory(
        self,
        *,
        actor: Entity,
        target: Entity,
        content: str,
        source_message: str = "",
        force: bool = False,
        approval_message_id: Any = None,
        approval_channel_id: Any = None,
        approval_guild_id: Any = None,
    ) -> dict[str, Any]:
        content = self._clean_content(content)
        if not content:
            return {"success": False, "error": "content is required"}
        if self._can_mutate(actor, target, force):
            self._append_profile_entry(target, content)
            self._append_event(
                {
                    "event": "profile_add",
                    "actor": actor.to_dict(),
                    "target": target.to_dict(),
                    "content": content,
                    "source_message": source_message,
                }
            )
            return {"success": True, "status": "written", "entity": target.to_dict()}
        if self._config.get("thirdPartyWritePolicy") == "approval":
            pending = self._create_pending(
                actor=actor,
                target=target,
                content=content,
                source_message=source_message,
                approval_message_id=approval_message_id,
                approval_channel_id=approval_channel_id,
                approval_guild_id=approval_guild_id,
            )
            return {
                "success": True,
                "status": "pending",
                "pending": pending,
                "message": "Third-party profile write staged for target approval.",
            }
        return {"success": False, "error": "Third-party profile writes are not allowed"}

    def replace_memory(
        self,
        *,
        actor: Entity,
        target: Entity,
        old_text: str,
        content: str,
        force: bool = False,
    ) -> dict[str, Any]:
        if not self._can_mutate(actor, target, force):
            return {"success": False, "error": "Only the target user or configured owners may replace this profile"}
        old_text = self._clean_content(old_text)
        content = self._clean_content(content)
        path = self._profile_path(target)
        profile = self._profile_text(target)
        count = profile.count(old_text)
        if count == 0:
            return {"success": False, "error": "old_text did not match this profile"}
        if count > 1:
            return {"success": False, "error": "old_text matched multiple places; use a more specific substring"}
        path.write_text(profile.replace(old_text, content), encoding="utf-8")
        self._append_event(
            {
                "event": "profile_replace",
                "actor": actor.to_dict(),
                "target": target.to_dict(),
                "old_text": old_text,
                "content": content,
            }
        )
        return {"success": True, "status": "written", "entity": target.to_dict()}

    def remove_memory(self, *, actor: Entity, target: Entity, old_text: str, force: bool = False) -> dict[str, Any]:
        if not self._can_mutate(actor, target, force):
            return {"success": False, "error": "Only the target user or configured owners may remove this profile entry"}
        old_text = self._clean_content(old_text)
        path = self._profile_path(target)
        profile = self._profile_text(target)
        count = profile.count(old_text)
        if count == 0:
            return {"success": False, "error": "old_text did not match this profile"}
        if count > 1:
            return {"success": False, "error": "old_text matched multiple places; use a more specific substring"}
        path.write_text(profile.replace(old_text, "").replace("\n\n\n", "\n\n"), encoding="utf-8")
        self._append_event(
            {
                "event": "profile_remove",
                "actor": actor.to_dict(),
                "target": target.to_dict(),
                "old_text": old_text,
            }
        )
        return {"success": True, "status": "written", "entity": target.to_dict()}

    def list_pending(self, entity: Entity | None = None) -> list[dict[str, Any]]:
        active = self._pending_state()
        pending = [record for record in active.values() if record.get("state") == "pending"]
        if entity is not None:
            pending = [record for record in pending if record.get("target", {}) == entity.to_dict()]
        return sorted(pending, key=lambda record: record.get("created_at", ""))

    def bind_approval_message(
        self,
        pending_id: str,
        approval_message_id: str,
        approval_channel_id: str,
        approval_guild_id: Any = None,
    ) -> dict[str, Any]:
        pending_id = str(pending_id).strip()
        approval_message_id = str(approval_message_id).strip()
        approval_channel_id = str(approval_channel_id).strip()
        approval_guild_id_value = str(approval_guild_id).strip() if approval_guild_id is not None else ""

        if not pending_id:
            return {"success": False, "error": "pending_id is required"}
        if not approval_message_id:
            return {"success": False, "error": "approval_message_id is required"}
        if not approval_channel_id:
            return {"success": False, "error": "approval_channel_id is required"}

        record = self._pending_state().get(pending_id)
        if not record:
            return {"success": False, "error": f"Unknown pending id: {pending_id}"}
        if record.get("state") != "pending":
            return {"success": False, "error": f"Pending id {pending_id} is already {record.get('state')}"}

        old_message_id = str(record.get("approval_message_id", ""))
        old_channel_id = str(record.get("approval_channel_id", ""))
        old_guild_id = str(record.get("approval_guild_id", ""))

        same_message = (
            old_message_id == approval_message_id
            and old_channel_id == approval_channel_id
            and (not approval_guild_id_value or old_guild_id == approval_guild_id_value)
        )
        if same_message:
            return {
                "success": True,
                "pending_id": pending_id,
                "status": "bound",
                "approval_message_id": approval_message_id,
                "approval_channel_id": approval_channel_id,
            }

        update = {
            "id": pending_id,
            "state": "pending",
            "approval_message_id": approval_message_id,
            "approval_channel_id": approval_channel_id,
            "approval_guild_id": approval_guild_id_value,
        }
        self._append_pending(update)
        self._append_event(
            {
                "event": "approval_message_bound",
                "pending_id": pending_id,
                "old_approval_message_id": old_message_id,
                "old_approval_channel_id": old_channel_id,
                "old_approval_guild_id": old_guild_id,
                "approval_message_id": approval_message_id,
                "approval_channel_id": approval_channel_id,
                "approval_guild_id": approval_guild_id_value,
            }
        )
        return {
            "success": True,
            "pending_id": pending_id,
            "status": "bound",
            "approval_message_id": approval_message_id,
            "approval_channel_id": approval_channel_id,
        }

    def approve_pending(self, pending_id: str, approver: Entity) -> dict[str, Any]:
        record = self._require_pending(pending_id)
        target = Entity.from_parts(**record["target"])
        if not self._can_approve(approver, target):
            return {"success": False, "error": "Only the target user or configured owners may approve this memory"}
        self._append_profile_entry(target, str(record["content"]))
        resolution = {
            "id": pending_id,
            "state": "approved",
            "resolved_at": self._now(),
            "approver": approver.to_dict(),
        }
        self._append_pending(resolution)
        self._append_event(
            {
                "event": "pending_approved",
                "pending_id": pending_id,
                "approver": approver.to_dict(),
                "target": target.to_dict(),
                "content": record["content"],
            }
        )
        return {"success": True, "status": "approved", "entity": target.to_dict()}

    def reject_pending(self, pending_id: str, approver: Entity) -> dict[str, Any]:
        record = self._require_pending(pending_id)
        target = Entity.from_parts(**record["target"])
        if not self._can_approve(approver, target):
            return {"success": False, "error": "Only the target user or configured owners may reject this memory"}
        resolution = {
            "id": pending_id,
            "state": "rejected",
            "resolved_at": self._now(),
            "approver": approver.to_dict(),
        }
        self._append_pending(resolution)
        self._append_event(
            {
                "event": "pending_rejected",
                "pending_id": pending_id,
                "approver": approver.to_dict(),
                "target": target.to_dict(),
            }
        )
        return {"success": True, "status": "rejected", "entity": target.to_dict()}

    def handle_reaction_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """Process a Discord reaction event forwarded by a gateway hook.

        Expected keys: user_id, message_id, channel_id, guild_id, emoji.
        """
        user_id = str(event.get("user_id", ""))
        message_id = str(event.get("message_id", ""))
        channel_id = str(event.get("channel_id", ""))
        guild_id = str(event.get("guild_id", ""))
        emoji = self._emoji_name(event.get("emoji"))
        if not user_id or not message_id or not emoji:
            return {"success": False, "error": "user_id, message_id, and emoji are required"}

        matching = []
        for record in self.list_pending():
            if str(record.get("approval_message_id", "")) != message_id:
                continue
            expected_channel = str(record.get("approval_channel_id", ""))
            if expected_channel and expected_channel != channel_id:
                continue
            expected_guild = str(record.get("approval_guild_id", ""))
            if expected_guild and guild_id and expected_guild != guild_id:
                continue
            matching.append(record)
        if not matching:
            return {"success": False, "error": "No pending approval matched this reaction"}
        if len(matching) > 1:
            return {"success": False, "error": "Multiple pending approvals matched this reaction"}

        approver = Entity.from_parts("discord", "user", user_id)
        pending_id = str(matching[0]["id"])
        if emoji in POSITIVE_REACTIONS:
            return self.approve_pending(pending_id, approver)
        if emoji in NEGATIVE_REACTIONS:
            return self.reject_pending(pending_id, approver)
        return {"success": False, "error": f"Ignored non-approval reaction: {emoji}"}

    def resolve_context_entities(self, *, query: str = "", metadata: dict[str, Any] | None = None) -> list[Entity]:
        metadata = metadata or {}
        entities: list[Entity] = []
        namespace = str(metadata.get("namespace") or metadata.get("platform") or "discord")

        speaker = metadata.get("speaker") or metadata.get("user_id") or metadata.get("author_id")
        if speaker:
            entities.append(Entity.from_parts(namespace, "user", str(speaker)))

        for user_id in list(metadata.get("mentioned_user_ids") or [])[: int(self._config["maxMentionedUsers"])]:
            entities.append(Entity.from_parts(namespace, "user", str(user_id)))

        if not metadata.get("mentioned_user_ids"):
            for user_id in DISCORD_MENTION_RE.findall(query)[: int(self._config["maxMentionedUsers"])]:
                entities.append(Entity.from_parts("discord", "user", user_id))

        guild_id = metadata.get("guild_id")
        if guild_id:
            entities.append(Entity.from_parts(namespace, "guild", str(guild_id)))

        channel_id = metadata.get("channel_id") or metadata.get("thread_id")
        if channel_id:
            entities.append(Entity.from_parts(namespace, "channel", str(channel_id)))

        assistant_id = metadata.get("assistant_id")
        if assistant_id:
            entities.append(Entity.from_parts(namespace, "assistant", str(assistant_id)))

        deduped: dict[str, Entity] = {}
        for entity in entities:
            deduped.setdefault(entity.key, entity)
        return list(deduped.values())

    def render_context(self, entities: list[Entity]) -> str:
        max_chars = int(self._config["maxInjectedChars"])
        blocks: list[str] = []
        remaining = max_chars
        for entity in entities:
            profile = self._extract_managed_section(self._profile_text(entity)).strip()
            if not profile:
                continue
            header = f"[{entity.key}]"
            block = f"{header}\n{profile}"
            if len(block) > remaining:
                block = block[: max(0, remaining - 3)].rstrip() + "..."
            if block.strip():
                blocks.append(block)
                remaining -= len(block) + 2
            if remaining <= 0:
                break
        if not blocks:
            return ""
        return "MULTIUSER PROFILE CONTEXT (private; use only when relevant)\n" + "\n\n".join(blocks)

    def _resolve_root(self) -> Path:
        assert self._hermes_home is not None
        default_root = self._hermes_home / "multiuser-profiles"
        config_path = default_root / "config.json"
        config = DEFAULT_CONFIG.copy()
        if config_path.exists():
            config.update(json.loads(config_path.read_text(encoding="utf-8")))
        root_value = config.get("root")
        root = Path(str(root_value)).expanduser() if root_value else default_root
        if not root.is_absolute():
            root = self._hermes_home / root
        config["root"] = str(root)
        self._config = config
        return root.resolve()

    def _ensure_storage(self) -> None:
        assert self._root is not None
        (self._root / "profiles").mkdir(parents=True, exist_ok=True)
        (self._root / "aliases.json").touch(exist_ok=True)
        if not (self._root / "aliases.json").read_text(encoding="utf-8").strip():
            (self._root / "aliases.json").write_text("{}\n", encoding="utf-8")
        config_path = self._root / "config.json"
        if not config_path.exists():
            config_path.write_text(json.dumps(self._config, indent=2) + "\n", encoding="utf-8")
        for name in ("events.jsonl", "pending.jsonl"):
            (self._root / name).touch(exist_ok=True)

    def _profile_path(self, entity: Entity) -> Path:
        entity.validate()
        assert self._root is not None
        path = self._root / "profiles" / entity.namespace / entity.entity_type / f"{entity.entity_id}.md"
        resolved = path.resolve()
        profiles_root = (self._root / "profiles").resolve()
        if profiles_root not in resolved.parents:
            raise ValueError("Resolved profile path escaped profiles root")
        return resolved

    def _profile_text(self, entity: Entity) -> str:
        path = self._profile_path(entity)
        if path.exists():
            return path.read_text(encoding="utf-8")
        return self._default_profile(entity)

    def _default_profile(self, entity: Entity) -> str:
        return f"# {entity.key}\n\n{SECTION_START}\n{SECTION_END}\n"

    def _append_profile_entry(self, entity: Entity, content: str) -> None:
        with self._lock:
            path = self._profile_path(entity)
            path.parent.mkdir(parents=True, exist_ok=True)
            profile = self._profile_text(entity)
            managed = self._extract_managed_section(profile)
            entry = f"- {content}"
            if entry in managed.splitlines():
                return
            if SECTION_START not in profile or SECTION_END not in profile:
                profile = self._default_profile(entity)
                managed = ""
            new_managed = (managed.rstrip() + "\n" + entry + "\n").lstrip()
            profile = self._replace_managed_section(profile, new_managed)
            path.write_text(profile, encoding="utf-8")

    def _extract_managed_section(self, profile: str) -> str:
        if SECTION_START not in profile or SECTION_END not in profile:
            return profile
        start = profile.index(SECTION_START) + len(SECTION_START)
        end = profile.index(SECTION_END)
        return profile[start:end].strip("\n")

    def _replace_managed_section(self, profile: str, managed: str) -> str:
        start = profile.index(SECTION_START) + len(SECTION_START)
        end = profile.index(SECTION_END)
        return profile[:start] + "\n" + managed.rstrip() + "\n" + profile[end:]

    def _create_pending(
        self,
        *,
        actor: Entity,
        target: Entity,
        content: str,
        source_message: str,
        approval_message_id: Any = None,
        approval_channel_id: Any = None,
        approval_guild_id: Any = None,
    ) -> dict[str, Any]:
        record = {
            "id": uuid.uuid4().hex,
            "state": "pending",
            "created_at": self._now(),
            "actor": actor.to_dict(),
            "target": target.to_dict(),
            "content": content,
            "source_message": source_message,
            "approval_policy": "target_or_owner",
            "approval_message_id": str(approval_message_id or ""),
            "approval_channel_id": str(approval_channel_id or ""),
            "approval_guild_id": str(approval_guild_id or ""),
        }
        self._append_pending(record)
        self._append_event({"event": "pending_created", **record})
        return record

    def _pending_state(self) -> dict[str, dict[str, Any]]:
        assert self._root is not None
        state: dict[str, dict[str, Any]] = {}
        path = self._root / "pending.jsonl"
        if not path.exists():
            return state
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            pending_id = str(record["id"])
            current = state.get(pending_id, {})
            current.update(record)
            state[pending_id] = current
        return state

    def _require_pending(self, pending_id: str) -> dict[str, Any]:
        record = self._pending_state().get(pending_id)
        if not record:
            raise ValueError(f"Unknown pending id: {pending_id}")
        if record.get("state") != "pending":
            raise ValueError(f"Pending id {pending_id} is already {record.get('state')}")
        return record

    def _append_pending(self, record: dict[str, Any]) -> None:
        assert self._root is not None
        with self._lock:
            with (self._root / "pending.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    def _append_event(self, record: dict[str, Any]) -> None:
        assert self._root is not None
        event = {"timestamp": self._now(), **record}
        with self._lock:
            with (self._root / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")

    def _actor(self, args: dict[str, Any]) -> Entity:
        return Entity.from_parts(str(args["actor_namespace"]), str(args["actor_entity_type"]), str(args["actor_entity_id"]))

    def _target(self, args: dict[str, Any]) -> Entity:
        return Entity.from_parts(str(args["target_namespace"]), str(args["target_entity_type"]), str(args["target_entity_id"]))

    def _can_mutate(self, actor: Entity, target: Entity, force: bool = False) -> bool:
        if actor == target:
            return True
        return bool(force and self._is_owner(actor))

    def _can_approve(self, approver: Entity, target: Entity) -> bool:
        return approver == target or self._is_owner(approver)

    def _is_owner(self, entity: Entity) -> bool:
        owner_ids = {str(value) for value in self._config.get("ownerIds", [])}
        return entity.entity_id in owner_ids or entity.key in owner_ids

    def _clean_content(self, content: str) -> str:
        content = content.replace("\x00", "").strip()
        return re.sub(r"\s+", " ", content)

    def _emoji_name(self, emoji: Any) -> str:
        if isinstance(emoji, dict):
            return str(emoji.get("name") or emoji.get("id") or "")
        return str(emoji or "")

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()


def register(ctx: Any) -> None:
    """Entry point called by Hermes' memory plugin discovery system."""
    ctx.register_memory_provider(MultiuserProfilesProvider())
