"""Build bounded seeds and incrementally advance private, per-participant CLI sessions."""
import asyncio
from functools import partial
import hashlib
import json
import logging
import re
import shutil
from uuid import uuid4

from adapters import REGISTRY, ModelError, ResumeUnavailable
import storage
from attachments import images_for
import app_preferences

RECENT_TURNS = 6
log = logging.getLogger("uvicorn.error")
COMPACT_INSTRUCTIONS = (
    "Write a neutral running summary of the quoted shared conversation in fewer than 300 words. "
    "Preserve the user's goal, key facts, decisions and constraints, open questions, and each "
    "participant's position, including disagreements. Incorporate the prior summary if provided. "
    "Retain important source links when possible. Use only the supplied material. Distinguish "
    "quoted claims from established facts. Return only the summary, without a preamble."
)


def tail_start(messages, current_turn=None):
    starts = storage.turn_starts(messages)
    retain = RECENT_TURNS + int(bool(current_turn and messages and messages[-1].get("turn_id") == current_turn))
    return starts[-retain] if len(starts) > retain else 0


def summary_of(chat, length):
    item = chat.get("context_summary")
    if (isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()
            and type(item.get("through_index")) is int and 0 < item["through_index"] <= length):
        return item
    return {}


def seed(chat, history, current_turn=None, full=False):
    summary = summary_of(chat, len(history))
    through = summary.get("through_index", 0)
    start = through if full else max(through, tail_start(history, current_turn))
    parts = []
    if summary:
        parts.append("[Earlier shared conversation — neutral summary]\n" + summary["text"])
    if start > through:
        parts.append("[The most recent shared turns follow.]")
    if start < len(history):
        parts.append(storage.transcript(history[start:]))
    return "\n\n".join(parts)


def policy(selection, web_search, notes):
    data = [selection.get("model"), selection.get("effort"), web_search, notes, storage.display_name()]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def generation_path(chat, speaker, generation):
    if not isinstance(generation, str) or not re.fullmatch("[a-f0-9]{32}", generation) or speaker not in REGISTRY:
        return None
    if not re.fullmatch("[a-f0-9]{32}", chat["id"]):
        return None
    root = storage.CHAT_DIR.resolve()
    path = root / ".sessions" / chat["id"] / speaker / generation
    return path if path.resolve() == path else None


def discard(chat, speaker, state):
    path = generation_path(chat, speaker, state.get("generation")) if isinstance(state, dict) else None
    if path:
        shutil.rmtree(path, ignore_errors=True)


def clean_abandoned(chat, speaker, keep):
    # A force quit can leave an uncommitted generation. Only remove UUID-named
    # directories inside this chat's private provider directory.
    sample = generation_path(chat, speaker, "0" * 32)
    if sample and sample.parent.is_dir():
        for entry in sample.parent.iterdir():
            if entry.name != keep:
                discard(chat, speaker, {"generation": entry.name})


def valid_state(state, history, signature, speaker):
    if not isinstance(state, dict) or state.get("policy") != signature:
        return False
    session_id = state.get("id")
    if not isinstance(session_id, str) or not 0 < len(session_id) <= 512 or not session_id.isprintable():
        return False
    try:
        REGISTRY[speaker].resume(session_id)
    except (ValueError, ModelError):
        return False
    return (type(state.get("cursor")) is int and 0 <= state["cursor"] <= len(history)
            and isinstance(state.get("own"), str) and isinstance(state.get("generation"), str))


class Context:
    def __init__(self, run, notes, utility):
        self.run = run
        self.chat = run.chat
        self.notes = notes
        self.utility = utility
        self.attempted_compaction = False
        self.submitted = set()

    def counted(self, speaker, count):
        self.submitted.add(speaker)
        self.chat["stats"]["chars_sent"] += count
        self.run.checkpoint()
        self.run.notify()

    async def generate(self, transport, slot, history, instruction, suffix, delta, searched):
        run, chat = self.run, self.chat
        speaker = slot["speaker"]
        timeout_seconds = app_preferences.get()[speaker]["timeout"]
        role = app_preferences.role_instruction(chat, speaker)
        if role and run.kind != "summary":
            instruction += "\nYour role for this chat: " + role
        caps = REGISTRY[speaker].capabilities()
        search = bool(run.web_search and caps.get("web_search"))
        options = dict(model_id=slot.get("model"), effort=slot.get("effort"), web_search=search,
                       on_search=searched if search else None, on_input=partial(self.counted, speaker))
        # A synthesis is constrained to public evidence. A manual summary belongs
        # to a different chat. Neither should modify the speaker's regular session.
        if not caps["sessions"] or run.kind in {"summary", "synthesis", "retry"}:
            notes = "" if run.kind == "summary" else self.notes
            through = summary_of(chat, len(history)).get("through_index", 0)
            start = through if caps["sessions"] else max(through, tail_start(history, run.id))
            parts = [part for part in (notes, seed(chat, history, run.id, full=caps["sessions"]), suffix) if part]
            images = images_for(history[start:])
            if images:
                options["images"] = images
            return await transport(speaker, instruction, "\n\n".join(parts), timeout_seconds,
                                   delta, run.stop, **options)

        sessions = chat.setdefault("sessions", {})
        state = sessions.pop(speaker, None)
        signature = policy(slot, search, self.notes + "\n" + role if role else self.notes)
        resume = valid_state(state, history, signature, speaker)
        if state:
            # A crash or partial turn can leave uncommitted provider history. Only
            # make the handle reusable after both the reply and cursor are saved.
            run.checkpoint(required=True)
        try:
            clean_abandoned(chat, speaker, state["generation"] if resume else None)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout_seconds
            for attempt in range(2):
                generation = state["generation"] if resume else uuid4().hex
                path = generation_path(chat, speaker, generation)
                if path is None:
                    if resume:
                        resume = False
                        continue
                    raise ModelError("Could not create an isolated session directory.")
                if resume:
                    unseen = [m for m in history[state["cursor"]:] if m.get("message_id") != state["own"]]
                    text = storage.transcript(unseen)
                else:
                    start = max(summary_of(chat, len(history)).get("through_index", 0), tail_start(history, run.id))
                    unseen = history[start:]
                    text = "\n\n".join(p for p in (self.notes, seed(chat, history, run.id)) if p)
                images = images_for(unseen)
                if images:
                    options["images"] = images
                else:
                    options.pop("images", None)
                payload = "\n\n".join(p for p in (text, suffix) if p) or "[No new shared messages. Respond to the current request.]"
                observed = []
                timeout = deadline - loop.time()
                if timeout <= 0:
                    raise ModelError("Timed out while rebuilding the saved session.")
                try:
                    result = await transport(speaker, instruction, payload, timeout,
                                             delta, run.stop, session_dir=path, session_id=state["id"] if resume else None,
                                             on_session=observed.append, **options)
                except ResumeUnavailable:
                    discard(chat, speaker, {"generation": generation})
                    if not resume or attempt or run.stop.is_set():
                        raise
                    resume = False
                    continue
                except BaseException:
                    discard(chat, speaker, {"generation": generation})
                    raise
                if observed and not run.stop.is_set():
                    sessions[speaker] = {"id": observed[-1], "generation": generation, "cursor": len(history),
                                         "own": slot["message_id"], "policy": signature}
                else:
                    discard(chat, speaker, {"generation": generation})
                return result
        except OSError as error:
            raise ModelError("Could not save the local CLI session.", str(error)) from error
        raise ModelError("Could not rebuild the local CLI session.")

    async def compact(self, transport, history, before_replies=False):
        if self.attempted_compaction or self.run.stop.is_set() or not self.utility:
            return
        previous = summary_of(self.chat, len(history))
        through = previous.get("through_index", 0)
        end = tail_start(history, self.run.id if before_replies else None)
        if end <= through:
            return
        limit = app_preferences.get()["summary_threshold"]
        if len(storage.transcript(history[through:])) <= limit:
            return
        # One very long retained turn can exceed the budget on its own. Avoid
        # repeatedly resetting sessions for tiny additional prefixes while
        # waiting for that turn to age out of the six-turn window.
        if (previous and len(storage.transcript(history[end:])) >= limit
                and len(storage.transcript(history[through:end])) < limit):
            return
        self.attempted_compaction = True
        speaker, choice = self.utility
        payload = seed(self.chat, history[:end], full=True)

        async def ignore_delta(_piece):
            pass

        try:
            text = await transport(speaker, COMPACT_INSTRUCTIONS, payload, app_preferences.get()[speaker]["timeout"],
                                   ignore_delta, self.run.stop, model_id=choice.get("model"), effort=choice.get("effort"),
                                   web_search=False, on_input=partial(self.counted, speaker))
            if self.run.stop.is_set():
                return
            text = text.strip()
            if not 1 <= len(text.split()) < 300:
                raise ModelError("The summary was empty or exceeded 299 words.")
            record = {"text": text, "through_index": end, "created_at": storage.now(),
                      "provider": speaker, "model": choice.get("model"), "effort": choice.get("effort")}
            sessions = self.chat.get("sessions", {})
            updated = {**self.chat, "context_summary": record, "sessions": {}}
            updated.pop("context_warning", None)
            storage.save(updated)
            self.chat.update(updated)
            self.chat.pop("context_warning", None)
            for model, state in sessions.items():
                discard(self.chat, model, state)
            self.run.base_view["context_summary"] = record
            self.run.base_view.pop("context_warning", None)
        except Exception as error:
            if not self.run.stop.is_set():
                if isinstance(error, ModelError):
                    detail = error.message
                elif isinstance(error, OSError):
                    detail = "Could not save the summary."
                else:
                    detail = "The summarizer did not finish."
                    log.exception("Automatic summary failed")
                self.chat["context_warning"] = "Automatic summary unavailable. " + detail
                self.run.base_view["context_warning"] = self.chat["context_warning"]
                self.run.checkpoint()
        self.run.notify()
