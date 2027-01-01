import logging
import time
import os
import json
import sqlite3
import hmac
from pathlib import Path
from contextlib import asynccontextmanager
from contextlib import nullcontext
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from .ai import generate_reply, stream_reply
from .db import initialize
from . import config, conversations, memory
from .memory_routes import router as memory_router
from .agent_routes import router as agent_router
from .mac_routes import router as mac_router
from .productivity_routes import router as productivity_router
from .provider_routes import router as provider_router
from .schedule_routes import router as schedule_router
from .profile_routes import router as profile_router
from .model_provider import ProviderError
from .workspace import redact_secrets
from .schemas import ChatRequest, ChatResponse, ConversationMessageRequest, RenameRequest

logger = logging.getLogger(__name__)
@asynccontextmanager
async def lifespan(_app: FastAPI):
    from .instance_lock import InstanceLock
    if os.getenv('CADO_DISTRIBUTION') == '1':
        os.umask(0o077)
        if not os.getenv('CADO_LOCAL_TOKEN'):
            raise RuntimeError('Launch Cado through its authenticated desktop application.')
    with (nullcontext() if os.getenv('CADO_DISABLE_WORKER') == '1' else InstanceLock()):
        initialize()
        from .tasks import recover_interrupted
        recover_interrupted()
        from .worker import TaskWorker
        worker = None if os.getenv('CADO_DISABLE_WORKER') == '1' else TaskWorker()
        _app.state.task_worker = worker
        if worker:
            worker.start()
        from . import search_service
        service = None
        if worker and os.getenv('CADO_DESKTOP_MODE') == '1':
            service = search_service.SearchService()
            search_service.active_service = service
            service.start(automatic=True)
        try:
            yield
        finally:
            if service:
                await service.stop()
                search_service.active_service = None
            if worker:
                await worker.stop()


app = FastAPI(title="Cado API", version=config.APP_VERSION, lifespan=lifespan)
app.include_router(memory_router)
app.include_router(agent_router)
app.include_router(mac_router)
app.include_router(productivity_router)
app.include_router(provider_router)
app.include_router(schedule_router)
app.include_router(profile_router)

@app.middleware('http')
async def local_access(request: Request, call_next):
    """Desktop session token and browser-origin guard for local personal APIs."""
    if request.url.path.startswith('/api/'):
        request.scope['path'] = request.url.path[4:]
        request.scope['raw_path'] = request.scope['path'].encode()
    if request.method == 'OPTIONS':
        return await call_next(request)
    host = request.headers.get('host', '').split(':')[0]
    if host not in ('127.0.0.1', 'localhost', 'testserver'):
        return JSONResponse(status_code=403, content={'detail': 'Local access only.'})
    token = os.getenv('CADO_LOCAL_TOKEN')
    origin = request.headers.get('origin')
    if origin and request.method not in ('GET', 'HEAD'):
        allowed = (f'http://127.0.0.1:{request.url.port or 80}', f'http://localhost:{request.url.port or 80}')
        if not token:
            allowed += ('http://127.0.0.1:5173', 'http://localhost:5173')
        if origin not in allowed:
            return JSONResponse(status_code=403, content={'detail': 'Untrusted origin.'})
    if token:
        # The native supervisor authenticates with a header. URLSession may also
        # carry an older WebKit cookie, so the explicit header takes precedence.
        supplied = request.headers.get('X-Cado-Token') or request.cookies.get('cado_session', '')
        if not hmac.compare_digest(supplied, token):
            logger.warning('Rejected local session: header=%s cookie=%s',
                           bool(request.headers.get('X-Cado-Token')),
                           bool(request.cookies.get('cado_session')))
            return JSONResponse(status_code=401, content={'detail': 'Local session required.'})
    response = await call_next(request)
    if token:
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    return response


@app.exception_handler(sqlite3.DatabaseError)
async def database_error(_request: Request, _exc: sqlite3.DatabaseError) -> JSONResponse:
    logger.error("Database operation failed")
    return JSONResponse(status_code=503, content={"detail": "Local database is unavailable."})


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    # Avoid echoing rejected values (which may contain credentials or private text).
    return JSONResponse(status_code=422, content={'detail': 'The request contains missing or invalid fields. Check the form and try again.'})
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
        return ChatResponse(reply=redact_secrets(command_reply))
    return ChatResponse(reply=await safe_generate(request.message, request.history))


async def safe_generate(message: str, history: list) -> str:
    try:
        return await generate_reply(message, history, memory.retrieve_relevant(message))
    except ProviderError as exc:
        status = {'rate_limited': 429, 'budget': 429, 'invalid_key': 401,
                  'missing_key': 503, 'timeout': 503, 'unavailable': 503, 'configuration': 503}.get(exc.state, 502)
        raise HTTPException(status, str(exc), headers={'Retry-After': str(max(1, int(exc.retry_at - time.time())))} if exc.retry_at else None) from None
    except RuntimeError:
        logger.warning("Chat failed")
        raise HTTPException(502, "AI service returned an empty response.") from None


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
    result = conversations.append_exchange(None, redact_secrets(request.message), redact_secrets(reply))
    if not memory_command_like(request.message):
        memory.propose_from_statement(redact_secrets(request.message))
    return result


@app.post("/conversations/{conversation_id}/messages")
async def continue_conversation(conversation_id: str, request: ConversationMessageRequest) -> dict:
    history = conversations.model_history(conversation_id)
    if history is None:
        raise HTTPException(404, "Conversation not found")
    reply = memory.memory_command(request.message)
    if reply is None:
        reply = await safe_generate(request.message, history)
    result = conversations.append_exchange(conversation_id, redact_secrets(request.message), redact_secrets(reply))
    if not memory_command_like(request.message):
        memory.propose_from_statement(redact_secrets(request.message))
    return result


def memory_command_like(message: str) -> bool:
    return message.lower().startswith(("remember ", "forget ", "update my ", "what do you remember", "what are my "))


def _sse(kind: str, payload: dict) -> str:
    return f"event: {kind}\ndata: {json.dumps(payload)}\n\n"


async def _stream_conversation(message: str, conversation_id: str | None):
    history = conversations.model_history(conversation_id) if conversation_id else []
    if history is None:
        raise HTTPException(404, 'Conversation not found')

    async def events():
        reply = ''
        usage = None
        try:
            command = memory.memory_command(message)
            if command is not None:
                reply = redact_secrets(command)
                yield _sse('delta', {'text': reply})
            else:
                complete = False
                async for kind, value in stream_reply(message, history, memory.retrieve_relevant(message)):
                    if kind == 'delta':
                        reply += value
                        yield _sse('delta', {'text': value})
                    elif kind == 'completed':
                        complete = True
                        if isinstance(value, dict):
                            usage = value
                if not complete or not reply.strip():
                    raise RuntimeError('Model returned no completed response')
            saved = conversations.append_exchange(conversation_id, redact_secrets(message), redact_secrets(reply))
            if not memory_command_like(message):
                memory.propose_from_statement(redact_secrets(message))
            yield _sse('done', {'conversation': saved, 'usage': usage})
        except Exception as exc:
            logger.warning('Chat stream failed: %s', type(exc).__name__)
            detail = 'Chat could not complete. Please retry.'
            code = 'model_failure'
            payload = {'code': code, 'detail': detail}
            if isinstance(exc, ProviderError):
                payload = {'code': exc.state, 'detail': str(exc), 'retry_at': exc.retry_at}
            yield _sse('error', payload)

    return StreamingResponse(events(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache'})


@app.post('/conversations/messages/stream')
async def start_conversation_stream(request: ConversationMessageRequest):
    return await _stream_conversation(request.message, None)


@app.post('/conversations/{conversation_id}/messages/stream')
async def continue_conversation_stream(conversation_id: str, request: ConversationMessageRequest):
    return await _stream_conversation(request.message, conversation_id)


@app.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, request: RenameRequest) -> dict:
    if not conversations.rename_conversation(conversation_id, request.title):
        raise HTTPException(404, "Conversation not found")
    return get_conversation(conversation_id)


@app.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str) -> None:
    if not conversations.delete_conversation(conversation_id):
        raise HTTPException(404, "Conversation not found")


_FRONTEND = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'

@app.get('/')
def desktop_frontend():
    index = _FRONTEND / 'index.html'
    if not index.is_file():
        raise HTTPException(503, 'Build the frontend before launching the desktop app.')
    return FileResponse(index)

@app.get('/assets/{asset_path:path}')
def desktop_asset(asset_path: str):
    candidate = (_FRONTEND / 'assets' / asset_path).resolve()
    if not candidate.is_relative_to((_FRONTEND / 'assets').resolve()) or not candidate.is_file():
        raise HTTPException(404, 'Asset not found')
    return FileResponse(candidate)
