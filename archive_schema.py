"""Validate portable chat data before it enters the user's library."""
from datetime import datetime
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app_preferences import Provider, Role
from attachments import validate_attachments
from conversation_actions import valid_comparison


def valid_time(value):
    if value:
        try:
            return datetime.fromisoformat(value).isoformat(timespec="milliseconds")
        except (ValueError, OverflowError):
            raise ValueError("Invalid timestamp")
    return value


def safe_url(value):
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("Invalid source URL")
    return value


def check_comparisons(values):
    if not all(re.fullmatch("[a-f0-9]{64}", key) and valid_comparison(value) for key, value in values.items()):
        raise ValueError("Invalid cached comparison")
    return values


class Record(BaseModel):
    model_config = ConfigDict(strict=True)


Time = Annotated[str, AfterValidator(valid_time)]
Identifier = Annotated[str, Field(min_length=1, max_length=200)]
Positive = Annotated[int, Field(ge=1)]
Nonnegative = Annotated[int, Field(ge=0)]


class Source(Record):
    url: Annotated[str, AfterValidator(safe_url)]
    title: str | None = None


class ErrorDetails(Record):
    message: str
    stderr: str = ""


class Message(Record):
    speaker: Literal["me"] | Provider
    text: str
    timestamp: Time | None = None
    duration_ms: Nonnegative | None = None
    message_id: Identifier | None = None
    turn_id: Identifier | None = None
    round: Positive | None = None
    discussion_id: Identifier | None = None
    mode: str | None = None
    request_kind: str | None = None
    phase: Literal["critique", "evaluation"] | None = None
    model: str | None = None
    effort: str | None = None
    challenge_index: Nonnegative | None = None
    web_search: bool | None = None
    searched_web: bool | None = None
    sources: list[Source] = Field(default_factory=list)
    error: ErrorDetails | None = None
    attachments: Annotated[list[dict], AfterValidator(validate_attachments)] = Field(default_factory=list)


class Discussion(Record):
    id: Identifier
    status: Literal["running", "agreed", "limit", "revised", "stopped", "error", "interrupted"]
    start_index: Nonnegative
    end_index: Nonnegative
    round: Positive
    max_rounds: Positive
    max_replies: Positive | None = None
    agreement: str | None = None
    participants: list[Provider] = Field(default_factory=list)
    agreed_by: list[Provider] = Field(default_factory=list)
    detail: str | None = None


class Summary(Record):
    text: str
    through_index: Positive
    created_at: Time | None = None
    provider: Provider | None = None
    model: str | None = None
    effort: str | None = None


class Stats(Record):
    turns: Nonnegative
    chars_sent: Nonnegative
    legacy: bool = False


class Choice(Record):
    model: str
    effort: str


class ArchiveChat(Record):
    title: str
    messages: list[Message]
    updated_at: Time | None = None
    pinned: bool | None = None
    renamed: bool | None = None
    web_search: bool | None = None
    roles: dict[Provider, Role] = Field(default_factory=dict)
    preferences: dict[Provider, Choice] = Field(default_factory=dict)
    stats: Stats | None = None
    comparisons: Annotated[dict, AfterValidator(check_comparisons)] = Field(default_factory=dict)
    discussions: list[Discussion] = Field(default_factory=list)
    context_summary: Summary | None = None
    memory: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def check_indexes(self):
        ids = set()
        for index, message in enumerate(self.messages):
            if message.challenge_index is not None and message.challenge_index >= index:
                raise ValueError("The challenge target must precede the reply")
            if message.message_id:
                if message.message_id in ids:
                    raise ValueError("Duplicate message identifier")
                ids.add(message.message_id)
        size = len(self.messages)
        if any(not discussion.start_index <= discussion.end_index <= size for discussion in self.discussions):
            raise ValueError("Invalid discussion range")
        if self.context_summary and self.context_summary.through_index > size:
            raise ValueError("Invalid summary range")
        return self
