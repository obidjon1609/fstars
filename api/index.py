import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from runtime import WEBHOOK_PATH, runtime  # noqa: E402

logger = logging.getLogger(__name__)


async def _read_body(receive) -> bytes:
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            break
    return b"".join(chunks)


async def _respond(send, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in headers]
    raw_headers.append((b"content-length", str(len(body)).encode()))
    await send({"type": "http.response.start", "status": status, "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] != "http":
        return

    body = await _read_body(receive)
    path = scope["path"]
    headers = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in scope["headers"]]
    header_map = {k.lower(): v for k, v in headers}

    try:
        await runtime.ensure_started()
        if path == WEBHOOK_PATH and scope["method"] == "POST":
            status = await runtime.handle_webhook(header_map, body)
            await _respond(send, status, [("content-type", "text/plain")], b"ok")
            return
        if path == "/api/webhook/status" and scope["method"] == "GET":
            status, payload = await runtime.handle_webhook_status(header_map)
            await _respond(
                send,
                status,
                [("content-type", "application/json")],
                json.dumps(payload).encode(),
            )
            return
        if path.startswith("/api/cron/"):
            status, payload = await runtime.handle_cron(path, header_map)
            await _respond(
                send,
                status,
                [("content-type", "application/json")],
                json.dumps(payload).encode(),
            )
            return
        status, out_headers, payload = await runtime.proxy(
            scope["method"],
            path,
            scope.get("query_string", b"").decode(),
            headers,
            body,
        )
        await _respond(send, status, out_headers, payload)
    except Exception:
        logger.exception("Request failed: %s", path)
        await _respond(
            send,
            500,
            [("content-type", "application/json")],
            b'{"ok": false, "error": "internal_error"}',
        )
