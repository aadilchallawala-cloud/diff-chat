"""Human-readable chat titles for new, imported, and previously saved chats."""
import re

BLOCK_MARKS = re.compile(r"^(?:(?:>\s*|#{1,6}\s+|(?:[-*+] |\d+[.)]\s+))(?:\[[ xX]\]\s*)?)+")
SUMMARY_LABEL = re.compile(
    r"^(?:(?:here(?:['’]s| is)\s+)?(?:a |the )?(?:brief |concise |neutral )?"
    r"(?:(?:carry[- ]forward|chat|conversation)\s+)?summary"
    r"(?:\s+(?:from|of) (?:the |our |this |your )?(?:(?:previous|earlier|last) )?"
    r"(?:chat|conversation|discussion)(?: so far)?)?|earlier messages summarized|"
    r"(?:chat |conversation )?title|tl;?dr)"
    r"(?:\s*[:—–]\s*|\s+-\s+|[. …]*$)", re.IGNORECASE
)


def plain_title(text, *, skip_labels=True):
    for raw in text.splitlines():
        line = BLOCK_MARKS.sub("", raw.strip())
        if not line or line.startswith(("```", "~~~")) or re.fullmatch(r"[#*_~\s=-]+", line):
            continue
        line = re.sub(r"!?(?:\[([^\]]+)\])\((?:[^()]|\([^()]*\))*\)", r"\1", line)
        line = re.sub(r"(?<!\w)([*_]{1,3}|~~)(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", line)
        line = re.sub(r"(`+)(.+?)\1", r"\2", line)
        line = re.sub(r"\s+#+\s*$", "", line)
        # A legacy auto-title may end mid-span after its first 55 characters.
        line = re.sub(r"^([*_]{2,3}|`+)(?=\S)", "", line)
        if skip_labels:
            line = SUMMARY_LABEL.sub("", line).strip()
        line = " ".join(line.split())
        if line:
            return line
    return ""


def from_message(text):
    line = plain_title(text)
    sentence = re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
    if len(sentence) <= 56:
        return sentence
    prefix = sentence[:55].rstrip()
    if not sentence[55].isspace() and " " in prefix:
        prefix = prefix.rsplit(" ", 1)[0]
    return prefix + "…"


def for_chat(chat):
    title = chat["title"].strip()
    # Branch/continuation identifiers belong to the chat, even if its parent
    # supplied a boilerplate title that needs recovering from the conversation.
    suffix = re.search(r"(?: \((?:branch|continued)\))+$", title)
    base = title[:suffix.start()] if suffix else title
    cleaned = plain_title(base, skip_labels=not chat.get("renamed"))
    if not cleaned or (cleaned == "New chat" and not chat.get("renamed")):
        messages = chat.get("messages", [])
        for message in (m for m in messages if m["speaker"] == "me"):
            cleaned = from_message(message["text"])
            if cleaned:
                break
        if not cleaned:
            cleaned = next((topic for m in messages if (topic := from_message(m["text"]))), "")
    return (cleaned or "New chat") + (suffix.group() if suffix else "")
