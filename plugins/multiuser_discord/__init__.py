"""Optional Discord consent transport. No admin tools, token reads, or global bot instance."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import re
from pathlib import Path

TOOL = "multiuser_profile_suggest"
SCHEMA = {
    "name": TOOL,
    "description": "Only when explicitly asked to remember something about another tagged member. Sends one consent prompt in this channel. Never for self-disclosures. Use a short exact quote of the fact from the current speaker. Do not send a second prompt.",
    "parameters": {
        "type": "object",
        "properties": {
            "member_id": {
                "type": "string",
                "description": "ID of the mentioned subject, not the speaker.",
            },
            "quote": {
                "type": "string",
                "maxLength": 240,
                "description": "Exact short fact from this message, without the mention.",
            },
        },
        "required": ["member_id", "quote"],
        "additionalProperties": False,
    },
}
LOG = logging.getLogger(__name__)


def register(ctx):
    from hermes_constants import get_hermes_home

    from plugins.memory import import_provider_module

    home = Path(get_hermes_home()).resolve()
    core = import_provider_module("multiuser-profiles")
    # A profile-local versioned install can use a symlink, giving the long-running
    # gateway a fresh provider namespace without restarting unrelated profiles.
    package = (home / "plugins/multiuser-profiles").resolve()
    if (
        getattr(core, "VERSION", None) != "0.3.0"
        or Path(core.__file__).resolve().parent != package
        or home not in package.parents
    ):
        raise RuntimeError(
            "Install matching profile-local multiuser-profiles 0.3.0 first."
        )
    bridge = DiscordConsent(home, core)
    ctx.register_platform_handler("discord", bridge.connect)
    ctx.register_tool(
        name=TOOL,
        toolset="multiuser_discord",
        schema=SCHEMA,
        handler=bridge.suggest,
        check_fn=lambda: (home / "plugins/multiuser-profiles/__init__.py").is_file(),
        default_platforms=("discord",),
    )


class DiscordConsent:
    def __init__(self, home, core):
        self.home = home
        self.core = core
        self.bot = None
        self.loop = None

    def connect(self, native, adapter):
        if not native.intents.guild_reactions:
            raise RuntimeError("Discord guild reactions disabled")
        self.store = self.core.MultiuserProfilesProvider()
        self.store.initialize(
            "consent",
            platform="discord",
            hermes_home=self.home,
            agent_context="adapter",
        )
        self.loop = asyncio.get_running_loop()
        self.bot = native
        native.add_listener(self.reaction, "on_raw_reaction_add")
        LOG.info("Multiuser %s: Discord reaction handler registered", self.core.VERSION)

    def suggest(self, args, session_id="", **kw):
        from gateway.session_context import bound_turn_origin
        from hermes_constants import get_hermes_home

        try:
            ctx = self.core.runtime()
            if (
                not self.bot
                or not self.bot.is_ready()
                or not self.loop.is_running()
                or bound_turn_origin()
                or self.core.current_event() is None
                or Path(get_hermes_home()).resolve() != self.home
                or not session_id
                or ctx["ID"] != session_id
                or ctx["PLATFORM"] != "discord"
                or not all(
                    ctx[k].isdigit()
                    for k in ("ACTOR_ID", "MESSAGE_ID", "CHAT_ID", "SCOPE_ID")
                )
                or set(args) != {"member_id", "quote"}
            ):
                raise ValueError
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is self.loop:
                raise RuntimeError
            future = asyncio.run_coroutine_threadsafe(self._send(ctx, args), self.loop)
            try:
                return json.dumps(future.result(timeout=18))
            except concurrent.futures.TimeoutError:
                future.cancel()
                return json.dumps(
                    {
                        "success": False,
                        "error": "Delivery uncertain. Do not automatically retry.",
                    }
                )
        except Exception:
            return json.dumps(
                {
                    "success": False,
                    "error": "No verified new approval prompt. Use a direct request naming a member and an exact non-sensitive quote.",
                }
            )

    async def _send(self, ctx, args):
        import discord

        bot = self.bot
        channel = bot.get_channel(int(ctx["THREAD_ID"] or ctx["CHAT_ID"]))
        if not channel or str(channel.guild.id) != ctx["SCOPE_ID"]:
            raise ValueError
        source = await channel.fetch_message(int(ctx["MESSAGE_ID"]))
        if (
            source.author.bot
            or source.webhook_id
            or str(source.author.id) != ctx["ACTOR_ID"]
        ):
            raise ValueError
        subject = next(
            (
                m
                for m in source.mentions
                if str(m.id) == args["member_id"]
                and not m.bot
                and m.id != source.author.id
            ),
            None,
        )
        quote = self.core.safe_note(args["quote"])
        if (
            not subject
            or len(quote) > 240
            or quote not in source.content
            or not re.search(r"\b(?:remember|save|memorize)\b", source.content, re.I)
            or self.core.NO_SAVE.search(source.content)
            or any(c in quote for c in "<>`")
            or "\n" in source.content
            or source.content.lstrip().startswith(">")
        ):
            raise ValueError
        member = channel.guild.get_member(
            subject.id
        ) or await channel.guild.fetch_member(subject.id)
        if member.bot or not channel.permissions_for(member).view_channel:
            raise ValueError
        if self.core.runtime() != ctx:
            raise ValueError
        request = await asyncio.to_thread(
            self.store.stage,
            ctx["ACTOR_ID"],
            str(member.id),
            quote,
            scope=ctx["SCOPE_ID"],
            channel=str(channel.id),
            source=ctx["MESSAGE_ID"],
        )
        try:
            msg = await channel.send(
                f"{member.mention} Save this to your personal profile? “{discord.utils.escape_markdown(quote)}” React ✅ to save or ❌ to decline.",
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False, users=[member], replied_user=False
                ),
            )
            await asyncio.to_thread(self.store.bind, request, str(msg.id))
        except Exception:
            await asyncio.to_thread(self.store.bind, request, "")
            raise
        for emoji in ("✅", "❌"):
            try:
                await msg.add_reaction(emoji)
            except discord.HTTPException:
                break
        return {
            "success": True,
            "status": "pending",
            "prompt_sent": True,
            "message": "Awaiting consent. Do not repeat the prompt.",
        }

    async def reaction(self, payload):
        import discord

        emoji = payload.emoji.name
        if (
            not payload.guild_id
            or payload.emoji.id is not None
            or emoji not in ("✅", "❌")
            or payload.user_id == self.bot.user.id
        ):
            return
        if payload.member is None or payload.member.bot:
            return
        status = await asyncio.to_thread(
            self.store.resolve,
            member=str(payload.user_id),
            scope=str(payload.guild_id),
            channel=str(payload.channel_id),
            message_id=str(payload.message_id),
            accept=emoji == "✅",
        )
        if not status:
            return
        channel = self.bot.get_channel(payload.channel_id)
        if not channel or channel.guild.id != payload.guild_id:
            return
        try:
            await channel.get_partial_message(payload.message_id).reply(
                "✅ Saved." if status == "approved" else "❌ Not saved.",
                allowed_mentions=discord.AllowedMentions.none(),
                mention_author=False,
            )
        except discord.HTTPException:
            LOG.warning("Consent recorded, but unable to confirm in channel.")
