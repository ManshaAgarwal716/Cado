"""Reviewed local memories, proposals, retrieval, and explicit chat commands."""

import json
import re
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, Field, field_validator
from .db import connection
from .workspace import redact_secrets

Category = Literal["preference", "personal", "project", "goal", "workflow", "fact", "summary"]
CATEGORIES = ("preference", "personal", "project", "goal", "workflow", "fact", "summary")
STOPWORDS = {"a", "an", "and", "are", "about", "can", "do", "for", "help", "i", "in", "is", "me", "my", "of", "on", "please", "the", "to", "what", "with", "you", "your", "current", "remember"}
SENSITIVE = re.compile(r"\b(password|passcode|api key|secret|token|social security|ssn|credit card|bank account|medical|diagnosis|health condition|religion|sexuality|address|phone number)\b", re.I)


class MemoryInput(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    category: Category = "fact"
    importance: int = Field(default=3, ge=1, le=5)
    tags: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Memory cannot be blank")
        return value

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, tags: list[str]) -> list[str]:
        cleaned = [tag.strip().lower() for tag in tags]
        if any(not tag or len(tag) > 30 for tag in cleaned):
            raise ValueError("Tags must be 1–30 characters")
        return list(dict.fromkeys(cleaned))


class MemoryPatch(MemoryInput):
    pass


def _decode(row) -> dict:
    item = dict(row)
    item["content"] = redact_secrets(item["content"])
    item["tags"] = json.loads(item["tags"])
    item["tags"] = [redact_secrets(tag) for tag in item["tags"]]
    return item


def _require_safe_memory(data: MemoryInput) -> None:
    if any(redact_secrets(value) != value for value in (data.content, *data.tags)):
        raise ValueError("Credentials must not be stored in ordinary memory.")


def list_memories(query: str = "", category: str = "") -> list[dict]:
    with connection() as db:
        rows = db.execute("SELECT * FROM memories ORDER BY updated_at DESC LIMIT 500").fetchall()
    items = [_decode(row) for row in rows]
    if category:
        items = [item for item in items if item["category"] == category]
    if query:
        needle = query.casefold()
        items = [item for item in items if needle in (item["content"] + " " + " ".join(item["tags"])).casefold()]
    return items[:100]


def export_memories() -> list[dict]:
    with connection() as db:
        return [_decode(row) for row in db.execute('SELECT * FROM memories ORDER BY updated_at DESC')]


def get_memory(memory_id: str) -> dict | None:
    with connection() as db:
        row = db.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
    return _decode(row) if row else None


def create_memory(data: MemoryInput, source: str = "manual") -> dict:
    _require_safe_memory(data)
    identifier = str(uuid4())
    with connection() as db:
        db.execute("INSERT INTO memories(id, content, category, importance, source, tags) VALUES (?, ?, ?, ?, ?, ?)",
                   (identifier, data.content, data.category, data.importance, source, json.dumps(data.tags)))
    result = get_memory(identifier)
    assert result is not None
    return result


def update_memory(memory_id: str, data: MemoryPatch) -> dict | None:
    _require_safe_memory(data)
    with connection() as db:
        changed = db.execute("""UPDATE memories SET content = ?, category = ?, importance = ?, tags = ?,
                            updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?""",
                             (data.content, data.category, data.importance, json.dumps(data.tags), memory_id)).rowcount
    return get_memory(memory_id) if changed else None


def delete_memory(memory_id: str) -> bool:
    with connection() as db:
        return bool(db.execute("DELETE FROM memories WHERE id = ?", (memory_id,)).rowcount)


def clear_memories() -> int:
    with connection() as db:
        count = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        db.execute("DELETE FROM memories")
    return count


def list_proposals() -> list[dict]:
    with connection() as db:
        return [_decode(row) for row in db.execute("SELECT * FROM memory_proposals ORDER BY created_at DESC LIMIT 100").fetchall()]


def create_proposal(data: MemoryInput, source: str = "conversation") -> dict | None:
    _require_safe_memory(data)
    # A proposal is deduplicated against existing memories and pending proposals.
    with connection() as db:
        for table in ("memories", "memory_proposals"):
            if db.execute(f"SELECT 1 FROM {table} WHERE lower(content) = lower(?)", (data.content,)).fetchone():
                return None
        identifier = str(uuid4())
        db.execute("INSERT INTO memory_proposals(id, content, category, importance, source, tags) VALUES (?, ?, ?, ?, ?, ?)",
                   (identifier, data.content, data.category, data.importance, source, json.dumps(data.tags)))
        row = db.execute("SELECT * FROM memory_proposals WHERE id = ?", (identifier,)).fetchone()
        return _decode(row)


def approve_proposal(proposal_id: str, edited: MemoryInput | None = None) -> dict | None:
    with connection() as db:
        row = db.execute("SELECT * FROM memory_proposals WHERE id = ?", (proposal_id,)).fetchone()
        if not row:
            return None
        proposal = _decode(row)
        data = edited or MemoryInput(**{key: proposal[key] for key in ("content", "category", "importance", "tags")})
        _require_safe_memory(data)
        identifier = str(uuid4())
        db.execute("INSERT INTO memories(id, content, category, importance, source, tags) VALUES (?, ?, ?, ?, ?, ?)",
                   (identifier, data.content, data.category, data.importance, f"approved:{proposal['source']}", json.dumps(data.tags)))
        db.execute("DELETE FROM memory_proposals WHERE id = ?", (proposal_id,))
    return get_memory(identifier)


def reject_proposal(proposal_id: str) -> bool:
    with connection() as db:
        return bool(db.execute("DELETE FROM memory_proposals WHERE id = ?", (proposal_id,)).rowcount)


def _terms(value: str) -> set[str]:
    return {term for term in re.findall(r"[a-z0-9]+", value.casefold()) if len(term) > 2 and term not in STOPWORDS}


def retrieve_relevant(query: str, limit: int = 4) -> list[dict]:
    terms = _terms(query)
    if not terms:
        return []
    scored = []
    for item in list_memories():
        content_terms = _terms(item["content"] + " " + " ".join(item["tags"]))
        overlap = len(terms & content_terms)
        category_match = item["category"] in ("project", "goal", "preference", "workflow") and (
            item["category"] in terms or item["category"] + "s" in terms)
        if overlap or category_match:
            score = overlap * 10 + (5 if category_match else 0) + item["importance"]
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    result, used = [], 0
    for _, item in scored:
        cost = len(item["content"])
        if used + cost > 700:
            continue
        result.append(item)
        used += cost
        if len(result) >= limit:
            break
    return result


def propose_from_statement(message: str) -> dict | None:
    """Conservative opt-in suggestion for clear, non-sensitive self-descriptions."""
    from .productivity import get_settings
    if not get_settings()['memory_suggestions']:
        return None
    text = message.strip().rstrip(".!")
    if len(text) > 300 or redact_secrets(text) != text or SENSITIVE.search(text) or text.lower().startswith(("remember ", "forget ", "update ")):
        return None
    patterns = (
        (r"^(?:I prefer|My preference is)\s+(.+)$", "preference"),
        (r"^(?:My (?:current |active )?project is|I'm (?:building|working on))\s+(.+)$", "project"),
        (r"^(?:My goal is|I'm aiming to)\s+(.+)$", "goal"),
        (r"^(?:My workflow is|I usually)\s+(.+)$", "workflow"),
    )
    for pattern, category in patterns:
        if re.match(pattern, text, re.I) and len(text) >= 14:
            return create_proposal(MemoryInput(content=text, category=category), "conversation")
    return None


def memory_command(message: str) -> str | None:
    text = message.strip().rstrip(".!")
    remember = re.match(r"^remember(?: that)?\s+(.+)$", text, re.I)
    if remember:
        if redact_secrets(text) != text:
            return "Keep API credentials in your private backend configuration. I did not save this memory."
        content = remember.group(1).strip()
        if len(content) > 1000:
            return "That memory is too long. Please keep it under 1,000 characters."
        category = "preference" if "prefer" in content.lower() else "project" if "project" in content.lower() else "goal" if "goal" in content.lower() else "fact"
        saved = create_memory(MemoryInput(content=content, category=category), "explicit_chat")
        return f"Saved to memory: {saved['content']}"
    recall = re.match(r"^what (?:do you remember about|are) (?:my |the )?(.+?)(?:\?)?$", text, re.I)
    if recall:
        subject = recall.group(1).strip().rstrip("?")
        category = "project" if "project" in subject.lower() else "goal" if "goal" in subject.lower() else "preference" if "preference" in subject.lower() else ""
        found = list_memories(category=category) if category else retrieve_relevant(subject)
        if not found:
            return f"I don't have a saved memory about {subject}."
        return "Here's what I have saved:\n" + "\n".join(f"• {item['content']}" for item in found[:8])
    forget = re.match(r"^forget (?:that |my )?(.+)$", text, re.I)
    if forget:
        matches = retrieve_relevant(forget.group(1), limit=5)
        if len(matches) == 1:
            content = matches[0]["content"]
            delete_memory(matches[0]["id"])
            return f"Forgot this memory: {content}"
        if not matches:
            return "I couldn't find a matching saved memory. Check the Memory page to find it."
        return "I found more than one matching memory. Please delete the exact one from the Memory page."
    update = re.match(r"^update my (preference|project|goal|workflow) to\s+(.+)$", text, re.I)
    if update:
        if redact_secrets(text) != text:
            return "Keep API credentials in your private backend configuration. I did not change this memory."
        category, replacement = update.group(1).lower(), update.group(2).strip()
        candidates = list_memories(category=category)
        if len(candidates) != 1:
            return f"I found {len(candidates)} saved {category} memories. Please edit the exact one on the Memory page."
        updated = update_memory(candidates[0]["id"], MemoryPatch(content=replacement, category=category,
                               importance=candidates[0]["importance"], tags=candidates[0]["tags"]))
        return f"Updated your {category}: {updated['content']}" if updated else "I couldn't update that memory."
    return None
