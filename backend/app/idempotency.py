"""Idempotency-Key support for mutating API calls (ASGI middleware).

- First request with a key: a placeholder row is written (status 0 = in progress),
  the request runs, and the response is stored.
- Replay with the same key and the same request: the stored response is returned
  with header `Idempotent-Replayed: true`; the handler does not run again.
- Same key, different request: 409. Same key while the first is still running: 409.
- 5xx responses are not stored, so a client can safely retry with the same key.

Multipart bodies are hashed with their random boundary removed, so re-sending the same
file with the same key is recognised as the same request.
"""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import anyio
from sqlalchemy.exc import IntegrityError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.db import session_scope
from app.models import IdempotencyRecord, utcnow
from app.observability import metrics

HEADER = b"idempotency-key"
METHODS = {"POST", "PUT", "PATCH", "DELETE"}
TTL = timedelta(hours=24)


def _request_hash(method: str, path: str, query: bytes, body: bytes, content_type: str) -> str:
    if "multipart/form-data" in content_type and "boundary=" in content_type:
        boundary = content_type.split("boundary=", 1)[1].split(";")[0].strip().strip('"').encode()
        body = body.replace(boundary, b"")
    h = hashlib.sha256()
    for part in (method.encode(), path.encode(), query, body):
        h.update(part)
        h.update(b"\x00")
    return h.hexdigest()


def _reserve(key: str, method: str, path: str, req_hash: str) -> IdempotencyRecord | None:
    """Insert the in-progress placeholder. Returns the existing record if the key is taken."""
    with session_scope() as s:
        existing = s.get(IdempotencyRecord, key)
        if existing is not None:
            if existing.created_at and existing.created_at.replace(tzinfo=existing.created_at.tzinfo or utcnow().tzinfo) < utcnow() - TTL:
                s.delete(existing)
                s.flush()
            else:
                s.expunge(existing)
                return existing
        s.add(IdempotencyRecord(key=key, method=method, path=path, request_hash=req_hash, status_code=0, response_body=""))
    return None


def _reserve_safe(key: str, method: str, path: str, req_hash: str) -> IdempotencyRecord | None:
    try:
        return _reserve(key, method, path, req_hash)
    except IntegrityError:  # lost a race with a concurrent identical request
        with session_scope() as s:
            rec = s.get(IdempotencyRecord, key)
            s.expunge(rec)
            return rec


def _store(key: str, status: int, body: bytes, content_type: str) -> None:
    with session_scope() as s:
        rec = s.get(IdempotencyRecord, key)
        if rec is None:
            return
        if status >= 500:
            s.delete(rec)
        else:
            rec.status_code, rec.response_body, rec.content_type = status, body.decode("utf-8", "replace"), content_type


class IdempotencyMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in METHODS:
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        raw_key = headers.get(HEADER)
        if not raw_key:
            await self.app(scope, receive, send)
            return
        key = raw_key.decode()[:255]

        chunks = []
        more = True
        while more:
            message = await receive()
            chunks.append(message.get("body", b""))
            more = message.get("more_body", False)
        body = b"".join(chunks)
        content_type = headers.get(b"content-type", b"").decode()
        req_hash = _request_hash(scope["method"], scope["path"], scope.get("query_string", b""), body, content_type)

        existing = await anyio.to_thread.run_sync(_reserve_safe, key, scope["method"], scope["path"], req_hash)
        if existing is not None:
            if existing.request_hash != req_hash:
                await _send_json(send, 409, {"detail": "Idempotency-Key was already used for a different request"})
            elif existing.status_code == 0:
                await _send_json(send, 409, {"detail": "A request with this Idempotency-Key is still in progress"})
            else:
                metrics.IDEMPOTENT_REPLAYS.inc()
                await send({"type": "http.response.start", "status": existing.status_code,
                            "headers": [(b"content-type", existing.content_type.encode()),
                                        (b"idempotent-replayed", b"true")]})
                await send({"type": "http.response.body", "body": existing.response_body.encode()})
            return

        delivered = False

        async def replay_receive() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status = 500
        resp_ct = "application/json"
        resp_body: list[bytes] = []

        async def capture_send(message: Message) -> None:
            nonlocal status, resp_ct
            if message["type"] == "http.response.start":
                status = message["status"]
                for k, v in message.get("headers", []):
                    if k.lower() == b"content-type":
                        resp_ct = v.decode()
            elif message["type"] == "http.response.body":
                resp_body.append(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, replay_receive, capture_send)
        finally:
            await anyio.to_thread.run_sync(_store, key, status, b"".join(resp_body), resp_ct)


async def _send_json(send: Send, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode()
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": body})
