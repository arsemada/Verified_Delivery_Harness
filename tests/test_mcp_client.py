"""MCP body handling and failure notes. No network."""

from __future__ import annotations

import json

import httpx

from src.harness import failure_note
from src.mcp_client import _parse_sse, sse_message_complete


def test_read_timeout_note_keeps_the_exception_type() -> None:
    note = failure_note(httpx.ReadTimeout(""))
    assert note.startswith("ReadTimeout:")
    assert "ReadTimeout" in note


def test_sse_result_is_complete_before_the_stream_closes() -> None:
    body = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}\n'
        "\n"
    )
    assert sse_message_complete(body)
    parsed = _parse_sse(body)
    assert parsed is not None
    assert parsed["result"]["protocolVersion"] == "2024-11-05"


def test_partial_sse_is_not_treated_as_a_finished_message() -> None:
    assert not sse_message_complete('data: {"jsonrpc":"2.0","id":1')


def test_json_initialize_body_still_parses() -> None:
    body = '{"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"world"}}}'
    parsed = json.loads(body)
    assert parsed["result"]["serverInfo"]["name"] == "world"
    assert not sse_message_complete(body)
