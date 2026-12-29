"""Local HTTP IPC server for Antigravity hooks and MCP server (default 127.0.0.1:7742).

Uses ``aiohttp.web`` when installed and provides a standards-compliant pure-asyncio
HTTP/1.1 fallback so the daemon and test suite run cleanly even in zero-dependency
environments.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class IpcError(Exception):
    """Structured HTTP error returned as JSON."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class DaemonIpcHandler(Protocol):
    """Interface implemented by MarvinDaemon for HTTP IPC routes."""

    def get_health(self) -> dict[str, Any]: ...
    def get_status(self) -> dict[str, Any]: ...
    def enqueue_hook_event(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def handle_notify(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def handle_review(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def handle_face(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    async def handle_speak(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    def handle_get_settings(self) -> dict[str, Any]: ...
    async def handle_update_settings(self, payload: dict[str, Any]) -> dict[str, Any]: ...


_STATUS_PHRASES: dict[int, str] = {
    200: "OK",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    500: "Internal Server Error",
}


class IpcServer:
    """Async HTTP IPC server with aiohttp primary backend and asyncio stdlib fallback."""

    def __init__(
        self,
        handler: DaemonIpcHandler,
        *,
        host: str = "127.0.0.1",
        port: int = 7742,
        prefer_aiohttp: bool = True,
    ) -> None:
        self._handler = handler
        self._host = host
        self._port = port
        self._prefer_aiohttp = prefer_aiohttp
        self._bound_port: int = port
        self._backend: str = "none"

        # aiohttp state
        self._runner: Any = None
        self._site: Any = None

        # stdlib asyncio fallback state
        self._asyncio_server: asyncio.AbstractServer | None = None

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return self._bound_port

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def base_url(self) -> str:
        return f"http://{self._host}:{self._bound_port}"

    async def start(self) -> None:
        if self._prefer_aiohttp:
            try:
                await self._start_aiohttp()
                return
            except ImportError:
                logger.info("aiohttp not installed; starting built-in asyncio HTTP IPC server")
        await self._start_asyncio_fallback()

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
        if self._asyncio_server is not None:
            self._asyncio_server.close()
            await self._asyncio_server.wait_closed()
            self._asyncio_server = None
        self._backend = "none"

    # ------------------------------------------------------------------
    # Unified request router
    # ------------------------------------------------------------------

    async def dispatch(
        self, method: str, path: str, body_bytes: bytes
    ) -> tuple[int, dict[str, Any]]:
        clean_path = path.split("?", 1)[0].rstrip("/") or "/"
        upper_method = method.upper()

        try:
            if clean_path == "/health":
                if upper_method != "GET":
                    return 405, {"ok": False, "error": "Method not allowed"}
                return 200, self._handler.get_health()

            if clean_path == "/api/status":
                if upper_method != "GET":
                    return 405, {"ok": False, "error": "Method not allowed"}
                return 200, self._handler.get_status()

            if clean_path == "/api/settings":
                if upper_method == "GET":
                    return 200, self._handler.handle_get_settings()
                if upper_method == "POST":
                    payload = self._parse_json_body(body_bytes)
                    return 200, await self._handler.handle_update_settings(payload)
                return 405, {"ok": False, "error": "Method not allowed"}

            if clean_path in {
                "/api/event",
                "/api/notify",
                "/api/review",
                "/api/face",
                "/api/speak",
            }:
                if upper_method != "POST":
                    return 405, {"ok": False, "error": "Method not allowed"}
                payload = self._parse_json_body(body_bytes)
                if clean_path == "/api/event":
                    return 200, self._handler.enqueue_hook_event(payload)
                if clean_path == "/api/notify":
                    return 200, await self._handler.handle_notify(payload)
                if clean_path == "/api/review":
                    return 200, await self._handler.handle_review(payload)
                if clean_path == "/api/face":
                    return 200, await self._handler.handle_face(payload)
                if clean_path == "/api/speak":
                    return 200, await self._handler.handle_speak(payload)

            return 404, {"ok": False, "error": f"Unknown route: {clean_path}"}
        except IpcError as exc:
            return exc.status, {"ok": False, "error": exc.message}
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc)}
        except Exception as exc:
            logger.exception("Unhandled IPC error on %s %s", upper_method, clean_path)
            return 500, {"ok": False, "error": str(exc)}

    @staticmethod
    def _parse_json_body(body_bytes: bytes) -> dict[str, Any]:
        if not body_bytes or not body_bytes.strip():
            return {}
        try:
            data = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise IpcError(400, f"Invalid JSON body: {exc}") from exc
        if not isinstance(data, dict):
            raise IpcError(400, "JSON body must be an object")
        return data

    # ------------------------------------------------------------------
    # Primary backend: aiohttp.web
    # ------------------------------------------------------------------

    async def _start_aiohttp(self) -> None:
        from aiohttp import web  # type: ignore[import-not-found]

        async def _aiohttp_entry(request: Any) -> Any:
            body = await request.read()
            status, data = await self.dispatch(request.method, request.path, body)
            return web.json_response(data, status=status)

        app = web.Application()
        app.router.add_get("/health", _aiohttp_entry)
        app.router.add_get("/api/status", _aiohttp_entry)
        app.router.add_post("/api/event", _aiohttp_entry)
        app.router.add_post("/api/notify", _aiohttp_entry)
        app.router.add_post("/api/review", _aiohttp_entry)
        app.router.add_post("/api/face", _aiohttp_entry)
        app.router.add_post("/api/speak", _aiohttp_entry)
        app.router.add_get("/api/settings", _aiohttp_entry)
        app.router.add_post("/api/settings", _aiohttp_entry)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, self._host, self._port)
        await site.start()

        # Resolve actual bound port (important when port=0 in tests)
        sockets = getattr(site, "_server", None)
        if sockets is not None and getattr(sockets, "sockets", None):
            self._bound_port = int(sockets.sockets[0].getsockname()[1])
        else:
            self._bound_port = self._port

        self._runner = runner
        self._site = site
        self._backend = "aiohttp"
        logger.info("IPC server listening on %s (backend=aiohttp)", self.base_url)

    # ------------------------------------------------------------------
    # Stdlib asyncio HTTP/1.1 fallback backend
    # ------------------------------------------------------------------

    async def _start_asyncio_fallback(self) -> None:
        server = await asyncio.start_server(
            self._handle_raw_client, host=self._host, port=self._port
        )
        if server.sockets:
            self._bound_port = int(server.sockets[0].getsockname()[1])
        else:
            self._bound_port = self._port
        self._asyncio_server = server
        self._backend = "asyncio"
        logger.info("IPC server listening on %s (backend=asyncio)", self.base_url)

    async def _handle_raw_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            header_blob = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
            header_text = header_blob.decode("latin-1")
            lines = header_text.split("\r\n")
            if not lines or not lines[0]:
                return
            parts = lines[0].split(" ")
            if len(parts) < 2:
                await self._write_http_json(writer, 400, {"ok": False, "error": "Malformed request"})
                return
            method, path = parts[0], parts[1]

            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            body = b""
            if headers.get("transfer-encoding", "").lower() == "chunked":
                body = await self._read_chunked_body(reader)
            else:
                content_length = int(headers.get("content-length", "0") or "0")
                if content_length > 0:
                    body = await asyncio.wait_for(reader.readexactly(content_length), timeout=10.0)

            status, data = await self.dispatch(method, path, body)
            await self._write_http_json(writer, status, data)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionResetError):
            pass
        except Exception:
            logger.debug("Error serving fallback HTTP client", exc_info=True)
            try:
                await self._write_http_json(writer, 500, {"ok": False, "error": "Internal error"})
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    async def _read_chunked_body(reader: asyncio.StreamReader) -> bytes:
        chunks: list[bytes] = []
        while True:
            size_line = await asyncio.wait_for(reader.readline(), timeout=10.0)
            size_str = size_line.decode("latin-1").strip().split(";", 1)[0]
            if not size_str:
                break
            chunk_size = int(size_str, 16)
            if chunk_size == 0:
                await reader.readexactly(2)
                break
            chunk = await asyncio.wait_for(reader.readexactly(chunk_size), timeout=10.0)
            await reader.readexactly(2)  # trailing CRLF
            chunks.append(chunk)
        return b"".join(chunks)

    @staticmethod
    async def _write_http_json(
        writer: asyncio.StreamWriter, status: int, payload: dict[str, Any]
    ) -> None:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        phrase = _STATUS_PHRASES.get(status, "OK")
        header = (
            f"HTTP/1.1 {status} {phrase}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        ).encode("latin-1")
        writer.write(header + body)
        await writer.drain()
