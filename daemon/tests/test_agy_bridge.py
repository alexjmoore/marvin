"""Unit tests for AgyBridge stream-json parsing, transcript summary, and ConversationService."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from marvin_daemon.agy_bridge import (
    AgyBridge,
    ConversationServiceClient,
    condense_text_for_device,
    extract_transcript_summary,
    parse_stream_json_line,
)
from marvin_daemon.config import DaemonConfig


class TestAgyBridge(unittest.IsolatedAsyncioTestCase):
    def test_parse_stream_json_events(self) -> None:
        ev_init = parse_stream_json_line(
            json.dumps({"type": "system", "subtype": "init", "conversation_id": "conv-123"})
        )
        assert ev_init is not None
        self.assertEqual(ev_init.kind, "init")
        self.assertEqual(ev_init.conversation_id, "conv-123")
        self.assertEqual(ev_init.expression, "thinking")

        ev_tool = parse_stream_json_line(
            json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "tool_use", "name": "run_command", "input": {}}],
                    },
                }
            )
        )
        assert ev_tool is not None
        self.assertEqual(ev_tool.kind, "working")
        self.assertEqual(ev_tool.expression, "working")
        self.assertEqual(ev_tool.tool_name, "run_command")
        self.assertIn("run_command", ev_tool.status)

        ev_tool_err = parse_stream_json_line(
            json.dumps({"type": "tool_result", "is_error": True, "error": "exit code 1"})
        )
        assert ev_tool_err is not None
        self.assertEqual(ev_tool_err.expression, "error")
        self.assertTrue(ev_tool_err.is_error)

        ev_res = parse_stream_json_line(
            json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "conversation_id": "conv-123",
                    "result": "All 14 tests pass.",
                }
            )
        )
        assert ev_res is not None
        self.assertEqual(ev_res.kind, "result")
        self.assertEqual(ev_res.expression, "happy")
        self.assertEqual(ev_res.text, "All 14 tests pass.")

        ev_plain = parse_stream_json_line("Plain non-JSON line")
        assert ev_plain is not None
        self.assertEqual(ev_plain.kind, "assistant")
        self.assertEqual(ev_plain.text, "Plain non-JSON line")

    def test_parse_real_agy_event_schema_and_build_command(self) -> None:
        cfg = DaemonConfig(agy_bin="/usr/local/bin/agy")
        bridge = AgyBridge(cfg)
        self.assertEqual(
            bridge.build_command("Test test test", conversation_id="conv-abc"),
            ["/usr/local/bin/agy", "--output-format", "stream-json", "--conversation", "conv-abc", "-p=Test test test"],
        )
        self.assertEqual(
            bridge.build_command("-dash prompt"),
            ["/usr/local/bin/agy", "--output-format", "stream-json", "-p=-dash prompt"],
        )

        ev_init = parse_stream_json_line(
            json.dumps({"event": "init", "conversation_id": "conv-example-1", "init": {"cwd": "/tmp"}})
        )
        assert ev_init is not None
        self.assertEqual(ev_init.kind, "init")
        self.assertEqual(ev_init.conversation_id, "conv-example-1")
        self.assertEqual(ev_init.expression, "thinking")

        ev_tool = parse_stream_json_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "conversation_id": "conv-example-1",
                        "step_type": "tool_call",
                        "tool_name": "run_command",
                        "state": "ACTIVE",
                    },
                }
            )
        )
        assert ev_tool is not None
        self.assertEqual(ev_tool.expression, "working")
        self.assertIn("run_command", ev_tool.status)

        ev_delta = parse_stream_json_line(
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "conversation_id": "conv-example-1",
                        "step_type": "agent_response",
                        "state": "ACTIVE",
                        "text_delta": "MARVIN_OK",
                    },
                }
            )
        )
        assert ev_delta is not None
        self.assertEqual(ev_delta.kind, "assistant_delta")
        self.assertEqual(ev_delta.text, "MARVIN_OK")

        ev_res = parse_stream_json_line(
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "conv-example-1",
                        "status": "SUCCESS",
                        "response": "MARVIN_OK\n",
                    },
                }
            )
        )
        assert ev_res is not None
        self.assertEqual(ev_res.kind, "result")
        self.assertEqual(ev_res.expression, "happy")
        self.assertEqual(ev_res.text, "MARVIN_OK")
        self.assertEqual(ev_res.conversation_id, "conv-example-1")

    def test_extract_transcript_summary_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "transcript.jsonl"
            lines = [
                json.dumps({"role": "user", "content": "Fix the BLE MTU framing"}),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {"type": "text", "text": "Checking ble_client.py first."},
                                {"type": "tool_use", "name": "read_file"},
                            ],
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "Fixed **MTU** chunking in `ble_client.py`:\n```python\nmtu = 247\n```\nAll tests now pass.",
                                }
                            ],
                        },
                    }
                ),
            ]
            tp.write_text("\n".join(lines) + "\n", encoding="utf-8")

            summary = extract_transcript_summary(tp, max_chars=200)
            self.assertIn("Fixed MTU chunking in ble_client.py", summary)
            self.assertIn("All tests now pass.", summary)
            self.assertNotIn("```", summary)

    def test_condense_text_truncation(self) -> None:
        long_text = "word " * 80
        short = condense_text_for_device(long_text, max_chars=50)
        self.assertLessEqual(len(short), 50)
        self.assertTrue(short.endswith("…"))

    async def test_send_prompt_streams_states_from_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_agy = Path(td) / "fake_agy"
            fake_agy.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "print(json.dumps({'type': 'system', 'conversation_id': 'conv-live-7'}), flush=True)\n"
                "print(json.dumps({'type': 'tool_use', 'name': 'edit_file'}), flush=True)\n"
                "print(json.dumps({'type': 'tool_result', 'is_error': False}), flush=True)\n"
                "print(json.dumps({'type': 'result', 'conversation_id': 'conv-live-7', 'result': 'Updated config cleanly.'}), flush=True)\n",
                encoding="utf-8",
            )
            fake_agy.chmod(0o755)

            cfg = DaemonConfig(agy_bin=str(fake_agy), default_workspace=td)
            bridge = AgyBridge(cfg)
            seen_states: list[tuple[str, str]] = []

            async def _on_state(expr: str, status: str, _task: str) -> None:
                seen_states.append((expr, status))

            result = await bridge.send_prompt("Update config", on_state=_on_state)
            self.assertTrue(result.ok)
            self.assertEqual(result.conversation_id, "conv-live-7")
            self.assertEqual(result.summary, "Updated config cleanly.")
            expressions = [e for e, _ in seen_states]
            self.assertIn("thinking", expressions)
            self.assertIn("working", expressions)
            self.assertEqual(expressions[-1], "happy")

    async def test_send_prompt_falls_back_to_new_conv_on_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_agy = Path(td) / "fake_agy_fallback"
            fake_agy.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "args = sys.argv[1:]\n"
                "if '--conversation' in args:\n"
                "    print(json.dumps({'event': 'result', 'result': {'conversation_id': 'desktop-id', 'status': 'ERROR', 'response': '', 'error': 'failed to send message: not_found: trajectory not found: desktop-id'}}), flush=True)\n"
                "else:\n"
                "    print(json.dumps({'event': 'init', 'conversation_id': 'cli-fresh-9'}), flush=True)\n"
                "    print(json.dumps({'event': 'result', 'result': {'conversation_id': 'cli-fresh-9', 'status': 'SUCCESS', 'response': 'Recovered cleanly.'}}), flush=True)\n",
                encoding="utf-8",
            )
            fake_agy.chmod(0o755)

            cfg = DaemonConfig(agy_bin=str(fake_agy), default_workspace=td)
            bridge = AgyBridge(cfg)
            states: list[str] = []

            async def _on_state(expr: str, _status: str, _task: str) -> None:
                states.append(expr)

            res = await bridge.send_prompt(
                "Test test test", conversation_id="desktop-id", on_state=_on_state
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.conversation_id, "cli-fresh-9")
            self.assertEqual(res.summary, "Recovered cleanly.")
            self.assertNotIn("error", states)
            self.assertEqual(states[-1], "happy")

    async def test_conversation_service_client_headers_and_path(self) -> None:
        captured: dict[str, object] = {}

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                captured["path"] = self.path
                captured["csrf"] = self.headers.get("x-antigravity-csrf-token")
                captured["proto"] = self.headers.get("Connect-Protocol-Version")
                captured["body"] = json.loads(body)
                resp = json.dumps({"conversations": [{"id": "c-1"}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

            def log_message(self, format: str, *args: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            client = ConversationServiceClient(f"127.0.0.1:{port}", "secret-csrf")
            self.assertTrue(client.available)
            convs = await client.list_conversations(page_size=5)
            self.assertEqual(convs, [{"id": "c-1"}])
            self.assertEqual(captured["path"], "/product.v1.ConversationService/ListConversations")
            self.assertEqual(captured["csrf"], "secret-csrf")
            self.assertEqual(captured["proto"], "1")
            self.assertEqual(captured["body"], {"pageSize": 5, "includeArchived": False})
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
