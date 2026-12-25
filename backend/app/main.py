import logging
import sqlite3
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from openai import APIConnectionError, APIStatusError, APITimeoutError, RateLimitError
from .ai import generate_reply
from .db import initialize
from . import conversations, memory
from .memory_routes import router as memory_router
from .agent_routes import router as agent_router
from .schemas import ChatRequest, ChatResponse, ConversationMessageRequest, RenameRequest

logger = logging.getLogger(__name__)
@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize()
    from .tasks import recover_interrupted
    recover_interrupted()
    yield


app = FastAPI(title="Cado API", version="0.3.0", lifespan=lifespan)
app.include_router(memory_router)
app.include_router(agent_router)


@app.exception_handler(sqlite3.DatabaseError)
async def database_error(_request: Request, _exc: sqlite3.DatabaseError) -> JSONResponse:
    logger.error("Database operation failed")
    return JSONResponse(status_code=503, content={"detail": "Local database is unavailable."})
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    command_reply = memory.memory_command(request.message)
    if command_reply is not None:
        return ChatResponse(reply=command_reply)
    return ChatResponse(reply=await safe_generate(request.message, request.history))


async def safe_generate(message: str, history: list) -> str:
    try:
        return await generate_reply(message, history, memory.retrieve_relevant(message))
    except RateLimitError as exc:
        raise HTTPException(429, "AI service rate limit reached. Try again shortly.") from exc
    except (APIConnectionError, APITimeoutError) as exc:
        raise HTTPException(503, "AI service is temporarily unavailable.") from exc
    except APIStatusError as exc:
        logger.warning("OpenAI API status: %s", exc.status_code)
        raise HTTPException(502, "AI service could not complete the request.") from exc
    except RuntimeError as exc:
        if str(exc) == "OPENAI_API_KEY is not configured":
            raise HTTPException(503, "Backend API key is not configured.") from exc
        logger.exception("Chat failed")
        raise HTTPException(502, "AI service returned an empty response.") from exc


@app.get("/conversations")
def list_conversations(q: str = Query(default="", max_length=100)) -> list[dict]:
    return conversations.list_conversations(q.strip())


@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict:
    result = conversations.get_conversation(conversation_id)
    if result is None:
        raise HTTPException(404, "Conversation not found")
    return result


@app.post("/conversations/messages")
async def start_conversation(request: ConversationMessageRequest) -> dict:
    reply = memory.memory_command(request.message)
    if reply is None:
        reply = await safe_generate(request.message, [])
    result = conversations.append_exchange(None, request.message, reply)
    if not memory_command_like(request.message):
        memory.propose_from_statement(request.message)
    return result


@app.post("/conversations/{conversation_id}/messages")
async def continue_conversation(conversation_id: str, request: ConversationMessageRequest) -> dict:
    history = conversations.model_history(conversation_id)
    if history is None:
        raise HTTPException(404, "Conversation not found")
    reply = memory.memory_command(request.message)
    if reply is None:
        reply = await safe_generate(request.message, history)
    result = conversations.append_exchange(conversation_id, request.message, reply)
    if not memory_command_like(request.message):
        memory.propose_from_statement(request.message)
    return result


def memory_command_like(message: str) -> bool:
    return message.lower().startswith(("remember ", "forget ", "update my ", "what do you remember", "what are my "))


@app.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, request: RenameRequest) -> dict:
    if not conversations.rename_conversation(conversation_id, request.title):
        raise HTTPException(404, "Conversation not found")
    return get_conversation(conversation_id)


@app.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str) -> None:
    if not conversations.delete_conversation(conversation_id):
        raise HTTPException(404, "Conversation not found")
