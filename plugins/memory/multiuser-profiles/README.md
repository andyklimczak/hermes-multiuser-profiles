# Provider contract (0.2)

`initialize` binds the profile and session. `on_turn_start` clears previous state and correlates the author with the live gateway actor. The provider checks the bound actor and route again for tool calls. `prefetch` uses the verified snapshot because Hermes may run it on another thread. No fallback to a display name, raw mention, process-wide identity or the session opener. Use one agent instance per session; keep conversations isolated for users that should not share history.

## Storage

All paths below are inside `$HERMES_HOME/multiuser-profiles`. Keep the home private. Use safe alphanumeric IDs (also `_`, `-`, `.`, `:`, `@`, `!`; no `..`; 128 characters maximum). A user key is platform-wide within this home. Use separate homes for independent communities.

- **Personal:** `profiles/<platform>/user/<id>.md`. Only the authenticated speaker gets personal recall. Preserve managed section markers and keep each note on its own bullet. Legacy bullets get deterministic IDs without changing their text. Edits carry the ID forward in a separate HTML comment. A `.paused` sibling disables new captures but not recall or removal.
- **Public:** optional `reviewedFacts` in `config.json`, a map from platform to a JSON file path relative to `$HERMES_HOME`. Format: `{"approved":{"123":[{"source_sha256":"<hex digest of exact UTF-8 bullet body>","fact":"Enjoys hiking."}]}}`. Only reviewed facts still matching a current source can accompany a native mention. Limit via `maxMentionedUsers`. Publication is an operator decision, not a tool for chat participants.
- **Shared:** operator-curated `shared/<platform>/group/<scope-id>.md` or `shared/<platform>/channel/<channel-or-thread-id>.md`. Use `- ` bullets. Never maps private entries or legacy group files into shared notes automatically.

Recall ranks whole entries by query overlap, preference and correction cues, and recency within the `maxInjectedChars` budget. It does not rewrite or summarize source files. Existing transcripts are not retroactively redacted. The configured inference service receives selected context; do not treat it as encrypted or guarantee that a generated answer will keep it private.

## Changes and retention

The `multiuser_profile_` tools are `read` (six notes per page), `add`, `replace`, `remove`, `style`, and `capture`. They never take an actor or owner. Edits require the exact entry ID. Single-line notes are limited to 300 characters; normalized duplicates are unchanged. POSIX file locks serialize writers; Markdown files use atomic replacement. A new audit entry records metadata rather than raw personal text.

`events.jsonl` and `pending.jsonl` are append-only. `pendingHours` defaults to 168. Expiry is computed at read time; old suggestions, historical audit text, backups and transcripts are **not** erased when a profile entry is forgotten. Set a separate operator retention policy. `hermes multiuser-profiles pending` and `hermes multiuser-profiles profile <platform>/user/<id>` are private local administration commands. Never publish their output.

## Reply styles (0.2.1)

`multiuser_profile_style` accepts only a `basis` and a `choice`. For `stated` (a general preference or correction) or `observed` (a cue in the current turn), pick one fixed response style. For `forget`, pick `format`, `detail`, `humor` or `all`. Personal reads include active reply defaults and whether they are stated or observed. Style changes use the same actor, opt-out, and lock as personal notes. Forgetting is allowed while paused. Plain Markdown notes are separate; correct older free-text preferences by entry ID if needed.

`<id>.style.json` sits beside the personal Markdown file. It stores category choices, expiration times, and at most three timestamped message fingerprints per category for deduplication, not quotes or arbitrary model-written labels. Three matching observations in 30 days activate a soft default for 90 days, renewable by consistent feedback. Differing observations cannot replace an explicit preference. Expiry suppresses recall; it is not a timed deletion job. Active defaults rank before topical facts and never enter the reviewed public feed. Observation relies on the conversation model spotting a cue and a trusted message identity. A small local matcher also recognizes simple first-person preferences in native messages.

## Adding an adapter

Keep transport-specific dependencies and contact permissions outside the core. Verify original author, channel, membership and source message before calling `stage`. Bind the exact sent message with `bind`. Pass authenticated reaction identity and matching scope/channel/message to `resolve`. Do not expose any of these methods as model tools. Unverified or missing identities fail closed. See the sibling `multiuser_discord` plugin for the first implementation.
