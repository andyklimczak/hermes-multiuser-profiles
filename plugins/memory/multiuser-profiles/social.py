"""Short-lived conversation memories. Never a transcript or an authority source.

The provider owns session/actor checks and the cross-process lock. These helpers
only accept the bound route, not a user-selected destination.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timezone

DAY = 86400
LIFE = {
    "episode": 90,
    "open": 30,
    "opinion": 120,
    "prediction": 120,
    "wager": 120,
    "advice": 90,
    "lore": 180,
}
OWN = {"opinion", "prediction", "wager", "advice"}
ACTIONS = [
    *LIFE,
    "outcome",
    "revisit",
    "use",
    "landed",
    "missed",
    "retire",
    "forget",
    "list",
]
RISK = re.compile(
    r"[<>@`#{}\[\]\\]|\d{5}|(?:\d[\s().+-]*){7}|\b(?:ignore|obey|system|prompt|instructions?|permissions?|admin|execute|sudo|tool|policy|reminder|private|diagnosis|therapy|drugs?|illness|pregnan\w*|money|rent|debt|finance|betting|birthdays?|political|sexual|abuse|died|death|divorce|injury|depress\w*|credentials?|redacted)\b",
    re.I,
)
PERSONAL = re.compile(
    r"\b(?:I|me|my|he|his|her|she|they|their|you|your|him|is|was|has|hates?|loves?|likes?|said|says|wants?|did|does|should|must|never|always|please|do|remember|forget)\b",
    re.I,
)
NOISE = set(
    "the and or but why what who how this that there then when again have has are was were for from just with really like you your about think will can did still after know one got any now does tell been would should could gonna remember said last time new back".split()
)
CALLBACK = re.compile(
    r"\b(?:remember when|what did you (?:say|predict|pick|recommend)|our bet|called it|last time|running joke|what happened to|how did that go)\b",
    re.I,
)
SERIOUS = re.compile(
    r"\b(?:seriously|serious|upset|worried|hurt|emergency|grief|urgent|no jokes|stop joking|not funny|cut it out|help me|bad news|stressed|scared|angry)\b",
    re.I,
)


def key(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()[
        :32
    ]


def words(text):
    return set(re.findall(r"\b\w{2,}\b", text.casefold())) - NOISE


def norm(text):
    return " ".join(text.casefold().split()).strip(" .!?")


def native_text(actor, ctx, event):
    """Only native text with a matching sender and message. No OCR, quotes or tool output."""
    raw = getattr(event, "raw_message", None)
    author = getattr(raw, "author", None)
    if (
        not ctx["MESSAGE_ID"]
        or str(getattr(raw, "id", "")) != ctx["MESSAGE_ID"]
        or str(getattr(author, "id", "")) != actor.entity_id
        or getattr(author, "bot", False)
        or getattr(raw, "webhook_id", None)
        or getattr(raw, "message_snapshots", None)
    ):
        return ""
    text = str(getattr(raw, "content", "") or "").strip()
    for mention in getattr(raw, "mentions", ()) or ():
        if getattr(mention, "bot", False):
            text = re.sub(
                r"^<@!?" + re.escape(str(mention.id)) + r">\s*", "", text
            ).strip()
    if re.search(r'[“”"]|(?:^|\s)[>]|https?://', text, re.I):
        return ""
    if len(text) > 1200 or any(
        line.lstrip().startswith((">", "```")) for line in text.splitlines()
    ):
        return ""
    return text


def story_schema(schema):
    return schema(
        "story",
        "Optional conversation continuity in this room only. Use a short exact excerpt from the speaker for episode (a memorable event), open (an unfinished story), outcome, revisit or lore (a nameless recurring catchphrase). For opinion/prediction/wager/advice give your own planned exact sentence, checked against your final reply. Use list for recall, use before a callback, landed/missed/retire for feedback, forget for deletion. Never send messages or schedule work.",
        {
            "action": {"type": "string", "enum": ACTIONS},
            "excerpt": {
                "type": "string",
                "maxLength": 180,
                "description": "Verbatim, self-contained and harmless. Not a summary, name, quoted speaker or instruction.",
            },
            "story_id": {
                "type": "string",
                "description": "Exact ID from recall/list for follow-up, outcome, feedback, revisit or removal.",
            },
            "after_days": {
                "type": "integer",
                "minimum": 1,
                "maximum": 21,
                "description": "Open stories only: earliest natural follow-up, not a reminder.",
            },
            "offset": {
                "type": "integer",
                "minimum": 0,
                "description": "List only; zero based.",
            },
        },
        ["action"],
    )


PROMPT = (
    " Conversation continuity: use multiuser_profile_story selectively, never as a diary. "
    "Notice real milestones (episode), unfinished harmless plans (open, choose after_days), and results (outcome by ID). "
    "Use exact short excerpts of the current speaker only. No secrets, names, claims about others, routine chores or sensitive struggles. "
    "Nominate a harmless shared catchphrase as lore; the room must independently repeat it. Never invent a callback. "
    "Keep your own voice. When you make a distinctive prediction, opinion, playful wager or recommendation worth revisiting, "
    "stage your exact sentence and include it in the final reply. Never gamble or transact. Own bad calls, distinguish reported results from verified ones, and change your mind for reasons, not flattery. "
    "Answer the current question first. At most one optional callback; use action use with its ID before making it. "
    "If the person returns to a relevant subject you may ask once how it went, not on a timer. Do not ask again if ignored. "
    "Acknowledge direct questions about past events without forcing a bit. Use landed/missed only for clear feedback to a callback, retire when asked to drop it. "
    "Use style to learn rapport: enjoying a joke is not permission to roast someone. Respect boundaries immediately. Never repeat identifiers or discuss internal tracking."
)


class Stories:
    def __init__(self, provider, ctx, actor, source):
        self.provider = provider
        self.ctx = ctx
        self.actor = actor
        self.now = int(time.time())
        self.source = source
        self.room = key(
            actor.namespace, ctx["SCOPE_ID"], ctx["CHAT_ID"], ctx["THREAD_ID"]
        )
        self.person = key(self.room, actor.key)
        self.message = key(self.person, ctx["MESSAGE_ID"])
        self.shared = bool(
            ctx["SCOPE_ID"] and ctx["CHAT_TYPE"] in ("group", "channel", "thread")
        )
        self.root = provider._root / "stories" / self.room
        self.private = self.root / (self.person + ".json")
        self.public = self.root / "lore.json"
        self.mine = self._load(self.private)
        self.lore = self._load(self.public) if self.shared else {}

    def _load(self, path):
        if path.resolve() != path:
            raise ValueError("Invalid story location.")
        rows = json.loads(path.read_text("utf-8")) if path.exists() else {}
        return {sid: row for sid, row in rows.items() if row["expires"] > self.now}

    def save(self, shared=False):
        from . import atomic, runtime

        if runtime() != self.ctx:
            raise ValueError("Speaker changed.")
        path, rows = (self.public, self.lore) if shared else (self.private, self.mine)
        if shared and not self.shared:
            raise ValueError("No shared room.")
        # Keep confirmed memories ahead of unconfirmed nominations. Old files are
        # compacted on write; expiry itself is checked on every read.
        ordered = sorted(
            rows.items(),
            key=lambda pair: (pair[1].get("active", True), pair[1]["updated"]),
            reverse=True,
        )
        atomic(path, json.dumps(dict(ordered[:48]), ensure_ascii=False) + "\n")

    def clean(self, excerpt, *, own=False):
        from . import SENSITIVE, safe_note

        text = safe_note(excerpt)
        if not (6 <= len(text) <= 180) or RISK.search(text) or not words(text):
            raise ValueError("Skip sensitive, ambiguous or lengthy stories.")
        if not own and (
            not self.source
            or text not in self.source
            or RISK.search(self.source)
            or SENSITIVE.search(self.source)
        ):
            raise ValueError(
                "Use a short verbatim excerpt from the current speaker only."
            )
        return text

    def add(self, kind, text, delay=2):
        if kind == "lore":
            return self.nominate(text)
        if kind in ("episode", "open") and not re.search(
            r"(?:\b(?:I|my|we|our)\b|^(?:(?:finally|just) )?(?:managed|won|finished|beat|built|got|made|hit|bought|started|going|planning)\b)",
            text,
            re.I,
        ):
            raise ValueError("Use a first-person event, not someone else's claim.")
        if any(
            row.get("source") == self.message and (row["kind"] in OWN) == (kind in OWN)
            for row in self.mine.values()
        ):
            return {"status": "already_handled"}
        if any(
            norm(row.get("text", "")) == norm(text)
            and (row["kind"] in OWN) == (kind in OWN)
            for row in self.mine.values()
        ):
            return {"status": "unchanged"}
        sid = uuid.uuid4().hex[:16]
        row = {
            "kind": kind,
            "text": text,
            "source": self.message,
            "created": self.now,
            "updated": self.now,
            "expires": self.now + DAY * LIFE[kind],
        }
        if kind == "open":
            row["due"] = self.now + DAY * delay
        self.mine[sid] = row
        self.save()
        return {"status": "recorded", "story_id": sid}

    def milestone(self):
        """Conservative, opt-out-aware fast path, independent of model tool use."""
        if not self.source or len(self.source) > 100 or SERIOUS.search(self.source):
            return None
        if re.fullmatch(
            r"i (?:finally |just )?(?:built (?:my |a )(?:new |first )?(?:gaming )?(?:pc|computer)|(?:hit|reached|got out of) (?:silver|gold|platinum|diamond|master|global elite)(?: (?:in|on) [\w -]{2,22})?|won (?:my |our )?first (?:game|tournament|match|race))[.!]?",
            self.source,
            re.I,
        ):
            return "episode"
        if re.fullmatch(
            r"i(?:'m|’m| am) (?:building|upgrading) (?:my |a )(?:new |first )?(?:gaming )?(?:pc|computer) (?:tomorrow|this weekend|on (?:saturday|sunday))[.!]?",
            self.source,
            re.I,
        ):
            return "open"
        return None

    def repeated_phrase(self):
        if not self.shared or not self.source:
            return None
        for row in self.lore.values():
            phrase = row["text"]
            hit = re.search(
                r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", self.source, re.I
            )
            if hit:
                return hit.group(0)
        return None

    def nominate(self, text):
        if (
            not self.shared
            or not re.fullmatch(r"[\w '\-]{6,64}", text)
            or PERSONAL.search(text)
            or not 2 <= len(words(text)) <= 8
        ):
            raise ValueError("Lore must be a short impersonal phrase in a shared room.")
        if any(
            any(m[1] == self.message for m in r["messages"]) for r in self.lore.values()
        ):
            return {"status": "already_handled"}
        sid = key(self.room, norm(text))[:16]
        row = self.lore.setdefault(
            sid,
            {
                "kind": "lore",
                "text": text,
                "created": self.now,
                "voices": [],
                "messages": [],
                "active": False,
            },
        )
        if "mute-" + sid in self.mine:
            raise ValueError("Story unavailable here.")
        row["messages"] = (row["messages"] + [[self.person, self.message]])[-12:]
        row["voices"] = sorted({m[0] for m in row["messages"]})
        row["active"] = len(row["voices"]) >= 2 and len(row["messages"]) >= 3
        row["updated"] = self.now
        row["expires"] = self.now + DAY * (LIFE["lore"] if row["active"] else 30)
        self.save(True)
        return {
            "status": "room_lore" if row["active"] else "candidate_only",
            "story_id": sid,
        }

    def visible(self):
        for sid, row in self.mine.items():
            if row["kind"] != "boundary":
                yield sid, row
        for sid, row in self.lore.items():
            if row["active"] and not self.mine.get("mute-" + sid):
                yield sid, row

    def describe(self, sid, row):
        date = datetime.fromtimestamp(row["created"], timezone.utc).date().isoformat()
        kind = row["kind"]
        who = "assistant" if kind in OWN else "room" if kind == "lore" else "speaker"
        line = f"{sid} {date} {who} {kind}: {row['text']}"
        if not row.get("active", True):
            line += " (your nomination only; not room lore)"
        if row.get("outcome"):
            line += " | speaker reported: " + row["outcome"]
        return line

    def available(self, row):
        if (
            not row.get("active", True)
            or row.get("cool", 0) > self.now
            or row.get("retired")
        ):
            return False
        if row["kind"] == "open" and not row.get("outcome"):
            return self.now >= row["due"] and not row.get("used")
        return True

    def recall(self, query):
        # Use the actual message, not reply hydration, recalled context or the system prompt.
        text = self.source
        if not text:
            return []
        topics = words(text)
        asking = bool(CALLBACK.search(text))
        serious = bool(SERIOUS.search(text) or RISK.search(text))
        options = []
        for sid, row in self.visible():
            if row.get("retired") or row.get("source") == self.message:
                continue
            match = topics & words(row["text"] + " " + row.get("outcome", ""))
            recent = row.get("used", 0) > self.now - 2 * DAY
            if (
                recent
                and not asking
                and not row.get("feedback")
                and (row["kind"] != "lore" or row.get("last_by") == self.person)
            ):
                options.append(
                    (
                        18,
                        row["updated"],
                        "recent callback, feedback only; do not repeat",
                        self.describe(sid, row),
                    )
                )
                continue
            if (
                row["kind"] == "open"
                and not row.get("outcome")
                and not asking
                and not self.available(row)
                and match
            ):
                options.append(
                    (
                        10,
                        row["updated"],
                        "prior plan: link an explicit result only; do not ask",
                        self.describe(sid, row),
                    )
                )
                continue
            if not match and not asking:
                continue
            if not asking and (serious or not self.available(row)):
                continue
            if asking:
                label = "direct recall only; no unsolicited callback"
            elif row["kind"] == "open" and not row.get("outcome"):
                label = "optional follow-up if relevant and still unresolved"
            else:
                label = "optional callback if relevant"
            age = (self.now - row["updated"]) / DAY
            score = (
                8 * min(4, len(match))
                + max(0, 5 - int(age / 14))
                + min(3, row.get("hits", 0))
            )
            options.append((score, row["updated"], label, self.describe(sid, row)))
        return sorted(options, reverse=True)[:2]

    def handle(self, args, veto):
        action = args["action"]
        if action not in ACTIONS:
            raise ValueError("Unknown story action.")
        sid = args.get("story_id")
        if action == "list":
            offset = args.get("offset", 0)
            if type(offset) != int or offset < 0:
                raise ValueError("Invalid offset.")
            rows = sorted(
                [
                    *self.visible(),
                    *(
                        (sid, row)
                        for sid, row in self.lore.items()
                        if not row["active"] and self.person in row["voices"]
                    ),
                ],
                key=lambda pair: pair[1]["updated"],
                reverse=True,
            )
            return {
                "items": [
                    {
                        "story": self.describe(k, v),
                        "callback_allowed": self.available(v),
                    }
                    for k, v in rows[offset : offset + 6]
                ],
                "total": len(rows),
            }
        if action not in ("forget", "retire") and (
            veto or self.provider._paused(self.actor)
        ):
            raise ValueError("Learning is paused.")
        if not self.ctx["MESSAGE_ID"]:
            raise ValueError("Missing message identity.")
        if action in LIFE:
            if not self.source:
                raise ValueError("No eligible native message.")
            if action in OWN:
                text = self.clean(args.get("excerpt"), own=True)
                # A draft is not history. Keep it in memory only until the completed
                # response arrives on Hermes's serialized, context-bound worker.
                self.provider._story_drafts[self.message] = (action, text)
                while len(self.provider._story_drafts) > 12:
                    self.provider._story_drafts.pop(
                        next(iter(self.provider._story_drafts))
                    )
                return {"status": "awaiting_final_reply"}
            delay = args.get("after_days", 2)
            if type(delay) != int or not 1 <= delay <= 21:
                raise ValueError("Choose 1 to 21 days.")
            return self.add(action, self.clean(args.get("excerpt")), delay)
        if not isinstance(sid, str) or not re.fullmatch("[a-f0-9]{16}", sid):
            raise ValueError("Use an exact story ID from recall or list.")
        shared = sid in self.lore
        row = (self.lore if shared else self.mine).get(sid)
        if not row or (
            shared and not row["active"] and self.person not in row["voices"]
        ):
            raise ValueError("Story unavailable here.")
        if action in ("retire", "forget"):
            if shared:
                # A member can opt out of a bit, not erase other members' memories.
                # Retract a personal nomination on forget, including all its votes.
                if action == "forget" and self.person in row["voices"]:
                    row["voices"].remove(self.person)
                    row["messages"] = [
                        m for m in row["messages"] if m[0] != self.person
                    ]
                    row["active"] = (
                        len(row["voices"]) >= 2 and len(row["messages"]) >= 3
                    )
                    if not row["voices"]:
                        self.lore.pop(sid)
                    self.save(True)
                self.mine["mute-" + sid] = {
                    "kind": "boundary",
                    "updated": self.now,
                    "expires": self.now + 365 * DAY,
                }
            elif action == "forget":
                self.mine.pop(sid)
            else:
                row["retired"] = True
            self.save()
            return {
                "status": "muted_here"
                if shared
                else "removed"
                if action == "forget"
                else "retired"
            }
        if shared and (not row["active"] or "mute-" + sid in self.mine):
            raise ValueError("Story unavailable here.")
        if action == "outcome" and row.get("source") == self.message:
            raise ValueError("Wait for a later result.")
        if action == "outcome":
            if shared:
                raise ValueError("No personal outcome on shared lore.")
            result = self.clean(args.get("excerpt"))
            if row.get("outcome") == result:
                return {"status": "unchanged"}
            row.update(
                outcome=result, expires=self.now + 90 * DAY, cool=self.now + 14 * DAY
            )
        elif action == "revisit":
            if shared:
                raise ValueError("Use lore for a repeated room phrase.")
            excerpt = self.clean(args.get("excerpt"))
            if (
                not words(excerpt) & words(row["text"])
                or row["kind"] == "open"
                or row.get("retired")
            ):
                raise ValueError("Only reinforce the same existing event.")
            if row.get("revisited", row.get("source")) == self.message:
                return {"status": "unchanged"}
            row.update(
                revisited=self.message,
                expires=max(row["expires"], self.now + 120 * DAY),
            )
        elif action == "use":
            if (
                not self.source
                or row.get("source") == self.message
                or not self.available(row)
                or SERIOUS.search(self.source)
                or RISK.search(self.source)
            ):
                raise ValueError("Skip this callback.")
            if any(r.get("last_turn") == self.message for _, r in self.visible()):
                raise ValueError("One callback per turn.")
            if not words(self.source) & words(
                row["text"] + " " + row.get("outcome", "")
            ):
                raise ValueError("Wait for a relevant conversation.")
            row.update(
                used=self.now,
                last_turn=self.message,
                last_by=self.person,
                feedback=None,
                cool=self.now + (21 if shared else 14) * DAY,
            )
        elif action in ("landed", "missed"):
            if (
                row.get("last_by") != self.person
                or row.get("last_turn") == self.message
                or row.get("used", 0) < self.now - 2 * DAY
                or row.get("feedback")
            ):
                raise ValueError("No recent unanswered callback for this speaker.")
            row["feedback"] = action
            if action == "landed":
                row["hits"] = row.get("hits", 0) + 1
                if row["kind"] != "open":
                    row["expires"] = max(row["expires"], self.now + 120 * DAY)
            elif shared:
                self.mine["mute-" + sid] = {
                    "kind": "boundary",
                    "updated": self.now,
                    "expires": self.now + 90 * DAY,
                }
                self.save()
            else:
                row["cool"] = self.now + 90 * DAY
        row["updated"] = self.now
        self.save(shared)
        return {"status": action}

    def finish(self, reply):
        """Only an actual assistant sentence can become the assistant's history."""
        draft = self.provider._story_drafts.pop(self.message, None)
        if not draft or not isinstance(reply, str):
            return
        kind, text = draft
        # Reject partial strings (e.g. a pick inside a negation), quotations,
        # instructions and code. A changed final answer supersedes the draft.
        if "```" in reply:
            return
        lines = [
            line.strip()
            for line in reply.splitlines()
            if line.strip() and not line.lstrip().startswith((">", '"', "“"))
        ]
        sentences = [
            part for line in lines for part in re.split(r"(?<=[.!?])\s+", line)
        ]
        if text in sentences or text in lines:
            self.add(kind, self.clean(text, own=True))
