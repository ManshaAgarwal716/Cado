"""Validated HTTP API for local memory management."""

from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from . import memory

router = APIRouter(prefix="/memories", tags=["memory"])


@router.get("")
def list_items(q: str = Query(default="", max_length=100), category: memory.Category | None = None) -> list[dict]:
    return memory.list_memories(q.strip(), category or "")


@router.post("", status_code=201)
def create_item(data: memory.MemoryInput) -> dict:
    try:
        return memory.create_memory(data)
    except ValueError:
        raise HTTPException(422, "Memory contains a credential or invalid content.") from None


class ClearRequest(BaseModel):
    confirm: Literal["DELETE ALL MEMORIES"]


@router.post("/clear")
def clear_items(_request: ClearRequest) -> dict[str, int]:
    return {"deleted": memory.clear_memories()}


@router.get("/proposals")
def proposals() -> list[dict]:
    return memory.list_proposals()


@router.get('/export')
def export_items() -> list[dict]:
    return memory.export_memories()


@router.post("/proposals/{proposal_id}/approve", status_code=201)
def approve(proposal_id: str, data: memory.MemoryInput | None = None) -> dict:
    try:
        result = memory.approve_proposal(proposal_id, data)
    except ValueError:
        raise HTTPException(422, "Memory contains a credential or invalid content.") from None
    if result is None:
        raise HTTPException(404, "Proposal not found")
    return result


@router.delete("/proposals/{proposal_id}", status_code=204)
def reject(proposal_id: str) -> None:
    if not memory.reject_proposal(proposal_id):
        raise HTTPException(404, "Proposal not found")


@router.get("/{memory_id}")
def get_item(memory_id: str) -> dict:
    result = memory.get_memory(memory_id)
    if result is None:
        raise HTTPException(404, "Memory not found")
    return result


@router.put("/{memory_id}")
def update_item(memory_id: str, data: memory.MemoryPatch) -> dict:
    try:
        result = memory.update_memory(memory_id, data)
    except ValueError:
        raise HTTPException(422, "Memory contains a credential or invalid content.") from None
    if result is None:
        raise HTTPException(404, "Memory not found")
    return result


@router.delete("/{memory_id}", status_code=204)
def delete_item(memory_id: str) -> None:
    if not memory.delete_memory(memory_id):
        raise HTTPException(404, "Memory not found")
