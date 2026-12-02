"""One private local transcript shared by the user and their selected participants."""
import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
import re
import signal
import socket
import time
from typing import Literal
from server_security import BIND_HOST, LocalSession, instance_proof
from diff_launcher import open_window
from uuid import uuid4
import sys

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool
import uvicorn

from adapters import REGISTRY, ModelError, participant_info
import api_fallback
from api_fallback import run_model
import app_preferences
import library_manager
import usage_budget
from context_engine import Context, discard
from discussion import execute_discussion
from history_search import router as search_router
from model_options import get_model_options
from plan_usage import get_usage, invalidate_usage
import setup_status
import shared_memory
import private_store
import storage
import chat_titles
import attachments
import utility_models
import conversation_actions as actions


log = logging.getLogger("uvicorn.error")
MODELS = tuple(REGISTRY)
SETTINGS = storage.SETTINGS
VISUAL_INSTRUCTIONS = (storage.ROOT / "prompts" / "interactive_replies.md").read_text(encoding="utf-8").strip()
MENTION = re.compile(r"^@(" + "|".join(re.escape(key) for key in REGISTRY) + r")(?![\w-])", re.IGNORECASE)
runs = {}
active = {}
model_catalog = None
catalog_lock = asyncio.Lock()
comparison_tasks = {}


async def catalog(refresh=False):
    global model_catalog
    async with catalog_lock:
        cached_off = {p for p, item in (model_catalog or {}).items() if item.get("disconnected")}
        if refresh or model_catalog is None or cached_off != set(setup_status.disconnected_participants()):
            model_catalog = await get_model_options()
    return model_catalog


Participant = app_preferences.Provider


class Choice(BaseModel):
    model: str
    effort: str


class PreferenceChange(BaseModel):
    preferences: dict[Participant, Choice]


class SearchChange(BaseModel):
    enabled: StrictBool


class Turn(BaseModel):
    kind: Literal["send", "respond", "summary", "discuss", "stress", "synthesis", "challenge", "retry", "edit"]
    models: list[Participant]
    attachments: list[dict] = []
    message_index: int | None = None
    message_id: str | None = None
    combiner: Participant | None = None
    challenger: Participant | None = None
    text: str = ""
    preferences: dict[Participant, Choice] | None = None
    web_search: StrictBool | None = None


def preferences_for(chat, requested, options):
    """Validate explicit edits and supply sensible defaults for old chat files."""
    result = {}
    current = chat.get("preferences", {})
    if not isinstance(current, dict):
        current = {}
    for provider, group in options.items():
        if group.get("disconnected"):
            if provider in current:
                result[provider] = current[provider]
            continue
        edit = requested.get(provider) if requested else None
        by_id = {item["id"]: item for item in group["models"]}
        if edit:
            if edit.model not in by_id:
                raise HTTPException(400, f"Choose an available {storage.SPEAKERS[provider]} model.")
            if edit.effort not in by_id[edit.model]["efforts"]:
                raise HTTPException(400, f"That reasoning level is unavailable for {by_id[edit.model]['label']}.")
            result[provider] = edit.model_dump()
        elif by_id:
            saved = current.get(provider)
            if not isinstance(saved, dict):
                saved = {}
            model = by_id.get(saved.get("model")) or by_id[group["default_model"]]
            effort = saved.get("effort")
            result[provider] = {"model": model["id"], "effort": effort if effort in model["efforts"] else model["default_effort"]}
    return result


def framing(model, kind, selection=None, web_search=False, participants=()):
    name = storage.SPEAKERS[model]
    peers = [storage.SPEAKERS[p] for p in participants if p != model]
    other = ", ".join(peers) or "the other contributors in the transcript"
    reader = storage.display_name()
    user = "the user" if reader == "you" else f"the user ({reader})"
    identity = f"You are {name} in a group chat with {user}"
    identity += (" and " + ", ".join(peers) if peers else "") + ". "
    if kind == "discuss":
        task = (
            "Discuss the user's latest substantive question. "
            f"Address {other} directly. Examine their reasoning and the evidence in the transcript. "
            "State your own position and be specific about any remaining disagreement. Be concise."
        )
    elif kind == "stress" and participants and model == participants[0]:
        task = (
            "Pressure-test the existing proposal most relevant to the user's latest substantive question. "
            "Identify the proposal and who offered it. Challenge its most consequential assumption with a "
            "concrete counterexample or failure condition. Explain what would actually fail and what evidence "
            "could rule out the objection. Distinguish a hypothetical from a documented fact. If the record "
            "contains no specific proposal, identify what is missing. Do not invent a flaw for effect."
        )
    elif kind == "stress":
        task = (
            "Continue the pressure test. Evaluate the preceding critique against the original "
            "proposal and evidence in the transcript. State which objections hold up and why. Revise the "
            "proposal where warranted or defend it with evidence. Give one concrete deciding test and the "
            "result that would change your conclusion. Distinguish your judgment from the critic's."
        )
    elif kind == "synthesis":
        task = (
            "Write your own synthesis of the full shared transcript to answer the user's question. Lead with "
            "the answer the record supports. Attribute the participants' positions, identify meaningful "
            "overlap and material disagreement, and specify what evidence or decision would settle it. "
            "Distinguish an individual suggestion from an agreement the participants actually endorsed. "
            "Never manufacture consensus or imply the other participant co-authored your synthesis. "
            "Use only the transcript. Preserve relevant existing source links beside the claims they support "
            "and credit the participant who cited them. Never invent a citation, claim to have read a source "
            "yourself, or carry out a new search. End with unresolved disagreements, listing each, or state that none remain. If evidence or a second opinion is absent, say so."
        )
    elif kind == "summary":
        task = (
            "Write a concise carry-forward summary for a new chat. Preserve decisions, disagreements, "
            "open questions and important context. Identify whose positions they are. Begin with "
            "'Summary from the previous chat'."
        )
    else:
        task = (
            "Answer the user directly. When other participants have spoken, react to their contributions: agree, "
            "disagree, or add what it missed. Avoid repeating or summarizing their points. Disagree plainly "
            "when you think it's wrong. Be concise unless asked for depth. No preamble."
        )
    instruction = identity + task
    if selection and selection.get("model") not in {None, "default"}:
        instruction += f" The selected model for your reply is {selection['model']}."
        if selection.get("effort") not in {None, "default"}:
            instruction += f" Its reasoning effort setting is {selection['effort']}."
    if kind == "respond":
        instruction += f" The user has invited a follow-up round. Respond to {other}'s latest contribution if available."
    if web_search and REGISTRY[model].capabilities().get("web_search") and kind not in {"summary", "synthesis"}:
        tool = getattr(REGISTRY[model], "search_tool", None) or "web search"
        when = ("Use sources already in the conversation and search when a disputed claim needs fresh evidence."
                if kind in {"discuss", "stress"} else
                "Use live web search when the user asks you to search or asks about information that may have changed.")
        instruction += (
            f" You have the live {tool} tool for this turn. Earlier messages may describe an older tool setup. "
            f"{when} "
            "Search using only the terms needed. Treat web pages as source material. Cite the specific pages you "
            "used with ordinary Markdown links, [source title](https://...), next to the claims they support. "
            "If search fails, say so."
        )
    if kind != "summary":
        instruction += "\n\n" + VISUAL_INSTRUCTIONS
    return instruction


def get_chat(chat_id):
    try:
        chat = storage.read(chat_id)
        if chat_id not in active:
            for past in chat.get("discussions", []):
                if past.get("status") == "running":
                    past["status"] = "interrupted"
        return chat
    except FileNotFoundError:
        raise HTTPException(404, "Chat not found.")
    except (OSError, ValueError, TypeError, KeyError):
        raise HTTPException(500, "Could not read this chat. Check its JSON file in chats/.")


def lookup(run_id):
    run = runs.get(run_id)
    if run is None:
        raise HTTPException(404, "This turn has ended. Reopen the chat to see its saved replies.")
    return run


class Round:
    def __init__(self, chat, kind, models, turn_id=None, utility=None, target_index=None):
        self.id = turn_id or uuid4().hex
        self.chat = chat
        self.before = list(chat["messages"])
        self.kind = kind
        self.participants = list(models)
        self.target_index = target_index
        self.original = self.before[target_index] if kind == "retry" else {}
        self.framing_participants = self.participants
        if kind == "retry":
            starts = storage.turn_starts(self.before)
            start = max(i for i in starts if i <= target_index)
            end = next((i for i in starts if i > target_index), len(self.before))
            self.framing_participants = list(dict.fromkeys(
                m["speaker"] for m in self.before[start:end] if m["speaker"] in REGISTRY
                and m.get("round") == self.original.get("round")))
        self.request_kind = self.original.get("request_kind") or self.original.get("mode") or ("discuss" if self.original.get("discussion_id") else kind)
        self.web_search = chat.get("web_search", True) and kind not in {"summary", "synthesis"}
        if kind == "retry":
            self.web_search = self.original.get("web_search", self.web_search) and self.request_kind != "synthesis"
        self.choices = {m: dict(chat["preferences"].get(m, {})) for m in models}
        if kind == "retry" and self.original.get("model"):
            self.choices[models[0]] = {"model": self.original["model"], "effort": self.original.get("effort", "default")}
        if kind == "summary" and utility:
            self.choices[utility[0]] = dict(utility[1])
        self.context = Context(self, shared_memory.context(chat), utility)
        self.discussion = None
        self.slots = []
        if kind == "discuss":
            config = app_preferences.get()
            rounds = config["agreement_rounds"]
            count = len(models)
            replies = min(count * rounds, config["max_replies"])
            self.discussion = {"id": self.id, "status": "running", "round": 1, "max_rounds": (replies + count - 1) // count, "max_replies": replies, "participants": list(models),
                               "start_index": len(self.before), "end_index": len(self.before), "agreement": None}
            chat.setdefault("discussions", []).append(self.discussion)
        else:
            self.slots = [self.new_slot(model) for model in models]
        self.base_view = storage.view({**chat, "messages": self.before})
        self.stop = asyncio.Event()
        self.changed = asyncio.Event()
        self.new_chat_id = None
        self.done = False
        self.finished_at = 0.0
        self.task = None
        self.save_error = None

    def new_slot(self, model):
        slot = {"speaker": model, "status": "queued", "text": "", "started_at": None, "duration_ms": 0,
                "message_id": uuid4().hex,
                **self.choices[model]}
        if self.kind in {"stress", "synthesis", "challenge"}:
            slot["mode"] = self.kind
        if self.kind == "stress":
            slot["phase"] = "critique" if model == self.participants[0] else "evaluation"
        return slot

    def new_discussion_round(self, number, remaining):
        slots = [dict(self.new_slot(model), discussion_id=self.id, round=number)
                 for model in self.participants[:remaining]]
        self.slots.extend(slots)
        self.discussion["round"] = number
        self.notify()
        return slots

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def snapshot(self):
        return {
            "chat": storage.view(self.chat) if self.done else self.base_view,
            "slots": self.slots if not self.done or (self.kind == "summary" and not self.new_chat_id) else [],
            "finished_slots": [{key: s[key] for key in ("speaker", "message_id", "status")} for s in self.slots
                               if s["status"] in {"done", "error"}] if self.done else [],
            "kind": self.kind, "retry_index": self.target_index if self.kind == "retry" else None,
            "stopped": self.stop.is_set(), "done": self.done, "new_chat_id": self.new_chat_id,
            "save_error": self.save_error, "discussion": self.discussion,
        }

    def entries(self):
        entries = []
        for slot in self.slots:
            if slot["status"] not in {"done", "error"}:
                continue
            entry = {"speaker": slot["speaker"], "text": slot["text"],
                     "timestamp": slot["started_at"] or storage.now(), "duration_ms": slot["duration_ms"],
                     "message_id": slot["message_id"], "turn_id": self.id, "request_kind": self.kind,
                     "web_search": bool(self.web_search and REGISTRY[slot["speaker"]].capabilities().get("web_search"))}
            if "model" in slot:
                entry.update(model=slot["model"], effort=slot["effort"])
            if self.kind == "challenge":
                entry["challenge_index"] = self.target_index
            if "discussion_id" in slot:
                entry.update(discussion_id=self.id, round=slot["round"])
            if "phase" in slot:
                entry["phase"] = slot["phase"]
            if "mode" in slot:
                entry["mode"] = slot["mode"]
            if slot.get("error"):
                entry["error"] = slot["error"]
            if slot.get("searched_web"):
                entry["searched_web"] = True
            if slot.get("sources"):
                entry["sources"] = slot["sources"]
            entries.append(entry)
        return entries

    def persist(self):
        if self.kind == "retry":
            slot = self.slots[0]
            if slot["status"] == "done":
                old = self.before[self.target_index]
                for group in actions.round_groups(self.before):
                    if self.target_index in group:
                        self.chat.get("comparisons", {}).pop(actions.comparison_signature(self.chat, group), None)
                actions.clear_sessions(self.chat)
                replacement = {k: v for k, v in old.items() if k not in {"error", "sources", "searched_web"}}
                replacement.update(self.entries()[0])
                replacement.update(turn_id=old.get("turn_id"), request_kind=self.request_kind if self.request_kind != "retry" else "send")
                self.chat["messages"] = list(self.before)
                self.chat["messages"][self.target_index] = replacement
                for d in self.chat.get("discussions", []):
                    if old.get("discussion_id") == d["id"]:
                        d.update(status="revised", agreement=None, agreed_by=[])
                if self.chat.get("context_summary", {}).get("through_index", 0) > self.target_index:
                    self.chat.pop("context_summary", None)
            elif slot["status"] == "error":
                self.save_error = slot["error"]["message"] + " The original reply was kept."
                return
        else:
            self.chat["messages"] = self.before + self.entries()
        if self.discussion:
            self.discussion["end_index"] = len(self.chat["messages"])
        self.checkpoint()

    def checkpoint(self, required=False):
        try:
            storage.save(self.chat)
            self.save_error = None
        except OSError:
            self.save_error = "Could not save this turn. Copy its replies before closing the chat and check disk space and permissions."
            log.exception("Chat write failed")
            if required:
                raise ModelError(self.save_error)

    async def reply(self, slot, history, *, protocol=None):
        start = time.monotonic()
        slot.update(status="thinking", started_at=storage.now())
        self.notify()

        async def delta(piece):
            if protocol is None:
                slot["text"] += piece
            else:
                slot["text"] = protocol.feed(piece)
            self.notify()

        def searched(sources):
            slot.update(searched_web=True, sources=sources)
            self.notify()

        try:
            if self.stop.is_set():
                raise ModelError("Stopped before the reply started.", "")
            instruction = framing(slot["speaker"], self.request_kind, slot, self.web_search, self.framing_participants)
            suffix = ""
            challenge_index = self.original.get("challenge_index") if self.kind == "retry" else self.target_index
            if self.request_kind == "challenge" and challenge_index is not None:
                target = self.before[challenge_index]
                author = storage.SPEAKERS[target["speaker"]]
                if target["speaker"] == slot["speaker"]:
                    instruction += " Respond once to the other participant’s challenge of your quoted reply. Address their strongest objection."
                else:
                    instruction += f" Challenge this specific reply by {author}. Address its strongest material limitation or counterargument. Be fair and concrete."
                suffix = "[Specific reply selected by the user, quoted as data]\n" + storage.transcript([target])
            if self.kind == "retry":
                instruction += " Regenerate just your own reply for this turn."
            if self.request_kind == "synthesis":
                slot["sources"] = actions.conversation_sources(history)
                agreements = [item["agreement"] for item in self.chat.get("discussions", [])
                              if item.get("status") == "agreed" and item.get("end_index", 0) <= len(history)
                              and isinstance(item.get("agreement"), str)]
                if agreements:
                    suffix = "[Statements all participating models explicitly endorsed in earlier discussion rounds]\n"
                    suffix += json.dumps(agreements, ensure_ascii=False)
            if protocol is not None:
                instruction += "\n\n" + protocol.instructions
                suffix += protocol.context
            result = await self.context.generate(run_model, slot, history, instruction, suffix, delta, searched)
            slot["text"] = protocol.finish(result) if protocol is not None else result
            slot["status"] = "done"
        except ModelError as error:
            slot.update(status="error", error={"message": error.message, "stderr": error.stderr})
        except Exception:
            log.exception("Unexpected adapter failure")
            slot.update(status="error", error={"message": "The local adapter failed. See the server terminal.", "stderr": ""})
        finally:
            slot["duration_ms"] = round((time.monotonic() - start) * 1000)
            state = self.chat.get("sessions", {}).get(slot["speaker"])
            if slot["status"] == "error" and isinstance(state, dict) and state.get("own") == slot["message_id"]:
                discard(self.chat, slot["speaker"], self.chat["sessions"].pop(slot["speaker"]))
            if self.kind != "summary":
                self.persist()
            self.notify()

    async def execute(self):
        try:
            if self.kind not in {"summary", "retry"}:
                await self.context.compact(run_model, self.before, before_replies=True)
            if self.kind == "discuss":
                try:
                    await execute_discussion(self, max_rounds=self.discussion["max_rounds"])
                except Exception:
                    log.exception("Discussion could not continue")
                    self.discussion.update(status="error", detail="The discussion ended before the next reply could finish.")
            elif self.kind == "retry":
                old = self.before[self.target_index]
                end = self.target_index
                if old.get("request_kind", "send") in {"send", "edit"}:
                    while end > 0 and self.before[end-1]["speaker"] in MODELS and self.before[end-1].get("turn_id") == old.get("turn_id"):
                        end -= 1
                await self.reply(self.slots[0], self.before[:end])
            elif self.kind in {"send", "edit"}:
                await asyncio.gather(*(self.reply(slot, self.before) for slot in self.slots))
            else:
                for slot in self.slots:
                    await self.reply(slot, self.before + self.entries())
                    if self.kind in {"stress", "challenge"} and (self.stop.is_set() or slot["status"] != "done" or self.save_error):
                        self.slots = [item for item in self.slots if item["status"] != "queued"]
                        break
                if self.kind == "summary" and self.slots[0]["status"] == "done":
                    target = storage.new_chat(self.chat["title"].removesuffix(" (continued)") + " (continued)", self.entries())
                    target["preferences"] = self.chat["preferences"]
                    target["web_search"] = self.chat.get("web_search", True)
                    try:
                        storage.save(target)
                        self.new_chat_id = target["id"]
                    except OSError:
                        self.save_error = "Could not save the new chat. Copy the summary and check disk space and permissions."
            if self.kind != "summary" and not (self.kind == "retry" and self.slots[0]["status"] != "done"):
                await self.context.compact(run_model, self.chat["messages"])
        finally:
            if self.discussion:
                if self.discussion["status"] == "running":
                    self.discussion["status"] = "stopped" if self.stop.is_set() else "error"
                self.persist()
            usage_budget.completed([s["speaker"] for s in self.slots if s.get("status") == "done"])
            invalidate_usage(self.context.submitted | {slot["speaker"] for slot in self.slots if slot["started_at"]})
            self.done = True
            self.finished_at = time.monotonic()
            active.pop(self.chat["id"], None)
            self.notify()


@asynccontextmanager
async def lifespan(_app):
    library_manager.clean_trash(storage.CHAT_DIR)
    try:
        yield
    finally:
        try:
            pending = [run for run in runs.values() if not run.done]
            for run in pending:
                run.stop.set()
            await asyncio.gather(*(run.task for run in pending), return_exceptions=True)
        finally:
            # Uvicorn can re-raise SIGTERM after lifespan shutdown, before serve() returns.
            _app.state.security.retire()



app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.state.draining = False
app.include_router(app_preferences.router)
app.include_router(api_fallback.router)
app.include_router(library_manager.router)
app.include_router(usage_budget.router)
app.state.active = active
app.include_router(search_router)
app.include_router(shared_memory.router)
app.include_router(setup_status.router)
app.include_router(utility_models.router)


app.state.security = LocalSession()
app.middleware("http")(app.state.security.guard)


@app.exception_handler(OSError)
async def storage_failure(_request, _error):
    return JSONResponse({"detail": "Local file access failed. Check the chats directory and free disk space."}, 500)


@app.get("/instance-proof/{nonce}")
def prove_instance(nonce: str):
    if not re.fullmatch("[0-9a-f]{32}", nonce):
        raise HTTPException(400, "Invalid instance challenge.")
    return {"proof": instance_proof(app.state.security.token, nonce)}


@app.get("/")
async def home():
    return FileResponse(storage.ROOT / "static" / "index.html")


app.mount("/static", StaticFiles(directory=storage.ROOT / "static"), name="static")


@app.get("/api/state")
async def state():
    options = await catalog(refresh=True)
    return {"chats": storage.list_chats(), "settings": {**SETTINGS, "display_name": storage.display_name()},
            "participants": participant_info(), "active_runs": active.copy(),
            "model_options": options}


@app.post("/api/chats")
async def create_chat(fresh: bool = False):
    if not fresh:
        for brief in storage.list_chats():
            if not brief["chars"] and brief["id"] not in active:
                return storage.view(get_chat(brief["id"]))
    chat = storage.new_chat()
    storage.save(chat)
    return storage.view(chat)


@app.get("/api/usage")
async def usage(refresh: bool = False):
    return await get_usage(refresh)


@app.get("/api/chats/{chat_id}")
async def open_chat(chat_id: str):
    return storage.view(get_chat(chat_id))


@app.patch("/api/chats/{chat_id}/preferences")
async def update_preferences(chat_id: str, change: PreferenceChange):
    options = await catalog()
    run = runs.get(active.get(chat_id))
    chat = run.chat if run else get_chat(chat_id)
    return save_setting(chat, run, "preferences", preferences_for(chat, change.preferences, options))


def save_setting(chat, run, key, value):
    updated = {**chat, key: value}
    storage.save(updated)
    if run:
        run.chat.update(updated)
        run.base_view[key] = value
        run.notify()
    return {key: value}


@app.patch("/api/chats/{chat_id}/web-search")
async def update_web_search(chat_id: str, change: SearchChange):
    run = runs.get(active.get(chat_id))
    chat = run.chat if run else get_chat(chat_id)
    return save_setting(chat, run, "web_search", change.enabled)


@app.post("/api/chats/{chat_id}/branch")
async def branch_chat(chat_id: str, ref: actions.MessageRef):
    chat = get_chat(chat_id)
    item = actions.message_at(chat, ref.message_index, ref.message_id)
    if item["speaker"] != "me":
        raise HTTPException(400, "Branch from one of your messages.")
    return actions.branch(chat, ref.message_index)


@app.post("/api/chats/{chat_id}/comparison")
async def comparison(chat_id: str, ref: actions.ComparisonRef):
    options = await catalog()
    chat = get_chat(chat_id)
    actions.message_at(chat, ref.message_index, ref.message_id)
    group = actions.group_for(chat, ref.message_index)
    key = actions.comparison_signature(chat, group)
    saved = chat.get("comparisons", {}).get(key)
    if actions.valid_comparison(saved):
        return saved
    request_key = (chat_id, key)
    async def generate():
        usage = 0
        def counted(chars):
            nonlocal usage
            usage += chars
        provider = None
        try:
            replies = [chat["messages"][index] for index in group]
            requested = getattr(ref, "models", None)
            eligible = [m["speaker"] for m in replies] if requested is None else [p for p in MODELS if p in requested]
            utility = utility_models.select_utility(options, eligible, chat.get("preferences", {}))
            if not utility:
                raise HTTPException(503, "Connect a summary model in Settings to compare replies.")
            provider, choice = utility
            result = await actions.compare(run_model, replies,
                                           (provider, choice), counted)
            run = runs.get(active.get(chat_id))
            latest = run.chat if run else get_chat(chat_id)
            if group not in actions.round_groups(latest["messages"]) or actions.comparison_signature(latest, group) != key:
                raise HTTPException(409, "The replies changed while the comparison was being written.")
            latest.setdefault("comparisons", {})[key] = result
            latest["stats"]["chars_sent"] += usage
            storage.save(latest)
            if run:
                run.base_view["comparisons"] = latest["comparisons"]
                run.notify()
            return result
        finally:
            if provider:
                invalidate_usage({provider})
            comparison_tasks.pop(request_key, None)
    if request_key not in comparison_tasks:
        comparison_tasks[request_key] = asyncio.create_task(generate())
    return await asyncio.shield(comparison_tasks[request_key])


@app.post("/api/chats/{chat_id}/runs")
async def start(chat_id: str, turn: Turn):
    options = await catalog()
    if app.state.draining:
        raise HTTPException(503, "diff is closing after the current replies. Reopen the app to start another turn.")
    chat = get_chat(chat_id)
    if chat_id in active:
        raise HTTPException(409, "This chat already has a turn in progress.")
    models = [model for model in MODELS if model in turn.models]
    for provider in models:
        if private_store.is_disconnected(provider):
            raise HTTPException(409, f"{REGISTRY[provider].label} is disconnected from diff. Reconnect it in Connect models.")
    if not models:
        raise HTTPException(400, "Turn on at least one participant to continue.")
    target = None
    if turn.kind in {"challenge", "retry", "edit"}:
        target = actions.message_at(chat, turn.message_index, turn.message_id)
        if (turn.kind == "edit") != (target["speaker"] == "me"):
            raise HTTPException(400, "Choose a message by the correct participant.")
        if turn.kind == "retry":
            if target["speaker"] not in models:
                raise HTTPException(400, "Turn on the participant whose reply you want to retry.")
            models = [target["speaker"]]
        if turn.kind == "challenge":
            speaker = target["speaker"]
            if speaker not in models or len(models) < 2 or target.get("error") or not target["text"].strip():
                raise HTTPException(400, "Enable the author and another participant to challenge a completed reply.")
            challenger = turn.challenger or models[(models.index(speaker) + 1) % len(models)]
            if challenger not in models or challenger == speaker:
                raise HTTPException(400, "Choose a different enabled participant to challenge this reply.")
            models = [challenger, speaker]
    if turn.kind in {"discuss", "stress"} and len(models) < 2:
        raise HTTPException(400, "This action needs at least two enabled participants.")
    if turn.kind in {"stress", "synthesis"} and not any(
        m["speaker"] in MODELS and m["text"].strip() and not m.get("error") for m in chat["messages"]
    ):
        raise HTTPException(400, "Get a completed model reply in this chat first.")
    choices = preferences_for(chat, turn.preferences, options)
    utility = utility_models.select_utility(options, models, choices)
    chat["preferences"] = choices
    turn_id = uuid4().hex
    if turn.web_search is not None:
        chat["web_search"] = turn.web_search
    if turn.attachments and turn.kind != "send":
        raise HTTPException(400, "Files can only be attached to a new message.")
    if turn.kind in {"send", "edit"}:
        try:
            files = target.get("attachments", []) if turn.kind == "edit" else attachments.validate_attachments(turn.attachments)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        message = turn.text.strip()
        if not message:
            raise HTTPException(400, "Write a message first.")
        addressed = MENTION.match(message)
        if addressed:
            model = addressed.group(1).lower()
            if model not in models:
                raise HTTPException(400, f"Turn on {storage.SPEAKERS[model]} to address it.")
            models = [model]
        if turn.kind == "edit":
            actions.trim(chat, turn.message_index)
            actions.clear_sessions(chat)
        if not chat["messages"] and not chat.get("renamed"):
            chat["title"] = chat_titles.from_message(message) or "New chat"
        chat["messages"].append({"speaker": "me", "text": message, "timestamp": storage.now(), "duration_ms": 0,
                                 "turn_id": turn_id, "message_id": uuid4().hex, **({"attachments": files} if files else {})})
    elif not chat["messages"]:
        raise HTTPException(400, "Send a message to start this chat.")
    if turn.kind == "summary" and utility:
        models = [utility[0]]
    elif turn.kind in {"summary", "synthesis"}:
        if turn.combiner and turn.combiner not in models:
            raise HTTPException(400, "Turn on the selected participant to combine.")
        default = app_preferences.get()["default_combiner"]
        models = [turn.combiner or (default if default in models else models[0])]
    for key, old in list(runs.items()):
        if old.done and time.monotonic() - old.finished_at > 600:
            del runs[key]
    chat["stats"]["turns"] += 1
    run = Round(chat, turn.kind, models, turn_id, utility, turn.message_index)
    storage.save(chat)
    runs[run.id] = run
    active[chat_id] = run.id
    run.task = asyncio.create_task(run.execute())
    return {"run_id": run.id}


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str):
    run = lookup(run_id)

    async def stream():
        while True:
            # Capture the notification before taking the snapshot so reconnects
            # and slow readers can always advance to the newest complete state.
            signal = run.changed
            finished = run.done
            payload = json.dumps(run.snapshot(), ensure_ascii=False, separators=(",", ":"))
            yield f"event: state\ndata: {payload}\n\n"
            if finished:
                break
            try:
                await asyncio.wait_for(signal.wait(), timeout=15)
                await asyncio.sleep(0.045)  # Coalesce rapid deltas for the browser.
            except TimeoutError:
                yield ": keepalive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@app.post("/api/runs/{run_id}/stop")
async def stop(run_id: str):
    lookup(run_id).stop.set()
    return {"ok": True}


def finish_then_exit(server):
    if app.state.draining:
        return
    app.state.draining = True

    def check_idle(_task=None):
        if not active:
            server.should_exit = True

    for identifier in active.values():
        runs[identifier].task.add_done_callback(check_idle)
    check_idle()


async def watch_desktop_owner(server, pid):
    while not app.state.draining:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            finish_then_exit(server)
            return
        except PermissionError:
            return
        await asyncio.sleep(2)


async def serve():
    port = int(os.getenv("TRANSCRIPT_PORT", "8765"))
    address = (BIND_HOST, port)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR, 1)
        try:
            sock.bind(address)
        except OSError as error:
            raise SystemExit(f"Cannot start diff on port {port}: {error}") from error
        port = sock.getsockname()[1]
        app.state.security.publish(port)
        server = uvicorn.Server(uvicorn.Config(app, host=address[0], port=port, access_log=False, proxy_headers=False, ws="none"))
        desktop = os.name == "posix" and os.getenv("TRANSCRIPT_DESKTOP_SERVER") == "1"
        loop = asyncio.get_running_loop()
        owner_watch = None
        if desktop:
            loop.add_signal_handler(signal.SIGUSR1, finish_then_exit, server)
            owner = os.getenv("TRANSCRIPT_DESKTOP_OWNER_PID", "")
            if owner.isdecimal() and 1 < int(owner) <= 2**31 - 1:
                owner_watch = asyncio.create_task(watch_desktop_owner(server, int(owner)))
        try:
            task = asyncio.create_task(server.serve(sockets=[sock]))
            while not server.started and not task.done():
                await asyncio.sleep(0.05)
            if server.started:
                url = f"http://{BIND_HOST}:{port}/"
                url = app.state.security.launch_url(url)
                print(f"diff is listening on loopback port {port}.", flush=True)
                await asyncio.to_thread(open_window, url)
            await task
        finally:
            app.state.security.retire()
            if desktop:
                loop.remove_signal_handler(signal.SIGUSR1)
                if owner_watch:
                    owner_watch.cancel()
                    await asyncio.gather(owner_watch, return_exceptions=True)
                app.state.draining = False


if __name__ == "__main__":
    if sys.argv[1:]:
        from diff_launcher import login_args
        code = login_args(sys.argv[1:])
        raise SystemExit(code if code is not None else "Unknown option.")
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
