# multiuser-profiles

`multiuser-profiles` stores `USER.md`-like files for multiple users in
multi-user Hermes environments, such as a shared Discord server. Each user gets
their own local profile file, with append-only JSONL logs for audit and
rollback.

Use it when a Hermes profile talks to more than one person and needs separate
local profile memory for each participant. The provider resolves namespaced
entities such as `discord/user/<snowflake>` or `discord/channel/<id>`, injects
bounded profile context, and applies safe mutation rules so users control their
own durable profile.

## Setup

Place this directory at:

```text
plugins/memory/multiuser-profiles/
```

Then select it like any Hermes memory provider:

```bash
hermes memory setup
```

Or configure it directly:

```yaml
memory:
  provider: multiuser-profiles
```

## Storage

By default data lives under the active Hermes profile:

```text
$HERMES_HOME/multiuser-profiles/
  profiles/{namespace}/{entity_type}/{entity_id}.md
  events.jsonl
  pending.jsonl
  aliases.json
  config.json
```

The provider always uses the `hermes_home` value passed by Hermes so profiles
remain profile-scoped.

Profiles are Markdown files with a managed section that the provider updates.
The append-only `events.jsonl` file records every mutation, and `pending.jsonl`
tracks third-party claims waiting for approval.

## Write Rules

- Users can directly write to their own profile.
- Owner IDs configured in `config.json` may force writes to any profile.
- Third-party claims are staged as pending approvals.
- Pending approvals can be resolved by the target user or an owner.
- Every mutation is appended to `events.jsonl`.

## Supported Adapters

### Discord

Current support:

- User, guild, channel/thread, and mention-based context resolution.
- Reaction-based approval when Hermes forwards `MESSAGE_REACTION_ADD` events to
  the provider.

#### Reaction Approval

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

A Hermes gateway hook or adapter enhancement can forward reaction payloads with:

```json
{
  "user_id": "123",
  "message_id": "456",
  "channel_id": "789",
  "guild_id": "999",
  "emoji": {"name": "✅"}
}
```

The provider verifies that the reacting user is the target user or configured
owner before approving or rejecting the pending write. Other users' reactions
are ignored.

### Other Adapters

Other Hermes gateway platforms can be supported by mapping their runtime IDs
into the same `namespace/entity_type/entity_id` format.

## Owner CLI

When active, Hermes can expose:

```bash
hermes multiuser-profiles status
hermes multiuser-profiles pending
hermes multiuser-profiles approve <id> --approver discord/user/<snowflake>
hermes multiuser-profiles reject <id> --approver discord/user/<snowflake>
hermes multiuser-profiles profile discord/user/<snowflake>
```
