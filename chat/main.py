import logging
from typing import Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_validator
from .config import setting
from .gemini import Gemini, ProviderError
from .rate_limit import enforce_rate_limit
from .chat_graph import build_graph
from knowledge_sources.knowledge import KnowledgeError
from contact.router import router as contact_router

logger = logging.getLogger('uvicorn.error')

UNAVAILABLE_MESSAGE = 'The chat service is temporarily unavailable. It may have reached its usage limit. Please try again later.'

app = FastAPI(title='Personal Chatbot API')
app.add_middleware(CORSMiddleware, allow_origins=[origin.strip() for origin in setting('ALLOWED_ORIGINS').split(',') if origin.strip()], allow_methods=['POST', 'GET'], allow_headers=['Content-Type'], expose_headers=['Retry-After'])
app.include_router(contact_router)
graph = build_graph(Gemini())


class Source(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=500)
    section: str = Field(min_length=1, max_length=500)


class Message(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=2000)
    sources: list[Source] = Field(default_factory=list, max_length=20)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[Message] = Field(default_factory=list, max_length=8)

    @field_validator('message')
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError('Message cannot be blank')
        return value.strip()


class ChatResponse(BaseModel):
    answer: str
    intent: Literal['personal', 'general', 'contact']
    sources: list[Source] = Field(default_factory=list)
    action: dict[str, str] | None = None
    actions: list[dict[str, str]] | None = None


def response_actions(result):
    actions = [result['action']] if result.get('action') else []
    if result.get('wants_resume'):
        actions.append({'type': 'download_resume'})
    return actions


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.post('/api/chat', response_model=ChatResponse, response_model_exclude_none=True)
def chat(request: ChatRequest, http_request: Request):
    enforce_rate_limit(http_request, 'chat')
    try:
        result = graph.invoke({'message': request.message, 'history': [item.model_dump() for item in request.history]})
        actions = response_actions(result)
        return ChatResponse(answer=result['answer'], intent=result['intent'], sources=result.get('sources', []), action=actions[0] if actions else None, actions=actions if len(actions) > 1 else None)
    except ProviderError as exc:
        logger.exception('Chat request failed: provider error')
        raise HTTPException(status_code=503, detail=UNAVAILABLE_MESSAGE) from exc
    except (KnowledgeError, ValueError) as exc:
        logger.exception('Chat request failed: knowledge or validation error')
        raise HTTPException(status_code=503, detail='The chat service is temporarily unavailable. Please try again later.') from exc


class StreamRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')

    @field_validator('message')
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError('Message cannot be blank')
        return value.strip()


@app.post('/api/chat/stream')
def stream_chat(request: StreamRequest, http_request: Request):
    import json
    import queue
    import threading
    from fastapi.responses import StreamingResponse
    from .session_store import store

    enforce_rate_limit(http_request, 'chat')
    try:
        session_id, turns = store.begin(request.session_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail='Session expired or does not exist.') from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    events = queue.Queue()
    history = []
    for turn in turns:
        history.extend([{'role': 'user', 'content': turn['query']}, {'role': 'assistant', 'content': turn['answer'], 'sources': turn['sources']}])

    def publish(name, data):
        events.put((name, data))

    def run():
        turn = None
        finished = False
        try:
            result = graph.invoke({'message': request.message, 'history': history}, config={'configurable': {
                'progress': lambda stage: publish('status', {'stage': stage}),
                'answer_delta': lambda text: publish('answer', {'text': text}),
            }})
            turn = {'query': request.message, 'answer': result['answer'], 'sources': result.get('sources', [])}
            store.finish(session_id, turn)
            finished = True
            publish('sources', {'sources': result.get('sources', [])})
            for action in response_actions(result):
                publish('action', action)
            publish('done', {'session_id': session_id, 'intent': result['intent']})
        except ProviderError:
            logger.exception('Streaming chat failed: provider error')
            publish('error', {'message': UNAVAILABLE_MESSAGE})
        except Exception:
            logger.exception('Streaming chat failed')
            publish('error', {'message': 'The chat service is temporarily unavailable. Please try again later.'})
        finally:
            if not finished:
                store.finish(session_id)
            events.put(None)

    def stream():
        yield f"event: session\ndata: {json.dumps({'session_id': session_id})}\n\n"
        threading.Thread(target=run, daemon=True).start()
        while True:
            try:
                event = events.get(timeout=15)
            except queue.Empty:
                yield ': keep-alive\n\n'
                continue
            if event is None:
                break
            name, data = event
            yield f'event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'

    return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})
