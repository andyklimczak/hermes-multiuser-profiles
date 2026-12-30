# Hermes Multiuser Profiles

Personal memory for a Hermes agent that talks to more than one person. Each participant gets a local Markdown profile, keyed by platform and stable user ID. A conversation is not a shared address book.

## How it feels

- “I’m a Mets fan.” The assistant can remember that without a separate request, consent prompt or announcement.
- “Actually I prefer shorter answers.” It can update the existing preference. “Forget that” removes the selected note from future recall.
- “Stop remembering things about me.” The assistant can pause new learning. Ask to resume later.
- “Remember that @Sam likes hiking.” This is about **someone else**. With an approval adapter, Sam can choose whether to keep it. Otherwise the assistant should not save it. A mention alone never grants access to Sam’s personal notes.

The model handles contextual learning during conversations, not passive monitoring or a second background LLM. A narrow local fast path recognizes a few standalone first-person favorites and fan statements when an authenticated native message is available. It does not promise perfect capture or classification. Keep sensitive details out of profiles.

## Remembering how to reply

The assistant can learn whether someone likes bullet points, one-liners, worked examples, step-by-step help or a little dry wit. It learns **reply preferences**, not personality labels. “I prefer bullet points” can set a default right away. “Give me bullets for this one” only changes that answer. A pattern of friendly sarcasm can invite a deadpan comeback when the mood fits, not when someone needs serious help.

For inferred defaults, the conversation model must flag the same cue on three distinct messages in 30 days. A different cue for the same category restarts the count. Inferred defaults lapse after 90 days without reinforcement. They never override a stated default. Preferences apply to the speaker alone. Ask “what reply style do you remember for me?” or “forget my humor preference” to inspect or clear them. No second model or history scan is involved.

## Remembering what happened (0.3)

- **Events and unfinished stories.** “I finally got out of Silver” is a moment, not a permanent rank. “I’m building a PC this weekend” can become a single natural follow-up when the subject comes up again. No timer, DM or unsolicited post.
- **Rapport.** The same dry wit can come from someone who enjoys debate or someone who wants encouragement. A joke is not permission to tease them.
- **Room lore.** A harmless shared phrase can become a callback once it occurs in three distinct messages from at least two speakers in that room. An operator can curate broader server traditions separately. Private stories never become shared lore automatically.
- **The assistant’s own track record.** A prediction, opinion, playful wager or piece of advice can be linked to a later reported result. Only wording present in a completed answer can be filed as the assistant's own. A bad prediction stays a bad prediction.
- **Knowing when to stop.** Reusing a story starts a cooldown. Clear feedback can reinforce a callback or put it away. Ask the assistant to drop a joke, forget a particular event or pause learning.

This starts with new conversations, not a scan of old logs. Most selection and feedback are model-driven; a few clear milestones and repetitions of nominated phrases are also recognized locally. See [the storage and privacy contract](plugins/memory/multiuser-profiles/README.md) for exact limits and how to disable these features.

## Install

For a POSIX Hermes installation with current per-turn author and bound gateway context support (target: Hermes 1.1.2):

```sh
# Set HERMES_HOME to the desired profile before installing.
export HERMES_HOME="$HOME/.hermes/profiles/my-agent"
./scripts/install.sh              # provider only
# OR, from a fresh checkout/install:
./scripts/install.sh --discord    # also install the optional consent adapter
```

Use `FORCE=1` to replace installed code after reviewing changes. The installer moves the previous code into a private backup and never replaces profiles. `HERMES_PLUGINS_DIR` overrides the install destination for manual packaging. User plugins belong directly under `$HERMES_HOME/plugins`, not the bundled `plugins/memory` tree.

Merge these keys into the profile's `config.yaml` without replacing other grants:

```yaml
memory:
  provider: multiuser-profiles
  memory_enabled: false
  user_profile_enabled: false
```

Enable `multiuser-profiles` in the profile’s plugin allowlist and include `memory` in the desired platform toolset. Keep global shared stores off for a public assistant. Reload the target profile and start a fresh agent without deleting transcripts. Inspect `hermes memory status` and `hermes multiuser-profiles status` under that same home.

## Platforms

The provider uses Hermes’s verified current speaker, session and platform. Ports must supply these through gateway context, not prompt text or model arguments. Unidentified turns, bot authors and background agents do not get personal memory. The provider alone has no network or chat-platform SDK dependency. Stable identifiers must fit the supported entity format; see [storage and lifecycle](plugins/memory/multiuser-profiles/README.md). Other transports are not certified automatically.

### Optional Discord adapter

Enable `multiuser_discord` under `plugins.enabled` and the `discord` platform toolset in addition to the provider. This adds only `multiuser_profile_suggest` and a native reaction listener. It requires an in-process Discord adapter, guild reaction events, message access and permission to post and react. No Hermes core patches or second bot token.

Only an explicit, direct request with a tagged human and short verbatim fact qualifies. The bot sends the consent prompt in the originating channel with only the subject mention enabled. Only that member’s ✅ or ❌ on that exact message in the same channel and server counts. Suggestions expire after seven days by default. Approval saves a **personal** fact, not permission to publish it. No cross-person approval actions are exposed to the model. Self-disclosures never go through this flow.

## Upgrading from 0.1

Back up the active home. Check `config.json` for an old absolute `root`; move the data under the correct profile and use `null` for the default. No bulk rewrite is required. Earlier unverified approval links are not actionable; do not automatically resubmit them. Old CLI impersonation flags and model-supplied actors, raw reads, substring edits and approval tools are intentionally retired. Remove obsolete tool instructions. A long-running gateway can cache provider modules by resolved directory even after a profile reload. Restart the owning gateway when safe, or use a fresh versioned directory inside the profile (outside the plugin scan), link it at `plugins/multiuser-profiles`, then recycle only the idle profile. Check the live handler registration in gateway logs; a fresh CLI sees disk, not the running gateway. The old repository fixtures describe the previous API, not a compatibility guarantee.
