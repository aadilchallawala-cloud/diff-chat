"""Independent model preference for automatic and carry-forward summaries."""
from typing import Literal
from adapters import REGISTRY
from app_preferences import Provider
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import private_store
import storage
from model_options import get_model_options

router = APIRouter()
AUTO = {"provider": "auto"}


class UtilityEdit(BaseModel):
    provider: Literal["auto"] | Provider
    model: str = Field(default="", max_length=120)
    effort: str = Field(default="", max_length=32)
    revision: str = Field(min_length=64, max_length=64)


def supported(options, provider, model, effort):
    return any(item["id"] == model and effort in item["efforts"]
               for item in options.get(provider, {}).get("models", []))


def select_utility(options, enabled, choices):
    preferred = private_store.read("summary-model", AUTO)
    provider = preferred.get("provider")
    if (provider in enabled and
            supported(options, provider, preferred.get("model"), preferred.get("effort"))):
        return provider, {"model": preferred["model"], "effort": preferred["effort"]}
    return automatic_choice(options, enabled, choices)


def automatic_choice(options, enabled, choices):
    # Resolve against the current CLI catalog. Keep smaller families ahead of frontier options.
    for family in ("haiku", "nano", "mini", "luna", "sol", "flash", "sonnet"):
        for name in enabled:
            for item in options.get(name, {}).get("models", []):
                if family in item["id"].lower().split("-") and item["efforts"]:
                    effort = next((v for v in ("low", "minimal", "default") if v in item["efforts"]), item["efforts"][0])
                    return name, {"model": item["id"], "effort": effort}
    name = next((key for key in enabled if options.get(key, {}).get("models")), None)
    if name is None:
        # Older clients allow an installed CLI to select its own model.
        name = next((key for key in enabled if key in REGISTRY and key not in options), None)
    if name is None:
        return None
    choice = dict(choices.get(name, {}))
    if not choice:
        group = options.get(name, {})
        default = next((item for item in group.get("models", []) if item["id"] == group.get("default_model")), None)
        if default:
            choice = {"model": default["id"], "effort": default["default_effort"]}
    # Even a catalog with a single model can have a lower effort for utility work.
    for item in options.get(name, {}).get("models", []):
        if item["id"] == choice.get("model") and "low" in item["efforts"]:
            choice["effort"] = "low"
    return name, choice


@router.get("/api/utility-model")
def current():
    return private_store.snapshot(private_store.read("summary-model", AUTO))


@router.get("/api/utility-model/automatic")
async def preview(claude: bool | None = None, gpt: bool | None = None, chat_id: str = "", models: str | None = None):
    if models is not None:
        selected = set(filter(None, models.split(",")))
        if selected - REGISTRY.keys():
            raise HTTPException(400, "Unknown participant.")
        enabled = [key for key in REGISTRY if key in selected]
    elif claude is not None or gpt is not None:
        # Query format used by the original two-participant interface.
        enabled = [name for name, on in (("claude", claude), ("gpt", gpt)) if on is not False]
    else:
        enabled = list(REGISTRY)
    if not enabled:
        return {}
    options = await get_model_options()
    choices = {}
    if chat_id:
        try:
            choices = storage.read(chat_id).get("preferences", {})
        except FileNotFoundError:
            raise HTTPException(404, "Chat not found.")
    selected = automatic_choice(options, enabled, choices)
    if not selected:
        return {}
    provider, choice = selected
    return {"provider": provider, **choice}


@router.patch("/api/utility-model")
async def save(change: UtilityEdit):
    value = AUTO
    if change.provider != "auto":
        if not supported(await get_model_options(), change.provider, change.model, change.effort):
            raise HTTPException(400, "Choose a model and reasoning level from the current catalog.")
        value = {"provider": change.provider, "model": change.model, "effort": change.effort}
    return private_store.update("summary-model", value, AUTO, change.revision)
