# Hermes Multiuser Profiles

`multiuser-profiles` stores `USER.md`-like files for multiple users in
multi-user Hermes environments, such as a shared Discord server. Each user gets
their own local profile file, with auditable writes scoped to the right person.

It is designed for small shared spaces such as a Discord server with friends,
where Hermes needs to remember different preferences, corrections, and context
for different people.

- Local Markdown profiles
- Generic namespaced entities for Discord, Slack, CLI, or future platforms.
- JSONL audit logs for every profile mutation.
- Self-profile writes can happen directly.
- Third-party claims are staged for approval.

At runtime, the provider resolves the current speaker, mentioned users, and
shared channel or guild context into scoped profile files. Hermes can then read
those profiles, update the speaker's own profile from explicit statements, and
stage cross-user claims until the target user or an owner approves them.

The result is a transparent multi-user profile layer for Hermes: readable files,
bounded prompt context, and a durable audit trail.

## Repository Layout

```text
plugins/memory/multiuser-profiles/
  __init__.py      # Hermes MemoryProvider implementation
  cli.py           # hermes multiuser-profiles ... commands
  plugin.yaml      # Hermes plugin metadata
  README.md        # Provider-specific docs
scripts/install.sh # Copies provider into a Hermes plugin directory
tests/             # Standalone provider tests
```

## Install

From a clone of this repo:

```bash
./scripts/install.sh
```

By default this installs to:

```text
~/.hermes/plugins/memory/multiuser-profiles/
```

To install somewhere else:

```bash
HERMES_PLUGINS_DIR=/path/to/.hermes/plugins ./scripts/install.sh
```

If the provider is already installed, replace it explicitly:

```bash
FORCE=1 ./scripts/install.sh
```

Then select the provider:

```bash
hermes memory setup
```

Or configure it manually:

```yaml
memory:
  provider: multiuser-profiles
```

## Storage

The provider writes under the active Hermes profile home:

```text
$HERMES_HOME/multiuser-profiles/
  profiles/{namespace}/{entity_type}/{entity_id}.md
  events.jsonl
  pending.jsonl
  aliases.json
  config.json
```

Entity keys are:

```text
namespace/entity_type/entity_id
```

Examples:

```text
discord/user/123456789012345678
discord/guild/987654321098765432
discord/channel/555555555555555555
```

Profiles are Markdown files with a managed section that the provider updates.
You can still inspect and edit them directly when needed. Mutation history is
kept separately in `events.jsonl`, and pending third-party writes are tracked in
`pending.jsonl`.

## Memory Model

Users can update their own profile naturally:

```text
Bob: remember that I like short answers
Bob: actually I use Fedora now
Bob: forget that I like donuts
```

Claims about another user are staged instead of written immediately:

```text
Andy: remember Bob likes donuts
```

That creates a pending write for Bob. Bob, or a configured owner, can approve or
reject it. This prevents jokes, guesses, and casual third-party claims from
silently becoming someone else's durable profile.

## Supported Adapters

### Discord

Current support:

- User, guild, channel/thread, and mention-based context resolution.
- Reaction-based approval when Hermes forwards `MESSAGE_REACTION_ADD` events to
  the provider.

#### Reaction Approval

For a third-party claim:

```text
Andy: remember Bob likes donuts
```

Hermes should stage a pending write and can ask:

```text
@Bob should I remember that you like donuts? ✅ / ❌
```

The normal Discord approval flow is:

1. Hermes calls `multiuser_profile_add`, which creates a pending third-party
   memory write.
2. The bot sends an approval prompt mentioning the target user.
3. After Discord returns the sent `message_id` and `channel_id`, the gateway
   calls `multiuser_profile_bind_approval_message`.
4. The gateway adds ✅ / ❌ reactions to the approval prompt.
5. The target user's reaction triggers `handle_reaction_event(event)`.
6. The provider verifies the reacting `user_id` before approving or rejecting
   the pending write.

The provider cannot know the outbound Discord message ID before the gateway
sends the approval prompt, so binding must happen after send.

The binding tool accepts:

```json
{
  "pending_id": "...",
  "approval_message_id": "456",
  "approval_channel_id": "789",
  "approval_guild_id": "999"
}
```

`approval_guild_id` is optional. Reaction matching is primarily based on
`approval_message_id` and `approval_channel_id`.

If Hermes does not currently forward reaction events to memory providers, use
the CLI approval flow first or add a small gateway hook that calls
`handle_reaction_event`.

### Other Adapters

Other Hermes gateway platforms can be added by mapping their runtime IDs into
the same `namespace/entity_type/entity_id` format.

## Owner CLI

When the provider is active, Hermes can expose:

```bash
hermes multiuser-profiles status
hermes multiuser-profiles pending
hermes multiuser-profiles approve <id> --approver discord/user/<snowflake>
hermes multiuser-profiles reject <id> --approver discord/user/<snowflake>
hermes multiuser-profiles profile discord/user/<snowflake>
```

## Development

Run tests:

```bash
pytest -q
```

The tests run without a Hermes checkout by loading the provider directly from
`plugins/memory/multiuser-profiles/__init__.py`.
